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
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from pathlib import Path
from typing import Any

from earth_explorer.settings import AppError

# Raised when the same file would give other elements, texts or numbers.
REVISION = 1
MARKUP = "document.xml"
MAX_MARKUP_BYTES = 128 * 1024 ** 2
MAX_IMAGE_BYTES = 100_000_000
# The whitespace rules that the texts follow are those of DocLang 0.9 and later.
OLDEST_DOCLANG = (0, 9)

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
HANDLE = re.compile(r"e([1-9]\d{0,6})(?::r([1-9]\d{0,5})c([1-9]\d{0,3}))?")


class Unreadable(AppError):
    """A document whose elements can't be read, or a place that is not in it."""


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

    def body(self) -> Iterator[Element]:
        return (element for element in self.elements if element.body)

    def headings(self) -> list[Element]:
        """All headings, in their order: Library.outline gives a model only the first 60."""
        return [element for element in self.elements if element.kind == "heading" and element.body]

    def table(self, number: int) -> list[Element]:
        """The parts of a table: more than one when it goes on over a page."""
        return [element for element in self.elements if element.kind == "table" and element.number == number]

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


def supported(doclang: str) -> bool:
    """From 0.9 to the version that the app writes: a newer one can have elements that this code doesn't know."""
    found = re.fullmatch(r"(\d+)\.(\d+)(?:\.\d+)?", doclang)
    try:
        newest = tuple(int(part) for part in version("doclang").split(".")[:2])
    except (PackageNotFoundError, ValueError):
        return False
    return bool(found) and OLDEST_DOCLANG <= (int(found[1]), int(found[2])) <= newest


