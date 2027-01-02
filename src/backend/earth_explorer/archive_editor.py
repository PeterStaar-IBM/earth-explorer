"""Changes the descriptions of pictures and tables, the classes and the data of pictures, and the levels of headings, in a
DCLX file (plan of the analysis jobs, §8.1). The result is a new file; the one that it comes from is only read.

DocLang writes it: only the bytes of a description, a class or a level change in document.xml. For the data of a picture,
which is a table in its <tabular>, it writes document.xml again. Every other file of the archive, such as the images and
the original, is copied as it is packed. The new file is then read again, and not by what
DocLang says that it did: apart from these, it must say the same as before, and it must be as valid as it was.
"""

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from typing import Any

from doclang import Description, DoclangNode, DoclangXDocument, DocLangXDocumentRole, HeadingLevel, Label, canonical_path

from earth_explorer import document_index
from earth_explorer.doclang_io import MARKUP, Unreadable, read_dclx
from earth_explorer.document_index import DocumentIndex, Element
from earth_explorer.settings import AppError

DESCRIBED = ("picture", "table")
HEADING = "heading"
# The class of a picture, such as flow_chart.
CLASS = "class"
# The numbers that were measured in a picture, as document_index.rows_text has them.
DATA = "data"
KINDS = (*DESCRIBED, HEADING, CLASS, DATA)
# What an edit of a kind changes, and the kind of element that it is in.
CALLED = {HEADING: "level", CLASS: "class", DATA: "data"}
OF = {CLASS: "picture", DATA: "picture"}
MOST_ROWS, MOST_COLUMNS, LONGEST_CELL = 1_001, 50, 500
# The deepest level that a heading can get.
DEEPEST = 9
LONGEST = 4_000
CLASS_NAME = re.compile(r"[a-z][a-z0-9_]{0,59}")
# The table of contents that an archive can have beside its markup.
CONTENTS = "annotations/toc.dclg"
# The tables with what somebody found in a document, and the list of what each part of an archive is, which names them too.
ANNOTATED = ("annotations/instances.csv", "annotations/entities.csv", "annotations/relations.csv", "annotations/properties.csv")
CONTENT_TYPES = "[Content_Types].xml"
# Characters that XML can't have.
FORBIDDEN = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class NotEdited(AppError):
    """A file that could not be changed without changing something else."""


@dataclass(frozen=True)
class Edit:
    """The description of a picture or a table, the class or the data of a picture, or the level of a heading, by its
    number in the document. before: what must be there now. None: no description, no class, or no data."""
    kind: str
    number: int
    before: str | int | None
    after: str | int | None


def same(one: str | int | None, other: str | int | None) -> bool:
    """Whether two descriptions say the same: whitespace makes no difference, and an empty one is none. Or two classes or
    two levels."""
    if isinstance(one, int) or isinstance(other, int):
        return one == other
    return " ".join((one or "").split()) == " ".join((other or "").split())


def element_of(index: DocumentIndex, kind: str, number: int) -> Element | None:
    """What an edit of this kind changes: the class of picture 3 is in picture 3, and a table has its description at its start."""
    return index.numbered(OF.get(kind, kind), number)


def said(element: Element, kind: str) -> str | int | None:
    """What an edit of this kind changes of an element, as it is now."""
    return (element.level or 1) if kind == HEADING else element.label if kind == CLASS else element.data if kind == DATA else element.description


def fixed(element: Element, kind: str) -> str | None:
    """Why this can't be changed, or None. The heading of a form is one in the contents, with a number of its own, but to
    Docling it is no heading of a section, so nothing can check its level."""
    return "It is the heading of a form, whose level stays as it is." if kind == HEADING and "/d:field_heading[" in element.path else None


