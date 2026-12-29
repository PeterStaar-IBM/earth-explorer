"""Jobs with --model (plan of Docling's models, step 5): the routes, the overview, the installation of the group vlm
with its fallback, retry, links, and reconvert. A fake worker writes the DCLX, so no model runs here; test_pdfs.py
converts for real."""

import importlib.util
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import httpx
import samples
from earth_explorer import job_names, library_add, paths, pdf_models, vlm_models
from earth_explorer.assets import AssetStore
from earth_explorer.converter import made_by, original_in
from earth_explorer.jobs import Jobs
from earth_explorer.library_add import Converters, LibraryAdd, LibraryReconvert, route_for
from earth_explorer.settings import AppError
from earth_explorer.vlm_models import Choice

V2 = "ibm-granite/granite-docling-v2-2b"
MLX = Choice("granite_docling_v2_2b", "mlx", V2, "1" * 40, needs_version="0.8.1")
TRANSFORMERS = Choice("granite_docling_v2_2b", "transformers", V2, "2" * 40, needs_version="5.23.0")


# The pages of a PDF are counted with pypdfium2, which comes with the group pdf or vlm, not with a plain install.
PAGES_COUNTED = importlib.util.find_spec("pypdfium2") is not None


class FakeWorker:
    """Converts nothing: writes a DCLX with the original inside, and answers as the worker does."""

    memory_limit = 8 * 1024 ** 3

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str, dict | None]] = []
        self.ended = 0

    def convert(self, source, format_name, target, seconds, web_page=False, model=None, memory_limit=None):
        from docling_core.types.doc import DoclingDocument

        with self.lock:
            self.calls.append((Path(source).name, format_name, model))
            document = DoclingDocument(name=Path(source).stem)
            document.add_text(label="text", text=f"Converted from {Path(source).name}.")
            document.save_as_doclang_archive(target, source=Path(source))
            sha256, size = original_in(target)
            return {"title": Path(source).stem, "pages": 1, "texts": 1, "tables": 0, "status": "success",
                    "warnings": [], "original_sha256": sha256, "original_bytes": size, "docling": "2.159.2",
                    "docling_core": "2.110.0", **made_by(format_name, model)}

    def end(self) -> None:
        self.ended += 1

    def close(self) -> None:
        pass


class VlmJobTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.papers = self.root / "user" / "papers"
        self.papers.mkdir(parents=True)
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.root / "home"),
                                                   "HOME": str(self.root / "user")})
        environment.start()
        self.addCleanup(environment.stop)
        # The standard pipeline's models are not needed for a model.
        self.patch(pdf_models, "missing", return_value="PDFs and images need Docling's models.")
        self.patch(vlm_models, "weights_bytes", return_value=5 * 1024 ** 3)
        self.choice = Choice(**{**MLX.as_dict(), "install": True, "fallback": TRANSFORMERS})
        self.patch(vlm_models, "choose_or_reason", side_effect=lambda name: (self.choice, None) if self.choice
                   else (None, f"The weights of {name} are not downloaded: run npm run setup -- --vlm {name}."))
        # The engine: missing until an installation that works.
        self.installed: dict[str, str | None] = {"mlx": None, "transformers": "5.27.1"}
        self.install_answer: str | None = None
        self.installs = 0
        self.patch(vlm_models, "installed_version", side_effect=lambda engine: self.installed[engine])
        # What imports in a new process; installed_version only finds the files.
        self.imports: dict[str, bool] = {}
        self.patch(vlm_models, "checked_version",
                   side_effect=lambda engine: self.installed[engine] if self.imports.get(engine, True) else None)
        self.patch(vlm_models, "install", side_effect=self.fake_install)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        self.worker = FakeWorker()
        self.adding = LibraryAdd(self.assets, self.worker)
        self.reconverting = LibraryReconvert(self.adding)
        self.jobs = Jobs(self.assets.catalogue, [self.adding.kind, self.reconverting.kind])
        self.jobs.start_runner()
        self.addCleanup(self.jobs.close)

    def patch(self, target, name, **kwargs):
        patcher = mock.patch.object(target, name, **kwargs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_install(self, engine, needed):
        # No conversion runs during an installation.
        self.assertTrue(self.worker.lock.locked())
        self.installs += 1
        if self.install_answer is None:
            self.installed[engine] = "0.8.6"
        return self.install_answer

    def add(self, *names, folder=None, **options):
        folder = folder or self.papers
        job_no = self.adding.create(self.jobs, {"sources": [str(folder / name) for name in names], **options}, "s")
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
        return job_no

    def start(self, job_no):
        self.jobs.start(job_no, self.jobs.read(job_no)["revision"])
        self.jobs.wait(job_no, seconds=60)
        return self.jobs.read(job_no)

    def states(self, job_no, describe=None):
        page = self.jobs.items_page(job_no, limit=100, describe=describe or self.adding.describe_items)
        return {item["label"]: (item["state"], item["code"]) for item in page["items"]}

    def options(self, job_no, table="library_add_options"):
        with closing(sqlite3.connect(paths.catalogue_file())) as db:
            db.row_factory = sqlite3.Row
            return dict(db.execute(f"SELECT * FROM {table} WHERE job_no = ?", (job_no,)).fetchone())

    def records(self):
        with closing(sqlite3.connect(paths.catalogue_file())) as db:
            return db.execute("SELECT d.format, c.pipeline, c.model, c.engine, c.model_revision FROM conversions c "
                              "JOIN document_versions d USING (asset_id, number) ORDER BY d.format, c.number").fetchall()

    def files(self):
        samples.pdf(self.papers / "report.pdf")
        samples.make(self.papers, "md")
        return "report.pdf", "notes.md"

    def test_routes_with_a_model(self):
        ready = Converters(models="The standard models are missing.", model="granite_docling_v2_2b", choice=MLX)
        self.assertEqual(route_for("pdf", None, ready), ("app_models", None))
        self.assertEqual(route_for("image", "app", ready), ("app_models", None))
        # Docling Serve gets the files that the app can't convert with the model, if it takes the preset (§3.4).
        serve = ("http://serve:5001", None)

        def converters(choice=None, takes=True, **values):
            found = Converters(serve=serve, check=False, model="granite_docling_v2_2b", choice=choice,
                               model_problem=None if choice else "Not downloaded.", **values)
            found.serve_checked = ("http://serve:5001", None) if takes else (None, "It can't be shown to accept it.")
            return found

        self.assertEqual(route_for("pdf", "service", converters(MLX)), ("service", None))
        self.assertEqual(route_for("pdf", None, converters(MLX)), ("app_models", None))
        self.assertEqual(route_for("pdf", None, converters()), ("service", None))
        self.assertEqual(route_for("pdf", "app", converters()), (None, "Not downloaded."))
        self.assertEqual(route_for("pdf", None, converters(app=False)), ("service", None))
        self.assertEqual(route_for("pdf", None, converters(takes=False)),
                         (None, "Not downloaded. It can't be shown to accept it."))
        self.assertEqual(route_for("pdf", "service", converters(takes=False)), (None, "It can't be shown to accept it."))
        missing = Converters(model="granite_docling_v2_2b", model_problem="Not downloaded.")
        self.assertEqual(route_for("pdf", None, missing), (None, "Not downloaded."))
        self.assertEqual(route_for("pdf", "app", missing), (None, "Not downloaded."))
        # Only PDFs and images use the model.
        self.assertEqual(route_for("docx", None, missing), ("app", None))
        self.assertEqual(route_for("pdf", None, Converters(app=False, model="x", choice=MLX))[0], None)

    def test_names_of_models(self):
        samples.make(self.papers, "md")
        with self.assertRaisesRegex(AppError, "no model preset granite_docling_v9.*Did you mean"):
            self.adding.create(self.jobs, {"sources": [str(self.papers / "notes.md")], "model": "granite_docling_v9"})
        job_no = self.add("notes.md", model="granite-docling-v2-2b")
        self.assertEqual(self.options(job_no)["model"], "granite_docling_v2_2b")

    def test_a_job_installs_mlx_first_and_converts_with_the_model(self):
        names = self.files()
        job_no = self.add(*names, model="granite_docling_v2_2b")
        overview = self.overview(job_no)
        self.assertIn("· 1 PDF: in the app with granite_docling_v2_2b (MLX)", overview["lines"])
        # Without pypdfium2 (a plain install), the pages and the time are not known before the job installs the group.
        self.assertEqual(any(line.startswith("2 pages for granite_docling_v2_2b with MLX: about")
                             for line in overview["lines"]), PAGES_COUNTED, overview["lines"])
        self.assertIn("mlx-vlm 0.8.6 is installed first, for MLX on this Mac, else it runs with transformers, which "
                      "is slower.", overview["lines"])
        self.assertEqual({key: overview["model"][key] for key in ("preset", "engine", "install")},
                         {"preset": "granite_docling_v2_2b", "engine": "mlx", "install": True})
        # Start uses the choice that the overview showed, also when the weights in the cache changed since.
        self.choice = Choice(**{**MLX.as_dict(), "revision": "9" * 40})
        job = self.start(job_no)
        self.assertEqual(job["state"], "done")
        self.assertEqual((self.installs, self.worker.ended), (1, 1))
        self.assertIsNone(job["message"])
        self.assertEqual(sorted(self.worker.calls), [("notes.md", "md", None), ("report.pdf", "pdf", MLX.request())])
        self.assertEqual(self.options(job_no)["model_install"], 0)
        self.assertEqual(self.records(), [("md", "simple", None, None, None),
                                          ("pdf", "vlm", "granite_docling_v2_2b", "mlx", "1" * 40)])

    def overview(self, job_no):
        with self.assets.catalogue.reading() as db:
            return self.adding.overview(db, job_no)

    def test_mlx_that_cant_be_installed_falls_back_to_transformers(self):
        names = self.files()
        self.install_answer = "uv could not install it: no network."
        job = self.start(self.add(*names, model="granite_docling_v2_2b"))
        self.assertEqual(job["state"], "done")
        self.assertIn("could not be installed, so granite_docling_v2_2b runs with transformers", job["message"])
        self.assertIn(("report.pdf", "pdf", TRANSFORMERS.request()), self.worker.calls)
        self.assertIn(("pdf", "vlm", "granite_docling_v2_2b", "transformers", "2" * 40), self.records())

    def test_an_engine_that_is_there_but_does_not_import_is_installed_first(self):
        # Implementation review 3: mlx-vlm 0.8.6 is found, but it does not import (a broken native library): the job
        # installs it, and when it still does not import, the approved transformers fallback runs.
        names = self.files()
        self.installed["mlx"] = "0.8.6"
        self.imports["mlx"] = False
        # As install() answers when its check in a new process still can't import it.
        self.install_answer = "mlx-vlm is not importable after the installation, and 0.8.6 is needed."
        job = self.start(self.add(*names, model="granite_docling_v2_2b"))
        self.assertEqual(self.installs, 1)
        self.assertEqual(job["state"], "done")
        self.assertIn(("report.pdf", "pdf", TRANSFORMERS.request()), self.worker.calls)

    def test_an_engine_that_was_there_at_the_scan_but_does_not_import_is_checked_at_start(self):
        # Implementation review 3, the other way in: the scan found mlx-vlm and planned no installation; at Start it
        # does not import. The job checks once before its first conversion with the model, installs, and falls back.
        names = self.files()
        self.installed["mlx"] = "0.8.6"
        self.choice = Choice(**{**MLX.as_dict(), "install": False, "fallback": TRANSFORMERS})
        job_no = self.add(*names, model="granite_docling_v2_2b")
        self.assertEqual(self.options(job_no)["model_install"], 0)
        self.imports["mlx"] = False
        self.install_answer = "mlx-vlm is not importable after the installation, and 0.8.6 is needed."
        job = self.start(job_no)
        self.assertEqual((job["state"], self.installs), ("done", 1))
        self.assertIn(("report.pdf", "pdf", TRANSFORMERS.request()), self.worker.calls)
        self.assertNotIn(("report.pdf", "pdf", MLX.request()), self.worker.calls)

    def test_an_engine_that_imports_is_checked_once_and_not_installed(self):
        names = self.files()
        self.installed["mlx"] = "0.8.6"
        self.choice = Choice(**{**MLX.as_dict(), "install": False, "fallback": TRANSFORMERS})
        checks = []
        vlm_models.checked_version.side_effect = lambda engine: checks.append(engine) or self.installed[engine]
        job = self.start(self.add(*names, model="granite_docling_v2_2b"))
        self.assertEqual((job["state"], self.installs, checks), ("done", 0, ["mlx"]))
        self.assertIn(("report.pdf", "pdf", MLX.request()), self.worker.calls)

    def test_without_a_fallback_the_pdfs_need_review_and_retry_installs_again(self):
        samples.pdf(self.papers / "report.pdf")
        samples.scanned_pdf(self.papers / "scan.pdf")
        samples.make(self.papers, "md")
        self.choice = Choice(**{**MLX.as_dict(), "install": True})
        self.install_answer = "uv could not install it: no network."
        job_no = self.add("report.pdf", "scan.pdf", "notes.md", model="granite_docling_v2_2b")
        self.assertNotIn("else it runs with transformers", " ".join(self.overview(job_no)["lines"]))
        self.start(job_no)
        self.assertEqual(self.states(job_no), {"report.pdf": ("needs_review", "no_model"),
                                               "scan.pdf": ("needs_review", "no_model"),
                                               "notes.md": ("done", None)})
        # One try for the job, not one for each file; and never the standard pipeline in its place.
        self.assertEqual(self.installs, 1)
        self.assertEqual([call[0] for call in self.worker.calls], ["notes.md"])
        # After setup, Retry installs again.
        self.install_answer = None
        self.jobs.retry(job_no)
        self.jobs.wait(job_no, seconds=60)
        self.assertEqual(set(self.states(job_no).values()), {("done", None)})
        self.assertEqual(self.installs, 2)

    def test_a_job_of_links_installs_nothing(self):
        samples.pdf(self.papers / "report.pdf")
        self.choice = MLX
        self.installed["mlx"] = "0.8.6"
        self.assertEqual(self.start(self.add("report.pdf", model="granite_docling_v2_2b"))["state"], "done")
        copies = self.root / "user" / "copies"
        copies.mkdir()
        shutil.copy(self.papers / "report.pdf", copies / "report.pdf")
        self.choice = Choice(**{**MLX.as_dict(), "install": True})
        job = self.start(self.add("report.pdf", folder=copies, model="granite_docling_v2_2b"))
        self.assertEqual(job["state"], "done")
        self.assertEqual((self.installs, len(self.worker.calls)), (0, 1))

    def test_a_model_that_cant_run_is_said_in_the_overview(self):
        names = self.files()
        self.choice = None
        job_no = self.add(*names, model="granite_docling_v2_2b")
        overview = self.overview(job_no)
        self.assertIn("The weights of granite_docling_v2_2b are not downloaded: run npm run setup -- --vlm "
                      "granite_docling_v2_2b.", overview["lines"])
        self.assertEqual(self.states(job_no), {"report.pdf": ("skipped", "no_converter"), "notes.md": ("planned", None)})

    def test_reconvert_with_a_model(self):
        samples.pdf(self.papers / "report.pdf")
        self.choice = MLX
        self.installed["mlx"] = "0.8.6"
        # The first version with the standard pipeline.
        with mock.patch.object(pdf_models, "missing", return_value=None):
            self.assertEqual(self.start(self.add("report.pdf"))["state"], "done")
        [document] = self.assets.list_page("unstructured")["assets"]
        job_no = self.reconverting.create(self.jobs, {"ids": [document["id"][:8]], "model": "granite_docling_v2_2b"})
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
        with self.assets.catalogue.reading() as db:
            overview = self.reconverting.overview(db, job_no)
        self.assertIn("· 1 document in the app with granite_docling_v2_2b (MLX)", overview["lines"])
        self.assertEqual(self.start(job_no)["state"], "done")
        self.assertEqual(self.worker.calls[-1][2], MLX.request())
        self.assertEqual(self.options(job_no, "library_reconvert_options")["model_engine"], "mlx")
        self.assertEqual([row[1:4] for row in self.records()],
                         [("standard", None, None), ("vlm", "granite_docling_v2_2b", "mlx")])


    def reconvert(self, document, **options):
        job_no = self.reconverting.create(self.jobs, {"ids": [document], "model": "granite_docling_v2_2b", **options})
        # With every item skipped, there is nothing to start.
        self.assertIn(self.jobs.wait(job_no), ("waiting_for_start", "done"))
        with self.assets.catalogue.reading() as db:
            overview = self.reconverting.overview(db, job_no)
        state = self.jobs.items_page(job_no, describe=self.reconverting.describe_items)["items"][0]
        return job_no, overview, (state["state"], state["code"])

    def change_conversion(self, number, **values):
        with closing(sqlite3.connect(paths.catalogue_file())) as db, db:
            db.execute(f"UPDATE conversions SET {', '.join(f'{name} = ?' for name in values)} WHERE number = ?",
                       (*values.values(), number))

    def test_reconvert_skips_what_this_model_made_from_the_same_original(self):
        # Plan of Docling's models, §3.7.
        samples.pdf(self.papers / "report.pdf")
        self.choice = MLX
        self.installed["mlx"] = "0.8.6"
        self.assertEqual(self.start(self.add("report.pdf", model="granite_docling_v2_2b"))["state"], "done")
        [document] = self.assets.list_page("unstructured")["assets"]
        short = document["id"][:8]
        # The same preset, weights and engine: skipped, and the overview says so.
        _, overview, state = self.reconvert(short)
        self.assertEqual(state, ("skipped", "converted"))
        self.assertIn("Skipped: 1 already converted with this model.", overview["lines"])
        # --again converts anyway.
        job_no, _, state = self.reconvert(short, again=True)
        self.assertEqual(state, ("planned", None))
        self.assertEqual(self.start(job_no)["state"], "done")
        self.assertEqual(self.reconvert(short)[2], ("skipped", "converted"))
        # Another engine is another conversion.
        self.choice = TRANSFORMERS
        self.assertEqual(self.reconvert(short)[2], ("planned", None))
        self.choice = MLX
        # Not when the earlier conversions were partial, or had an unknown revision.
        for number in (1, 2):
            self.change_conversion(number, status="partial")
        self.assertEqual(self.reconvert(short)[2], ("planned", None))
        self.change_conversion(2, status="success", model_revision=None)
        self.assertEqual(self.reconvert(short)[2], ("planned", None))
        self.change_conversion(2, model_revision="1" * 40)
        self.assertEqual(self.reconvert(short)[2], ("skipped", "converted"))
        # Without --model, reconvert always converts again.
        job_no = self.reconverting.create(self.jobs, {"ids": [short], "via": "app"})
        self.jobs.wait(job_no)
        self.assertEqual(self.jobs.items_page(job_no)["items"][0]["state"], "skipped")  # No standard models here.
        with mock.patch.object(pdf_models, "missing", return_value=None):
            job_no = self.reconverting.create(self.jobs, {"ids": [short]})
            self.jobs.wait(job_no)
        self.assertEqual(self.jobs.items_page(job_no)["items"][0]["state"], "planned")
        with self.assertRaisesRegex(AppError, "again is true or false"):
            self.reconverting.create(self.jobs, {"ids": [short], "again": "yes"})


    def test_the_library_by_model_and_pipeline_of_the_current_version(self):
        names = self.files()
        self.choice = MLX
        self.installed["mlx"] = "0.8.6"
        self.assertEqual(self.start(self.add(*names, model="granite_docling_v2_2b"))["state"], "done")

        def titles(**filters):
            return sorted(asset["title"] for asset in self.assets.list_page("unstructured", **filters)["assets"])

        self.assertEqual(titles(), ["notes", "report"])
        self.assertEqual(titles(model="granite-docling-v2-2b"), ["report"])
        self.assertEqual(titles(pipeline="vlm"), ["report"])
        self.assertEqual(titles(pipeline="simple"), ["notes"])
        self.assertEqual(titles(model="granite_docling_v2_2b", pipeline="simple"), [])
        self.assertEqual(self.assets.list_page("unstructured", model="smoldocling")["total"], 0)
        with self.assertRaisesRegex(AppError, "--pipeline is one of standard, vlm, simple, import"):
            self.assets.list_page("unstructured", pipeline="magic")
        # Only the current version counts: after a version with the standard pipeline, the model's is an older one.
        [report] = [asset for asset in self.assets.list_page("unstructured")["assets"] if asset["title"] == "report"]
        with mock.patch.object(pdf_models, "missing", return_value=None):
            job_no = self.reconverting.create(self.jobs, {"ids": [report["id"][:8]]})
            self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
            self.assertEqual(self.start(job_no)["state"], "done")
        self.assertEqual(titles(model="granite_docling_v2_2b"), [])
        self.assertEqual([asset["id"] for asset in self.assets.list_page("unstructured", pipeline="standard")["assets"]],
                         [report["id"]])


    @unittest.skipUnless(PAGES_COUNTED, "pypdfium2 counts the pages: npm run setup -- --pdf")
    def test_progress_in_pages_when_every_file_to_convert_has_them(self):
        samples.pdf(self.papers / "report.pdf")
        samples.scanned_pdf(self.papers / "scan.pdf")
        self.choice = MLX
        self.installed["mlx"] = "0.8.6"
        job_no = self.add("report.pdf", "scan.pdf", model="granite_docling_v2_2b")
        progress = self.jobs.read(job_no)["progress"]
        self.assertEqual({key: progress[key] for key in ("unit", "done", "total", "current")},
                         {"unit": "pages", "done": 0, "total": 3, "current": []})
        self.assertEqual(self.start(job_no)["state"], "done")
        progress = self.jobs.read(job_no)["progress"]
        self.assertEqual((progress["unit"], progress["done"], progress["total"], progress["seconds_left"]),
                         ("pages", 3, 3, None))
        # A file without pages to convert: files.
        samples.make(self.papers, "md")
        progress = self.jobs.read(self.add("notes.md", "report.pdf", model="granite_docling_v2_2b"))["progress"]
        self.assertEqual((progress["unit"], progress["done"], progress["total"]), ("files", 0, 1))


    def test_a_name_for_people_from_the_folder_and_the_files(self):
        samples.pdf(self.papers / "report.pdf")
        samples.scanned_pdf(self.papers / "scan.pdf")
        self.choice = MLX
        self.installed["mlx"] = "0.8.6"
        job_no = self.add("report.pdf", "scan.pdf", model="granite_docling_v2_2b")
        with self.jobs.catalogue.reading() as db:
            found = job_names.facts(db, job_no)
        # Only last names: never the folders above them.
        self.assertEqual((found["roots"], found["files"], found["count"]), (["report.pdf", "scan.pdf"], ["report.pdf", "scan.pdf"], 2))
        self.assertEqual(job_names.plain_name(found), "2 PDFs from report.pdf and 1 more")
        self.assertEqual(job_names.plain_name({**found, "roots": ["update111"], "formats": {"md": 1}, "count": 1}),
                         "1 Markdown file from update111")
        # Without a chat model in use, the plain name.
        with mock.patch.object(job_names, "ask_model", mock.AsyncMock(return_value=None)):
            self.assertEqual(job_names.name_for(found), "2 PDFs from report.pdf and 1 more")
        with mock.patch.object(job_names, "ask_model", mock.AsyncMock(return_value="Carbonate field reports")):
            self.assertEqual(job_names.name_for(found), "Carbonate field reports")

    def test_no_file_name_goes_to_a_model_for_a_dry_run_or_to_one_elsewhere(self):
        # Implementation review 1: a dry run gets the plain name without asking a model; and the names of the files go
        # to a chat model only on this computer, which is where they are.
        found = {"roots": ["update111"], "files": ["a.pdf"], "count": 1, "formats": {"pdf": 1}}
        with mock.patch.object(job_names, "ask_model", mock.AsyncMock(return_value="Field reports")) as ask:
            self.assertEqual(job_names.name_for({**found, "dry_run": True}), "1 PDF from update111")
            ask.assert_not_called()
        sent = []

        async def post(_client, url, **_arguments):
            sent.append(url)
            raise httpx.ConnectError("not here")

        models_file = Path(os.environ["EARTH_EXPLORER_HOME"]) / "config" / "models.yaml"
        models_file.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(httpx.AsyncClient, "post", post):
            models_file.write_text('default: Far\nmodels:\n  - { name: Far, url: "https://models.example.com/v1", model: m }\n')
            self.assertEqual(job_names.name_for(found), "1 PDF from update111")
            self.assertEqual(sent, [])
            models_file.write_text('default: Here\nmodels:\n  - { name: Here, url: "http://127.0.0.1:9/v1", model: m }\n')
            self.assertEqual(job_names.name_for(found), "1 PDF from update111")
            self.assertEqual(sent, ["http://127.0.0.1:9/v1/chat/completions"])
            # Ollama passes a cloud model on to its own servers, also behind an address of this computer.
            sent.clear()
            for model in ("glm-5:cloud", "gpt-oss:120b-cloud", "GPT-OSS:120b-Cloud"):
                models_file.write_text(f'default: Here/{model}\nmodels:\n  - {{ name: Here, url: "http://127.0.0.1:9/v1" }}\n')
                self.assertEqual(job_names.name_for(found), "1 PDF from update111")
                self.assertEqual(sent, [], model)
            models_file.write_text('default: Here/gpt-oss:20b\nmodels:\n  - { name: Here, url: "http://127.0.0.1:9/v1" }\n')
            self.assertEqual(job_names.name_for(found), "1 PDF from update111")
            self.assertEqual(sent, ["http://127.0.0.1:9/v1/chat/completions"])

    def test_a_dry_run_is_named_without_a_model(self):
        samples.make(self.papers, "md")
        asked = []
        self.jobs.namer = lambda found: asked.append(found) or "Named"
        job_no = self.adding.create(self.jobs, {"sources": [str(self.papers / "notes.md")], "dry_run": True}, "s")
        self.assertEqual(self.jobs.wait(job_no), "dry_run")
        for _ in range(100):
            if asked:
                break
            time.sleep(0.05)
        self.assertEqual([found.get("dry_run") for found in asked], [True])

    def test_what_a_model_answers_is_cleaned(self):
        for answer, name in (("Carbonate reservoir field reports", "Carbonate reservoir field reports"),
                             ('"Field reports."\nThey are about oil.', "Field reports"),
                             ("<think>hmm</think>\nTitle: Basin papers", "Basin papers"),
                             ("**Basin papers**", "Basin papers"), ("", None), ("x" * 200, "x" * 80)):
            self.assertEqual(job_names.cleaned(answer), name)


if __name__ == "__main__":
    unittest.main()
