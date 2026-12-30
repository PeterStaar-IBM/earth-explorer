"""Descriptions of pictures and tables: the change of the DCLX file, the new version with what it goes back to, two
writers at the same time, Undo, and the two analyses (archive_editor.py, document_edits.py, describe_pictures.py,
describe_tables.py). The model is made up."""

import base64
import json
import threading
import zipfile
from io import BytesIO
from unittest import mock
from uuid import uuid4

import httpx
from PIL import Image

from earth_explorer import analysis_operations, analysis_results, archive_editor, describe_pictures, describe_tables, document_edits, document_index, job_sessions
from earth_explorer.archive_editor import Edit, NotEdited
from earth_explorer.assets import AssetStore, PartialNotSaved, keep_complete
from earth_explorer.settings import AppError
from earth_explorer.store import sources
from test_analysis_jobs import AnalysisTest

TABLE = [["Sample", "Porosity (%)"], ["A1", "12.5 ± 0.3"], ["B2", "<5"], ["C3", "31.0"]]
CELLS = "<ched/>Sample<ched/>Porosity<nl/><fcel/>A1<fcel/>12.5<nl/>"


def picture_of(content):
    """The color of the image in a request, which tells the pictures apart."""
    [url] = [part["image_url"]["url"] for part in content if part["type"] == "image_url"]
    with Image.open(BytesIO(base64.b64decode(url.partition(",")[2]))) as image:
        return image.convert("RGB").getpixel((5, 5)), image.size


class DescriptionTest(AnalysisTest):
    def setUp(self):
        super().setUp()
        for each in (describe_pictures, describe_tables):
            analysis_operations.install(each.OPERATION)
        # Says what the model answers to the messages of a request.
        self.answer = lambda messages: {"description": "A plain picture of one color."}
        self.asked, original, test = [], self.server.__class__.__call__, self

        async def respond(server, request):
            messages = json.loads(request.content)["messages"]
            test.asked.append(messages)
            value = test.answer(messages)
            server.next[:] = [value if isinstance(value, (httpx.Response, str)) else json.dumps(value)]
            return await original(server, request)

        patch = mock.patch.object(self.server.__class__, "__call__", respond)
        patch.start()
        self.addCleanup(patch.stop)
        self.sees("small")

    def sees(self, *names):
        from earth_explorer import paths

        document = json.loads(paths.models_file().read_text())
        document["models"][0]["vision"] = list(names) or False
        paths.models_file().write_text(json.dumps(document))

    def paper(self, name="paper", pictures=2, tables=1, captions=True, rows=TABLE, sha="ab" * 32, **details):
        from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData
        from docling_core.types.doc.document import ImageRef

        def convert(path):
            document = DoclingDocument(name=name)
            document.add_title(name)
            document.add_text(label=DocItemLabel.TEXT, text="Before the pictures. Figure 1 shows the first & <best> color.")
            for number in range(1, pictures + 1):
                caption = document.add_text(label=DocItemLabel.CAPTION, text=f"Figure {number}. Color {number}.") if captions else None
                document.add_picture(image=ImageRef.from_pil(Image.new("RGB", (64, 48), (number, 0, 0)), dpi=72), caption=caption)
            for _ in range(tables):
                document.add_table(data=TableData(num_rows=len(rows), num_cols=len(rows[0]), table_cells=[
                    TableCell(text=text, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                              column_header=r == 0) for r, row in enumerate(rows) for c, text in enumerate(row)]))
            document.add_text(label=DocItemLabel.TEXT, text="After it all.")
            document.save_as_doclang_archive(path)
            return {"title": name, "texts": 3, "tables": tables, "original_sha256": sha, "original_bytes": 9, "converter": "docling",
                    "pipeline": "standard", **details}

        origin = {"type": "web", "key": f"web:https://x.org/{name}", "url": f"https://x.org/{name}"}
        return self.assets.add_document(origin, "CC-BY", convert)[0]["id"]

    def path(self, asset_id, number=None):
        asset = self.assets.read(asset_id)
        return self.assets.document_path(asset, asset["versions"][-1] if number is None else {"number": number})

    def numbers(self, asset_id):
        return [version["number"] for version in self.assets.read(asset_id)["versions"]]

    def said(self, asset_id, number=None):
        return self.library().descriptions(self.path(asset_id, number))

    def library(self):
        return self.analysis.library

    def do(self, operation, documents, state="done", parts=None, **options):
        number = self.begin({"documents": documents}, operation=operation, options=options, **({"parts": parts} if parts else {}))
        self.assertEqual(self.jobs.wait(number, seconds=60), state, self.jobs.items_page(number, "failed", None, None))
        return number

    def page(self, number):
        with self.catalogue.reading() as db:
            return analysis_results.page(db, number, None, None)

    def changes(self, number):
        return {change["field"]: change for document in self.page(number)["documents"] for change in document["changes"]}

    def decide(self, number, action, *fields, click=None):
        changes = self.changes(number)
        review = {"action_id": click or str(uuid4()), "revision": self.page(number)["revision"], "changes": [changes[each]["id"] for each in fields]}
        result = document_edits.decide(self.assets, self.library(), number, action, review)
        self.assertEqual(document_edits.decide(self.assets, self.library(), number, action, review), result)  # Sent twice.
        return result

    def edit(self, asset_id, base, *edits, item=None):
        return document_edits.publish(self.assets, self.library(), asset_id, base, list(edits), "test", None, item or str(uuid4()))


