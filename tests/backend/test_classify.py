"""The classes of pictures and the types of documents: the label in the DCLX file, pictures that have a class, classifying
again, Undo, and the list of types (classify_pictures.py, classify_types.py, document_types.py). The model is made up."""

import re

import httpx
from PIL import Image

from earth_explorer import analysis_operations, analysis_results, archive_editor, classify_pictures, classify_types, document_index, document_metadata, document_types
from earth_explorer.archive_editor import Edit, NotEdited
import test_descriptions
from test_descriptions import picture_of

ARTICLE = "Research, Academic & Intellectual Property › Academic Literature › Journal Article"


class ClassTest(test_descriptions.DescriptionTest):
    def setUp(self):
        super().setUp()
        for each in (classify_pictures, classify_types):
            analysis_operations.install(each.OPERATION)
        self.answer = lambda messages: {"class": "line_chart"}

    def classes(self, asset_id, number=None):
        index = document_index.build(self.path(asset_id, number))
        return [element.label for element in index.elements if element.kind == "picture"]

    def reason(self, operation, documents, **options):
        number = self.prepare({"documents": documents}, operation=operation, options=options)
        self.jobs.wait(number, seconds=20)
        return self.jobs.items_page(number, None, None, None)["items"][0]["reason"]

    # The file

    def test_the_place_of_a_class(self):
        markup, change = (getattr(test_descriptions.EditorTest, name).__get__(self) for name in ("markup", "change"))
        for before, after in (
                ('<picture><src uri="IMAGE"/></picture>', '<picture>{}<src uri="IMAGE"/></picture>'),
                ('<picture>\n  <layer value="body"/>\n  <caption>A</caption>\n  <description>D</description>\n  <src uri="IMAGE"/>\n</picture>',
                 '<picture>\n  {}\n  <layer value="body"/>\n  <caption>A</caption>\n  <description>D</description>\n  <src uri="IMAGE"/>\n</picture>')):
            with self.subTest(before=before):
                source = markup(f"<text>Before</text>{before}")
                target, changed = change(source, Edit("class", 1, None, "map"))
                image = re.search(r"assets/[^\"]+", changed)[0]
                self.assertIn(after.format('<label value="map"/>').replace("IMAGE", image), changed)
                self.assertEqual(document_index.build(target).elements[1].label, "map")
                # Changed in its place, and taken out again byte for byte.
                self.assertIn('<label value="logo"/>', change(target, Edit("class", 1, "map", "logo"))[1])
                self.assertEqual(change(target, Edit("class", 1, "map", None))[1], f'<doclang version="0.11"><text>Before</text>{before}</doclang>'.replace("IMAGE", image))
        source = markup('<picture><label value="undefined"/><src uri="IMAGE"/></picture><picture/>')
        self.assertEqual([element.label for element in document_index.build(source).elements], [None, None])
        _, changed = change(source, Edit("class", 1, None, "map"), Edit("class", 2, None, "logo"))
        self.assertIn('<picture><label value="map"/><src', changed)
        self.assertIn('<picture><label value="logo"/></picture>', changed)
        for wrong in (Edit("class", 1, "map", "logo"), Edit("class", 3, None, "logo"), Edit("class", 1, None, 'a"/><b'), Edit("class", 1, None, "")):
            with self.subTest(wrong=wrong), self.assertRaises(NotEdited):
                change(source, wrong)

    def test_the_classes_are_those_of_docling(self):
        from docling_core.types.doc.labels import PictureClassificationLabel

        self.assertEqual(set(classify_pictures.CLASSES) - {label.value for label in PictureClassificationLabel}, {"infographic", "illustration"})
        self.assertTrue(all(archive_editor.CLASS_NAME.fullmatch(name) for name in classify_pictures.CLASSES))

    # Pictures

    def test_pictures_get_a_class_in_one_new_version(self):
        self.answer = lambda messages: {"class": ["Line chart", "geographical-map", "logo"][picture_of(messages[1]["content"])[0][0] - 1]}
        paper = self.paper(pictures=3)
        number = self.do("classify_pictures", [paper])
        self.assertEqual((self.classes(paper), self.numbers(paper)), (["line_chart", "geographical_map", "logo"], [1, 2]))
        self.assertEqual([each["labels"] for each in self.library().pictures(self.path(paper))], [["line_chart"], ["geographical_map"], ["logo"]])
        changes = self.changes(number)
        self.assertEqual({field: (change["state"], change["after"]) for field, change in changes.items()},
                         {"class:1": ("saved", "line_chart"), "class:2": ("saved", "geographical_map"), "class:3": ("saved", "logo")})
        self.assertEqual(changes["class:2"]["found"][0]["evidence"][0]["kind"], "picture")
        self.assertEqual(self.assets.read(paper)["versions"][-1]["edited"]["by"], "classify_pictures")
        self.assertEqual(self.decide(number, "undo", "class:1", "class:3")["changed"], [])
        self.assertEqual(self.classes(paper), [None, "geographical_map", None])

    def test_those_with_a_class_are_skipped_unless_asked_again(self):
        paper = self.paper(pictures=3)
        self.edit(paper, 1, Edit("class", 2, None, "map"))
        number = self.do("classify_pictures", [paper])
        self.assertEqual((len(self.asked), self.classes(paper)), (2, ["line_chart", "map", "line_chart"]))
        self.assertEqual(self.page(number)["documents"][0]["notes"], {"classified_before": [2], "saved_version": 3})
        # Nothing is left, also when they are named or the results are to be reviewed.
        self.assertEqual(self.reason("classify_pictures", [paper]), "Its pictures have a class already.")
        self.assertEqual(self.reason("classify_pictures", [paper], write="review"), "Its pictures have a class already.")
        self.answer = lambda messages: {"class": "logo"}
        number = self.do("classify_pictures", [paper], again=True, write="review")
        self.assertEqual((len(self.asked), self.classes(paper)), (5, ["line_chart", "map", "line_chart"]))
        self.decide(number, "accept", "class:2")
        self.assertEqual(self.classes(paper), ["line_chart", "logo", "line_chart"])
        self.do("classify_pictures", [paper], again=True, parts={"kind": "picture", "numbers": [1]})
        self.assertEqual((len(self.asked), self.classes(paper)), (6, ["logo", "logo", "line_chart"]))

    def test_the_same_image_is_asked_about_once(self):
        from docling_core.types.doc import DocItemLabel, DoclingDocument
        from docling_core.types.doc.document import ImageRef

        def convert(path):
            document = DoclingDocument(name="Logos")
            document.add_text(label=DocItemLabel.TEXT, text="Words")
            for red in (9, 1, 9, 9):
                document.add_picture(image=ImageRef.from_pil(Image.new("RGB", (64, 48), (red, 0, 0)), dpi=72))
            document.save_as_doclang_archive(path)
            return {"title": "Logos", "texts": 1, "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

        paper = self.assets.add_document({"type": "web", "key": "web:https://x.org/logos", "url": "https://x.org/logos"}, "", convert)[0]["id"]
        self.answer = lambda messages: {"class": "logo" if picture_of(messages[1]["content"])[0][0] == 9 else "icon"}
        number = self.do("classify_pictures", [paper])
        self.assertEqual((len(self.asked), self.classes(paper), len(self.changes(number))), (2, ["logo", "icon", "logo", "logo"], 4))

    def test_an_unknown_class_is_asked_for_again_and_one_failure_keeps_no_other_back(self):
        def answer(messages):
            red = picture_of(messages[1]["content"])[0][0]
            if red == 1:
                return httpx.Response(400, json={"error": "no"})
            return {"class": None, "why": "It is black."} if red == 2 else {"class": "painting"} if len(messages) == 2 else {"class": "illustration"}

        self.answer = answer
        paper = self.paper(pictures=3)
        changes = self.changes(self.do("classify_pictures", [paper]))
        self.assertEqual(self.classes(paper), [None, None, "illustration"])
        self.assertEqual([changes[f"class:{each}"]["state"] for each in (1, 2, 3)], ["none_found", "none_found", "saved"])
        self.assertIn("It is black.", changes["class:2"]["reason"])

    def test_classes_and_descriptions_at_the_same_time(self):
        self.answer = lambda messages: {"description": "It is described well enough.", "class": "logo"}
        paper = self.paper(pictures=6, tables=2)
        numbers = [self.begin({"documents": [paper]}, operation=name, options={}) for name in ("describe_pictures", "classify_pictures", "describe_tables")]
        self.assertEqual([self.jobs.wait(number, seconds=60) for number in numbers], ["done"] * 3)
        self.assertEqual((len(self.said(paper)), self.classes(paper), self.numbers(paper)), (8, ["logo"] * 6, [1, 2, 3, 4]))
        self.assertLessEqual(self.server.most, self.speed.agents)

    # Documents

    def type_of(self, paper):
        with self.catalogue.reading() as db:
            return document_metadata.read(db, [paper]).get(paper, {}).get("document_type")

    def says(self, name="research.literature.journal_article", quote="After it all."):
        return lambda messages: {"type": name, "why": "It says so.", "at": [re.search(rf"(e\d+)\W+{re.escape(quote)}", messages[1]["content"])[1]], "quote": quote}

    def test_a_document_gets_its_type_with_the_words_that_show_it(self):
        paper = self.paper()
        self.answer = self.says()
        number = self.do("classify_types", [paper])
        self.assertEqual((self.type_of(paper), self.numbers(paper)), (ARTICLE, [1]))
        [change] = self.changes(number).values()
        self.assertEqual((change["field"], change["state"], change["reason"], change["found"][0]["evidence"][0]["excerpt"]),
                         ("document_type", "saved", "It says so.", "After it all."))
        # It has one now, so nothing is asked, unless the user wants it again.
        self.assertEqual(self.reason("classify_types", [paper]), "It has a type already.")
        self.answer = self.says("reports.event")
        number = self.do("classify_types", [paper], write="overwrite")
        self.assertEqual(self.type_of(paper), "Reports, Audits & Analytics › Operational & Event Reports")
        with self.catalogue.reading() as db:
            page = analysis_results.page(db, number, None, None)
        analysis_results.decide(self.catalogue, number, "undo", {
            "action_id": "11111111-1111-4111-8111-111111111111", "revision": page["revision"], "changes": [page["documents"][0]["changes"][0]["id"]]})
        self.assertEqual(self.type_of(paper), ARTICLE)

    def test_a_type_that_the_user_typed_stays(self):
        paper = self.paper()
        document_metadata.change(self.catalogue, f"{paper[:8]}_v1", {"document_type": "Field notes"}, set_by="user")
        self.assertEqual(self.reason("classify_types", [paper], write="overwrite"), "You typed its type, which stays.")
        self.assertEqual((self.type_of(paper), self.asked), ("Field notes", []))

    def test_a_type_that_is_not_in_the_list_or_not_known(self):
        paper = self.paper()
        self.answer = lambda messages: {"type": "article", "why": ""} if len(messages) == 2 else {"type": None, "why": "It has hardly any text."}
        [change] = self.changes(self.do("classify_types", [paper])).values()
        self.assertEqual((change["state"], change["reason"], self.type_of(paper), len(self.asked)), ("none_found", "It has hardly any text.", None, 2))
        self.assertIn("article is not in the list", self.asked[1][-1]["content"])

    def test_the_list_of_types(self):
        places = document_types.PLACES
        self.assertEqual(places["research.literature.journal_article"].path, ARTICLE)
        self.assertEqual(sum(place.depth == 1 for place in places.values()), 10)
        self.assertEqual(len({place.path for place in places.values()}), len(places))
        lines = [line for line in document_types.REGISTRY.splitlines() if line.strip()]
        self.assertEqual(len(places), len(lines))
        for name, place in places.items():
            self.assertRegex(name, r"^[a-z_]+(\.[a-z_]+){0,2}$")
            self.assertEqual((name.count(".") + 1, document_metadata.checked("document_type", place.path)), (place.depth, place.path))
            self.assertTrue(place.depth == 3 or any(other.startswith(f"{name}.") for other in places), name)
