"""The jobs that ask models about documents, up to what an operation does with the answers: one request makes one job,
the overview and Start, the approved requests, Stop, a restart and Retry, and the progress (analysis_*.py). The
operation and the model server are made up."""

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest import mock
from uuid import uuid4

import httpx

from earth_explorer import (
    analysis_calls, analysis_operations, classify_documents, classify_pictures, classify_types, describe_pictures, describe_tables,
    document_metadata, extract_metadata, extract_rows, gather_metrics, models, paths, repair_headings, summarize, tools,
)
from earth_explorer.analysis_calls import Unusable, json_of
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_progress import Piece, seconds_left
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import Library
from earth_explorer.editing import checked_columns
from earth_explorer.jobs import Jobs
from earth_explorer.settings import AppError
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue
from earth_explorer.tools import Question, Toolbox, job_for_model

READ = Stage("read", "Reading paragraphs", ("paragraph", "paragraphs"), "read", input_characters=2000, output_tokens=100, timeout=5)


def paragraphs(index, request, source):
    found = [element for element in index.body() if element.kind == "text"]
    if any("skip me" in element.text for element in found):
        raise Skip("It asks to be left out.")
    return [Unit(f"paragraph:{number}", "read", f"paragraph {number}", {"path": element.path})
            for number, element in enumerate(found, 1)]


async def read_one(context, unit):
    text = context.index.by_path[unit.selector["path"]].text

    def answer(said):
        value = json_of(said)
        if not isinstance(value, dict) or set(value) != {"length"}:
            raise Unusable("Answer with length only.")
        return value["length"]

    return await context.ask([{"role": "user", "content": f"How long is this? {text}"}], answer)


