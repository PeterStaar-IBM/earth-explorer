"""Files and folders into the library: the kind library_add of jobs.py (plan of the library, §2.4, §3, §4.2, §6).

The scan finds the files, their formats and SHA-256, and what each would do (a new document, a new version, the
same content that is already there…). The overview counts this, and nothing is converted before Start. Then each
file is converted in the worker process, checked against the SHA-256 of the scan, and saved; the store decides
again inside its lock (store/sources.py), because the library can change after the scan.
"""

import asyncio
import hashlib
import os
import re
import sqlite3
import stat
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from earth_explorer import formats, job_names, paths, pdf_models, services, vlm_models, workers
from earth_explorer.assets import AssetStore, PartialNotSaved
from earth_explorer.collection_store import CollectionStore, checked_name
from earth_explorer.documents import DocumentError, download
from earth_explorer.serve_client import DoclingServe, NotSent, Rejected, ServeError, ServeUnreachable, TaskGone
from earth_explorer.jobs import OPEN_ITEMS, Item, ItemFailed, Jobs, Kind, add_item, change_job, last_name
from earth_explorer.settings import AppError
from earth_explorer.store import sources
from earth_explorer.store.database import now
from earth_explorer.workers import ConversionFailed, Worker, WorkerStopped

KIND = "library_add"
MAX_SOURCES = 100
MAX_FILE_BYTES = 500 * 1024 ** 2
MAX_FILES = 50_000
# Folders that a scan never goes into, besides hidden ones.
SKIPPED_FOLDERS = {"node_modules", "__pycache__"}
# Files that are being written by another program: partial downloads, and the lock files of office programs.
PARTIAL = (".crdownload", ".part", ".partial", ".download")
LOCK_PREFIXES = ("~$", ".~lock.")
# Seconds for one file in the worker (plan §4.3).
TIME_LIMITS = {"pdf": 600, "image": 600}
TIME_LIMIT = 120
# How often the scan writes how far it is.
PROGRESS_EVERY = 500
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
ROUTES = {"app": "in the app", "app_models": "in the app with models", "service": "with Docling Serve",
          "keep": "kept as they are", "link": "already in the library"}
# What the overview counts the skipped items by.
SKIPPED = {
    "unchanged": "unchanged", "in_trash": "in the trash", "unsupported": "not supported", "no_converter": "no converter",
    "hidden": "hidden", "too_large": "over 500 MB", "excluded": "left out by --only or --skip", "not_selected": "not selected",
    "partial": "being written", "not_regular": "not a regular file", "unreadable": "can't be read",
    "too_many": "over the limit of 50,000 files", "data_home": "the data of Earth Explorer",
    "download_failed": "could not be downloaded", "unclear_format": "format not clear",
    "converted": "already converted with this model",
}
# Downloads at the same time, and the folders in staging/ where they wait for Start.
MAX_DOWNLOADS = 4
DOWNLOADS = "download_"
# The states after which a job's downloads are not needed any more. A stopped job, or one with failed items,
# can run again.
FINISHED = ("done", "failed", "cancelled", "dry_run")


@dataclass
class Request:
    sources: list[str]
    only: set[str]
    skip: set[str]
    flat: bool = False
    via: str | None = None
    again: bool = False
    collection: str | None = None
    dry_run: bool = False
    model: str | None = None


def words(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(word, str) and 0 < len(word) <= 100 for word in value):
        raise AppError(f"{name} must be a list of format names, such as pdf, docx.")
    return value


def read_model(payload: dict[str, Any]) -> str | None:
    """The preset of --model, as Docling names it, or None for the standard pipeline. An unknown name is refused at
    once; whether the preset can run is for the scan to say (plan of Docling's models, §3.5)."""
    model = payload.get("model")
    if model is None:
        return None
    if not isinstance(model, str) or not 0 < len(model.strip()) <= 100:
        raise AppError("--model is the name of one of Docling's presets, such as granite_docling_v2_500m.")
    try:
        return vlm_models.resolve(model)
    except vlm_models.Unavailable as error:
        raise AppError(str(error)) from None
    except ImportError:
        raise AppError("Docling is not installed: run npm run setup.") from None


def choice_values(choice: vlm_models.Choice | None, problem: str | None) -> dict[str, Any]:
    """The columns of the options that keep the choice of a job's model."""
    fallback = choice.fallback if choice else None
    return {"model_engine": choice and choice.engine, "model_repo": choice and choice.repo,
            "model_revision": choice and choice.revision, "model_problem": problem,
            "model_install": int(bool(choice and choice.install)), "model_needs": choice and choice.needs_version,
            "model_fallback_repo": fallback and fallback.repo, "model_fallback_revision": fallback and fallback.revision}


def saved_choice(options: sqlite3.Row) -> dict[str, str] | None:
    """The model that Start approved, as the worker gets it; None without a choice."""
    if not options["model"] or not options["model_engine"]:
        return None
    return {"preset": options["model"], "engine": options["model_engine"], "repo": options["model_repo"],
            "revision": options["model_revision"]}


def save_choice(db: sqlite3.Connection, table: str, job_no: int, converters: "Converters") -> None:
    if converters.model:
        values = choice_values(converters.choice, converters.model_problem)
        db.execute(f"UPDATE {table} SET {', '.join(f'{name} = ?' for name in values)} WHERE job_no = ?",
                   (*values.values(), job_no))


def read_request(payload: dict[str, Any]) -> Request:
    """The request of /library add, checked before anything is read."""
    given = payload.get("sources")
    if not isinstance(given, list) or not given:
        raise AppError("Give a file or folder to add, such as ~/papers.")
    if len(given) > MAX_SOURCES or not all(isinstance(item, str) and 0 < len(item.strip()) <= 4096 for item in given):
        raise AppError(f"Give at most {MAX_SOURCES} files, folders or addresses.")
    flags = {name: payload.get(name, False) for name in ("flat", "again", "dry_run")}
    if not all(type(value) is bool for value in flags.values()):
        raise AppError("flat, again and dry_run are true or false.")
    via = payload.get("via")
    if via not in (None, "app", "service"):
        raise AppError("--via is app or service.")
    collection = payload.get("collection")
    if collection is not None and (not isinstance(collection, str) or not 0 < len(collection.strip()) <= 200):
        raise AppError("The name of a collection has 1 to 200 characters.")
    return Request(
        [item.strip() for item in given], formats.formats_named(words(payload.get("only"), "only")),
        formats.formats_named(words(payload.get("skip"), "skip")), via=via,
        collection=collection.strip() if collection else None, model=read_model(payload), **flags,
    )


def inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def resolve(given: str) -> tuple[Path | str, str]:
    """The absolute path of a file or folder that was given: ~ and relative paths start in your home folder. An
    address that starts with http:// or https:// stays as it is, with the kind web."""
    text = given
    if SCHEME.match(text):
        parts = urlsplit(text)
        if parts.scheme.lower() in ("http", "https"):
            if not parts.hostname or parts.username or parts.password:
                raise AppError(f"{given}: this address can't be read.")
            return given, "web"
        if parts.scheme.lower() != "file" or parts.netloc not in ("", "localhost"):
            raise AppError(f"{given}: this kind of address is not supported.")
        text = unquote(parts.path)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path.home() / path
    path = Path(os.path.normpath(path))
    try:
        mode = path.stat().st_mode
    except OSError:
        raise AppError(f"{given} is not there.") from None
    if inside(path.resolve(), paths.home().resolve()):
        raise AppError(f"{given} is in the data of Earth Explorer, which can't be added to the library.")
    if stat.S_ISDIR(mode):
        return path, "folder"
    if stat.S_ISREG(mode):
        return path, "file"
    raise AppError(f"{given} is not a file or a folder.")


def shown_path(path: Path) -> str:
    """A path as the overview shows it: ~/papers for a folder in your home folder."""
    home = Path.home()
    return f"~/{path.relative_to(home)}" if inside(path, home) and path != home else str(path)


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            sha.update(chunk)
    return sha.hexdigest()


CHANGED = ("The file changed after the scan: its size or content is not what the overview showed. Add it again to see "
           "it in a new overview.")


def copy_checked(source: Path, target: Path, sha256: str) -> None:
    """Copies a file in one read, and checks the SHA-256 of the bytes that it copied. The copy is what is sent, so a
    change of the file during or after the copy is never sent (review L1)."""
    sha = hashlib.sha256()
    with source.open("rb") as file, target.open("xb") as copy:
        os.chmod(target, 0o600)
        while chunk := file.read(1 << 20):
            sha.update(chunk)
            copy.write(chunk)
    if sha.hexdigest() != sha256:
        raise ItemFailed(CHANGED, "changed", review=True)