class EditorTest(DescriptionTest):
    def markup(self, body):
        """A document of its own, with this markup."""
        source = self.path(self.paper(pictures=1, tables=0))
        target = source.with_name(f"{uuid4()}.dclx")
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
            for member in old.infolist():
                image = next(name for name in old.namelist() if name.startswith("assets/"))
                new.writestr(member, f'<doclang version="0.11">{body.replace("IMAGE", image)}</doclang>' if member.filename == "document.xml" else old.read(member))
        return target

    def change(self, source, *edits):
        target = source.with_name(f"{uuid4()}.dclx")
        archive_editor.edit(source, target, document_index.build(source), list(edits))
        with zipfile.ZipFile(target) as archive:
            return target, archive.read("document.xml").decode()

    def test_the_place_of_a_description(self):
        text = "Red < blue & \"more\""
        kept = "<description>Red &lt; blue &amp; \"more\"</description>"
        for before, after in (
                ('<picture><src uri="IMAGE"/></picture>', '<picture>{}<src uri="IMAGE"/></picture>'),
                ('<picture>\n  <layer value="body"/>\n  <caption>A &gt; <bold>b</bold></caption>\n  <src uri="IMAGE"/>\n</picture>',
                 '<picture>\n  <layer value="body"/>\n  <caption>A &gt; <bold>b</bold></caption>\n  {}\n  <src uri="IMAGE"/>\n</picture>'),
                ('<picture><caption>One</caption><caption>Two</caption><summary>S</summary><src uri="IMAGE"/><text>words</text></picture>',
                 '<picture><caption>One</caption><caption>Two</caption>{}<summary>S</summary><src uri="IMAGE"/><text>words</text></picture>'),
                (f'<picture class="chart"><src uri="IMAGE"/><tabular>{CELLS}</tabular></picture>',
                 f'<picture class="chart">{{}}<src uri="IMAGE"/><tabular>{CELLS}</tabular></picture>')):
            with self.subTest(before=before):
                source = self.markup(f"<text>Caf\u00e9 \u2264 \U0001f30d</text>{before}<text><![CDATA[a > b]]></text>")
                target, markup = self.change(source, Edit("picture", 1, None, text))
                with zipfile.ZipFile(source) as archive:
                    first, image = archive.read("document.xml").decode(), next(name for name in archive.namelist() if name.startswith("assets/"))
                self.assertIn(after.format(kept).replace("IMAGE", image), markup)
                # Taken out again, it is what it was, byte for byte.
                self.assertEqual(self.change(target, Edit("picture", 1, text, None))[1], first)
                self.assertEqual(self.change(target, Edit("picture", 1, text, "Other."))[1].count("<description>"), 1)

    def test_tables_and_empty_pictures(self):
        source = self.markup(f"<picture/><table><caption>T</caption>{CELLS}</table><table>{CELLS}</table>")
        target, markup = self.change(source, Edit("table", 2, None, "Second."), Edit("table", 1, None, "First."), Edit("picture", 1, None, "None."))
        self.assertIn(f"<picture><description>None.</description></picture><table><caption>T</caption><description>First.</description>{CELLS}</table>"
                      f"<table><description>Second.</description>{CELLS}</table>", markup)
        index = document_index.build(target)
        self.assertEqual([element.description for element in index.elements if element.kind in ("picture", "table")], ["None.", "First.", "Second."])
        # The places in the document are the same, so what was found before is still there.
        self.assertEqual([(element.path, element.digest) for element in index.elements],
                         [(element.path, element.digest) for element in document_index.build(source).elements])

    def test_what_is_refused(self):
        source = self.markup('<picture><description>Old.</description><src uri="IMAGE"/></picture>')
        for wrong in (Edit("picture", 1, None, "New."), Edit("picture", 2, None, "New."), Edit("text", 1, None, "New."),
                      Edit("picture", 1, "Old.", "a\x00b"), Edit("picture", 1, "Old.", "x" * 5000)):
            with self.subTest(wrong=wrong), self.assertRaises(NotEdited):
                self.change(source, wrong)
        with mock.patch.object(archive_editor, "changed_markup", lambda markup, wanted: markup.replace(b"Old.", b"New.").replace(b"<src", b"<text>x</text><src")), \
                self.assertRaises(NotEdited):
            self.change(source, Edit("picture", 1, "Old.", "New."))

    def test_everything_else_in_the_file_is_the_same(self):
        source = self.path(self.paper())
        target, _ = self.change(source, Edit("picture", 1, None, "New."))
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(target) as new:
            self.assertEqual(old.namelist(), new.namelist())
            self.assertEqual([old.read(name) for name in old.namelist() if name != "document.xml"],
                             [new.read(name) for name in new.namelist() if name != "document.xml"])


