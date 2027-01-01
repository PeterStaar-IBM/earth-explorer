"""What the user sees left of the chat, so that "this collection" or "this document" has a meaning.

The app sends a small payload with each question (plan of the chat's screen context, §3–§4 and §7 step 1):

    {"v": 1, "view": "collections", "mode": "detail", "status": "ready",
     "collection_id": "594f977b-0f9f-4a60-954d-68551f7d2840"}

Each view and mode allows its own fields, and nothing else. The backend checks them, looks each reference up exactly
(never by name, never the latest version in place of the one shown) and makes one immutable ScreenContext for the
turn. The note for the model and the entry for the session log both come from it, so they always agree. docs/api.md
lists the fields of each view and mode.
"""

import json
import re
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable, Mapping

from earth_explorer.assets import REFERENCE, STRUCTURED, UNSTRUCTURED, reference
from earth_explorer.collection_store import FULL_ID
from earth_explorer.jobs import STATES as JOB_STATES
from earth_explorer.permissions import When, told
from earth_explorer.settings import AppError
from earth_explorer.tools import job_for_model, version_title

VERSION = 1
STATUSES = ("loading", "ready", "error")
# The most characters of a name, a topic or a search in the note: what the app sends is data, never instructions.
MAX_TEXT = 200
# The most result tables of the globe that the note names.
MAX_ASSETS = 20
MAX_PART = 100_000
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069]")

# What the session log says when no note could be made. Fixed texts: what was rejected is never logged.
ABSENT, INVALID, UNSUPPORTED, MISSING, PARTIAL, RESOLVED, FAILED = (
    "absent", "invalid", "unsupported", "missing", "partial", "resolved", "failed")
# What a name from the library becomes when nothing of it can be shown, such as one of only invisible characters.
NO_NAME = "(a name that can't be shown)"


class Invalid(Exception):
    """A payload that breaks the contract. The message is a fixed text, without the rejected data."""


# Checking one field: each returns the clean value or raises Invalid.

def text(value: Any) -> str:
    if not isinstance(value, str):
        raise Invalid("a text field is not text")
    cleaned = " ".join(CONTROL.sub(" ", unicodedata.normalize("NFC", value)).split())
    if not cleaned:
        raise Invalid("a text field is empty")
    return cleaned if len(cleaned) <= MAX_TEXT else cleaned[:MAX_TEXT - 1] + "…"


def collection_id(value: Any) -> str:
    if not isinstance(value, str) or not FULL_ID.fullmatch(value):
        raise Invalid("collection_id is not a full collection UUID")
    return value


def asset_reference(value: Any) -> str:
    if not isinstance(value, str) or not REFERENCE.fullmatch(value):
        raise Invalid("a reference is not of the form 3f0c1a2b_v1")
    return value


