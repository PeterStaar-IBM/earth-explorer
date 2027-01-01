"""What fits before Start (analysis_plan.py): the requests of a job measured in the scan, and its limits from then to Retry."""

import asyncio
import json
from unittest import mock
from uuid import uuid4

import test_analysis_jobs
import test_headings
import test_synthesis
from test_analysis_jobs import AnalysisTest

from earth_explorer import (agents, analysis_operations, classify_documents, classify_pictures, classify_types, describe_pictures, describe_tables,
                            extract_metadata, extract_rows, gather_metrics, models, paths, repair_headings, summarize)
from earth_explorer.model_limits import IMAGE_TOKENS, Loaded
from earth_explorer.settings import AppError
from earth_explorer.speed import Speed
from earth_explorer.tools import Question, Toolbox

ALL = (extract_metadata, classify_types, classify_documents, extract_rows, gather_metrics, summarize, classify_pictures, describe_pictures,
       describe_tables, repair_headings)


class PlanTest(AnalysisTest):
    def limit(self, server="Gateway", **limits):
        """Sets the limits of a server in models.yaml."""
        document = json.loads(json.dumps(models.read_document()[1]))
        for each in document["models"]:
            if each["name"] == server:
                for name, value in limits.items():
                    each.pop(name, None)
                    if value:
                        each[name] = value
        paths.models_file().write_text(json.dumps(document))

    def overview(self, number):
        return self.jobs.read(number)["overview"]

    def lines(self, number):
        return "\n".join(self.overview(number)["lines"])

    def plan(self, number):
        return json.loads(self.rows("SELECT plan FROM analysis_requests WHERE job_no = ?", number)[0][0])

    def start(self, number):
        self.jobs.start(number, self.jobs.read(number)["revision"])

    def refused(self, number, words):
        with self.assertRaisesRegex(AppError, words):
            self.start(number)
        self.assertEqual((self.jobs.read(number)["state"], self.server.requests), ("waiting_for_start", []))

    def loaded(self, context, url="http://localhost:11434/v1", model="tiny"):
        """How Ollama says that it has the model loaded, for the app that asks."""
        async def answer(_client, server, name):
            models.loaded_models[server.url, name] = found = Loaded(context is not None, context)
            return found

        patch = mock.patch.object(models, "read_loaded", answer)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(models.loaded_models.pop, (url, model), None)


class FitTest(PlanTest):
    def test_the_scan_measures_what_is_sent_later_and_sends_nothing(self):
        documents = [self.add("A", "one", "two " * 100), self.add("B", "three")]
        self.limit(contextWindow=8000, maxTokens=500)
        number = self.ready({"documents": documents})
        self.assertEqual(self.server.requests, [])
        plan = self.plan(number)
        self.assertEqual((plan["version"], plan["limits"]), (1, {"read": {"configured": 8000, "loaded": None, "output": 500}}))
        self.assertEqual({name: plan["stages"]["read"][name] for name in ("steps", "measured", "too_long", "later")},
                         {"steps": 3, "measured": 3, "too_long": 0, "later": False})
        self.assertIn("The context of Gateway: 8,000 as set in /model. It writes at most 500 tokens.", self.lines(number))
        self.assertRegex(self.lines(number), r"the longest request has about \d+ tokens \(an estimate\), and 100 for the answer")
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done")
        from earth_explorer.model_limits import size_of
        self.assertEqual(max(size_of(body["messages"]).text for _, body in self.server.requests), plan["stages"]["read"]["text"])
        # A step gets exactly what it needs, in the field of its server, and never the limit of the model.
        self.assertEqual({body["max_tokens"] for _, body in self.server.requests}, {100})
        self.limit(maxTokensField="max_completion_tokens")
        number = self.begin({"documents": documents[1:]})
        self.jobs.wait(number)
        body = self.server.requests[-1][1]
        self.assertEqual((body["max_completion_tokens"], "max_tokens" in body), (100, False))

    def test_a_model_that_nobody_knows_is_said_and_not_held_back(self):
        number = self.ready({"documents": [self.add("A", "one")]})
        self.assertIn("The context of Gateway is not known", self.lines(number))
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done")

    def test_some_steps_that_can_not_fit_are_said_and_fail_without_a_request(self):
        number = self.ready({"documents": [self.add("A", "one"), self.add("B", "long " * 360)]}, model="Gateway")
        self.limit(contextWindow=400)
        self.jobs.look_again(number, 1)
        self.assertEqual(self.jobs.wait(number), "waiting_for_start")
        self.assertIn("1 of 2 paragraphs can't fit, such as paragraph 1: they fail without being sent", self.lines(number))
        self.assertIsNone(self.overview(number)["blocked"])
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done_with_errors")
        self.assertEqual(len(self.server.requests), 1)
        reason = next(item["reason"] for item in self.jobs.items_page(number)["items"] if item["state"] == "failed")
        self.assertRegex(reason, "“Reading paragraphs” is too long for Gateway.*of a context of 400")
        # Nothing of what was approved is used for it.
        self.assertEqual(self.rows("SELECT calls FROM analysis_runs"), [(1,)])

    def test_a_job_that_can_not_do_its_work_does_not_start(self):
        document = self.add("A", "one")
        for limits, words in (({"maxTokens": 99}, "may write at most 99"), ({"contextWindow": 90, "maxTokens": None}, "of a context of 90")):
            self.limit(**limits)
            number = self.ready({"documents": [document]})
            self.assertRegex(self.overview(number)["blocked"], words)
            self.refused(number, words)

    def test_a_correction_that_makes_it_too_long_is_not_sent(self):
        text = "word " * 300
        number = self.ready({"documents": [self.add("A", text)]})
        measured = self.plan(number)["stages"]["read"]["text"]
        # The first request fits for sure, and with the last answer on top it can't.
        self.limit(contextWindow=measured // 2 + 100 + 300)
        self.jobs.look_again(number, 1)
        self.jobs.wait(number)
        self.assertIn("It may not fit.", self.lines(number))
        self.server.next = ["no json " * 400]
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "failed")
        self.assertEqual(len(self.server.requests), 1)
        self.assertIn("with a correction is too long", self.jobs.items_page(number)["items"][0]["reason"])