class VersionTest(DescriptionTest):
    def test_a_version_goes_back_to_its_conversion(self):
        paper = self.paper(status="success", model=None)
        first = self.assets.read(paper)["versions"][0]
        self.assertEqual(self.edit(paper, 1, Edit("picture", 1, None, "One.")).number, 2)
        self.assertEqual(self.edit(paper, 1, Edit("table", 1, None, "Two.")).number, 3)
        asset = self.assets.read(paper)
        last = asset["versions"][-1]
        self.assertEqual(last["edited"], {"from_version": 2, "converted_version": 1, "by": "test", "job": None})
        for name in ("url", "conversion", "original_bytes", "title", "tables", "texts", "format"):
            self.assertEqual(last[name], first[name], name)
        self.assertEqual(self.said(paper), {("picture", 1): "One.", ("table", 1): "Two."})
        self.assertEqual(self.rows("SELECT count(*) FROM acquisitions")[0][0], 1)
        with self.catalogue.reading() as db:
            self.assertEqual(sources.current_digest(db, paper), "ab" * 32)
            self.assertEqual(sources.with_digest(db, "ab" * 32)["asset_id"], paper)
            with self.assertRaises(PartialNotSaved):
                keep_complete(db, paper, {"status": "partial", "original_sha256": "ab" * 32})
        self.assertEqual(self.assets.list_page("unstructured", pipeline="standard")["total"], 1)
        # Also when only the changed version is left.
        self.assets.move_to_trash(paper, 1)
        self.assertEqual(self.assets.read(paper)["origin"], asset["origin"])

    def test_nothing_new_makes_no_version(self):
        paper = self.paper()
        self.edit(paper, 1, Edit("picture", 1, None, "One."))
        done = self.edit(paper, 2, Edit("picture", 1, "One.", " One. "), Edit("picture", 2, None, None))
        self.assertEqual((done.number, done.done, len(done.unchanged), self.numbers(paper)), (None, [], 2, [1, 2]))

    def test_the_same_effect_happens_once(self):
        paper, item = self.paper(), str(uuid4())
        for _ in range(2):
            self.assertEqual(self.edit(paper, 1, Edit("picture", 1, None, "One."), item=item).number, 2)
        self.assertEqual(self.numbers(paper), [1, 2])

    def test_a_new_conversion_gets_nothing_from_before(self):
        paper = self.paper()
        self.paper()  # The same address again: version 2.
        done = self.edit(paper, 1, Edit("picture", 1, None, "One."))
        self.assertEqual((done.number, [reason for _, reason, _ in done.refused]), (None, [document_edits.CONVERTED_AGAIN]))
        self.assertEqual(self.said(paper), {})

    def test_writers_at_the_same_time(self):
        paper = self.paper(pictures=4)
        gate, out = threading.Barrier(5), {}

        def write(name, *edits):
            gate.wait()
            out[name] = self.edit(paper, 1, *edits)

        threads = [threading.Thread(target=write, args=(number, Edit("picture", number, None, f"Of {number}."))) for number in range(1, 5)]
        threads.append(threading.Thread(target=write, args=("same", Edit("picture", 1, None, "Another one."))))
        for each in threads:
            each.start()
        for each in threads:
            each.join()
        said = self.said(paper)
        self.assertEqual([said["picture", number] for number in (2, 3, 4)], ["Of 2.", "Of 3.", "Of 4."])
        # Of the two for picture 1, one is there and the other was refused.
        won, lost = (1, "same") if said["picture", 1] == "Of 1." else ("same", 1)
        self.assertEqual((len(out[won].done), len(out[lost].refused), out[lost].number), (1, 1, None))
        self.assertEqual(self.numbers(paper), [1, 2, 3, 4, 5])
        self.assertEqual(self.rows("SELECT count(*) FROM storage_operations WHERE state NOT IN ('committed', 'abandoned')")[0][0], 0)

    def test_the_document_is_in_the_trash(self):
        paper = self.paper()
        self.assets.move_to_trash(paper, 1)
        with self.assertRaisesRegex(AppError, "trash"):
            self.edit(paper, 1, Edit("picture", 1, None, "One."))

    def test_the_text_says_what_a_description_is(self):
        paper = self.paper(pictures=1)
        self.edit(paper, 1, Edit("picture", 1, None, "A red field."), Edit("table", 1, None, "Porosities."))
        text = self.library().text(self.path(paper))
        self.assertIn("[Picture 1: Figure 1. Color 1.]\n[Description of picture 1: A red field.]", text)
        self.assertIn("[Description of table 1: Porosities.]\nSample | Porosity (%)", text)
        self.assertEqual(self.library().pictures(self.path(paper))[0]["description"], "A red field.")
        self.assertEqual(self.library().tables(self.path(paper))[0]["description"], "Porosities.")
        # It is no text of the document that somebody can cite.
        with self.assertRaises(document_index.PlaceNotFound):
            self.library().index(self.path(paper)).find_quote("A red field.")