def file_digest(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError as error:
        raise Unreadable("This document could not be read.") from error


def read_member(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """One file of the archive, by its exact name. Its size is counted while it is read, not taken from the zip."""
    if sum(member.filename == name for member in archive.infolist()) != 1:
        raise Unreadable(f"This document has no single {name}.")
    with archive.open(name) as file:
        content = file.read(limit + 1)
    if len(content) > limit:
        raise Unreadable(f"{name} in this document is too large.")
    return content


def build(path: Path) -> DocumentIndex:
    """Reads the markup of a DCLX file. Raises Unreadable with a reason for people."""
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer
    from docling_core.transforms.deserializer.doclang_source_mapping import DocLangSourceMap
    from docling_core.transforms.serializer._doclang_utils import _apply_whitespace_rules
    from xml.dom.minidom import parseString

    sha256 = file_digest(path)
    try:
        with zipfile.ZipFile(path) as archive:
            markup = read_member(archive, MARKUP, MAX_MARKUP_BYTES).decode("utf-8")
            files = set(archive.namelist())
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, RuntimeError, NotImplementedError) as error:
        raise Unreadable("This document could not be read.") from error
    try:
        tree = parseString(markup)
    except Exception as error:  # expat's errors, and those of minidom.
        raise Unreadable("The markup of this document is damaged.") from error
    root = tree.documentElement
    if tree.doctype is not None:
        raise Unreadable("The markup of this document defines its own entities, which is not allowed.")
    if root.tagName != "doclang" or not supported(root.getAttribute("version")):
        raise Unreadable(f"This version of DocLang ({root.getAttribute('version')[:20] or 'unknown'}) can't be read.")
    sources = DocLangSourceMap()
    try:
        # Limits the depth and the number of elements too. No file is opened: a picture is only its name here.
        DocLangDocDeserializer().deserialize_str(markup, source_map=sources)
        _apply_whitespace_rules(root)
    except Exception as error:  # Docling has many errors of its own.
        raise Unreadable("The markup of this document could not be understood.") from error
    walk = Walk(sources.targets_by_xpath, files)
    walk.children(root, "/d:doclang", None)
    walk.number_the_rest()
    return DocumentIndex(sha256, root.getAttribute("version"), walk.page, walk.elements, walk.unread)


def is_element(node: Any) -> bool:
    return node.nodeType == node.ELEMENT_NODE


def is_text(node: Any) -> bool:
    return node.nodeType in (node.TEXT_NODE, node.CDATA_SECTION_NODE)


class Walk:
    """Goes through the markup once, in its order, and makes the elements."""

    def __init__(self, targets: dict[str, Any], files: set[str]) -> None:
        self.targets, self.files = targets, files
        self.elements: list[Element] = []
        self.unread: dict[str, int] = {}
        self.page = 1
        self.open_headings: list[Element] = []

    def paths(self, parent: Any, path: str) -> list[tuple[Any, str]]:
        """The child nodes, each element with its path: the number counts the elements of the same name, from 1."""
        counts: dict[str, int] = {}
        found = []
        for node in parent.childNodes:
            if is_element(node):
                name = node.localName or node.tagName.rpartition(":")[2]
                counts[name] = counts.get(name, 0) + 1
                found.append((node, f"{path}/d:{name}[{counts[name]}]"))
            else:
                found.append((node, path))
        return found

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

    def children(self, parent: Any, path: str, inside: Element | None) -> None:
        for node, node_path in self.paths(parent, path):
            if is_element(node):
                self.one(node, node_path, inside)
            elif is_text(node) and node.data.strip():
                # Words outside any element that Docling reads: they are not in the text that a model gets.
                name = parent.tagName
                self.unread[name] = self.unread.get(name, 0) + 1

    def one(self, node: Any, path: str, inside: Element | None) -> None:
        name = node.tagName
        if name == "page_break":
            self.page += 1
        elif name in TEXT_TAGS:
            self.text(node, path, inside)
        elif name == "list":
            self.list_items(node, path, inside)
        elif name in TABLE_TAGS:
            self.table(node, path, inside)
        elif name == "picture":
            self.picture(node, path, inside)
        elif name not in ABOUT_TAGS:
            # A group, or an element that holds others.
            self.children(node, path, inside)

    def words(self, nodes: Sequence[tuple[Any, str]], owner: Element, own: list[tuple[Any, str]]) -> str:
        """The text of nodes, without what is about them. Elements of their own are kept in own, for later."""
        parts = []
        for node, path in nodes:
            if is_text(node):
                parts.append(node.data)
            elif not is_element(node) or node.tagName in ABOUT_TAGS:
                continue
            elif node.tagName == "page_break":
                self.page += 1
            elif node.tagName in OWN_TAGS:
                own.append((node, path))
            elif node.tagName == "br":
                parts.append("\n")
            else:
                parts.append(self.words(self.paths(node, path), owner, own))
        return "".join(parts)

    def furniture(self, node: Any) -> bool:
        layers = [child.getAttribute("value") for child in node.childNodes if is_element(child) and child.tagName == "layer"]
        return any(layer not in ("", "body") for layer in layers)

    def description(self, node: Any) -> str | None:
        """What <description> in the head of an element says."""
        about = next((child for child in node.childNodes if is_element(child) and child.tagName == "description"), None)
        return self.said(about).strip() or None if about else None

    def label(self, node: Any) -> str | None:
        """What <label> in the head of an element says. undefined is DocLang's word for none."""
        value = next((child.getAttribute("value").strip() for child in node.childNodes if is_element(child) and child.tagName == "label"), "")
        return value if value != "undefined" and value else None

    def said(self, node: Any) -> str:
        return "".join(child.data if is_text(child) else self.said(child) if is_element(child) else "" for child in node.childNodes)

    def text(self, node: Any, path: str, inside: Element | None) -> None:
        kind, own = TEXT_TAGS[node.tagName], []
        if kind == "heading" and inside is None:
            level = node.getAttribute("level")
            level = int(level) if level.isdigit() else 1
            self.open_headings = [heading for heading in self.open_headings if (heading.level or 1) < level]
        element = self.add(kind, path, inside, self.furniture(node))
        element.text = self.words(self.paths(node, path), element, own).strip()
        element.last_page = self.page
        if kind == "heading":
            element.level = level if inside is None else None
            if inside is None and element.body:
                self.open_headings.append(element)
        for child, child_path in own:
            self.one(child, child_path, element)

    def list_items(self, node: Any, path: str, inside: Element | None) -> None:
        """Each <ldiv/> starts an item: what follows it, up to the next one, is its text."""
        furniture = self.furniture(node)
        starts: list[tuple[Any, str, list[tuple[Any, str]]]] = []
        for child, child_path in self.paths(node, path):
            if is_element(child) and child.tagName == "ldiv":
                starts.append((child, child_path, []))
            elif starts:
                starts[-1][2].append((child, child_path))
            elif is_element(child):
                self.one(child, child_path, inside)
        for start, start_path, nodes in starts:
            element, own = self.add("list_item", start_path, inside, furniture), []
            marker = next((child for child in start.childNodes if is_element(child) and child.tagName == "marker"), None)
            element.marker = "".join(part.data for part in marker.childNodes if is_text(part)).strip() or None if marker else None
            element.text = self.words(nodes, element, own).strip()
            element.last_page = self.page
            for child, child_path in own:
                # A list in a list item is part of the running text too.
                self.one(child, child_path, inside if child.tagName == "list" else element)

    def table(self, node: Any, path: str, inside: Element | None) -> None:
        element, own = self.add("table", path, inside, self.furniture(node)), []
        element.description = self.description(node)
        rows: list[list[tuple[str, str, str]]] = [[]]
        nodes: list[tuple[Any, str]] = []
        before = True
        for child, child_path in self.paths(node, path):
            name = child.tagName if is_element(child) else ""
            if name in CELL_TAGS or name == "nl":
                if not before and rows[-1]:
                    token, token_path, _ = rows[-1][-1]
                    rows[-1][-1] = (token, token_path, self.words(nodes, element, own).strip())
                nodes, before = [], False
                if name == "nl":
                    rows.append([])
                else:
                    rows[-1].append((name, child_path, ""))
            elif before:
                if name and name not in ABOUT_TAGS:
                    own.append((child, child_path))
            else:
                nodes.append((child, child_path))
        # The parser leaves out rows without cells, and so does this.
        rows = [row for row in rows if row]
        self.cells(element, rows)
        element.last_page = self.page
        for child, child_path in own:
            self.one(child, child_path, element)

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

    def picture(self, node: Any, path: str, inside: Element | None) -> None:
        element = self.add("picture", path, inside, self.furniture(node))
        element.description = self.description(node)
        element.label = self.label(node)
        for child, child_path in self.paths(node, path):
            if not is_element(child):
                continue
            if child.tagName == "src":
                name = child.getAttribute("uri")
                # Only a file of the archive, by its exact name: an address is never fetched.
                element.image = name if name in self.files else None
            else:
                self.one(child, child_path, element)
        element.last_page = self.page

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


def read_image(path: Path, element: Element) -> tuple[str, int, int]:
    """The digest and the size in pixels of the image of a picture, as it is in the file."""
    from PIL import Image

    if element.kind != "picture" or not element.image:
        raise PlaceNotFound("This picture has no image in the document.")
    try:
        with zipfile.ZipFile(path) as archive:
            content = read_member(archive, element.image, MAX_IMAGE_BYTES)
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
    except (OSError, zipfile.BadZipFile, ValueError, Image.DecompressionBombError) as error:
        raise Unreadable("The image of this picture could not be read.") from error
    return hashlib.sha256(content).hexdigest(), width, height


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
