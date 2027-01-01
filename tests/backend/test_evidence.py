"""Exact places in documents: the index of a DCLX file (document_index.py), the places that read_document names, and
evidence that opens again only from the same file (evidence.py)."""

import asyncio
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from earth_explorer import doclang_io, document_index, evidence, paths, tools
from earth_explorer.assets import AssetStore, reference
from earth_explorer.document_index import PlaceNotFound, PlaceUnclear, Span, Unreadable, build, coverage
from earth_explorer.documents import DocumentError, Library, clean
from earth_explorer.store import database
from earth_explorer.store.database import Catalogue

WORDS = ("Porosity was measured on 40 samples from the Upper Member", "and falls with depth below 1 100 m.")


def markup(body: str, version: str = "0.11") -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<doclang version="{version}">{body}</doclang>'


def archive(target: Path, body: str, version: str = "0.11", **files: bytes) -> Path:
    """A DCLX file with this markup, for what Docling itself doesn't write."""
    with zipfile.ZipFile(target, "w") as file:
        file.writestr("document.xml", markup(body, version) if not body.startswith("<!") else body)
        for name, content in files.items():
            file.writestr(name, content)
    return target


def paper(target: Path, porosity: str = "≈12%") -> Path:
    """A paper of two pages: a quote over two paragraphs, inline formatting, a list, a table with merged cells, a
    picture without an image and one with it."""
    from docling_core.types.doc import (
        BoundingBox, DocItemLabel, DoclingDocument, Formatting, ImageRef, ProvenanceItem, Size, TableCell, TableData,
    )
    from docling_core.types.doc.document import ContentLayer
    from PIL import Image

    document = DoclingDocument(name="paper")
    for page in (1, 2):
        document.add_page(page_no=page, size=Size(width=600, height=800))

    def on(page: int) -> ProvenanceItem:
        return ProvenanceItem(page_no=page, bbox=BoundingBox(l=10, t=100, r=300, b=120), charspan=(0, 1))

    def cell(text: str, row: int, column: int, rows: int = 1, columns: int = 1, header: bool = False) -> TableCell:
        return TableCell(text=text, start_row_offset_idx=row, end_row_offset_idx=row + rows, start_col_offset_idx=column,
                         end_col_offset_idx=column + columns, row_span=rows, col_span=columns, column_header=header)

    text = DocItemLabel.TEXT
    document.add_title("Rocks of the Example Basin", prov=on(1))
    document.add_text(label=text, text="Set in 𝔘nits: x < 3 & y > −2.5.", prov=on(1))
    document.add_heading("1 Porosity", level=1, prov=on(1))
    document.add_text(label=text, text=WORDS[0], prov=on(1))
    document.add_text(label=DocItemLabel.PAGE_FOOTER, text="Example Journal 1", content_layer=ContentLayer.FURNITURE, prov=on(1))
    document.add_text(label=text, text=WORDS[1], prov=on(2))
    group = document.add_inline_group()
    document.add_text(label=text, text="Only ", parent=group)
    document.add_text(label=text, text="sandstone", parent=group, formatting=Formatting(bold=True))
    document.add_text(label=text, text=" was used.", parent=group)
    items = document.add_list_group()
    document.add_list_item("first sample", parent=items, enumerated=True, marker="1.")
    document.add_list_item("second sample", parent=items, enumerated=True, marker="2.")
    document.add_heading("1.1 Results", level=2, prov=on(2))
    caption = document.add_text(label=DocItemLabel.CAPTION, text="Table 1: Samples at 85 °C.", prov=on(2))
    document.add_table(TableData(num_rows=4, num_cols=3, table_cells=[
        cell("Sample", 0, 0, 2, 1, True), cell("Measured", 0, 1, 1, 2, True), cell("TOC", 1, 1, header=True),
        cell("Porosity", 1, 2, header=True), cell("A", 2, 0), cell("2.4 wt%", 2, 1), cell(porosity, 2, 2),
        cell("B", 3, 0), cell("", 3, 1), cell("2.4 wt%", 3, 2)]), caption=caption, prov=on(2))
    document.add_picture(prov=on(2))
    document.add_picture(image=ImageRef.from_pil(Image.new("RGB", (40, 20), "red"), dpi=72), prov=on(2),
                         caption=document.add_text(label=DocItemLabel.CAPTION, text="Figure 2: A map."))
    document.save_as_doclang_archive(target)
    return target