class LimitsTest(PlanTest):
    """The limits from the overview to Retry."""

    def test_a_changed_limit_needs_another_look(self):
        number = self.ready({"documents": [self.add("A", "one")]})
        for limits in ({"contextWindow": 9000}, {"contextWindow": 90000}, {"maxTokens": 4000}, {"contextWindow": None}):
            self.limit(**limits)
            self.assertIn("limits of Gateway changed", self.overview(number)["stale"])
            self.refused(number, "limits of Gateway changed since the overview was made. Look at it again before Start")
            self.jobs.look_again(number, self.jobs.read(number)["revision"])
            self.assertEqual(self.jobs.wait(number), "waiting_for_start")
            self.assertIsNone(self.overview(number)["stale"])
        # An old revision of the overview never starts.
        with self.assertRaisesRegex(AppError, "overview changed"):
            self.jobs.start(number, 1)

    def test_what_changes_nothing_for_the_job_leaves_it(self):
        number = self.ready({"documents": [self.add("A", "one")]})
        models.set_limits("Here", {"contextWindow": 500})
        document = json.loads(json.dumps(models.read_document()[1]))
        document["models"][0]["api_key"] = "sk-other-secret"
        paths.models_file().write_text(json.dumps(document))
        (paths.models_file().parent / "agents.yaml").write_text("agents:\n  documents:\n    instructions: Answer in Dutch.\n")
        self.assertIsNone(self.overview(number)["stale"])
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done")
        said = json.dumps([self.jobs.read(number), self.rows("SELECT request, routes, plan FROM analysis_requests")])
        self.assertNotIn("secret", said)
        self.assertNotIn("Dutch", json.dumps(self.server.requests))

    def test_how_it_is_loaded_counts_only_when_a_request_may_not_fit(self):
        self.loaded(None)
        number = self.ready({"documents": [self.add("A", "word " * 300)]}, model="Here")
        self.assertIn("The context of Here is not known", self.lines(number))
        self.loaded(600)
        self.refused(number, "Here is loaded with another context")
        self.jobs.look_again(number, 1)
        self.jobs.wait(number)
        self.assertIn("600 tokens as it is loaded now", self.lines(number))
        self.loaded(64_000)
        self.refused(number, "Here is loaded with another context")
        self.jobs.look_again(number, 2)
        self.jobs.wait(number)
        # Enough before and after: it can start.
        self.loaded(32_000)
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done")

    def test_resume_and_retry_keep_what_was_approved(self):
        documents = [self.add(name, "one") for name in "ABC"]
        self.limit(maxTokens=500)
        self.server.hold_from = 1
        self.server.open.clear()
        self.speed = Speed(4, 1)
        number = self.begin({"documents": documents})
        test_analysis_jobs.until(lambda: self.server.requests)
        self.jobs.stop(number)
        self.server.open.set()
        self.jobs.close()
        self.open()
        self.limit(maxTokens=50)
        with self.assertRaisesRegex(AppError, "may write at most 50"):
            self.jobs.resume(number)
        self.assertEqual(self.jobs.read(number)["state"], "stopped")
        # More room changes nothing of what was approved: no more requests, and no longer answers.
        approved = self.rows("SELECT max_calls, calls FROM analysis_runs")
        self.limit(maxTokens=5000)
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.rows("SELECT max_calls FROM analysis_runs"), [approved[0][:1]])
        self.assertEqual({body["max_tokens"] for _, body in self.server.requests}, {100})

    def test_a_limit_that_gets_too_small_while_it_runs_stops_the_job(self):
        documents = [self.add(name, "one") for name in "ABCD"]
        self.server.hold_from = 1
        self.server.open.clear()
        self.speed = Speed(4, 1)
        number = self.begin({"documents": documents})
        test_analysis_jobs.until(lambda: self.server.requests)
        self.limit(maxTokens=50)
        self.server.open.set()
        self.assertEqual(self.jobs.wait(number), "stopped")
        self.assertIn("may write at most 50", self.jobs.read(number)["message"])
        self.assertEqual(len(self.server.requests), 1)
        self.limit(maxTokens=None)
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")

    def test_a_job_from_before_goes_on(self):
        number = self.ready({"documents": [self.add("A", "one")]})
        self.catalogue.write(lambda db: db.execute(
            "UPDATE analysis_requests SET plan = NULL, request = json_remove(request, '$.requester') WHERE job_no = ?", (number,)))
        self.limit(contextWindow=9000)
        self.assertEqual((self.overview(number)["stale"], self.overview(number)["limits"]), (None, None))
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done")

    def test_the_same_request_again_keeps_the_first_job_with_its_model(self):
        document, request_id = self.add("A", "one"), str(uuid4())
        number = self.prepare({"documents": [document]}, request_id)
        self.jobs.wait(number)
        before = self.rows("SELECT routes, plan FROM analysis_requests")
        models.set_task("measure", None, "Here")
        self.limit(contextWindow=5000)
        self.assertEqual(self.prepare({"documents": [document]}, request_id), number)
        self.assertEqual(self.rows("SELECT routes, plan FROM analysis_requests"), before)