class PicturesTest(DescriptionTest):
    def colors(self, messages):
        (red, _, _), _ = picture_of(messages[1]["content"])
        return {"description": f"A field in color {red}, without anything else."}

    def test_forty_pictures_make_one_version(self):
        self.answer = self.colors
        paper = self.paper(pictures=40)
        number = self.do("describe_pictures", [paper])
        self.assertEqual((len(self.asked), self.numbers(paper)), (40, [1, 2]))
        self.assertEqual(self.said(paper), {("picture", each): f"A field in color {each}, without anything else." for each in range(1, 41)})
        [document] = self.page(number)["documents"]
        self.assertEqual((document["notes"], {change["state"] for change in document["changes"]}), ({"saved_version": 2}, {"saved"}))
        [change] = [each for each in document["changes"] if each["field"] == "picture:7"]
        self.assertEqual((change["found"][0]["method"], change["found"][0]["evidence"][0]["kind"]), ("inferred", "picture"))
        self.assertEqual(self.assets.read(paper)["versions"][-1]["edited"]["job"], number)
        text = self.asked[0][1]["content"][0]["text"]
        self.assertIn("Caption: Figure 1. Color 1.", text)
        # Again: they are all described, so nothing is asked.
        again = self.begin_or_skip([paper])
        self.assertEqual((again, len(self.asked)), ("Its pictures have descriptions already.", 40))

    def begin_or_skip(self, documents):
        number = self.prepare({"documents": documents}, operation="describe_pictures", options={})
        self.jobs.wait(number, seconds=20)
        return self.jobs.items_page(number, None, None, None)["items"][0]["reason"]

    def test_missing_and_broken_images_keep_their_numbers(self):
        paper = self.paper(pictures=5)
        asset = self.assets.read(paper)
        source = self.path(paper)
        index = document_index.build(source)
        images = [element.image for element in index.elements if element.kind == "picture"]
        broken = source.with_name("other.dclx")
        tiny = BytesIO()
        Image.new("RGB", (8, 8)).save(tiny, "PNG")
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(broken, "w") as new:
            for member in old.infolist():
                content = old.read(member)
                if member.filename == "document.xml":
                    content = content.decode().replace(f'<src uri="{images[1]}"/>', "").encode()
                elif member.filename == images[2]:
                    content = b"no image"
                elif member.filename == images[3]:
                    content = tiny.getvalue()
                if member.filename != images[1]:
                    new.writestr(member, content)

        def convert(path):
            path.write_bytes(broken.read_bytes())
            return {"title": "Broken", "texts": 1, "tables": 1, "original_sha256": "cd" * 32, "original_bytes": 1}

        other = self.assets.add_document({**asset["origin"], "key": "web:https://x.org/other", "url": "https://x.org/other"}, "", convert)[0]["id"]
        self.answer = self.colors
        number = self.do("describe_pictures", [other])
        self.assertEqual(self.said(other), {("picture", each): f"A field in color {each}, without anything else." for each in (1, 5)})
        self.assertEqual(self.page(number)["documents"][0]["notes"],
                         {"missing_images": [2], "unreadable_images": [3], "small_images": [4], "saved_version": 2})
        # One that is named is described, however small it is.
        self.do("describe_pictures", [other], parts={"kind": "picture", "numbers": [4]})
        self.assertIn(("picture", 4), self.said(other))

    def test_existing_descriptions(self):
        paper = self.paper()
        self.edit(paper, 1, Edit("picture", 1, None, "By hand."))
        self.do("describe_pictures", [paper])
        self.assertEqual((len(self.asked), self.said(paper)["picture", 1]), (1, "By hand."))
        number = self.do("describe_pictures", [paper], write="overwrite")
        self.assertEqual(self.said(paper)["picture", 1], "A plain picture of one color.")
        self.assertEqual({field: change["state"] for field, change in self.changes(number).items()}, {"picture:1": "saved", "picture:2": "unchanged"})
        # Undo gives back what was there.
        self.assertEqual(self.decide(number, "undo", "picture:1")["changed"], [])
        self.assertEqual(self.said(paper)["picture", 1], "By hand.")

    def test_undo_keeps_what_came_later(self):
        paper = self.paper()
        number = self.do("describe_pictures", [paper])
        self.edit(paper, 2, Edit("table", 1, None, "A table."), Edit("picture", 2, "A plain picture of one color.", "By hand."))
        result = self.decide(number, "undo", "picture:1", "picture:2")
        self.assertEqual((len(result["done"]), result["changed"][0]["reason"]), (1, "Somebody else changed this description meanwhile. It stays as it is."))
        self.assertEqual(self.said(paper), {("table", 1): "A table.", ("picture", 2): "By hand."})
        self.assertEqual({field: change["state"] for field, change in self.changes(number).items()}, {"picture:1": "undone", "picture:2": "saved"})
        self.assertEqual(self.assets.read(paper)["versions"][-1]["edited"], {"from_version": 3, "converted_version": 1, "by": "undo", "job": number})
        # And back again.
        self.decide(number, "reopen", "picture:1")
        self.decide(number, "accept", "picture:1")
        self.assertEqual(self.said(paper)["picture", 1], "A plain picture of one color.")

    def test_a_review_saves_nothing_before(self):
        paper = self.paper()
        number = self.do("describe_pictures", [paper], write="review")
        self.assertEqual(self.numbers(paper), [1])
        self.decide(number, "reject", "picture:2")
        self.decide(number, "accept", "picture:1")
        self.assertEqual((self.numbers(paper), list(self.said(paper))), ([1, 2], [("picture", 1)]))

    def test_converted_again_while_it_was_read(self):
        paper = self.paper()
        started = []

        def answer(_messages):
            if not started:
                started.append(self.paper())
            return {"description": "A plain picture of one color."}

        self.answer = answer
        number = self.do("describe_pictures", [paper])
        self.assertEqual((self.numbers(paper), self.said(paper)), ([1, 2], {}))
        self.assertEqual({(change["state"], change["reason"]) for change in self.changes(number).values()}, {("unsavable", document_edits.CONVERTED_AGAIN)})

    def test_a_stop_between_the_version_and_its_results(self):
        paper = self.paper()
        number = self.prepare({"documents": [paper]}, operation="describe_pictures", options={})
        self.jobs.wait(number, seconds=20)
        with mock.patch.object(analysis_results, "write_receipt", side_effect=RuntimeError("stopped")):
            self.jobs.start(number, self.jobs.read(number)["revision"])
            self.jobs.wait(number, seconds=30)
        self.assertEqual((self.numbers(paper), self.page(number)["revision"]), ([1, 2], 0))
        self.jobs.retry(number, self.jobs.read(number)["retry"])
        self.assertEqual(self.jobs.wait(number, seconds=30), "done")
        self.assertEqual((self.numbers(paper), len(self.asked)), ([1, 2], 2))
        self.assertEqual([change["state"] for change in self.changes(number).values()], ["saved", "saved"])

    def test_a_model_shows_that_it_sees(self):
        self.sees()
        papers = [self.paper("one", pictures=1), self.paper("two", pictures=1)]

        shown, made = {}, describe_pictures.test_image

        def test_image(digits):
            picture = made(digits)
            shown[picture["image"]] = digits
            return picture

        self.answer = lambda messages: self.colors(messages) if messages[0]["role"] == "system" else shown[messages[0]["content"][1]["image_url"]["url"]]
        with mock.patch.object(describe_pictures, "test_image", test_image):
            self.do("describe_pictures", papers)
        # Once for the job, or twice when both began at the same time.
        self.assertTrue(1 <= len(shown) <= 2)
        self.assertEqual([len(self.said(paper)) for paper in papers], [1, 1])

    def test_a_blind_model_stops_the_job(self):
        self.sees()
        paper = self.paper()
        self.answer = lambda messages: "I see a lovely landscape."
        number = self.prepare({"documents": [paper]}, operation="describe_pictures", options={})
        self.jobs.wait(number, seconds=20)
        self.jobs.start(number, self.jobs.read(number)["revision"])
        self.jobs.wait(number, seconds=30)
        self.assertIn("doesn't see images", json.dumps(self.jobs.read(number)))
        self.assertEqual((len(self.asked), self.numbers(paper)), (2, [1]))
        with mock.patch("earth_explorer.models.known_abilities", {("https://models.example.org/v1", "small"): {"modes": ["tools"]}}), \
                self.assertRaisesRegex(AppError, "doesn't see images"):
            self.prepare({"documents": [paper]}, operation="describe_pictures", options={})

    def test_one_picture_that_fails_keeps_no_other_back(self):
        paper = self.paper(pictures=3)

        def answer(messages):
            red = picture_of(messages[1]["content"])[0][0]
            return httpx.Response(400, json={"error": "no"}) if red == 1 else {"description": None, "why": "It is only a color."} if red == 2 else self.colors(messages)

        self.answer = answer
        number = self.do("describe_pictures", [paper])
        self.assertEqual(list(self.said(paper)), [("picture", 3)])
        changes = self.changes(number)
        self.assertEqual([changes[f"picture:{each}"]["state"] for each in (1, 2, 3)], ["none_found", "none_found", "saved"])
        self.assertIn("It is only a color.", changes["picture:2"]["reason"])

    def test_the_session_names_the_image_only(self):
        number = self.do("describe_pictures", [self.paper(pictures=1)])
        [session] = self.rows("SELECT operation_id FROM job_items WHERE job_no = ?", number)
        with self.catalogue.reading() as db:
            entries = job_sessions.read(db, session[0])["entries"]
        text = json.dumps(entries)
        self.assertNotIn("base64", text)
        self.assertRegex(text, r"picture 1 of [0-9a-f]{8}_v1, 64 x 48 pixels, image/png, SHA-256 [0-9a-f]{64}")


