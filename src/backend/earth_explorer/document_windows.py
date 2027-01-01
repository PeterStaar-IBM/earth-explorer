"""The text of a document for a model: as lines that name their element, in windows of a bounded size, and the check of
the places that an answer names (plan of the analysis jobs, §4.1).

A line is an element, such as "e12: text", or a row of a table, whose cells have names of their own: "e40:r3 | c1: a".
A window can show a little of what is before it, so that a sentence that goes on is understood. What it shows before
its own text is not its own: a result that is only there belongs to the window before.
"""

import re
from collections.abc import Iterable
from typing import Any

from earth_explorer import evidence
from earth_explorer.document_index import Cell, DocumentIndex, Element, PlaceNotFound, PlaceUnclear, Span, quote_pattern

# Of one window: its own characters as they are shown, and how many of the text before it.
WINDOW, BEFORE = 12_000, 1_200
# The most characters of a cell, and the header rows that are shown again with each part of a table.
CELL, HEADER_ROWS = 1_500, 3
FURNITURE = ("page_header", "page_footer", "picture")

# A part of the document that a window shows: [path, start, end] of a text, or [path, first row, last row] of a table.
Part = list[Any]


def table_rows(table: Element) -> dict[int, list[Cell]]:
    rows: dict[int, list[Cell]] = {}
    for cell in table.cells:
        if cell.text:
            rows.setdefault(cell.row, []).append(cell)
    return dict(sorted(rows.items()))


def header_rows(table: Element) -> list[int]:
    """The first rows of a table that have only headers."""
    found = []
    for row, cells in table_rows(table).items():
        if len(found) == HEADER_ROWS or not all(cell.column_header for cell in cells):
            break
        found.append(row)
    return found


def row_line(table: Element, row: int, cells: list[Cell]) -> str:
    return f"{table.handle}:r{row} | " + " | ".join(
        f"c{cell.column}: {' '.join(cell.text.split())[:CELL]}" for cell in cells)


def text_line(element: Element, start: int, end: int) -> str:
    marker = f" [{element.marker}]" if element.marker else ""
    kind = "" if element.kind in ("text", "list_item") else f" {element.kind.replace('_', ' ')}"
    text = " ".join(element.text[start:end].split())
    return f"{element.handle}{marker}{kind}: {'… ' if start else ''}{text}{' …' if end < len(element.text) else ''}"


def lines(index: DocumentIndex, parts: Iterable[Part]) -> list[str]:
    """What a model reads. The part of a table starts with its header rows, also when it is a later part."""
    found = []
    for path, first, last in parts:
        element = index.by_path[path]
        if element.kind != "table":
            found.append(text_line(element, first, last))
            continue
        found.append(f"{element.handle} table{f' {element.number}' if element.number else ''}:")
        heads = header_rows(element)
        found += [row_line(element, row, cells) for row, cells in table_rows(element).items()
                  if first <= row <= last or row in heads]
    return found


def readable(index: DocumentIndex, without: set[int] = frozenset()) -> list[Element]:
    """The elements with text of their own, in their order. without: orders of elements that are left out."""
    return [element for element in index.elements if element.order not in without and element.kind not in FURNITURE
            and (element.cells if element.kind == "table" else element.text)]


