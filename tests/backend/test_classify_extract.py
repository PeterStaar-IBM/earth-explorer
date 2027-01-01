"""Labels and rows from documents: what stays in the job, the check of every printed value against the document, and
the table that the job makes of them (classify_documents.py, extract_rows.py, document_windows.py, analysis_tables.py). The
model is made up."""

import json
import unittest
from dataclasses import replace
from unittest import mock
from uuid import uuid4

from earth_explorer import analysis_operations, analysis_outputs, analysis_results, analysis_tables, classify_documents, document_index, document_windows, extract_rows
from earth_explorer.assets import AssetStore
from earth_explorer.printed_numbers import numbers
from earth_explorer.printed_units import same_unit
from earth_explorer.settings import AppError
from test_analysis_jobs import AnalysisTest

LABELS = [{"name": "model", "means": "Introduces a model"}, {"name": "benchmark", "means": "Introduces a dataset"}]
COLUMNS = [{"name": "Model", "type": "text", "required": True}, {"name": "Score", "type": "number", "unit": "%"}, {"name": "Pages", "type": "integer"}]


class ReadNumbers(unittest.TestCase):
    def test_what_is_printed(self):
        def first(text):
            [found] = numbers(text)
            return found.readings[0], found.kind

        for text, value in (("96.2%", 96.2), ("1,234.5", 1234.5), ("1.234,5", 1234.5), ("0,53", 0.53), ("−3.5", -3.5), (".91", 0.91),
                            ("1.2 × 10⁻³", 0.0012), ("1'250'000", 1_250_000), ("12 345", 12345)):
            self.assertEqual(first(text), (value, None), text)
        for text, kind in (("<5", "limit"), ("up to 40", "limit"), ("≈12", "about"), ("0.53 ± 0.02", "about")):
            self.assertEqual(first(text)[1], kind, text)
        self.assertEqual([each.kind for each in numbers("10–12")], ["range", "range"])
        self.assertIn(1.234, numbers("1,234")[0].readings)
        self.assertEqual(numbers("model v2 and TEDS3"), [])
        # Half of a number is not a number.
        self.assertEqual(numbers("a score of 96.2", 13), [])


