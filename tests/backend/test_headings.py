"""The levels of headings: the contents of a document, the change of the DCLX file, the rules for a tree, and the analysis
that repairs them, with a part of it accepted and all of it undone (contents.py, archive_editor.py, document_edits.py,
repair_headings.py). The model is made up."""

import asyncio
import json
import re
import zipfile
from unittest import mock
from uuid import uuid4

from earth_explorer import analysis_operations, archive_editor, document_edits, document_index, repair_headings, tools
from earth_explorer.archive_editor import Edit, NotEdited
from earth_explorer.contents import contents, jumps, parents
from earth_explorer.document_index import Element
from earth_explorer.documents import DocumentError
from earth_explorer.settings import AppError
from test_descriptions import DescriptionTest

ASKED = re.compile(r"^h(\d+) \| p\d+ \| now (\d+) \| (.*?) \| (.*)$", re.MULTILINE)


def chapters(count):
    """The headings of a book: 1, 1.1, 1.1.1, Notes, 1.2, Notes and so on, with their right levels."""
    found = [("A made-up book", 1), ("Contents", 2)]
    for one in range(1, count + 1):
        found += [(f"{one} Chapter {one}", 2), (f"{one}.1 First part", 3), (f"{one}.1.1 Detail", 4), ("Notes", 5), (f"{one}.2 Second part", 3), ("Notes", 4)]
    return [*found, ("References", 2)]