class RequesterTest(PlanTest):
    def test_who_asked_is_said_and_is_no_part_of_the_request(self):
        scope, request_id = {"documents": [self.add("A", "one")]}, str(uuid4())
        request = {"scope": scope, "operation": "measure"}
        number = self.analysis.prepare(self.jobs, request, "chat", request_id, None, "call", "Gateway", requester={"id": "general", "title": "General"})
        self.jobs.wait(number)
        self.assertIn("Asked for by General. Specialization: Documents.", self.lines(number))
        self.assertEqual(self.analysis.prepare(self.jobs, request, "chat", request_id, None, "call", "Gateway",
                                               requester={"id": "documents", "title": "Documents"}), number)
        form = self.ready(scope)
        self.assertIn("Asked for by you, in Jobs. Specialization: Documents.", self.lines(form))
        self.start(number)
        self.jobs.wait(number)
        session = self.jobs.items_page(number, describe=self.analysis.describe_items)["items"][0]["session"]
        from earth_explorer import job_sessions
        with self.catalogue.reading() as db:
            first = job_sessions.read(db, session)["entries"][0]
        self.assertEqual((first["requester"], first["specialization"], first["models"]), ("General", "Documents", {"read": "Gateway"}))

    def test_a_model_can_not_say_who_asks_or_which_model_reads(self):
        box = Toolbox(None, None, self.assets)
        box.analysis, box.jobs = self.analysis, self.jobs
        question = Question("Gateway", None, str(uuid4()), agent={"id": "general", "title": "General"})
        scope = {"documents": [self.add("A", "one")]}
        for name, value in (("agent", "documents"), ("specialization", "geo"), ("requester", {"title": "Geo"}), ("model", "Here"), ("write_model", "Here"),
                            ("routes", {}), ("limits", {}), ("instructions", "x")):
            text, _, ok, _ = asyncio.run(box.run("prepare_analysis_job", json.dumps({"scope": scope, "operation": "measure", name: value}), lambda _: None, question))
            self.assertEqual((ok, f"has no {name}" in text), (False, True), text)
        self.assertEqual(self.rows("SELECT count(*) FROM jobs"), [(0,)])

    def test_each_operation_belongs_to_an_agent_that_may_prepare_it(self):
        for each in ALL:
            with self.subTest(each.OPERATION.name):
                agent = agents.BUILT_IN[each.OPERATION.specialization]
                self.assertEqual(agent.id, "documents")
                self.assertIn("documents.analyze", agent.grant.groups)
        self.assertEqual(len({each.OPERATION.name for each in ALL}), 10)