class Server:
    """The model server: it answers each request with the next of what it was told to, and else well."""

    def __init__(self):
        self.lock = threading.Lock()
        self.requests, self.next, self.active, self.most = [], [], 0, 0
        self.open = threading.Event()
        self.open.set()
        # From this request on, answers wait until it is open.
        self.hold_from = 0
        # By a word in the request: what it always answers.
        self.always = {}
        # How many seconds each answer takes.
        self.slow = 0.0

    async def __call__(self, request):
        body = json.loads(request.content)
        with self.lock:
            self.requests.append((str(request.url), body))
            held = len(self.requests) >= self.hold_from
            self.active += 1
            self.most = max(self.most, self.active)
            text = body["messages"][0]["content"]
            told = next((what for word, what in self.always.items() if word in text), None) or (self.next.pop(0) if self.next else None)
        try:
            while held and not self.open.is_set():
                await asyncio.sleep(0.005)
            await asyncio.sleep(self.slow)
            if isinstance(told, Exception):
                raise told
            if isinstance(told, httpx.Response):
                return httpx.Response(told.status_code, headers=told.headers, content=told.content)
            return httpx.Response(200, json={
                "choices": [{"message": {"content": told or '{"length": 4}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3}})
        finally:
            with self.lock:
                self.active -= 1


def until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("It did not happen in time.")
        time.sleep(0.01)


class AnalysisTest(unittest.TestCase):
    options = {}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": folder.name}),
                      mock.patch.dict(analysis_operations.OPERATIONS, clear=True), mock.patch.dict(models.TASKS),
                      mock.patch.object(analysis_calls, "RETRY_SECONDS", 0.05)):
            patch.start()
            self.addCleanup(patch.stop)
        self.finished = []
        self.operation = Operation(
            "measure", "Measure paragraphs", "Says how long each paragraph is", 1, (READ,), paragraphs, read_one,
            finish=lambda context, results: self.finished.append((context.source["title"], results)), fields=("year",),
            options={"tone": Option("choice", "Tone", "plain", ("plain", "short"))}, parts="picture", **self.options)
        analysis_operations.install(self.operation)
        self.models("https://models.example.org/v1")
        self.catalogue = Catalogue(paths.catalogue_file())
        self.addCleanup(self.catalogue.close)
        self.assets = AssetStore(self.catalogue)
        self.collections = CollectionStore(self.assets)
        self.server, self.speed = Server(), Speed(4, 8)
        self.open()

    def models(self, url, model="small", active="Gateway"):
        paths.models_file().parent.mkdir(parents=True, exist_ok=True)
        paths.models_file().write_text(json.dumps({"default": active, "models": [
            {"name": "Gateway", "url": url, "model": model, "api_key": "sk-secret"},
            {"name": "Here", "url": "http://localhost:11434/v1", "model": "tiny"}]}))

    def open(self):
        self.analysis = AnalysisJobs(self.assets, Library())
        self.jobs = Jobs(self.catalogue, [self.analysis.kind], lambda: self.speed)
        self.analysis.jobs = self.jobs
        self.jobs.client = httpx.AsyncClient(transport=httpx.MockTransport(self.server))
        self.jobs.start_runner()
        self.addCleanup(self.jobs.close)

    def add(self, name, *texts):
        """A document with a title and these paragraphs. Returns its ID."""
        from docling_core.types.doc import DocItemLabel, DoclingDocument

        def convert(path):
            document = DoclingDocument(name=name)
            document.add_title(name)
            for text in texts:
                document.add_text(label=DocItemLabel.TEXT, text=text)
            document.save_as_doclang_archive(path)
            return {"title": name, "texts": len(texts), "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

        return self.assets.add_document({"type": "web", "key": f"web:https://x.org/{name}", "url": f"https://x.org/{name}"},
                                        "", convert)[0]["id"]

    def collection(self, *documents):
        made = self.collections.create("Papers")
        self.collections.add(made["id"], list(documents))
        return made["id"]

    def prepare(self, scope, request_id=None, **more):
        return self.analysis.prepare(self.jobs, {"scope": scope, "operation": "measure", **more}, "jobs",
                                     request_id or str(uuid4()))

    def ready(self, scope, **more):
        number = self.prepare(scope, **more)
        self.assertEqual(self.jobs.wait(number), "waiting_for_start", self.jobs.read(number)["message"])
        return number

    def begin(self, scope, **more):
        number = self.ready(scope, **more)
        self.jobs.start(number, self.jobs.read(number)["revision"])
        return number

    def rows(self, query, *values):
        with self.catalogue.reading() as db:
            return [tuple(row) for row in db.execute(query, values)]

    def progress(self, number):
        return self.jobs.read(number)["progress"]


class PrepareTest(AnalysisTest):
    def test_a_request_with_anything_unknown_makes_no_job(self):
        document = self.add("A", "one")
        bad = [
            ({"scope": {"documents": [document]}, "operation": "guess"}, "operation is one of measure"),
            ({"scope": {"documents": [document]}, "operation": "measure", "tools": ["shell"]}, "has no tools"),
            ({"scope": {"documents": [document]}, "operation": "measure", "options": {"url": "https://x.org"}}, "has no url"),
            ({"scope": {"documents": [document]}, "operation": "measure", "options": {"tone": "loud"}}, "one of plain, short"),
            ({"scope": {"documents": [document], "library": True}, "operation": "measure"}, "exactly one"),
            ({"scope": {"paths": ["/etc"]}, "operation": "measure"}, "has no paths"),
            ({"scope": {"library": False}, "operation": "measure"}, "library is true"),
            ({"scope": {"documents": []}, "operation": "measure"}, "1 to 2000"),
            ({"scope": {"collection_id": "Papers"}, "operation": "measure"}, "whole ID"),
            ({"scope": {"collection_id": str(uuid4())}, "operation": "measure"}, "no collection"),
            ({"scope": {"documents": [document, "ffffffff", "eeeeeeee_v2"]}, "operation": "measure"}, "ffffffff.*eeeeeeee_v2"),
            ({"scope": {"documents": [f"{document}_v9"]}, "operation": "measure"}, "without this version"),
            ({"scope": {"documents": [f"{document}_v1", document]}, "operation": "measure"}, "two versions"),
            ({"scope": {"documents": [document]}, "operation": "measure", "parts": {"kind": "table", "select": "all"}}, "picture"),
            ({"scope": {"documents": [document]}, "operation": "measure", "parts": {"kind": "picture", "numbers": [0]}}, "from 1"),
            ({"scope": {"documents": [document]}, "operation": "measure", "model": "Nobody"}, "no model Nobody"),
            ({"scope": {"documents": [document]}, "operation": "measure", "write_model": "Gateway"}, "no write_model"),
        ]
        for request, reason in bad:
            with self.subTest(request=request), self.assertRaisesRegex(AppError, reason):
                self.analysis.prepare(self.jobs, request, "jobs", str(uuid4()))
        with self.assertRaisesRegex(AppError, "no ID from the app"):
            self.analysis.prepare(self.jobs, bad[0][0], "chat", "me")
        self.assertEqual(self.rows("SELECT count(*) FROM jobs"), [(0,)])

    def test_the_same_request_finds_its_job_also_after_the_collection_changed(self):
        first, second = self.add("A", "one"), self.add("B", "two")
        collection, request_id = self.collection(first), str(uuid4())
        number = self.prepare({"collection_id": collection}, request_id)
        self.collections.add(collection, [second])
        self.assertEqual(self.prepare({"collection_id": collection.upper()}, request_id, options={"tone": "plain"}, dry_run=False), number)
        # Something else is asked for, or it is another question: another job.
        self.assertNotEqual(self.prepare({"collection_id": collection}, request_id, options={"tone": "short"}), number)
        self.assertNotEqual(self.prepare({"collection_id": collection}), number)
        # A short ID, the whole ID and naming it twice are the same request.
        number = self.prepare({"documents": [first[:8]]}, request_id)
        self.assertEqual(self.prepare({"documents": [first, first[:8]]}, request_id), number)

    def test_requests_at_the_same_time_make_one_job(self):
        collection, request_id, found = self.collection(self.add("A", "one")), str(uuid4()), []
        threads = [threading.Thread(target=lambda: found.append(self.prepare({"collection_id": collection}, request_id))) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((len(found), len(set(found))), (8, 1))
        self.assertEqual(self.rows("SELECT count(*) FROM jobs"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_sources"), [(1,)])

    def test_the_overview_says_what_start_approves_and_nothing_is_sent_before(self):
        documents = [self.add("Alpha", "one", "two", "three"), self.add("Beta", "four"), self.add("Gamma", "please skip me")]
        collection = self.collection(*documents)
        table, _ = self.assets.add_table("Wells", checked_columns([{"name": "name", "kind": "text"}]), [["A"]], {"type": "app"}, "CC0")
        self.collections.add(collection, [table["id"]])
        number = self.ready({"collection_id": collection})
        job = self.jobs.read(number)
        overview, lines = job["overview"], "\n".join(job["overview"]["lines"])
        self.assertEqual(job["title"], "Measure paragraphs · Papers")
        self.assertIsNone(job["name"])
        self.assertIn("2 documents of the collection", lines)
        self.assertIn("Model: Gateway, the model of the chat. It runs at models.example.org", lines)
        self.assertNotIn("sk-secret", json.dumps(job))
        # Three paragraphs and one: each at most three times, and once more after an answer that can't be used.
        self.assertEqual(overview["calls"], {"least": 4, "most": 16})
        self.assertIn("4 requests when all goes well, and at most 16", lines)
        self.assertIn("2 not read", lines)
        self.assertEqual(overview["models"], [{"role": "read", "name": "Gateway", "reason": "chat", "here": False, "host": "models.example.org"}])
        items = self.jobs.items_page(number, describe=self.analysis.describe_items)["items"]
        self.assertEqual([(item["label"], item["state"], item["reason"]) for item in items], [
            ("Alpha", "planned", None), ("Beta", "planned", None), ("Gamma", "skipped", "It asks to be left out."),
            ("Wells", "skipped", "It is a table of its own. The tables in documents are read with their document.")])
        self.assertEqual(items[0]["asset"], f"{documents[0][:8]}_v1")
        # A document of one step needs no step to finish.
        self.assertEqual((job["progress"]["total"], job["progress"]["documents"]), (5, {"done": 0, "total": 2, "skipped": 2}))
        self.assertEqual((job["seconds_left"], job["look_first"]), (None, True))
        self.jobs.cancel(number)
        dry = self.prepare({"collection_id": collection}, dry_run=True)
        self.assertEqual(self.jobs.wait(dry), "dry_run")
        with self.assertRaisesRegex(AppError, "can't start"):
            self.jobs.start(dry, 1)
        late = self.ready({"collection_id": collection})
        self.catalogue.write(lambda db: db.execute("UPDATE jobs SET expires = '2020-01-01T00:00:00.000Z' WHERE job_no = ?", (late,)))
        self.assertEqual(self.jobs.wait(late, ("cancelled",)), "cancelled")
        self.assertEqual((self.server.requests, self.finished), ([], []))
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_calls"), [(0,)])

    def test_with_nothing_to_read_the_job_ends_with_the_reasons(self):
        number = self.prepare({"documents": [self.add("Gamma", "please skip me")]})
        self.assertEqual(self.jobs.wait(number), "done")
        job = self.jobs.read(number)
        self.assertEqual((job["message"], job["progress"]["total"], job["progress"]["done"]), ("Nothing to do.", 0, 0))
        self.assertEqual((self.server.requests, self.finished), ([], []))

    def test_a_model_on_this_computer_and_the_models_of_a_task(self):
        document = self.add("A", "one")
        lines = "\n".join(self.jobs.read(self.ready({"documents": [document]}, model="Here"))["overview"]["lines"])
        self.assertIn("Model: Here, asked for. It runs on this computer, and nothing leaves it.", lines)
        models.set_task("measure", None, "Here")
        self.assertIn("Here, chosen for this task", "\n".join(self.jobs.read(self.ready({"documents": [document]}))["overview"]["lines"]))
        models.set_task("measure", None, None)
        self.models("https://models.example.org/v1", active=None)
        with self.assertRaisesRegex(AppError, "Choose a model"):
            self.prepare({"documents": [document]})
        number = self.analysis.prepare(self.jobs, {"scope": {"documents": [document]}, "operation": "measure"}, "chat",
                                       str(uuid4()), None, "call_1", "Here")
        self.jobs.wait(number)
        self.assertEqual(self.jobs.read(number)["overview"]["models"][0]["name"], "Here")

    def test_a_changed_file_is_not_read(self):
        document = self.add("A", "one")
        asset = self.assets.read(document)
        path = self.assets.document_path(asset, asset["versions"][-1])
        path.write_bytes(path.read_bytes() + b"x")
        number = self.prepare({"documents": [document]})
        self.jobs.wait(number)
        self.assertEqual(self.jobs.items_page(number)["items"][0]["reason"], "Its file is not the one that was saved in the library.")


class StartTest(AnalysisTest):
    def changed(self, number, pattern):
        with self.assertRaisesRegex(AppError, pattern):
            self.jobs.start(number, self.jobs.read(number)["revision"])
        self.assertEqual(self.jobs.read(number)["state"], "waiting_for_start")
        self.assertEqual(self.server.requests, [])
        # Another look shows it as it is now, with a new revision, and only that one can start.
        self.jobs.look_again(number, self.jobs.read(number)["revision"])
        self.assertEqual(self.jobs.wait(number), "waiting_for_start")

    def test_start_refuses_what_changed_since_the_overview(self):
        first, second = self.add("A", "one"), self.add("B", "two")
        collection = self.collection(first)
        number = self.ready({"collection_id": collection})
        self.collections.add(collection, [second])
        self.changed(number, "documents changed")
        self.assertEqual(self.progress(number)["documents"]["total"], 2)
        with self.assertRaisesRegex(AppError, "overview changed"):
            self.jobs.start(number, 1)
        self.add("A", "one", "and more")
        self.changed(number, "documents changed")
        document_metadata.change(self.catalogue, first, {"year": 1999})
        self.changed(number, "metadata of a document changed")
        self.models("https://elsewhere.example.org/v1")
        self.changed(number, "another address")
        models.set_task("measure", None, "Here")
        self.changed(number, "Another model")
        models.set_task("measure", None, None)
        self.jobs.look_again(number, self.jobs.read(number)["revision"])
        self.jobs.wait(number)
        # What has nothing to do with it doesn't matter.
        document_metadata.change(self.catalogue, first, {"journal": "Rocks", "title": "Zeta"})
        self.assertEqual(self.jobs.read(number)["revision"], 7)
        self.jobs.start(number, 7)
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual({url for url, _ in self.server.requests}, {"https://elsewhere.example.org/v1/chat/completions"})
        with self.assertRaisesRegex(AppError, "changed since it was shown"):
            self.jobs.look_again(number, 7)

    def test_the_documents_of_a_job_that_runs_stay_out_of_the_trash(self):
        first, second = self.add("A", "one"), self.add("B", "two", "three")
        collection = self.collection(first, second)
        self.server.open.clear()
        number = self.begin({"collection_id": collection})
        until(lambda: self.server.active == 2)
        for document in (first, second):
            with self.assertRaisesRegex(AppError, f"Job #{number} uses"):
                self.assets.delete_documents([document])
        # It can still leave the collection: nothing more of it is sent.
        self.collections.remove(collection, [second])
        self.server.open.set()
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual([name for name, _ in self.finished], ["A"])
        self.assertEqual(len(self.server.requests), 2)
        items = self.jobs.items_page(number)["items"]
        self.assertEqual([(item["state"], item["code"]) for item in items], [("done", None), ("skipped", "left_collection")])
        self.assertEqual((self.progress(number)["done"], self.progress(number)["total"]), (4, 4))
        self.assets.delete_documents([first])

    def test_the_answers_come_to_the_operation_and_every_request_is_in_the_book(self):
        number = self.begin({"documents": [self.add("A", "one", "two"), self.add("B", "three")]}, model="Gateway")
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(sorted(self.finished), [("A", [4, 4]), ("B", [4])])
        self.assertEqual(self.rows("SELECT outcome, status, input_tokens, output_tokens, count(*) FROM analysis_calls GROUP BY 1, 2, 3, 4"),
                         [("answered", None, 11, 3, 3)])
        self.assertEqual(self.rows("SELECT run_revision, documents, calls, max_calls FROM analysis_runs"), [(1, 2, 3, 12)])
        body = self.server.requests[0][1]
        self.assertEqual((body["model"], body["max_tokens"], body["stream"]), ("small", 100, False))
        progress = self.progress(number)
        self.assertEqual((progress["done"], progress["total"], progress["documents"]["done"], progress["seconds_left"]), (4, 4, 2, None))


class LimitsTest(AnalysisTest):
    def test_an_answer_that_cannot_be_used_is_asked_for_once_more(self):
        self.server.next = ["It is long.", '```json\n{"length": 3}\n```']
        number = self.begin({"documents": [self.add("A", "one")]})
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.finished, [("A", [3])])
        second = self.server.requests[1][1]["messages"]
        self.assertEqual([message["role"] for message in second], ["user", "assistant", "user"])
        self.assertIn("Answer with JSON only", second[2]["content"])
        self.assertEqual(self.rows("SELECT repair, outcome FROM analysis_calls ORDER BY call_no"), [(0, "invalid"), (1, "answered")])

    def test_a_document_with_a_failed_step_is_not_saved_and_retry_asks_only_for_that_step(self):
        self.server.always = {"bad": "no"}
        documents = [self.add("A", "one", "a bad one", "three"), self.add("B", "four")]
        number = self.begin({"documents": documents})
        self.assertEqual(self.jobs.wait(number), "done_with_errors")
        self.assertEqual([name for name, _ in self.finished], ["B"])
        # The other steps of the document were done, and stay.
        self.assertEqual(len(self.server.requests), 5)
        progress = self.progress(number)
        self.assertEqual((progress["done"], progress["total"], progress["failed"], progress["documents"]["done"]), (5, 5, 2, 2))
        self.assertIn("1 of 3 steps failed", self.jobs.items_page(number, "failed")["items"][0]["reason"])
        offer = self.jobs.read(number)["retry"]
        self.assertEqual(offer, {"documents": 1, "calls": 4, "run_revision": 1})
        for wrong in (None, {}, {**offer, "calls": 3}, {**offer, "run_revision": 2}):
            with self.assertRaisesRegex(AppError, "up to 4 requests for 1 document"):
                self.jobs.retry(number, wrong)
        self.server.always, self.server.open = {}, threading.Event()
        self.jobs.retry(number, offer)
        progress = self.progress(number)
        self.assertEqual((progress["run_revision"], progress["done"], progress["total"], progress["calls"]["most"]), (2, 3, 5, 4))
        with self.assertRaisesRegex(AppError, "nothing to retry"):
            self.jobs.retry(number, offer)
        self.server.open.set()
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual((len(self.server.requests), self.finished[-1]), (6, ("A", [4, 4, 4])))
        self.assertIsNone(self.jobs.read(number)["retry"])
        self.assertEqual(self.rows("SELECT run_revision, calls, max_calls FROM analysis_runs"), [(1, 5, 16), (2, 1, 4)])

    def test_a_server_that_fails_is_asked_as_often_as_approved(self):
        self.server.always = {"one": httpx.Response(500)}
        number = self.begin({"documents": [self.add("A", "one")]})
        self.assertEqual(self.jobs.wait(number), "failed")
        self.assertEqual(len(self.server.requests), READ.tries)
        self.assertEqual(self.jobs.items_page(number)["items"][0]["reason"], "Gateway had an error (500).")

    def test_the_same_failure_five_times_in_a_row_stops_the_job_and_resume_goes_on(self):
        self.speed = Speed(4, 1)
        self.server.always = {"p": httpx.ConnectError("no")}
        number = self.begin({"documents": [self.add(name, f"p {name}") for name in "ABCDEFGHIJ"]})
        self.assertEqual(self.jobs.wait(number), "stopped")
        self.assertRegex(self.jobs.read(number)["message"], "could not be reached. This happened 5 times")
        until(lambda: not self.jobs.running)
        self.assertEqual(len(self.server.requests), 5)
        self.server.always = {}
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual((len(self.server.requests), len(self.finished), self.jobs.read(number)["message"]), (15, 10, None))

    def test_a_rejected_key_stops_at_once(self):
        self.speed = Speed(4, 1)
        self.server.always = {"p": httpx.Response(401)}
        number = self.begin({"documents": [self.add(name, f"p {name}") for name in "ABC"]})
        self.assertEqual(self.jobs.wait(number), "stopped")
        until(lambda: not self.jobs.running)
        self.assertRegex(self.jobs.read(number)["message"], "doesn't accept the key")
        self.assertEqual(len(self.server.requests), 1)

    def test_another_address_is_never_asked(self):
        self.server.open.clear()
        self.speed = Speed(4, 1)
        number = self.begin({"documents": [self.add("A", "one", "two")]})
        until(lambda: self.server.active == 1)
        self.models("https://elsewhere.example.org/v1")
        self.server.open.set()
        self.assertEqual(self.jobs.wait(number), "stopped")
        until(lambda: not self.jobs.running)
        self.assertRegex(self.jobs.read(number)["message"], "another address than the overview showed")
        with self.assertRaisesRegex(AppError, "another address"):
            self.jobs.resume(number)
        self.assertEqual({url for url, _ in self.server.requests}, {"https://models.example.org/v1/chat/completions"})
        self.models("https://models.example.org/v1")
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")
        # The first answer was kept: it was not asked for again.
        self.assertEqual(len(self.server.requests), 2)

    def test_a_redirect_is_not_followed(self):
        self.server.always = {"one": httpx.Response(307, headers={"location": "https://elsewhere.example.org/"})}
        number = self.begin({"documents": [self.add("A", "one")]})
        self.assertEqual(self.jobs.wait(number), "stopped")
        self.assertEqual(len(self.server.requests), 1)

    def test_a_rate_limit_costs_nothing_and_lets_fewer_ask(self):
        self.server.open.clear()
        self.server.next = [httpx.Response(429, headers={"retry-after": "1"})] * 6
        number = self.begin({"documents": [self.add(name, f"p {name}") for name in "ABCDEFGH"]})
        until(lambda: self.server.active == 8)
        self.server.open.set()
        until(lambda: self.progress(number)["wait_reason"])
        self.assertEqual(self.progress(number)["wait_reason"], "Gateway asked to wait 1 s.")
        endpoint = models.endpoint_of(*self.analysis.routes.find(list(self.analysis.routes_in(self.catalogue.write(
            lambda db: self.analysis.row(db, number))).values())[0]))
        self.assertLessEqual(self.jobs.slots.limit(endpoint), 5)
        self.server.most = 0
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertLessEqual(self.server.most, 6)
        self.assertEqual((len(self.server.requests), len(self.finished)), (14, 8))
        self.assertEqual(self.rows("SELECT calls FROM analysis_runs"), [(8,)])
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_calls WHERE outcome = 'limited'"), [(6,)])

    def test_a_server_that_asks_to_wait_for_hours_stops_the_job(self):
        self.server.next = [httpx.Response(429, headers={"retry-after": "7200"})]
        number = self.begin({"documents": [self.add("A", "one")]})
        self.assertEqual(self.jobs.wait(number), "stopped")
        self.assertRegex(self.jobs.read(number)["message"], "asks to wait 120 min")

    def test_a_step_that_is_too_long_is_not_sent(self):
        number = self.begin({"documents": [self.add("A", "long " * 500)]})
        self.assertEqual(self.jobs.wait(number), "failed")
        self.assertEqual((self.server.requests, self.jobs.items_page(number)["items"][0]["code"]), ([], "too_large"))


class StopTest(AnalysisTest):
    def test_stop_and_a_restart_keep_the_answers_and_the_count(self):
        document = self.add("A", *(f"text {number}" for number in range(6)))
        self.server.hold_from = 3
        self.server.open.clear()
        number = self.begin({"documents": [document]})
        until(lambda: self.server.active == 1 and len(self.server.requests) == 3)
        self.jobs.stop(number)
        until(lambda: not self.jobs.running)
        sent, done = len(self.server.requests), self.progress(number)["done"]
        self.assertEqual(sent, done + 1)
        self.assertEqual(self.rows("SELECT outcome, code FROM analysis_calls ORDER BY call_no DESC LIMIT 1"), [("uncertain", "stopped")])
        time.sleep(0.2)
        self.assertEqual(len(self.server.requests), sent)
        self.assertIsNone(self.jobs.read(number)["retry"])
        self.jobs.resume(number)
        until(lambda: self.server.active == 1)
        # The app ends with a request on its way, and starts again.
        self.jobs.close()
        self.assertEqual(self.finished, [])
        self.server.open.set()
        self.open()
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.finished, [("A", [4] * 6)])
        # Six answers, one request that was stopped, and one that the end of the app broke off.
        self.assertEqual(self.rows("SELECT outcome, count(*) FROM analysis_calls GROUP BY 1"), [("answered", 6), ("uncertain", 2)])
        self.assertEqual(self.rows("SELECT run_revision, calls FROM analysis_runs"), [(1, 8)])

    def test_a_stop_right_after_a_document_was_given_out_ends_it(self):
        number = self.ready({"documents": [self.add("A", "one", "two")]})
        # The event loop is busy, so the document and its Stop come to it at once.
        held = threading.Event()
        self.jobs.loop.call_soon_threadsafe(held.wait)
        self.jobs.start(number, self.jobs.read(number)["revision"])
        until(lambda: self.jobs.running)
        stopping = threading.Thread(target=self.jobs.stop, args=(number,))
        stopping.start()
        until(lambda: self.jobs.stopping(number))
        stopping.join()
        held.set()
        until(lambda: not self.jobs.running)
        self.assertEqual(self.server.requests, [])
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")

    def test_a_stop_while_a_document_writes_down_its_end(self):
        number, executor, held = self.ready({"documents": [self.add("A", "one")]}), ThreadPoolExecutor(1), threading.Event()
        self.addCleanup(executor.shutdown)
        self.addCleanup(held.set)
        self.jobs.loop.call_soon_threadsafe(self.jobs.loop.set_default_executor, executor)
        ending = threading.Event()

        async def last(_jobs, _item):
            # The thread that writes down the end is busy, so the end waits when Stop comes.
            executor.submit(held.wait)
            self.jobs.loop.call_later(0.05, ending.set)

        with mock.patch.object(self.analysis, "run", last), mock.patch.object(self.jobs.kinds["document_analysis"], "run_async", last):
            self.jobs.start(number, self.jobs.read(number)["revision"])
            self.assertTrue(ending.wait(5))
            self.jobs.stop(number)
            time.sleep(0.1)
            held.set()
            until(lambda: not self.jobs.running)

    def test_a_crash_leaves_no_open_request_and_a_scan_starts_again(self):
        document = self.add("A", "one", "two")
        number = self.begin({"documents": [document]})
        self.jobs.wait(number)
        self.jobs.close()
        self.catalogue.write(lambda db: db.execute("UPDATE analysis_calls SET ended = NULL, outcome = NULL WHERE call_no = 1"))
        with mock.patch.object(Jobs, "give_out", return_value=False):
            self.open()
            again = self.prepare({"documents": [document]})
            self.jobs.close()
        self.analysis.plan(self.jobs, again)
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_units WHERE job_no = ?", again), [(3,)])
        self.open()
        self.assertEqual(self.jobs.wait(again), "waiting_for_start")
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_units WHERE job_no = ?", again), [(3,)])
        self.assertEqual(self.rows("SELECT outcome FROM analysis_calls WHERE call_no = 1"), [("uncertain",)])


class ProgressTest(AnalysisTest):
    def test_the_bar_moves_within_one_document_and_is_never_full_while_it_runs(self):
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(12)))]})
        seen = []
        while self.jobs.read(number)["state"] == "running":
            progress = self.progress(number)
            seen.append((progress["done"], progress["total"]))
            time.sleep(0.002)
        self.assertEqual({total for _, total in seen}, {13})
        self.assertLess(max(done for done, _ in seen[:-1]), 13)
        self.assertGreater(len(set(seen)), 2)
        self.assertEqual([(each["stage"], each["done"], each["total"]) for each in self.progress(number)["stages"]],
                         [("read", 12, 12), ("finish", 1, 1)])

    def test_time_left_needs_a_first_step_and_all_views_have_the_same_numbers(self):
        self.server.open.clear()
        documents = [self.add(name, "one", "two", "three") for name in "ABCD"]
        self.speed = Speed(4, 2)
        number = self.begin({"documents": documents})
        until(lambda: self.server.active == 2)
        progress = self.progress(number)
        self.assertEqual((progress["seconds_left"], progress["active"], progress["limit"]), (None, 2, 2))
        self.assertEqual(progress["current"][0], {"name": "A", "stage": "read", "title": "Reading paragraphs", "label": "paragraph 1", "ordinal": 1})
        # Ten seconds for each step: twelve steps of four documents, two at a time.
        self.catalogue.write(lambda db: db.execute(
            "UPDATE analysis_units SET state = 'done', seconds = 10, result = '4' WHERE ordinal = 4 AND position = 1"))
        with self.catalogue.reading() as db:
            job = self.jobs.described(db, self.jobs.job_row(db, number))
        self.assertAlmostEqual(job["seconds_left"], 60, delta=2)
        self.assertEqual(job["progress"]["eta_basis"], "measured")
        listed = self.jobs.list_page()["jobs"][0]
        self.assertEqual({**listed, "seconds_left": 0, "progress": {**listed["progress"], "seconds_left": 0}},
                         {**job, "seconds_left": 0, "progress": {**job["progress"], "seconds_left": 0}})
        told = job_for_model(job)
        self.assertEqual((told["steps_done"], told["steps"], told["seconds_left"], told["minutes_left"]), (1, 16, job["seconds_left"], 1))
        self.jobs.stop(number)
        self.assertIsNone(self.jobs.read(number)["seconds_left"])
        self.server.open.set()

    def test_an_earlier_job_like_it_gives_the_time_before_start(self):
        document = self.add("A", "one", "two")
        self.jobs.wait(self.begin({"documents": [document]}))
        self.catalogue.write(lambda db: db.execute("UPDATE analysis_units SET seconds = 30 WHERE stage = 'read'"))
        overview = self.jobs.read(self.ready({"documents": [document]}))["overview"]
        self.assertEqual(overview["seconds"], 60)
        self.assertIn("About 60 s, as earlier jobs like it.", overview["lines"])
        # Another model: nothing is known.
        self.assertIsNone(self.jobs.read(self.ready({"documents": [document]}, model="Here"))["overview"]["seconds"])

    def test_the_rest_is_played_through_in_its_order(self):
        def summary(places):
            reads = [Piece(10, "read") for _ in range(8)]
            groups = [Piece(15, "read", after=(0, 1, 6)), Piece(15, "read", after=(2, 3, 7))]
            return seconds_left([*reads, *groups, Piece(25, "write", after=(8, 9))], {"read": places, "write": 1})

        self.assertEqual((summary(4), summary(2)), (60, 80))
        # One document after the other steps, however many places are free.
        self.assertEqual(seconds_left([Piece(80, "read")], {"read": 4}), 80)
        self.assertEqual(seconds_left([Piece(10, "read", running=4)], {"read": 1}), 6)
        self.assertEqual(seconds_left([Piece(10, "read", running=400)], {"read": 1}), 1)
        self.assertEqual(seconds_left([Piece(10, "read", wait=30)], {"read": 1}), 40)
        self.assertIsNone(seconds_left([Piece(10, "read"), Piece(None, "write", after=(0,))], {"read": 1, "write": 1}))
        # What waits for others leaves its place to them until then.
        self.assertEqual(seconds_left([Piece(10, "read"), Piece(1, "read", after=(0,)), Piece(9, "read"), Piece(9, "read")], {"read": 2}), 18)
        many = [Piece(1, "read")] * 6000
        self.assertEqual(seconds_left(many, {"read": 6}), 1000)


class TogetherTest(AnalysisTest):
    """Steps of one document that several agents do at the same time."""

    def setUp(self):
        super().setUp()
        self.use(replace(self.operation, stages=(replace(READ, together="reading"),)))

    def use(self, operation):
        self.operation = operation
        analysis_operations.install(operation)

    def ended(self, number, state="done"):
        self.assertEqual(self.jobs.wait(number), state, self.jobs.read(number)["message"])

    def test_which_steps_need_others(self):
        stages = (replace(READ, name="a", together="x"), replace(READ, name="b", together="x"), replace(READ, name="c"), replace(READ, name="d", together="y"))
        groups = replace(self.operation, stages=stages).groups(list("cabaccdda"))
        self.assertEqual(groups, [[0], [1, 2, 3], [4], [5], [6, 7], [8]])

    def test_one_document_gets_all_agents_and_its_result_is_put_together_once_in_order(self):
        self.speed = Speed(4, 4)
        self.server.open.clear()
        self.server.always = {f"text {number}": json.dumps({"length": number}) for number in range(10)}
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(10)))]})
        until(lambda: self.server.active == 4)
        time.sleep(0.05)
        self.assertEqual(self.server.active, 4)
        self.assertEqual(self.jobs.activity()["agents"], {"active": 4, "limit": 4})
        self.assertEqual(self.jobs.activity()["servers"][0]["active"], 4)
        now = self.progress(number)
        self.assertEqual((now["active"], now["current"][0]["label"]), (1, "paragraph 1, paragraph 2 and 2 more"))
        self.server.open.set()
        self.ended(number)
        self.assertEqual(self.finished, [("A", list(range(10)))])
        self.assertEqual((len(self.server.requests), self.server.most), (10, 4))
        self.assertEqual(self.jobs.activity()["agents"]["active"], 0)

    def test_a_document_that_waits_gets_the_next_agent(self):
        self.speed, self.server.slow = Speed(4, 3), 0.05
        first = self.begin({"documents": [self.add("A", *(f"long {number}" for number in range(24)))]})
        until(lambda: self.server.active == 3)
        second = self.begin({"documents": [self.add("B", "short 1", "short 2")]})
        self.ended(second)
        self.assertEqual(self.jobs.read(first)["state"], "running")
        self.ended(first)
        self.assertEqual(self.server.most, 3)

    def test_a_server_that_takes_one_at_a_time_gets_one(self):
        self.models("http://localhost:9999/v1")
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(6)))]})
        self.ended(number)
        self.assertEqual((self.server.most, len(self.server.requests)), (1, 6))

    def test_stop_ends_all_and_resume_asks_only_for_what_is_left(self):
        self.speed, self.server.hold_from = Speed(4, 4), 5
        self.server.open.clear()
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(12)))]})
        until(lambda: len(self.server.requests) == 8 and self.server.active == 4)
        answered = self.rows("SELECT count(*) FROM analysis_units WHERE state = 'done' AND stage = 'read'")[0][0]
        self.assertEqual(answered, 4)
        self.jobs.stop(number)
        until(lambda: not self.jobs.running)
        self.assertEqual((self.server.active, self.jobs.activity()["agents"]["active"]), (0, 0))
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_calls WHERE ended IS NULL"), [(0,)])
        sent = len(self.server.requests)
        self.server.open.set()
        self.jobs.resume(number)
        self.ended(number)
        self.assertEqual(len(self.server.requests) - sent, 12 - answered)
        self.assertEqual([len(results) for _, results in self.finished], [12])

    def test_a_step_that_fails_keeps_no_other_from_being_answered_and_retry_asks_only_for_it(self):
        self.server.always = {"text 3": "no", "text 7": "no"}
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(10)))]})
        self.ended(number, "failed")
        self.assertEqual(self.finished, [])
        self.assertEqual(self.rows("SELECT position FROM analysis_units WHERE state = 'failed' AND stage = 'read' ORDER BY position"), [(4,), (8,)])
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_units WHERE state = 'done' AND stage = 'read'"), [(8,)])
        self.server.always, sent = {}, len(self.server.requests)
        offer = self.jobs.read(number)["retry"]
        self.jobs.resume(number, ("failed",), {name: offer[name] for name in ("calls", "run_revision")})
        self.ended(number)
        self.assertEqual((len(self.server.requests) - sent, len(self.finished)), (2, 1))

    def test_a_server_that_is_busy_or_fails_once_costs_no_answer(self):
        self.server.next = ['{"length": 4}', httpx.Response(429, headers={"retry-after": "0"}), '{"length": 4}', httpx.Response(500)]
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(10)))]})
        self.ended(number)
        self.assertEqual(self.finished, [("A", [4] * 10)])
        self.assertEqual(self.rows("SELECT outcome, count(*) FROM analysis_calls GROUP BY outcome ORDER BY outcome"),
                         [("answered", 10), ("failed", 1), ("limited", 1)])

    def test_a_rejected_key_stops_the_job_with_all_its_agents(self):
        self.server.always = {"text": httpx.Response(401)}
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(30)))]})
        self.ended(number, "stopped")
        until(lambda: not self.jobs.running)
        self.assertLess(len(self.server.requests), 30)
        self.assertEqual(self.jobs.activity()["agents"]["active"], 0)

    def test_a_step_that_needs_the_others_comes_after_them(self):
        seen = []

        async def read(context, unit):
            if unit.stage == "read":
                return await read_one(context, unit)
            seen.append(list(context.results))
            return sum(context.results)

        def steps(index, request, source):
            return [*paragraphs(index, request, source), Unit("sum", "sum", "the sum"), Unit("after", "sum", "again")]

        self.use(replace(self.operation, stages=(replace(READ, together="reading"), Stage("sum", "Adding", ("sum", "sums"), None)), units=steps, run=read))
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(6)))]})
        self.ended(number)
        self.assertEqual(seen, [[4] * 6, [4] * 6 + [24]])

    def test_the_time_that_is_left_counts_the_agents_that_one_document_gets(self):
        self.speed = Speed(4, 4)
        self.server.open.clear()
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(9)))]})
        until(lambda: self.server.active == 4)
        self.catalogue.write(lambda db: db.execute("UPDATE analysis_units SET state = 'done', seconds = 10, result = '4' WHERE position = 9"))
        # Eight steps of ten seconds, four at a time.
        self.assertAlmostEqual(self.jobs.read(number)["seconds_left"], 20, delta=2)
        self.jobs.stop(number)
        self.server.open.set()

    def test_the_session_says_which_step_an_entry_is_of(self):
        number = self.begin({"documents": [self.add("A", *(f"text {number}" for number in range(5)))]})
        self.ended(number)
        [file] = paths.sessions_dir().glob("jobs/*/*.jsonl")
        entries = [json.loads(line) for line in file.read_text().splitlines()]
        for position in range(1, 6):
            self.assertEqual([each["type"] for each in entries if each.get("position") == position], ["step", "request", "answer", "check", "step_result"])