class Converters:
    """Which converters a scan can use (plan §4.2), read once for each scan: Docling in the app, its models, and
    Docling Serve, which is checked only when a file needs it, and then once."""

    def __init__(self, app: bool = True, models: str | None = None, serve: tuple[str, str | None] | None = None,
                 serve_off: str = "Docling Serve is off: turn it on in /services.", check: bool = True,
                 model: str | None = None, choice: vlm_models.Choice | None = None,
                 model_problem: str | None = None) -> None:
        self.app, self.models, self.serve_config, self.serve_off, self.check = app, models, serve, serve_off, check
        self.checked: tuple[str | None, str | None] | None = None
        # The preset of --model, and the choice for it, or why there is none.
        self.model, self.choice, self.model_problem = model, choice, model_problem
        # Whether Docling Serve takes the preset: its address, or None and why not.
        self.serve_checked: tuple[str | None, str | None] | None = None

    @classmethod
    def now(cls, model: str | None = None) -> "Converters":
        """From /services. Without a services.yaml, Docling in the app on and Docling Serve off. With a model, its
        choice on this computer (vlm_models.choose)."""
        url = services.service_url("docling_serve").rstrip("/")
        off = ("Docling Serve is off: turn it on in /services." if not services.is_enabled("docling_serve")
               else services.serve_problem(url) or "")
        choice, problem = vlm_models.choose_or_reason(model) if model else (None, None)
        return cls(services.is_enabled("docling_app"), pdf_models.missing(), services.docling_serve(), off,
                   model=model, choice=choice, model_problem=problem)

    @classmethod
    def saved(cls, options: sqlite3.Row) -> "Converters":
        """In the app, for an item after Start: the model that Start approved, not a new choice."""
        model = saved_choice(options)
        choice = vlm_models.Choice(model["preset"], model["engine"], model["repo"], model["revision"]) if model else None
        return cls(services.is_enabled("docling_app"), pdf_models.missing(), check=False, model=options["model"],
                   choice=choice, model_problem=options["model_problem"])

    def serve(self) -> tuple[str | None, str | None]:
        """The address of Docling Serve, or None and why it can't be used: off, not approved, or not reachable."""
        if self.checked is None:
            if not self.serve_config:
                self.checked = None, self.serve_off
            elif not self.check:
                self.checked = self.serve_config[0], None
            else:
                url, key = self.serve_config
                try:
                    with DoclingServe(url, key) as client:
                        client.health()
                    self.checked = url, None
                except ServeError as error:
                    self.checked = None, f"{str(error).rstrip('.')} ({url})."
        return self.checked


    def serve_model(self) -> tuple[str | None, str | None]:
        """The address of Docling Serve when it is shown to take the model (plan of Docling's models, §3.4), or None
        and why not."""
        if self.serve_checked is None:
            url, why = self.serve()
            if url and self.check and self.serve_config:
                try:
                    with DoclingServe(url, self.serve_config[1]) as client:
                        client.model_field(self.model or "")
                except ServeError as error:
                    url, why = None, (f"Docling Serve at {host_of(url)} can't be shown to accept --model {self.model}: "
                                      f"{str(error).rstrip('.')}.")
            self.serve_checked = url, why
        return self.serve_checked


def route_for(format_name: str, via: str | None, converters: Converters | None = None) -> tuple[str | None, str | None]:
    """The converter of a format (plan §4.2): a route, or why there is none. --via app or service allows only that
    converter, with no fallback. Without converters: Docling in the app, and Docling Serve off."""
    found = converters or Converters(models=pdf_models.missing(), check=False)
    group = formats.GROUP_OF.get(format_name)
    if format_name == "dclx":
        return "keep", None
    if group == formats.DOCLANG:
        # Already Docling or DocLang: read in the app, not converted.
        return "app", None

    def serve() -> tuple[str | None, str | None]:
        url, why = found.serve()
        return ("service", None) if url else (None, why)

    off = "Docling in the app is off: turn it on in /services."
    if group == formats.PAGES and found.model:
        # With a model: in the app with its choice, else on Docling Serve if it takes the preset; never with the
        # standard pipeline in its place (plan of Docling's models, §3.4 and §3.5).
        if via != "service" and found.app and found.choice:
            return "app_models", None
        local = found.model_problem if found.app else off
        if via == "app":
            return None, local
        url, why = found.serve_model()
        if url:
            return "service", None
        if via == "service":
            return None, why
        # Docling Serve that is on but refuses the model is said too; one that is off is not.
        return None, f"{local} {why}" if found.serve_config and why else local
    if via == "service":
        return serve()
    if group == formats.TEXT:
        if found.app:
            return "app", None
        return (None, off) if via == "app" else serve()
    if group == formats.PAGES:
        if found.app and not found.models:
            return "app_models", None
        why = found.models if found.app else off
        if via == "app":
            return None, why
        route, _ = serve()
        return (route, None) if route else (None, why)
    if via == "app":
        return None, "Docling in the app can't read this format."
    route, why = serve()
    if route:
        return route, None
    return None, ("Old Office files need Docling Serve. " if group == formats.LEGACY
                  else "Only Docling Serve reads this format. ") + why


def served_by(converters: Converters, routes: list[str | None]) -> str | None:
    """The address of Docling Serve that the scan routed files to, or None."""
    return converters.serve()[0] if "service" in routes else None


def host_of(url: str) -> str:
    """A server as messages name it: its host, and its port if it has one."""
    parts = urlsplit(url)
    return f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname or url


def route_model(route: str, model: str | None, names: list[str | None]) -> str | None:
    """For files on Docling Serve with a model: ", with granite_docling_v2_2b", or "; PDFs and images with …" when
    other formats go there too. None when no PDF or image goes there."""
    pages = [formats.GROUP_OF.get(name) == formats.PAGES for name in names]
    if route != "service" or not model or not any(pages):
        return None
    return f", with {model}" if all(pages) else f"; PDFs and images with {model}"


def route_text(route: str, url: str | None = None, model: dict[str, str] | None = None,
               preset: str | None = None) -> str:
    """How the overview names a route. Files that go to Docling Serve name its server (plan §10): url, the address that
    the scan found, which Start approves. model: the job's choice, for PDFs and images in the app. preset: what
    route_model says of the job's model on Docling Serve."""
    if route == "app_models" and model:
        return f"in the app with {model['preset']} ({vlm_models.ENGINE_NAMES[model['engine']]})"
    if route == "service":
        url = url or services.service_url("docling_serve")
        where = "on this computer" if services.on_this_computer(url) else f"at {urlsplit(url).hostname}: the files are sent there"
        return f"{ROUTES[route]} {where}{preset or ''}"
    return ROUTES[route]


def page_count(path: Path, format_name: str | None) -> int | None:
    """The pages of a PDF or an image, for the time estimate of the overview."""
    if format_name == "pdf":
        return pdf_models.pdf_pages(path)
    return 1 if format_name == "image" else None


def time_text(pages: int, model: dict[str, str] | None = None) -> str:
    """About how long Docling's models take for these pages (measured in step 6, plan §4.3), or the job's VLM (step 4
    of the plan of Docling's models)."""
    seconds = (vlm_models.estimate(model, pages) if model
               else pdf_models.SECONDS_TO_LOAD + pages * pdf_models.SECONDS_PER_PAGE)
    if seconds < 60:
        return "less than a minute"
    minutes = round(seconds / 60)
    return f"about {plural(minutes, 'minute')}" if minutes < 120 else f"about {plural(round(minutes / 60), 'hour')}"


def pages_line(rows: list[sqlite3.Row], options: sqlite3.Row | None = None) -> list[str]:
    """The pages for Docling's models and their time; with a model, what the job installs first. Without pypdfium2 (a
    plain install) the pages of a PDF are not known: there is no time then, but what is installed is still said."""
    models = [row for row in rows if row["route"] == "app_models"]
    pages = sum(row["pages"] or 0 for row in models)
    if not models:
        return []
    model = saved_choice(options) if options is not None else None
    if not model:
        return [f"{plural(pages, 'page')} for Docling's models: {time_text(pages)}."] if pages else []
    engine = vlm_models.ENGINE_NAMES[model["engine"]]
    lines = [f"{plural(pages, 'page')} for {model['preset']} with {engine}: {time_text(pages, model)}."] if pages else []
    if options["model_install"]:
        later = (", else it runs with transformers, which is slower" if options["model_fallback_repo"] else "")
        lines.append(f"{vlm_models.install_text(model['engine'])}{later}.")
    return lines


def model_overview(options: sqlite3.Row) -> dict[str, Any] | None:
    """The job's model for the app: the preset, and the engine and weights that Start approves, or why not."""
    if not options["model"]:
        return None
    return {"preset": options["model"], "engine": options["model_engine"], "repo": options["model_repo"],
            "revision": options["model_revision"], "install": bool(options["model_install"]),
            "problem": options["model_problem"]}


def model_problem_line(options: sqlite3.Row, rows: list[sqlite3.Row]) -> list[str]:
    """Why the PDFs and images that were skipped can't be converted with the model that was asked for."""
    skipped = any(row["error_code"] == "no_converter" and formats.GROUP_OF.get(row["format"]) == formats.PAGES
                  for row in rows)
    if skipped and options["model"] and not options["model_engine"] and options["model_problem"]:
        return [options["model_problem"]]
    return []


def size_text(size: int) -> str:
    return f"{size / 1024 ** 2:.1f} MB" if size >= 1024 ** 2 else f"{max(1, round(size / 1024))} KB"


def plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


