"""Changes the descriptions of pictures and tables, the classes of pictures, and the levels of headings, in a DCLX file
(plan of the analysis jobs, §8.1). The result is a new file; the one that it comes from is only read.

Only the bytes of a description, a class or a level change in document.xml, at their place in the markup, which is never
written again as a whole. Every other file of the archive, such as the images and the original, is copied. The new file
is then read again: apart from these, it must say the same as before, and it must be as valid as it was.
"""

import re
import shutil
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from xml.parsers import expat
from xml.sax.saxutils import escape

from earth_explorer import document_index
from earth_explorer.document_index import MARKUP, MAX_MARKUP_BYTES, DocumentIndex, Element
from earth_explorer.settings import AppError

DESCRIBED = ("picture", "table")
HEADING = "heading"
# The class of a picture, such as flow_chart.
CLASS = "class"
KINDS = (*DESCRIBED, HEADING, CLASS)
# What an edit of a kind changes, and the kind of element that it is in.
CALLED = {HEADING: "level", CLASS: "class"}
OF = {CLASS: "picture"}
# The deepest level that a heading can get.
DEEPEST = 9
LONGEST = 4_000
CLASS_NAME = re.compile(r"[a-z][a-z0-9_]{0,59}")
# What comes before the description in the head of an element (element_head in the schema of DocLang).
BEFORE = ("label", "thread", "xref", "href", "layer", "location", "caption")
TAG = re.compile(rb"""<[^\s/>]+(?:\s+[^\s=>]+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*(/?)>""")
LEVEL = re.compile(rb"""\slevel\s*=\s*(?:"[^"]*"|'[^']*')""")
SPACE = b" \t\r\n"
# Characters that XML can't have.
FORBIDDEN = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class NotEdited(AppError):
    """A file that could not be changed without changing something else."""


@dataclass(frozen=True)
class Edit:
    """The description of a picture or a table, the class of a picture, or the level of a heading, by its number in the
    document. before: what must be there now. None: no description, or no class."""
    kind: str
    number: int
    before: str | int | None
    after: str | int | None


@dataclass
class Node:
    name: str
    start: int
    inner: int
    closed: bool
    end: int = 0
    children: list["Node"] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    path: str = ""


def same(one: str | int | None, other: str | int | None) -> bool:
    """Whether two descriptions say the same: whitespace makes no difference, and an empty one is none. Or two classes or
    two levels."""
    if isinstance(one, int) or isinstance(other, int):
        return one == other
    return " ".join((one or "").split()) == " ".join((other or "").split())


def element_of(index: DocumentIndex, kind: str, number: int) -> Element | None:
    """The picture, the table or the heading with this number. A table that goes on over a page has its description at its
    start. The headings are those of the running text, counted from 1."""
    if kind == HEADING:
        headings = index.headings()
        return headings[number - 1] if 1 <= number <= len(headings) else None
    kind = OF.get(kind, kind)
    return next((element for element in index.elements if element.kind == kind and element.number == number), None)


def said(element: Element, kind: str) -> str | int | None:
    """What an edit of this kind changes of an element, as it is now."""
    return (element.level or 1) if kind == HEADING else element.label if kind == CLASS else element.description


def nodes_at(markup: bytes, wanted: set[str]) -> dict[str, Node]:
    """Where elements are in the markup, in bytes, by the paths of document_index.py."""
    parser, stack, found = expat.ParserCreate(), [], {}

    def start(name: str, _attributes: Any) -> None:
        name = name.rpartition(":")[2]
        tag = TAG.match(markup, parser.CurrentByteIndex)
        if not tag:
            raise NotEdited("The markup of this document could not be followed.")
        node = Node(name, tag.start(), tag.end(), bool(tag[1]))
        if stack:
            parent = stack[-1]
            parent.counts[name] = parent.counts.get(name, 0) + 1
            node.path = f"{parent.path}/d:{name}[{parent.counts[name]}]"
            if parent.path in wanted:
                parent.children.append(node)
        else:
            node.path = f"/d:{name}"
        if node.path in wanted:
            found[node.path] = node
        stack.append(node)

    def end(_name: str) -> None:
        node = stack.pop()
        node.end = node.inner if node.closed else markup.index(b">", parser.CurrentByteIndex) + 1

    parser.StartElementHandler, parser.EndElementHandler = start, end
    try:
        parser.Parse(markup, True)
    except expat.ExpatError as error:
        raise NotEdited("The markup of this document is damaged.") from error
    return found


