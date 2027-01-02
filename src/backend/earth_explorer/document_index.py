"""The exact places in a document: each heading, text, list item, table, cell and picture of a DCLX file, with the
path of its element in the markup, so that a value or a sentence can be traced to where it was read (plan of the
analysis jobs, §4.1).

A version of a document never changes, so a path in it stays right. The text of an element is what DocLang says that
it reads (its whitespace rules), and places in it count Unicode code points from 0, the end not included. Docling
tells which element became which item, so tables and pictures have the numbers that the reader and the chat use, also
a table that goes on over a page.

A model gets handles, such as e12 or e40:r3c2 (row 3, column 2 of the table). Only a handle of the index is accepted.
A quote that is found shows that the words are there, not that they mean what somebody says they do.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from doclang import DoclangXDocument
from doclang import DocumentIndex as NativeIndex
from doclang import Element as NativeElement

from earth_explorer.doclang_io import MAX_IMAGE_BYTES, Unreadable, part_bytes, read_dclx

# Raised when the same file would give other elements, texts or numbers.
REVISION = 1
# The versions of DocLang that were tested with the index, the conversion and the viewer. The whitespace rules that the
# texts follow are those of 0.9 and later, and a newer version can have elements that this code doesn't know.
DOCLANG_VERSIONS = ("0.9", "0.10", "0.11", "0.12")

TEXT_TAGS = {
    "text": "text", "heading": "heading", "field_heading": "heading", "caption": "caption", "footnote": "footnote",
    "page_header": "page_header", "page_footer": "page_footer", "formula": "formula", "code": "code",
    "field_key": "text", "field_value": "text", "field_hint": "text", "checkbox": "text",
}
TABLE_TAGS = ("table", "index", "tabular")
CELL_TAGS = ("fcel", "ecel", "ched", "rhed", "srow", "corn", "lcel", "ucel", "xcel")
# What is about an element, not part of its text.
ABOUT_TAGS = ("label", "layer", "href", "location", "description", "summary", "custom", "thread", "xref", "marker", "src")
# Elements of their own, also inside a text or a cell.
OWN_TAGS = ("picture", "list", "caption", *TABLE_TAGS)
# Not part of the running text of the document.
OUTSIDE = ("caption", "page_header", "page_footer")
# What the markup can start with, a tag with its attributes, and what is no text between two tags.
PROLOGUE = re.compile(r"\ufeff?(?:\s|<\?.*?\?>|<!--.*?-->)*", re.DOTALL)
START_TAG = re.compile(rb"""<[^!?/](?:[^>"']|"[^"]*"|'[^']*')*>""")
COMMENT = re.compile(rb"<!--.*?-->|<\?.*?\?>", re.DOTALL)
HANDLE = re.compile(r"e([1-9]\d{0,6})(?::r([1-9]\d{0,5})c([1-9]\d{0,3}))?")


class PlaceNotFound(Unreadable):
    """A handle, a path, a quote or a cell that is not in this version."""


class PlaceUnclear(PlaceNotFound):
    """A quote that is in more than one place."""


@dataclass(frozen=True)
class Cell:
    """One cell, at its first row and column (from 1, as the whole table counts them)."""
    path: str
    row: int
    column: int
    rows: int
    columns: int
    text: str
    column_header: bool
    row_header: bool


@dataclass
class Element:
    order: int
    kind: str
    path: str
    text: str = ""
    page: int = 1
    # The page on which it ends, when it goes on over a page.
    last_page: int = 1
    # The headings that it is under, the highest first, as orders.
    section: tuple[int, ...] = ()
    # The running text: no captions, page headers and footers, and nothing inside a picture, a table or a text.
    body: bool = True
    # The element that it is in, such as the picture of a caption, as an order.
    inside: int | None = None
    level: int | None = None
    marker: str | None = None
    # The number that the reader gives a table or a picture, from 1.
    number: int | None = None
    item: str | None = None
    cells: list[Cell] = field(default_factory=list)
    # The image of a picture in the DCLX file, or None.
    image: str | None = None
    # What the markup says about a picture or a table, often written by a model. It is no text of the document.
    description: str | None = None
    # What kind of picture it is, such as flow_chart: the class that a converter or a job gave it.
    label: str | None = None
    # The numbers of a picture, such as those of a chart or the places on a map, as rows of text with the header first
    # (JSON). A model measured them, so they are no text of the document either.
    data: str | None = None

    @property
    def handle(self) -> str:
        return f"e{self.order}"

    @property
    def digest(self) -> str:
        """Of what the element says, so that evidence can be checked again."""
        said = [self.kind, self.text, [[cell.path, cell.row, cell.column, cell.rows, cell.columns, cell.text] for cell in self.cells]]
        return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Span:
    """A part of the text of one element."""
    path: str
    start: int
    end: int


@dataclass
class DocumentIndex:
    sha256: str
    doclang: str
    pages: int
    elements: list[Element]
    # Tags with words that Docling does not read, and how many there are: not everything was understood.
    unread: dict[str, int]

    def __post_init__(self) -> None:
        self.by_path = {element.path: element for element in self.elements}
        self.by_item: dict[str, list[Element]] = {}
        for element in self.elements:
            if element.item:
                self.by_item.setdefault(element.item, []).append(element)
        self.in_contents = [element for element in self.elements if element.kind == "heading" and element.body]
        # The pictures and tables with a number, each with all its parts.
        self.by_number: dict[tuple[str, int], list[Element]] = {}
        for element in self.elements:
            if element.number:
                self.by_number.setdefault((element.kind, element.number), []).append(element)

    def body(self) -> Iterator[Element]:
        return (element for element in self.elements if element.body)

    def headings(self) -> list[Element]:
        """All headings, in their order: Library.outline gives a model only the first 60."""
        return list(self.in_contents)

    def table(self, number: int) -> list[Element]:
        """The parts of a table: more than one when it goes on over a page."""
        return list(self.by_number.get(("table", number), ()))

    def numbered(self, kind: str, number: int) -> Element | None:
        """The picture, the table or the heading with this number. A table that goes on over a page is the part where it
        starts. The headings are those of the running text, counted from 1."""
        if kind == "heading":
            return self.in_contents[number - 1] if 1 <= number <= len(self.in_contents) else None
        return next(iter(self.by_number.get((kind, number), ())), None)

    def at(self, handle: Any) -> tuple[Element, Cell | None]:
        """The element that a handle names, and the cell, if it names one."""
        match = HANDLE.fullmatch(handle.strip()) if isinstance(handle, str) else None
        if not match or int(match[1]) > len(self.elements):
            raise PlaceNotFound(f"There is no element {str(handle)[:40]} in this version of the document.")
        element = self.elements[int(match[1]) - 1]
        return element, self.cell(element, int(match[2]), int(match[3])) if match[2] else None

    def cell(self, table: Element, row: int, column: int) -> Cell:
        """The cell that covers a row and a column, which can have started above or left of it. In a damaged table two
        cells can cover the same place: the later one counts, as in the reader."""
        found = None
        for part in self.table(table.number) if table.number else [table]:
            for cell in part.cells:
                if cell.row <= row < cell.row + cell.rows and cell.column <= column < cell.column + cell.columns:
                    found = cell
        if found is None:
            raise PlaceNotFound(f"There is no row {row}, column {column} in this table.")
        return found

    def headers(self, table: Element, cell: Cell) -> list[Cell]:
        """The header cells above a cell and left of it."""
        found = {}
        for part in self.table(table.number) if table.number else [table]:
            for other in part.cells:
                if other.path == cell.path or not other.text:
                    continue
                above = other.column_header and other.row < cell.row and \
                    other.column < cell.column + cell.columns and cell.column < other.column + other.columns
                left = other.row_header and other.column < cell.column and \
                    other.row < cell.row + cell.rows and cell.row < other.row + other.rows
                if above or left:
                    found[other.path] = other
        return list(found.values())

    def find_quote(self, quote: Any, handles: Sequence[str] = ()) -> list[Span]:
        """Where a quote is: in these elements, in this order, or else anywhere in the document. It can go on from one
        element into the next. Raises PlaceNotFound when it is not there, and PlaceUnclear when it is there twice."""
        if handles:
            wanted = [self.at(handle)[0] for handle in handles]
            if len({element.order for element in wanted}) != len(wanted):
                raise PlaceNotFound("The same element is named twice.")
            groups = [wanted]
        else:
            groups = [list(self.body()), *([element] for element in self.elements if not element.body)]
        pattern, found = quote_pattern(quote), []
        for group in groups:
            pieces, starts, size = [], [], 0
            for element in group:
                starts.append(size)
                pieces.append(element.text)
                size += len(element.text) + 1
            joined = "\n".join(pieces)
            # Also places that overlap: then the quote doesn't tell which one is meant.
            position = 0
            while match := pattern.search(joined, position):
                found.append([
                    Span(element.path, max(0, match.start() - start), min(len(element.text), match.end() - start))
                    for element, start in zip(group, starts)
                    if element.text and match.start() < start + len(element.text) and match.end() > start
                ])
                position = match.start() + 1
                if len(found) > 1:
                    raise PlaceUnclear("These words are in more than one place. Give more of them, or name the element.")
        if not found:
            raise PlaceNotFound("These words are not in this version of the document.")
        return found[0]

    def read(self, spans: Sequence[Span]) -> str:
        """The words of spans, one line for each. Raises PlaceNotFound for a place that is not there."""
        lines = []
        for span in spans:
            element = self.by_path.get(span.path)
            if element is None or not 0 <= span.start < span.end <= len(element.text):
                raise PlaceNotFound("This place is not in this version of the document.")
            lines.append(element.text[span.start:span.end])
        return "\n".join(lines)

    def section_of(self, element: Element) -> list[str]:
        return [self.elements[order - 1].text for order in element.section]


def quote_pattern(quote: Any) -> re.Pattern[str]:
    """Finds a quote as it is written: every letter, digit, sign and capital counts. Only whitespace is free: any
    amount of it equals one space; and a space that the source has before a closing mark, or after an opening one, may
    be missing, as the reader shows the text (documents.clean), but never next to a digit, where 1 .5 is not 1.5."""
    words = quote.split() if isinstance(quote, str) else []
    if not words:
        raise PlaceNotFound("Give the words to find.")
    text = " ".join(words)
    parts = []
    for index, char in enumerate(text):
        if char == " ":
            parts.append(r"\s+")
            continue
        before, after = text[index - 1] if index else " ", text[index + 1] if index + 1 < len(text) else " "
        if char in ",.;:!?)" and before != " " and not after.isalnum() and index:
            parts.append(r"\s?")
        parts.append(re.escape(char))
        if char == "(" and after != " ":
            parts.append(r"\s?")
    return re.compile("".join(parts))


def file_digest(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError as error:
        raise Unreadable("This document could not be read.") from error


def build(path: Path) -> DocumentIndex:
    """Reads the markup of a DCLX file: DocLang says what is where and what it says, and Docling which item it became.
    Raises Unreadable with a reason for people."""
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer
    from docling_core.transforms.deserializer.doclang_source_mapping import DocLangSourceMap

    sha256 = file_digest(path)
    dclx = read_dclx(path)
    raw = dclx.xml_bytes()
    try:
        markup = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Unreadable("This document could not be read.") from error
    version = version_of(markup)
    sources = DocLangSourceMap()
    try:
        # Limits the depth and the number of elements too. No file is opened: a picture is only its name here.
        DocLangDocDeserializer().deserialize_str(markup, source_map=sources)
        # Raises an error above its limits. What it says about a wrong <location> doesn't matter here.
        native = dclx.document_index()
        walk = Walk(sources.targets_by_xpath, dclx, native, raw)
        walk.children(tree_of(native), None)
    except Exception as error:  # Docling has many errors of its own.
        raise Unreadable("The markup of this document could not be understood.") from error
    walk.number_the_rest()
    return DocumentIndex(sha256, version, walk.page, walk.elements, walk.unread)


def version_of(markup: str) -> str:
    """The version of DocLang that the markup names, as it is written there. Raises Unreadable for one that the app doesn't
    know, and for markup with entities of its own, which DocLang reads."""
    start = PROLOGUE.match(markup).end()
    if markup.startswith("<!DOCTYPE", start):
        raise Unreadable("The markup of this document defines its own entities, which is not allowed.")
    root = START_TAG.match(markup.encode(), len(markup[:start].encode()))
    named = re.search(rb"""^<doclang\s(?:.*\s)?version\s*=\s*["']([^"']*)["']""", root[0], re.DOTALL) if root else None
    version = named[1].decode() if named else ""
    if root and version not in DOCLANG_VERSIONS:
        raise Unreadable(f"This version of DocLang ({version[:20] or 'unknown'}) can't be read. "
                         f"Earth Explorer reads {DOCLANG_VERSIONS[0]} to {DOCLANG_VERSIONS[-1]}.")
    return version


@dataclass(slots=True)
class Node:
    """An element of the markup, as DocLang has it, with the elements in it."""
    tag: str
    # As evidence has it: /d:doclang/d:text[3]. DocLang writes /doclang[1]/text[3].
    path: str
    source: NativeElement
    children: list["Node"] = field(default_factory=list)

    @property
    def furniture(self) -> bool:
        return self.source.head["content_layer"] not in (None, "", "body")

    @property
    def description(self) -> str | None:
        """Only the one in its head: what comes after its first cell or text is about that."""
        return (self.source.head["description"] or "").strip() or None

    @property
    def label(self) -> str | None:
        """undefined is DocLang's word for none."""
        label = (self.source.head["label"] or "").strip()
        return label if label != "undefined" and label else None


def tree_of(native: NativeIndex) -> Node:
    """The elements that are in the markup. DocLang has others too, for the text of a list item or a cell."""
    nodes: dict[str, Node] = {}
    root = None
    for source in native.iter_elements():
        if source.is_virtual:
            continue
        if root is None:
            root = nodes[source.xpath] = Node(source.tag, "/d:doclang", source)
            continue
        parent = nodes[source.parent_xpath]
        node = nodes[source.xpath] = Node(source.tag, f"{parent.path}/d:{source.xpath.rpartition('/')[2]}", source)
        parent.children.append(node)
    return root


class Walk:
    """Goes through the markup once, in its order, and makes the elements."""

    def __init__(self, targets: dict[str, Any], dclx: DoclangXDocument, native: NativeIndex, markup: bytes) -> None:
        self.targets, self.dclx, self.native, self.markup = targets, dclx, native, markup
        self.elements: list[Element] = []
        self.unread: dict[str, int] = {}
        self.page = 1
        self.open_headings: list[Element] = []

    def add(self, kind: str, path: str, inside: Element | None, furniture: bool = False) -> Element:
        target = self.targets.get(path)
        item = target.item_ref if target is not None and target.kind == "item" else None
        element = Element(
            len(self.elements) + 1, kind, path, page=self.page, last_page=self.page,
            section=tuple(heading.order for heading in self.open_headings),
            body=inside is None and kind not in OUTSIDE and not furniture, inside=inside.order if inside else None, item=item,
        )
        collection, _, number = (item or "").removeprefix("#/").partition("/")
        if (kind, collection) in (("table", "tables"), ("picture", "pictures")) and number.isdigit():
            element.number = int(number) + 1
        self.elements.append(element)
        return element

    def children(self, parent: Node, inside: Element | None) -> None:
        start, end = parent.source.byte_range
        start = START_TAG.match(self.markup, start).end()
        for node in parent.children:
            begin, after = node.source.byte_range
            self.loose(parent, start, begin)
            self.one(node, inside)
            start = after
        self.loose(parent, start, self.markup.rfind(b"</", start, end))

    def loose(self, parent: Node, start: int, end: int) -> None:
        """Counts words outside any element that Docling reads: they are not in the text that a model gets."""
        if start < end and (count := sum(bool(part.strip()) for part in COMMENT.split(self.markup[start:end]))):
            self.unread[parent.tag] = self.unread.get(parent.tag, 0) + count

    def one(self, node: Node, inside: Element | None) -> None:
        if node.tag == "page_break":
            self.page += 1
        elif node.tag in TEXT_TAGS:
            self.text(node, inside)
        elif node.tag == "list":
            self.list_items(node, inside)
        elif node.tag in TABLE_TAGS:
            self.table(node, inside)
        elif node.tag == "picture":
            self.picture(node, inside)
        elif node.tag not in ABOUT_TAGS:
            # A group, or an element that holds others.
            self.children(node, inside)

    def own(self, nodes: Iterable[Node]) -> list[Node]:
        """The elements of their own in a text, whose words are not its words. Counts the pages that start in it."""
        found = []
        for node in nodes:
            if node.tag == "page_break":
                self.page += 1
            elif node.tag in OWN_TAGS:
                found.append(node)
            elif node.tag not in ABOUT_TAGS:
                if node.tag == "br":
                    # Not in DocLang, which joins the words before and after it.
                    self.unread["br"] = self.unread.get("br", 0) + 1
                found += self.own(node.children)
        return found

    def text(self, node: Node, inside: Element | None) -> None:
        kind = TEXT_TAGS[node.tag]
        level = node.source.heading_level or 1 if kind == "heading" and inside is None else None
        if level:
            self.open_headings = [heading for heading in self.open_headings if (heading.level or 1) < level]
        element = self.add(kind, node.path, inside, node.furniture)
        element.text, element.level = node.source.text.strip(), level
        own = self.own(node.children)
        element.last_page = self.page
        if level and element.body:
            self.open_headings.append(element)
        for child in own:
            self.one(child, element)

    def list_items(self, node: Node, inside: Element | None) -> None:
        """Each <ldiv/> starts an item: what follows it, up to the next one, is its text."""
        starts: list[tuple[Node, list[Node]]] = []
        for child in node.children:
            if child.tag == "ldiv":
                starts.append((child, []))
            elif starts:
                starts[-1][1].append(child)
            else:
                self.one(child, inside)
        for start, nodes in starts:
            element = self.add("list_item", start.path, inside, node.furniture)
            marker = next((child for child in start.children if child.tag == "marker"), None)
            element.marker = marker.source.text.strip() or None if marker else None
            element.text = self.native.item_text(start.source.xpath).strip()
            own = self.own(nodes)
            element.last_page = self.page
            for child in own:
                # A list in a list item is part of the running text too.
                self.one(child, inside if child.tag == "list" else element)

    def table(self, node: Node, inside: Element | None) -> None:
        element = self.add("table", node.path, inside, node.furniture)
        element.description = node.description
        rows: list[list[tuple[str, str, str]]] = [[]]
        own: list[Node] = []
        before = True
        for child in node.children:
            if child.tag == "nl":
                rows.append([])
                before = False
            elif child.tag in CELL_TAGS:
                rows[-1].append((child.tag, child.path, self.native.item_text(child.source.xpath).strip()))
                before = False
            elif not before:
                own += self.own([child])
            elif child.tag not in ABOUT_TAGS:
                own.append(child)
        # The parser leaves out rows without cells, and so does this.
        self.cells(element, [row for row in rows if row])
        element.last_page = self.page
        for child in own:
            self.one(child, element)

    def cells(self, element: Element, rows: list[list[tuple[str, str, str]]]) -> None:
        def run(row: int, column: int, down: bool) -> int:
            count, tokens = 1, ("ucel", "xcel") if down else ("lcel", "xcel")
            while True:
                r, c = (row + count, column) if down else (row, column + count)
                if r >= len(rows) or c >= len(rows[r]) or rows[r][c][0] not in tokens:
                    return count
                count += 1

        # A table that goes on over a page has its rows below those of its first part.
        shift = next(((target.row - r, target.col - c) for r, row in enumerate(rows) for c, (_, path, _) in enumerate(row)
                      if (target := self.targets.get(path)) is not None and target.kind == "table_cell"), (0, 0))
        for r, row in enumerate(rows):
            for c, (token, path, text) in enumerate(row):
                if token in ("lcel", "ucel", "xcel") and not text:
                    continue
                element.cells.append(Cell(
                    path, r + shift[0] + 1, c + shift[1] + 1, run(r, c, True), run(r, c, False), text,
                    token in ("ched", "corn"), token in ("rhed", "corn")))

    def picture(self, node: Node, inside: Element | None) -> None:
        element = self.add("picture", node.path, inside, node.furniture)
        element.description, element.label = node.description, node.label
        element.image = self.image(node.source.head["source_uri"])
        for child in node.children:
            self.one(child, element)
            if child.tag == "tabular":
                element.data = rows_text(rows_of(next(each for each in reversed(self.elements) if each.path == child.path).cells))
        element.last_page = self.page

    def image(self, address: str | None) -> str | None:
        """The part of the archive that an address names, if it is there: DocLang fetches nothing."""
        try:
            return self.dclx.resolve_src(address) if address else None
        except ValueError:  # One outside the archive.
            return None

    def number_the_rest(self) -> None:
        """A table or a picture in a cell has a number in the reader too, but Docling doesn't say which. Its numbers
        go by the order in the markup, so the ones that are left belong to these elements, if they fit in between."""
        for kind in ("table", "picture"):
            last = 0
            for element in self.elements:
                if element.kind != kind or element.path.rpartition("/d:")[2].startswith("tabular"):
                    continue
                if element.number is None:
                    element.number = last + 1
                last = max(last, element.number)
            known = [element for element in self.elements if element.kind == kind and element.number]
            whole = {element.number for element in known if element.item}
            for element in known:
                if not element.item and element.number in whole:
                    element.number = None


def rows_of(cells: Iterable[Cell]) -> list[list[str]]:
    """The cells of a table as rows, each with all columns. One that covers more is in the first of them only."""
    there = {(cell.row, cell.column): " ".join(cell.text.split()) for cell in cells}
    if not there:
        return []
    return [[there.get((row, column), "") for column in range(1, max(column for _, column in there) + 1)]
            for row in range(1, max(row for row, _ in there) + 1)]


def rows_text(rows: Sequence[Sequence[str]]) -> str | None:
    """Rows as Element.data has them."""
    return json.dumps([list(row) for row in rows], ensure_ascii=False) if rows else None


@dataclass(frozen=True)
class Image:
    """The image of a picture as it is in the file, with its size in pixels."""
    sha256: str
    width: int
    height: int


def read_images(path: Path, elements: Iterable[Element]) -> dict[str, Image | None]:
    """The images of these pictures by their name in the file, each read once. None: it can't be read."""
    from PIL import Image as Picture

    found: dict[str, Image | None] = {}
    names = {element.image: None for element in elements if element.kind == "picture" and element.image}
    if not names:
        return found
    dclx = read_dclx(path)
    for name in names:
        try:
            content = part_bytes(dclx, name, MAX_IMAGE_BYTES)
            with Picture.open(BytesIO(content)) as picture:
                found[name] = Image(hashlib.sha256(content).hexdigest(), *picture.size)
        except (Unreadable, OSError, ValueError, Picture.DecompressionBombError):
            found[name] = None
    return found


def read_image(path: Path, element: Element) -> Image:
    if element.kind != "picture" or not element.image:
        raise PlaceNotFound("This picture has no image in the document.")
    found = read_images(path, [element])[element.image]
    if not found:
        raise Unreadable("The image of this picture could not be read.")
    return found


def coverage(index: DocumentIndex, conversion: str | None = None) -> dict[str, Any]:
    """What was read of a document, and what was not. A job may say that something is not in a document only when
    complete is true. conversion: success or partial, as the catalogue has it."""
    counts: dict[str, int] = {}
    for element in index.elements:
        counts[element.kind] = counts.get(element.kind, 0) + 1
    without = [element.number for element in index.elements if element.kind == "picture" and element.number and not element.image]
    return {
        "revision": REVISION, "doclang": index.doclang, "pages": index.pages, "elements": counts,
        "pictures_without_image": without, "unread": index.unread, "conversion": conversion,
        "complete": conversion != "partial" and not index.unread,
    }