class TablesTest(DescriptionTest):
    def test_a_table_with_its_numbers(self):
        self.answer = lambda messages: {"description": "Porosity in % of the samples A1, B2 and C3: highest in C3 with 31.0, then A1 with 12.5 ± 0.3."}
        paper = self.paper(pictures=0)
        number = self.do("describe_tables", [paper])
        self.assertIn("C3 with 31.0", self.said(paper)["table", 1])
        self.assertIn("r2 | c1: A1 | c2: 12.5 ± 0.3", self.asked[0][1]["content"])
        [change] = self.changes(number).values()
        self.assertEqual((change["state"], change["found"][0]["evidence"][0]["excerpt"]), ("saved", "Sample"))
        self.decide(number, "undo", "table:1")
        with zipfile.ZipFile(self.path(paper, 1)) as first, zipfile.ZipFile(self.path(paper)) as last:
            self.assertEqual(first.read("document.xml"), last.read("document.xml"))

    def test_invented_numbers_are_left_out(self):
        self.answer = lambda messages: {"description": "It gives the porosity of samples. The average is 16.4 %. C3 has 31.0."}
        paper = self.paper(pictures=0)
        self.do("describe_tables", [paper])
        self.assertIn("16.4 is not printed in the table", self.asked[1][-1]["content"])
        self.assertEqual(self.said(paper)["table", 1], "It gives the porosity of samples. C3 has 31.0.")

    def test_the_highest_and_the_lowest(self):
        rows = [["Well", "Rock", "Depth (m)", "Porosity"], ["K1", "sand", "1,240", "12.5 ± 0.3"], ["K2", "clay 2", "2,310", "<5"], ["L7", "sand", "880", "31.4"],
                ["L8", "sand", "880", "7.0"]]
        index = document_index.build(self.path(self.paper(pictures=0, rows=rows)))
        self.assertEqual(describe_tables.extremes(describe_tables.pieces(index, 1)), [
            "Depth (m): highest 2,310 (K2)", "Depth (m): lowest 880 (L7, L8)", "Porosity: highest 31.4 (L7)", "Porosity: lowest <5 (K2)"])
        # Nobody knows whether these are the lowest or the highest.
        rows = [["Well", "A", "B", "C"], ["K1", "3", "3", "3"], ["K2", "<5", ">2", "1–9"], ["K3", "4", "4", "4"], ["K4", "8", "8", "8"]]
        index = document_index.build(self.path(self.paper("other", pictures=0, rows=rows)))
        self.assertEqual(describe_tables.extremes(describe_tables.pieces(index, 1)), ["A: highest 8 (K4)", "B: lowest 3 (K1)"])

    def test_characters_that_nobody_sees_are_left_out(self):
        self.assertEqual(describe_pictures.description_of({"description": "The town of Ard\u200bale\u00ad is there."}), ("The town of Ardale is there.", None))

    def test_a_long_table_is_read_whole(self):
        rows = [["Sample", "Remark"], *([f"S{number:04}", "word " * 60] for number in range(1, 200))]
        seen = []

        def answer(messages):
            text = messages[1]["content"]
            if "Part 1:" in text:
                return {"description": f"The whole table, from {text.count('Part ')} parts."[:200].replace(str(text.count("Part ")), "all")}
            seen.extend(line for line in text.split("\n") if "S0" in line)
            self.assertIn("c1: Sample", text)
            return {"description": "Samples with a remark for each of them."}

        self.answer = answer
        paper = self.paper(pictures=0, rows=rows)
        self.do("describe_tables", [paper])
        self.assertEqual(len(set(seen)), 199)
        self.assertEqual((self.said(paper), self.numbers(paper)), ({("table", 1): "The whole table, from all parts."}, [1, 2]))

    def test_pictures_and_tables_at_the_same_time(self):
        self.answer = lambda messages: {"description": "It is described well enough."}
        paper = self.paper(pictures=3, tables=2)
        numbers = [self.begin({"documents": [paper]}, operation=name, options={}) for name in ("describe_pictures", "describe_tables")]
        self.assertEqual([self.jobs.wait(number, seconds=60) for number in numbers], ["done", "done"])
        self.assertEqual((len(self.said(paper)), self.numbers(paper)), (5, [1, 2, 3]))


del AnalysisTest