class ChatTest(AnalysisTest):
    def setUp(self):
        super().setUp()
        self.box = Toolbox(mock.Mock(), mock.Mock(), self.assets)
        self.box.jobs, self.box.analysis, self.box.collections = self.jobs, self.analysis, self.collections
        self.document = self.add("A", "one")

    def answer(self, *batches, request_id=None, screen=None):
        """One question in the chat: the model calls the tools of each batch, and then answers."""
        calls = [[{"index": position, "id": f"call_{position}", "function": {"name": name, "arguments": json.dumps(arguments)}}
                  for position, (name, arguments) in enumerate(batch)] for batch in batches]

        def reply(request):
            delta = {"tool_calls": calls.pop(0)} if calls else {"content": "It is ready."}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\ndata: [DONE]\n\n")

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                return [event async for event in models.chat(
                    client, self.box, "Gateway", [{"role": "user", "content": "go"}], screen, "session-1", request_id)]

        self.events = asyncio.run(run())
        return [event["tool_result"] for event in self.events if "tool_result" in event]

    def written(self):
        """The text of the last answer."""
        return "".join(event.get("text", "") for event in self.events)

    def test_the_tool_is_offered_only_with_an_operation(self):
        definition = next(each for each in self.box.definitions() if each["function"]["name"] == "prepare_analysis_job")
        properties = definition["function"]["parameters"]["properties"]
        self.assertEqual((properties["operation"]["enum"], properties["options"]["properties"]["tone"]["enum"]),
                         (["measure"], ["plain", "short"]))
        analysis_operations.OPERATIONS.clear()
        self.assertNotIn("prepare_analysis_job", self.box.available())
        self.assertNotIn("prepare_analysis_job", [each["function"]["name"] for each in self.box.definitions()])
        # The Tools view shows it, and says why it can't be used.
        [shown] = [each for each in self.box.overview()["tools"] if each["name"] == "prepare_analysis_job"]
        self.assertIn("nothing to use it for", shown["reason"])

    def test_a_question_makes_one_job_with_its_session(self):
        request, request_id = {"scope": {"documents": [self.document]}, "operation": "measure"}, str(uuid4())
        first, second = self.answer([("prepare_analysis_job", request)], [("prepare_analysis_job", request)], request_id=request_id)
        content = json.loads(first["content"])
        self.assertEqual(content["prepared_job"], json.loads(second["content"])["prepared_job"])
        # The same question once more, such as after the connection broke.
        [again] = self.answer([("prepare_analysis_job", request)], request_id=request_id)
        self.assertEqual(json.loads(again["content"])["prepared_job"], content["prepared_job"])
        [other] = self.answer([("prepare_analysis_job", request)])
        self.assertNotEqual(json.loads(other["content"])["prepared_job"], content["prepared_job"])
        self.assertEqual(self.jobs.read(content["prepared_job"]["job"])["session"], "session-1")
        self.assertEqual(self.rows("SELECT origin, request_id, call_id FROM analysis_requests ORDER BY job_no LIMIT 1"),
                         [("chat", request_id, "call_0")])
        # A model can't say for whom it asks.
        [refused] = self.answer([("prepare_analysis_job", {**request, "session": "another"})])
        self.assertFalse(refused["ok"])

    def test_a_model_can_not_choose_the_model_of_a_job(self):
        request = {"scope": {"documents": [self.document]}, "operation": "measure"}
        for extra in ({"model": "Here"}, {"write_model": "Here"}, {"agent": "documents"}, {"origin": "jobs"},
                      {"scope": {"results": {"job": 1, "revision": 2}}}):
            with self.subTest(extra=extra):
                [refused] = self.answer([("prepare_analysis_job", {**request, **extra})])
                self.assertFalse(refused["ok"])
                self.assertRegex(refused["content"], "has no")
        self.assertEqual(self.rows("SELECT count(*) FROM jobs"), [(0,)])
        # The form in Jobs can.
        number = self.prepare(request["scope"], model="Here")
        self.assertEqual(json.loads(self.rows("SELECT routes FROM analysis_requests WHERE job_no = ?", number)[0][0])["read"]["name"], "Here")

    def test_the_choices_of_all_operations_are_offered_and_each_takes_its_own(self):
        analysis_operations.OPERATIONS.clear()
        for each in (extract_metadata, classify_types, classify_documents, extract_rows, gather_metrics, summarize, classify_pictures,
                     describe_pictures, describe_tables, repair_headings):
            analysis_operations.install(each.OPERATION)
        options = tools.analysis_properties(self.box, None)["options"]["properties"]
        self.assertLessEqual({"save", "overwrite", "fill_missing", "review"}, set(options["write"]["enum"]))
        self.assertEqual(len(options["write"]["enum"]), len(set(options["write"]["enum"])))
        scope = {"documents": [self.document]}
        for operation in analysis_operations.OPERATIONS.values():
            for name, option in operation.options.items():
                self.assertIn(f"({operation.name}", options[name]["description"])
                for choice in option.choices if option.kind == "choice" else ():
                    self.assertIn(choice, options[name]["enum"])
        def write(operation, value):
            return analysis_operations.checked({"scope": scope, "operation": operation, "options": {"write": value}})["options"]["write"]
        for operation, good, bad in (("classify_pictures", "save", "overwrite"), ("repair_headings", "overwrite", "save")):
            self.assertEqual([write(operation, value) for value in (good, "review")], [good, "review"])
            with self.assertRaisesRegex(AppError, "write is one of"):
                write(operation, bad)

    def test_an_answer_that_prepares_a_job_changes_no_metadata(self):
        edit = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"year": 2001}}]})
        prepare = ("prepare_analysis_job", {"scope": {"documents": [self.document]}, "operation": "measure"})
        results = self.answer([edit, prepare], [edit])
        self.assertEqual([result["ok"] for result in results], [False, True, False])
        self.assertIn("waits for the user's Start", results[0]["content"])
        self.assertEqual(self.rows("SELECT count(*) FROM metadata_changes"), [(0,)])
        # A model may say that it made the change all the same, so the app says that it did not.
        self.assertIn("were not saved, because this answer also asked for a job", self.written())
        # The next question can.
        self.assertTrue(self.answer([edit])[0]["ok"])
        self.assertEqual(self.rows("SELECT count(*) FROM metadata_changes"), [(1,)])

    def test_an_edit_before_the_job_is_not_saved_either(self):
        edit = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"year": 2001}}]})
        prepare = ("prepare_analysis_job", {"scope": {"documents": [self.document]}, "operation": "measure"})
        self.assertEqual([result["ok"] for result in self.answer([edit], [prepare])], [True, True])
        self.assertEqual(self.rows("SELECT count(*) FROM metadata_changes"), [(0,)])
        # The user reads that, and the model does with the next question.
        self.assertIn("were not saved, because this answer also asked for a job", self.written())
        self.assertIn("were not saved", self.events[-1]["messages"][-1]["content"])
        self.assertFalse(any("library" in event for event in self.events))

    def test_edits_are_saved_when_the_answer_ends(self):
        def edit(**values):
            return "edit_document_metadata", {"documents": [{"document": self.document, "set": values}]}

        first, second, third, wrong = self.answer([edit(year=2001)], [edit(year=2001)], [edit(year=2002, title="Another")], [edit(year=99)])
        self.assertEqual([each["summary"] for each in (first, second, third)],
                         ["Changes 1 document when the answer ends", "Nothing changed", "Changes 1 document when the answer ends"])
        self.assertFalse(wrong["ok"])
        self.assertEqual(json.loads(third["content"])["documents"][0]["changes"][0], {"field": "year", "old": 2001, "new": 2002})
        self.assertEqual(self.rows("SELECT field, new FROM metadata_changes ORDER BY change_no"), [("year", "2001"), ("year", "2002"), ("title", '"Another"')])
        kinds = [next(iter(event)) for event in self.events]
        self.assertEqual(kinds[-2:], ["library", "messages"])
        self.assertEqual(self.written(), "It is ready.")

    def test_an_answer_that_is_stopped_saves_no_edit(self):
        edit = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"year": 2001}}]})
        question = Question("Gateway", None, "x")
        _, _, ok, _ = asyncio.run(self.box.run(edit[0], json.dumps(edit[1]), lambda event: None, question))
        self.assertEqual((ok, len(question.edits), self.rows("SELECT count(*) FROM metadata_changes")), (True, 1, [(0,)]))

    def test_a_tool_call_at_the_step_limit_discards_the_edit(self):
        edit = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"year": 2001}}]})
        prepare = ("prepare_analysis_job", {"scope": {"documents": [self.document]}, "operation": "measure"})
        with mock.patch.object(models, "tool_steps", return_value=2):
            self.answer([edit], [prepare])
        self.assertTrue(any("stopped" in event for event in self.events))
        self.assertIn("were not saved", self.written())
        self.assertFalse(any("library" in event for event in self.events))
        self.assertEqual(self.rows("SELECT count(*) FROM metadata_changes"), [(0,)])

    def test_cancellation_and_model_failure_discard_edits(self):
        turn = models.stream_turn
        edit = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"year": 2001}}]})

        async def interrupted(*args):
            if args[-1] == 2:
                raise failure
            async for event in turn(*args):
                yield event

        for failure in (asyncio.CancelledError(), models.ModelError("Disconnected.")):
            with mock.patch.object(models, "stream_turn", interrupted), self.assertRaises(type(failure)):
                self.answer([edit])
            self.assertEqual(self.rows("SELECT count(*) FROM metadata_changes"), [(0,)])

    def test_chat_only_saves_the_changes_it_showed_and_preserves_newer_edits(self):
        turn = models.stream_turn

        async def meanwhile(*args):
            if args[-1] == 2:
                document_metadata.change(self.catalogue, self.document, {"year": 2026, "journal": "My edit"}, set_by="user")
            async for event in turn(*args):
                yield event

        edit = ("edit_document_metadata", {"documents": [
            {"document": self.document, "set": {"title": "New title"}, "remove": ["year"]},
            {"document": self.document, "set": {"journal": "Proposed"}}]})
        repeat = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"journal": "Repeated"}}]})
        with mock.patch.object(models, "stream_turn", meanwhile):
            self.answer([edit], [repeat])
        self.assertEqual(self.rows("SELECT field, value FROM document_metadata ORDER BY field"),
                         [("journal", '"My edit"'), ("title", '"New title"'), ("year", "2026")])
        self.assertIn("journal", self.written())
        self.assertEqual(self.rows("SELECT field FROM metadata_changes WHERE set_by = 'model'"), [("title",)])

    def test_an_edit_that_can_not_be_saved_any_more_is_said(self):
        edit = ("edit_document_metadata", {"documents": [{"document": self.document, "set": {"year": 2001}}]})
        turn = models.stream_turn

        async def meanwhile(*args):
            if args[-1] == 2:
                self.assets.move_to_trash(self.document, 1)
            async for event in turn(*args):
                yield event

        with mock.patch.object(models, "stream_turn", meanwhile):
            self.answer([edit])
        self.assertIn("could not be saved", self.written())
        self.assertFalse(any("library" in event for event in self.events))

    def test_the_app_fills_in_what_is_on_screen(self):
        def screen(**fields):
            return {"v": 1, "status": "ready", **fields}

        def prepare(scope, on=None):
            [result] = self.answer([("prepare_analysis_job", {"scope": scope, "operation": "measure"})], screen=on)
            if not result["ok"]:
                return None, json.loads(result["content"])["error"], None
            content = json.loads(result["content"])
            number = content["prepared_job"]["job"]
            self.jobs.wait(number)
            with self.catalogue.reading() as db:
                asked = json.loads(db.execute("SELECT request FROM analysis_requests WHERE job_no = ?", (number,)).fetchone()[0])
            return asked["scope"], self.jobs.read(number)["overview"]["lines"], content.get("not_on_screen")

        other = self.add("B", "two")
        [here, there] = [self.collections.create(name)["id"] for name in ("Here", "There")]
        self.collections.add(here, [self.document])
        self.collections.add(there, [other])
        reading = screen(view="collections", mode="detail", collection_id=here)
        document = screen(view="library", mode="document", document=f"{self.document[:8]}_v1")
        scope, line, said = prepare({"on_screen": True}, reading)
        self.assertEqual((scope, said), ({"collection_id": here}, None))
        self.assertTrue(line[1].startswith("1 document of the collection"))
        self.assertEqual(prepare({"on_screen": True}, document)[0], {"documents": [f"{self.document}_v1"]})
        # Another one than on screen: the overview begins with it, and the model reads it too.
        for wanted, on, words in (
                ({"collection_id": there}, reading, "this job is for the collection “There”, and you had the collection “Here” open."),
                ({"library": True}, reading, "this job is for the whole library, and you had the collection “Here” open."),
                ({"documents": [other]}, reading, "this job is for “B”, and you had the collection “Here” open (it is not in it)."),
                ({"documents": [other]}, document, "this job is for “B”, and you had the document “A” open."),
                ({"collection_id": there}, document, "this job is for the collection “There”, and you had the document “A” open."),
                ({"collection_id": here}, document, "this job is for the collection “Here”, and you had the document “A” open."),
                ({"library": True}, document, "this job is for the whole library, and you had the document “A” open."),
                ({"documents": [self.document, other]}, document, "this job is for 2 documents, and you had the document “A” open.")):
            with self.subTest(wanted=wanted):
                _, line, said = prepare(wanted, on)
                self.assertEqual((line[0], said), (f"Not what is on screen: {words}",) * 2)
        for wanted, on in (({"documents": [self.document]}, reading), ({"documents": [self.document]}, document), ({"library": True}, None)):
            with self.subTest(wanted=wanted):
                self.assertIsNone(prepare(wanted, on)[2])
        # Nothing that is known: no job.
        for on in (None, screen(view="collections", mode="list"), {**screen(view="collections", mode="detail"), "status": "loading"},
                   screen(view="collections", mode="detail", collection_id=str(uuid4()))):
            with self.subTest(on=on):
                self.assertIn("No collection or document was on screen", prepare({"on_screen": True}, on)[1])
        self.assertIn("nothing else", prepare({"on_screen": True, "library": True}, reading)[1])

    def test_a_proposal_to_start_says_that_the_overview_comes_first(self):
        number = self.ready({"documents": [self.document]})
        [result] = self.answer([("propose_job_action", {"job": str(number), "action": "start"})])
        self.assertTrue(json.loads(result["content"])["job_proposal"]["look_first"])
        self.assertEqual(self.jobs.read(number)["state"], "waiting_for_start")

    def test_without_a_question_nothing_is_prepared(self):
        with self.assertRaisesRegex(AppError, "not available"):
            from earth_explorer.tools import prepare_analysis_job
            asyncio.run(prepare_analysis_job(self.box, {}, lambda event: None, None, None))
        question = Question("Gateway", None, "x")
        question.asked_for(["list_jobs"])
        self.assertFalse(question.background)


if __name__ == "__main__":
    unittest.main()