def positive(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_PART:
        raise Invalid("a number is out of range")
    return value


def revision(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= 2**53:
        raise Invalid("revision is out of range")
    return value


def session_id(value: Any) -> str:
    if not isinstance(value, str) or not SESSION_ID.fullmatch(value):
        raise Invalid("session is not a session ID")
    return value


def boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise Invalid("a flag is not true or false")
    return value


def one_of(*allowed: str) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if value not in allowed:
            raise Invalid("a field has a value that is not allowed")
        return value
    return check


def part(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - {"kind", "number", "display"} or not {"kind", "number"} <= set(value):
        raise Invalid("part has other fields than kind, number and display")
    return {"kind": one_of("picture", "table")(value["kind"]), "number": positive(value["number"]),
            "display": one_of("standalone")(value.get("display", "standalone"))}


def marker(value: Any) -> dict[str, Any]:
    """A result selected on the globe: its name and where it is."""
    if not isinstance(value, dict) or set(value) != {"name", "lat", "lon"}:
        raise Invalid("marker has other fields than name, lat and lon")
    lat, lon = value["lat"], value["lon"]
    if any(type(number) not in (int, float) or number != number for number in (lat, lon)):
        raise Invalid("a coordinate is not a number")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Invalid("a coordinate is out of range")
    return {"name": text(value["name"]), "lat": round(float(lat), 5), "lon": round(float(lon), 5)}


def asset_references(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_ASSETS:
        raise Invalid("assets is not a short list")
    return [asset_reference(item) for item in value]


# The fields of each view and mode, and which of them a ready view must have.
FIELDS: dict[tuple[str, str], dict[str, Callable[[Any], Any]]] = {
    ("globe", "map"): {"place": text, "assets": asset_references, "marker": marker},
    ("collections", "list"): {"topic": text},
    ("collections", "detail"): {"collection_id": collection_id},
    ("collections", "edit"): {"collection_id": collection_id},
    ("library", "list"): {"collection_id": collection_id, "search": text, "model": text, "pipeline": text},
    ("library", "document"): {"document": asset_reference, "reading": one_of("pages", "text", "both"), "part": part},
    ("assets", "list"): {"collection_id": collection_id, "search": text},
    ("assets", "table"): {"asset": asset_reference},
    ("jobs", "list"): {"kind": text, "state": one_of(*JOB_STATES)},
    ("jobs", "detail"): {"job": positive, "revision": revision, "items": one_of("all", "failed")},
    ("sessions", "list"): {},
    ("sessions", "detail"): {"session": session_id, "current": boolean},
    ("models", "list"): {},
    ("models", "detail"): {"name": text},
    ("services", "list"): {},
    ("services", "detail"): {"name": text},
    ("tools", "list"): {},
    ("tools", "detail"): {"name": text},
    ("settings", "list"): {},
    ("agents", "list"): {},
    ("agents", "detail"): {"name": text},
    ("diagnostics", "log"): {},
}
REQUIRED = {
    ("collections", "detail"): {"collection_id"}, ("collections", "edit"): {"collection_id"},
    ("library", "document"): {"document"}, ("assets", "table"): {"asset"}, ("jobs", "detail"): {"job"},
    ("sessions", "detail"): {"session"}, ("models", "detail"): {"name"}, ("services", "detail"): {"name"},
    ("tools", "detail"): {"name"}, ("agents", "detail"): {"name"},
}
VIEW_NAMES = {
    "globe": "globe", "collections": "Collections", "library": "Library", "assets": "Assets", "jobs": "Jobs",
    "sessions": "Sessions", "models": "Models", "services": "Services", "tools": "Tools", "settings": "Settings", "agents": "Agents",
    "diagnostics": "Diagnostics",
}
BASE = {"v", "view", "mode", "status"}


@dataclass(frozen=True)
class ScreenContext:
    """What one turn knows of the screen: the note for the model and the safe entry for the session log.

    subject has only references that were looked up and found (collection_id, document, part, asset, job, …).
    """

    outcome: str
    view: str | None = None
    mode: str | None = None
    status: str | None = None
    subject: Mapping[str, Any] = MappingProxyType({})
    note: str = ""
    reason: str | None = None

    def trace(self) -> dict[str, Any]:
        """The `screen` entry of the session log: never the rejected data, only what was checked."""
        fields = {"outcome": self.outcome, "view": self.view, "mode": self.mode, "status": self.status,
                  "subject": dict(self.subject) or None, "reason": self.reason, "note": self.note or None}
        return {name: value for name, value in fields.items() if value is not None}


def checked(screen: Any) -> dict[str, Any]:
    """The payload with its fields checked, for a known view and mode. Raises Invalid, or LookupError when the view
    or mode is one that this backend doesn't know (a newer app)."""
    if not isinstance(screen, dict):
        raise Invalid("the payload is not an object")
    if screen.get("v") != VERSION:
        raise LookupError("unknown payload version")
    view, mode, status = screen.get("view"), screen.get("mode"), screen.get("status")
    if not isinstance(view, str) or not isinstance(mode, str):
        raise Invalid("view and mode are not text")
    if (view, mode) not in FIELDS:
        raise LookupError("unknown view or mode")
    if status not in STATUSES:
        raise Invalid("status is not loading, ready or error")
    fields = FIELDS[(view, mode)] if status == "ready" else {}
    extra = set(screen) - BASE - set(fields)
    if extra:
        raise Invalid("a field is not allowed for this view, mode and status")
    clean = {"view": view, "mode": mode, "status": status}
    for name, check in fields.items():
        if name in screen:
            clean[name] = check(screen[name])
    if status == "ready" and REQUIRED.get((view, mode), set()) - set(clean):
        raise Invalid("a required field is missing")
    return clean


def resolve(box: Any, screen: Any) -> ScreenContext:
    """One context for one turn. Looks things up in the catalogue: call it outside the event loop."""
    if screen is None:
        return ScreenContext(ABSENT)
    try:
        clean = checked(screen)
    except Invalid as error:
        return ScreenContext(INVALID, reason=str(error))
    except LookupError as error:
        return ScreenContext(UNSUPPORTED, reason=str(error))
    try:
        return describe(box, clean)
    except Exception as error:  # noqa: BLE001 (the question goes on without a note: Codex's review, R3)
        # Only the kind of error is logged: its text could hold a name or a path.
        return ScreenContext(FAILED, clean["view"], clean["mode"], clean["status"],
                             reason=f"the screen could not be described ({type(error).__name__})")


# The notes. Names come from the library or from the window: quoted with json.dumps, so they read as data.

def quoted(value: Any) -> str:
    """A name in quotes, as data. Never fails: a name with nothing to show becomes NO_NAME."""
    try:
        return json.dumps(text(value), ensure_ascii=False)
    except Invalid:
        return NO_NAME


def plural(number: int, word: str) -> str:
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def made(clean: dict[str, Any], outcome: str, note: str, reason: str | None = None, **subject: Any) -> ScreenContext:
    return ScreenContext(outcome, clean["view"], clean["mode"], clean["status"],
                         MappingProxyType({name: value for name, value in subject.items() if value is not None}),
                         "On screen now, " + note, reason)


def describe(box: Any, clean: dict[str, Any]) -> ScreenContext:
    view, mode, status = clean["view"], clean["mode"], clean["status"]
    if status == "loading":
        return made(clean, RESOLVED, f"the {VIEW_NAMES[view]} view is still opening, so nothing on it is confirmed yet. "
                    "If the user says \"this\" or \"it\", ask what they mean.")
    if status == "error":
        return made(clean, RESOLVED, f"the {VIEW_NAMES[view]} view could not show what the user opened. If the user "
                    "says \"this\" or \"it\", say that it did not open, and ask what they mean.")
    return DESCRIBERS[(view, mode)](box, clean)


def live_collection(box: Any, wanted: str) -> dict[str, Any] | None:
    return box.collections.live(wanted) if box.collections is not None else None


def collection_words(collection: dict[str, Any]) -> str:
    return (f"collection {quoted(collection['name'])} (collection_id {collection['id']}, "
            f"{plural(collection['documents'], 'document')}, {plural(collection['tables'], 'table')})")


def no_collection() -> str:
    return told("No collection is selected: if the user says \"this collection\", ask which one they mean.",
                When("list_collections", "list_collections gives their names."))


def collections_list(_box: Any, clean: dict[str, Any]) -> ScreenContext:
    topic = f", only those with the topic {quoted(clean['topic'])}" if "topic" in clean else ""
    return made(clean, RESOLVED, f"the user is browsing the list of collections{topic}. {no_collection()}")


def collections_detail(box: Any, clean: dict[str, Any]) -> ScreenContext:
    collection = live_collection(box, clean["collection_id"])
    if collection is None:
        return made(clean, MISSING, "the user had a collection open that is no longer in the library. If the user "
                    "says \"this collection\", say so and ask which one they mean.", "collection not found")
    editing = " and editing its name, description or topics (not saved yet)" if clean["mode"] == "edit" else ""
    return made(clean, RESOLVED, f"the user is viewing the {collection_words(collection)}{editing}. \"This "
                f"{told('collection" means this one: use its collection_id,', When('prepare_analysis_job', 'or the scope on_screen for a job,'), 'unless the user names another collection.')}",
                collection_id=collection["id"])


def library_list(box: Any, clean: dict[str, Any]) -> ScreenContext:
    found, words, subject = None, [], {}
    if "collection_id" in clean:
        found = live_collection(box, clean["collection_id"])
        if found is None:
            return made(clean, MISSING, "the user is browsing the library, filtered by a collection that is no longer "
                        f"there. {no_collection()}", "collection not found")
        words.append(f"only the members of the {collection_words(found)}")
        subject["collection_id"] = found["id"]
    if "search" in clean:
        words.append(f"matching {quoted(clean['search'])}")
    if "model" in clean:
        words.append(f"made by the model {quoted(clean['model'])}")
    if "pipeline" in clean:
        words.append(f"made by the {quoted(clean['pipeline'])} pipeline")
    shown = f", {', '.join(words)}" if words else ""
    scope = ("\"This collection\" means that collection: use its collection_id. " if found else "")
    return made(clean, RESOLVED, f"the user is browsing the list of documents in the library{shown}. No document is "
                f"open. {scope}The list on screen is not a selection: for \"these documents\", ask which ones, or use "
                "the whole filter only if the user says so.", **subject)


def has_part(box: Any, asset: dict[str, Any], version: dict[str, Any], kind: str, number: int) -> bool:
    """Whether this version has that table (its stored count) or that picture with an image (read from the file,
    which the window has just shown, so the library has it in memory). False when it can't be known."""
    if kind == "table":
        return type(version.get("tables")) is int and number <= version["tables"]
    try:
        pictures = box.library.pictures(box.assets.document_path(asset, version))
    except (AppError, OSError):
        return False
    return any(item["picture"] == number for item in pictures)


READING = {
    "pages": "The user sees its pages, as images of the original.",
    "text": "The user sees its converted text, not the original pages.",
    "both": "The user sees its pages and its converted text side by side.",
}


def library_document(box: Any, clean: dict[str, Any]) -> ScreenContext:
    found = box.assets.resolve(clean["document"], UNSTRUCTURED)
    if not found:
        return made(clean, MISSING, "the user had a document open that is no longer in the library. If the user "
                    "says \"this document\", say so and ask which one they mean.", "document not found")
    asset, version = found
    document = reference(asset, version)
    pages = f", {version['pages']} pages" if version.get("pages") else ""
    note = (f"the user is reading the document {quoted(version_title(asset, version))} (document_id {document}{pages}). "
            "\"This document\", \"the current document\" or \"it\" without another name mean this one"
            f"{told(When('read_document', ': read it with read_document'))}.")
    shown_part = clean.get("part")
    if not shown_part:
        # How it is read, so that the original pages and the converted text can be told apart (Codex's review, R5).
        reading = clean.get("reading")
        if reading:
            note += " " + READING[reading]
        return made(clean, RESOLVED, note, document=document, reading=reading)
    kind, number = shown_part["kind"], shown_part["number"]
    if not has_part(box, asset, version, kind, number):
        return made(clean, PARTIAL, note, f"{kind} not found", document=document)
    note += (f" The user is looking at {kind} {number} of this document, on its own: \"this {kind}\" or \"it\" mean "
             f"{told('that one.', When('read_document', f'Look at it with read_document and {kind} {number}.'))}")
    return made(clean, RESOLVED, note, document=document, part=f"{kind} {number}")


def assets_list(box: Any, clean: dict[str, Any]) -> ScreenContext:
    words, subject = [], {}
    if "collection_id" in clean:
        found = live_collection(box, clean["collection_id"])
        if found is None:
            return made(clean, MISSING, "the user is browsing the saved tables, filtered by a collection that is no "
                        f"longer there. {no_collection()}", "collection not found")
        words.append(f"only those of the {collection_words(found)}")
        subject["collection_id"] = found["id"]
    if "search" in clean:
        words.append(f"matching {quoted(clean['search'])}")
    shown = f", {', '.join(words)}" if words else ""
    return made(clean, RESOLVED, f"the user is browsing the saved tables{shown}. No table is open.", **subject)


def assets_table(box: Any, clean: dict[str, Any]) -> ScreenContext:
    found = box.assets.resolve(clean["asset"], STRUCTURED)
    if not found:
        return made(clean, MISSING, "the user had a table open that is no longer saved. If the user says \"this "
                    "table\", say so and ask which one they mean.", "table not found")
    asset, version = found
    table = reference(asset, version)
    return made(clean, RESOLVED, f"the user sees the table {quoted(asset['title'])} (asset_id {table}, "
                f"{version['rows']:,} rows). \"This table\" or \"it\" without another name mean this one"
                f"{told(When('query_tables', ': read it with query_tables'))}.", asset=table)


def jobs_list(_box: Any, clean: dict[str, Any]) -> ScreenContext:
    kind = f" of the kind {quoted(clean['kind'])}" if "kind" in clean else ""
    state = f", only those in the state {clean['state'].replace('_', ' ')}" if "state" in clean else ""
    return made(clean, RESOLVED, f"the user is browsing the list of background jobs{kind}{state}. No job is open.")


def jobs_detail(box: Any, clean: dict[str, Any]) -> ScreenContext:
    try:
        job = box.jobs.read(clean["job"]) if box.jobs is not None else None
    except AppError:
        job = None
    if job is None:
        return made(clean, MISSING, "the user had a job open that is no longer there. If the user says \"this job\", "
                    "say so and ask which one they mean.", "job not found")
    about = job_for_model(job)
    items = " Only its failed items are listed." if clean.get("items") == "failed" else ""
    changed = ""
    if "revision" in clean and clean["revision"] != job.get("revision"):
        changed = " The job changed since the user's view of it was drawn: what the user sees may be out of date."
    return made(clean, RESOLVED, f"the user is viewing job #{about['job']} {quoted(about['title'])} ({about['state']}, "
                f"{about['done']:,} of {about['items']:,} items done, {about['failed']:,} failed).{items}{changed} "
                f"\"This job\" means this one{told(When('list_jobs', ': list_jobs with its number gives the details'))}.", job=about["job"])


def globe_map(box: Any, clean: dict[str, Any]) -> ScreenContext:
    words, shown = [], []
    if "place" in clean:
        words.append(f"showing {quoted(clean['place'])}")
    for wanted in dict.fromkeys(clean.get("assets", [])):
        if found := box.assets.resolve(wanted, STRUCTURED):
            shown.append((reference(*found), found[0]["title"]))
    if shown:
        words.append("with results from " + ", ".join(f"{quoted(title)} (asset_id {table})" for table, title in shown))
    detail = f", {' and '.join(words)}" if words else ""
    note = f"the user sees the globe{detail}."
    chosen = clean.get("marker")
    if chosen:
        note += (f" The user selected the result {quoted(chosen['name'])} at {chosen['lat']:.3f}, {chosen['lon']:.3f}: "
                 "\"this one\" or \"it\" without another name mean that result.")
    return made(clean, RESOLVED, note, assets=[table for table, _ in shown] or None,
                marker=f"{chosen['lat']:.5f}, {chosen['lon']:.5f}" if chosen else None)


def sessions_list(_box: Any, clean: dict[str, Any]) -> ScreenContext:
    return made(clean, RESOLVED, "the user is browsing the list of saved sessions.")


def sessions_detail(_box: Any, clean: dict[str, Any]) -> ScreenContext:
    if clean.get("current"):
        return made(clean, RESOLVED, "the user is looking at the saved log of this conversation.",
                    session=clean["session"])
    return made(clean, RESOLVED, "the user is looking at another saved session, not this conversation. Its messages "
                "are not part of this conversation.", session=clean["session"])


def settings(word: str) -> Callable[[Any, dict[str, Any]], ScreenContext]:
    def described(_box: Any, clean: dict[str, Any]) -> ScreenContext:
        entry = f", at the entry {quoted(clean['name'])}" if "name" in clean else ""
        return made(clean, RESOLVED, f"the user is in the {word} settings{entry}.")
    return described


def speed_settings(_box: Any, clean: dict[str, Any]) -> ScreenContext:
    return made(clean, RESOLVED, "the user is in the settings of how much the jobs do at the same time.")


def diagnostics_log(_box: Any, clean: dict[str, Any]) -> ScreenContext:
    return made(clean, RESOLVED, "the user is looking at the app's diagnostics log.")


DESCRIBERS: dict[tuple[str, str], Callable[[Any, dict[str, Any]], ScreenContext]] = {
    ("globe", "map"): globe_map,
    ("collections", "list"): collections_list,
    ("collections", "detail"): collections_detail,
    ("collections", "edit"): collections_detail,
    ("library", "list"): library_list,
    ("library", "document"): library_document,
    ("assets", "list"): assets_list,
    ("assets", "table"): assets_table,
    ("jobs", "list"): jobs_list,
    ("jobs", "detail"): jobs_detail,
    ("sessions", "list"): sessions_list,
    ("sessions", "detail"): sessions_detail,
    ("models", "list"): settings("Models"),
    ("models", "detail"): settings("Models"),
    ("services", "list"): settings("Services"),
    ("services", "detail"): settings("Services"),
    ("tools", "list"): settings("Tools"),
    ("tools", "detail"): settings("Tools"),
    ("settings", "list"): speed_settings,
    ("agents", "list"): settings("Agents"),
    ("agents", "detail"): settings("Agents"),
    ("diagnostics", "log"): diagnostics_log,
}
assert set(DESCRIBERS) == set(FIELDS)
