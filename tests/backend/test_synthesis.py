"""Jobs that make one new table or document from many: the steps that need others, documents that can't be read and what
the user decides, the table of gathered values, and the summary with its checked sentences (analysis_steps.py,
analysis_outputs.py, gather_metrics.py, summarize.py). The model is made up: it answers from the text it gets."""

import json
import re
import sqlite3
from unittest import mock
from uuid import uuid4

import httpx

from earth_explorer import analysis_operations, analysis_outputs, analysis_results, analysis_steps, document_index, gather_metrics, job_sessions, summarize
from earth_explorer.analysis_operations import Unit
from earth_explorer.settings import AppError
from earth_explorer.store import database
from test_analysis_jobs import until
from test_classify_extract import COLUMNS, StayTest


def noted(messages):
    """A note for each line with "Fact", as it is."""
    text = messages[1]["content"].split("The part to read:")[-1]
    return {"notes": [{"text": words, "at": [name], "quote": words} for name, words in re.findall(r"^(e\d+): (Fact .*)$", text, re.MULTILINE)]}


def note_names(messages):
    return re.findall(r"^(n\d+) \[([\d, ]+)\]: (.*)$", messages[1]["content"], re.MULTILINE)


def combined(messages):
    """The first note of each document as a point."""
    first = {}
    for name, documents, text in note_names(messages):
        first.setdefault(documents, (name, text))
    return {"points": [{"text": text, "from": [name]} for name, text in first.values()]}


def drafted(messages):
    return {"title": "About facts", "sections": [{"heading": "Facts", "sentences": [
        {"text": text, "from": [name]} for name, _, text in note_names(messages)]}]}


def checked(messages):
    passages = dict(map(reversed, re.findall(r"^(p\d+): (.*)$", messages[1]["content"], re.MULTILINE)))
    return {"checks": [{"sentence": name, "verdict": "contradicted" if "wrong" in text else "supported", "why": "It says otherwise.",
                        "passages": [passages.get(text, given.split(",")[0])]}
                       for name, given, text in re.findall(r"^(s\d+) \[(.*?)\]: (.*)$", messages[1]["content"], re.MULTILINE)]}


class SynthesisTest(StayTest):
    def setUp(self):
        super().setUp()
        for each in (gather_metrics, summarize):
            analysis_operations.install(each.OPERATION)
        self.parts = {"You take notes": noted, "You put notes": combined, "You write a summary": drafted, "You check sentences": checked,
                      "You collect rows": self.rows_of}
        self.failing = set()
        self.said = [self.answer]

    def answer(self, messages):
        system = messages[0]["content"]
        return next(reply for start, reply in self.parts.items() if system.startswith(start))(messages)

    def break_for(self, *names):
        """The server has an error for these documents."""
        self.failing = set(names)
        whole, test = self.server.__class__.__call__, self

        async def answer(server, request):
            if any(f"The document: {name}\n" in json.loads(request.content)["messages"][1]["content"] for name in test.failing):
                return httpx.Response(500, json={})
            return await whole(server, request)

        patch = mock.patch.object(self.server.__class__, "__call__", answer)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def rows_of(messages):
        found = []
        for name, subject, metric, value in re.findall(r"^(e\d+): (\S+) has (\w+) (.+?)\.?$", messages[1]["content"], re.MULTILINE):
            found.append({"Subject": {"at": name, "quote": subject}, "Metric": {"at": name, "quote": metric}, "Value": {"at": name, "quote": value}})
        return {"rows": found}

    @staticmethod
    def table_rows(messages):
        """The first row of the table of a document."""
        handle = next(line.split(" ")[0] for line in messages[1]["content"].split("\n") if " table" in line)
        return {"rows": [{"Model": f"{handle}:r2c1", "Score": f"{handle}:r2c2"}]}

    def summary(self, count, state="done", **options):
        papers = [self.paper(f"Paper {number:02}", f"Fact {number}00 is in it.") for number in range(1, count + 1)]
        return self.do("summarize", papers, state, **options), papers

    def output(self, number):
        with self.catalogue.reading() as db:
            return analysis_outputs.latest(db, number)

    def written(self, number):
        with self.catalogue.reading() as db:
            return analysis_outputs.written(db, number)["statements"]

    def text_of(self, output):
        asset, version = self.assets.resolve(output["reference"], "unstructured")
        return [element.text for element in document_index.build(self.assets.document_path(asset, version)).elements if element.text]

    def offer(self, number, name):
        job = self.jobs.read(number)
        return job["retry"] if name == "retry" else job["progress"]["gap"]


class MigrationTest(SynthesisTest):
    def test_migration_23_keeps_the_documents_and_their_steps(self):
        self.before()
        number = self.do("extract", [self.paper("Alpha", "x"), self.paper("Beta", "y")], columns=COLUMNS)
        items = self.rows("SELECT job_no, ordinal, position, coverage FROM document_analysis_items ORDER BY ordinal")
        units = self.rows("SELECT * FROM analysis_units ORDER BY ordinal, position")
        self.assertEqual((len(items), {item[0] for item in items}), (2, {number}))
        file, known = self.catalogue.path, database.migrations()
        self.jobs.close()
        self.catalogue.close()
        # The table as migration 20 made it, with these rows.
        db = sqlite3.connect(file)
        db.executescript("""
            PRAGMA foreign_keys = OFF; PRAGMA legacy_alter_table = ON;
            DROP TABLE analysis_statement_sources; DROP TABLE analysis_statements; DROP TABLE analysis_outputs; DROP TABLE analysis_gaps;
            DROP TABLE analysis_step_inputs; DROP TABLE document_edit_changes; DROP TABLE document_edits;
            CREATE TABLE before_23 (job_no INTEGER NOT NULL, ordinal INTEGER NOT NULL, position INTEGER NOT NULL, coverage TEXT,
              PRIMARY KEY (job_no, ordinal), FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal),
              FOREIGN KEY (job_no, position) REFERENCES analysis_sources (job_no, position)) STRICT;
            INSERT INTO before_23 SELECT job_no, ordinal, position, coverage FROM document_analysis_items;
            DROP TABLE document_analysis_items;
            ALTER TABLE before_23 RENAME TO document_analysis_items;
            DELETE FROM schema_migrations WHERE number >= 23;""")
        db.close()
        with mock.patch.object(database, "migrations", lambda: known[:23]):
            database.Catalogue(file).close()
        db = sqlite3.connect(file)
        self.addCleanup(db.close)
        self.rows = lambda query: db.execute(query).fetchall()
        self.assertEqual(self.rows("SELECT job_no, ordinal, position, coverage FROM document_analysis_items ORDER BY ordinal"), items)
        self.assertEqual(self.rows("SELECT * FROM analysis_units ORDER BY ordinal, position"), units)
        self.assertEqual(self.rows("SELECT DISTINCT part, label FROM document_analysis_items"), [("read", None)])
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])