class Folder(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class IndexTest(Folder):
    def test_every_element_has_its_text_page_section_and_place(self) -> None:
        index = build(paper(self.root / "paper.dclx"))
        by_text = {element.text: element for element in index.elements}
        quote = by_text[WORDS[1]]
        self.assertEqual((quote.kind, quote.page, index.section_of(quote)), ("text", 2, ["Rocks of the Example Basin", "1 Porosity"]))
        self.assertEqual(index.at(quote.handle), (quote, None))
        self.assertEqual(index.by_path[quote.path], quote)
        self.assertRegex(quote.path, r"^/d:doclang/d:text\[\d+\]$")
        self.assertEqual([(heading.text, heading.level) for heading in index.headings()],
                         [("Rocks of the Example Basin", 1), ("1 Porosity", 2), ("1.1 Results", 3)])
        # Inline formatting is part of the text, and a list item keeps its marker apart.
        self.assertIn("Only sandstone was used.", by_text)
        self.assertEqual(by_text["second sample"].marker, "2.")
        # Captions and page footers are there, but not in the running text.
        self.assertEqual([element.text for element in index.elements if element.kind in document_index.OUTSIDE and element.body], [])
        self.assertEqual(index.elements[by_text["Figure 2: A map."].inside - 1].number, 2)
        self.assertEqual(index.pages, 2)

    def test_a_place_in_a_text_counts_code_points(self) -> None:
        index = build(paper(self.root / "paper.dclx"))
        [span] = index.find_quote("x < 3 & y > −2.5")
        # JavaScript counts 𝔘 as two: the place is one less than there.
        self.assertEqual((span.start, span.end), (14, 30))
        self.assertEqual(index.read([span]), "x < 3 & y > −2.5")
        for start, end in ((-1, 3), (3, 3), (0, 1000)):
            with self.assertRaises(PlaceNotFound):
                index.read([Span(span.path, start, end)])

    def test_a_quote_is_found_as_it_is_written_or_not_at_all(self) -> None:
        index = build(paper(self.root / "paper.dclx"))
        # Over two paragraphs and a page, with other whitespace, and not through the page footer between them.
        spans = index.find_quote("the Upper  Member\nand falls with depth")
        self.assertEqual([index.by_path[span.path].page for span in spans], [1, 2])
        self.assertEqual(index.read(spans), "the Upper Member\nand falls with depth")
        for wrong in ("x < 3 & y > 2.5", "the upper Member", "on 4 samples", "depth below 1100 m", "", None):
            with self.assertRaises(PlaceNotFound, msg=wrong):
                index.find_quote(wrong)
        with self.assertRaises(PlaceUnclear):
            index.find_quote("sample")
        second = next(element for element in index.elements if element.text == "second sample")
        self.assertEqual(index.find_quote("sample", [second.handle]), [Span(second.path, 7, 13)])
        with self.assertRaises(PlaceNotFound):
            index.find_quote("first", [second.handle])

    def test_only_the_spaces_that_the_reader_leaves_out_may_be_missing(self) -> None:
        path = archive(self.root / "a.dclx", "<text>Sand , clay ( see below ) and 1 .5 m</text>")
        index = build(path)
        self.assertIn("Sand, clay (see below) and", Library().text(path))
        self.assertEqual(index.read(index.find_quote("Sand, clay (see below) and")), "Sand , clay ( see below ) and")
        with self.assertRaises(PlaceNotFound):
            index.find_quote("and 1.5 m")

    def test_cells_have_the_rows_columns_and_headers_of_the_table(self) -> None:
        path = paper(self.root / "paper.dclx")
        index = build(path)
        [table] = index.table(1)
        rows = Library().table(path, 1)
        for row, values in enumerate(rows, 1):
            for column, value in enumerate(values, 1):
                self.assertEqual(clean(index.cell(table, row, column).text), value, (row, column))
        # A merged cell is one cell, from any place that it covers.
        self.assertEqual(index.cell(table, 1, 3), index.cell(table, 1, 2))
        self.assertEqual((index.cell(table, 2, 1).row, index.cell(table, 2, 1).rows), (1, 2))
        _, cell = index.at(f"{table.handle}:r3c3")
        self.assertEqual((cell.text, [header.text for header in index.headers(table, cell)]), ("≈12%", ["Measured", "Porosity"]))
        # The same value in another row is another place.
        self.assertNotEqual(index.cell(table, 3, 2).path, index.cell(table, 4, 3).path)
        for handle in (f"{table.handle}:r9c1", f"{table.handle}:r0c1", "e999", "e0", "12", "/d:doclang/d:text[1]", None, 3):
            with self.assertRaises(PlaceNotFound, msg=handle):
                index.at(handle)

    def test_a_table_and_a_text_that_go_on_over_a_page_have_one_number_and_two_places(self) -> None:
        path = archive(self.root / "a.dclx", (
            '<text><thread thread_id="1"/>The basin is</text>'
            '<table><thread thread_id="2"/><location value="1"/><location value="1"/><location value="9"/><location value="9"/>'
            "<ched/>Well<ched/>Depth<nl/><fcel/>W1<fcel/>10<nl/></table><page_break/>"
            '<text><thread thread_id="1"/>very old.</text>'
            '<table><thread thread_id="2"/><location value="1"/><location value="1"/><location value="9"/><location value="9"/>'
            "<fcel/>W2<fcel/>20<nl/></table><table><fcel/>other<nl/></table>"))
        index, library = build(path), Library()
        parts = index.table(1)
        self.assertEqual([part.page for part in parts], [1, 2])
        self.assertEqual(library.table(path, 1), [["Well", "Depth"], ["W1", "10"], ["W2", "20"]])
        self.assertEqual(index.cell(parts[0], 3, 2).text, "20")
        self.assertEqual([header.text for header in index.headers(parts[1], index.cell(parts[1], 3, 2))], ["Depth"])
        self.assertEqual(index.table(2)[0].cells[0].text, "other")
        self.assertEqual([element.page for element in index.by_item["#/texts/0"]], [1, 2])
        found = evidence.cell_evidence(index, f"{parts[0].handle}:r3c2")
        self.assertEqual((found["page"], found["excerpt"]), (2, "20"))

    def test_pictures_keep_their_numbers_also_without_an_image_or_in_a_cell(self) -> None:
        path = paper(self.root / "paper.dclx")
        index = build(path)
        pictures = [element for element in index.elements if element.kind == "picture"]
        self.assertEqual([(picture.number, bool(picture.image)) for picture in pictures], [(1, False), (2, True)])
        self.assertEqual([picture["picture"] for picture in Library().pictures(path)], [2])
        self.assertEqual(coverage(index)["pictures_without_image"], [1])
        path = archive(self.root / "b.dclx", "<picture/><table><fcel/><picture/><fcel/>x<nl/></table><picture/>")
        index = build(path)
        self.assertEqual([(element.number, element.body) for element in index.elements if element.kind == "picture"],
                         [(1, True), (2, False), (3, True)])
        self.assertEqual(len(Library().document(path).pictures), 3)

    def test_an_address_or_a_path_outside_the_file_is_no_image(self) -> None:
        for uri in ("https://example.org/a.png", "../secret.png", "/etc/hosts", "assets/gone.png"):
            index = build(archive(self.root / "a.dclx", f'<picture><src uri="{uri}"/></picture>'))
            self.assertIsNone(index.elements[0].image, uri)

    def test_a_document_that_cannot_be_read_says_so(self) -> None:
        entities = '<!DOCTYPE doclang [<!ENTITY a SYSTEM "file:///etc/hosts">]><doclang version="0.11"><text>&a;</text></doclang>'
        for name, path in {
            "own entities": archive(self.root / "1.dclx", entities),
            "damaged": archive(self.root / "2.dclx", "<text>open"),
            "a newer DocLang": archive(self.root / "3.dclx", "<text>x</text>", "99.0"),
            "an old DocLang": archive(self.root / "4.dclx", "<text>x</text>", "0.7"),
            "no zip": self.root / "5.dclx", "gone": self.root / "6.dclx",
        }.items():
            if name == "no zip":
                path.write_bytes(b"not a zip")
            with self.assertRaises(Unreadable, msg=name):
                build(path)
        with mock.patch.object(doclang_io, "MAX_MARKUP_BYTES", 50), self.assertRaisesRegex(Unreadable, "too large"):
            build(archive(self.root / "7.dclx", "<text>long enough</text>"))
        # Words about XML are only words.
        index = build(archive(self.root / "8.dclx", "<code><![CDATA[<!DOCTYPE html>]]></code>"))
        self.assertEqual(index.elements[0].text, "<!DOCTYPE html>")

    def test_coverage_says_what_was_not_read(self) -> None:
        whole = build(paper(self.root / "paper.dclx"))
        self.assertTrue(coverage(whole, "success")["complete"])
        self.assertFalse(coverage(whole, "partial")["complete"])
        stray = coverage(build(archive(self.root / "a.dclx", "<group>loose words<text>x</text></group>")))
        self.assertEqual((stray["unread"], stray["complete"]), ({"group": 1}, False))


class ReaderTest(Folder):
    def test_each_part_of_the_text_names_its_places(self) -> None:
        path, library = paper(self.root / "paper.dclx"), Library()
        text, index = library.text(path), library.index(path)
        for words in ("40 samples", "falls with depth", "sandstone", "second sample", "≈12%", "Figure 2", "1.1 Results"):
            start = text.index(words)
            found = library.elements(path, start, start + len(words))
            said = " ".join([*(element.text for element in found), *(cell.text for element in found for cell in element.cells),
                             *(other.text for element in found for other in index.elements if other.inside == element.order)])
            self.assertIn(words, said)
            self.assertLessEqual(len(found), 1, words)

    def test_the_text_can_be_read_when_its_markup_cannot_be_indexed(self) -> None:
        path, library = paper(self.root / "paper.dclx"), Library()
        with mock.patch.object(document_index, "build", side_effect=Unreadable("no")):
            self.assertEqual(library.elements(path, 0, 100), [])
        self.assertIn("Porosity", library.text(path))


class StoredTest(Folder):
    def setUp(self) -> None:
        super().setUp()
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.root / "home")})
        environment.start()
        self.addCleanup(environment.stop)
        paths.prepare()
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        self.box = SimpleNamespace(assets=self.assets, library=Library())
        self.asset, self.version = self.add()

    def add(self, porosity: str = "≈12%"):
        def convert(target: Path) -> dict:
            paper(target, porosity)
            return {"title": "Rocks", "texts": 1, "tables": 1, "original_sha256": "0" * 64, "original_bytes": 1}

        return self.assets.add_document({"type": "web", "key": "web:https://x.org/", "url": "https://x.org/"}, "", convert)

    def index(self, version=None):
        return self.box.library.index(self.assets.document_path(self.asset, version or self.version))

    def save(self, found, version=None) -> str:
        version = version or self.version
        return self.assets.catalogue.write(
            lambda db: evidence.save(db, self.asset["id"], version["number"], self.index(version), found))

    def read(self, **arguments):
        content, _ = asyncio.run(tools.read_document(
            self.box, {"document": reference(self.asset, self.version), **arguments}, lambda event: None))
        return content

    def test_a_quote_a_cell_and_a_part_of_a_picture_open_on_their_version(self) -> None:
        index = self.index()
        [table] = index.table(1)
        picture = next(element for element in index.elements if element.kind == "picture" and element.image)
        path = self.assets.document_path(self.asset, self.version)
        quote = self.save(evidence.text_evidence(index, "Upper Member and falls with depth"))
        cell = self.save(evidence.cell_evidence(index, f"{table.handle}:r3c3"))
        part = self.save(evidence.picture_evidence(index, path, picture.handle, (5, 5, 20, 15)))
        # A new version, with another value: the evidence stays with the version that it was read from.
        self.asset, newer = self.add("≈15%")
        self.box.library = Library()
        shown = evidence.open_evidence(self.box, quote)
        self.assertEqual((shown["excerpt"], shown["page"], shown["document_id"]),
                         ("Upper Member\nand falls with depth", 1, reference(self.asset, self.version)))
        self.assertTrue(shown["before"].endswith("from the ") and shown["after"].startswith(" below 1 100 m"))
        shown = evidence.open_evidence(self.box, cell)
        self.assertEqual((shown["excerpt"], shown["row"], shown["column"], shown["headers"], shown["table"]),
                         ("≈12%", 3, 3, ["Measured", "Porosity"], 1))
        shown = evidence.open_evidence(self.box, part)
        self.assertEqual((shown["picture"], shown["box"], shown["width"]), (2, [5, 5, 20, 15], 40))
        # The new version doesn't get it: there the words are checked again, and are other evidence.
        with self.assertRaises(PlaceNotFound):
            evidence.text_evidence(self.index(newer), "≈12%")
        again = self.save(evidence.text_evidence(self.index(newer), "Upper Member and falls with depth"), newer)
        self.assertNotEqual(again, quote)
        # The index of another version is refused.
        with self.assertRaises(evidence.NotAvailable):
            self.assets.catalogue.write(lambda db: evidence.save(
                db, self.asset["id"], newer["number"], self.index(), evidence.text_evidence(self.index(), "40 samples")))

    def test_the_same_place_is_one_piece_of_evidence(self) -> None:
        first = self.save(evidence.text_evidence(self.index(), "40 samples"))
        self.assertEqual(self.save(evidence.text_evidence(self.index(), "40  samples")), first)
        self.assertNotEqual(self.save(evidence.text_evidence(self.index(), "40 samples from")), first)

    def test_a_part_of_a_picture_is_inside_it(self) -> None:
        path, index = self.assets.document_path(self.asset, self.version), self.index()
        empty, picture = [element for element in index.elements if element.kind == "picture"]
        for box in ((0, 0, 41, 20), (-1, 0, 5, 5), (5, 5, 5, 9), (0, 0, 5), (0.0, 0, 5, 5)):
            with self.assertRaises(PlaceNotFound, msg=box):
                evidence.picture_evidence(index, path, picture.handle, box)
        with self.assertRaises(PlaceNotFound):
            evidence.picture_evidence(index, path, empty.handle)

    def test_evidence_in_the_trash_or_of_another_file_is_not_shown(self) -> None:
        found = self.save(evidence.text_evidence(self.index(), "40 samples"))
        path = self.assets.document_path(self.asset, self.version)
        original = path.read_bytes()
        path.chmod(0o600)
        paper(self.root / "other.dclx", "other")
        shutil.copy(self.root / "other.dclx", path)
        # Also when the library still has the old one in memory.
        with self.assertRaisesRegex(evidence.NotAvailable, "not the one"):
            evidence.open_evidence(self.box, found)
        path.write_bytes(original)
        self.assertEqual(evidence.open_evidence(self.box, found)["excerpt"], "40 samples")
        self.assets.delete_documents([self.asset["id"]])
        with self.assertRaisesRegex(evidence.NotAvailable, "trash"):
            evidence.open_evidence(self.box, found)
        self.assets.restore(self.assets.in_trash()[0]["move_id"])
        self.assertEqual(evidence.open_evidence(self.box, found)["excerpt"], "40 samples")
        with mock.patch.object(document_index, "REVISION", 2), self.assertRaisesRegex(evidence.NotAvailable, "checked again"):
            evidence.open_evidence(self.box, found)

    def test_the_chat_and_a_job_name_the_same_place(self) -> None:
        content = self.read(find="40 samples")
        self.assertEqual(len(content["places"]), len(content["passages"]))
        whole = self.read()["places"]
        line = next(line for line in whole if "Porosity was" in line)
        self.assertIn(line, content["places"][0])
        handle = line.split()[0]
        self.assertEqual(self.read(place=handle)["text"], WORDS[0])
        found = evidence.text_evidence(self.index(), "40 samples")
        self.assertEqual(evidence.open_evidence(self.box, self.save(found))["places"], [handle])
        table = next(line.split()[0] for line in whole if " table 1" in line)
        cell = self.read(place=f"{table}:r3c2")
        self.assertEqual((cell["text"], cell["headers"], cell["page"]), ("2.4 wt%", ["Measured", "TOC"], 2))
        with self.assertRaises(tools.ToolError):
            self.read(place="e999")

    def test_a_catalogue_from_before_gets_the_table(self) -> None:
        home, known = self.root / "before", database.migrations()
        file = home / "catalogue.sqlite"
        home.mkdir()
        with mock.patch.object(database, "migrations", lambda: known[:17]):
            Catalogue(file).close()
        with sqlite3.connect(file) as db:
            db.execute("INSERT INTO list_revisions VALUES ('mine', 7)")
        db.close()
        catalogue = Catalogue(file)
        self.addCleanup(catalogue.close)
        with catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT revision FROM list_revisions WHERE list = 'mine'").fetchone()[0], 7)
            self.assertEqual(db.execute("SELECT count(*) FROM analysis_evidence").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