class StayTest(AnalysisTest):
    def setUp(self):
        super().setUp()
        for each in (classify_documents, extract_rows):
            analysis_operations.install(each.OPERATION)
        self.said, self.asked = [], []
        original, test = self.server.__class__.__call__, self

        async def answer(server, request):
            messages = json.loads(request.content)["messages"]
            test.asked.append(messages)
            value = test.said[min(len(test.asked), len(test.said)) - 1]
            server.next[:] = [json.dumps(value(messages) if callable(value) else value)]
            return await original(server, request)

        patch = mock.patch.object(self.server.__class__, "__call__", answer)
        patch.start()
        self.addCleanup(patch.stop)

    def paper(self, name, *texts, table=None, references=False):
        from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData

        def convert(path):
            document = DoclingDocument(name=name)
            document.add_title(name)
            for text in texts:
                document.add_text(label=DocItemLabel.TEXT, text=text)
            if table:
                document.add_table(data=TableData(num_rows=len(table), num_cols=len(table[0]), table_cells=[
                    TableCell(text=text, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                              column_header=r == 0) for r, row in enumerate(table) for c, text in enumerate(row)]))
            if references:
                document.add_heading("References", level=1)
                for number in range(1, 8):
                    document.add_text(label=DocItemLabel.TEXT, text=f"[{number}] Smith, A., 19{50 + number}. Secret score 11.1. Example Journal 1, 4-8.")
            document.save_as_doclang_archive(path)
            return {"title": name, "texts": 1, "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

        return self.assets.add_document({"type": "web", "key": f"web:https://x.org/{name}", "url": f"https://x.org/{name}"}, "CC-BY", convert)[0]["id"]

    def do(self, operation, documents, state="done", **options):
        number = self.begin({"documents": documents}, operation=operation, options=options)
        self.assertEqual(self.jobs.wait(number, seconds=30), state, self.jobs.items_page(number, "failed", None, None))
        return number

    def changes(self, number):
        with self.catalogue.reading() as db:
            return [change for document in analysis_results.page(db, number, None, None)["documents"] for change in document["changes"]]

    def revision(self, number):
        with self.catalogue.reading() as db:
            return analysis_results.revision_now(db, number)

    def save(self, number, **more):
        return analysis_tables.save(self.assets, number, {"action_id": str(uuid4()), "revision": self.revision(number), **more})

    def before(self):
        """The operations as they were when a job made no table by itself."""
        for each in (classify_documents, extract_rows):
            analysis_operations.install(replace(each.OPERATION, steps=None, gaps=False))

    def made(self, number):
        with self.catalogue.reading() as db:
            made = analysis_outputs.latest(db, number)
        return made and {**made, "table": made.get("reference")}

    def decide(self, number, action, *changes):
        click = str(uuid4())
        analysis_results.decide(self.catalogue, number, action, {"action_id": click, "revision": self.revision(number), "changes": list(changes)})
        for _ in range(2):  # A click that is sent twice.
            analysis_outputs.update_table(self.assets, number, click)

    def table(self, saved):
        asset, version = self.assets.resolve(saved["table"])
        page = self.assets.page(saved["table"], 0, 100, None, False)
        return [column["name"] for column in version["columns"]], page["rows"]

    def unchanged(self):
        return self.rows("SELECT asset_id, number FROM versions ORDER BY 1, 2"), self.rows("SELECT * FROM document_metadata"), \
            self.rows("SELECT * FROM metadata_changes")


class ClassifyTest(StayTest):
    def test_a_label_with_its_words_and_a_table(self):
        papers = [self.paper("Alpha", "We present AlphaNet, a new model."), self.paper("Beta", "Nothing that helps.")]
        before = self.unchanged()

        def answer(messages):
            text = messages[1]["content"]
            if "AlphaNet" not in text:
                return {"labels": [], "unclear": "It says nothing."}
            return {"labels": [{"name": "Model", "why": "It presents one.", "at": ["e2"], "quote": "a new model"}]}

        self.said = [answer]
        number = self.do("classify", papers, labels=LABELS, title="Kinds")
        first, second = self.changes(number)
        self.assertEqual((first["state"], first["after"], first["found"][0]["evidence"][0]["excerpt"]), ("found", ["model"], "a new model"))
        self.assertEqual((second["after"], second["reason"], second["found"]), (["unclear"], "It says nothing.", []))
        with self.catalogue.reading() as db:
            items = self.analysis.describe_items(db, number, [1, 2])
        self.assertEqual([items[each]["labels"] for each in (1, 2)], [["model"], ["unclear"]])
        made = self.made(number)
        self.assertEqual((made["title"], made["outcome"], made["notes"]), ("Kinds", "published", {"used": 2, "none": 0, "failed": 0, "excluded": 0, "rows": 2}))
        names, rows = self.table(made)
        self.assertEqual(names, ["Document", "Label", "Why", "Words", "Page", "Document ID", "Result ID"])
        self.assertEqual([row[:5] for row in rows], [["Alpha", "model", "It presents one.", "a new model", 1],
                                                     ["Beta", "unclear", "It says nothing.", None, None]])
        self.assertEqual(rows[0][6], first["id"])
        progress = self.jobs.read(number)["progress"]
        self.assertEqual((progress["makes"], progress["can_save"], progress["results"]["tables"]), (True, False, []))
        # Source documents and metadata are as they were.
        self.assertEqual([row for row in self.rows("SELECT asset_id, number FROM versions ORDER BY 1, 2") if row in before[0]], before[0])
        self.assertEqual(self.unchanged()[1:], before[1:])

    def test_a_label_outside_the_list_is_refused(self):
        paper = self.paper("Alpha", "A new model.")
        self.said = [{"labels": [{"name": "poem", "at": ["e2"], "quote": "A new model."}]}]
        number = self.do("classify", [paper], "failed", labels=LABELS)
        self.assertEqual(len(self.asked), 2)
        self.assertIn("poem is not one of the labels", self.asked[1][-1]["content"])
        self.assertEqual(self.changes(number), [])

    def test_one_label_or_several(self):
        paper = self.paper("Alpha", "A new model and a new benchmark.")
        both = {"labels": [{"name": name, "why": "Yes.", "at": "e2", "quote": f"a new {name}" if name == "benchmark" else "A new model"}
                           for name in ("benchmark", "model")]}
        self.said = [both, {"labels": both["labels"][:1]}]
        self.assertEqual(self.changes(self.do("classify", [paper], labels=LABELS))[0]["after"], ["benchmark"])
        self.said, self.asked = [both], []
        number = self.do("classify", [paper], labels=LABELS, several=True)
        self.assertEqual(self.changes(number)[0]["after"], ["model", "benchmark"])
        self.assertEqual([row[1] for row in self.table(self.save(number))[1]], ["model", "benchmark"])

    def test_words_that_are_not_there_are_said_so(self):
        self.said = [{"labels": [{"name": "model", "why": "Yes.", "at": ["e2"], "quote": "invented words"}]}]
        [change] = self.changes(self.do("classify", [self.paper("Alpha", "A text.")], labels=LABELS))
        self.assertEqual(change["found"][0]["evidence"], [])
        self.assertIn("not in the document", change["reason"])

    def test_wrong_labels(self):
        paper = self.paper("Alpha", "A text.")
        for labels, reason in ((None, "Give the labels"), ([], "Give the labels"), (LABELS[:1], "at least two"), ([*LABELS, LABELS[0]], "twice"),
                               ([*LABELS, {"name": "Unclear", "means": ""}], "leave it out"), ([{"name": "a", "colour": "red"}], "has no colour")):
            with self.subTest(labels=labels), self.assertRaisesRegex(AppError, reason):
                self.prepare({"documents": [paper]}, operation="classify", options={"labels": labels} if labels is not None else {})


class ExtractTest(StayTest):
    TABLE = [["Model", "Score", "Pages"], ["AlphaNet", "96.2", "1,200"], ["BetaNet", "<50", "10-12"], ["GammaNet", "≈71.5", "7"]]

    def cells(self, row):
        """The answer for a row of TABLE, whatever number its element has."""
        return lambda handle: {"Model": f"{handle}:r{row}c1", "Score": f"{handle}:r{row}c2", "Pages": f"{handle}:r{row}c3"}

    def answer(self, *rows):
        def said(messages):
            handle = next(line.split(" ")[0] for line in messages[1]["content"].split("\n") if " table" in line)
            return {"rows": [row(handle) if callable(row) else row for row in rows]}
        return said

    def test_every_value_is_what_the_document_prints(self):
        paper = self.paper("Alpha", "Our DeltaNet scores 88.5 % on 3 pages.", table=self.TABLE, references=True)
        words = {"Model": {"at": ["e2"], "quote": "DeltaNet"}, "Score": {"at": ["e2"], "quote": "scores 88.5 % on 3 pages", "value": 88.5}}
        self.said = [self.answer(self.cells(2), self.cells(3), self.cells(4), words)]
        number = self.do("extract", [paper], columns=COLUMNS)
        self.assertEqual(len(self.asked), 1)
        self.assertNotIn("Secret score", self.asked[0][1]["content"])
        rows = self.changes(number)
        self.assertEqual([row["field"] for row in rows], ["row:1", "row:2", "row:3", "row:4"])
        self.assertEqual(rows[0]["after"], {"Model": "AlphaNet", "Score": 96.2, "Pages": 1200})
        names, table = self.table(self.save(number))
        self.assertEqual(names, ["Document", "Model", "Score (%)", "Pages", "Notes", "Page", "Document ID", "Result ID"])
        self.assertEqual([row[1:5] for row in table], [
            ["AlphaNet", 96.2, 1200, None], ["BetaNet", None, None, "Score: printed as <50. Pages: printed as 10-12."],
            ["GammaNet", 71.5, 7, "Score: printed as ≈71.5."], ["DeltaNet", 88.5, None, None]])
        place = rows[0]["found"][1]["evidence"][0]
        opened = analysis_results.open_evidence(mock.Mock(assets=self.assets, library=self.analysis.library), number, place["id"])
        self.assertEqual((opened["excerpt"], opened["headers"]), ("96.2", ["Score"]))

    def test_what_is_not_printed_is_corrected_or_left_out(self):
        paper = self.paper("Alpha", "AlphaNet scores 96.2 in 1998.", table=self.TABLE)
        name = {"at": ["e2"], "quote": "AlphaNet"}
        wrong = [{"Model": name, "Score": {"at": ["e2"], "quote": "scores 96.2", "value": 0.962}},  # Converted.
                 {"Model": name, "Score": {"at": ["e2"], "quote": "6.2"}},  # Half a number.
                 {"Model": name, "Score": {"at": ["e2"], "quote": "97.1"}},  # Invented.
                 {"Model": name, "Score": {"at": ["e2"], "quote": "96.2 in 1998"}},  # Two numbers.
                 {"Score": {"at": ["e2"], "quote": "96.2"}},  # Without the name that a row needs.
                 {"Model": {"at": ["e99"], "quote": "AlphaNet"}}]
        self.said = [{"rows": wrong}]
        number = self.do("extract", [paper], columns=COLUMNS)
        said = self.asked[1][-1]["content"]
        for reason in ("as it is printed", "no whole number", "not in this version", "several numbers", "row 5 has no Model", "e99 is not in this text"):
            self.assertIn(reason, said)
        rows = self.changes(number)
        # Rows with the same places are one. What is left has no score, and says so.
        self.assertEqual([(row["after"], "Score" in row["reason"]) for row in rows], [({"Model": "AlphaNet"}, True)])

    def test_a_number_in_another_unit_is_no_number_of_the_column(self):
        paper = self.paper("Alpha", "The bottom was at 250 °F, 1,100 m deep, with 12mm and 50k samples.")
        columns = [{"name": "Temperature", "type": "number", "unit": "°C"}, {"name": "Depth", "type": "number", "unit": "m"},
                   {"name": "Size", "type": "number", "unit": "mm"}, {"name": "Samples", "type": "number"}]
        self.said = [{"rows": [{"Temperature": {"at": "e2", "quote": "250 °F", "unit": "°F"}, "Depth": {"at": "e2", "quote": "1,100 m"},
                                "Size": {"at": "e2", "quote": "12mm"}, "Samples": {"at": "e2", "quote": "50k"}}]}]
        number = self.do("extract", [paper], columns=columns)
        [row] = self.table(self.save(number))[1]
        self.assertEqual(row[1:5], [None, 1100, 12, None])
        self.assertEqual(row[5], "Temperature: printed as 250 °F. Samples: printed as 50k.")

    def row_of(self, columns, text="x", table=None, **given):
        """The values and the notes of one row, whose values are at these quotes, or in the second row of the table."""
        def answer(messages):
            handle = next((line.split(" ")[0] for line in messages[1]["content"].split("\n") if " table" in line), None)
            return {"rows": [{name: f"{handle}:r2c{value}" if isinstance(value, int) else {"at": "e2", **value} if isinstance(value, dict) else
                              {"at": "e2", "quote": value} for name, value in given.items()}]}

        self.asked, self.said = [], [answer]
        number = self.do("extract", [self.paper(f"Paper {uuid4()}", text, table=table)], columns=columns)
        [row] = self.table(self.save(number))[1]
        return row[1:1 + len(columns)], row[1 + len(columns)]

    def test_the_unit_is_read_in_the_document_and_not_left_to_the_model(self):
        def column(unit, name="Value"):
            return {"name": name, "type": "number", **({"unit": unit} if unit else {})}

        values, notes = self.row_of([column("°C", "Temperature"), column("MW", "Power"), column("m", "Depth")],
                                    "The temperature was 250 °F, the power was 10mW, the depth was 12 ft.",
                                    Temperature="250 °F", Power={"quote": "10mW", "unit": "mW"}, Depth="12 ft")
        self.assertEqual((values, notes), ([None] * 3, "Temperature: printed as 250 °F. Power: printed as 10mW. Depth: printed as 12 ft."))
        # The quote may leave the unit out.
        for unit, words, value, note in (
                ("°C", "It was 250 °F.", None, "250 °F"), ("°C", "It was 250 degrees Fahrenheit.", None, "250 degrees Fahrenheit"),
                ("m", "It was 250 ft deep.", None, "250 ft"), ("mg/L", "It was 250 mg/kg.", None, "250 mg/kg"), ("MW", "It was 250 mW.", None, "250 mW"),
                ("%", "It was 250 ppm.", None, "250 ppm"), ("m", "It was 250 km.", None, "250 km"), ("MW", "It was 250 million.", None, "250 million"),
                ("°C", "It was 250 °C.", 250, None), ("°C", "It was 250 ℃.", 250, None), ("°C", "It was 250 C.", 250, None), ("m", "It was 250 metres.", 250, None),
                ("ppm", "It was 250 PPM.", 250, None), ("m/s", "It was 250 m s−1.", 250, None), ("μm", "It was 250 µm.", 250, None), ("kg/m³", "It was 250 kg/m3.", 250, None),
                ("m", "It was 250 in all.", 250, None), ("m", "It was 250.", 250, None), ("points", "It was 250 points.", 250, None), ("kW", "It was 250 KW.", 250, None),
                (None, "It was 250 ft.", 250, "250 ft"), (None, "It was 250 pages.", 250, None),
                (None, "It was 250K.", None, "250K"), ("K", "It was 250K.", 250, None), ("%", "It was 250 B2.", 250, None)):
            with self.subTest(unit=unit, words=words):
                self.assertEqual(self.row_of([column(unit)], words, Value="250"), ([value], note and f"Value: printed as {note}."))

    def test_the_unit_in_the_header_of_a_cell(self):
        for unit, header, value, note in (("°C", "T (°F)", None, "250, in °F"), ("m", "Depth, ft", None, "250, in ft"), ("m", "Depth [km]", None, "250, in km"),
                                          ("°C", "T (°C)", 250, None), ("°C", "T (K) or T (°C)", None, "250, in K or °C"), ("m", "Layer(s)", 250, None), ("m", "Depth (max)", 250, None),
                                          ("m", "(d)", 250, None)):
            with self.subTest(header=header):
                table = [["Model", header], ["AlphaNet", "250"]]
                self.assertEqual(self.row_of([{"name": "Value", "type": "number", "unit": unit}], table=table, Value=2),
                                 ([value], note and f"Value: printed as {note}."))
        # What the cell itself says counts first, and what the model says last.
        table = [["Model", "Depth (ft)"], ["AlphaNet", "250 m"]]
        self.assertEqual(self.row_of([{"name": "Value", "type": "number", "unit": "m"}], table=table, Value=2), ([250], None))
        self.assertEqual(self.row_of([{"name": "Value", "type": "number", "unit": "°C"}], "It was 250 there.", Value={"quote": "250", "unit": "°F"}),
                         ([None], "Value: printed as 250, the model suggested °F."))

    def test_complete_units_and_standalone_headers(self):
        for printed, unit in (("  ft", "m"), (" m per second", "m"), (" mg per kg", "mg"), (" Pa·s", "Pa"),
                              (" W·h", "W"), (" MW h", "MW"), (" mg per sample", "mg")):
            with self.subTest(printed=printed):
                values, notes = self.row_of([{"name": "Value", "type": "number", "unit": unit}], f"It was 250{printed}.", Value="250")
                self.assertEqual(values, [None])
                self.assertIn(" ".join(f"250{printed}".split()), notes)
        for header in ("ft", "(ft)", "Depth / ft", "Depth ft"):
            with self.subTest(header=header):
                values, notes = self.row_of([{"name": "Value", "type": "number", "unit": "m"}],
                                            table=[["Name", header], ["Alpha", "250"]], Value=2)
                self.assertEqual(values, [None])
                self.assertIn("ft", notes)
        # The last word of a header, or a letter alone, is more often a name. A number before a unit makes it a value.
        for header in ("Depth min", "min", "Station m", "Phase g", "First day", "K", "V", "L1", "33 kV", "OCR API"):
            with self.subTest(header=header):
                self.assertEqual(self.row_of([{"name": "Value", "type": "number", "unit": "ppm"}], table=[["Name", header], ["Alpha", "250"]], Value=2),
                                 ([250], None))
        for words, unit in (("250 m A4C", "m"), ("250 m min", "m"), ("250 V A", "V"), ("250% A2+", "%"), ("250 m in all", "m")):
            self.assertEqual(self.row_of([{"name": "Value", "type": "number", "unit": unit}], f"It was {words}.", Value="250"), ([250], None))
        for printed, unit in (("m per second", "m/s"), ("mg per kg", "mg/kg"), ("Pa·s", "Pa·s"), ("  ft", "ft")):
            self.assertEqual(self.row_of([{"name": "Value", "type": "number", "unit": unit}],
                                         f"It was 250 {printed}.", Value="250"), ([250], None))

    def test_units_that_are_the_same(self):
        for one, other in (("PPM", "ppm"), ("m/s", "m s⁻¹"), ("g/cm3", "g cm-3"), ("wt.%", "wt %"), ("ºC", "°C"), ("Meters", "m"), ("ml", "mL"), ("USD", "usd"), ("percent", "%")):
            self.assertTrue(same_unit(one, other), (one, other))
        for one, other in (("mW", "MW"), ("mD", "MD"), ("m", "M"), ("g/L", "g L"), ("m2", "m3"), ("m", "m/s"), ("s", "S"), ("Ma", "ma"), ("K", "°C"), ("%", "‰"), ("wt%", "vol%")):
            self.assertFalse(same_unit(one, other), (one, other))

    def test_a_name_that_is_there_twice_is_taken_where_it_comes_first(self):
        self.said = [{"rows": [{"Model": {"at": ["e2"], "quote": "AlphaNet"}}]}]
        number = self.do("extract", [self.paper("Alpha", "AlphaNet is AlphaNet.")], columns=COLUMNS)
        self.assertEqual((len(self.asked), self.changes(number)[0]["after"]), (1, {"Model": "AlphaNet"}))

    def test_a_column_outside_the_definition_is_refused(self):
        self.said = [{"rows": [{"Colour": {"at": "e2", "quote": "A text."}}]}]
        self.do("extract", [self.paper("Alpha", "A text.")], "failed", columns=COLUMNS)
        self.assertIn("no column Colour", self.asked[1][-1]["content"])

    def test_nothing_found_is_a_result(self):
        self.said = [{"rows": []}]
        number = self.do("extract", [self.paper("Alpha", "A text.")], columns=COLUMNS)
        [change] = self.changes(number)
        self.assertEqual((change["field"], change["state"], change["reason"]), ("rows", "none_found", "The text says nothing for these columns."))
        self.assertFalse(self.jobs.read(number)["progress"]["can_save"])
        with self.assertRaisesRegex(AppError, "Nothing was found"):
            self.save(number)

    def test_a_row_that_is_left_out_makes_a_new_version_of_the_table(self):
        self.said = [self.answer(self.cells(2), self.cells(3))]
        number = self.do("extract", [self.paper("Alpha", "x", table=self.TABLE)], columns=COLUMNS)
        first, rows = self.made(number), self.changes(number)
        self.assertEqual((first["title"], first["version"], len(self.table(first)[1])), ("Extract a table · Alpha", 1, 2))
        self.decide(number, "reject", rows[1]["id"])
        second = self.made(number)
        self.assertEqual((second["id"], second["version"], second["notes"]["rows"]), (first["id"], 2, 1))
        self.assertEqual([row[1] for row in self.table(second)[1]], ["AlphaNet"])
        # Also when no row is left, and when they come back.
        self.decide(number, "reject", rows[0]["id"])
        self.assertEqual((self.made(number)["version"], self.table(self.made(number))[1]), (3, []))
        self.decide(number, "reopen", rows[0]["id"], rows[1]["id"])
        fourth = self.made(number)
        self.assertEqual((fourth["id"], fourth["version"], len(self.table(fourth)[1])), (first["id"], 4, 2))
        # A table that somebody changed stays as it is.
        self.assets.save_edit(fourth["table"], ["Model"], [["Mine"]])
        self.decide(number, "reject", rows[1]["id"])
        other = self.made(number)
        self.assertNotEqual(other["id"], first["id"])
        self.assertEqual((other["version"], self.table({"table": f"{first['id'][:8]}_v5"})[1]), (1, [["Mine"]]))

    def test_the_table_is_made_without_what_failed_and_again_after_retry(self):
        good, bad = [self.answer(self.cells(row)) for row in (2, 3)], {"broken": True}

        def answer(messages):
            text = messages[1]["content"]
            return {"rows": "no"} if bad["broken"] and "SECOND" in text else good["SECOND" in text](messages)

        self.said = [answer]
        papers = [self.paper("Alpha", "SECOND", table=self.TABLE), self.paper("Beta", "x", table=self.TABLE)]
        number = self.do("extract", papers, "done_with_errors", columns=COLUMNS)
        first, job = self.made(number), self.jobs.read(number)
        self.assertEqual((first["outcome"], first["notes"]["failed"], len(self.table(first)[1])), ("published_with_gaps", 1, 1))
        self.assertEqual((job["progress"]["gap"], job["counts"]), (None, {"done": 2, "failed": 1}))
        self.assertIn("Retry adds them", " ".join(job["overview"]["lines"]))
        # It fails once more: the table stays. Then it is read, and the same table gets its rows.
        self.jobs.retry(number, job["retry"])
        self.jobs.wait(number)
        self.assertEqual(self.made(number)["version"], 1)
        bad["broken"] = False
        self.jobs.retry(number, self.jobs.read(number)["retry"])
        self.assertEqual(self.jobs.wait(number), "done")
        second = self.made(number)
        self.assertEqual((second["id"], second["version"], second["outcome"], len(self.table(second)[1])), (first["id"], 2, "published", 2))

    def test_no_table_when_no_document_could_be_read(self):
        self.said = [{"rows": "no"}]
        number = self.do("extract", [self.paper("Alpha", "x"), self.paper("Beta", "y")], "failed", columns=COLUMNS)
        progress = self.jobs.read(number)["progress"]
        self.assertEqual((self.made(number), progress["gap"], progress["can_save"]), (None, None, False))

    def test_one_click_makes_the_table_of_a_job_that_made_none(self):
        self.before()
        papers = [self.paper("Alpha", "x", table=self.TABLE), self.paper("Beta", "Nothing here.")]
        full = self.answer(self.cells(2), self.cells(3))
        self.said = [lambda messages: full(messages) if " table" in messages[1]["content"] else {"rows": []}]
        number = self.do("extract", papers, columns=COLUMNS)
        progress = self.jobs.read(number)["progress"]
        self.assertEqual((progress["makes"], progress["can_save"]), (False, True))
        rows = self.changes(number)
        # A row can be left out, and taken in again.
        wanted = {"action_id": str(uuid4()), "revision": self.revision(number), "changes": [rows[1]["id"]]}
        analysis_results.decide(self.catalogue, number, "reject", wanted)
        with self.assertRaisesRegex(AppError, "results changed"):
            self.save(number, revision=wanted["revision"])
        click = str(uuid4())
        first = self.save(number, action_id=click)
        self.assertEqual([row[1] for row in self.table(first)[1]], ["AlphaNet"])
        again = self.save(number, action_id=click, revision=1)
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(self.rows("SELECT count(*) FROM assets WHERE kind = 'table'"), [(1,)])
        self.assertEqual(self.rows("SELECT ordinal, disposition, rows FROM analysis_artifact_sources ORDER BY ordinal"), [(1, "used", 1), (2, "none", 0)])
        self.assertEqual(self.rows("SELECT origin_type, license FROM assets WHERE kind = 'table'"), [("analysis", "CC-BY")])
        analysis_results.decide(self.catalogue, number, "reopen", {**wanted, "action_id": str(uuid4()), "revision": self.revision(number)})
        self.assertEqual(self.changes(number)[1]["state"], "found")
        # What is left out later is also left out of the table that a click made.
        self.decide(number, "reject", rows[0]["id"])
        [table] = self.jobs.read(number)["progress"]["results"]["tables"]
        self.assertEqual((table["id"], table["table"][-2:], [row[1] for row in self.table(table)[1]]), (first["id"], "v2", ["BetaNet"]))
        self.assertIsNone(self.made(number))
        self.decide(number, "reopen", rows[0]["id"])
        self.assertEqual(len(self.table(self.save(number))[1]), 2)
        with self.assertRaisesRegex(AppError, "already saved something else"):
            self.save(self.do("extract", papers[1:], columns=COLUMNS), action_id=click)
        # It can be changed as any table, and is still there after a restart.
        edited = self.assets.save_edit(self.jobs.read(number)["progress"]["results"]["tables"][-1]["table"], ["Model"], [["Mine"]])
        self.assertEqual(AssetStore(self.catalogue).resolve(edited["reference"])[0]["origin"]["type"], "analysis")

    def test_a_job_of_metadata_has_no_table(self):
        with self.assertRaisesRegex(AppError, "no results to save"):
            analysis_tables.save(self.assets, self.ready({"documents": [self.paper("Alpha", "x")]}), {"action_id": str(uuid4()), "revision": 0})

    def test_columns_as_text_and_as_objects(self):
        text = "Model*: The name\nScore, number (%)\nPages, whole number\nDepth (m), number*: Below the sea"
        kind = extract_rows.OPERATION.options["columns"]
        self.assertEqual([(each["name"], each["type"], each["unit"], each["required"], each["means"]) for each in kind.checked("columns", text)], [
            ("Model", "text", None, True, "The name"), ("Score", "number", "%", False, ""), ("Pages", "integer", None, False, ""),
            ("Depth", "number", "m", True, "Below the sea")])
        self.assertIn("Depth (number, m, needed)", kind.said(kind.checked("columns", text)))
        for columns, reason in (([], "Give the columns"), ([{"name": "Notes"}], "gets by itself"), ([{"name": "a", "type": "poem"}], "type of a is"),
                                ([{"name": "a", "unit": "m"}], "has a unit"), ([{"name": ""}], "needs a name"), (7, "is a list")):
            with self.subTest(columns=columns), self.assertRaisesRegex(AppError, reason):
                self.prepare({"documents": [self.paper(str(uuid4()), "x")]}, operation="extract", options={"columns": columns})


class WindowTest(StayTest):
    def test_every_character_and_row_is_in_one_window(self):
        long = " ".join(f"word{number}" for number in range(4000))
        table = [["Model", "Score"], *([f"Net{number}", f"{number}.5 " + "x" * 60] for number in range(300))]
        path = self.analysis.path_of(self.paper("Alpha", "Short.", long, "After.", table=table), 1)
        index = document_index.build(path)
        found = document_windows.windows(index)
        self.assertGreater(len(found), 4)
        seen = {}
        for window in found:
            self.assertLess(len("\n".join(document_windows.lines(index, window["own"]))), document_windows.WINDOW + 1000)
            for name, first, last in window["own"]:
                seen.setdefault(name, []).append((first, last))
        for element in document_windows.readable(index):
            parts = seen[element.path]
            if element.kind == "table":
                self.assertEqual([row for first, last in parts for row in range(first, last + 1)], list(range(1, 302)))
            else:
                self.assertEqual((parts[0][0], parts[-1][1]), (0, len(element.text)))
                self.assertTrue(all(one[1] == two[0] for one, two in zip(parts, parts[1:])))
        # Each part of a table has its headers, and each part of a text the end of what is before it.
        later = found[-1]
        self.assertIn("c1: Model", "\n".join(document_windows.lines(index, later["own"])))
        self.assertTrue(any(window["before"] for window in found[1:]))

    def test_a_row_from_what_is_before_a_window_belongs_to_the_window_before(self):
        paper = self.paper("Alpha", "AlphaNet has 7 pages.", *(f"Paragraph {number}. " + "word " * 300 for number in range(9)))

        def answer(messages):
            line = next((line for line in messages[1]["content"].split("\n") if "AlphaNet" in line), None)
            return {"rows": [{"Model": {"at": line.split(":")[0], "quote": "AlphaNet"}}] if line else []}

        self.said = [answer]
        with mock.patch.dict(analysis_operations.OPERATIONS, {"extract": replace(extract_rows.OPERATION, windows=(1500,))}):
            number = self.do("extract", [paper], columns=COLUMNS)
        self.assertGreater(len(self.asked), 5)
        self.assertEqual(len(self.changes(number)), 1)


if __name__ == "__main__":
    unittest.main()
