"""Docling Serve (plan of the library, step 7): /services, keys, approval, routing, and jobs with a fake server.

The fake server has the endpoints that serve_client.py uses. It answers with a Docling document made with
docling-core, and counts the files it got, so that a test sees that a saved task is not sent again.
"""

import http.server
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

import httpx

import samples
from earth_explorer import library_add, paths, pdf_models, services, vlm_models
from earth_explorer.assets import AssetStore
from earth_explorer.jobs import Jobs
from earth_explorer.library_add import Converters, LibraryAdd, LibraryReconvert, route_for
from earth_explorer.serve_client import DoclingServe, ServeUnreachable
from earth_explorer.settings import AppError
from earth_explorer.store import database, sources
from earth_explorer.workers import Worker

KEY = "serve-key-1"


def document_json(title: str) -> dict:
    from docling_core.types.doc import DoclingDocument

    document = DoclingDocument(name=title)
    document.add_title(title)
    document.add_text(label="text", text="Converted by the fake Docling Serve.")
    return document.export_to_dict()


class FakeServe(http.server.BaseHTTPRequestHandler):
    tasks: dict[str, dict] = {}
    received: list[str] = []
    keys: set[str] = set()
    # pending: tasks wait until a test sets release; fail: the conversion fails; partial: some pages fail.
    # presets: what /v1/capabilities allows, or "openapi" for an older server with the fields only in /openapi.json,
    # or "old" for one without them; refuse: the presets that the upload refuses.
    mode = {"pending": False, "fail": False, "partial": False}
    presets: dict = {"allowed": ["granite_docling_v2_2b"], "refuse": [], "option": "vlm_pipeline_preset",
                     "openapi_enum": None}
    # The preset of each upload, or None.
    asked: list = []
    release = threading.Event()

    def answer(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802 (the name that http.server calls)
        self.keys.add(self.headers.get("X-Api-Key", ""))
        if self.path == "/health":
            return self.answer(200, {"status": "ok"})
        if self.path == "/version":
            return self.answer(200, {"docling": "9.9.9", "docling-serve": "1.0.0"})
        allowed = self.presets["allowed"]
        if self.path == "/v1/capabilities":
            if allowed in ("openapi", "old"):
                return self.answer(404, {"detail": "Not Found"})
            return self.answer(200, {"pipelines": {"allowed": ["standard", "vlm"], "default": "standard"},
                                     "stages": {"vlm_pipeline": {"option": self.presets["option"],
                                                                 "presets": [{"id": name} for name in allowed]}}})
        if self.path == "/openapi.json":
            # An older server: its preset is a plain string, or the presets it allows as an enum (openapi_enum).
            enum = self.presets["openapi_enum"]
            preset_field = ({"anyOf": [{"$ref": "#/components/schemas/VlmModelType"}, {"type": "null"}]} if enum
                            else {"type": "string"})
            fields = {"to_formats": {}, **({"pipeline": {"$ref": "#/components/schemas/ProcessingPipeline"},
                                            "vlm_pipeline_preset": preset_field} if allowed == "openapi" else {})}
            return self.answer(200, {
                "paths": {"/v1/convert/file/async": {"post": {"requestBody": {"content": {"multipart/form-data": {
                    "schema": {"$ref": "#/components/schemas/Form"}}}}}}},
                "components": {"schemas": {"Form": {"properties": fields},
                                           "ProcessingPipeline": {"enum": ["standard", "vlm"]},
                                           "VlmModelType": {"type": "string", "enum": enum or []}}}})
        task = self.path.split("/")[-1].partition("?")[0]
        if task not in self.tasks:
            return self.answer(404, {"detail": "Task not found."})
        if self.path.startswith("/v1/status/poll/"):
            if self.mode["pending"] and not self.release.wait(0.2):
                return self.answer(200, {"task_id": task, "task_status": "started"})
            return self.answer(200, {"task_id": task, "task_status": "failure" if self.mode["fail"] else "success"})
        if self.path.startswith("/v1/result/"):
            if self.mode["partial"]:
                return self.answer(200, {"document": {"json_content": document_json(self.tasks[task]["name"])},
                                         "status": "partial_success",
                                         "errors": [{"error_message": "Page 2 failed."}, {"error_message": "Page 3 failed."}]})
            return self.answer(200, {"document": {"json_content": document_json(self.tasks[task]["name"])},
                                     "status": "success", "errors": []})
        return self.answer(404, {})

    def do_POST(self):  # noqa: N802
        self.keys.add(self.headers.get("X-Api-Key", ""))
        body = self.rfile.read(int(self.headers["Content-Length"]))
        name = body.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
        assert b'name="to_formats"' in body and b"include_page_images" in body
        preset = None
        # The preset in the field that this server names; one in another field is ignored, as a real server does.
        option = f'name="{self.presets["option"]}"'.encode()
        if option in body:
            preset = body.split(option, 1)[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n", 1)[0]
            preset = preset.decode()
            assert b'name="pipeline"\r\n\r\nvlm\r\n' in body
        if preset in self.presets["refuse"]:
            return self.answer(422, {"detail": f"vlm_pipeline_preset '{preset}' is not allowed."})
        self.asked.append(preset)
        task = f"task-{len(self.tasks) + 1}"
        self.tasks[task] = {"name": Path(name).stem.title()}
        self.received.append(name)
        return self.answer(200, {"task_id": task, "task_status": "pending", "task_position": 1})

    def log_message(self, *_args):
        pass


class ServeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeServe)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.worker = Worker()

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
            "EARTH_EXPLORER_WEB_SEARCH_KEY": "search-key", "EARTH_EXPLORER_DOCLING_SERVE_URL": self.url,
        })
        environment.start()
        self.addCleanup(environment.stop)
        FakeServe.tasks.clear()
        FakeServe.received.clear()
        FakeServe.keys.clear()
        FakeServe.mode.update(pending=False, fail=False, partial=False)
        FakeServe.presets.update(allowed=["granite_docling_v2_2b"], refuse=[], option="vlm_pipeline_preset",
                                 openapi_enum=None)
        FakeServe.asked.clear()
        FakeServe.release.clear()
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)

    def jobs_with(self):
        adding = LibraryAdd(self.assets, self.worker)
        reconverting = LibraryReconvert(adding)
        jobs = Jobs(self.assets.catalogue, [adding.kind, reconverting.kind])
        jobs.start_runner()
        self.addCleanup(jobs.close)
        return adding, reconverting, jobs

    def turn_on(self):
        services.save_service("docling_serve", True, None, KEY)

    # /services

    def test_services_keys_and_approval(self):
        self.assertFalse(services.is_enabled("docling_serve"))
        self.assertTrue(services.is_enabled("docling_app"))
        self.assertIsNone(services.docling_serve())
        # Each service has its own key: the key of the web search is not sent to Docling Serve.
        self.assertIsNone(services.service_key("docling_serve"))
        self.assertEqual(services.service_key("web_search"), "search-key")
        with mock.patch.dict(os.environ, {"EARTH_EXPLORER_DOCLING_SERVE_KEY": "own"}):
            self.assertEqual(services.service_key("docling_serve"), "own")
            self.assertEqual(services.key_label("docling_serve"), "$EARTH_EXPLORER_DOCLING_SERVE_KEY")
        self.turn_on()
        self.assertEqual(services.docling_serve(), (self.url, KEY))
        with self.assertRaisesRegex(AppError, "no URL"):
            services.save_service("docling_app", None, "http://localhost:1")
        # A server that is not on this computer: https, and your approval of its address.
        services.save_service("docling_serve", None, "http://serve.example.org")
        self.assertIsNone(services.docling_serve())
        self.assertIn("https://", services.serve_problem("http://serve.example.org"))
        services.save_service("docling_serve", None, "https://serve.example.org")
        self.assertIn("Approve serve.example.org", services.serve_problem("https://serve.example.org"))
        with self.assertRaisesRegex(AppError, "in use now"):
            services.save_service("docling_serve", None, None, approve="https://other.example.org")
        services.save_service("docling_serve", None, None, approve="https://serve.example.org")
        self.assertEqual(services.docling_serve(), ("https://serve.example.org", KEY))
        self.assertTrue(services.on_this_computer("http://[::1]:5001"))
        self.assertFalse(services.on_this_computer("http://10.0.0.2:5001"))
        # Turned off again, nothing is saved: off is its default.
        services.save_service("docling_serve", False, None)
        self.assertNotIn("enabled", services.read_section("services")["docling_serve"])

    def test_routes(self):
        on = Converters(models="PDFs need Docling's models.", serve=(self.url, None))
        off = Converters(models="PDFs need Docling's models.")
        self.assertEqual(route_for("pdf", None, on), ("service", None))
        self.assertEqual(route_for("pdf", "app", on), (None, "PDFs need Docling's models."))
        self.assertEqual(route_for("pdf", None, off), (None, "PDFs need Docling's models."))
        self.assertEqual(route_for("docx", None, on), ("app", None))
        self.assertEqual(route_for("docx", "service", on), ("service", None))
        self.assertEqual(route_for("docx", "service", off)[1], "Docling Serve is off: turn it on in /services.")
        self.assertEqual(route_for("dclx", "service", on), ("keep", None))
        self.assertEqual(route_for("xml_xbrl", None, on), ("service", None))
        self.assertIn("Only Docling Serve reads this format. Docling Serve is off", route_for("xml_xbrl", None, off)[1])
        app_off = Converters(app=False, serve=(self.url, None))
        self.assertEqual(route_for("docx", None, app_off), ("service", None))
        self.assertIn("Docling in the app is off", route_for("docx", "app", app_off)[1])
        # Not reachable: checked once for each scan.
        gone = Converters(serve=("http://127.0.0.1:9", None))
        route, why = route_for("xml_xbrl", None, gone)
        self.assertIsNone(route)
        self.assertTrue(why.endswith("Docling Serve is not reachable (http://127.0.0.1:9)."), why)

    # Jobs

    def test_a_folder_on_docling_serve(self):
        samples.make(self.papers, "docx")
        samples.make(self.papers, "md")
        self.turn_on()
        adding, _, jobs = self.jobs_with()
        job_no = adding.create(jobs, {"sources": [str(self.papers)], "via": "service"}, "session-1")
        jobs.wait(job_no)
        job = jobs.read(job_no)
        self.assertEqual(job["overview"]["lines"][1], "· 1 DOCX, 1 Markdown: with Docling Serve on this computer")
        jobs.start(job_no, job["revision"])
        self.assertEqual(jobs.wait(job_no, seconds=60), "done")
        self.assertEqual(sorted(FakeServe.received), ["notes.md", "report.docx"])
        self.assertEqual(FakeServe.keys, {KEY})
        with self.assets.catalogue.reading() as db:
            rows = db.execute("SELECT converter, docling, endpoint FROM conversions").fetchall()
            tasks = db.execute("SELECT service_task FROM library_add_items WHERE job_no = ?", (job_no,)).fetchall()
        self.assertEqual({tuple(row) for row in rows}, {("service", "9.9.9", self.url)})
        self.assertTrue(all(row[0] for row in tasks))
        documents = self.assets.list_page("unstructured")["assets"]
        self.assertEqual(sorted(asset["title"] for asset in documents), ["Notes", "Report"])
        found = next(asset for asset in documents if asset["title"] == "Report")
        with zipfile.ZipFile(self.assets.document_path(found, found["versions"][-1])) as archive:
            self.assertIn("Converted by the fake Docling Serve.", archive.read("document.xml").decode())
            self.assertIn("source.docx", archive.namelist())
        # Docling's JSON went to the trash, not into the version.
        self.assertEqual(len(list((self.root / "home" / "trash").glob("*/serve_*/docling.json"))), 2)

    def test_a_saved_task_is_not_sent_again(self):
        samples.make(self.papers, "docx")
        samples.make(self.papers, "md")
        self.turn_on()
        FakeServe.mode["pending"] = True
        adding2, _, jobs2 = self.jobs_with()
        job_no = adding2.create(jobs2, {"sources": [str(self.papers / "report.docx")], "via": "service"}, "session-1")
        jobs2.wait(job_no)
        jobs2.start(job_no, jobs2.read(job_no)["revision"])
        # The task id is saved as soon as the server has the file, before the conversion ends.
        for _ in range(100):
            with self.assets.catalogue.reading() as db:
                task = db.execute("SELECT service_task FROM library_add_items WHERE job_no = ?", (job_no,)).fetchone()[0]
            if task:
                break
            time.sleep(0.05)
        self.assertEqual(task, "task-1")
        FakeServe.release.set()
        self.assertEqual(jobs2.wait(job_no, seconds=60), "done")
        # After a restart, an item with a saved task asks for that task: the file is not sent a second time.
        job_no = adding2.create(jobs2, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1")
        jobs2.wait(job_no)
        with DoclingServe(self.url, KEY) as client:
            saved = client.submit(self.papers / "notes.md")
        jobs2.catalogue.write(lambda db: db.execute(
            "UPDATE library_add_items SET service_task = ?, service_url = ? WHERE job_no = ?", (saved, self.url, job_no)))
        jobs2.start(job_no, jobs2.read(job_no)["revision"])
        self.assertEqual(jobs2.wait(job_no, seconds=60), "done")
        self.assertEqual(FakeServe.received, ["report.docx", "notes.md"])
        # A server that forgot the task (it restarted): the file is sent again, once.
        FakeServe.tasks.clear()
        reconverting = LibraryReconvert(adding2)
        asset = next(found for found in self.assets.list_page("unstructured")["assets"] if found["title"] == "Report")
        job2 = reconverting.create(jobs2, {"ids": [asset["id"][:8]], "via": "service"})
        jobs2.wait(job2)
        jobs2.catalogue.write(lambda db: db.execute(
            "UPDATE library_reconvert_items SET service_task = 'task-1', service_url = ? WHERE job_no = ?",
            (self.url, job2)))
        jobs2.start(job2, jobs2.read(job2)["revision"])
        self.assertEqual(jobs2.wait(job2, seconds=60), "done")
        self.assertEqual(FakeServe.received, ["report.docx", "notes.md", "report.docx"])
        self.assertEqual(self.assets.read(asset["id"])["versions"][-1]["number"], 2)

    def test_a_changed_file_is_not_sent(self):
        # Review L1: the bytes that go to the server are a checked copy, so a change after the scan is never sent.
        notes = samples.make(self.papers, "md")
        self.turn_on()
        adding, _, jobs = self.jobs_with()

        def run(letter):
            job_no = adding.create(jobs, {"sources": [str(notes)], "via": "service"}, "session-1")
            jobs.wait(job_no)
            notes.write_text("# Other\n" + letter * (notes.stat().st_size - 8))
            jobs.start(job_no, jobs.read(job_no)["revision"])
            jobs.wait(job_no, seconds=60)
            return jobs.items_page(job_no, limit=10)["items"]

        [item] = run("x")
        # Also when the file changes after the first check, while it is copied: the copy is checked.
        with mock.patch.object(LibraryAdd, "check_file"):
            [late] = run("y")
        for found in (item, late):
            self.assertEqual((found["state"], found["reason"]),
                             ("needs_review", library_add.CHANGED))
        self.assertEqual(FakeServe.received, [])
        self.assertEqual(self.assets.list_page("unstructured")["assets"], [])

    def test_stop_after_the_copy_sends_nothing(self):
        # Review §20 L10: Stop at the end of the checked copy. After Stop, nothing goes to the server.
        samples.make(self.papers, "md")
        self.turn_on()
        adding, _, jobs = self.jobs_with()
        reached, go = threading.Event(), threading.Event()
        copy = library_add.copy_checked

        def held(*args):
            copy(*args)
            reached.set()
            go.wait(10)

        job_no = adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1")
        jobs.wait(job_no)
        with mock.patch.object(library_add, "copy_checked", held):
            jobs.start(job_no, jobs.read(job_no)["revision"])
            self.assertTrue(reached.wait(10))
            jobs.stop(job_no)
            go.set()
            for _ in range(200):
                if not jobs.running:
                    break
                time.sleep(0.05)
        self.assertEqual(FakeServe.received, [])
        self.assertEqual([item["state"] for item in jobs.items_page(job_no)["items"]], ["stopped"])
        self.assertEqual(self.assets.list_page("unstructured")["assets"], [])

    def test_files_go_only_to_the_server_of_the_overview(self):
        # Review L2: Start approves the server that the overview named. Another address later sends nothing.
        other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeServe)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        other_url = f"http://127.0.0.1:{other.server_port}"
        samples.make(self.papers, "md")
        self.turn_on()
        adding, reconverting, jobs = self.jobs_with()
        job_no = adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1")
        jobs.wait(job_no)
        services.save_service("docling_serve", True, other_url, KEY)
        # The overview names the server that the scan found, not the one in /services now.
        with self.assets.catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT service_url FROM library_add_options WHERE job_no = ?",
                                        (job_no,)).fetchone()[0], self.url)
        jobs.start(job_no, jobs.read(job_no)["revision"])
        jobs.wait(job_no, seconds=60)
        [item] = jobs.items_page(job_no, limit=10)["items"]
        port, other_port = self.server.server_port, other.server_port
        self.assertEqual((item["state"], item["reason"]), (
            "needs_review", f"Docling Serve's address changed after the overview: it was 127.0.0.1:{port}, and it is "
                            f"127.0.0.1:{other_port} now. The file was not sent. Add it again to send it to the new address."))
        self.assertEqual(FakeServe.received, [])
        # Added again, it goes to the new server. A reconvert job keeps its server in the same way.
        job_no = adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1")
        jobs.wait(job_no)
        jobs.start(job_no, jobs.read(job_no)["revision"])
        self.assertEqual(jobs.wait(job_no, seconds=60), "done")
        [document] = self.assets.list_page("unstructured")["assets"]
        job_no = reconverting.create(jobs, {"ids": [document["id"][:8]], "via": "service"})
        jobs.wait(job_no)
        services.save_service("docling_serve", True, self.url, KEY)
        jobs.start(job_no, jobs.read(job_no)["revision"])
        jobs.wait(job_no, seconds=60)
        [item] = jobs.items_page(job_no, limit=10)["items"]
        self.assertEqual(item["state"], "needs_review")
        self.assertIn("The file was not sent.", item["reason"])
        self.assertEqual(FakeServe.received, ["notes.md"])
        with self.assets.catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT endpoint FROM conversions").fetchone()[0], other_url)

    def test_a_job_from_before_migration_10_sends_nothing(self):
        # Review §20 L2: a job planned before migration 10 has no approved address, so it sends nothing, also with a
        # saved task, and Retry does not change that. The jobs are made now; then the catalogue goes back to migration
        # 9 (the columns of 0010 and later and their records go away), and the app applies them for real when it opens.
        other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeServe)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        samples.make(self.papers, "md")
        samples.make(self.papers, "docx")
        self.turn_on()
        adding, reconverting, jobs = self.jobs_with()
        first = adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "app"}, "session-1")
        jobs.wait(first)
        jobs.start(first, jobs.read(first)["revision"])
        self.assertEqual(jobs.wait(first, seconds=60), "done")
        [document] = self.assets.list_page("unstructured")["assets"]
        added = adding.create(jobs, {"sources": [str(self.papers / "report.docx")], "via": "service"}, "session-1")
        again = reconverting.create(jobs, {"ids": [document["id"][:8]], "via": "service"})
        for job_no in (added, again):
            self.assertEqual(jobs.wait(job_no), "waiting_for_start")
        revisions = {job_no: jobs.read(job_no)["revision"] for job_no in (added, again)}
        jobs.close()
        self.assets.close()
        with closing(sqlite3.connect(paths.catalogue_file())) as db, db:
            # The columns that migrations 10 and later add, as their files say, in reverse order.
            columns = [found for path in sorted(database.MIGRATIONS.glob("*.sql")) if int(path.name[:4]) >= 10
                     for found in re.findall(r"ALTER TABLE (\w+) ADD COLUMN (\w+)", path.read_text())]
            # An index or a trigger on such a column goes first: SQLite drops no column that one names.
            for path in sorted(database.MIGRATIONS.glob("*.sql")):
                if int(path.name[:4]) >= 10:
                    for kind, name in re.findall(r"CREATE (?:UNIQUE )?(INDEX|TRIGGER) (\w+)", path.read_text()):
                        db.execute(f"DROP {kind} IF EXISTS {name}")
            for table, column in reversed(columns):
                db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
            for path in sorted(database.MIGRATIONS.glob("*.sql"), reverse=True):
                if int(path.name[:4]) >= 10:
                    for name in re.findall(r"CREATE TABLE (\w+)", path.read_text()):
                        db.execute(f"DROP TABLE IF EXISTS {name}")
            db.execute("DELETE FROM schema_migrations WHERE number >= 10")
            # The add item has a saved task on the server that /services names now.
            db.execute("UPDATE library_add_items SET service_task = 'task-9', service_url = ? WHERE job_no = ?",
                       (f"http://127.0.0.1:{other.server_port}", added))
        services.save_service("docling_serve", True, f"http://127.0.0.1:{other.server_port}", KEY)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        with self.assets.catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT max(number) FROM schema_migrations").fetchone()[0],
                             len(database.migrations()))
        adding, reconverting, jobs = self.jobs_with()
        for job_no in (added, again):
            jobs.start(job_no, revisions[job_no])
            self.assertEqual(jobs.wait(job_no, seconds=60), "failed")
        reason = ("This job was planned before the app kept the approved address of Docling Serve. The file was not "
                  "sent. Add it again to see the address in an overview.")
        for job_no in (added, again):
            [item] = jobs.items_page(job_no)["items"]
            self.assertEqual((item["state"], item["reason"]), ("needs_review", reason))
        jobs.retry(added)
        self.assertEqual(jobs.wait(added, seconds=60), "failed")
        self.assertEqual(jobs.items_page(added)["items"][0]["state"], "needs_review")
        self.assertEqual(FakeServe.received, [])
        self.assertEqual(FakeServe.tasks, {})

    def test_a_crash_during_the_upload_needs_review(self):
        # Review §20 L9: the app stops after the upload, before it saves the task id. The server may have the file,
        # so the item needs review, and only Retry sends it again.
        class Crash(BaseException):
            pass

        samples.make(self.papers, "md")
        self.turn_on()
        adding, _, jobs = self.jobs_with()
        job_no = adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1")
        jobs.wait(job_no)
        submit, marks = DoclingServe.submit, []

        def crash(client, path, *options):
            with self.assets.catalogue.reading() as db:
                marks.append(db.execute("SELECT service_sending FROM library_add_items WHERE job_no = ?",
                                        (job_no,)).fetchone()[0])
            submit(client, path, *options)
            raise Crash

        with mock.patch.object(DoclingServe, "submit", crash):
            jobs.start(job_no, jobs.read(job_no)["revision"])
            for _ in range(200):
                if FakeServe.received:
                    break
                time.sleep(0.05)
            jobs.close()
        self.assertEqual((marks, FakeServe.received), ([1], ["notes.md"]))
        adding, _, jobs = self.jobs_with()
        self.assertEqual(jobs.wait(job_no, seconds=60), "failed")
        [item] = jobs.items_page(job_no)["items"]
        self.assertEqual((item["state"], item["reason"]), (
            "needs_review", library_add.UNCERTAIN_UPLOAD))
        self.assertEqual(FakeServe.received, ["notes.md"])
        jobs.retry(job_no)
        self.assertEqual(jobs.wait(job_no, seconds=60), "done")
        self.assertEqual(FakeServe.received, ["notes.md", "notes.md"])
        with self.assets.catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT service_sending FROM library_add_items WHERE job_no = ?",
                                        (job_no,)).fetchone()[0], 0)

    def test_ambiguous_http_replies_require_review(self):
        samples.make(self.papers, "md")
        self.turn_on()
        adding, _, jobs = self.jobs_with()
        for reply in (httpx.ReadTimeout("late"), httpx.Response(504), httpx.Response(200, content=b"bad"),
                      httpx.Response(200, json={"task_id": " "})):
            with self.subTest(reply=reply):
                number = adding.create(jobs, {"sources": [str(self.papers)], "via": "service"})
                jobs.wait(number)
                with mock.patch.object(httpx.Client, "request", side_effect=[reply]) as request:
                    jobs.start(number, jobs.read(number)["revision"])
                    self.assertEqual(jobs.wait(number, seconds=5), "failed")
                [item] = jobs.items_page(number)["items"]
                self.assertEqual((item["state"], item["code"], request.call_count), ("needs_review", "service_sending", 1))

    def test_uncertain_upload_survives_another_crash_and_only_retry_resends(self):
        samples.make(self.papers, "md")
        self.turn_on()
        adding, _, jobs = self.jobs_with()
        number = adding.create(jobs, {"sources": [str(self.papers)], "via": "service"})
        jobs.wait(number)
        submit = DoclingServe.submit

        def lost_reply(client, path, *options):
            submit(client, path, *options)
            raise ServeUnreachable("Lost the reply.")

        def marker():
            with self.assets.catalogue.reading() as db:
                return db.execute("SELECT service_sending FROM library_add_items WHERE job_no = ?", (number,)).fetchone()[0]

        with mock.patch.object(DoclingServe, "submit", lost_reply):
            jobs.start(number, jobs.read(number)["revision"])
            self.assertEqual(jobs.wait(number, seconds=5), "failed")
        self.assertEqual(jobs.items_page(number)["items"][0]["code"], "service_sending")
        self.assertEqual(marker(), 1)
        jobs.close()
        # Simulate a process exit before finish_item could commit the review state.
        def interrupted(db):
            db.execute("UPDATE jobs SET state = 'running' WHERE job_no = ?", (number,))
            db.execute("UPDATE job_items SET state = 'running', error_code = NULL WHERE job_no = ?", (number,))

        self.assets.catalogue.write(interrupted)
        _, reconverting, jobs = self.jobs_with()
        self.assertEqual(jobs.wait(number, seconds=5), "failed")
        self.assertEqual((marker(), FakeServe.received), (1, ["notes.md"]))
        # If the Retry transaction fails after clearing the mark, both changes must roll back.
        with mock.patch("earth_explorer.jobs.change_job", side_effect=RuntimeError("interrupted Retry")):
            with self.assertRaisesRegex(RuntimeError, "interrupted Retry"):
                jobs.retry(number)
        self.assertEqual((marker(), jobs.items_page(number)["items"][0]["state"]), (1, "needs_review"))
        self.assertEqual(jobs.retry(number), 1)
        self.assertEqual(jobs.wait(number), "done")
        self.assertEqual((marker(), len(FakeServe.received)), (0, 2))

        [document] = self.assets.list_page("unstructured")["assets"]
        number = reconverting.create(jobs, {"ids": [document["id"][:8]], "via": "service"})
        jobs.wait(number)
        with mock.patch.object(DoclingServe, "submit", lost_reply):
            jobs.start(number, jobs.read(number)["revision"])
            self.assertEqual(jobs.wait(number, seconds=5), "failed")
        self.assertEqual(jobs.items_page(number)["items"][0]["state"], "needs_review")
        self.assertEqual(len(FakeServe.received), 3)
        jobs.retry(number)
        self.assertEqual(jobs.wait(number), "done")
        self.assertEqual(len(FakeServe.received), 4)

    def test_a_second_copy_waits_for_its_first_copy(self):
        # Review L11: the first copy is on the server; the second copy waits for it, and is then only linked.
        report = samples.make(self.papers, "docx")
        (self.papers / "report copy.docx").write_bytes(report.read_bytes())
        self.turn_on()
        FakeServe.mode["pending"] = True
        adding, _, jobs = self.jobs_with()

        def start():
            job_no = adding.create(jobs, {"sources": [str(self.papers)], "via": "service"}, "session-1")
            jobs.wait(job_no)
            jobs.start(job_no, jobs.read(job_no)["revision"])
            return job_no

        def states(job_no):
            return {item["name"]: item["state"] for item in
                    jobs.items_page(job_no, limit=10, describe=adding.describe_items)["items"]}

        job_no = start()
        time.sleep(1.5)
        self.assertEqual(states(job_no), {"report copy.docx": "running", "report.docx": "waiting"})
        FakeServe.release.set()
        self.assertEqual(jobs.wait(job_no, seconds=60), "done")
        self.assertEqual(FakeServe.received, ["report copy.docx"])
        [document] = self.assets.list_page("unstructured")["assets"]
        with self.assets.catalogue.reading() as db:
            self.assertEqual(len(sources.sources_of(db, document["id"])), 2)
            self.assertEqual(db.execute("SELECT count(*) FROM conversions").fetchone()[0], 1)
        # The first copy fails: the second fails too, and says why.
        FakeServe.mode.update(pending=False, fail=True)
        for path in (self.papers / "report.docx", self.papers / "report copy.docx"):
            with path.open("ab") as file:
                file.write(b"\0")
        job_no = start()
        self.assertEqual(jobs.wait(job_no, seconds=60), "failed")
        reasons = {item["name"]: item["reason"] for item in
                   jobs.items_page(job_no, limit=10, describe=adding.describe_items)["items"]}
        self.assertEqual(reasons["report.docx"], "Its first copy in this job, report copy.docx, was not added.")

    def test_a_partial_conversion_does_not_replace_a_complete_version(self):
        samples.make(self.papers, "docx")
        samples.make(self.papers, "md")
        self.turn_on()
        adding, reconverting, jobs = self.jobs_with()

        def run(job_no):
            jobs.wait(job_no)
            jobs.start(job_no, jobs.read(job_no)["revision"])
            jobs.wait(job_no, seconds=60)
            return jobs.items_page(job_no, limit=10, describe=adding.describe_items)["items"]

        run(adding.create(jobs, {"sources": [str(self.papers / "report.docx")], "via": "service"}, "session-1"))
        report = self.assets.list_page("unstructured")["assets"][0]
        FakeServe.mode["partial"] = True
        # The same file again, or converted again: the partial result is not saved, and version 1 stays current.
        again = run(adding.create(jobs, {"sources": [str(self.papers / "report.docx")], "via": "service", "again": True},
                                  "session-1"))
        reconverted = run(reconverting.create(jobs, {"ids": [report["id"][:8]], "via": "service"}))
        for [item] in (again, reconverted):
            self.assertEqual(item["state"], "failed")
            self.assertEqual(item["reason"], "Only part of it was converted (2 problems), so it was not saved. Version 1 "
                                             "is complete and stays the current version. The first problem: Page 2 failed.")
        self.assertEqual([version["number"] for version in self.assets.read(report["id"])["versions"]], [1])
        # A new file has no complete version: its partial conversion is saved, with its warnings.
        [new] = run(adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1"))
        self.assertEqual(new["state"], "done")
        with self.assets.catalogue.reading() as db:
            rows = db.execute("SELECT c.status, count(w.ordinal) FROM conversions c LEFT JOIN conversion_warnings w "
                              "USING (asset_id, number) GROUP BY c.asset_id ORDER BY c.status").fetchall()
        self.assertEqual([tuple(row) for row in rows], [("partial", 2), ("success", 0)])

    def test_failures(self):
        samples.make(self.papers, "docx")
        self.turn_on()
        FakeServe.mode["fail"] = True
        adding, _, jobs = self.jobs_with()
        job_no = adding.create(jobs, {"sources": [str(self.papers)], "via": "service"}, "session-1")
        jobs.wait(job_no)
        jobs.start(job_no, jobs.read(job_no)["revision"])
        self.assertEqual(jobs.wait(job_no, seconds=60), "failed")
        item = jobs.items_page(job_no, limit=10, describe=adding.describe_items)["items"][0]
        self.assertEqual(item["reason"], "Docling Serve could not convert this file.")
        # Not reachable during the job: the item waits, and is tried again later.
        samples.make(self.papers, "md")
        job_no = adding.create(jobs, {"sources": [str(self.papers / "notes.md")], "via": "service"}, "session-1")
        jobs.wait(job_no)
        unreachable = mock.patch.object(httpx.Client, "request", side_effect=httpx.ConnectError("No connection"))
        unreachable.start()
        self.addCleanup(unreachable.stop)
        jobs.start(job_no, jobs.read(job_no)["revision"])
        for _ in range(100):
            with self.assets.catalogue.reading() as db:
                state, reason = db.execute("SELECT state, reason FROM job_items WHERE job_no = ?", (job_no,)).fetchone()
            if state == "retry_wait":
                break
            time.sleep(0.05)
        self.assertEqual((state, reason), ("retry_wait", "Docling Serve is not reachable. It is tried again later."))

    def test_the_client(self):
        with DoclingServe(self.url, KEY) as client:
            client.health()
            self.assertEqual(client.version(), "9.9.9")
            path = self.root / "a.md"
            path.write_text("# A\n")
            task = client.submit(path)
            client.wait(task, 10, threading.Event())
            self.assertEqual(client.result(task, self.root / "a.json"), {"status": "success", "warnings": []})
            self.assertEqual(json.loads((self.root / "a.json").read_text())["name"], "A")

    # A model on Docling Serve (plan of Docling's models, step 7)

    def model_job(self, *names, **options):
        """A job with --model whose PDFs the app can't convert with the model: they go to Docling Serve."""
        adding, reconverting, jobs = self.jobs_with()
        job_no = adding.create(jobs, {"sources": [str(self.papers / name) for name in names],
                                      "model": "granite-docling-v2-2b", **options}, "session-1")
        self.assertIn(jobs.wait(job_no), ("waiting_for_start", "done"))
        with self.assets.catalogue.reading() as db:
            overview = adding.overview(db, job_no)
        return adding, jobs, job_no, overview

    def model_states(self, adding, jobs, job_no):
        return {item["label"]: (item["state"], item["code"], item["reason"])
                for item in jobs.items_page(job_no, describe=adding.describe_items)["items"]}

    def test_a_model_on_docling_serve(self):
        samples.pdf(self.papers / "report.pdf")
        samples.make(self.papers, "md")
        self.turn_on()
        with mock.patch.object(vlm_models, "choose_or_reason", return_value=(None, "Not downloaded here.")):
            adding, jobs, job_no, overview = self.model_job("report.pdf", "notes.md")
            self.assertIn("· 1 PDF: with Docling Serve on this computer, with granite_docling_v2_2b", overview["lines"])
            self.assertIn("· 1 Markdown: in the app", overview["lines"])
            jobs.start(job_no, jobs.read(job_no)["revision"])
            self.assertEqual(jobs.wait(job_no, seconds=60), "done")
        # Only the PDF gets the preset, with pipeline=vlm.
        self.assertEqual(FakeServe.asked, ["granite_docling_v2_2b"])
        with closing(sqlite3.connect(paths.catalogue_file())) as db:
            records = db.execute("SELECT d.format, c.converter, c.pipeline, c.model, c.model_revision, c.engine, "
                                 "c.reported FROM conversions c JOIN document_versions d USING (asset_id, number) "
                                 "ORDER BY d.format").fetchall()
        # What was asked for: the server does not say what ran.
        self.assertEqual(records, [("md", "app", "simple", None, None, None, "app"),
                                   ("pdf", "service", "vlm", "granite_docling_v2_2b", None, None, "request")])

    def test_a_server_that_cant_be_shown_to_take_the_model(self):
        samples.pdf(self.papers / "report.pdf")
        self.turn_on()
        with mock.patch.object(vlm_models, "choose_or_reason", return_value=(None, "Not downloaded here.")):
            for allowed, why in (("old", "its form has no pipeline vlm with a preset"),
                                 (["granite_docling_v2_500m"], "it does not allow the preset granite_docling_v2_2b")):
                FakeServe.presets["allowed"] = allowed
                adding, jobs, job_no, overview = self.model_job("report.pdf")
                [(state, code, reason)] = self.model_states(adding, jobs, job_no).values()
                self.assertEqual((state, code), ("skipped", "no_converter"))
                self.assertIn(f"can't be shown to accept --model granite_docling_v2_2b: {why}.", reason)
                self.assertTrue(reason.startswith("Not downloaded here. Docling Serve at 127.0.0.1:"), reason)
            # An older server with the fields in its form.
            FakeServe.presets["allowed"] = "openapi"
            self.assertIn("· 1 PDF: with Docling Serve on this computer, with granite_docling_v2_2b",
                          self.model_job("report.pdf")[3]["lines"])
        self.assertEqual(FakeServe.received, [])

    def test_an_older_server_that_lists_its_presets_in_its_form(self):
        # Implementation review 2: without /v1/capabilities, the presets that the form allows are checked too.
        samples.pdf(self.papers / "report.pdf")
        self.turn_on()
        FakeServe.presets["allowed"] = "openapi"
        with mock.patch.object(vlm_models, "choose_or_reason", return_value=(None, "Not downloaded here.")):
            FakeServe.presets["openapi_enum"] = ["granite_docling_v2_500m"]
            adding, jobs, job_no, _ = self.model_job("report.pdf", via="service")
            [(state, code, reason)] = self.model_states(adding, jobs, job_no).values()
            self.assertEqual((state, code), ("skipped", "no_converter"))
            self.assertIn("it does not allow the preset granite_docling_v2_2b.", reason)
            FakeServe.presets["openapi_enum"] = ["granite_docling_v2_500m", "granite_docling_v2_2b"]
            adding, jobs, job_no, overview = self.model_job("report.pdf", via="service")
            self.assertIn("· 1 PDF: with Docling Serve on this computer, with granite_docling_v2_2b", overview["lines"])
        self.assertEqual(FakeServe.received, [])

    def test_a_forgotten_task_is_sent_again_with_the_field_that_the_server_names_now(self):
        # Implementation review 4: a saved task skips the check; when the server forgot it, the file is sent again
        # after a new check, with the field that the server names then.
        samples.pdf(self.papers / "report.pdf")
        self.turn_on()
        with mock.patch.object(vlm_models, "choose_or_reason", return_value=(None, "Not downloaded here.")):
            adding, jobs, job_no, _ = self.model_job("report.pdf", via="service")
            jobs.catalogue.write(lambda db: db.execute(
                "UPDATE library_add_items SET service_task = 'task-forgotten', service_url = ? WHERE job_no = ?",
                (self.url, job_no)))
            FakeServe.presets["option"] = "vlm_preset"
            jobs.start(job_no, jobs.read(job_no)["revision"])
            self.assertEqual(jobs.wait(job_no, seconds=60), "done")
        self.assertEqual((FakeServe.received, FakeServe.asked), (["report.pdf"], ["granite_docling_v2_2b"]))

    def test_a_server_that_stops_taking_the_model(self):
        samples.pdf(self.papers / "report.pdf")
        samples.scanned_pdf(self.papers / "scan.pdf")
        self.turn_on()
        with mock.patch.object(vlm_models, "choose_or_reason", return_value=(None, "Not downloaded here.")):
            adding, jobs, job_no, _ = self.model_job("report.pdf", via="service")
            # After the overview, the server no longer lists the preset: nothing is sent.
            FakeServe.presets["allowed"] = ["granite_docling_v2_500m"]
            jobs.start(job_no, jobs.read(job_no)["revision"])
            jobs.wait(job_no, seconds=60)
            [(state, code, reason)] = self.model_states(adding, jobs, job_no).values()
            self.assertEqual((state, code), ("needs_review", "docling_serve"))
            self.assertIn("does not take --model granite_docling_v2_2b any more", reason)
            self.assertEqual(FakeServe.received, [])
            # A server that lists the preset, and refuses it at the upload: the server's reason.
            FakeServe.presets.update(allowed=["granite_docling_v2_2b"], refuse=["granite_docling_v2_2b"])
            adding, jobs, job_no, _ = self.model_job("scan.pdf", via="service")
            jobs.start(job_no, jobs.read(job_no)["revision"])
            jobs.wait(job_no, seconds=60)
            [(state, code, reason)] = self.model_states(adding, jobs, job_no).values()
            self.assertEqual(code, "docling_serve")
            self.assertIn("error 422", reason)
            self.assertIn("vlm_pipeline_preset 'granite_docling_v2_2b' is not allowed.", reason)

@unittest.skipIf(pdf_models.missing() is None, "Docling's models are installed: PDFs go to the app")
class WithoutModelsTest(unittest.TestCase):
    def test_pdfs_go_to_docling_serve(self):
        self.assertEqual(route_for("pdf", None, Converters(models=pdf_models.missing(), serve=("http://x", None),
                                                           check=False)), ("service", None))


if __name__ == "__main__":
    unittest.main()