def edit(source: Path, target: Path, index: DocumentIndex, edits: Sequence[Edit]) -> None:
    """Writes target: source with these edits, at most one for each element. index is that of source. Raises NotEdited, and
    then target must not be used."""
    wanted: dict[str, Edit] = {}
    for each in edits:
        element = element_of(index, each.kind, each.number) if each.kind in KINDS else None
        if not element or element.path in wanted:
            raise NotEdited(f"There is no single {each.kind} {each.number} in this document.")
        if why := fixed(element, each.kind):
            raise NotEdited(why)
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
        if each.kind == DATA:
            if each.after is not None or each.before is None:  # None takes out the data that are there.
                checked_data(each.after)
            wanted[element.path] = each
            continue
        text = (each.after or "").strip() or None
        if text and (len(text) > LONGEST or FORBIDDEN.search(text)):
            raise NotEdited(f"A description is text of at most {LONGEST:,} characters.")
        wanted[element.path] = replace(each, after=text)
    renewed = write(source, target, wanted)
    check(source, target, index, wanted, renewed)


def annotate(source: Path, target: Path, rows: dict[str, list[dict[str, Any]]]) -> None:
    """Writes target: source with these annotations (materials.py) in the place of those that it has. document.xml is not
    written again. Raises NotEdited, and then target must not be used."""
    try:
        dclx = read_dclx(source)
        dclx.set_instances(rows["instances"])
        dclx.set_entities(rows["entities"])
        dclx.set_relations(rows["relations"])
        dclx.set_properties(rows["properties"])
        written(dclx, target)
        old, new = read_dclx(source), read_dclx(target)
        names = {name for name in old.archive_paths() if name not in ANNOTATED}
        lost = old.xml_bytes() != new.xml_bytes() or old.source_info() != new.source_info() or \
            names != {name for name in new.archive_paths() if name not in ANNOTATED} or any(
                old.part_info(name) != new.part_info(name) or new.get_part_bytes(name) is None for name in names - {CONTENT_TYPES})
        there = {"instances": new.instances(), "entities": new.entities(), "relations": new.relations(), "properties": new.properties()}
    except (Unreadable, IndexError, KeyError, OSError, ValueError, RuntimeError) as error:
        raise NotEdited(f"The annotations could not be written. {str(error)[:200]}") from error
    if lost:
        raise NotEdited("The new file of this document lost something.")
    if any(list(there[name]) != list(rows[name]) for name in there):
        raise NotEdited("DocLang would read other annotations than those that were written.")
    if (wrong := problems(target)) and (more := wrong - problems(source)):
        raise NotEdited(f"The new file of this document would not be valid DocLang. {next(iter(more))[-1][:300]}")


def checked_data(said: Any) -> list[list[str]]:
    """The rows of the data of a picture, which all have the same columns."""
    try:
        rows = json.loads(said)
    except (TypeError, ValueError):
        rows = None
    if not isinstance(rows, list) or not 2 <= len(rows) <= MOST_ROWS or not all(isinstance(row, list) and all(isinstance(cell, str) for cell in row) for row in rows) or \
            not 1 <= len(rows[0]) <= MOST_COLUMNS or any(len(row) != len(rows[0]) for row in rows):
        raise NotEdited(f"The data of a picture is a header and 1 to {MOST_ROWS - 1:,} rows, each with the same columns, at most {MOST_COLUMNS}.")
    if any(len(cell) > LONGEST_CELL or FORBIDDEN.search(cell) or cell != " ".join(cell.split()) for row in rows for cell in row):
        raise NotEdited(f"A cell is one line of at most {LONGEST_CELL} characters.")
    return rows


def table_node(rows: Sequence[Sequence[str]]) -> DoclangNode:
    """The rows as DocLang's table, the first one as its header."""
    table = DoclangNode.element("table")
    for number, row in enumerate(rows):
        for cell in row:
            table.append_child(DoclangNode.element("ched" if not number else "fcel" if cell else "ecel"))
            if cell:
                table.append_text(cell)
        table.append_child(DoclangNode.element("nl"))
    return table