class StepsTest(SynthesisTest):
    def test_the_plan_of_the_steps(self):
        def plan(count, windows=5):
            most = max(1, min(summarize.MOST_NOTES, summarize.MOST_POINTS // windows))
            readers = [(ordinal, [Unit(f"read:{part}", "read", "", {"most": most}) for part in range(windows)]) for ordinal in range(1, count + 1)]
            found = summarize.steps(readers, count + 1, {})
            # Each item goes to exactly one step, and the last one needs all.
            used = [each for step in found for each in step.inputs]
            self.assertEqual(sorted(used), list(range(1, count + len(found))))
            self.assertEqual([step.part for step in found], ["combine"] * (len(found) - 1) + ["write"])
            return [len(step.inputs) for step in found]

        for count, sizes in ((1, [1]), (8, [8]), (9, [8, 2]), (27, [8, 8, 8, 3, 4]), (65, [8] * 8 + [8, 2])):
            if count == 65:
                self.assertEqual(len(plan(count)), 8 + 1 + 1)
            else:
                self.assertEqual(plan(count), sizes, count)
        # Long documents: fewer of them fit in one step.
        self.assertGreater(len(plan(8, 100)), 4)

    def test_one_document_and_nine(self):
        for count, requests in ((1, 3), (9, 9 + 1 + 2)):
            self.asked = []
            number, _ = self.summary(count)
            self.assertEqual(len(self.asked), requests, count)
            output = self.output(number)
            self.assertEqual((output["outcome"], output["notes"]["used"], output["title"]), ("published", count, "About facts"))
        progress = self.jobs.read(number)["progress"]
        self.assertEqual(progress["documents"], {"done": 9, "total": 9, "skipped": 0})
        self.assertEqual((progress["done"], progress["total"], progress["makes"], progress["gap"]), (9 + 1 + 6, 9 + 1 + 6, True, None))
        lines = " ".join(self.jobs.read(number)["overview"]["lines"])
        self.assertIn("1 step to combine what they say", lines)
        self.assertIn("nothing is written until you decide", lines)

    def test_a_document_that_fails_waits_for_a_decision(self):
        self.break_for("Paper 03")
        number, papers = self.summary(9, "done_with_errors")
        self.assertEqual(self.jobs.read(number)["counts"], {"done": 8, "failed": 1, "needs_review": 2})
        self.assertIsNone(self.output(number))
        self.assertEqual(self.rows("SELECT count(*) FROM assets WHERE origin_type = 'analysis'"), [(0,)])
        gap, retry = self.offer(number, "gap"), self.offer(number, "retry")
        # The combining step, the draft and four checks, each at most four times; Retry also reads the document.
        self.assertEqual(gap, {"documents": 1, "calls": 24, "run_revision": 1})
        self.assertEqual(retry, {"documents": 1, "calls": 28, "run_revision": 1})
        with self.assertRaisesRegex(AppError, "up to 24 requests"):
            self.analysis.write_without(number, {"calls": 3, "run_revision": 1})
        self.analysis.write_without(number, gap)
        self.assertEqual(self.jobs.wait(number), "done_with_errors")
        first = self.output(number)
        self.assertEqual((first["outcome"], first["version"], first["notes"]["used"], first["notes"]["failed"]), ("published_with_gaps", 1, 8, 1))
        text = self.text_of(first)
        self.assertIn("Could not be read", text)
        self.assertTrue(any(line.startswith("Paper 03, ") for line in text))
        self.assertEqual(self.rows("SELECT ordinal, run_revision, withdrawn FROM analysis_gaps"), [(3, 2, None)])
        with self.assertRaises(AppError):  # A second click.
            self.analysis.write_without(number, gap)

        # It fails once more: nothing is written again.
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done_with_errors")
        self.assertEqual(self.output(number), first)
        self.assertIsNone(self.offer(number, "gap"))

        # Then it can be read: its group and the text are made again, as one new version, and nothing else.
        self.failing, self.asked = set(), []
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done")
        second = self.output(number)
        self.assertEqual((second["outcome"], second["id"], second["version"], second["notes"]["used"]), ("published", first["id"], 2, 9))
        self.assertEqual(len(self.asked), 1 + 1 + 1 + 1)
        self.assertNotIn("Could not be read", self.text_of(second))
        # What the first version says can still be traced.
        self.assertEqual(self.rows("SELECT count(*) FROM analysis_statements"), [(8 + 9,)])
        self.assertIsNone(self.offer(number, "retry"))

    def test_the_document_of_the_user_is_never_replaced(self):
        self.break_for("Paper 02")
        number, _ = self.summary(2, "done_with_errors")
        self.analysis.write_without(number, self.offer(number, "gap"))
        self.jobs.wait(number)
        first = self.output(number)
        self.assets.move_to_trash(first["id"], 1)
        self.failing = set()
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertNotEqual(self.output(number)["id"], first["id"])

    def test_a_step_that_fails_can_only_be_retried(self):
        self.parts["You write a summary"] = lambda messages: {"nothing": 1}
        number, _ = self.summary(2, "done_with_errors")
        self.assertIsNone(self.offer(number, "gap"))
        self.assertEqual(self.offer(number, "retry"), {"documents": 0, "steps": 1, "calls": 20, "run_revision": 1})
        self.assertEqual(self.jobs.read(number)["progress"]["failed"], 6)
        self.parts["You write a summary"] = drafted
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.output(number)["version"], 1)

    def test_nothing_could_be_read(self):
        self.break_for("Paper 01")
        number, _ = self.summary(1, "failed")
        self.assertIsNone(self.offer(number, "gap"))
        self.assertEqual(self.offer(number, "retry")["documents"], 1)

    def test_stop_and_a_restart_write_once(self):
        self.server.hold_from = 3
        self.server.open.clear()
        papers = [self.paper(f"Paper {number:02}", f"Fact {number}00 is in it.") for number in range(1, 10)]
        number = self.begin({"documents": papers}, operation="summarize", options={})
        until(lambda: len(self.server.requests) >= 3)
        self.jobs.stop(number)
        self.server.open.set()
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.output(number)["version"], 1)
        # The app stops after the version was saved, and before the job knew.
        self.jobs.close()
        writer = self.output(number)["ordinal"]
        self.catalogue.write(lambda db: [db.execute(query, values) for query, values in (
            ("DELETE FROM analysis_statement_sources", ()), ("DELETE FROM analysis_statements", ()), ("DELETE FROM analysis_outputs", ()),
            ("UPDATE job_items SET state = 'running' WHERE job_no = ? AND ordinal = ?", (number, writer)),
            ("UPDATE jobs SET state = 'running', ended = NULL WHERE job_no = ?", (number,)))])
        asked = len(self.asked)
        self.open()
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual((self.output(number)["version"], len(self.asked)), (1, asked))
        self.assertEqual(len(self.written(number)), 9)
        self.assertEqual(self.rows("SELECT count(*) FROM assets WHERE origin_type = 'analysis'"), [(1,)])

    def test_a_stopped_job_whose_step_can_not_run_ends(self):
        self.break_for("Paper 01")
        number, _ = self.summary(2, "done_with_errors")
        self.catalogue.write(lambda db: (db.execute("UPDATE jobs SET state = 'stopped' WHERE job_no = ?", (number,)),
                                         db.execute("UPDATE job_items SET state = 'stopped' WHERE job_no = ? AND state = 'needs_review'", (number,))))
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done_with_errors")
        self.assertEqual(self.jobs.read(number)["counts"]["needs_review"], 1)

    def test_a_source_in_the_trash_is_not_cited(self):
        self.parts["You write a summary"] = lambda messages: {"nothing": 1}
        number, papers = self.summary(2, "done_with_errors")
        self.parts["You write a summary"] = drafted
        self.assets.move_to_trash(papers[0], 1)
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done_with_errors")
        [item] = self.jobs.items_page(number, "failed", None, None)["items"]
        self.assertEqual((item["ordinal"], item["code"]), (1, "in_trash"))
        self.assertIsNone(self.output(number))

    def collected(self, count):
        """A summary of a collection, whose first paper leaves it while the model writes the text."""
        papers = [self.paper(f"Paper {number:02}", f"Fact {number}00 is in it.") for number in range(1, count + 1)]
        collection = self.collection(*papers)

        def draft(messages):
            self.collections.remove(collection, papers[:1])
            return drafted(messages)

        self.parts["You write a summary"] = draft
        number = self.begin({"collection_id": collection}, operation="summarize", options={})
        self.assertEqual(self.jobs.wait(number, seconds=30), "done_with_errors")
        self.parts["You write a summary"] = drafted
        return number, papers, collection

    def test_a_document_that_leaves_the_collection_is_not_in_the_summary(self):
        number, _, _ = self.collected(9)
        # The text is not checked and not saved: the user decides about what is missing.
        self.assertFalse(any(messages[0]["content"].startswith("You check") for messages in self.asked))
        self.assertIsNone(self.output(number))
        [item] = self.jobs.items_page(number, "failed", None, None)["items"]
        self.assertEqual((item["ordinal"], item["code"]), (1, "left_collection"))
        gap = self.offer(number, "gap")
        self.assertEqual(gap["documents"], 1)
        self.asked = []
        self.analysis.write_without(number, gap)
        self.jobs.wait(number)
        output = self.output(number)
        self.assertEqual((output["outcome"], output["notes"]["used"]), ("published_with_gaps", 8))
        # Also what was combined of it before is made again without it.
        self.assertNotIn("Fact 100", json.dumps(self.asked))
        self.assertNotIn("Fact 100", " ".join(self.text_of(output)))

    def test_a_document_that_comes_back_is_not_read_again(self):
        number, papers, collection = self.collected(2)
        self.collections.add(collection, papers[:1])
        self.asked = []
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.output(number)["notes"]["used"], 2)
        self.assertFalse(any(messages[0]["content"].startswith("You take notes") for messages in self.asked))

    def test_a_document_that_leaves_at_the_last_moment_is_not_in_what_is_saved(self):
        papers = [self.paper("Alpha", "Fact 7 is good."), self.paper("Beta", "Fact 8 is good.")]
        collection, reserve = self.collection(*papers), self.assets.reserve

        def late(*args):  # After the last look, and before the transaction that saves.
            self.collections.remove(collection, papers[:1])
            return reserve(*args)

        with mock.patch.object(self.assets, "reserve", late):
            number = self.begin({"collection_id": collection}, operation="summarize", options={})
            self.assertEqual(self.jobs.wait(number, seconds=30), "done_with_errors")
        self.assertIsNone(self.output(number))
        self.assertEqual(self.rows("SELECT count(*) FROM assets WHERE origin_type = 'analysis'"), [(0,)])

    def test_removal_after_reservation_returns_the_call_without_sending_text(self):
        papers = [self.paper("Alpha", "Fact 7 is good."), self.paper("Beta", "Fact 8 is good.")]
        collection, note = self.collection(*papers), self.analysis.caller.note

        async def late(jobs, step, kind, **entry):
            await note(jobs, step, kind, **entry)
            if kind == "request" and step.ordinal == 3:
                self.collections.remove(collection, papers[:1])

        with mock.patch.object(self.analysis.caller, "note", late):
            job = self.begin({"collection_id": collection}, operation="summarize")
            self.assertEqual(self.jobs.wait(job), "done_with_errors")
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(self.rows("SELECT calls FROM analysis_runs WHERE job_no = ?", job), [(2,)])
        self.assertEqual(self.offer(job, "gap")["documents"], 1)

    def test_removal_before_publication_preserves_the_previous_live_summary(self):
        papers = [self.paper("Alpha", "Fact 7 is good."), self.paper("Beta", "Fact 8 is good.")]
        collection, publish = self.collection(*papers), self.assets.publish
        self.break_for("Beta")
        job = self.begin({"collection_id": collection}, operation="summarize")
        self.assertEqual(self.jobs.wait(job), "done_with_errors")
        self.analysis.write_without(job, self.offer(job, "gap"))
        self.jobs.wait(job)
        first = self.output(job)
        self.failing.clear()

        def late(operation):
            self.collections.remove(collection, papers[:1])
            publish(operation)

        with mock.patch.object(self.assets, "publish", late):
            self.jobs.retry(job, self.offer(job, "retry"))
            self.assertEqual(self.jobs.wait(job), "done_with_errors")
        self.assertEqual(self.output(job), first)
        self.assertEqual(self.rows("SELECT number, state FROM versions WHERE asset_id = ? ORDER BY number", first["id"]),
                         [(1, "live"), (2, "quarantined")])
        self.assertEqual(self.offer(job, "gap")["documents"], 1)

    def test_recovery_of_a_staged_summary_rechecks_its_sources(self):
        papers = [self.paper("Alpha", "Fact 7 is good."), self.paper("Beta", "Fact 8 is good.")]
        collection = self.collection(*papers)
        with mock.patch.object(self.assets, "publish", side_effect=AppError("Interrupted before publication.")):
            job = self.begin({"collection_id": collection}, operation="summarize")
            self.jobs.wait(job)
        self.assertEqual(self.rows("SELECT count(*) FROM versions WHERE state = 'pending'"), [(1,)])
        self.collections.remove(collection, papers[:1])
        self.assets.recover()
        self.assertEqual(self.rows("SELECT versions.state FROM versions JOIN assets USING (asset_id) WHERE origin_type = 'analysis'"), [("quarantined",)])
        self.assertIsNone(self.output(job))

    def test_a_table_is_made_without_a_document_that_left(self):
        self.table_after_removal("reserve")

    def test_a_table_is_rebuilt_if_a_document_left_after_staging(self):
        self.table_after_removal("publish")

    def table_after_removal(self, boundary):
        papers = [self.paper(name, "x", table=[["Model", "Score"], [name, "96.2"]]) for name in ("Alpha", "Beta")]
        self.parts["You collect rows"] = self.table_rows
        collection, save = self.collection(*papers), getattr(self.assets, boundary)

        def late(*args):
            if papers[1:]:
                self.collections.remove(collection, [papers.pop(0)])
            return save(*args)

        with mock.patch.object(self.assets, boundary, late):
            number = self.begin({"collection_id": collection}, operation="extract", options={"columns": COLUMNS})
            self.assertEqual(self.jobs.wait(number, seconds=30), "done", self.jobs.items_page(number)["items"])
        _, rows = self.table({"table": self.made(number)["table"]})
        self.assertEqual([row[0] for row in rows], ["Beta"])
        self.assertEqual([(item["state"], item["code"]) for item in self.jobs.items_page(number)["items"]][:2], [("skipped", "left_collection"), ("done", None)])