def spaces_before(markup: bytes, position: int) -> bytes:
    start = position
    while start and markup[start - 1] in SPACE:
        start -= 1
    return markup[start:position]


def change_of(markup: bytes, node: Node, edit: Edit) -> tuple[int, int, bytes]:
    """The bytes that change for a description, a class or a level: from, to, and what comes there."""
    text = edit.after
    if edit.kind == HEADING:
        tag, new = markup[node.start:node.inner], f' level="{text}"'.encode()
        there = LEVEL.search(tag)
        name_end = node.start + re.match(rb"<[^\s/>]+", tag).end()
        return (node.start + there.start(), node.start + there.end(), new) if there else (name_end, name_end, new)
    name, before = ("label", ()) if edit.kind == CLASS else ("description", BEFORE)
    new = b"" if not text else f'<label value="{text}"/>'.encode() if edit.kind == CLASS else f"<description>{escape(text)}</description>".encode()
    if node.closed:
        return node.start, node.end, markup[node.start:node.end].rstrip(b">").rstrip(b"/").rstrip() + b">" + new + f"</{node.name}>".encode()
    last = None
    for child in node.children:
        if child.name == name:
            # Taken out with the space before it, which came with it.
            return child.start - (0 if new else len(spaces_before(markup, child.start))), child.end, new
        if child.name not in before:
            break
        last = child
    if last:
        return last.end, last.end, spaces_before(markup, last.start) + new
    rest = markup[node.inner:]
    space = rest[:len(rest) - len(rest.lstrip(SPACE))]
    return node.inner, node.inner, (space if rest.lstrip(SPACE).startswith(b"<") else b"") + new


def changed_markup(markup: bytes, wanted: dict[str, Edit]) -> bytes:
    """The markup with these edits, by the paths of their elements."""
    nodes = nodes_at(markup, set(wanted))
    if len(nodes) != len(wanted):
        raise NotEdited("An element is not in the markup of this document.")
    for start, end, new in sorted((change_of(markup, node, wanted[path]) for path, node in nodes.items()), reverse=True):
        markup = markup[:start] + new + markup[end:]
    return markup


def edit(source: Path, target: Path, index: DocumentIndex, edits: Sequence[Edit]) -> None:
    """Writes target: source with these edits, at most one for each element. index is that of source. Raises NotEdited, and
    then target must not be used."""
    wanted: dict[str, Edit] = {}
    for each in edits:
        element = element_of(index, each.kind, each.number) if each.kind in KINDS else None
        if not element or element.path in wanted:
            raise NotEdited(f"There is no single {each.kind} {each.number} in this document.")
        if not same(said(element, each.kind), each.before):
            raise NotEdited(f"The {OF.get(each.kind, each.kind)} {each.number} has another {CALLED.get(each.kind, 'description')} now.")
        if each.kind == HEADING:
            if type(each.after) is not int or not 1 <= each.after <= DEEPEST:
                raise NotEdited(f"The level of a heading is from 1 to {DEEPEST}.")
            wanted[element.path] = each
            continue
        if each.kind == CLASS:
            if each.after is not None and not (isinstance(each.after, str) and CLASS_NAME.fullmatch(each.after)):
                raise NotEdited("The class of a picture is a short name, such as flow_chart.")
            wanted[element.path] = each
            continue
        text = (each.after or "").strip() or None
        if text and (len(text) > LONGEST or FORBIDDEN.search(text)):
            raise NotEdited(f"A description is text of at most {LONGEST:,} characters.")
        wanted[element.path] = replace(each, after=text)
    try:
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "x") as new:
            names = [member.filename for member in old.infolist()]
            if len(set(names)) != len(names):
                raise NotEdited("This document has two files with the same name.")
            markup = changed_markup(document_index.read_member(old, MARKUP, MAX_MARKUP_BYTES), wanted)
            new.comment = old.comment
            for member in old.infolist():
                info = zipfile.ZipInfo(member.filename, member.date_time)
                info.compress_type, info.external_attr, info.create_system = member.compress_type, member.external_attr, member.create_system
                info.comment = member.comment
                if member.filename == MARKUP:
                    new.writestr(info, markup)
                    continue
                info.file_size = member.file_size  # So that a large file gets the space that its size needs.
                with old.open(member) as content, new.open(info, "w") as copied:
                    shutil.copyfileobj(content, copied)
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError, NotImplementedError) as error:
        raise NotEdited("The new file of this document could not be written.") from error
    check(source, target, index, wanted)