# How DocLang is told of an edit of each kind.
CHANGES = {"picture": Description, "table": Description, HEADING: HeadingLevel, CLASS: Label}


def write(source: Path, target: Path, wanted: dict[str, Edit]) -> tuple[str, ...]:
    """Has DocLang write the new file. Returns the files of the archive that changed."""
    try:
        dclx = read_dclx(source)
        generated = contents_options(source, dclx) if HEADING in {each.kind for each in wanted.values()} else None
        dclx.apply_edits([CHANGES[each.kind](canonical_path(path), each.after) for path, each in wanted.items() if each.kind != DATA], expected_revision=dclx.revision())
        for path, each in wanted.items():
            if each.kind == DATA:
                # This also gives the picture the class chart, as DocLang wants of each picture with numbers, also of a map.
                # Its label, such as geographical_map, stays.
                dclx.set_picture_tabular(canonical_path(path), None if each.after is None else table_node(checked_data(each.after)))
        if generated is not None:
            dclx.create_toc(**generated, force=True)
        annotated(dclx, wanted)
        # DocLang can't tell what an edit means for these: no text and no path changes, as check() proves, and the
        # contents were made again.
        reviewed = {"allow_stale_annotations": True, "allow_stale_sidecars": True}
        written(dclx, target, **reviewed)
    except (Unreadable, IndexError, OSError, ValueError, RuntimeError) as error:
        raise NotEdited("The new file of this document could not be written.") from error
    return (MARKUP,) if generated is None else (MARKUP, CONTENTS)


def written(dclx: DoclangXDocument, target: Path, **reviewed: bool) -> None:
    try:
        dclx.write_updated(str(target), **reviewed)
    except ValueError as error:
        # It moves the file in with a hard link, which some disks don't have, such as exFAT.
        if "hard_link" not in str(error):
            raise
        with target.open("xb") as file:
            file.write(dclx.write_updated_bytes(**reviewed))


def contents_options(source: Path, dclx: DoclangXDocument) -> dict[str, bool] | None:
    """How DocLang made the table of contents that is in the archive, so that it can make it again with other levels. None:
    there is none. Raises NotEdited for one that somebody wrote or changed: it would no longer be right, and it is not ours
    to replace."""
    role = DocLangXDocumentRole.TABLE_OF_CONTENTS
    if not (there := dclx.get(role)):
        return None
    again = read_dclx(source)
    for values in product((False, True), repeat=3):
        options = dict(zip(("with_tables", "with_pictures", "with_nested"), values))
        again.create_toc(**options, force=True)
        if again.get(role).xml() == there.xml():
            return options
    raise NotEdited("This document has a table of contents of its own beside its text, which other levels would make wrong.")


def annotated(dclx: DoclangXDocument, wanted: dict[str, Edit]) -> None:
    """Raises NotEdited when a note in the archive is about the words of a description, or the data, that changes."""
    changed = tuple(f"{canonical_path(path)}/{'tabular' if each.kind == DATA else 'description'}[" for path, each in wanted.items() if each.kind in (*DESCRIBED, DATA))
    if changed and any(row["xpath"].startswith(changed) for row in [*dclx.properties(), *dclx.instances()]):
        raise NotEdited("This document has annotations about the words of this description or this data.")


def expected_elements(index: DocumentIndex, wanted: dict[str, Edit]) -> list[Element]:
    """The elements that the new file must have: with these edits, and so with other headings above them (as
    document_index.Walk finds these)."""
    levels = any(each.kind == HEADING for each in wanted.values())
    found, open_ones = [], []
    for element in index.elements:
        if each := wanted.get(element.path):
            element = replace(element, **{{HEADING: "level", CLASS: "label", DATA: "data"}.get(each.kind, "description"): each.after})
        if levels:
            top = element.kind == HEADING and element.inside is None
            if top:
                open_ones = [each for each in open_ones if (each.level or 1) < (element.level or 1)]
            element = replace(element, section=tuple(each.order for each in open_ones))
            if top and element.body:
                open_ones.append(element)
        found.append(element)
    return found