class SummaryTest(SynthesisTest):
    def test_every_sentence_leads_to_its_documents(self):
        papers = [self.paper("Alpha", "Fact 12.5 is measured.", "Fact two of it."), self.paper("Beta", "Fact 13.5 is measured.")]
        before = self.unchanged()
        number = self.do("summarize", papers, title="Two papers", instruction="What was measured?")
        output = self.output(number)
        self.assertEqual((output["title"], output["kind"], output["notes"]["statements"]), ("Two papers", "document", 3))
        self.assertIn("What was measured?", self.asked[0][0]["content"])
        text = self.text_of(output)
        self.assertIn("Fact 12.5 is measured. [1] Fact two of it. [1] Fact 13.5 is measured. [2]", text)
        self.assertTrue(any(line.startswith(f"[2] Beta, {papers[1][:8]}_v1, page 1") for line in text))
        for statement in self.written(number):
            for place in statement["evidence"]:
                opened = analysis_results.open_evidence(mock.Mock(assets=self.assets, library=self.analysis.library), number, place["id"])
                self.assertEqual(opened["excerpt"], statement["text"])
        # Where each sentence is in the document that was saved.
        asset, version = self.assets.resolve(output["reference"], "unstructured")
        index = document_index.build(self.assets.document_path(asset, version))
        places = [json.loads(row[0])["spans"][0] for row in self.rows("SELECT place FROM analysis_statements ORDER BY position")]
        self.assertEqual([index.by_path[path].text[start:end] for path, start, end in places],
                         ["Fact 12.5 is measured. [1]", "Fact two of it. [1]", "Fact 13.5 is measured. [2]"])
        self.assertEqual([row for row in self.rows("SELECT asset_id, number FROM versions ORDER BY 1, 2") if row in before[0]], before[0])
        self.assertEqual(self.unchanged()[1:], before[1:])
        # It is a document as others, without an original, and a later job on the library leaves it out.
        self.assertEqual((asset["origin"], version.get("path"), version.get("url")), ({"type": "analysis"}, None, None))
        again = self.ready({"library": True}, operation="summarize", options={})
        self.assertIn(("skipped", "It was written by a job, from other documents. Name it to read it."),
                      [(item["state"], item["reason"]) for item in self.jobs.items_page(again)["items"]])

    def test_what_the_documents_do_not_say_is_left_out(self):
        def draft(messages):
            return {"title": "T", "sections": [{"heading": "One", "sentences": [
                {"text": "Fact 7 is good.", "from": ["n1"]}, {"text": "Fact 7 is wrong.", "from": ["n1"]},
                {"text": "Fact 8 is new.", "from": ["n1"]}, {"text": "Nothing says it.", "from": ["n99"]}, {"text": "No notes."}]}]}
        self.parts["You write a summary"] = draft
        number = self.do("summarize", [self.paper("Alpha", "Fact 7 is good.")])
        asked = [messages for messages in self.asked if messages[0]["content"].startswith("You write a summary")]
        self.assertEqual(len(asked), 2)
        for reason in ("the number 8 is not in what the documents say", "there is no note n99", "name its notes"):
            self.assertIn(reason, asked[1][-1]["content"])
        self.assertEqual([(each["text"], each["verdict"], each["reason"]) for each in self.written(number)], [
            ("Fact 7 is good.", "supported", None), ("Fact 7 is wrong.", "contradicted", "It says otherwise."),
            ("Fact 8 is new.", "insufficient", "The number 8 is not in the documents there.")])
        self.assertNotIn("wrong", " ".join(self.text_of(self.output(number))[:5]).replace("still be wrong", ""))
        self.assertEqual(self.output(number)["notes"]["left_out"], 2)

    def test_nothing_that_holds_makes_no_document(self):
        self.parts["You check sentences"] = lambda messages: {"checks": [{"sentence": "s1", "verdict": "insufficient"}]}
        number = self.do("summarize", [self.paper("Alpha", "Fact 7 is good.")])
        self.assertEqual((self.output(number)["outcome"], self.output(number)["notes"]["left_out"]), ("no_results", 1))
        number = self.do("summarize", [self.paper("Beta", "It says nothing.")])
        self.assertEqual(self.output(number)["outcome"], "no_results")
        self.assertEqual(self.changes(number)[0]["state"], "none_found")

    def test_notes_with_other_numbers_or_words_are_asked_for_again(self):
        self.parts["You take notes"] = lambda messages: {"notes": [
            {"text": "It has 9.", "at": ["e2"], "quote": "Fact 7 is good."}, {"text": "It is.", "at": ["e2"], "quote": "Not there."},
            {"text": "Fact 7 is good.", "at": ["e2"], "quote": "Fact 7 is good."}]}
        number = self.do("summarize", [self.paper("Alpha", "Fact 7 is good.")])
        self.assertIn("the number 9 is not in the words", self.asked[1][-1]["content"])
        self.assertEqual([change["after"] for change in self.changes(number)], ["Fact 7 is good."])
        with self.assertRaises(AppError):  # A note is no row to leave out.
            analysis_results.decide(self.catalogue, number, "reject", {
                "action_id": str(uuid4()), "revision": self.revision(number), "changes": [self.changes(number)[0]["id"]]})

    def test_a_note_about_a_row_of_a_table(self):
        table = [["Model", "Score"], ["AlphaNet", "96.2"], ["BetaNet", "88.1"]]

        def rows(messages):
            handle = re.search(r"^(e\d+) table", messages[1]["content"], re.MULTILINE)[1]
            return {"notes": [{"text": "AlphaNet has a score of 96.2.", "at": [f"{handle}:r2"]}, {"text": "BetaNet has 96.2.", "at": f"{handle}:r3"},
                              {"text": "Nothing.", "at": f"{handle}:r9"}]}
        self.parts["You take notes"] = rows
        number = self.do("summarize", [self.paper("Alpha", "x", table=table)])
        self.assertIn("note 2: the number 96.2 is not in the words that it quotes. note 3:", self.asked[1][-1]["content"])
        self.assertIn("p1: Model: AlphaNet | Score: 96.2", self.asked[-1][1]["content"])
        [statement] = self.written(number)
        self.assertEqual([place["excerpt"] for place in statement["evidence"]], ["AlphaNet", "96.2"])

    def test_the_check_chooses_the_sources(self):
        # The writer names both documents; only one says it. A number that is only in the other one is not kept.
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "Fact 7 is good.", "from": ["n1", "n2"]}, {"text": "It is 9.", "from": ["n1", "n2"]}]}]}
        self.parts["You check sentences"] = lambda messages: {"checks": [
            {"sentence": name, "verdict": "supported", "passages": ["p1"]} for name in ("s1", "s2")]}
        number = self.do("summarize", [self.paper("Alpha", "Fact 7 is good."), self.paper("Beta", "Fact 9 is good.")])
        self.assertIn("s2: the number 9 is not in the passages that you name", self.asked[-1][-1]["content"])
        first, second = self.written(number)
        self.assertEqual([place["title"] for place in first["evidence"]], ["Alpha"])
        self.assertEqual((second["verdict"], second["reason"]), ("insufficient", "The number 9 is not in what supports it."))
        self.assertEqual(self.output(number)["notes"]["used"], 1)

    def test_the_check_sees_the_text_around_a_quote(self):
        self.parts["You take notes"] = lambda messages: {"notes": [{"text": "Fact 7 is good.", "at": ["e2"], "quote": "Fact 7 is good."}]}
        number = self.do("summarize", [self.paper("Alpha", "word " * 200 + "It is old. Fact 7 is good. It is new. " + "word " * 200)])
        shown = re.search(r"^p1: (.*)$", self.asked[-1][1]["content"], re.MULTILINE)[1]
        self.assertIn("It is old. Fact 7 is good. It is new.", shown)
        self.assertLessEqual(len(shown), summarize.AROUND)
        self.assertEqual([place["excerpt"] for place in self.written(number)[0]["evidence"]], ["Fact 7 is good."])

    def test_the_check_sees_what_else_a_document_says(self):
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "Fact two is good.", "from": ["n1"]}]}]}
        number = self.do("summarize", [self.paper("Alpha", "Fact one is good.", "Fact two is good.")])
        self.assertEqual([place["excerpt"] for place in self.written(number)[0]["evidence"]], ["Fact two is good."])

    def test_no_document_is_lost_while_combining(self):
        self.parts["You put notes"] = lambda messages: {"points": [{"text": "Only one.", "from": ["n1"]}]}
        number, _ = self.summary(9)
        asked = [messages for messages in self.asked if messages[0]["content"].startswith("You put notes")]
        self.assertIn("no point is from document 2, 3, 4, 5, 6, 7, 8", asked[1][-1]["content"])
        self.assertEqual(self.output(number)["notes"]["used"], 9)

    def test_a_summary_of_the_results_of_another_job(self):
        table = [["Model", "Score", "Pages"], ["AlphaNet", "96.2", "1,200"], ["BetaNet", "88.1", "7"]]
        paper, empty = self.paper("Alpha", "x", table=table), self.paper("Beta", "Nothing here.")

        def rows(messages):
            handle = next((line.split(" ")[0] for line in messages[1]["content"].split("\n") if " table" in line), None)
            return {"rows": [{"Model": f"{handle}:r{row}c1", "Score": f"{handle}:r{row}c2"} for row in (2, 3)] if handle else []}

        self.parts["You collect rows"] = rows
        first = self.do("extract", [paper, empty], columns=COLUMNS)
        change = {"action_id": str(uuid4()), "revision": self.revision(first), "changes": [self.changes(first)[1]["id"]]}
        analysis_results.decide(self.catalogue, first, "reject", change)
        self.asked = []
        number = self.begin({"results": {"job": first}}, operation="summarize", options={})
        self.assertEqual(self.jobs.wait(number), "done", self.jobs.items_page(number)["items"])
        # The document is not read again, and what was left out is not used.
        self.assertEqual(len(self.asked), 2)
        [statement] = self.written(number)
        self.assertEqual((statement["text"], [place["excerpt"] for place in statement["evidence"]]), ("Model: AlphaNet; Score: 96.2", ["AlphaNet", "96.2"]))
        self.assertIn("p1: Model: AlphaNet; Score: 96.2", self.asked[1][1]["content"])
        self.assertEqual(self.output(number)["notes"], {"used": 1, "none": 0, "failed": 0, "excluded": 0, "statements": 1, "left_out": 0})
        value = json.loads(self.rows("SELECT value FROM analysis_findings WHERE job_no = ?", number)[0][0])
        self.assertEqual(value["result"], self.changes(first)[0]["id"])
        # Another decision, and the job that waits for Start can't use the old results any more.
        waiting = self.ready({"results": {"job": first}}, operation="summarize", options={})
        analysis_results.decide(self.catalogue, first, "reopen", {**change, "action_id": str(uuid4()), "revision": self.revision(first)})
        with self.assertRaisesRegex(AppError, "changed"):
            self.jobs.start(waiting, self.jobs.read(waiting)["revision"])
        for scope, reason in (({"results": {"job": number}}, "no labels or rows"), ({"results": {"job": first, "revision": 1}}, "changed"),
                              ({"results": 5}, "is an object")):
            with self.subTest(scope=scope), self.assertRaisesRegex(AppError, reason):
                self.prepare(scope, operation="summarize", options={})
        with self.assertRaisesRegex(AppError, "has no results"):
            self.prepare({"results": {"job": first}}, operation="gather_metrics", options={"subject": "AlphaNet"})

    def test_a_result_that_is_left_out_while_the_summary_is_written(self):
        papers = [self.paper(name, "x", table=[["Model", "Score"], [f"{name}Net", "96.2"]]) for name in ("Alpha", "Beta")]
        self.parts["You collect rows"] = self.table_rows
        first = self.do("extract", papers, columns=COLUMNS)
        [row] = [change["id"] for change in self.changes(first) if "AlphaNet" in json.dumps(change)]

        def draft(messages):
            analysis_results.decide(self.catalogue, first, "reject", {"action_id": str(uuid4()), "revision": self.revision(first), "changes": [row]})
            self.parts["You write a summary"] = drafted
            return drafted(messages)

        self.parts["You write a summary"] = draft
        number = self.begin({"results": {"job": first}}, operation="summarize", options={})
        self.assertEqual(self.jobs.wait(number, seconds=30), "done_with_errors")
        self.assertIsNone(self.output(number))
        [item] = self.jobs.items_page(number, "failed", None, None)["items"]
        self.assertEqual((item["ordinal"], item["code"]), (1, "withdrawn"))
        self.analysis.write_without(number, self.offer(number, "gap"))
        self.jobs.wait(number)
        text = " ".join(self.text_of(self.output(number)))
        self.assertIn("BetaNet", text)
        self.assertNotIn("AlphaNet", text)

    def test_rejection_after_staging_prevents_publication(self):
        papers = [self.paper(name, "x", table=[["Model", "Score"], [f"{name}Net", "96.2"]]) for name in ("Alpha", "Beta")]
        self.parts["You collect rows"] = self.table_rows
        first = self.do("extract", papers, columns=COLUMNS)
        row = self.changes(first)[0]["id"]
        publish = self.assets.publish

        def late(operation):
            analysis_results.decide(self.catalogue, first, "reject", {"action_id": str(uuid4()), "revision": self.revision(first), "changes": [row]})
            publish(operation)

        with mock.patch.object(self.assets, "publish", late):
            job = self.begin({"results": {"job": first}}, operation="summarize")
            self.assertEqual(self.jobs.wait(job), "done_with_errors")
        self.assertIsNone(self.output(job))
        self.assertEqual(self.offer(job, "gap")["documents"], 1)
        self.assertEqual(self.jobs.items_page(job, "failed")["items"][0]["code"], "withdrawn")

    def test_a_model_unit_cannot_supply_numbers_to_a_summary(self):
        self.parts["You collect rows"] = lambda messages: {"rows": [{"Reading": {"at": "e2", "quote": "10", "unit": "98.6 percent"}}]}
        first = self.do("extract", [self.paper("Alpha", "The reading is 10.")], columns=[{"name": "Reading", "type": "number", "unit": "m"}])
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "The reading was 98.6 percent.", "from": ["n1"]}, {"text": "The reading is 10.", "from": ["n1"]}]}]}
        job = self.begin({"results": {"job": first}}, operation="summarize")
        self.assertEqual(self.jobs.wait(job), "done")
        self.assertEqual([each["verdict"] for each in self.written(job)], ["insufficient", "supported"])
        [check] = [messages for messages in self.asked if messages[0]["content"].startswith("You check")]
        self.assertNotIn("98.6", json.dumps(check))
        self.assertNotIn("98.6", " ".join(self.text_of(self.output(job))))

    def test_a_document_can_be_called_by_its_title(self):
        for text, said, wrong in (("Study 13 needs 250 pages.", ["It needs 250 pages."], None), ("It needs 13 pages.", ["It needs 250 pages."], "13"),
                                  ("Study 14 needs 250 pages.", ["It needs 250 pages."], "14"), ("The well of study 13 is 13 m deep.", ["It is deep."], "13")):
            self.assertEqual(summarize.invented(text, said, ["Study 13 of reading tables"]), wrong, text)
        self.assertIsNone(summarize.invented("The 2021 survey found sand.", ["We found sand."], ["2021 survey of rivers"]))
        self.assertEqual(summarize.invented("It was found in 2021.", ["We found sand."], ["2021 survey of rivers"]), "2021")
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "Study 13 says that fact 7 is good.", "from": ["n1"]}]}]}
        number = self.do("summarize", [self.paper("Study 13 of facts", "Fact 7 is good.")])
        self.assertEqual([each["reason"] for each in self.written(number) if each["verdict"] != "supported"], [])

    def test_a_label_can_describe_a_date_in_the_passage(self):
        paper = self.paper("Bridge", "The bridge opened in 1907.")
        self.parts["You classify"] = lambda messages: {"labels": [
            {"name": "old", "why": "It opened before 1915.", "at": ["e2"], "quote": "The bridge opened in 1907."}]}
        first = self.do("classify", [paper], labels=[{"name": "old", "means": "Opened before 1915"}, {"name": "new", "means": "Opened later"}])
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "The old bridge opened in 1907.", "from": ["n1"]}, {"text": "The bridge opened in 1915.", "from": ["n1"]}]}]}
        job = self.begin({"results": {"job": first}}, operation="summarize")
        self.assertEqual(self.jobs.wait(job), "done")
        self.assertEqual([each["verdict"] for each in self.written(job)], ["supported", "insufficient"])
        text = " ".join(self.text_of(self.output(job)))
        self.assertIn("1907", text)
        self.assertNotIn("1915", text)

    def test_what_a_model_said_of_a_label_is_no_source(self):
        paper = self.paper("Alpha", "We present a new model.")
        self.parts["You classify"] = self.labelled
        first = self.do("classify", [paper], labels=[{"name": "model", "means": "Introduces a model"}, {"name": "other", "means": "Another"}])
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "The model scored 98.6 percent.", "from": ["n1"]}, {"text": "It presents a new model.", "from": ["n1"]}]}]}
        self.asked = []
        number = self.begin({"results": {"job": first}}, operation="summarize", options={})
        self.assertEqual(self.jobs.wait(number), "done", self.jobs.items_page(number)["items"])
        self.assertEqual([(each["text"], each["verdict"]) for each in self.written(number)],
                         [("The model scored 98.6 percent.", "insufficient"), ("It presents a new model.", "supported")])
        [check] = [messages[1]["content"] for messages in self.asked if messages[0]["content"].startswith("You check")]
        self.assertIn("p1: We present a new model.", check)
        self.assertNotIn("98.6", check)
        self.assertNotIn("98.6", " ".join(self.text_of(self.output(number))))

    def test_what_the_user_said_of_a_label_can_be_used(self):
        self.parts["You classify"] = self.labelled
        first = self.do("classify", [self.paper("Alpha", "We present a new model.")], labels=[
            {"name": "model", "means": "Introduces a model, after 1915"}, {"name": "other", "means": "A score above 98.6 percent"}])
        self.parts["You write a summary"] = lambda messages: {"title": "T", "sections": [{"heading": "One", "sentences": [
            {"text": "It introduces a model.", "from": ["n1"]}, {"text": "The model scored 98.6 percent.", "from": ["n1"]},
            {"text": "The model scored 1915 points.", "from": ["n1"]}]}]}
        self.asked = []
        number = self.begin({"results": {"job": first}}, operation="summarize", options={})
        self.assertEqual(self.jobs.wait(number), "done", self.jobs.items_page(number)["items"])
        self.assertEqual([each["verdict"] for each in self.written(number)], ["supported", "insufficient", "insufficient"])
        [check] = [messages[0]["content"] for messages in self.asked if messages[0]["content"].startswith("You check")]
        self.assertIn("- model: Introduces a model, after 1915", check)
        self.assertNotIn("98.6", check)

    @staticmethod
    def labelled(messages):
        handle = re.search(r"(e\d+)\W+We present", messages[1]["content"])[1]
        return {"labels": [{"name": "model", "why": "The model scored 98.6 percent.", "at": [handle], "quote": "We present a new model."}]}

    def test_the_sessions_and_the_list_of_the_steps(self):
        number, _ = self.summary(9)
        items = self.jobs.items_page(number, describe=self.analysis.describe_items)["items"]
        self.assertEqual([item["label"] for item in items[9:]], ["Combine documents 1 to 8", "Write the summary"])
        self.assertTrue(items[10]["written"])
        with self.catalogue.reading() as db:
            session = job_sessions.read(db, items[10]["session"])
        self.assertEqual((session["title"], session["asset"]), ("Write the summary", None))
        self.assertIn("request", [entry["type"] for entry in session["entries"]])


