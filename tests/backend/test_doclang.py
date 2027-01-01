"""The native engine of DocLang in the app (doclang_io.py): that it is there, which versions of DocLang
are read, the limits of an archive, its original and its images."""

import hashlib
import tempfile
import types
import unittest
import warnings
import zipfile
from io import BytesIO
from pathlib import Path
from unittest import mock
from uuid import uuid4

from PIL import Image as Picture

from earth_explorer import archive_editor, doclang_io, document_index, repair_headings
from earth_explorer.archive_editor import Edit, NotEdited
from earth_explorer.converter import ConversionError, extract_original, file_name_of, original_in
from earth_explorer.doclang_io import Archive, Unreadable
from earth_explorer.documents import Library, source_headings
from earth_explorer.settings import AppError

BODY = ('<heading>Rocks</heading><text>Sand <bold>and</bold> clay.</text><table><ched/>Well<ched/>Depth<nl/><fcel/>W1<fcel/>10<nl/></table>'
        '<list><ldiv/>one<ldiv/>two</list>')


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def archive(self, name, markup, **files):
        path = self.folder / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("document.xml", markup)
            for each, content in files.items():
                archive.writestr(each, content)
        return path


class EngineTest(unittest.TestCase):
    def test_an_environment_without_the_engine_says_what_to_do(self):
        doclang_io.check_engine()
        with tempfile.TemporaryDirectory() as folder:
            # As the doclang 0.12.0 on PyPI: the package is there, without the engine.
            for found in (None, types.SimpleNamespace(submodule_search_locations=[folder])):
                with mock.patch("importlib.util.find_spec", return_value=found), self.assertRaisesRegex(AppError, "npm run setup"):
                    doclang_io.check_engine()


class VersionTest(Folder):
    def test_every_version_that_is_read_gives_the_same(self):
        found = []
        for version in document_index.DOCLANG_VERSIONS:
            path = self.archive(f"{version}.dclx", f'<doclang version="{version}">{BODY}</doclang>')
            index = document_index.build(path)
            self.assertEqual(index.doclang, version)
            found.append(([(each.path, each.digest, each.item) for each in index.elements], Library().text(path)))
        self.assertEqual(len(found), 4)
        self.assertTrue(all(each == found[0] for each in found), found)
        self.assertIn("Sand and clay.", found[0][1])

    def test_other_versions_are_named_and_not_read(self):
        for version in ("0.8", "0.11.0", "0.13", "1.0", "x", ""):
            path = self.archive("other.dclx", f'<doclang version="{version}">{BODY}</doclang>')
            with self.subTest(version=version), self.assertRaisesRegex(document_index.Unreadable, rf"\({version or 'unknown'}\) can't be read. Earth Explorer reads 0.9 to 0.12"):
                document_index.build(path)