def expected_elements(index: DocumentIndex, wanted: dict[str, Edit]) -> list[Element]:
    """The elements that the new file must have: with these edits, and so with other headings above them (as
    document_index.Walk finds these)."""
    levels = any(each.kind == HEADING for each in wanted.values())
    found, open_ones = [], []
    for element in index.elements:
        if each := wanted.get(element.path):
            element = replace(element, **{{HEADING: "level", CLASS: "label"}.get(each.kind, "description"): each.after})
        if levels:
            top = element.kind == HEADING and element.inside is None
            if top:
                open_ones = [each for each in open_ones if (each.level or 1) < (element.level or 1)]
            element = replace(element, section=tuple(each.order for each in open_ones))
            if top and element.body:
                open_ones.append(element)
        found.append(element)
    return found


def check(source: Path, target: Path, index: DocumentIndex, wanted: dict[str, Edit]) -> None:
    """Reads the new file as the app and the reader do. It differs from the old one only in what was changed."""
    from docling_core.types.doc.document import DoclingDocument

    try:
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(target) as new:
            damaged = new.testzip()
            members = [[(member.filename, member.CRC, member.file_size) for member in archive.infolist() if member.filename != MARKUP]
                       for archive in (old, new)]
            texts = [document_index.read_member(archive, MARKUP, MAX_MARKUP_BYTES).decode() for archive in (old, new)]
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError) as error:
        raise NotEdited("The new file of this document could not be read again.") from error
    if damaged or members[0] != members[1]:
        raise NotEdited("The new file of this document lost something.")
    after = document_index.build(target)
    expected = expected_elements(index, wanted)
    if [(replace(element, description=None), (element.description or "").split()) for element in after.elements] != \
            [(replace(element, description=None), (element.description or "").split()) for element in expected] or \
            (after.pages, after.doclang, after.unread) != (index.pages, index.doclang, index.unread):
        raise NotEdited("The new file of this document would say something else.")
    read = [read_by_docling(text) for text in texts]
    if read[0][0] != read[1][0]:
        raise NotEdited("Docling would read the new file of this document in another way.")
    for element in expected:
        if (each := wanted.get(element.path)) and element.item:
            called = CALLED.get(each.kind, "description")
            if not same(read[1][1].get((element.item, called)), each.after):
                raise NotEdited(f"Docling would not read the new {called}.")
    if (wrong := problem(target)) and wrong != problem(source):
        raise NotEdited(f"The new file of this document would not be valid DocLang. {wrong[:300]}")
    def opens(path: Path) -> bool:
        try:
            DoclingDocument.load_from_doclang_archive(path)
            return True
        except Exception:  # noqa: BLE001 - Docling has many errors of its own.
            return False

    # A file that didn't open before, such as one with a broken image, can have descriptions of its other pictures.
    if not opens(target) and opens(source):
        raise NotEdited("The new file of this document could not be opened.")


def read_by_docling(markup: str) -> tuple[dict[str, Any], dict[tuple[str, str], str | int]]:
    """What Docling reads: the document without the descriptions of its pictures and tables, the classes of its pictures
    and the levels of its headings, and these alone, by the item and what it is."""
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer

    document, found = DocLangDocDeserializer().deserialize_str(markup).export_to_dict(), {}
    for item in [*document.get("pictures", []), *document.get("tables", [])]:
        meta = item.get("meta") or {}
        if about := meta.pop("description", None):
            found[item["self_ref"], "description"] = about.get("text", "")
        if about := meta.pop("classification", None):
            found[item["self_ref"], "class"] = about["predictions"][0]["class_name"]
        if not meta:
            item.pop("meta", None)
    # Level 1 of DocLang is the title in Docling, and level 2 is a section header of level 1.
    for item in document.get("texts", []):
        if item.get("label") in ("title", "section_header"):
            found[item["self_ref"], "level"] = item.pop("level", 0) + 1
            item["label"] = "section_header"
    return document, found


def problem(path: Path) -> str | None:
    """What the schema of DocLang says against a file, without the lines and columns. Its other rules (Schematron) are
    checked when something that reads them is installed."""
    from doclang.schematron import SchematronBackendNotFound
    from doclang.validation import validate

    try:
        try:
            validate(path, allow_empty_namespace=True)
        except SchematronBackendNotFound:
            validate(path, allow_empty_namespace=True, xsd_only=True)
    except Exception as error:  # noqa: BLE001 - an XML error, a rule or a file that it can't read: all say no.
        return re.sub(r"\d+", "#", str(error).replace(str(path), "")) or type(error).__name__
    return None
