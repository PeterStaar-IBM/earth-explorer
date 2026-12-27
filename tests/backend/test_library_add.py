"""Files and folders into the library: the scan, the overview, Start, and what each file becomes (library_add.py)."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import samples
from earth_explorer import library_add
from earth_explorer.assets import AssetStore
from earth_explorer.jobs import Jobs
from earth_explorer.library_add import LibraryAdd
from earth_explorer.settings import AppError
from earth_explorer.store import sources
from earth_explorer.workers import Worker


class LibraryAddTest(unittest.TestCase):
    worker: Worker

    @classmethod
    def setUpClass(cls):
        # One worker for all tests: it loads Docling once.
        cls.worker = Worker()

    @classmethod
    def tearDownClass(cls):
        cls.worker.close()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.user = self.root / "user"
        self.papers = self.user / "papers"
        self.papers.mkdir(parents=True)
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.root / "home"), "HOME": str(self.user)})
        environment.start()
        self.addCleanup(environment.stop)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        self.adding = LibraryAdd(self.assets, self.worker)
        self.jobs = Jobs(self.assets.catalogue, [self.adding.kind])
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

    def items(self, job_no):
        return {item["label"]: item for item in self.jobs.items_page(job_no, limit=100,
                                                                     describe=self.adding.describe_items)["items"]}

    def documents(self):
        return sorted((asset for asset in self.assets.all("unstructured") if asset["origin"]["type"] == "file"),
                      key=lambda asset: asset["origin"]["path"])

    def test_a_folder_of_mixed_files(self):
        # Without Docling's models (npm run setup -- --pdf), a PDF has no converter.
        missing = mock.patch.object(library_add.pdf_models, "missing", return_value="PDFs need Docling's models.")
        missing.start()
        self.addCleanup(missing.stop)
        for name in ("docx", "md", "html", "csv"):
            samples.make(self.papers, name)
        (self.papers / "2019").mkdir()
        samples.make(self.papers / "2019", "pptx")
        (self.papers / "archive.zip").write_bytes(b"PK\x05\x06" + b"\0" * 18)
        (self.papers / "scan.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (self.papers / ".notes.md").write_text("# Hidden\n")
        (self.papers / ".git").mkdir()
        (self.papers / ".git" / "HEAD.md").write_text("# Not read\n")
        (self.papers / "node_modules").mkdir()
        (self.papers / "~$report.docx").write_bytes(b"lock")
        (self.papers / "loading.md.crdownload").write_text("# Partial\n")
        (self.user / "elsewhere").mkdir()
        (self.papers / "linked").symlink_to(self.user / "elsewhere")

        job_no = self.add("~/papers")
        job = self.jobs.read(job_no)
        self.assertEqual((job["state"], job["title"], job["total"]), ("waiting_for_start", "~/papers", 5))
        lines = job["overview"]["lines"]
        self.assertEqual(lines[0], "5 files to convert:")
        self.assertRegex(lines[1], r"^· (1 \w+, ){4}1 \w+: in the app$")
        self.assertEqual(lines[2], "5 new documents")
        self.assertIn("1 not supported (1 .zip)", lines[-1])
        self.assertIn("3 hidden", lines[-1])
        self.assertIn("1 no converter", lines[-1])
        self.assertIn("2 being written", lines[-1])
        self.assertIn("1 not a regular file", lines[-1])
        items = self.items(job_no)
        self.assertEqual(items["scan.pdf"]["reason"], "PDFs need Docling's models.")
        self.assertNotIn(".git/HEAD.md", items)
        self.assertEqual(self.documents(), [])

        job = self.run_job(job_no)
        self.assertEqual((job["state"], job["counts"].get("done")), ("done", 5), self.items(job_no))
        documents = self.documents()
        self.assertEqual([document["origin"]["path"] for document in documents],
                         sorted(str(self.papers / name) for name in (
                             "report.docx", "notes.md", "page.html", "areas.csv", "2019/slides.pptx")))
        self.assertTrue(all(document["origin"]["type"] == "file" and "url" not in document["versions"][0]
                            for document in documents))
        self.assertEqual({document["title"] for document in documents} - {"areas"}, {samples.TITLE})
        item = self.items(job_no)["2019/slides.pptx"]
        self.assertEqual((item["outcome"], item["name"]), ("new", "slides.pptx"))
        with self.assets.catalogue.reading() as db:
            conversions = db.execute("SELECT converter, job_no, docling FROM conversions").fetchall()
        self.assertEqual({(row[0], row[1]) for row in conversions}, {("app", job_no)})
        self.assertTrue(all(row[2] for row in conversions))

    def test_same_changed_and_copied_files(self):
        report = samples.make(self.papers, "docx")
        notes = samples.make(self.papers, "md")
        self.assertEqual(self.run_job(self.add("~/papers"))["state"], "done")
        # Again: nothing changed, so there is nothing to do.
        again = self.add("~/papers")
        self.assertEqual((self.jobs.read(again)["state"], self.jobs.read(again)["message"]), ("done", "Nothing to do."))
        self.assertIn("2 unchanged", self.jobs.read(again)["overview"]["lines"][-1])
        # A changed file is a new version; a copy elsewhere is the same document with a second source.
        notes.write_text("# Basins of Central Asia\n\nMore text.\n")
        copies = self.user / "copies"
        copies.mkdir()
        shutil.copy(report, copies / "report copy.docx")
        job_no = self.add("~/papers", "~/copies")
        lines = self.jobs.read(job_no)["overview"]["lines"]
        self.assertIn("1 new version", lines)
        self.assertIn("1 file already in the library from another place: linked to it.", lines)
        self.run_job(job_no)
        documents = self.documents()
        self.assertEqual(len(documents), 2)
        by_path = {document["origin"]["path"]: document for document in documents}
        self.assertEqual(len(by_path[str(notes)]["versions"]), 2)
        with self.assets.catalogue.reading() as db:
            self.assertEqual(sources.sources_of(db, by_path[str(report)]["id"]),
                             [("file", str(copies / "report copy.docx")), ("file", str(report))])
        self.assertEqual(self.items(job_no)["report copy.docx"]["outcome"], "link")
        # One copy changes: it splits off as a new document, and the other keeps the old one.
        samples.docx(copies / "report copy.docx")
        with (copies / "report copy.docx").open("ab") as file:
            file.write(b"\0")
        job_no = self.add("~/copies")
        self.assertIn("1 changed copy: becomes a new document", self.jobs.read(job_no)["overview"]["lines"])
        self.run_job(job_no)
        self.assertEqual(len(self.documents()), 3)
        with self.assets.catalogue.reading() as db:
            self.assertEqual(sources.sources_of(db, by_path[str(report)]["id"]), [("file", str(report))])

    def test_two_copies_in_one_folder_are_one_document(self):
        first = samples.make(self.papers, "md")
        shutil.copy(first, self.papers / "notes again.md")
        job_no = self.add("~/papers")
        self.assertEqual(self.jobs.read(job_no)["overview"]["lines"][1], "· 1 Markdown: in the app")
        self.run_job(job_no)
        [document] = self.documents()
        with self.assets.catalogue.reading() as db:
            self.assertEqual(len(sources.sources_of(db, document["id"])), 2)

    def test_filters_flat_and_the_check_boxes(self):
        for name in ("docx", "md", "html"):
            samples.make(self.papers, name)
        (self.papers / "deep").mkdir()
        samples.make(self.papers / "deep", "csv")
        job = self.jobs.read(self.add("~/papers", only=["docx", "markdown", "csv"], skip=[".md"], flat=True))
        self.assertEqual(job["overview"]["lines"][:2], ["1 file to convert:", "· 1 DOCX: in the app"])
        self.assertIn("2 left out by --only or --skip", job["overview"]["lines"][-1])
        job_no = self.add("~/papers")
        shown = self.jobs.read(job_no)
        self.assertEqual({entry["format"]: entry["count"] for entry in shown["overview"]["formats"]},
                         {"docx": 1, "md": 1, "html": 1, "csv": 1})
        revision = self.adding.select(self.jobs, job_no, {"formats": {"md": False, "html": False}})
        with self.assertRaisesRegex(AppError, "overview changed"):
            self.jobs.start(job_no, shown["revision"])
        changed = self.jobs.read(job_no)
        self.assertEqual((changed["revision"], changed["total"]), (revision, 2))
        self.assertEqual({entry["format"]: entry["selected"] for entry in changed["overview"]["formats"]},
                         {"docx": True, "md": False, "html": False, "csv": True})
        self.adding.select(self.jobs, job_no, {"formats": {"html": True}})
        with self.assertRaisesRegex(AppError, "no pdf files"):
            self.adding.select(self.jobs, job_no, {"formats": {"pdf": True}})
        self.run_job(job_no)
        self.assertEqual(sorted(Path(document["origin"]["path"]).name for document in self.documents()),
                         ["areas.csv", "page.html", "report.docx"])

    def test_a_folder_into_a_collection(self):
        samples.make(self.papers, "md")
        (self.papers / "2019").mkdir()
        samples.make(self.papers / "2019", "docx")
        job_no = self.add("~/papers", collection="Tarim  Basin")
        self.assertEqual(self.jobs.read(job_no)["overview"]["lines"][-1], "Collection: Tarim Basin")
        self.run_job(job_no)
        members = self.adding.collections.members_page("tarim basin")["members"]
        self.assertEqual(sorted((member["path"], member["added_by_job"]) for member in members),
                         [("2019/report.docx", job_no), ("notes.md", job_no)])
        # Again, into another collection chosen in the overview: the unchanged files are only put in it.
        job_no = self.add("~/papers")
        overview = self.jobs.read(job_no)
        self.assertEqual((overview["state"], overview["message"]), ("done", "Nothing to do."))
        job_no = self.add("~/papers", dry_run=False, only=["md", "docx"])
        self.assertEqual(self.jobs.read(job_no)["state"], "done")
        samples.make(self.papers, "html")
        job_no = self.add("~/papers")
        self.assertEqual(self.jobs.read(job_no)["total"], 1)
        revision = self.adding.select(self.jobs, job_no, {"collection": "Basins"})
        job = self.jobs.read(job_no)
        self.assertEqual((job["revision"], job["total"]), (revision, 3))
        self.assertIn("2 files unchanged: only put in the collection.", job["overview"]["lines"])
        self.run_job(job_no)
        self.assertEqual(self.adding.collections.read("Basins")["documents"], 3)
        self.assertEqual(len(self.documents()), 3)
        with self.assertRaisesRegex(AppError, "name"):
            self.add("~/papers", collection="  ")

    def test_a_file_that_changes_after_the_scan_needs_review(self):
        notes = samples.make(self.papers, "md")
        job_no = self.add(str(notes))
        notes.write_text("# Basins of Central Asia\n\nOther text of the same length!!!!!!!\n"[:notes.stat().st_size])
        job = self.run_job(job_no)
        self.assertEqual((job["state"], job["counts"]), ("failed", {"needs_review": 1}))
        self.assertEqual(self.items(job_no)["notes.md"]["reason"],
                         library_add.CHANGED)
        self.assertEqual(self.documents(), [])

    def test_an_answer_for_another_file_is_converted_again_not_called_changed(self):
        # Job 2 of 2026-12-27: the worker gave each file the answer of the file before it, and the app said that the
        # files changed. A file that did not change is converted again, by a new worker.
        notes = samples.make(self.papers, "md")
        job_no = self.add(str(notes))
        convert = self.worker.convert
        answers = []

        def wrong_first(*args, **kwargs):
            found = convert(*args, **kwargs)
            answers.append(found)
            return {**found, "original_sha256": "0" * 64} if len(answers) == 1 else found

        with mock.patch.object(self.worker, "convert", side_effect=wrong_first):
            job = self.run_job(job_no)
        self.assertEqual((job["state"], job["counts"], len(answers)), ("done", {"done": 1}, 2))
        self.assertEqual(len(self.documents()), 1)

    def test_a_copy_that_changes_after_the_scan_is_not_linked(self):
        # Review L4: a planned link or an unchanged file is read again before its source or collection changes.
        notes = samples.make(self.papers, "md")
        self.run_job(self.add(str(notes)))
        [document] = self.documents()
        copies = self.user / "copies"
        copies.mkdir()
        copy = copies / "notes copy.md"
        shutil.copy(notes, copy)
        linked = self.add("~/copies", collection="Basins")
        unchanged = self.add(str(notes), collection="Rivers")
        for path in (copy, notes):
            path.write_text("# Other\n" + "x" * (path.stat().st_size - 8))
        for job_no, name in ((linked, "notes copy.md"), (unchanged, "notes.md")):
            job = self.run_job(job_no)
            self.assertEqual((job["state"], job["counts"]), ("failed", {"needs_review": 1}))
            self.assertEqual(self.items(job_no)[name]["reason"],
                             library_add.CHANGED)
        with self.assets.catalogue.reading() as db:
            self.assertEqual(sources.sources_of(db, document["id"]), [("file", str(notes))])
            self.assertIsNone(sources.bound_to(db, "file", str(copy)))
        self.assertEqual(self.adding.collections.list_page()["collections"], [])

    def test_only_the_current_version_is_the_same_content(self):
        # Review L3: content that only an old version has is a new document, not a link to what the document is now.
        first, second, third = (self.papers / name for name in ("a.md", "b.md", "c.md"))
        alpha = "# Alpha\n\nThe first text.\n"
        first.write_text(alpha)
        self.run_job(self.add(str(first)))
        first.write_text("# Bravo\n\nThe second text.\n")
        self.run_job(self.add(str(first)))
        [changed] = self.documents()
        self.assertEqual(len(changed["versions"]), 2)
        # Two candidates: a.md had Alpha before, c.md has it now. b.md links to c.md.
        third.write_text(alpha)
        self.run_job(self.add(str(third)))
        second.write_text(alpha)
        job_no = self.add(str(second), collection="Letters")
        self.run_job(job_no)
        documents = {document["origin"]["path"]: document for document in self.documents()}
        self.assertEqual(len(documents), 2)
        now = documents[str(third)]
        item = self.items(job_no)["b.md"]
        self.assertEqual((item["outcome"], item["asset_id"], item["version"]), ("link", now["id"], 1))
        with self.assets.catalogue.reading() as db:
            self.assertEqual(sources.bound_to(db, "file", str(second)), now["id"])
            self.assertEqual(sources.current_digest(db, now["id"]), library_add.digest(second))
        [member] = self.adding.collections.members_page("letters")["members"]
        self.assertEqual(member["asset"]["id"], now["id"])

    def test_a_damaged_file_fails_and_the_rest_goes_on(self):
        samples.make(self.papers, "md")
        (self.papers / "broken.docx").write_bytes(b"PK\x03\x04 not a document")
        job = self.run_job(self.add("~/papers"))
        self.assertEqual((job["state"], job["counts"]), ("done_with_errors", {"done": 1, "failed": 1}))
        self.assertEqual(len(self.documents()), 1)

    def test_dry_run(self):
        samples.make(self.papers, "md")
        job_no = self.add("~/papers", dry_run=True)
        self.assertEqual(self.jobs.read(job_no)["state"], "dry_run")
        self.assertEqual(self.documents(), [])

    def test_what_can_be_given(self):
        notes = samples.make(self.papers, "md")
        for given in ("papers/notes.md", "~/papers/notes.md", str(notes), f"file://{notes}",
                      f"file://localhost{notes}".replace(" ", "%20")):
            job_no = self.adding.create(self.jobs, {"sources": [given]})
            with self.jobs.catalogue.reading() as db:
                self.assertEqual(db.execute("SELECT locator FROM library_add_roots WHERE job_no = ?",
                                            (job_no,)).fetchone()[0], str(notes))
        refused = {
            "~/nothing": "is not there", "https://me:secret@example.org/a.pdf": "can't be read", "https:///a.pdf": "can't be read",
            "ftp://example.org/a.pdf": "not supported", "file://server/share/a.pdf": "not supported",
            str(self.root / "home"): "data of Earth Explorer",
        }
        for given, message in refused.items():
            with self.assertRaisesRegex(AppError, message):
                self.adding.create(self.jobs, {"sources": [given]})
        for payload, message in (
            ({"sources": []}, "Give a file or folder"), ({"sources": ["~"], "only": ["pfd"]}, "Unknown format: pfd"),
            ({"sources": ["~"], "via": "cloud"}, "--via is app or service"),
            ({"sources": ["~"], "flat": "yes"}, "true or false"),
        ):
            with self.assertRaisesRegex(AppError, message):
                self.adding.create(self.jobs, payload)

    def test_the_scan_limits(self):
        for index in range(5):
            (self.papers / f"n{index}.md").write_text(f"# Note {index}\n")
        (self.papers / "big.md").write_text("# Big\n" + "x" * 100)
        with mock.patch.object(library_add, "MAX_FILE_BYTES", 50), mock.patch.object(library_add, "MAX_FILES", 4):
            items = self.items(self.add("~/papers"))
        self.assertEqual(items["big.md"]["reason"], "Over 500 MB.")
        self.assertEqual([item["reason"] for item in items.values()].count("The scan stops at 50,000 files."), 1)


if __name__ == "__main__":
    unittest.main()
