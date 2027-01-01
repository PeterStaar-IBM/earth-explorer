"""Smaller windows for a model with little room (Operation.windows): the same findings from more requests, all of them approved."""

import json
import re

import test_analysis_plan
import test_classify_extract
import test_extract_metadata
import test_synthesis
from test_classify_extract import COLUMNS

from earth_explorer import models


class SmallerWindowsTest(test_analysis_plan.PlanTest, test_classify_extract.StayTest):
    def rows(self, query, *values):
        return test_classify_extract.StayTest.rows(self, query, *values)

    def long_paper(self, name="Alpha"):
        """Every paragraph and every row of the table names a model of its own."""
        table = [["Model", "Score"], *([f"Table{number}", f"{number}.5"] for number in range(1, 80))]
        return self.paper(name, *(f"Paragraph {number} is about Net{number}x. " + "More words follow. " * 45 for number in range(1, 31)), table=table)

    @staticmethod
    def every_name(messages):
        found = []
        for line in messages[1]["content"].split("\n"):
            if match := re.match(r"(e\d+): .*?(Net\d+x)", line):
                found.append({"Model": {"at": match[1], "quote": match[2]}})
            if match := re.match(r"(e\d+:r\d+) \| c1: Table", line):
                found.append({"Model": f"{match[1]}c1"})
        return {"rows": found}

    def ready_with(self, context, documents, operation="extract", **options):
        self.limit(contextWindow=context)
        number = self.prepare({"documents": documents}, operation=operation, options=options or {"columns": COLUMNS})
        self.assertEqual(self.jobs.wait(number, seconds=20), "waiting_for_start", self.jobs.read(number)["message"])
        return number

    def finish(self, number):
        self.asked.clear()
        self.start(number)
        self.assertEqual(self.jobs.wait(number, seconds=30), "done", self.jobs.items_page(number)["items"])
        # A place is kept once, whichever job finds it: a new one would show here.
        places = self.rows("SELECT field, after FROM analysis_changes WHERE job_no = ? ORDER BY CAST(substr(field, 5) AS INTEGER)", number) + self.rows(
            "SELECT excerpt, selector FROM analysis_evidence ORDER BY selector")
        [(calls, most)] = [row for row in self.rows("SELECT calls, max_calls FROM analysis_runs WHERE job_no = ?", number)]
        self.assertLessEqual(len(self.asked), most)
        self.assertEqual(calls, len(self.asked))
        return places, len(self.asked)

    def test_the_same_rows_in_the_same_order_from_any_size(self):
        self.said = [self.every_name]
        paper, found = self.long_paper(), {}
        for context in (None, 128_000, 20_000, 12_000):
            number = self.ready_with(context, [paper])
            overview = self.overview(number)
            self.assertIsNone(overview["blocked"])
            self.assertEqual("smaller than usual" in self.lines(number), context in (20_000, 12_000), self.lines(number))
            found[context] = (*self.finish(number), self.plan(number)["stages"]["rows"])
            self.assertEqual(overview["calls"]["least"], found[context][1])
            if context:
                # What the app counted as fitting does fit, with the room for the answer that the server is told.
                for _, body in self.server.requests[-found[context][1]:]:
                    from earth_explorer.model_limits import size_of
                    self.assertLessEqual(size_of(body["messages"]).text + body["max_tokens"], context * 0.9)
        usual = found[None]
        self.assertGreater(len(usual[0]), 20)
        for context, each in found.items():
            self.assertEqual(each[0], usual[0], context)
        self.assertEqual((found[128_000][1], found[128_000][2]["window"]), (usual[1], None))
        self.assertTrue(usual[1] < found[20_000][1] < found[12_000][1], {context: each[1] for context, each in found.items()})
        self.assertGreater(usual[2]["output"], found[20_000][2]["output"])
        # The times of such steps are not compared with the usual ones.
        self.assertEqual(len({row[0] for row in self.rows("SELECT basis FROM analysis_requests")}), 3)

    def test_the_plan_stays_the_same_after_stop_and_restart(self):
        self.said = [self.every_name]
        number = self.ready_with(12_000, [self.long_paper()])
        units = "SELECT position, selector FROM analysis_units WHERE job_no = ? ORDER BY position"
        planned, approved = self.rows(units, number), self.overview(number)["calls"]["most"]
        self.server.hold_from = 3
        self.server.open.clear()
        self.start(number)
        test_analysis_plan.test_analysis_jobs.until(lambda: len(self.server.requests) >= 3)
        self.jobs.stop(number)
        self.server.open.set()
        self.jobs.close()
        self.limit(contextWindow=200_000)
        self.open()
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number, seconds=30), "done")
        self.assertEqual(self.rows(units, number), planned)
        self.assertEqual(self.rows("SELECT max_calls FROM analysis_runs WHERE job_no = ?", number), [(approved,)])
        self.assertLessEqual({body["max_tokens"] for _, body in self.server.requests}, {json.loads(each[1]).get("output_tokens") for each in planned})

    def test_a_row_that_is_too_long_is_not_divided_and_is_named(self):
        table = [["Model", *(f"C{number}" for number in range(12))], ["Small", *["x"] * 12], ["Huge", *["word " * 290] * 12]]
        number = self.ready_with(12_000, [self.paper("Alpha", "Short.", table=table)])
        self.assertRegex(self.lines(number), r"1 of \d parts can't fit, such as page \d: they fail without being sent|It may not fit")

    def test_too_little_room_for_any_window_is_said(self):
        number = self.ready_with(5_000, [self.long_paper()])
        self.assertIn("“Reading documents” is too long for Gateway", self.overview(number)["blocked"])
        self.refused(number, "“Reading documents” is too long")


class SmallerSummaryTest(test_analysis_plan.PlanTest, test_synthesis.SynthesisTest):
    def test_only_the_reader_gets_smaller_windows(self):
        models.set_task("summarize", "write", "Here")
        self.limit(contextWindow=9_000)
        paper = self.add("One", *(f"Sentence {number} says something. " * 30 for number in range(30)))
        number = self.prepare({"documents": [paper]}, operation="summarize", options={})
        self.jobs.wait(number, seconds=20)
        stages = self.plan(number)["stages"]
        self.assertLess(stages["read"]["window"], 12_000)
        self.assertGreaterEqual(stages["read"]["output"], 4_000)
        self.assertEqual((stages["draft"]["window"], stages["draft"]["output"]), (None, 24_000))


class SmallerReferencesTest(test_analysis_plan.PlanTest, test_extract_metadata.ExtractTest):
    def test_the_same_references_from_smaller_windows(self):
        found = []
        for context in (None, 12_000):
            self.limit(contextWindow=context)
            paper = self.paper(f"Shuaiba{context}", references=120)
            sent = len(self.server.requests)
            number = self.extract(paper, fields="none")
            found.append((self.metadata(paper)["references"], len(self.server.requests) - sent, self.plan(number)["stages"]["references"]["window"]))
        self.assertEqual(found[0][0], [test_extract_metadata.reference(each) for each in range(1, 121)])
        self.assertEqual(found[1][0], found[0][0])
        self.assertGreater(found[1][1], found[0][1])
        self.assertEqual((found[0][2], found[1][2] < 9_000), (None, True))