class OriginalTest(Folder):
    """The original is the part that the relationship names, whatever it is called and whatever else is in the archive."""

    def saved(self, source=b"%PDF original", mimetype="application/pdf", name="paper.pdf", change=lambda document: None):
        from doclang import DoclangXDocument

        document = DoclangXDocument(f'<doclang version="0.11">{BODY}</doclang>', source=source, source_mimetype=mimetype, source_name=name)
        change(document)
        path = self.folder / f"{len(list(self.folder.iterdir()))}.dclx"
        document.write_updated(str(path))
        return path

    def extracted(self, path):
        folder = self.folder / f"out{len(list(self.folder.iterdir()))}"
        folder.mkdir()
        found = extract_original(path, folder)
        self.assertEqual(found.parent, folder)
        return found.name, found.read_bytes()

    def test_other_files_in_the_archive_are_not_the_original(self):
        def more(document):
            # DocLang's own tables, in a folder that the app didn't know, and two loose files.
            for name in ("properties", "entities", "instances", "relations"):
                getattr(document, f"set_{name}")([])
            for name in ("notes.txt", "source.html"):
                document.set_part_text(name, "x", "text/plain")

        path = self.saved(change=more)
        self.assertEqual(original_in(path), (hashlib.sha256(b"%PDF original").hexdigest(), 13))
        self.assertEqual(self.extracted(path), ("paper.pdf", b"%PDF original"))
        self.assertEqual(source_headings(path), [])

    def test_an_original_can_be_another_part_of_the_document(self):
        def bind(document):
            document.set_part_bytes("assets/scan.png", b"image", "image/png")
            document.bind_source("assets/scan.png")

        path = self.saved(None, None, None, bind)
        self.assertEqual((original_in(path)[1], self.extracted(path)), (5, ("scan.png", b"image")))

    def test_names_stay_in_the_folder(self):
        self.assertEqual(self.extracted(self.saved(name="Bericht über Öl.pdf"))[0], "Bericht über Öl.pdf")
        # DocLang writes no such names, but an archive can come from anywhere.
        for name, part, kind, expected in (
                ("../../evil.pdf", "source.pdf", "application/pdf", "evil.pdf"), ("C:\\x\\a.b.pdf", "source.pdf", "application/pdf", "a.b.pdf"),
                ("..", "source.pdf", "application/pdf", "source.pdf"), ("a:b?\n.pdf", "source.pdf", "application/pdf", "a_b__.pdf"),
                (None, "originals/x.docx", "", "x.docx"), ("report", "source.pdf", "application/pdf", "report.pdf"),
                ("report", "original", "application/pdf", "report.pdf"), ("2401.01234", "source.pdf", "application/pdf", "2401.01234.pdf"),
                ("A.PDF", "source.pdf", "application/pdf", "A.pdf"), ("notes.v2", "original", "", "notes.v2"), ("x" * 300 + ".pdf", "source.pdf", "application/pdf", "x" * 150 + ".pdf")):
            with self.subTest(name=name):
                self.assertEqual(file_name_of({"name": name, "part_path": part, "mimetype": kind}), expected)

    def test_an_empty_original_and_none(self):
        self.assertEqual(original_in(self.saved(b""))[1], 0)
        # A file beside the document that no relationship names is not taken for the original.
        loose = self.archive("loose.dclx", f'<doclang version="0.11">{BODY}</doclang>', **{"source.pdf": b"x"})
        for call in (original_in, lambda path: extract_original(path, self.folder)):
            with self.assertRaisesRegex(ConversionError, "no original"):
                call(loose)

    def test_an_edited_document_still_has_its_original(self):
        path, edited = self.saved(b"<html><body><h1>Rocks</h1></body></html>", "text/html", "page.html"), self.folder / "edited.dclx"
        archive_editor.edit(path, edited, document_index.build(path), [archive_editor.Edit("heading", 1, 1, 2)])
        self.assertEqual(original_in(edited), original_in(path))
        self.assertEqual(self.extracted(edited)[0], "page.html")
        self.assertEqual(source_headings(edited), ["Rocks"])


class LimitTest(Folder):
    def refused(self, path, why):
        with self.assertRaisesRegex(Unreadable, why), Archive(path) as archive:
            self.assertIsNotNone(archive.document)

    def test_an_archive_outside_the_limits_is_not_unpacked(self):
        markup = f'<doclang version="0.11">{BODY}</doclang>'
        path = self.archive("a.dclx", markup, **{"assets/a.png": b"0" * 1000})
        Archive(path).zip.close()
        for name, value, why in (("MAX_PARTS", 1, "too large"), ("MAX_BYTES", 1000, "too large"), ("MAX_MARKUP_BYTES", len(markup) - 1, "document.xml .* too large")):
            with self.subTest(name), mock.patch.object(doclang_io, name, value):
                self.refused(path, why)
        for name, value in (("MAX_PARTS", 2), ("MAX_BYTES", 1000 + len(markup)), ("MAX_MARKUP_BYTES", len(markup))):
            with self.subTest(name), mock.patch.object(doclang_io, name, value):
                Archive(path).zip.close()
        # A white page packs very tightly, and is no attack.
        with Archive(self.archive("white.dclx", markup, **{"pages/1.bmp": b"\xff" * 30_000_000})) as archive:
            self.assertEqual(archive.document.page_images(), [])
        with Archive(path) as archive:
            self.assertEqual(len(archive.read("assets/a.png", 1000)), 1000)
            for name, limit, why in (("assets/a.png", 999, "too large"), ("https://x.org/a.png", 9, "no https"), ("../a.dclx", 9, "no ../a")):
                with self.assertRaisesRegex(Unreadable, why):
                    archive.read(name, limit)

    def test_what_is_no_archive(self):
        broken = self.folder / "b.dclx"
        broken.write_bytes(b"no zip")
        self.refused(broken, "not a valid zip")
        self.refused(self.archive("c.dclx", "<doclang>"), "could not be read")
        self.refused(self.archive("d.dclx", "<other/>"), "could not be read")
        with warnings.catch_warnings(action="ignore"), zipfile.ZipFile(self.archive("e.dclx", f'<doclang version="0.11">{BODY}</doclang>', a=b"1"), "a") as archive:
            archive.writestr("a", b"2")
        self.refused(self.folder / "e.dclx", "two files with the same name")

    def test_an_archive_with_another_name(self):
        path = self.archive("upload.part", f'<doclang version="0.11">{BODY}</doclang>')
        with Archive(path) as archive:
            self.assertEqual(archive.document.version().minor, 11)


