"""PDFs in the app (plan of the library, step 6): the route, page counts, the time estimate, and read_webpage.

The conversions need the dependency group pdf and Docling's models (npm run setup -- --pdf). Without them, only the
tests that need no models run: the others are skipped.
"""

import asyncio
import http.server
import os
import shutil
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import httpx

import samples
from earth_explorer import library_add, pdf_models, tools
from earth_explorer.assets import AssetStore
from earth_explorer.jobs import Jobs
from earth_explorer.library_add import LibraryAdd, route_for, time_text
from earth_explorer.store import sources
from earth_explorer.workers import Worker, worker_environment

MODELS = pdf_models.missing() is None
# The tests change HOME: the models stay where setup put them.
CACHE = str(pdf_models.models_dir().parent)
NO_MODELS = "Docling's models are not installed: run npm run setup -- --pdf"


class Site(http.server.BaseHTTPRequestHandler):
    files: dict[str, tuple[str, bytes]] = {}

    def do_GET(self):  # noqa: N802 (the name that http.server calls)
        kind, body = self.files.get(self.path, ("", b""))
        if not kind:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class RouteTest(unittest.TestCase):
    def test_pdfs_need_the_models(self):
        with mock.patch.object(pdf_models, "missing", return_value="PDFs and images need Docling's models."):
            self.assertEqual(route_for("pdf", None), (None, "PDFs and images need Docling's models."))
            self.assertEqual(route_for("image", "app")[0], None)
        with mock.patch.object(pdf_models, "missing", return_value=None):
            self.assertEqual(route_for("pdf", None), ("app_models", None))
            self.assertEqual(route_for("image", "app"), ("app_models", None))
        self.assertEqual(route_for("docx", None), ("app", None))

    def test_the_worker_never_downloads_models(self):
        self.assertEqual({name: worker_environment()[name] for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")},
                         {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})

    def test_what_is_missing(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"DOCLING_CACHE_DIR": folder}):
            if pdf_models.installed():
                self.assertIn("not downloaded yet", pdf_models.missing())
            else:
                self.assertIn("npm run setup -- --pdf", pdf_models.missing())

    def test_page_counts_and_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.pdf"
            samples.pdf(path)
            if pdf_models.installed():
                self.assertEqual(library_add.page_count(path, "pdf"), 2)
            self.assertEqual(library_add.page_count(path, "image"), 1)
            self.assertIsNone(library_add.page_count(path, "docx"))
            (Path(folder) / "broken.pdf").write_bytes(b"%PDF-1.4 nothing")
            self.assertIsNone(pdf_models.pdf_pages(Path(folder) / "broken.pdf"))
        self.assertEqual(time_text(2), "less than a minute")
        self.assertEqual(time_text(600), "about 5 minutes")


def default_vlm():
    """The choice for granite_docling_v2_500m, the default preset (npm run setup -- --vlm), when it runs without an
    installation: with MLX, or with transformers if EARTH_EXPLORER_TEST_VLM is 1, as that takes minutes. Else None."""
    from earth_explorer import vlm_models

    try:
        choice = vlm_models.choose(vlm_models.DEFAULT)
    except Exception:  # Not downloaded, or Docling's VLM packages not installed.
        return None
    if choice.install:
        choice = choice.fallback
    if choice and choice.engine == "transformers" and os.environ.get("EARTH_EXPLORER_TEST_VLM") != "1":
        return None
    return choice


DEFAULT_VLM = default_vlm()


@unittest.skipUnless(DEFAULT_VLM, "granite_docling_v2_500m is not ready with MLX: run npm run setup -- --vlm, or set "
                                  "EARTH_EXPLORER_TEST_VLM=1 to test it with transformers")
class VlmTest(unittest.TestCase):
    """A real conversion with a vision-language model (plan of Docling's models, step 4)."""

    def test_a_pdf_and_an_image_with_one_model(self):
        from earth_explorer import converter

        folder = Path(tempfile.mkdtemp())
        samples.pdf(folder / "report.pdf")
        samples.scanned_pdf(folder / "scan.pdf")
        import pypdfium2

        document = pypdfium2.PdfDocument(str(folder / "scan.pdf"))
        document[0].render(scale=1.5).to_pil().save(folder / "scan.png")
        document.close()
        model = DEFAULT_VLM.request()
        with mock.patch.object(pdf_models, "missing", return_value="The standard models are not needed."):
            pdf = converter.convert_file(folder / "report.pdf", "pdf", folder / "report.dclx", model=model)
            image = converter.convert_file(folder / "scan.png", "image", folder / "scan.dclx", model=model)
        for found in (pdf, image):
            self.assertEqual((found["pipeline"], found["model"], found["engine"], found["model_revision"]),
                             ("vlm", "granite_docling_v2_500m", DEFAULT_VLM.engine, DEFAULT_VLM.revision))
            self.assertTrue(found["engine_version"])
        self.assertEqual((pdf["pages"], image["pages"]), (2, 1))
        with zipfile.ZipFile(folder / "report.dclx") as archive:
            self.assertTrue({"pages/1.png", "pages/2.png"} <= set(archive.namelist()))
            self.assertIn("Basin", archive.read("document.xml").decode())
        # One converter, and one pipeline with one model, for the PDF and the image.
        used = converter.vlm_converter(**model)
        self.assertEqual(len(used.initialized_pipelines), 1)