@dataclass
class Found:
    """One file or folder that the scan found, before it is written as an item."""

    root: int
    locator: Path
    relative: str
    state: str = "planned"
    code: str | None = None
    reason: str | None = None
    format: str | None = None
    bytes: int | None = None
    modified: str | None = None
    sha256: str | None = None
    route: str | None = None
    expected: str | None = None
    expected_asset: str | None = None
    # For an address: the address as given, and what the download gave. locator is then the downloaded file.
    address: str | None = None
    final_url: str | None = None
    content_type: str | None = None
    pages: int | None = None
    # Why no converter can read it; it is skipped for that only if it must be converted, not linked.
    no_converter: str | None = None
    # For a second copy in the same scan: the first copy.
    first: "Found | None" = None

    def skip(self, code: str, reason: str) -> "Found":
        self.state, self.code, self.reason = "skipped", code, reason
        return self


def approve_resend(table: str, db: sqlite3.Connection, job_no: int) -> None:
    """Only Retry of a reviewed upload authorizes a resend. Resume never clears this mark."""
    db.execute(f"""
        UPDATE {table} SET service_sending = 0
        WHERE job_no = ? AND service_sending = 1 AND service_task IS NULL AND ordinal IN (
            SELECT ordinal FROM job_items WHERE job_no = ? AND state = 'needs_review'
            AND error_code = 'service_sending')
    """, (job_no, job_no))