class ImageTest(Folder):
    def test_each_image_is_read_once_and_a_broken_one_is_named(self):
        output = BytesIO()
        Picture.new("RGB", (40, 20), "red").save(output, "PNG")
        names = ("assets/a.png", "assets/a.png", "assets/b.png", "assets/broken.png", "assets/gone.png", "https://x.org/a.png")
        path = self.archive("a.dclx", f'<doclang version="0.11">{"".join(f"<picture><src uri={chr(34)}{name}{chr(34)}/></picture>" for name in names)}<picture/></doclang>',
                            **{"assets/a.png": output.getvalue(), "assets/b.png": output.getvalue(), "assets/broken.png": b"no image"})
        index = document_index.build(path)
        with mock.patch.object(Archive, "read", autospec=True, side_effect=Archive.read) as read:
            images = document_index.read_images(path, index.elements)
        self.assertEqual(read.call_count, 3)
        one = document_index.Image(hashlib.sha256(output.getvalue()).hexdigest(), 40, 20)
        self.assertEqual(images, {"assets/a.png": one, "assets/b.png": one, "assets/broken.png": None})
        self.assertEqual(document_index.read_image(path, index.elements[0]), one)
        with self.assertRaises(Unreadable):
            document_index.read_image(path, index.elements[3])


class EditTest(Folder):
    """What DocLang writes is checked by reading the new file, and not by what DocLang says about it."""
    MARKUP = ('<doclang version="0.11">\n <heading>Rocks</heading>\n <heading level="2">One</heading><text>Sand<bold>stone</bold> &lt;here&gt; </text>\n'
              ' <picture><description>Old.</description><src uri="assets/a.png"/></picture>\n <text>After.</text></doclang>')

    def document(self, markup=MARKUP, change=lambda document: None):
        from doclang import DoclangXDocument

        output = BytesIO()
        Picture.new("RGB", (40, 20), "red").save(output, "PNG")
        document = DoclangXDocument(markup, source=b"the original", source_mimetype="application/pdf", source_name="a.pdf")
        document.set_part_bytes("assets/a.png", output.getvalue(), "image/png")
        change(document)
        path = self.folder / f"{uuid4()}.dclx"
        document.write_updated(str(path))
        return path

    def change(self, source, *edits):
        target = source.with_name(f"{uuid4()}.dclx")
        archive_editor.edit(source, target, document_index.build(source), list(edits))
        return target

    def markup_of(self, path):
        with Archive(path) as archive:
            return archive.read("document.xml", 10_000).decode()

    def test_only_the_bytes_of_the_edit_change(self):
        source = self.document()
        self.assertEqual(self.markup_of(self.change(source, Edit("heading", 2, 2, 3))), self.MARKUP.replace('level="2"', 'level="3"'))
        self.assertEqual(self.markup_of(self.change(source, Edit("picture", 1, "Old.", "A < B"))), self.MARKUP.replace("Old.", "A &lt; B"))
        self.assertEqual(self.markup_of(self.change(self.change(source, Edit("class", 1, None, "map")), Edit("class", 1, "map", None))), self.MARKUP)

    def test_each_fault_of_a_writer_is_found(self):
        source, write = self.document(), archive_editor.write

        def faulty(fault):
            def writes(source, target, wanted):
                renewed = write(source, target, wanted)
                with zipfile.ZipFile(target) as archive:
                    parts = [(part, archive.read(part)) for part in archive.infolist()]
                target.unlink()
                with zipfile.ZipFile(target, "w") as archive:
                    for part, content in fault(parts):
                        archive.writestr(part, content)
                return renewed
            return mock.patch.object(archive_editor, "write", writes)

        def markup(old, new):
            return lambda parts: [(part, content.replace(old, new) if part.filename == "document.xml" else content) for part, content in parts]

        edit = Edit("picture", 1, "Old.", "New.")
        with faulty(lambda parts: parts):  # Written again without a fault, it is accepted.
            self.change(source, edit)
        for name, fault in {
            "another word": markup(b"After.", b"Before."), "a space at a word": markup(b"Sand<bold>", b"Sand <bold>"), "not the edit": markup(b"New.", b"Old."),
            "another level": markup(b'level="2"', b'level="3"'), "a new element": markup(b"<src", b"<text>x</text><src"), "no markup": markup(b"</doclang>", b""),
            "another class": markup(b"<description>", b'<label value="map"/><description>'), "another image": markup(b"assets/a.png", b"assets/b.png"),
            "a part less": lambda parts: [each for each in parts if each[0].filename != "assets/a.png"],
            "a part more": lambda parts: [*parts, ("notes.txt", b"x")], "another order": lambda parts: parts[::-1],
            "another original": lambda parts: [(part, b"THE original" if content == b"the original" else content) for part, content in parts],
            "no relationship": lambda parts: [each for each in parts if each[0].filename != "_rels/.rels"],
        }.items():
            with self.subTest(name), faulty(fault), self.assertRaises(NotEdited):
                self.change(source, edit)

        def damaged(source, target, wanted):
            renewed = write(source, target, wanted)
            with zipfile.ZipFile(target) as archive:
                part = archive.getinfo("assets/a.png")
            content = bytearray(target.read_bytes())
            content[part.header_offset + 30 + len(part.filename) + part.compress_size // 2] ^= 1
            target.write_bytes(content)
            return renewed

        with mock.patch.object(archive_editor, "write", damaged), self.assertRaises(NotEdited):
            self.change(source, edit)

    def test_problems_from_before_stay_and_new_ones_are_refused(self):
        source = self.document(self.MARKUP.replace("<text>After.", '<text><location value="1"/>After.'))
        before = archive_editor.problems(source)
        self.assertTrue(before)
        self.assertEqual(archive_editor.problems(self.change(source, Edit("heading", 2, 2, 3))), before)
        self.assertFalse(archive_editor.problems(self.document()))
        with mock.patch.object(archive_editor, "problems", side_effect=[before + before, before]), self.assertRaisesRegex(NotEdited, "not be valid"):
            self.change(source, Edit("heading", 2, 2, 3))

    def test_a_disk_without_hard_links(self):
        from doclang import DoclangXDocument

        class Document(DoclangXDocument):
            def write_updated(self, *_, **__):
                raise ValueError("filesystem error: in create_hard_link: Operation not supported")

        source = self.document()
        with mock.patch("doclang.DoclangXDocument", Document):
            self.assertIn("New.", self.markup_of(self.change(source, Edit("picture", 1, "Old.", "New."))))

    def test_a_note_of_a_cell_is_not_the_description_of_the_table(self):
        source = self.document('<doclang version="0.11"><table><fcel/><description>Of the cell.</description>A<fcel/>B<nl/></table></doclang>')
        self.assertIsNone(document_index.build(source).elements[0].description)
        target = self.change(source, Edit("table", 1, None, "Of the table."))
        self.assertEqual(document_index.build(target).elements[0].description, "Of the table.")
        self.assertIn("<fcel/><description>Of the cell.</description>A", self.markup_of(target))
        self.assertEqual(self.markup_of(self.change(target, Edit("table", 1, "Of the table.", None))), self.markup_of(source))

    def test_the_heading_of_a_form_keeps_its_level_and_its_number(self):
        source = self.document('<doclang version="0.11"><heading>A</heading><field_region><field_heading level="2">F</field_heading></field_region><heading level="2">B</heading></doclang>')
        headings = document_index.build(source).headings()
        self.assertEqual([each.text for each in headings], ["A", "F", "B"])
        # The repair of headings leaves it too, and the one after it goes on from it.
        self.assertEqual(repair_headings.settled(headings, 0, [1, 5, 4]), ([1, 2, 3], {2: "It can be at most one level below “F”."}))
        with self.assertRaisesRegex(NotEdited, "heading of a form"):
            self.change(source, Edit("heading", 2, 2, 3))
        self.assertIn('<heading level="3">B', self.markup_of(self.change(source, Edit("heading", 3, 2, 3))))

    # What DocLang can have beside the markup

    def test_a_table_of_contents_follows_the_levels_when_doclang_made_it(self):
        from doclang import DocLangXDocumentRole

        role = DocLangXDocumentRole.TABLE_OF_CONTENTS
        for options in ({}, {"with_pictures": True}):
            source = self.document(change=lambda document: document.create_toc(**options))
            with Archive(self.change(source, Edit("heading", 2, 2, 3))) as archive:
                self.assertEqual([each.level for each in archive.document.get(role).headings()][:2], [1, 3])
                self.assertFalse(archive.document.sidecars_stale())
            # A description is not in it, so it is the same file.
            with Archive(source) as old, Archive(self.change(source, Edit("picture", 1, "Old.", "New."))) as new:
                self.assertEqual(old.read("annotations/toc.dclg", 9999), new.read("annotations/toc.dclg", 9999))

        def own(document):
            document.create_toc()
            toc = document.get(role)
            toc.delete("/doclang[1]/heading[2]")
            document.set(role, toc)

        source = self.document(change=own)
        with self.assertRaisesRegex(NotEdited, "table of contents of its own"):
            self.change(source, Edit("heading", 2, 2, 3))
        self.change(source, Edit("class", 1, None, "map"))

    def test_annotations_stay_unless_they_are_about_the_words_that_change(self):
        picture = "/doclang[1]/picture[1]"
        for about, allowed in ((picture, True), ("/doclang[1]/text[1]", True), (f"{picture}/description[1]", False)):
            source = self.document(change=lambda document: document.append_property({"type": "language", "xpath": about, "label": "en", "confidence": 0.5}))
            with self.subTest(about):
                if allowed:
                    with Archive(self.change(source, Edit("picture", 1, "Old.", "New."))) as archive:
                        self.assertEqual(archive.document.properties()[0]["xpath"], about)
                else:
                    with self.assertRaisesRegex(NotEdited, "annotations about the words"):
                        self.change(source, Edit("picture", 1, "Old.", "New."))


class IndexTest(Folder):
    """The index keeps what evidence of before is tied to: the order, the paths, the texts and the pages."""

    def index(self, markup, start=""):
        return document_index.build(self.archive(f"{uuid4()}.dclx", f'{start}<doclang version="0.11">{markup}</doclang>'))

    def read(self, markup):
        return [(each.kind, each.text, each.page, each.last_page, each.inside) for each in self.index(markup).elements]

    def test_texts_lists_and_pages(self):
        for markup, expected in (
            ("<text>a<page_break/>b</text><text>c</text>", [("text", "ab", 1, 2, None), ("text", "c", 2, 2, None)]),
            ("<text><![CDATA[a  b]]> c<!-- no --></text>", [("text", "a b c", 1, 1, None)]),
            ("<text>&lt;a&gt; &amp;&#160;&#x1F600;é b</text>", [("text", "<a> &\u00a0\U0001f600é b", 1, 1, None)]),
            ("<text>a<picture><caption>C</caption></picture>b</text>", [("text", "ab", 1, 1, None), ("picture", "", 1, 1, 1), ("caption", "C", 1, 1, 2)]),
            ("<list><ldiv><marker>1.</marker></ldiv>x<list><ldiv/>n</list>y<ldiv/><text>p</text><text>q</text></list>",
             [("list_item", "xy", 1, 1, None), ("list_item", "n", 1, 1, None), ("list_item", "pq", 1, 1, None)]),
            ("<picture><heading level=\"2\">H</heading></picture><text>t</text>", [("picture", "", 1, 1, None), ("heading", "H", 1, 1, 1), ("text", "t", 1, 1, None)]),
        ):
            with self.subTest(markup):
                self.assertEqual(self.read(markup), expected)

    def test_paths_are_as_evidence_has_them(self):
        index = self.index("<list><ldiv/>x<ldiv/>y</list><table><fcel/>a<lcel/><nl/><ucel/><fcel/>b<nl/></table>")
        self.assertEqual([each.path for each in index.elements], ["/d:doclang/d:list[1]/d:ldiv[1]", "/d:doclang/d:list[1]/d:ldiv[2]", "/d:doclang/d:table[1]"])
        self.assertEqual([(cell.path, cell.row, cell.column, cell.rows, cell.columns, cell.text) for cell in index.elements[2].cells],
                         [("/d:doclang/d:table[1]/d:fcel[1]", 1, 1, 2, 2, "a"), ("/d:doclang/d:table[1]/d:fcel[2]", 2, 2, 1, 1, "b")])

    def test_a_heading_outside_the_running_text_has_nothing_under_it(self):
        index = self.index('<heading>A</heading><heading><layer value="furniture"/>H</heading><text>x</text>')
        self.assertEqual([(each.text, index.section_of(each)) for each in index.elements], [("A", []), ("H", []), ("x", [])])
        self.assertEqual([each.text for each in index.headings()], ["A"])

    def test_pictures_and_tables_by_their_number(self):
        table = '<table><thread thread_id="1"/><fcel/>{}<nl/></table>'
        index = self.index(f'<picture/>{table.format("a")}<page_break/>{table.format("b")}<table><fcel/><picture/>c<nl/></table><picture/>')
        for kind in ("picture", "table"):
            numbers = {each.number for each in index.elements if each.kind == kind and each.number}
            self.assertEqual(numbers, set(range(1, len(numbers) + 1)))
            for number in numbers:
                self.assertIs(index.numbered(kind, number), next(each for each in index.elements if (each.kind, each.number) == (kind, number)))
        self.assertEqual([[cell.text for cell in part.cells] for part in index.table(1)], [["a"], ["b"]])
        self.assertEqual((index.numbered("picture", 9), index.numbered("heading", 1), index.numbered("heading", 0), index.table(9)), (None, None, None, []))

    def test_words_that_no_element_has_are_counted(self):
        index = self.index('loose<group>x<!-- c -->y<text>t</text>z</group><group><!-- a > b --></group><field_region><field_item><key>k</key><value>v</value></field_item></field_region>')
        self.assertEqual(index.unread, {"doclang": 1, "group": 3, "key": 1, "value": 1})
        self.assertEqual(self.index("<text>a<br/>b</text>").unread, {"br": 1})
        self.assertEqual(self.index("<group>\n <text>a</text>\n</group><group/>").unread, {})

    def test_entities_of_its_own_are_refused_and_other_starts_are_read(self):
        doctype = '<!DOCTYPE doclang [<!ENTITY a "b">]>'
        for start in (doctype, f'<?xml version="1.0"?>\n<!-- x -->\n{doctype}'):
            with self.assertRaisesRegex(Unreadable, "entities"):
                self.index("<text>&a;</text>", start)
        for start in ('<?xml version="1.0" encoding="UTF-8"?>\n', f"<!-- {doctype} -->", "\ufeff"):
            self.assertEqual(self.index("<text>a</text>", start).elements[0].text, "a")

    def test_a_wrong_location_is_no_reason_not_to_read(self):
        self.assertEqual(self.read('<text><location value="1"/>a</text>'), [("text", "a", 1, 1, None)])


if __name__ == "__main__":
    unittest.main()