class HeadingsPlanTest(PlanTest, test_headings.HeadingTest):
    def prepared(self, count):
        paper = self.book([("The title", 1), *((f"Part {number}", 2) for number in range(2, count + 1))], name=f"book {count}", texts=False)
        number = self.prepare({"documents": [paper]}, operation="repair_headings", options={})
        self.assertEqual(self.jobs.wait(number, seconds=20), "waiting_for_start")
        return number

    def test_a_step_counts_by_what_it_sends_and_not_by_what_it_might(self):
        # The whole outline is only read when there are more than 80 headings. It may have 260,000 characters, and this one is short.
        self.limit(contextWindow=20_000)
        few, more = self.prepared(80), self.prepared(81)
        self.assertEqual(list(self.plan(few)["stages"]), ["levels"])
        stages = self.plan(more)["stages"]
        self.assertEqual({name: (each["steps"], each["measured"], each["later"]) for name, each in stages.items()},
                         {"plan": (1, 1, False), "levels": (2, 1, True)})
        self.assertLess(stages["plan"]["text"], 4_000)
        for number in (few, more):
            self.assertIsNone(self.overview(number)["blocked"])
            self.assertNotIn("may not fit", self.lines(number))
        self.assertIn("at least about", self.lines(more))
        self.assertEqual(self.overview(more)["calls"]["least"], 3)
        self.limit(contextWindow=12_000)
        long = self.prepared(900)
        self.assertRegex(self.overview(long)["blocked"], "“Reading all headings” is too long for Gateway: it takes at least .* Choose a model with a longer context")
        self.assertEqual(self.server.requests, [])


class SynthesisPlanTest(PlanTest, test_synthesis.SynthesisTest):
    def test_reading_and_writing_have_limits_of_their_own(self):
        models.set_task("summarize", "write", "Here")
        self.limit(contextWindow=60_000)
        self.limit("Here", contextWindow=20_000)
        papers = [self.paper_of(name) for name in ("One", "Two")]
        number = self.prepare({"documents": papers}, operation="summarize", options={})
        self.jobs.wait(number, seconds=20)
        plan = self.plan(number)
        self.assertEqual({role: each["configured"] for role, each in plan["limits"].items()}, {"read": 60_000, "write": 20_000})
        self.assertGreater(plan["stages"]["read"]["measured"], 0)
        # What it writes from is only there when the documents are read.
        self.assertEqual((plan["stages"]["draft"]["measured"], plan["stages"]["draft"]["later"]), (0, True))
        self.assertIn("Writing: how long its requests are shows when the job runs. At most 100,000 characters.", self.lines(number))
        self.limit("Here", maxTokens=8_000)
        self.jobs.look_again(number, self.jobs.read(number)["revision"])
        self.jobs.wait(number)
        self.assertIn("“Writing” needs room to write 24,000 tokens, but Here may write at most 8,000", self.overview(number)["blocked"])

    def paper_of(self, name):
        return self.add(name, *(f"{name} says {number} things." for number in range(5)))


class PicturesPlanTest(PlanTest, test_headings.DescriptionTest):
    def test_an_image_counts_without_being_read(self):
        analysis_operations.install(describe_pictures.OPERATION)
        self.limit(contextWindow=10_000)
        paper = self.paper(tables=0)
        with mock.patch.object(describe_pictures, "load", side_effect=AssertionError("read")):
            number = self.prepare({"documents": [paper]}, operation="describe_pictures", options={})
            self.assertEqual(self.jobs.wait(number, seconds=20), "waiting_for_start")
        found = self.plan(number)["stages"]["picture"]
        self.assertEqual((found["measured"], found["images"]), (found["steps"], 1))
        self.assertRegex(self.lines(number), rf"Looking at pictures: the longest request has about {IMAGE_TOKENS // 1000},\d\d\d tokens")
        self.assertIn("It may not fit", self.lines(number))


# It has no tests of its own, and would only run again here.
del AnalysisTest