@unittest.skipUnless(MODELS, NO_MODELS)
class PdfTest(unittest.TestCase):
    worker: Worker

    @classmethod
    def setUpClass(cls):
        cls.worker = Worker()
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.site = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.close()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.papers = self.root / "user" / "papers"
        self.papers.mkdir(parents=True)
        environment = mock.patch.dict(os.environ, {
            "EARTH_EXPLORER_HOME": str(self.root / "home"), "HOME": str(self.root / "user"),
            "EARTH_EXPLORER_TEST_LOCAL_PAGES": "1", "DOCLING_CACHE_DIR": CACHE,
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)

    def test_text_and_scanned_pdfs_in_a_folder(self):
        samples.pdf(self.papers / "report.pdf")
        samples.scanned_pdf(self.papers / "scan.pdf")
        adding = LibraryAdd(self.assets, self.worker)
        jobs = Jobs(self.assets.catalogue, [adding.kind])
        jobs.start_runner()
        self.addCleanup(jobs.close)
        job_no = adding.create(jobs, {"sources": [str(self.papers)]}, "session-1")
        jobs.wait(job_no)
        job = jobs.read(job_no)
        self.assertEqual(job["overview"]["lines"][:3], [
            "2 files to convert:", "· 2 PDF: in the app with models", "3 pages for Docling's models: less than a minute."])
        jobs.start(job_no, job["revision"])
        jobs.wait(job_no, seconds=300)
        self.assertEqual(jobs.read(job_no)["state"], "done")
        found = {asset["title"]: asset for asset in self.assets.list_page("unstructured")["assets"]}
        self.assertEqual(set(found), {"Tarim Basin", "Scanned report on the Tarim Basin"})
        report = found["Tarim Basin"]["versions"][-1]
        self.assertEqual((report["format"], report["pages"]), ("pdf", 2))
        # The standard pipeline, with the layout model and the commit of its weights.
        made = report["conversion"]
        self.assertEqual((made["converter"], made["pipeline"], made["model_repo"], made["reported"]),
                         ("app_models", "standard", "docling-project/docling-layout-heron", "app"))
        self.assertEqual(made["model_revision"], pdf_models.revision_of(pdf_models.LAYOUT))
        self.assertRegex(made["model_revision"], r"^[0-9a-f]{40}$")
        with zipfile.ZipFile(self.assets.document_path(found["Tarim Basin"], report)) as archive:
            self.assertTrue({"pages/1.png", "pages/2.png"} <= set(archive.namelist()))
            self.assertIn("Junggar Basin", archive.read("document.xml").decode())

    def test_known_pdfs_are_linked_without_models(self):
        # A link needs no converter: content that is in the library is linked even when no model can read PDFs. Only
        # the files that must be converted are skipped (plan of Docling's models, step 1).
        adding = LibraryAdd(self.assets, self.worker)
        jobs = Jobs(self.assets.catalogue, [adding.kind])
        jobs.start_runner()
        self.addCleanup(jobs.close)

        def add(*given, **options):
            job_no = adding.create(jobs, {"sources": list(given), **options}, "session-1")
            jobs.wait(job_no)
            items = {item["label"]: item for item in jobs.items_page(job_no, limit=100,
                                                                    describe=adding.describe_items)["items"]}
            return job_no, items

        def run(job_no):
            jobs.start(job_no, jobs.read(job_no)["revision"])
            jobs.wait(job_no, seconds=300)
            return jobs.read(job_no)

        report = self.papers / "report.pdf"
        samples.pdf(report)
        self.assertEqual(run(add(str(report))[0])["state"], "done")
        copies = self.root / "user" / "copies"
        copies.mkdir()
        shutil.copy(report, copies / "report copy.pdf")
        # Two copies of a PDF that is not in the library: both need a converter, also the second.
        other = report.read_bytes() + b"% another PDF\n"
        for name in ("new.pdf", "new again.pdf"):
            (copies / name).write_bytes(other)
        with mock.patch.object(library_add.pdf_models, "missing", return_value="PDFs need Docling's models."):
            job_no, items = add("~/copies")
            self.assertEqual({name: (item["state"], item["reason"]) for name, item in items.items()}, {
                "report copy.pdf": ("planned", "Already in the library as “Tarim Basin”."),
                "new.pdf": ("skipped", "PDFs need Docling's models."),
                "new again.pdf": ("skipped", "PDFs need Docling's models."),
            })
            self.assertEqual((run(job_no)["state"], jobs.read(job_no)["counts"]), ("done", {"done": 1, "skipped": 2}))
            # Unchanged, into a collection: linked. With --again it must be converted: no converter.
            job_no, items = add(str(report), collection="Basins")
            self.assertEqual(items["report.pdf"]["state"], "planned")
            self.assertEqual(run(job_no)["state"], "done")
            _, items = add(str(report), again=True)
            self.assertEqual((items["report.pdf"]["state"], items["report.pdf"]["reason"]),
                             ("skipped", "PDFs need Docling's models."))
        [document] = self.assets.list_page("unstructured")["assets"]
        with self.assets.catalogue.reading() as db:
            self.assertEqual(len(sources.sources_of(db, document["id"])), 2)
        self.assertEqual(adding.collections.read("Basins")["documents"], 1)

        # A link whose document is gone at Start must be converted, and only Docling in the app may do it.
        shutil.copy(report, copies / "third copy.pdf")
        with mock.patch.object(library_add.pdf_models, "missing", return_value="PDFs need Docling's models."):
            job_no, items = add(str(copies / "third copy.pdf"))
            self.assertEqual(items["third copy.pdf"]["state"], "planned")
            with mock.patch.object(self.assets, "link_source", return_value=sources.Decision("new")):
                self.assertEqual(run(job_no)["state"], "failed")
        failed = jobs.items_page(job_no, limit=10, describe=adding.describe_items)["items"][0]
        self.assertEqual((failed["state"], failed["reason"]), (
            "failed", "It was planned as a link, but now it must be converted, and Docling in the app can't. "
                      "PDFs need Docling's models."))

    def read(self, box, url):
        async def call():
            async with httpx.AsyncClient() as client:
                box.client = client
                return await tools.read_webpage(box, {"url": url}, lambda _: None)
        return asyncio.run(call())

    def test_read_webpage_reads_a_pdf(self):
        made = self.root / "made"
        made.mkdir()
        samples.pdf(made / "report.pdf")
        content = (made / "report.pdf").read_bytes()
        site = mock.patch.dict(Site.files, {
            "/report.pdf": ("application/pdf", content),
            # A general type: the first bytes decide.
            "/get?id=3": ("application/octet-stream", content),
            "/fake.pdf": ("application/octet-stream", b"PK not a PDF"),
            "/other.pdf": ("application/pdf", content),
        }, clear=True)
        site.start()
        self.addCleanup(site.stop)
        box = tools.Toolbox(None, None, self.assets)
        box.worker = self.worker
        read, summary = self.read(box, f"{self.site}/report.pdf")
        self.assertEqual(read["title"], "Tarim Basin")
        self.assertIn("Tarim Basin", read["start"])
        self.assertIn("saved in the library", summary)
        asset = self.assets.find(f"web:{self.site}/report.pdf", "unstructured")
        self.assertEqual((asset["origin"]["type"], asset["versions"][-1]["format"]), ("web", "pdf"))
        # The download went to the trash, not into staging/.
        self.assertEqual([path.name for path in (self.root / "home" / "staging").iterdir()], [])
        self.assertEqual(self.read(box, f"{self.site}/get?id=3")[0]["title"], "Tarim Basin")
        with self.assertRaisesRegex(tools.ToolError, "not a web page or a PDF"):
            self.read(box, f"{self.site}/fake.pdf")
        # At most 100 pages for a model; also for a PDF that is in the library already.
        with mock.patch.object(tools, "MAX_PDF_PAGES", 1):
            with self.assertRaisesRegex(tools.ToolError, "2 pages, more than 1. Ask the user to add it with /library add"):
                self.read(box, f"{self.site}/report.pdf")
        with mock.patch.object(pdf_models, "missing", return_value="PDFs and images need Docling's models."):
            with self.assertRaisesRegex(tools.ToolError, "need Docling's models. Or ask the user"):
                self.read(box, f"{self.site}/other.pdf")


if __name__ == "__main__":
    unittest.main()