def windows(index: DocumentIndex, without: set[int] = frozenset(), size_of_each: int = WINDOW) -> list[dict[str, Any]]:
    """The whole text in windows: own, the parts of each, and before, what it shows of the text before it. size_of_each: fewer
    characters, for a model with little room. A row of a table is never divided, so a window can have more."""
    pieces: list[tuple[Part, int, int]] = []
    for element in readable(index, without):
        if element.kind == "table":
            pieces += [([element.path, row, row], len(row_line(element, row, cells)), element.page)
                       for row, cells in table_rows(element).items()]
            continue
        start = 0
        while start < len(element.text):
            end = min(len(element.text), start + size_of_each)
            if end < len(element.text):  # Between two words.
                end = max(element.text.rfind(" ", start + size_of_each // 2, end), start + size_of_each // 2)
            pieces.append(([element.path, start, end], end - start + 12, element.page))
            start = end
    found: list[dict[str, Any]] = []
    own: list[Part] = []
    size, page = 0, 1

    def close() -> None:
        if own:
            found.append({"own": list(own), "before": before(index, own[0], without), "page": page})

    for part, length, at in pieces:
        if own and size + length > size_of_each:
            close()
            own, size = [], 0
        if not own:
            page = at
        if own and own[-1][0] == part[0]:  # The next row of the same table, or the rest of the same text.
            own[-1][2] = part[2]
        else:
            own.append(list(part))
        size += length
    close()
    return found


def before(index: DocumentIndex, first: Part, without: set[int]) -> list[Part]:
    """What a window shows before its own text: the heading that it is under, and the end of the text before it."""
    element = index.by_path[first[0]]
    found, room = [], BEFORE
    if element.kind != "table" and first[1]:
        return [[element.path, max(0, first[1] - BEFORE), first[1]]]
    for other in reversed([each for each in readable(index, without) if each.order < element.order and each.kind != "table"]):
        if room <= 0:
            break
        found.append([other.path, max(0, len(other.text) - room), len(other.text)])
        room -= len(other.text)
    shown = {path for path, _, _ in found}
    section = [index.elements[order - 1] for order in element.section if order not in without]
    found += [[heading.path, 0, len(heading.text)] for heading in section if heading.path not in shown and heading.text]
    return sorted(found, key=lambda part: index.by_path[part[0]].order)


class Places:
    """Checks the places that an answer names against the document and what the model was shown."""

    def __init__(self, index: DocumentIndex, own: list[Part], more: Iterable[Part] = ()) -> None:
        self.index = index
        self.own = {index.by_path[path].handle: (first, last) for path, first, last in own}
        self.shown = {**{index.by_path[path].handle: (first, last) for path, first, last in more}, **self.own}

    def find(self, item: Any, first: bool = False) -> dict[str, Any]:
        """The evidence of {"at": ["e12"], "quote": "the words"}, or of the name of a cell, such as "e40:r3c2". first: words
        that are more than once in their element are taken where they come first, as for a name. Raises PlaceNotFound
        with what to change."""
        if isinstance(item, str):
            item = {"at": item}
        at = item.get("at") if isinstance(item, dict) else None
        handles = [at] if isinstance(at, str) else at
        if not isinstance(handles, list) or not handles or not all(isinstance(one, str) for one in handles):
            raise PlaceNotFound('give {"at": ["e12"], "quote": "the exact words"}, or the name of a cell.')
        if unknown := [one for one in handles if one.partition(":")[0] not in self.shown]:
            raise PlaceNotFound(f"{unknown[0][:20]} is not in this text.")
        quote = item.get("quote")
        if len(handles) == 1 and quote is not None and (cell := self.cell_with(handles[0], quote)):
            handles = [cell]
        if ":" in handles[0]:
            if len(handles) > 1:
                raise PlaceNotFound("name one cell for each value.")
            found = evidence.cell_evidence(self.index, handles[0])
            if not found["excerpt"]:
                raise PlaceNotFound(f"{handles[0]} is empty.")
            if quote is not None and not quote_pattern(quote).search(found["excerpt"]):
                raise PlaceNotFound(f"these words are not in the cell {handles[0]}.")
            return found
        if quote is None or not str(quote).strip():
            raise PlaceNotFound("give the exact words in quote.")
        try:
            return evidence.text_evidence(self.index, quote, handles)
        except PlaceUnclear:
            element = self.index.at(handles[0])[0]
            match = quote_pattern(quote).search(element.text) if first and len(handles) == 1 else None
            if not match:
                raise
            return evidence.span_evidence(self.index, [Span(element.path, match.start(), match.end())])

    def cell_with(self, handle: str, quote: Any) -> str | None:
        """The name of the only cell that has these words, when a table (e40) or a row (e40:r1) is named and not a cell."""
        match = re.fullmatch(r"\s*(e\d+)(?::r(\d+))?\s*", handle)
        if not match or not str(quote).strip():
            return None
        table = self.index.at(match[1])[0]
        if table.kind != "table":
            return None
        there = [cell for cell in table.cells if cell.text and (match[2] is None or cell.row == int(match[2]))]
        words = " ".join(str(quote).split())
        found = [cell for cell in there if " ".join(cell.text.split()) == words] or [cell for cell in there if quote_pattern(quote).search(cell.text)]
        return f"{match[1]}:r{found[0].row}c{found[0].column}" if len(found) == 1 else None

    def cells(self, at: Any) -> list[dict[str, Any]] | None:
        """The evidence of whole rows, such as "e40:r3", or of several cells of a table: one for each cell. None when at
        names something else."""
        handles = [at] if isinstance(at, str) else at
        named = [re.fullmatch(r"\s*(e\d+):r(\d+)(?:c(\d+))?\s*", one) if isinstance(one, str) else None for one in handles or []] \
            if isinstance(handles, list) else []
        if not named or not all(named):
            return None
        found = []
        for match in named:
            handle, row, column = match[1], int(match[2]), match[3]
            if handle not in self.shown:
                raise PlaceNotFound(f"{handle} is not in this text.")
            there = [cell for cell in self.index.at(handle)[0].cells if cell.row == row and cell.text and (column is None or cell.column == int(column))]
            if not there:
                raise PlaceNotFound(f"{match[0].strip()} is empty or not there.")
            found += [evidence.cell_evidence(self.index, f"{handle}:r{row}c{cell.column}") for cell in there]
        return found

    def is_own(self, found: dict[str, Any]) -> bool:
        """Whether a place is in the window's own part, and not only in what it shows before it."""
        selector = found["selector"]
        if found["kind"] == "cell":
            part = self.own.get(self.index.by_path[selector["table"]].handle)
            return part is not None and part[0] <= selector["row"] <= part[1]
        path, start, _ = selector["spans"][0]
        part = self.own.get(self.index.by_path[path].handle)
        return part is not None and part[0] <= start < part[1]