def restore_publication(db: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Restore the result of a committed conversion without reading or sending the original again."""
    receipt = db.execute("SELECT asset_id, number FROM storage_operations WHERE job_item = ? AND state = 'committed'",
                         (row["operation_id"],)).fetchone()
    if not receipt:
        return False
    key = row["job_no"], row["ordinal"]
    asset, number = receipt
    if row["kind"] == KIND:
        # Collection membership is a separate write. Finish it through record() when the item runs again.
        if db.execute("SELECT collection FROM library_add_options WHERE job_no = ?", (key[0],)).fetchone()[0]:
            return False
        db.execute("UPDATE library_add_items SET result_asset = ?, result_number = ?, outcome = coalesce(outcome, ?) "
                   "WHERE job_no = ? AND ordinal = ?", (asset, number, "new" if number == 1 else "version", *key))
    else:
        db.execute("UPDATE library_reconvert_items SET result_number = ? WHERE job_no = ? AND ordinal = ?",
                   (number, *key))
    return True


UNCERTAIN_UPLOAD = ("Docling Serve may already have this file. No task ID was saved. "
                    "Retry sends the file again and may duplicate a conversion.")


FINISHED_ITEMS = ("done", "failed", "needs_review")


def job_progress(table: str, label: str, db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
    """How far a job that converts is: pages finished of the pages to convert, when every file to convert has a page
    count, else files. The time left goes by the seconds of each page so far, as the pages of files differ; and the
    files that are being converted now, with their pages."""
    rows = db.execute(f"""
        SELECT i.pages, j.state, {label} AS label, i.route FROM {table} i
        JOIN job_items j ON j.job_no = i.job_no AND j.ordinal = i.ordinal
        WHERE i.job_no = ? AND j.state != 'skipped'""", (job_no,)).fetchall()
    converted = [row for row in rows if row["route"] not in ("link", None)]
    if not converted:
        return None
    current = [{"name": last_name(row["label"]) if table == "library_add_items" else row["label"], "pages": row["pages"]}
               for row in rows if row["state"] == "running"]
    if not all(row["pages"] for row in converted):
        return {"unit": "files", "done": sum(row["state"] in FINISHED_ITEMS for row in rows), "total": len(rows),
                "current": current}
    done = sum(row["pages"] for row in converted if row["state"] in FINISHED_ITEMS)
    total = sum(row["pages"] for row in converted)
    took = db.execute(f"""
        SELECT sum((julianday(a.ended) - julianday(a.started)) * 86400), sum(i.pages) FROM job_attempts a
        JOIN {table} i ON i.job_no = a.job_no AND i.ordinal = a.ordinal
        WHERE a.job_no = ? AND a.outcome = 'done' AND i.route NOT IN ('link') AND i.pages""", (job_no,)).fetchone()
    left = sum(row["pages"] for row in converted if row["state"] not in FINISHED_ITEMS and row["state"] != "stopped")
    seconds = round(took[0] / took[1] * left) if took[0] and took[1] and left else None
    return {"unit": "pages", "done": done, "total": total, "seconds_left": seconds, "current": current}


class LibraryAdd:
    """The kind library_add: its request, scan, overview and items."""

    def __init__(self, assets: AssetStore, worker: Worker | None = None,
                 collections: CollectionStore | None = None) -> None:
        self.assets = assets
        self.collections = collections or CollectionStore(assets)
        self.worker = worker or Worker()
        # The item that the worker converts now, so that Stop can end the worker.
        self.converting: tuple[int, int] | None = None
        self.lock = threading.Lock()
        # The installation of the group vlm, once at a time; and why it failed, by (options table, job), until Retry.
        self.installing = threading.Lock()
        self.install_failed: dict[tuple[str, int], str] = {}
        # The jobs whose engine imported in a new process: checked once for each job.
        self.engine_checked: set[tuple[str, int]] = set()
        self.kind = Kind(
            KIND, "Add to the library", ("file", "files"), self.plan, self.run, lane=self.lane, overview=self.overview,
            stop=self.stop, worker=self.worker_of, dry_run=self.dry_run, describe_items=self.describe_items,
            select=self.select, ready=self.ready, restore_result=restore_publication,
            before_retry=partial(self.before_retry, "library_add"),
            progress=partial(job_progress, "library_add_items", "i.relative_path"),
            name_facts=job_names.facts,
        )

    def before_retry(self, kind: str, db: sqlite3.Connection, job_no: int) -> None:
        """Retry may resend a reviewed upload, and tries again an installation that failed."""
        approve_resend(f"{kind}_items", db, job_no)
        self.install_failed.pop((f"{kind}_options", job_no), None)
        self.engine_checked.discard((f"{kind}_options", job_no))

    def close(self) -> None:
        self.worker.close()

    # Asking

    def create(self, jobs: Jobs, payload: dict[str, Any], session_id: str | None = None) -> int:
        request = read_request(payload)
        if request.collection:
            request.collection = checked_name(request.collection)
        roots = [(given, *resolve(given)) for given in request.sources]
        if any(kind == "web" for _, _, kind in roots) and not services.is_enabled("web_pages"):
            raise AppError("Addresses need the service Web pages. Turn it on in /services.")
        self.tidy(jobs)
        shown = [str(path) if kind == "web" else shown_path(path) for _, path, kind in roots]
        title = shown[0] if len(shown) == 1 else f"{shown[0]} and {plural(len(shown) - 1, 'more', 'more')}"

        def setup(db: sqlite3.Connection, job_no: int) -> None:
            db.execute(
                "INSERT INTO library_add_options (job_no, flat, dry_run, again, via, collection, model) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job_no, int(request.flat), int(request.dry_run), int(request.again), request.via, request.collection,
                 request.model))
            db.executemany("INSERT INTO library_add_filters (job_no, mode, format) VALUES (?, ?, ?)",
                           [(job_no, "only", name) for name in sorted(request.only)]
                           + [(job_no, "skip", name) for name in sorted(request.skip)])
            db.executemany("INSERT INTO library_add_roots (job_no, ordinal, given, locator, kind) VALUES (?, ?, ?, ?, ?)",
                           [(job_no, ordinal, given, str(path), kind)
                            for ordinal, (given, path, kind) in enumerate(roots, 1)])

        return jobs.create(KIND, title[:300], session_id, setup)

    def options(self, db: sqlite3.Connection, job_no: int) -> sqlite3.Row:
        return db.execute("SELECT * FROM library_add_options WHERE job_no = ?", (job_no,)).fetchone()

    def dry_run(self, db: sqlite3.Connection, job_no: int) -> bool:
        return bool(self.options(db, job_no)["dry_run"])

    # The scan

    def plan(self, jobs: Jobs, job_no: int) -> None:
        with jobs.catalogue.reading() as db:
            options = self.options(db, job_no)
            filters = {mode: {row[0] for row in db.execute(
                "SELECT format FROM library_add_filters WHERE job_no = ? AND mode = ?", (job_no, mode))}
                for mode in ("only", "skip")}
            roots = db.execute("SELECT * FROM library_add_roots WHERE job_no = ? ORDER BY ordinal", (job_no,)).fetchall()
        found: list[Found] = []
        progress = {"files": 0}

        def report() -> bool:
            """Writes how far the scan is. False when the job was cancelled."""
            def change(db: sqlite3.Connection) -> bool:
                if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] != "scanning":
                    return False
                change_job(db, job_no, message=f"Scanning… {plural(progress['files'], 'file')}")
                return True

            return jobs.catalogue.write(change)

        for root in roots:
            path = Path(root["locator"])
            if root["kind"] == "web":
                found.append(Found(root["ordinal"], Path(), root["locator"], address=root["locator"]))
            elif root["kind"] == "file":
                found.append(Found(root["ordinal"], path, path.name))
            elif not self.walk(root["ordinal"], path, bool(options["flat"]), found, progress, report):
                return
        if any(item.address for item in found):
            if not report():
                return
            self.download_all(job_no, [item for item in found if item.address])
        seen: dict[str, Found] = {}
        progress["files"] = 0
        converters = Converters.now(options["model"])
        for item in found:
            if item.state == "planned":
                self.examine(item, filters, options, seen, converters)
                progress["files"] += 1
                if progress["files"] % PROGRESS_EVERY == 0 and not report():
                    return
        self.decide_all(jobs, found, bool(options["again"]), bool(options["collection"]))
        server = served_by(converters, [item.route for item in found if item.state == "planned"])

        def write(db: sqlite3.Connection) -> None:
            if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] != "scanning":
                return
            db.execute("UPDATE library_add_options SET service_url = ? WHERE job_no = ?", (server, job_no))
            save_choice(db, "library_add_options", job_no, converters)
            for ordinal, item in enumerate(found, 1):
                add_item(db, job_no, ordinal, item.state, item.reason, item.code)
                db.execute(
                    "INSERT INTO library_add_items (job_no, ordinal, root, locator, relative_path, bytes, modified, "
                    "sha256, format, route, expected_asset, expected, download, final_url, content_type, pages) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (job_no, ordinal, item.root, item.address or str(item.locator), item.relative, item.bytes,
                     item.modified, item.sha256, item.format, item.route, item.expected_asset, item.expected,
                     str(item.locator) if item.address and item.locator != Path() else None, item.final_url,
                     item.content_type, item.pages))
            change_job(db, job_no, message=None)

        jobs.catalogue.write(write)

    def download_all(self, job_no: int, items: list[Found]) -> None:
        """Downloads the addresses, at most 4 at a time, each into a folder of staging/ that waits for Start. The
        file gets the extension of its format: by the content type, else by its name, else by its first bytes."""
        async def fetch(client: httpx.AsyncClient, limit: asyncio.Semaphore, item: Found) -> None:
            folder = self.assets.staging / f"{DOWNLOADS}{job_no}_{item.root}"
            folder.mkdir(parents=True, exist_ok=True)
            async with limit:
                try:
                    got = await download(client, item.address, folder / "download")
                except DocumentError as error:
                    item.skip("download_failed", f"Could not be downloaded: {error}")
                    return
            item.final_url, item.content_type = got.final_url, got.content_type
            suffix, why = formats.download_suffix(got.content_type, got.name)
            if why:
                item.locator = got.path
                item.skip("unclear_format", f"The format is not clear: {why}.")
                return
            name = got.name if not suffix or got.name.lower().endswith(f".{suffix}") else f"{Path(got.name).stem}.{suffix}"
            item.locator = got.path.rename(folder / name)

        async def fetch_all() -> None:
            limit = asyncio.Semaphore(MAX_DOWNLOADS)
            async with httpx.AsyncClient() as client:
                await asyncio.gather(*(fetch(client, limit, item) for item in items))

        asyncio.run(fetch_all())

    def tidy(self, jobs: Jobs) -> None:
        """Moves the downloads and the originals of finished jobs (library_add and library_reconvert) to the trash.
        Runs when something is added, and when the app starts."""
        with jobs.catalogue.reading() as db:
            finished = {row[0] for row in db.execute(
                f"SELECT job_no FROM jobs WHERE state IN ({', '.join('?' for _ in FINISHED)})", FINISHED)}
        for prefix in (DOWNLOADS, "reconvert_"):
            for folder in self.assets.staging.glob(f"{prefix}*"):
                number = folder.name.removeprefix(prefix).partition("_")[0]
                if number.isdigit() and int(number) in finished:
                    self.assets.discard_staged(folder, "")

    def walk(self, root: int, folder: Path, flat: bool, found: list[Found], progress: dict[str, int], report: Any) -> bool:
        """Adds the files below a folder, in name order. False when the job was cancelled."""
        home = paths.home().resolve()
        pending = [folder]
        counted = 0
        while pending:
            current = pending.pop()
            try:
                with os.scandir(current) as listing:
                    entries = sorted(listing, key=lambda entry: entry.name)
            except OSError:
                found.append(Found(root, current, str(current.relative_to(folder)) or ".").skip(
                    "unreadable", "This folder can't be read."))
                continue
            folders = []
            for entry in entries:
                path = Path(entry.path)
                relative = str(path.relative_to(folder))
                if len(found) >= MAX_FILES:
                    found.append(Found(root, path, relative).skip("too_many", "The scan stops at 50,000 files."))
                    return True
                try:
                    is_folder = entry.is_dir(follow_symlinks=False)
                    linked_folder = entry.is_symlink() and entry.is_dir()
                except OSError:
                    is_folder = linked_folder = False
                if entry.name.startswith(".") and not entry.name.startswith(LOCK_PREFIXES):
                    found.append(Found(root, path, relative).skip(
                        "hidden", "Hidden folder." if is_folder or linked_folder else "Hidden file."))
                elif is_folder:
                    if entry.name in SKIPPED_FOLDERS:
                        found.append(Found(root, path, relative).skip("hidden", "A folder of programs."))
                    elif inside(path.resolve(), home):
                        found.append(Found(root, path, relative).skip("data_home", "The data of Earth Explorer."))
                    elif not flat:
                        folders.append(path)
                elif linked_folder:
                    found.append(Found(root, path, relative).skip("not_regular", "A link to a folder is not followed."))
                else:
                    found.append(Found(root, path, relative))
                counted += 1
                if counted % PROGRESS_EVERY == 0:
                    progress["files"] = counted
                    if not report():
                        return False
            pending.extend(reversed(folders))
        return True

    def examine(self, item: Found, filters: dict[str, set[str]], options: sqlite3.Row, seen: dict[str, Found],
                converters: Converters) -> None:
        """The format, size, route and SHA-256 of one file. A file without a converter is not skipped here: its
        content may be in the library already, and a link needs no converter (decide_all)."""
        name = item.locator.name
        if name.startswith(LOCK_PREFIXES) or name.lower().endswith(PARTIAL):
            item.skip("partial", "Another program is writing this file.")
            return
        try:
            info = item.locator.stat()
        except OSError:
            item.skip("unreadable", "This file can't be read.")
            return
        if not stat.S_ISREG(info.st_mode):
            item.skip("not_regular", "Not a regular file.")
            return
        item.bytes = info.st_size
        item.modified = datetime.fromtimestamp(info.st_mtime, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        if info.st_size > MAX_FILE_BYTES:
            item.skip("too_large", "Over 500 MB.")
            return
        try:
            detected = formats.detect(item.locator)
        except OSError:
            item.skip("unreadable", "This file can't be read.")
            return
        item.format = detected.format
        if not detected.format:
            item.skip("unsupported", f"Not supported: {detected.reason}.")
            return
        if (filters["only"] and detected.format not in filters["only"]) or detected.format in filters["skip"]:
            item.skip("excluded", "Left out by --only or --skip.")
            return
        item.route, item.no_converter = route_for(detected.format, options["via"], converters)
        if item.route:
            item.pages = page_count(item.locator, detected.format)
        try:
            item.sha256 = digest(item.locator)
        except OSError:
            item.skip("unreadable", "This file can't be read.")
            return
        # Two copies in the same scan: the second is linked to the document that the first becomes.
        first = seen.setdefault(item.sha256, item)
        if first is not item and not options["again"]:
            item.route, item.expected, item.first = "link", "link", first

    def decide_all(self, jobs: Jobs, found: list[Found], again: bool, collection: bool) -> None:
        """What each file would do, as the library is now. The store decides again when it saves. With a collection,
        an unchanged file is not converted, but put in the collection. Only a file that must be converted needs a
        converter."""
        with jobs.catalogue.reading() as db:
            for item in found:
                if item.state != "planned":
                    continue
                if item.expected == "link":
                    if not (item.first and item.first.code == "no_converter"):
                        continue
                    # Its first copy is not converted: it is decided on its own, as if it were the first.
                    item.route, item.expected, item.first = None, None, None
                decision = sources.decide(db, "web" if item.address else "file", item.address or str(item.locator),
                                          item.sha256, again)
                item.expected, item.expected_asset = decision.expected, decision.asset_id
                title = decision.title or "a document"
                if decision.expected == "unchanged" and collection:
                    item.route, item.reason = "link", "Unchanged: only put in the collection."
                elif decision.expected == "unchanged":
                    item.skip("unchanged", "Unchanged since it was added.")
                elif decision.expected == "trash":
                    item.skip("in_trash", f"“{title}” is in the trash. Restore it, or add it with --again.")
                elif decision.expected == "link":
                    item.route, item.reason = "link", f"Already in the library as “{title}”."
                if item.state == "planned" and not item.route:
                    item.skip("no_converter", item.no_converter or "No converter can read this format.")

    # The overview

    def overview(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any]:
        options = self.options(db, job_no)
        rows = db.execute("""
            SELECT i.format, i.route, i.expected, i.selected, j.state, j.error_code, i.relative_path, i.bytes, i.pages
            FROM library_add_items i JOIN job_items j ON j.job_no = i.job_no AND j.ordinal = i.ordinal
            WHERE i.job_no = ?""", (job_no,)).fetchall()
        roots = [row[0] for row in db.execute(
            "SELECT given FROM library_add_roots WHERE job_no = ? ORDER BY ordinal", (job_no,))]
        # The check boxes: each format that a converter can read, with its count, also when it is not selected.
        choosable = Counter((row["format"], row["route"]) for row in rows
                            if row["route"] and row["route"] != "link" and row["error_code"] in (None, "not_selected"))
        selected = {row["format"]: bool(row["selected"]) for row in rows if row["route"]}
        to_do = [row for row in rows if row["state"] != "skipped"]
        by_route: dict[str, Counter] = {}
        for row in to_do:
            by_route.setdefault(row["route"], Counter())[row["format"]] += 1
        expected = Counter(row["expected"] for row in to_do)
        skipped = Counter(row["error_code"] for row in rows if row["state"] == "skipped")
        unsupported = Counter(Path(row["relative_path"]).suffix.lower() or "no extension" for row in rows
                              if row["error_code"] == "unsupported")
        converting = sum(count for route, counts in by_route.items() if route != "link" for count in counts.values())
        lines = [f"{plural(converting, 'file')} to convert" + (":" if converting else ".")]
        for route, counts in by_route.items():
            if route == "link":
                continue
            names = ", ".join(f"{count:,} {formats.describe(name)['name']}" for name, count in counts.most_common())
            preset = route_model(route, options["model"], list(counts))
            lines.append(f"· {names}: {route_text(route, options['service_url'], saved_choice(options), preset)}")
        lines += pages_line(to_do, options)
        lines += model_problem_line(options, rows)
        changes = [plural(expected[name], *words_for) for name, words_for in (
            ("new", ("new document", "new documents")), ("version", ("new version", "new versions")),
            ("split", ("changed copy: becomes a new document", "changed copies: become new documents")),
        ) if expected[name]]
        if changes:
            lines.append(" · ".join(changes))
        linked = expected["link"]
        if linked:
            lines.append(f"{plural(linked, 'file')} already in the library from another place: "
                         f"linked to {'it' if linked == 1 else 'them'}.")
        if expected["unchanged"]:
            lines.append(f"{plural(expected['unchanged'], 'file')} unchanged: only put in the collection.")
        if skipped:
            parts = []
            for code, count in skipped.most_common():
                text = f"{count:,} {SKIPPED.get(code, code or 'other')}"
                if code == "unsupported":
                    text += " (" + ", ".join(f"{number:,} {suffix}" for suffix, number in unsupported.most_common(4)) + \
                        (", …" if len(unsupported) > 4 else "") + ")"
                parts.append(text)
            lines.append("Skipped: " + ", ".join(parts) + ".")
        if options["collection"]:
            lines.append(f"Collection: {options['collection']}")
        # What the items did, for the line at the end: new, version, split, link, unchanged or trash.
        outcomes = dict(db.execute("SELECT outcome, count(*) FROM library_add_items WHERE job_no = ? "
                                   "AND outcome IS NOT NULL GROUP BY outcome", (job_no,)).fetchall())
        return {
            "lines": lines, "roots": roots, "dry_run": bool(options["dry_run"]), "via": options["via"],
            "outcomes": outcomes, "model": model_overview(options),
            "again": bool(options["again"]), "collection": options["collection"],
            "bytes": sum(row["bytes"] or 0 for row in to_do),
            "formats": [{**formats.describe(name), "count": count, "route": route, "selected": selected.get(name, True)}
                        for (name, route), count in sorted(choosable.items(), key=lambda pair: -pair[1])],
        }

    def select(self, jobs: Jobs, job_no: int, selection: Any) -> int:
        """A change of the overview: {"formats": {"docx": false, …}} (the check boxes), or {"collection": name}
        (empty for none). Returns the new revision."""
        if isinstance(selection, dict) and set(selection) == {"collection"}:
            return self.choose_collection(jobs, job_no, selection["collection"])
        formats_chosen = selection.get("formats") if isinstance(selection, dict) else None
        if not isinstance(formats_chosen, dict) or not formats_chosen or not all(
                isinstance(name, str) and type(value) is bool for name, value in formats_chosen.items()):
            raise AppError("Choose formats, such as {\"formats\": {\"docx\": false}}, or a collection.")

        def change(db: sqlite3.Connection) -> None:
            for name, chosen in formats_chosen.items():
                ordinals = [row[0] for row in db.execute(
                    "SELECT ordinal FROM library_add_items WHERE job_no = ? AND format = ? AND route IS NOT NULL",
                    (job_no, name))]
                if not ordinals:
                    raise AppError(f"This job has no {name} files to choose.")
                marks = ", ".join("?" for _ in ordinals)
                db.execute(f"UPDATE library_add_items SET selected = ? WHERE job_no = ? AND ordinal IN ({marks})",
                           (int(chosen), job_no, *ordinals))
                if chosen:
                    db.execute(f"UPDATE job_items SET state = 'planned', reason = NULL, error_code = NULL, updated = ? "
                               f"WHERE job_no = ? AND error_code = 'not_selected' AND ordinal IN ({marks})",
                               (now(), job_no, *ordinals))
                else:
                    db.execute(f"UPDATE job_items SET state = 'skipped', reason = 'Not selected.', "
                               f"error_code = 'not_selected', updated = ? "
                               f"WHERE job_no = ? AND state = 'planned' AND ordinal IN ({marks})", (now(), job_no, *ordinals))

        return jobs.change_overview(job_no, change)

    def choose_collection(self, jobs: Jobs, job_no: int, name: Any) -> int:
        """The collection of the overview. Unchanged files are then put in it, or skipped again without one."""
        name = checked_name(name) if name not in (None, "") else None

        def change(db: sqlite3.Connection) -> None:
            db.execute("UPDATE library_add_options SET collection = ? WHERE job_no = ?", (name, job_no))
            unchanged = [row[0] for row in db.execute(
                "SELECT ordinal FROM library_add_items WHERE job_no = ? AND expected = 'unchanged'", (job_no,))]
            marks = ", ".join("?" for _ in unchanged)
            if not unchanged:
                return
            db.execute(f"UPDATE library_add_items SET route = ? WHERE job_no = ? AND ordinal IN ({marks})",
                       ("link" if name else None, job_no, *unchanged))
            if name:
                db.execute(f"UPDATE job_items SET state = 'planned', reason = 'Unchanged: only put in the collection.', "
                           f"error_code = NULL, updated = ? WHERE job_no = ? AND ordinal IN ({marks})",
                           (now(), job_no, *unchanged))
            else:
                db.execute(f"UPDATE job_items SET state = 'skipped', reason = 'Unchanged since it was added.', "
                           f"error_code = 'unchanged', updated = ? WHERE job_no = ? AND ordinal IN ({marks})",
                           (now(), job_no, *unchanged))

        return jobs.change_overview(job_no, change)

    def describe_items(self, db: sqlite3.Connection, job_no: int, ordinals: list[int]) -> dict[int, dict[str, Any]]:
        if not ordinals:
            return {}
        marks = ", ".join("?" for _ in ordinals)
        described = {}
        for row in db.execute(f"SELECT * FROM library_add_items WHERE job_no = ? AND ordinal IN ({marks})",
                              (job_no, *ordinals)):
            # The route is in the overview, for each format: a row says what differs from file to file.
            parts = [formats.describe(row["format"])["name"] if row["format"] else None,
                     plural(row["pages"], "page") if row["pages"] else None,
                     size_text(row["bytes"]) if row["bytes"] is not None else None,
                     "already in the library" if row["route"] == "link" else None]
            described[row["ordinal"]] = {
                # The path below its root (or the address) for the app; the name only for a model.
                "label": row["relative_path"], "name": last_name(row["relative_path"]),
                "detail": " · ".join(part for part in parts if part), "format": row["format"], "pages": row["pages"],
                **({"asset": f"{row['result_asset'][:8]}_v{row['result_number']}", "asset_id": row["result_asset"],
                    "version": row["result_number"], "outcome": row["outcome"]}
                   if row["result_asset"] and row["result_number"] else {}),
            }
        return described

    # Doing one item

    def item_row(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> sqlite3.Row:
        return db.execute("SELECT * FROM library_add_items WHERE job_no = ? AND ordinal = ?", (job_no, ordinal)).fetchone()

    def lane(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> str:
        """A link runs beside the conversions. A second copy in the same job waits for its first copy (ready)."""
        row = self.item_row(db, job_no, ordinal)
        if row["route"] == "service":
            return "service"
        return "default" if row["route"] == "link" else "worker"

    @staticmethod
    def first_copy(db: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row | None:
        """For a second copy of a file in the same job: the first copy, which becomes its document. A link to a
        document that was there before has none."""
        if row["route"] != "link" or row["expected_asset"]:
            return None
        return db.execute("""
            SELECT f.relative_path, j.state FROM library_add_items f
            JOIN job_items j ON j.job_no = f.job_no AND j.ordinal = f.ordinal
            WHERE f.job_no = ? AND f.sha256 = ? AND f.ordinal < ? ORDER BY f.ordinal LIMIT 1""",
            (row["job_no"], row["sha256"], row["ordinal"])).fetchone()

    def ready(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> bool:
        """A second copy waits until its first copy ended, also when the two are in different lanes (review L11)."""
        first = self.first_copy(db, self.item_row(db, job_no, ordinal))
        return not first or first["state"] not in ("planned", *OPEN_ITEMS)

    def worker_of(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> str:
        route = self.item_row(db, job_no, ordinal)["route"]
        return route if route in ("app_models", "service") else "app"

    def stop(self, item: Item) -> None:
        with self.lock:
            if self.converting == (item.job_no, item.ordinal):
                self.worker.end()

    def record(self, item: Item, outcome: str, asset: dict[str, Any] | None, version: dict[str, Any] | None) -> None:
        """What the item did; and with --collection, its document goes in the collection, with its path."""
        number = version.get("number") if version else None
        self.assets.catalogue.write(lambda db: db.execute(
            "UPDATE library_add_items SET outcome = ?, result_asset = ?, result_number = ? WHERE job_no = ? AND ordinal = ?",
            (outcome, asset["id"] if asset else None, number, item.job_no, item.ordinal)))
        with self.assets.catalogue.reading() as db:
            collection = self.options(db, item.job_no)["collection"]
            path = self.item_row(db, item.job_no, item.ordinal)["relative_path"]
        if collection and asset:
            self.collections.add(collection, [asset["id"]], path=path, job=item.job_no, create=True)

    def convert_item(self, jobs: Jobs, item: Item, table: str, row: sqlite3.Row, source: Path,
                     web_page: bool, sha256: str | None = None) -> tuple[Path, dict[str, Any]]:
        """Converts one item by its route: in the worker, or on Docling Serve. Returns the staged folder with the
        DCLX, and what the version records. A failure moves the folder to the trash, and raises ItemFailed.
        sha256: what the file must be; Docling Serve then gets a checked copy."""
        model = None if row["route"] == "service" else self.model_for(jobs, item, table, row["format"])
        folder = self.assets.stage_document()
        try:
            if row["route"] == "service":
                details = self.convert_on_serve(jobs, item, table, row, source, folder, sha256)
            else:
                details = self.convert_in_worker(item, row["format"], source, folder, web_page, model, row["pages"])
        except BaseException:
            self.assets.discard_staged(folder, "failed_")
            raise
        if item.stopped.is_set():
            self.assets.discard_staged(folder, "stopped_")
            raise ItemFailed("Stopped.", "stopped")
        return folder, details

    def model_for(self, jobs: Jobs, item: Item, table: str, format_name: str | None) -> dict[str, str] | None:
        """The model that Start approved for a PDF or an image, after the installation that it needs; None for the
        standard pipeline. ItemFailed when the job's model can't run: never the standard pipeline in its place."""
        if formats.GROUP_OF.get(format_name) != formats.PAGES:
            return None
        options_table = table.replace("_items", "_options")
        with jobs.catalogue.reading() as db:
            options = db.execute(f"SELECT * FROM {options_table} WHERE job_no = ?", (item.job_no,)).fetchone()
        if not options["model"]:
            return None
        if options["model_engine"]:
            options = self.install_engine(jobs, item, options_table)
        model = saved_choice(options)
        if not model:
            raise ItemFailed(options["model_problem"] or f"{options['model']} can't run on this computer.",
                             "no_model", review=True)
        return model

    def install_engine(self, jobs: Jobs, item: Item, table: str) -> sqlite3.Row:
        """Installs the group vlm once for the job, before its first conversion with the model (plan of Docling's
        models, §3.2), while no conversion runs. If MLX can't be installed, the transformers weights of the scan stand
        in; else the items with the model need review. Returns the options as they are then.

        An engine that the scan found installed is checked once for the job too: it must import in a new process, as
        the worker will import it. One that doesn't is installed as if the scan had found none (implementation review
        3)."""
        key = table, item.job_no

        def read() -> sqlite3.Row:
            with jobs.catalogue.reading() as db:
                return db.execute(f"SELECT * FROM {table} WHERE job_no = ?", (item.job_no,)).fetchone()

        with self.installing:
            options = read()
            engine, needed = options["model_engine"], options["model_needs"]
            if not engine or key in self.engine_checked:
                return options
            why = self.install_failed.get(key)
            # What imports in a new process, as the worker will: a package that is there can still fail to import.
            ready = why is None and vlm_models.version_at_least(vlm_models.checked_version(engine), needed)
            if ready and not options["model_install"]:
                self.engine_checked.add(key)
                return options
            if why is None and not ready:
                if item.stopped.is_set():
                    raise ItemFailed("Stopped.", "stopped")
                jobs.catalogue.write(lambda db: change_job(
                    db, item.job_no, message=f"Installing {vlm_models.DISTRIBUTIONS[engine]}…"))
                with self.worker.lock:
                    # The worker restarts with the new packages.
                    self.worker.end()
                    why = vlm_models.install(engine, needed)
            name = vlm_models.DISTRIBUTIONS[engine]
            if why is None:
                self.engine_checked.add(key)
                values: dict[str, Any] = {"model_install": 0}
                # Done: "Installing …" goes away, as a success needs no line of its own.
                message = None
            elif options["model_fallback_repo"] and engine == "mlx":
                values = {"model_install": 0, "model_engine": "transformers", "model_repo": options["model_fallback_repo"],
                          "model_revision": options["model_fallback_revision"], "model_needs": None}
                message = f"{name} could not be installed, so {options['model']} runs with transformers, slower. {why}"
            else:
                self.install_failed[key] = why
                raise ItemFailed(f"{name} could not be installed, and {options['model']} needs it. {why} Run "
                                 f"{vlm_models.SETUP} {options['model']}, then retry the job.", "no_model", review=True)

            def save(db: sqlite3.Connection) -> None:
                db.execute(f"UPDATE {table} SET {', '.join(f'{column} = ?' for column in values)} WHERE job_no = ?",
                           (*values.values(), item.job_no))
                change_job(db, item.job_no, message=message[:500] if message else None)

            jobs.catalogue.write(save)
            return read()

    def convert_in_worker(self, item: Item, format_name: str, source: Path, folder: Path, web_page: bool,
                          model: dict[str, str] | None = None, pages: int | None = None) -> dict[str, Any]:
        with self.lock:
            self.converting = (item.job_no, item.ordinal)
        try:
            if model:
                return self.worker.convert(source, format_name, folder / "document.dclx",
                                           vlm_models.seconds_for(model, pages), model=model,
                                           memory_limit=vlm_models.memory_limit(model, self.worker.memory_limit))
            return self.worker.convert(source, format_name, folder / "document.dclx",
                                       TIME_LIMITS.get(format_name, TIME_LIMIT), web_page=web_page)
        except WorkerStopped as error:
            if item.stopped.is_set():
                raise ItemFailed("Stopped.", "stopped") from None
            raise ItemFailed(str(error), "worker_stopped", worker_stopped=True) from None
        except ConversionFailed as error:
            # The weights of the model that Start approved are gone: as a changed file, it needs review.
            if error.code == "model_changed":
                raise ItemFailed(str(error), "model_changed", review=True) from None
            raise ItemFailed(str(error), "docling") from None
        finally:
            with self.lock:
                self.converting = None

    def convert_on_serve(self, jobs: Jobs, item: Item, table: str, row: sqlite3.Row, source: Path,
                         folder: Path, sha256: str | None = None) -> dict[str, Any]:
        """Sends the file to Docling Serve, saves the task id at once, waits for the result, and writes the DCLX
        with the original inside. After a restart, the saved task is asked for again. With sha256, a checked copy is
        sent and kept as the original, never the file itself (review L1)."""
        from earth_explorer.converter import ConversionError, wrap_document

        config = services.docling_serve()
        if not config:
            raise ItemFailed("Docling Serve is off, or its address changed and is not approved. Turn it on in "
                             "/services, then retry the job.", "service_off")
        url, key = config
        # Only to the server that the overview named, and that you approved with Start (review L2).
        with jobs.catalogue.reading() as db:
            approved, model = db.execute(
                f"SELECT service_url, model FROM {table.removesuffix('_items')}_options WHERE job_no = ?",
                (item.job_no,)).fetchone()
        # The job's model, for PDFs and images: the server is asked for the preset, never its own default.
        preset = model if formats.GROUP_OF.get(row["format"]) == formats.PAGES else None
        if not approved:
            raise ItemFailed("This job was planned before the app kept the approved address of Docling Serve. The file "
                             "was not sent. Add it again to see the address in an overview.", "service_unapproved",
                             review=True)
        if approved != url:
            raise ItemFailed(
                f"Docling Serve's address changed after the overview: it was {host_of(approved)}, and it is "
                f"{host_of(url)} now. The file was not sent. Add it again to send it to the new address.",
                "service_changed", review=True)

        def save_task(task: str | None, sending: bool = False) -> None:
            jobs.catalogue.write(lambda db: db.execute(
                f"UPDATE {table} SET service_task = ?, service_url = ?, service_sending = ? WHERE job_no = ? AND ordinal = ?",
                (task, url if task else None, int(sending), item.job_no, item.ordinal)))

        task = row["service_task"] if row["service_url"] == url else None
        if not task and row["service_sending"]:
            raise ItemFailed(UNCERTAIN_UPLOAD, "service_sending", review=True)
        # Docling's JSON, and the checked copy, wait in a folder of their own, which goes to the trash: only the DCLX
        # is published.
        result_folder = self.assets.stage_document()
        try:
            if sha256:
                copy = result_folder / source.name
                copy_checked(source, copy, sha256)
                source = copy
            with DoclingServe(url, key) as client:
                for attempt in range(2):
                    if not task:
                        # Checked again before each upload, also after the server forgot a saved task: it may have
                        # changed since the overview, and may name the field otherwise (implementation review 4).
                        field = "vlm_pipeline_preset"
                        if preset:
                            try:
                                field = client.model_field(preset)
                            except Rejected as error:
                                raise ItemFailed(f"Docling Serve at {host_of(url)} does not take --model {preset} any "
                                                 f"more: {error} The file was not sent.", "docling_serve",
                                                 review=True) from None
                        with jobs.side_effect(item):
                            save_task(None, sending=True)
                            try:
                                task = client.submit(source, preset, field)
                            except (NotSent, Rejected):
                                save_task(None)
                                raise
                            except Exception as error:
                                # A lost or malformed reply cannot establish whether the server accepted the file.
                                raise ItemFailed(UNCERTAIN_UPLOAD, "service_sending", review=True) from error
                            save_task(task)
                    try:
                        seconds = (vlm_models.serve_seconds(preset, row["pages"]) if preset
                                   else TIME_LIMITS.get(row["format"], TIME_LIMIT))
                        client.wait(task, seconds, item.stopped)
                        if item.stopped.is_set():
                            raise ItemFailed("Stopped.", "stopped")
                        result = client.result(task, result_folder / "docling.json")
                        break
                    except TaskGone:
                        # The server forgot the task, such as after its restart: send the file again, once.
                        task = None
                        save_task(None)
                        if attempt:
                            raise
                try:
                    version = client.version()
                except ServeError:
                    version = None
            details = wrap_document(result_folder / "docling.json", source, folder / "document.dclx")
        except ServeUnreachable as error:
            raise ItemFailed(f"{error} It is tried again later.", "service_unreachable", retry=True) from None
        except ServeError as error:
            raise ItemFailed(str(error), "docling_serve") from None
        except ConversionError as error:
            raise ItemFailed(str(error), "docling_serve") from None
        finally:
            self.assets.discard_staged(result_folder, "serve_")
        # What was asked for (§3.6): the result does not say which pipeline, model, weights or engine ran.
        asked = {"pipeline": "vlm", "model": preset, "reported": "request"} if preset else {}
        return {**details, **result, "docling": version, "endpoint": url, **asked}

    @staticmethod
    def check_file(kind: str, path: Path, row: sqlite3.Row) -> None:
        """The file is there, a file, and has the size and SHA-256 that the scan saw."""
        try:
            info = path.stat()
        except OSError:
            if kind == "web":
                raise ItemFailed("Its download is not there any more. Add the address again.", "gone") from None
            raise ItemFailed("The file is not there any more.", "gone") from None
        if not stat.S_ISREG(info.st_mode) or info.st_size != row["bytes"] or digest(path) != row["sha256"]:
            raise ItemFailed(CHANGED, "changed", review=True)

    def run(self, jobs: Jobs, item: Item) -> None:
        with jobs.catalogue.reading() as db:
            row = self.item_row(db, item.job_no, item.ordinal)
            options = self.options(db, item.job_no)
            again = bool(options["again"])
        if options["collection"] and item.attempts > 1:
            saved = self.assets.saved_by(item.operation_id)
            if saved:
                with jobs.side_effect(item):
                    self.record(item, row["outcome"] or ("new" if saved[1]["number"] == 1 else "version"), *saved)
                return
        locator = row["locator"]
        # An address was downloaded by the scan.
        kind, path = ("web", Path(row["download"])) if row["download"] else ("file", Path(locator))
        # Before anything changes, the file must be what the scan saw and you started (review L4).
        self.check_file(kind, path, row)
        # The same content may be in the library now, such as from an earlier copy in this job: then only link.
        with jobs.side_effect(item):
            decision = self.assets.link_source(kind, locator, row["sha256"], again)
            with jobs.catalogue.reading() as db:
                first = self.first_copy(db, row)
            # A second copy whose first copy failed is not converted in its place: "new" and "split" change nothing.
            if first and first["state"] != "done" and decision.expected in ("new", "split"):
                raise ItemFailed(f"Its first copy in this job, {last_name(first['relative_path'])}, was not added.",
                                 "first_copy_failed")
            if decision.expected in ("link", "unchanged"):
                found = self.assets.read(decision.asset_id)
                self.record(item, decision.expected, found, found["versions"][-1] if found else None)
                return
        if decision.expected == "trash":
            raise ItemFailed("Its document went to the trash after the scan. Restore it, or add it with --again.",
                             "in_trash", review=True)
        if row["route"] == "link":
            # Planned as a link, but the library changed since the scan: it must be converted now. Only in the app:
            # Start approved no Docling Serve for it.
            route, why = route_for(row["format"], "app", Converters.saved(options))
            if route not in ("app", "app_models", "keep"):
                raise ItemFailed(f"It was planned as a link, but now it must be converted, and Docling in the app "
                                 f"can't. {why or ''}".strip(), "no_converter")
        folder, details = self.convert_item(jobs, item, "library_add_items", row, path, web_page=kind == "web",
                                            sha256=row["sha256"])
        # The original inside the DCLX is what was converted: it must be what the scan saw, and you started. Docling in
        # the app reads the file itself, so a change after check_file is found here, before it is saved.
        if details.get("original_sha256") != row["sha256"]:
            self.assets.discard_staged(folder, "changed_")
            # Only a file that differs now changed; else the converter answered for another file, and it is converted
            # again by a new worker.
            self.check_file(kind, path, row)
            self.worker.end()
            raise ItemFailed("The converter's answer was not for this file. It is converted again.", "worker_mixup",
                             worker_stopped=True)
        details.update(format=row["format"], converter="import" if row["route"] == "keep" else row["route"],
                       job_no=item.job_no, ordinal=item.ordinal)
        if kind == "web":
            details["url"] = row["final_url"]
        try:
            with jobs.side_effect(item):
                try:
                    decision, asset, version = self.assets.publish_source(kind, locator, folder, details,
                                                                          item.operation_id, again)
                except PartialNotSaved as error:
                    raise ItemFailed(str(error), "partial") from None
                if decision.expected == "trash":
                    raise ItemFailed("Its document went to the trash after the scan. Restore it, or add it with "
                                     "--again.", "in_trash", review=True)
                self.record(item, decision.expected, asset, version)
        except ItemFailed:
            if folder.exists():
                self.assets.discard_staged(folder, "stopped_")
            raise


RECONVERT = "library_reconvert"
EXTRACTED = "reconvert_"


def converted_with(jobs: Jobs, asset_id: str, sha256: str, choice: vlm_models.Choice) -> int | None:
    """The latest version of a document that this model made from the same original, fully (plan of Docling's models,
    §3.7): the same preset, weights and engine, as another engine can give other output. An unknown revision never
    matches. None when there is none, and the version must be converted."""
    with jobs.catalogue.reading() as db:
        found = db.execute("""
            SELECT c.number FROM conversions c
            JOIN acquisitions a ON a.asset_id = c.asset_id AND a.number = c.number
            JOIN versions v ON v.asset_id = c.asset_id AND v.number = c.number
            WHERE c.asset_id = ? AND v.state = 'live' AND a.original_sha256 = ? AND c.status = 'success'
              AND c.pipeline = 'vlm' AND c.model = ? AND c.model_repo = ? AND c.model_revision = ? AND c.engine = ?
            ORDER BY c.number DESC LIMIT 1""",
            (asset_id, sha256, choice.preset, choice.repo, choice.revision, choice.engine)).fetchone()
    return found[0] if found else None


class LibraryReconvert:
    """The kind library_reconvert: converts the original inside a document's DCLX again, into a new version. It
    shares the worker of library_add, so that one Docling runs."""

    def __init__(self, adding: LibraryAdd) -> None:
        self.adding = adding
        self.assets = adding.assets
        self.kind = Kind(
            RECONVERT, "Convert again", ("document", "documents"), self.plan, self.run,
            lane=self.lane, overview=self.overview, stop=adding.stop,
            worker=self.worker_of, describe_items=self.describe_items, restore_result=restore_publication,
            before_retry=partial(adding.before_retry, RECONVERT),
            progress=partial(job_progress, "library_reconvert_items",
                             "(SELECT title FROM assets a WHERE a.asset_id = i.asset_id)"),
        )

    def create(self, jobs: Jobs, payload: dict[str, Any], session_id: str | None = None) -> int:
        via = payload.get("via")
        if via not in (None, "app", "service"):
            raise AppError("--via is app or service.")
        model = read_model(payload)
        again = payload.get("again", False)
        if type(again) is not bool:
            raise AppError("again is true or false.")
        found = self.assets.named_documents(payload.get("ids"), payload.get("version"))
        chosen = [(asset, numbers[-1]) for asset, numbers in found]
        self.adding.tidy(jobs)
        title = chosen[0][0]["title"] if len(chosen) == 1 else f"{chosen[0][0]['title']} and {plural(len(chosen) - 1, 'more', 'more')}"

        def setup(db: sqlite3.Connection, job_no: int) -> None:
            db.execute("INSERT INTO library_reconvert_options (job_no, via, model, again) VALUES (?, ?, ?, ?)",
                       (job_no, via, model, int(again)))
            for ordinal, (asset, number) in enumerate(chosen, 1):
                add_item(db, job_no, ordinal)
                db.execute("INSERT INTO library_reconvert_items (job_no, ordinal, asset_id, number) VALUES (?, ?, ?, ?)",
                           (job_no, ordinal, asset["id"], number))

        return jobs.create(RECONVERT, title[:300], session_id, setup)

    def plan(self, jobs: Jobs, job_no: int) -> None:
        """Takes each original out of its DCLX, and finds its format and converter."""
        with jobs.catalogue.reading() as db:
            via, model, again = db.execute("SELECT via, model, again FROM library_reconvert_options WHERE job_no = ?",
                                           (job_no,)).fetchone()
            rows = db.execute("SELECT * FROM library_reconvert_items WHERE job_no = ? ORDER BY ordinal",
                              (job_no,)).fetchall()
        from earth_explorer.converter import ConversionError, extract_original, file_digest

        converters = Converters.now(model)
        results = []
        for row in rows:
            asset = self.assets.read(row["asset_id"])
            version = next((item for item in (asset or {}).get("versions", []) if item["number"] == row["number"]), None)
            if not version:
                results.append((row["ordinal"], "skipped", "in_trash", "It went to the trash.", None, None, None, None))
                continue
            folder = self.assets.staging / f"{EXTRACTED}{job_no}_{row['ordinal']}"
            folder.mkdir(parents=True, exist_ok=True)
            try:
                original = extract_original(self.assets.document_path(asset, version), folder)
                detected = formats.detect(original)
                sha256, _ = file_digest(original)
            except (ConversionError, OSError) as error:
                results.append((row["ordinal"], "skipped", "unreadable", str(error)[:300], None, None, None, None))
                continue
            with jobs.catalogue.reading() as db:
                acquired = db.execute("SELECT original_sha256 FROM acquisitions WHERE asset_id = ? AND number = ?",
                                      (row["asset_id"], row["number"])).fetchone()
            known = acquired[0] if acquired else None
            if sha256 != known:
                # Added as a DCLX: the DCLX is the original, and the file inside it is not.
                results.append((row["ordinal"], "skipped", "no_converter",
                                "It was added as a DCLX: there is nothing to convert again.", None, None, str(original),
                                None))
                continue
            if not detected.format:
                results.append((row["ordinal"], "skipped", "unsupported", f"Not supported: {detected.reason}.",
                                None, None, str(original), None))
                continue
            route, reason = route_for(detected.format, via, converters)
            state, code = ("planned", None) if route else ("skipped", "no_converter")
            earlier = (converted_with(jobs, row["asset_id"], sha256, converters.choice)
                       if route == "app_models" and converters.choice and not again else None)
            if earlier:
                state, code, reason = ("skipped", "converted", f"Version {earlier} was converted with this model "
                                       "from the same original. Add --again to convert it anyway.")
            results.append((row["ordinal"], state, code, reason, detected.format, route, str(original),
                            page_count(original, detected.format) if route else None))

        server = served_by(converters, [result[5] for result in results if result[1] == "planned"])

        def write(db: sqlite3.Connection) -> None:
            if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] != "scanning":
                return
            db.execute("UPDATE library_reconvert_options SET service_url = ? WHERE job_no = ?", (server, job_no))
            save_choice(db, "library_reconvert_options", job_no, converters)
            for ordinal, state, code, reason, format_name, route, extracted, pages in results:
                db.execute("UPDATE job_items SET state = ?, error_code = ?, reason = ? WHERE job_no = ? AND ordinal = ?",
                           (state, code, reason, job_no, ordinal))
                db.execute("UPDATE library_reconvert_items SET format = ?, route = ?, extracted = ?, pages = ? "
                           "WHERE job_no = ? AND ordinal = ?", (format_name, route, extracted, pages, job_no, ordinal))
            change_job(db, job_no, message=None)

        jobs.catalogue.write(write)

    def overview(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any]:
        rows = db.execute("""
            SELECT r.format, r.route, r.result_number, r.pages, j.state, j.error_code FROM library_reconvert_items r
            JOIN job_items j ON j.job_no = r.job_no AND j.ordinal = r.ordinal WHERE r.job_no = ?""", (job_no,)).fetchall()
        # During the scan, an item has no route yet.
        planned = [row for row in rows if row["state"] != "skipped" and row["route"]]
        by_route = Counter(row["route"] for row in planned)
        lines = [f"{plural(len(planned), 'document')} to convert again, each into a new version:"] if planned else []
        options = db.execute("SELECT * FROM library_reconvert_options WHERE job_no = ?", (job_no,)).fetchone()
        lines += [f"· {plural(count, 'document')} " + route_text(
            route, options["service_url"], saved_choice(options),
            route_model(route, options["model"], [row["format"] for row in planned if row["route"] == route]))
                  for route, count in by_route.items()]
        lines += pages_line(planned, options)
        lines += model_problem_line(options, rows)
        skipped = Counter(row["error_code"] for row in rows if row["state"] == "skipped")
        if skipped:
            lines.append("Skipped: " + ", ".join(f"{count} {SKIPPED.get(code, code)}" for code, count in skipped.items()) + ".")
        done = sum(1 for row in rows if row["result_number"])
        return {"lines": lines, "collection": None, "outcomes": {"version": done} if done else {}, "formats": [],
                "model": model_overview(options), "again": bool(options["again"])}

    def describe_items(self, db: sqlite3.Connection, job_no: int, ordinals: list[int]) -> dict[int, dict[str, Any]]:
        if not ordinals:
            return {}
        marks = ", ".join("?" for _ in ordinals)
        described = {}
        for row in db.execute(f"""
                SELECT r.*, a.title FROM library_reconvert_items r JOIN assets a ON a.asset_id = r.asset_id
                WHERE r.job_no = ? AND r.ordinal IN ({marks})""", (job_no, *ordinals)):
            parts = [formats.describe(row["format"])["name"] if row["format"] else None, f"version {row['number']}",
                     plural(row["pages"], "page") if row["pages"] else None]
            described[row["ordinal"]] = {
                "label": row["title"], "name": row["title"], "detail": " · ".join(part for part in parts if part),
                "format": row["format"], "pages": row["pages"],
                **({"asset": f"{row['asset_id'][:8]}_v{row['result_number']}", "asset_id": row["asset_id"],
                    "version": row["result_number"], "outcome": "version"} if row["result_number"] else {}),
            }
        return described

    def lane(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> str:
        row = db.execute("SELECT route FROM library_reconvert_items WHERE job_no = ? AND ordinal = ?",
                         (job_no, ordinal)).fetchone()
        return "service" if row and row["route"] == "service" else "worker"

    def worker_of(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> str:
        row = db.execute("SELECT route FROM library_reconvert_items WHERE job_no = ? AND ordinal = ?",
                         (job_no, ordinal)).fetchone()
        return row["route"] if row and row["route"] in ("app_models", "service") else "app"

    def run(self, jobs: Jobs, item: Item) -> None:
        with jobs.catalogue.reading() as db:
            row = db.execute("SELECT * FROM library_reconvert_items WHERE job_no = ? AND ordinal = ?",
                             (item.job_no, item.ordinal)).fetchone()
        asset = self.assets.read(row["asset_id"])
        if not asset:
            raise ItemFailed("The document went to the trash after the scan.", "in_trash")
        source = Path(row["extracted"])
        if not source.is_file():
            raise ItemFailed("Its original is not in staging/ any more. Ask for it again.", "gone")
        web = asset["origin"]["type"] == "web"
        folder, details = self.adding.convert_item(jobs, item, "library_reconvert_items", row, source, web_page=web)
        details.update(format=row["format"], converter=row["route"], job_no=item.job_no, ordinal=item.ordinal)
        if web:
            details["url"] = asset["origin"].get("final_url") or asset["origin"].get("url")
        try:
            with jobs.side_effect(item):
                try:
                    _, version = self.assets.publish_reconverted(row["asset_id"], folder, details, item.operation_id)
                except PartialNotSaved as error:
                    raise ItemFailed(str(error), "partial") from None
                except AppError as error:
                    raise ItemFailed(str(error), "in_trash") from None
                jobs.catalogue.write(lambda db: db.execute(
                    "UPDATE library_reconvert_items SET result_number = ? WHERE job_no = ? AND ordinal = ?",
                    (version["number"], item.job_no, item.ordinal)))
        except ItemFailed:
            if folder.exists():
                self.assets.discard_staged(folder, "stopped_")
            raise
