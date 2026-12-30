"""Addresses in /library add, /library delete and /library reconvert (library_add.py, assets.py)."""

import asyncio
import http.server
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import samples
from earth_explorer import document_edits, jobs, models, tools
from earth_explorer.archive_editor import Edit
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import Library
from earth_explorer.editing import checked_columns
from earth_explorer.jobs import Jobs
from earth_explorer.library_add import LibraryAdd, LibraryReconvert
from earth_explorer.main import delete_document
from earth_explorer.settings import AppError
from earth_explorer.store import sources
from earth_explorer.workers import ConversionFailed, Worker

# What the test site serves: a path, its content type, and the sample or the bytes.
SITE = {
    "/basins.html": ("text/html; charset=utf-8", b"<html><head><title>Basins</title></head><body><nav>Menu</nav>"
                                                 b"<main><h1>Tarim Basin</h1><p>An endorheic basin.</p></main></body></html>"),
    "/files/get?id=7": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "/notes": ("text/markdown", "md"),
    "/report.pdf": ("text/html", b"<html><body>Not a PDF</body></html>"),
    "/moved": ("redirect", b"/basins.html"),
}


class Site(http.server.BaseHTTPRequestHandler):
    files: dict[str, tuple[str, bytes]] = {}

    def do_GET(self):  # noqa: N802 (the name that http.server calls)
        found = self.files.get(self.path)
        if not found:
            self.send_error(404)
            return
        kind, body = found
        if kind == "redirect":
            self.send_response(302)
            self.send_header("Location", body.decode())
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class LibraryMoreTest(unittest.TestCase):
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
        self.user = self.root / "user"
        self.papers = self.user / "papers"
        self.papers.mkdir(parents=True)
        environment = mock.patch.dict(os.environ, {
            "EARTH_EXPLORER_HOME": str(self.root / "home"), "HOME": str(self.user),
            "EARTH_EXPLORER_TEST_LOCAL_PAGES": "1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        made = self.root / "made"
        made.mkdir()
        files = {}
        for path, (kind, content) in SITE.items():
            files[path] = (kind, content if isinstance(content, bytes) else samples.make(made, content).read_bytes())
        site = mock.patch.dict(Site.files, files, clear=True)
        site.start()
        self.addCleanup(site.stop)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        self.collections = CollectionStore(self.assets)
        self.adding = LibraryAdd(self.assets, self.worker, self.collections)
        self.reconverting = LibraryReconvert(self.adding)
        self.jobs = Jobs(self.assets.catalogue, [self.adding.kind, self.reconverting.kind])
        self.jobs.start_runner()
        self.addCleanup(self.jobs.close)

    def add(self, *given, **options):
        job_no = self.adding.create(self.jobs, {"sources": list(given), **options}, "session-1")
        self.jobs.wait(job_no)
        return job_no

    def run_job(self, job_no):
        job = self.jobs.read(job_no)
        self.jobs.start(job_no, job["revision"])
        self.jobs.wait(job_no, seconds=120)
        return self.jobs.read(job_no)

    def items(self, job_no, describe=None):
        return {item["label"]: item for item in self.jobs.items_page(
            job_no, limit=100, describe=describe or self.adding.describe_items)["items"]}

    def downloads(self):
        return sorted(path.name for path in (self.root / "home" / "staging").glob("download_*"))

    def test_addresses(self):
        page, word, notes, wrong = (f"{self.site}{path}" for path in ("/basins.html", "/files/get?id=7", "/notes", "/report.pdf"))
        job_no = self.add(page, word, notes, wrong, f"{self.site}/gone", f"{self.site}/moved")
        self.assertEqual(self.jobs.read(job_no)["title"], f"{page} and 5 more")
        items = self.items(job_no)
        self.assertEqual({label: item["state"] for label, item in items.items()}, {
            page: "planned", word: "planned", notes: "planned", wrong: "skipped", f"{self.site}/gone": "skipped",
            f"{self.site}/moved": "planned"})
        self.assertIn("the site says text/html, but the name ends in .pdf", items[wrong]["reason"])
        self.assertIn("error 404", items[f"{self.site}/gone"]["reason"])
        self.assertEqual([items[label]["detail"].split(" · ")[0] for label in (page, word, notes)], ["HTML", "DOCX", "Markdown"])
        # The redirect gives the same page: it is linked to it.
        self.assertIn("already in the library from another place", " ".join(self.jobs.read(job_no)["overview"]["lines"]))
        self.assertEqual(len(self.downloads()), 6)
        job = self.run_job(job_no)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["overview"]["outcomes"], {"new": 3, "link": 1})
        documents = {asset["origin"]["url"]: asset for asset in self.assets.all("unstructured")}
        self.assertEqual(set(documents), {page, word, notes})
        # The page is read as read_webpage reads it: only its content, with its title, and the same key.
        self.assertEqual(documents[page]["title"], "Basins")
        self.assertEqual(self.assets.find(f"web:{page}", "unstructured")["id"], documents[page]["id"])
        self.assertEqual(documents[word]["versions"][0]["format"], "docx")
        # The same addresses again: unchanged. A changed page is a new version of the same document.
        self.assertEqual(self.jobs.read(self.add(page, word))["message"], "Nothing to do.")
        Site.files["/basins.html"] = ("text/html", Site.files["/basins.html"][1].replace(b"endorheic", b"closed"))
        job = self.run_job(self.add(page))
        self.assertEqual(job["overview"]["outcomes"], {"version": 1})
        self.assertEqual(len(self.assets.read(documents[page]["id"])["versions"]), 2)
        # The downloads of finished jobs go to the trash when something is added next.
        self.adding.tidy(self.jobs)
        self.assertEqual(self.downloads(), [])
        with mock.patch("earth_explorer.services.is_enabled", return_value=False), \
                self.assertRaisesRegex(AppError, "Web pages"):
            self.add(page)

    def library_file(self, name):
        samples.make(self.papers, name)
        job = self.run_job(self.add(f"~/papers/{samples.MAKERS[name][0]}"))
        self.assertEqual(job["state"], "done")
        return next(asset for asset in self.assets.all("unstructured")
                    if asset["origin"].get("path", "").endswith(samples.MAKERS[name][0]))

    def test_trash_folders_from_many_threads(self):
        # Jobs move folders to the trash from several threads in the same second: each gets its own folder.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(16) as pool:
            folders = list(pool.map(lambda index: self.assets.trash_folder(f"item_{index}"), range(64)))
        self.assertEqual(len({folder.parent for folder in folders}), 64)

    def test_delete(self):
        notes = self.library_file("md")
        (self.papers / "notes.md").write_text("# Notes\n\nChanged.\n")
        self.run_job(self.add("~/papers/notes.md"))
        self.collections.create("Tarim")
        self.collections.add("Tarim", [notes["id"]])
        found = self.assets.named_documents([notes["id"][:8]])
        self.assertEqual([(asset["id"], numbers) for asset, numbers in found], [(notes["id"], [1, 2])])
        self.assertEqual(self.assets.named_documents([f"{notes['id'][:8]}_v1"])[0][1], [1])
        self.assertEqual(self.assets.delete_documents([notes["id"][:8]], 2), 1)
        self.assertEqual([version["number"] for version in self.assets.read(notes["id"])["versions"]], [1])
        self.assertEqual(self.assets.delete_documents([notes["id"]]), 1)
        self.assertIsNone(self.assets.read(notes["id"]))
        # The collection keeps it, shown as in the trash; the file on the disk is still there.
        self.assertEqual(self.collections.read("Tarim")["in_trash"], 1)
        self.assertTrue((self.papers / "notes.md").exists())
        table, _ = self.assets.add_table("Basins", checked_columns([{"name": "basin", "kind": "text"}]), [["Tarim"]],
                                         {"type": "app"}, "")
        description = self.collections.read("Tarim")["description_document"]
        for wrong, message in ((table["id"][:8], "is a table"), (description, "description of a collection"),
                               ("12345678", "no document"), (notes["id"][:8], "no document")):
            with self.assertRaisesRegex(AppError, message):
                self.assets.named_documents([wrong])

    def test_a_document_that_a_job_writes_to_is_not_deleted(self):
        notes = self.library_file("md")
        job_no = self.reconverting.create(self.jobs, {"ids": [notes["id"][:8]]})
        self.jobs.wait(job_no)
        with self.assertRaisesRegex(AppError, f"Job #{job_no} uses"):
            self.assets.delete_documents([notes["id"][:8]])
        self.jobs.cancel(job_no)
        self.assertEqual(self.assets.delete_documents([notes["id"][:8]]), 1)

    def test_delete_moves_only_what_the_confirmation_showed(self):
        # Review L6: a version saved after the preview stays, and the one-version delete waits for a job too.
        notes = self.library_file("md")
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(assets=self.assets)))
        shown = {notes["id"]: [1]}
        (self.papers / "notes.md").write_text("# Notes\n\nChanged.\n")
        self.run_job(self.add("~/papers/notes.md"))
        with self.assertRaisesRegex(AppError, "“Notes” changed since you were asked: it has versions 1, 2 now. "
                                              "Nothing was moved. Ask again."):
            delete_document(request, {"ids": [notes["id"][:8]], "expected": shown})
        self.assertEqual([version["number"] for version in self.assets.read(notes["id"])["versions"]], [1, 2])
        with self.assertRaisesRegex(AppError, "Nothing was moved"):
            delete_document(request, {"ids": [notes["id"][:8]], "expected": {}})
        # Review §20 L6: without the versions that the confirmation showed, nothing moves.
        for request_without in ({"ids": [notes["id"][:8]]}, {"ids": [notes["id"][:8]], "expected": None}):
            with self.assertRaisesRegex(AppError, "Nothing was moved"):
                delete_document(request, request_without)
            self.assertEqual([version["number"] for version in self.assets.read(notes["id"])["versions"]], [1, 2])
        self.assertEqual(delete_document(request, {"ids": [notes["id"][:8]], "expected": {notes["id"]: [1, 2]}}),
                         {"result": {"moved": 2}})
        # One version from the Library view: refused while a job writes to the document.
        other = self.library_file("docx")
        job_no = self.reconverting.create(self.jobs, {"ids": [other["id"][:8]]})
        self.jobs.wait(job_no)
        with self.assertRaisesRegex(AppError, f"Job #{job_no} uses"):
            delete_document(request, {"id": other["id"], "version": 1})
        self.jobs.cancel(job_no)
        with mock.patch("earth_explorer.main.asset_page", return_value={"result": "page"}):
            self.assertEqual(delete_document(request, {"id": other["id"], "version": 1}), {"result": "page"})
        self.assertIsNone(self.assets.read(other["id"]))

    def test_an_older_version_has_its_own_title(self):
        # Review L7: the screen note and what the model reads name the version that is open, not the document now.
        notes = self.library_file("md")
        (self.papers / "notes.md").write_text("# Bravo\n\nOther text.\n")
        self.run_job(self.add("~/papers/notes.md"))
        old, new = self.assets.read(notes["id"])["versions"]
        self.assertNotEqual(old["title"], new["title"])
        box = tools.Toolbox(None, None, self.assets)
        reference = tools.reference(notes, old)
        shown = {"v": 1, "view": "library", "mode": "document", "status": "ready", "document": reference}
        self.assertIn(f"the document \"{old['title']}\" (document_id {reference}", models.screen_note(box, shown))
        # A picture or a table of it on its own only when the version has it: this one has no pictures, so only the
        # document is on screen (test_screen_context.py has a picture that is there).
        picture = {**shown, "part": {"kind": "picture", "number": 3, "display": "standalone"}}
        self.assertNotIn("looking at", models.screen_note(box, picture))
        self.assertNotIn("looking at", models.screen_note(box, {**shown, "part": {"kind": "table", "number": "3"}}))
        self.assertEqual(tools.describe_document(box, *self.assets.resolve(reference, "unstructured"), 100)["title"], old["title"])
        self.assertEqual(box.document_title(reference), old["title"])
        self.assertEqual(box.document_title(tools.reference(notes, new)), "Bravo")

    def test_a_large_original_is_not_read_again(self):
        # Review L8: the 50 MB limit holds also when read_webpage finds the address in the library.
        asset = {"id": "a" * 8, "title": "Report", "versions": [{"number": 1, "pages": 3, "original_bytes": 60_000_000,
                                                                "created": "2099-01-01T00:00:00.000Z"}]}
        box = SimpleNamespace(assets=SimpleNamespace(find=lambda *_: asset))
        with self.assertRaisesRegex(tools.ToolError, "larger than 50 MB. Ask the user to add it with /library add"):
            asyncio.run(tools.read_webpage(box, {"url": "https://example.org/report.pdf"}, lambda _: None))

    def test_a_failed_item_gives_the_model_no_key_or_folder(self):
        # Review §20 L5: the real item names and reasons reach the model through list_jobs, for the list and one job.
        Site.files["/private/notes.md?token=FAKE_SECRET"] = Site.files["/notes"]
        address = f"{self.site}/private/notes.md?token=FAKE_SECRET"
        folder = self.user / "Project Atlas" / "private" / "deep"
        folder.mkdir(parents=True)
        (folder / "map.md").write_text("# Map\n\nText.\n")
        failure = ConversionFailed("Docling failed on /Users/me/Project Atlas/private/map.pdf and "
                                   "C:\\Users\\me\\Project Atlas\\secret plans\\x.pdf?token=FAKE_SECRET")
        with mock.patch.object(self.worker, "convert", side_effect=failure):
            job = self.run_job(self.add(address, "~/Project Atlas/private"))
        self.assertEqual(job["state"], "failed")
        box = SimpleNamespace(jobs=self.jobs)
        one, _ = asyncio.run(tools.list_jobs(box, {"job": job["number"]}, lambda _: None))
        listed, _ = asyncio.run(tools.list_jobs(box, {}, lambda _: None))
        self.assertEqual(sorted(item["name"] for item in one["failed_items"]), ["map.md", "notes.md"])
        self.assertEqual({item["reason"] for item in one["failed_items"]}, {"Docling could not convert this file."})
        self.assertEqual(one["title"], "notes.md and 1 more")
        serialized = json.dumps(one) + json.dumps(listed)
        for text in ("FAKE_SECRET", "token", "Project Atlas", "Atlas", "deep", "/Users", "secret plans", "127.0.0.1"):
            self.assertNotIn(text, serialized)
        # The user still sees the whole reason in /jobs.
        self.assertIn("Project Atlas", self.items(job["number"])[address]["reason"])

    def settle(self, jobs=None):
        jobs = jobs or self.jobs
        for _ in range(200):
            if not jobs.running:
                return
            time.sleep(0.05)
        self.fail("An item still runs.")

    def test_stop_wins_over_a_binding_and_waits_for_a_publication(self):
        # Review §20 L10: Stop and each step that changes the library take the same lock.
        notes = self.library_file("md")
        self.collections.create("Tarim")
        (self.user / "copy").mkdir()
        (self.user / "copy" / "notes.md").write_bytes((self.papers / "notes.md").read_bytes())
        reached, go = threading.Event(), threading.Event()
        check = LibraryAdd.check_file

        def held_check(*args):
            check(*args)
            reached.set()
            go.wait(10)

        # Stop after the check of a copy: it is not bound, and the collection does not change.
        linked = self.add("~/copy/notes.md", collection="Tarim")
        with mock.patch.object(LibraryAdd, "check_file", staticmethod(held_check)):
            self.jobs.start(linked, self.jobs.read(linked)["revision"])
            self.assertTrue(reached.wait(10))
            self.jobs.stop(linked)
            go.set()
            self.settle()
        self.assertEqual([item["state"] for item in self.items(linked).values()], ["stopped"])
        with self.assets.catalogue.reading() as db:
            self.assertEqual(len(sources.sources_of(db, notes["id"])), 1)
        self.assertEqual(self.collections.read("Tarim")["documents"], 0)
        # Stop while a version is saved: Stop waits for it, and the item is done.
        (self.papers / "fresh.md").write_text("# Fresh\n\nText.\n")
        published = self.add("~/papers/fresh.md")
        reached.clear()
        go.clear()
        publish = self.assets.publish_source

        def held_publish(*args, **options):
            reached.set()
            go.wait(10)
            return publish(*args, **options)

        with mock.patch.object(self.assets, "publish_source", held_publish):
            self.jobs.start(published, self.jobs.read(published)["revision"])
            self.assertTrue(reached.wait(60))
            stopper = threading.Thread(target=self.jobs.stop, args=(published,))
            stopper.start()
            time.sleep(0.3)
            self.assertTrue(stopper.is_alive())
            go.set()
            stopper.join(10)
            self.settle()
        self.assertEqual([item["state"] for item in self.items(published).values()], ["done"])
        self.assertIn("Fresh", [asset["title"] for asset in self.assets.all("unstructured")])
        # After a restart, both jobs stay stopped, and so do their items.
        self.jobs.close()
        # Publication committed but the process died before recording the result or finishing the attempt.
        def lost_result(db):
            db.execute("UPDATE job_items SET state = 'running' WHERE job_no = ?", (published,))
            db.execute("UPDATE library_add_items SET result_number = NULL, result_asset = NULL, outcome = NULL "
                       "WHERE job_no = ?", (published,))

        self.assets.catalogue.write(lost_result)
        again = Jobs(self.assets.catalogue, [self.adding.kind, self.reconverting.kind])
        again.start_runner()
        self.addCleanup(again.close)
        time.sleep(0.5)
        self.assertEqual([again.read(number)["state"] for number in (linked, published)], ["stopped", "stopped"])
        self.assertEqual([item["state"] for item in again.items_page(linked)["items"]], ["stopped"])
        [saved] = again.items_page(published, describe=self.adding.describe_items)["items"]
        self.assertEqual((saved["state"], saved["version"]), ("done", 1))
        with self.assets.catalogue.reading() as db:
            self.assertEqual(len(sources.sources_of(db, notes["id"])), 1)

    def test_restart_finishes_collection_and_recovers_reconversion(self):
        path = samples.make(self.papers, "md")
        number = self.add(str(path), collection="Tarim")
        with mock.patch.object(self.collections, "add", side_effect=RuntimeError("interrupted")):
            self.assertEqual(self.run_job(number)["state"], "failed")
        self.settle()
        self.jobs.close()
        path.unlink()  # Recovery must use the receipt even if the original has since disappeared.

        def restart(job_no):
            def interrupted(db):
                db.execute("UPDATE jobs SET state = 'running' WHERE job_no = ?", (job_no,))
                db.execute("UPDATE job_items SET state = 'running' WHERE job_no = ?", (job_no,))
                db.execute("UPDATE library_reconvert_items SET result_number = NULL WHERE job_no = ?", (job_no,))

            self.assets.catalogue.write(interrupted)
            self.jobs = Jobs(self.assets.catalogue, [self.adding.kind, self.reconverting.kind])
            self.addCleanup(self.jobs.close)
            with mock.patch.object(self.worker, "convert", side_effect=AssertionError("converted twice")):
                self.jobs.start_runner()
                self.assertEqual(self.jobs.wait(job_no), "done")

        restart(number)
        self.assertEqual(self.collections.read("Tarim")["documents"], 1)
        [saved] = self.items(number).values()
        again = self.reconverting.create(self.jobs, {"ids": [saved["asset_id"][:8]]})
        self.jobs.wait(again)
        self.assertEqual(self.run_job(again)["state"], "done")
        self.jobs.close()
        restart(again)
        with self.assets.catalogue.reading() as db:
            result = db.execute("SELECT result_number FROM library_reconvert_items WHERE job_no = ?", (again,)).fetchone()
        self.assertEqual(result[0], 2)
        self.assertEqual(len(self.assets.read(saved["asset_id"])["versions"]), 2)

    def test_names_for_a_model(self):
        for locator, name in (("https://example.org/a/notes.md?token=X#part", "notes.md"),
                              ("https://example.org/?token=X", "example.org"), ("https://example.org", "example.org"),
                              ("https://example.org/a%20b.pdf", "a b.pdf"),
                              ("https://example.org/private%2Fnotes.md%3Ftoken%3DX", "Document"),
                              ("https://example.org/private%5Cnotes.md", "notes.md"),
                              ("https://example.org/private%252Fnotes.md", "Document"),
                              ("https://example.org/x%23secret", "Document"),
                              ("https://example.org/x%3Ftoken%3D%2Fsecret", "Document"), ("~/Project Atlas/private/map.pdf", "map.pdf"),
                              ("C:\\Users\\me\\Project Atlas\\x.pdf", "x.pdf"), ("private/deep/", "deep"),
                              ("map.pdf", "map.pdf")):
            self.assertEqual(jobs.last_name(locator), name, locator)

    def test_reconvert(self):
        notes = self.library_file("md")
        before = self.assets.read(notes["id"])
        job_no = self.reconverting.create(self.jobs, {"ids": [f"{notes['id'][:8]}_v1"]})
        self.jobs.wait(job_no)
        # The overview is read also during the scan, when the items have no route yet.
        with self.assets.catalogue.reading() as db:
            self.assertEqual(self.reconverting.overview(db, job_no)["lines"][0],
                             "1 document to convert again, each into a new version:")
            db.execute("SAVEPOINT scanning")
            db.execute("UPDATE library_reconvert_items SET route = NULL WHERE job_no = ?", (job_no,))
            self.assertEqual(self.reconverting.overview(db, job_no)["lines"], [])
            db.execute("ROLLBACK TO scanning")
        job = self.jobs.read(job_no)
        self.assertEqual(job["overview"]["lines"], ["1 document to convert again, each into a new version:",
                                                   "· 1 document in the app"])
        job = self.run_job(job_no)
        self.assertEqual((job["state"], job["overview"]["outcomes"]), ("done", {"version": 1}))
        after = self.assets.read(notes["id"])
        self.assertEqual([version["number"] for version in after["versions"]], [1, 2])
        self.assertEqual(after["origin"], before["origin"])
        # Each version says how it was made: added and reconverted with Docling's simple pipeline, in the app.
        for version, converter in zip(after["versions"], ("app", "app"), strict=True):
            made = version["conversion"]
            self.assertEqual((made["converter"], made["pipeline"], made["reported"], made["status"]),
                             (converter, "simple", "app", "success"))
            self.assertTrue(made["docling"])
            self.assertNotIn("model", made)
        item = next(iter(self.items(job_no, self.reconverting.describe_items).values()))
        self.assertEqual((item["asset"], item["detail"]), (f"{notes['id'][:8]}_v2", "Markdown · version 1"))
        # A document that was added as a DCLX has nothing to convert again.
        kept = self.root / "kept"
        kept.mkdir()
        dclx = next(self.assets.directory.glob(f"{notes['id']}/v1/*.dclx"))
        (self.papers / "kept.dclx").write_bytes(dclx.read_bytes())
        job = self.run_job(self.add("~/papers/kept.dclx", again=True))
        self.assertEqual(job["state"], "done")
        imported = next(asset for asset in self.assets.all("unstructured") if asset["origin"].get("path", "").endswith("kept.dclx"))
        self.assertEqual((imported["versions"][-1]["conversion"]["converter"], imported["versions"][-1]["conversion"]["pipeline"]),
                         ("import", "import"))
        job_no = self.reconverting.create(self.jobs, {"ids": [imported["id"][:8]]})
        self.jobs.wait(job_no)
        self.assertEqual(self.jobs.read(job_no)["message"], "Nothing to do.")

    def test_reconvert_a_document_with_descriptions(self):
        """The original is that of the converted version. The new conversion has no descriptions, and the old versions keep theirs."""
        notes = self.library_file("html")
        library = Library()
        done = document_edits.publish(self.assets, library, notes["id"], 1, [Edit("table", 1, None, "What the table says.")], "describe_tables", None, str(uuid4()))
        self.assertEqual((done.number, len(done.done), done.refused), (2, 1, []))
        job_no = self.reconverting.create(self.jobs, {"ids": [notes["id"][:8]]})
        self.jobs.wait(job_no)
        job = self.run_job(job_no)
        self.assertEqual((job["state"], job["overview"]["outcomes"]), ("done", {"version": 1}))
        after = self.assets.read(notes["id"])
        self.assertEqual([version["number"] for version in after["versions"]], [1, 2, 3])
        said = [library.descriptions(self.assets.document_path(after, {"number": number})) for number in (1, 2, 3)]
        self.assertEqual(said, [{}, {("table", 1): "What the table says."}, {}])


if __name__ == "__main__":
    unittest.main()