class HeadingTest(DescriptionTest):
    def setUp(self):
        super().setUp()
        analysis_operations.install(repair_headings.OPERATION)

    def book(self, headings, name="book", texts=True, before=None):
        """A document with these headings and their levels in DocLang."""
        from docling_core.types.doc import DocItemLabel, DoclingDocument

        def convert(path):
            document = DoclingDocument(name=name)
            if before:
                document.add_text(label=DocItemLabel.TEXT, text=before)
            for place, (text, level) in enumerate(headings, 1):
                document.add_title(text) if level == 1 else document.add_heading(text, level=level - 1)
                if texts:
                    document.add_text(label=DocItemLabel.TEXT, text=f"What {text} says, in words of its own: {place}. Contents: 1 Chapter 1 ... 5")
            document.save_as_doclang_archive(path)
            return {"title": name, "texts": 1, "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 9}

        origin = {"type": "web", "key": f"web:https://x.org/{name}", "url": f"https://x.org/{name}"}
        return self.assets.add_document(origin, "CC-BY", convert)[0]["id"]

    def levels(self, asset_id, number=None):
        return [each["level"] for each in self.library().contents(self.path(asset_id, number))]

    def markup_of(self, asset_id, number=None):
        with zipfile.ZipFile(self.path(asset_id, number)) as archive:
            return archive.read("document.xml")

    def knows(self, right):
        """A model that gives the headings of right their levels."""
        def answer(messages):
            if "how it is built" in messages[0]["content"]:
                return {"plan": "Chapters have level 2, and their parts level 3."}
            asked = messages[1]["content"].rpartition("Give the levels of these")[2]
            return {"levels": {f"h{number}": right[int(number) - 1][1] for number, *_ in ASKED.findall(asked)}, "unsure": {}}
        self.answer = answer


class ContentsTest(HeadingTest):
    def test_the_tree(self):
        self.assertEqual(parents([1, 2, 3, 3, 2, 4, 3, 1]), [None, 0, 1, 1, 0, 4, 4, None])
        self.assertEqual(parents([3, 2, 3]), [None, None, 1])
        self.assertEqual(jumps([2, 4, 5, 2, 3, 5]), {1, 5})
        found = self.library().contents(self.path(self.book(chapters(20))))
        self.assertEqual(len(found), 123)
        last = found[-2]
        self.assertEqual((last["text"], last["level"], found[last["parent"] - 1]["text"], found[-1]["parent"]), ("Notes", 4, "20.2 Second part", 1))

    def test_the_text_of_a_section(self):
        path = self.path(self.book(chapters(12)))
        section = self.library().section(path, 70)  # Far beyond the outline of 60 headings.
        self.assertEqual(section["title"], self.library().contents(path)[69]["text"])
        chapter = next(each["heading"] for each in self.library().contents(path) if each["text"] == "11 Chapter 11")
        text = self.library().section(path, chapter)["text"]
        self.assertTrue(text.startswith("## 11 Chapter 11\n"))
        self.assertIn("11.2 Second part", text)
        self.assertNotIn("Chapter 12", text)
        for wrong in (0, 76, "1", None, True):
            with self.subTest(wrong=wrong), self.assertRaises(DocumentError):
                self.library().section(path, wrong)

    def test_a_section_before_the_title(self):
        paper = self.book([("Cover", 2), ("The title", 1), ("One", 2)])
        self.assertNotIn("Cover", self.library().text(self.path(paper)))
        self.assertIn("What Cover says", self.library().section(self.path(paper), 1)["text"])

    def test_the_chat_reads_all_headings_and_one_section(self):
        paper = self.book(chapters(40))
        box = tools.Toolbox(None, None, self.assets)
        document = f"{paper[:8]}_v1"

        def read(**arguments):
            return asyncio.run(tools.read_document(box, {"document": document, **arguments}, None))[0]

        first, second = read(contents=1), read(contents=2)
        self.assertEqual((first["headings"], first["pages"], len(first["contents"]), len(second["contents"])), (243, 2, 200, 43))
        line = second["contents"][-3]
        self.assertRegex(line, r"^    e\d+ p1 40\.2 Second part$")
        section = read(section=line.split()[0])
        self.assertIn("What 40.2 Second part says", section["text"])
        for wrong in ({"contents": 3}, {"contents": "1"}, {"section": "e2"}, {"section": "h1"}, {"section": line.split()[0], "part": 9}):
            with self.subTest(wrong=wrong), self.assertRaises(tools.ToolError):
                read(**wrong)
        asset = self.assets.read(paper)
        about = tools.describe_document(box, asset, asset["versions"][-1], 100)
        self.assertEqual(len(about["outline"]), 60)
        self.assertIn("contents", about["outline_note"])


class LevelTest(HeadingTest):
    def change(self, paper, *edits):
        source = self.path(paper)
        target = source.with_name(f"{uuid4()}.dclx")
        archive_editor.edit(source, target, document_index.build(source), list(edits))
        return target

    def test_only_the_level_changes(self):
        paper = self.book([("Title", 1), ("One", 2), ("A < B & \"C\"", 2), ("Two", 2)])
        before = self.markup_of(paper)
        done = self.edit(paper, 1, Edit("heading", 3, 2, 3))
        self.assertEqual((done.number, self.levels(paper)), (2, [1, 2, 3, 2]))
        after = self.markup_of(paper)
        self.assertEqual(len(before), len(after))
        self.assertEqual([(one, other) for one, other in zip(before, after) if one != other], [(ord("2"), ord("3"))])
        # The places are the same, so evidence still opens, and the tree is another one.
        old, new = (document_index.build(self.path(paper, number)) for number in (1, 2))
        self.assertEqual([(each.path, each.digest) for each in old.elements], [(each.path, each.digest) for each in new.elements])
        self.assertEqual([each["parent"] for each in contents(new)], [None, 1, 2, 1])
        self.assertIn("\n### A < B", self.library().text(self.path(paper)))
        self.edit(paper, 2, Edit("heading", 3, 3, 2))
        self.assertEqual(self.markup_of(paper), before)
        self.assertEqual(self.rows("SELECT kind, item_number, before, after FROM document_edit_changes WHERE number = 2")[0][:], ("heading", 3, "2", "3"))

    def test_levels_without_the_attribute_and_other_quotes(self):
        paper = self.book([("Title", 1), ("One", 2)])
        source = self.path(paper)
        other = source.with_name("other.dclx")
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(other, "w") as new:
            for member in old.infolist():
                new.writestr(member, b'<doclang version="0.11"><heading>T</heading><heading\n level = \'2\' >O</heading><heading level="2"/></doclang>'
                             if member.filename == "document.xml" else old.read(member))
        index, target = document_index.build(other), source.with_name("target.dclx")
        archive_editor.edit(other, target, index, [Edit("heading", 1, 1, 2), Edit("heading", 2, 2, 3)])
        with zipfile.ZipFile(target) as archive:
            self.assertIn(b'<heading level="2">T</heading><heading\n level="3" >O</heading><heading level="2"/>', archive.read("document.xml"))

    def test_what_is_refused(self):
        paper = self.book([("Title", 1), ("One", 2)])
        for wrong in (Edit("heading", 2, 3, 4), Edit("heading", 3, 2, 3), Edit("heading", 0, 2, 3), Edit("heading", 2, 2, 0), Edit("heading", 2, 2, 10),
                      Edit("heading", 2, 2, "3"), Edit("heading", 2, 2, None), Edit("heading", 2, 2, True)):
            with self.subTest(wrong=wrong), self.assertRaises(NotEdited):
                self.change(paper, wrong)
        with mock.patch.object(archive_editor, "changed_markup", lambda markup, wanted: markup.replace(b">One", b">Two").replace(b'level="2"', b'level="3"')), \
                self.assertRaises(NotEdited):
            self.change(paper, Edit("heading", 2, 2, 3))

    def test_a_title_can_come_and_go(self):
        paper = self.book([("Title", 2), ("One", 2)])
        text = self.library().text(self.path(paper))
        self.edit(paper, 1, Edit("heading", 1, 2, 1))
        self.assertEqual(self.levels(paper), [1, 2])
        self.assertEqual(self.library().text(self.path(paper)), text.replace("## Title", "# Title", 1))

    def test_levels_that_need_others(self):
        paper = self.book([("Title", 1), ("One", 2), ("Two", 2), ("Three", 2), ("Four", 2)])
        done = self.edit(paper, 1, Edit("heading", 4, 2, 4))
        self.assertEqual((done.number, len(done.refused)), (None, 1))
        self.assertIn("“Three” would then be on level 4, right after “Two” on level 2", done.refused[0][1])
        self.assertEqual(self.edit(paper, 1, Edit("heading", 4, 2, 4), Edit("heading", 3, 2, 3)).number, 2)
        # The one before it can't leave it alone either.
        done = self.edit(paper, 2, Edit("heading", 3, 3, 2))
        self.assertEqual((done.number, self.levels(paper)), (None, [1, 2, 3, 4, 2]))

    def test_descriptions_and_levels_in_one_file(self):
        paper = self.paper(pictures=1)
        self.edit(paper, 1, Edit("picture", 1, None, "Red."))
        self.edit(paper, 1, Edit("heading", 1, 1, 2))
        self.assertEqual((self.said(paper), self.levels(paper)), ({("picture", 1): "Red."}, [2]))


class RulesTest(HeadingTest):
    def settle(self, headings, wanted, title=None):
        elements = [Element(place, "heading", f"p{place}", text, level=2) for place, text in enumerate(headings, 1)]
        return repair_headings.settled(elements, title, wanted)

    def test_numbers(self):
        for text, number in (("3.1 Data", ("3", "1")), ("3.1. Data", ("3", "1")), ("Appendix B", ("B",)), ("A.2 More", ("A", "2")), ("1.0 Start", ("1",)),
                             ("2023 was dry", None), ("Data 3.1", None), ("3D models", None), ("Chapter 4: Rocks", ("4",)), ("10) End", ("10",)), ("", None)):
            with self.subTest(text=text):
                self.assertEqual(repair_headings.number_of(text), number)

    def test_numbers_win(self):
        levels, why = self.settle(["1 One", "1.1 A", "1.2 B", "Aside", "1.2.1 C", "2 Two", "2.1 D"], [2, 2, 2, 3, 2, 2, 2])
        self.assertEqual(levels, [2, 3, 3, 3, 4, 2, 3])
        self.assertEqual(sorted(why), [1, 2, 4, 6])
        self.assertIn("right below “1 One”", why[1])

    def test_numbers_that_say_nothing(self):
        # No parent, no order: 2.5 is a value, and an annex starts again.
        self.assertEqual(self.settle(["2 Two", "2.5 times more", "Next"], [2, 2, 2])[0], [2, 2, 2])
        self.assertEqual(self.settle(["1 One", "1.1 A", "Annex", "1 One", "1.1 A"], [2, 3, 2, 3, 4])[0], [2, 3, 2, 3, 4])

    def test_jumps_titles_and_repeated_headings(self):
        self.assertEqual(self.settle(["A", "B", "C"], [4, 4, 7])[0], [2, 3, 4])
        self.assertEqual(self.settle(["A", "B", "b", "C"], [1, 1, 3, 2])[0], [2, 2, 2, 2])
        self.assertEqual(self.settle(["A", "B"], [1, 1], title=0)[0], [1, 2])


class RepairTest(HeadingTest):
    RIGHT = chapters(20)

    def flat(self, **more):
        return self.book([(text, 2) for text, _ in self.RIGHT], **more)

    def test_more_than_sixty_headings(self):
        self.knows(self.RIGHT)
        paper = self.flat()
        texts = [each.text for each in self.library().index(self.path(paper)).elements]
        number = self.do("repair_headings", [paper])
        self.assertEqual(self.levels(paper), [level for _, level in self.RIGHT])
        self.assertEqual((self.numbers(paper), self.levels(paper, 1)), ([1, 2], [2] * 123))
        self.assertEqual([each.text for each in self.library().index(self.path(paper)).elements], texts)
        # A plan, and two parts. The second goes on from the first.
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(self.asked[0][1]["content"].count(" | now 2 | "), 123)
        second = self.asked[2][1]["content"]
        self.assertIn("Chapters have level 2, and their parts level 3.", second)
        self.assertIn(f"h80 | p1 | settled: level {self.RIGHT[79][1]} | {self.RIGHT[79][0]}", second)
        self.assertIn("h1 | p1 | settled: level 1 | A made-up book", second)
        [document] = self.page(number)["documents"]
        changed = sum(level != 2 for _, level in self.RIGHT)
        self.assertEqual(document["notes"], {"headings": 123, "changed_headings": changed, "saved_version": 2})
        self.assertEqual(self.assets.read(paper)["versions"][-1]["edited"]["by"], "repair_headings")
        change = self.changes(number)["heading:4"]
        self.assertEqual((change["before"], change["after"], change["state"], change["found"][0]["evidence"][0]["excerpt"]), (2, 3, "saved", "1.1 First part"))
        shown = document_edits.headings(self.assets, self.library(), number, 1)
        self.assertEqual((len(shown["headings"]), shown["headings"][3]["level"], shown["headings"][3]["change"]["level"]), (123, 2, 3))
        # Again: all is right, and nothing new is made.
        again = self.do("repair_headings", [paper])
        self.assertEqual((self.changes(again)["headings"]["state"], self.numbers(paper)), ("unchanged", [1, 2]))
        # Undone in one click, the file is what it was.
        self.decide(number, "undo", *self.changes(number))
        self.assertEqual((self.levels(paper), self.markup_of(paper)), ([2] * 123, self.markup_of(paper, 1)))

    def test_a_part_is_accepted(self):
        right = [("Title", 1), ("One", 2), ("Two", 3), ("Three", 4), ("Four", 2), ("Five", 3)]
        self.knows(right)
        paper = self.book([(text, 1 if text == "Title" else 2) for text, _ in right])
        number = self.do("repair_headings", [paper], write="review")
        self.assertEqual((self.numbers(paper), {each["state"] for each in self.changes(number).values()}), ([1], {"pending"}))
        done = self.decide(number, "accept", "heading:4", "heading:6")
        self.assertEqual((self.levels(paper), len(done["done"]), len(done["changed"])), ([1, 2, 2, 2, 2, 3], 1, 1))
        self.assertIn("Accept the changes of the headings around it too.", done["changed"][0]["reason"])
        waiting = self.changes(number)["heading:4"]
        self.assertEqual((waiting["state"], waiting["reason"]), ("pending", done["changed"][0]["reason"]))
        self.decide(number, "accept", "heading:3", "heading:4")
        self.assertEqual((self.levels(paper), self.numbers(paper)), ([1, 2, 3, 4, 2, 3], [1, 2, 3]))
        # Undo always works, also when it leaves a gap.
        self.decide(number, "undo", "heading:3")
        self.assertEqual(self.levels(paper), [1, 2, 2, 4, 2, 3])

    def test_a_wrong_answer_is_asked_for_again_and_then_set_right(self):
        paper = self.book([("Title", 1), ("1 One", 2), ("1.1 A", 2), ("Loose", 2)])
        self.answer = lambda messages: {"levels": {"h1": 1, "h2": 2, "h3": 2, "h4": 3}, "unsure": {"h4": "It could be next to 1."}}
        number = self.do("repair_headings", [paper])
        self.assertEqual((len(self.asked), self.levels(paper)), (2, [1, 2, 3, 3]))
        self.assertIn("h3 got level 2. Its number puts it right below “1 One”.", self.asked[1][-1]["content"])
        reasons = {name: change["reason"] for name, change in self.changes(number).items()}
        self.assertEqual(reasons, {"heading:3": "Its number puts it right below “1 One”.", "heading:4": "The model was unsure: It could be next to 1."})

    def test_answers_that_cant_be_used(self):
        paper = self.book([("Title", 1), ("One", 2)])
        for wrong in ({"levels": {"h1": 1}}, {"levels": {"h1": 1, "h2": 2, "h3": 2}}, {"levels": {"h1": 1, "h2": "2"}}, {"levels": {"h1": 1, "h2": 99}}, {"levels": []}, []):
            with self.subTest(wrong=wrong):
                self.answer = lambda messages: wrong
                self.do("repair_headings", [paper], state="failed")
                self.assertEqual(self.numbers(paper), [1])

    def test_a_cover_before_the_title_stays(self):
        self.knows([("The title", 1), ("One", 2)])
        paper = self.book([("The title", 2), ("One", 2)], before="Words on the cover.")
        self.do("repair_headings", [paper])
        self.assertEqual(self.levels(paper), [2, 2])
        self.assertIn("Words on the cover.", self.library().text(self.path(paper)))

    def test_nothing_to_order(self):
        none, one = self.book([], name="none", before="Only text."), self.book([("Title", 1)], name="one")
        number = self.prepare({"documents": [none, one]}, operation="repair_headings", options={})
        self.jobs.wait(number, seconds=20)
        reasons = [item["reason"] for item in self.jobs.items_page(number, None, None, None)["items"]]
        self.assertIn("convert it again", reasons[0])
        self.assertEqual(reasons[1], "It has only one heading.")

    def test_somebody_else_was_first(self):
        right = [("Title", 1), ("One", 2), ("Two", 3)]
        self.knows(right)
        paper = self.book([("Title", 1), ("One", 2), ("Two", 2)])
        number = self.do("repair_headings", [paper], write="review")
        self.edit(paper, 1, Edit("heading", 3, 2, 3))
        self.edit(paper, 2, Edit("heading", 3, 3, 2))
        self.assertEqual(self.decide(number, "accept", "heading:3")["changed"], [])
        self.book([("Title", 1), ("One", 2), ("Two", 2)])  # Converted again.
        done = self.decide(number, "undo", "heading:3")
        self.assertEqual(done["changed"][0]["reason"], document_edits.CONVERTED_AGAIN)

    def test_the_version_is_in_the_trash(self):
        self.knows([("Title", 1), ("One", 2), ("Two", 3)])
        paper = self.book([("Title", 1), ("One", 2), ("Two", 2)])
        number = self.do("repair_headings", [paper])
        self.assets.move_to_trash(paper, 1)
        with self.assertRaisesRegex(AppError, "trash"):
            document_edits.headings(self.assets, self.library(), number, 1)