def without_data(elements: Sequence[Element], pictures: set[str]) -> list[Element]:
    """The elements without the tables of the data of these pictures, numbered as if these were not there."""
    tables = tuple(f"{path}/d:tabular" for path in pictures)
    kept = [element for element in elements if not (tables and element.path.startswith(tables))]
    orders = {element.order: number for number, element in enumerate(kept, 1)}
    return [replace(element, order=orders[element.order], section=tuple(orders[each] for each in element.section),
                    inside=None if element.inside is None else orders[element.inside]) for element in kept]


def check(source: Path, target: Path, index: DocumentIndex, wanted: dict[str, Edit], renewed: Sequence[str] = (MARKUP,)) -> None:
    """Reads the new file as the app and the reader do. It differs from the old one only in what was changed."""
    from docling_core.types.doc.document import DoclingDocument

    try:
        old, new = read_dclx(source), read_dclx(target)
        names = old.archive_paths()
        # The checksums are those of before, and DocLang checks them when it reads a part: a damaged one raises an error.
        lost = names != new.archive_paths() or old.source_info() != new.source_info() or any(
            old.part_info(name) != new.part_info(name) or new.get_part_bytes(name) is None for name in names if name not in renewed)
        texts = [old.xml(), new.xml()]
    except (Unreadable, ValueError, RuntimeError) as error:
        raise NotEdited("The new file of this document could not be read again.") from error
    if lost:
        raise NotEdited("The new file of this document lost something.")
    after = document_index.build(target)
    pictures = {path for path, each in wanted.items() if each.kind == DATA}
    expected = without_data(expected_elements(index, wanted), pictures)
    if [(replace(element, description=None), (element.description or "").split()) for element in without_data(after.elements, pictures)] != \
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
    # A file with problems of its own can be changed, when it gets no others.
    if (wrong := problems(target)) and (new := wrong - problems(source)):
        raise NotEdited(f"The new file of this document would not be valid DocLang. {next(iter(new))[-1][:300]}")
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
    """What Docling reads: the document without the descriptions of its pictures and tables, the classes and the data of its
    pictures and the levels of its headings, and these alone, by the item and what it is."""
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer

    document, found = DocLangDocDeserializer().deserialize_str(markup).export_to_dict(), {}
    for item in [*document.get("pictures", []), *document.get("tables", [])]:
        meta = item.get("meta") or {}
        if about := meta.pop("description", None):
            found[item["self_ref"], "description"] = about.get("text", "")
        if about := meta.pop("classification", None):
            found[item["self_ref"], "class"] = about["predictions"][0]["class_name"]
        if about := meta.pop("tabular_chart", None):
            found[item["self_ref"], "data"] = document_index.rows_text(
                [[" ".join(cell["text"].split()) for cell in row] for row in about["chart_data"]["grid"]])
        if not meta:
            item.pop("meta", None)
    # Level 1 of DocLang is the title in Docling, and level 2 is a section header of level 1.
    for item in document.get("texts", []):
        if item.get("label") in ("title", "section_header"):
            found[item["self_ref"], "level"] = item.pop("level", 0) + 1
            item["label"] = "section_header"
    return document, found


def problems(path: Path) -> Counter[tuple[str, ...]]:
    """What the schema and the rules of DocLang say against a file, and how often: the part, the place, the rule and the
    words. A check that could not be done is a problem too."""
    try:
        report = read_dclx(path).validate_archive()
    except Unreadable as error:
        return Counter([(MARKUP, "", "unreadable", str(error))])
    found = Counter((each["part"], each["xpath"], each["code"], each["message"]) for each in report.issues if each["severity"] == "error")
    if not (report.loaded and report.complete and report.xsd_checked and report.rules_checked):
        found[MARKUP, "", "unchecked", "DocLang could not check all of it."] += 1
    return found