class GatherTest(SynthesisTest):
    def test_all_values_and_those_that_differ(self):
        papers = [self.paper("Alpha", "ExampleOCR has accuracy 96.2.", "OtherNet has accuracy 50."), self.paper("Beta", "Example-OCR has accuracy 93.1."),
                  self.paper("Delta", "ExampleOCR has accuracy <97.", "ExampleOCR has speed 35ms."), self.paper("Gamma", "OtherNet has accuracy 50.")]
        before = self.unchanged()
        number = self.do("gather_metrics", papers, subject="ExampleOCR")
        # Gamma doesn't name it, and is not read.
        self.assertEqual(len(self.asked), 3)
        lines = " ".join(self.jobs.read(number)["overview"]["lines"])
        self.assertIn("1 document not read: none of the names is in the text", lines)
        output = self.output(number)
        self.assertEqual((output["kind"], output["outcome"], output["notes"]),
                         ("table", "published", {"used": 3, "none": 0, "failed": 0, "excluded": 1, "rows": 5}))
        names, rows = self.table({"table": output["reference"]})
        self.assertEqual(names, ["Document", "Subject", "Metric", "Value", "Printed", "Unit", "Dataset", "Conditions", "Notes", "Page", "Document ID", "Result ID"])
        shown = [(row[0], row[1], row[3], row[4], row[8]) for row in rows]
        self.assertEqual(shown[0], ("Alpha", "ExampleOCR", 96.2, "96.2", "Also reported for the same: 93.1 (Beta), <97 (Delta)."))
        self.assertIn("Called “OtherNet” here", shown[1][4])
        self.assertEqual(shown[3][2:4], (None, "<97"))
        self.assertIn("Value: printed as <97.", shown[3][4])
        self.assertEqual(shown[4][2:], (35, "35ms", None))
        self.assertEqual(self.unchanged()[1:], before[1:])
        # A row can be left out of it.
        self.assertFalse(self.jobs.read(number)["progress"]["can_save"])
        self.assertEqual(self.jobs.read(number)["progress"]["results"]["tables"], [])
        self.decide(number, "reject", next(change["id"] for change in self.changes(number) if change["state"] == "found"))
        self.assertEqual((self.output(number)["id"], self.output(number)["version"], self.output(number)["notes"]["rows"]), (output["id"], 2, 4))

    def test_words_without_a_place_and_units(self):
        self.parts["You collect rows"] = lambda messages: {"rows": [
            {"Subject": "ExampleOCR", "Metric": "accuracy", "Value": {"at": "e2", "quote": "96.2"}, "Unit": "%", "Dataset": "Nowhere"}]}
        number = self.do("gather_metrics", [self.paper("Alpha", "ExampleOCR has accuracy 96.2 %.")], subject="ExampleOCR")
        self.assertIn("row 1, Dataset", self.asked[1][-1]["content"])
        self.assertNotIn("Unit", self.asked[1][-1]["content"].split("again:")[1])
        [row] = self.table({"table": self.output(number)["reference"]})[1]
        self.assertEqual(row[1:7], ["ExampleOCR", "accuracy", 96.2, "96.2", "%", None])
        for printed, unit in (("Accuracy (%)", "%"), ("62.2 %", "%"), ("ms", "ms"), ("<5 ms", "ms"), ("Time [s]", "s"), ("m/s", "m/s"), ("5", "5")):
            self.assertEqual(gather_metrics.unit_in(printed), unit)
        for printed, value, unit in (("an accuracy of 76.6 %", "76.6", "%"), ("needs 29 ms for a page", "29", "ms"), ("5 mol per kg", "5", "mol per kg"), ("%", "5", "%")):
            self.assertEqual(gather_metrics.unit_in(printed, value), unit)
        self.assertEqual(gather_metrics.alike("Example-OCR"), gather_metrics.alike("example ocr"))
        self.assertEqual([gather_metrics.without_unit(name) for name in ("Accuracy (%)", "Score (test)", "%")], ["Accuracy", "Score (test)", "%"])
        self.assertNotEqual(gather_metrics.alike("Net 1.5"), gather_metrics.alike("Net 15"))

    def test_a_unit_that_the_model_leaves_out(self):
        table = [["Model", "Score (%)", "Split (test)"], ["ExampleOCR", "96.2", "7"]]

        def rows(messages):
            handle = re.search(r"^(e\d+) table", messages[1]["content"], re.MULTILINE)[1]
            return {"rows": [{"Subject": f"{handle}:r2c1", "Metric": f"{handle}:r1c{column}", "Value": f"{handle}:r2c{column}"} for column in (2, 3)]}
        self.parts["You collect rows"] = rows
        number = self.do("gather_metrics", [self.paper("Alpha", "x", table=table)], subject="ExampleOCR")
        self.assertEqual([row[3:6] for row in self.table({"table": self.output(number)["reference"]})[1]], [[96.2, "96.2", "%"], [7, "7", None]])

    def test_a_metric_without_a_name_and_a_value_as_a_name(self):
        value = {"at": "e2", "quote": "needs 29 ms for a page", "value": 29}
        self.parts["You collect rows"] = lambda messages: {"rows": [
            {"Subject": "ExampleOCR", "Metric": "time", "Value": value, "Unit": "ms", "Dataset": {"at": "e2", "quote": "needs 29 ms"}}]}
        number = self.do("gather_metrics", [self.paper("Alpha", "ExampleOCR needs 29 ms for a page.")], subject="ExampleOCR")
        self.assertIn("row 1, Dataset: these words are the value itself.", self.asked[1][-1]["content"])
        [row] = self.table({"table": self.output(number)["reference"]})[1]
        self.assertEqual(row[1:8], ["ExampleOCR", "time", 29, "29", "ms", None, None])
        self.assertTrue(row[8].startswith("Metric: in the model's words."))

    def test_a_unit_in_the_header_of_a_table(self):
        table = [["Model", "Score (%)"], ["ExampleOCR", "96.2"]]

        def rows(messages):
            handle = re.search(r"^(e\d+) table", messages[1]["content"], re.MULTILINE)[1]
            return {"rows": [{"Subject": f"{handle}:r2c1", "Metric": {"at": [handle], "quote": "Score (%)"},
                              "Value": f"{handle}:r2c2", "Unit": "%"}]}
        self.parts["You collect rows"] = rows
        number = self.do("gather_metrics", [self.paper("Alpha", "x", table=table)], subject="ExampleOCR")
        self.assertEqual(len(self.asked), 1)
        [row] = self.table({"table": self.output(number)["reference"]})[1]
        self.assertEqual(row[1:6], ["ExampleOCR", "Score (%)", 96.2, "96.2", "%"])

    def test_names(self):
        name = gather_metrics.pattern_of(["ExampleOCR", "TableNet 2B"])
        for text in ("ExampleOCR", "the example-ocr model", "Example OCR 2B", "EXAMPLE_OCR", "TableNet-2B", "tablenet2b", "(ExampleOCR)"):
            self.assertTrue(name.search(text), text)
        for text in ("ExampleOCRs", "MyExampleOCR", "TableNet", "TableNet 2BC", "TableNet 12B"):
            self.assertFalse(name.search(text), text)

    def test_documents_without_the_name_when_asked(self):
        number = self.do("gather_metrics", [self.paper("Gamma", "OtherNet has accuracy 50.")], subject="ExampleOCR", everywhere=True)
        self.assertEqual(self.output(number)["notes"]["used"], 1)
        number = self.ready_or_done([self.paper("Kappa", "Nothing.")])
        self.assertEqual(self.jobs.read(number)["message"], "Nothing to do.")

    def ready_or_done(self, papers):
        number = self.prepare({"documents": papers}, operation="gather_metrics", options={"subject": "ExampleOCR"})
        self.assertEqual(self.jobs.wait(number), "done")
        return number

    def test_a_gap_and_then_one_new_version_of_the_table(self):
        self.break_for("Beta")
        papers = [self.paper(name, f"ExampleOCR has accuracy {value}.") for name, value in (("Alpha", "96.2"), ("Beta", "93.1"))]
        number = self.do("gather_metrics", papers, "done_with_errors", subject="ExampleOCR")
        self.assertIsNone(self.output(number))
        gap = self.offer(number, "gap")
        self.assertEqual(gap["calls"], 0)
        self.analysis.write_without(number, gap)
        self.jobs.wait(number)
        first = self.output(number)
        self.assertEqual(first["outcome"], "published_with_gaps")
        self.assertEqual(self.rows("SELECT ordinal, disposition FROM analysis_artifact_sources"), [(1, "used"), (2, "failed")])
        self.failing = set()
        self.jobs.retry(number, self.offer(number, "retry"))
        self.assertEqual(self.jobs.wait(number), "done")
        second = self.output(number)
        self.assertEqual((second["id"], second["version"], second["notes"]["rows"]), (first["id"], 2, 2))

    def test_no_value_makes_no_table(self):
        number = self.do("gather_metrics", [self.paper("Alpha", "ExampleOCR is there.")], subject="ExampleOCR")
        self.assertEqual(self.output(number)["outcome"], "no_results")

    def test_wrong_options(self):
        paper = self.paper("Alpha", "x")
        for options, reason in (({}, "Give the subject"), ({"subject": "x"}, "too short"), ({"subject": "ExampleOCR", "aliases": 7}, "a list of at most")):
            with self.subTest(options=options), self.assertRaisesRegex(AppError, reason):
                self.prepare({"documents": [paper]}, operation="gather_metrics", options=options)
        kind = gather_metrics.OPERATION.options["aliases"]
        self.assertEqual(kind.checked("aliases", "A one, B two,,A one"), ["A one", "B two"])


del StayTest
