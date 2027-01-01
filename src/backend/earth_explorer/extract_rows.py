"""The analysis that collects rows from documents (plan of the analysis jobs, §6.5): the columns come with the request,
and each row is something that a document says, such as a result of an experiment, with its values.

The whole text is read in windows, also the tables, but not the lists of references. The model only says where a value
is: the app takes the words from the document, and reads the number in them. A value that is not there in these words
is left out, and the row says so. A number that is printed as a limit, a range or in another unit is shown as it is
printed, and not put in a column of numbers. Nothing in the library changes: the rows stay in the job, and can be saved
as a table.
"""

import json
import re
from typing import Any

from earth_explorer import analysis_outputs, editing, extract_metadata
from earth_explorer.analysis_calls import Unusable, json_of
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import OWN_WORDS, ROW, ROWS, Found, Kept, keep
from earth_explorer.document_index import DocumentIndex, PlaceNotFound, PlaceUnclear, quote_pattern
from earth_explorer.document_windows import WINDOW, Places, lines, windows
from earth_explorer.printed_numbers import ABOUT, LIMIT, numbers
from earth_explorer.printed_units import LARGER, same_unit, unit_after, units_in_header
from earth_explorer.settings import AppError

NAME = "extract"
# Columns that a saved table has besides those of the request.
RESERVED = ("Document", "Notes", "Page", "Document ID", "Result ID")
# How many problems a model hears of at once.
SHOWN_PROBLEMS = 12
# Characters of a name that a model gives in its own words, where a column allows that (own_words).
LONGEST_NAME = 100
# Letters right after a number that make it larger, and are no unit.
MULTIPLIERS = ("k", "K", "M", "B", "G", "T", "bn")

PROMPT = f"""You collect rows of a table from a part of a document. {extract_metadata.DATA}
Each line is an element of the document: its name, such as e12, and its text; or a row of a table, such as
"e40:r3 | c1: a | c2: b", whose cells have the names e40:r3c1 and e40:r3c2. "…" marks text that goes on elsewhere.

A row is one thing that the text says, with a value for each column. Give a row for each of them, also when a value is
the same as in another row. When it isn't clear whether something belongs in the table, give it. Take only what this
document says: never guess, calculate, convert or complete a value, and leave a column out when the text doesn't give
it. Never take a value from another row or thing.

For a value give where it is, never the value alone:
- a whole cell of a table: its name, such as "e40:r3c2"
- words of a text: {{"at": ["e12"], "quote": "the exact words"}}, copied letter by letter, and nothing but the value
- a number in a text: quote a few words around it, so that it is found once, and give the number as it is printed:
  {{"at": ["e12"], "quote": "a porosity of 12.5", "value": 12.5}}
- a limit, an estimate or a range, such as <5, ≈5 or 3–5, is a value too: quote it with its sign, without "value"
- with "unit" when the number is printed in another unit than the column has: {{"at": "e40:r3c2", "unit": "°F"}}
- for a column of yes or no: {{"at": ["e12"], "quote": "the words that say so", "value": true}}

Answer with JSON only: {{"rows": [{{"First column": "e40:r3c1", "Second column": "e40:r3c2"}}]}}
When nothing in this part belongs in the table: {{"rows": []}}"""


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    listed = {element.order for element in extract_metadata.reference_elements(index)[0]}
    found = [Unit(f"rows:{number}", "rows", f"page {window['page']}", window) for number, window in enumerate(windows(index, listed, request.get("window") or WINDOW), 1)]
    if not found:
        raise Skip("There is no text in it to read.", "nothing_found")
    return found


def around(index: DocumentIndex, place: dict[str, Any]) -> tuple[str, int, int]:
    """The whole text that a place is in, and where the place is, so that a < before a quote is seen."""
    if place["kind"] == "cell":
        return place["excerpt"], 0, len(place["excerpt"])
    spans = place["selector"]["spans"]
    if len(spans) > 1:
        return place["excerpt"], 0, len(place["excerpt"])
    path, start, end = spans[0]
    return index.by_path[path].text, start, end


def number_of(index: DocumentIndex, column: dict[str, Any], item: Any, place: dict[str, Any]) -> tuple[float | int | None, str, str | None]:
    """The number of a column, as printed, and what to know about it. No number when it is a limit, a range or in
    another unit. Raises PlaceNotFound when the words don't hold it."""
    given = item if isinstance(item, dict) else {}
    text, start, end = around(index, place)
    if place["kind"] == "cell" and given.get("quote"):  # Part of a cell: only what it names.
        words = " ".join(str(given["quote"]).split())
        at = " ".join(text.split()).find(words)
        if at >= 0:
            text, start, end = " ".join(text.split()), at, at + len(words)
    there = numbers(text, start, end)
    wanted = given.get("value")
    if isinstance(wanted, str):
        read = numbers(wanted)
        wanted = read[0].readings[0] if len(read) == 1 else None
    if isinstance(wanted, (int, float)) and not isinstance(wanted, bool):
        there = [one for one in there if wanted in one.readings] or []
        if not there:
            raise PlaceNotFound("the number in value is not in these words as it is printed.")
    if not there:
        raise PlaceNotFound("there is no whole number in these words.")
    if len(there) > 1:
        if there[0].kind == "range" and len(there) == 2 and there[1].kind == "range":
            printed = " ".join(text[there[0].start:there[1].end].split())
            return None, printed, f"printed as {printed}"
        raise PlaceNotFound("these words have several numbers: say which one in value.")
    one = there[0]
    value: float | int = wanted if isinstance(wanted, (int, float)) and not isinstance(wanted, bool) else one.readings[0]
    # As it is printed, with the sign before it and what is printed right after it.
    first, last = one.start, one.end
    if said := {"limit": LIMIT, "about": ABOUT}.get(one.kind or "", LIMIT).search(text[:first]):
        first = said.start()
    attached = re.match(r"[^\W\d_]+", text[last:])
    if one.kind == "about" and (error := re.match(r"\s*(?:±|\+/[-−])\s*[\d.,]+", text[last:])):
        last += error.end()
        attached = re.match(r"[^\W\d_]+", text[last:])
    # Which unit it has is read in the document. What the model says of it counts only where the document prints none there.
    own = None if column.get("any_unit") else unit_after(text[last:])
    with_unit = text[last:].index(own) + len(own) if own else 0
    if one.kind == "range":
        around_it = re.search(r"[\d.,]+\s*(?:%|°\s?[CF]?)?\s*(?:[–—\-−]|to|\.\.+)\s*[\d.,]+", text[max(0, first - 20):last + 20])
        printed = around_it[0] if around_it else text[first:last]
        if own and not printed.rstrip().endswith(own):
            printed = f"{printed} {own}"
        return None, printed, f"printed as {' '.join(printed.split())}"
    printed = " ".join(text[first:last + (with_unit or (attached.end() if attached else 0))].split())
    unit = column.get("unit")
    if one.kind == "limit":
        return None, printed, f"printed as {printed}"
    if own:
        if unit and not same_unit(own, unit):
            return None, printed, f"printed as {printed}"
    elif attached and unit and same_unit(attached[0], unit):
        pass
    elif attached and not (column.get("any_unit") and attached[0] not in MULTIPLIERS):
        return None, printed, f"printed as {printed}"
    elif not column.get("any_unit") and (larger := LARGER.match(text[last:])):  # "5 million"
        printed = f"{printed} {larger[0].strip()}"
        return None, printed, f"printed as {printed}"
    elif unit:
        named = given["unit"].strip()[:20] if isinstance(given.get("unit"), str) else ""
        others = units_above(index, place)
        if not others and named and not same_unit(named, unit):
            return None, printed, f"printed as {printed}, the model suggested {named}"
        if any(not same_unit(other, unit) for other in others):
            units = " or ".join(dict.fromkeys(others))
            return None, f"{printed} {units}", f"printed as {printed}, in {units}"
    if column["type"] == "integer":
        if value != int(value):
            raise PlaceNotFound(f"{printed} is not a whole number, as this column needs.")
        value = int(value)
    # Without a unit in the request, the row says which one there is.
    return value, printed, f"printed as {printed}" if one.kind == "about" or own and not unit else None


def units_above(index: DocumentIndex, place: dict[str, Any]) -> list[str]:
    """The units in the headers of a cell."""
    if place["kind"] != "cell":
        return []
    table = index.by_path[place["selector"]["table"]]
    cell = next((cell for cell in table.cells if cell.path == place["selector"]["cell"]), None)
    return [unit for header in index.headers(table, cell) for unit in units_in_header(header.text)] if cell else []


def placed(index: DocumentIndex, item: Any, row: dict[str, Any]) -> Any:
    """Words that a model gives without their place, such as "Unit": "%": they are looked for in the text that the other
    values of the row name, or in the row and the headers of a cell that they name, and count only when they are there."""
    if not isinstance(item, str) or re.match(r"\s*e\d+\b", item):
        return item
    for other in row.values():
        at = other.get("at") if isinstance(other, dict) else None
        handles = [at] if isinstance(at, str) else at
        if isinstance(handles, list) and handles and all(isinstance(one, str) and ":" not in one for one in handles):
            return {"at": handles, "quote": item}
        handle = other if isinstance(other, str) else handles[0] if isinstance(handles, list) and len(handles) == 1 else None
        if not isinstance(handle, str) or not re.fullmatch(r"\s*e\d+:r\d+c\d+\s*", handle):
            continue
        try:
            table, cell = index.at(handle.strip())
        except (PlaceNotFound, PlaceUnclear):
            continue
        near = [*index.headers(table, cell), *(one for one in table.cells if one.row == cell.row)] if cell else []
        for one in near:
            if item.strip() and quote_pattern(item).search(one.text):
                return {"at": f"{table.handle}:r{one.row}c{one.column}", "quote": item}
    return item


def holds(cell: dict[str, Any], value: dict[str, Any]) -> bool:
    """Whether the words for a name are those of the value, such as "an accuracy of 86.6 %" for a dataset."""
    if cell["place"]["kind"] != "text" or value["place"]["kind"] != "text" or value["printed"] not in cell["printed"]:
        return False
    return any(path == other and start < last and first < end for path, start, end in cell["place"]["selector"]["spans"]
               for other, first, last in value["place"]["selector"]["spans"])


def value_of(index: DocumentIndex, column: dict[str, Any], item: Any, place: dict[str, Any]) -> dict[str, Any]:
    """What a row has for a column: value, printed and note."""
    given = item if isinstance(item, dict) else {}
    if column["type"] in ("number", "integer"):
        value, printed, note = number_of(index, column, item, place)
        return {"value": value, "printed": printed, "note": note}
    words = " ".join(place["excerpt"].split())
    if place["kind"] == "cell" and given.get("quote"):
        words = " ".join(str(given["quote"]).split())
    if column["type"] == "boolean":
        if not isinstance(given.get("value"), bool):
            raise PlaceNotFound("give value: true or false.")
        return {"value": given["value"], "printed": words[:500], "note": None}
    if len(words) > editing.MAX_TEXT_LENGTH:
        raise PlaceNotFound("these words are too long for a cell.")
    return {"value": words, "printed": words, "note": None}


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    if unit.stage == analysis_outputs.JOIN.name:
        return {}  # The table is made in finish.
    options = context.request["options"]
    return await collect(context, unit, options["columns"], options["instruction"])


async def collect(context: Any, unit: Unit, wanted: list[dict[str, Any]], instruction: str | None) -> dict[str, Any]:
    """The rows of one window, with these columns."""
    index, asked = context.index, [False]
    columns = {each["name"].casefold(): each for each in wanted}
    places = Places(index, unit.selector["own"], unit.selector["before"])

    def read(text: str) -> dict[str, Any]:
        answer = json_of(text)
        given = answer if isinstance(answer, list) else answer.get("rows") if isinstance(answer, dict) else None
        if not isinstance(given, list) or not all(isinstance(row, dict) for row in given):
            raise Unusable('Answer with {"rows": [...]}, each row an object with the names of the columns.')
        wrong: list[str] = []
        rows, left_out = [], 0
        for number, row in enumerate(given, 1):
            cells: list[dict[str, Any]] = []
            lost: list[str] = []
            named: dict[str, Any] | None = None
            for name, item in row.items():
                if item in (None, "", [], {}):
                    continue
                column = columns.get(" ".join(str(name).split()).casefold())
                if not column:
                    raise Unusable(f"There is no column {str(name)[:60]}. They are {', '.join(each['name'] for each in wanted)}.")
                if column["type"] == "text":
                    item = placed(index, item, row)
                try:
                    place = places.find(item, first=column["type"] == "text")
                    cells.append({"column": column["name"], **value_of(index, column, item, place), "place": place})
                except PlaceNotFound as error:
                    said = " ".join(str(item.get("quote") or "" if isinstance(item, dict) else item).split())
                    if column.get("own_words") and 0 < len(said) <= LONGEST_NAME and not re.match(r"e\d+\b", said):
                        named = {"column": column["name"], "value": said, "printed": said, "note": OWN_WORDS}
                        continue
                    wrong.append(f"row {number}, {column['name']}: {error}")
                    lost.append(column["name"])
            value = next((cell for cell in cells if columns[cell["column"].casefold()]["type"] == "number"), None)
            if named and value:  # It has the place of the value that it names.
                cells.append({**named, "place": value["place"]})
            for cell in [cell for cell in cells if value and columns[cell["column"].casefold()].get("not_value") and holds(cell, value)]:
                wrong.append(f"row {number}, {cell['column']}: these words are the value itself.")
                cells.remove(cell)
                lost.append(cell["column"])
            there = {cell["column"] for cell in cells}
            missing = [each["name"] for each in wanted if each["required"] and each["name"] not in there]
            if cells and missing and not lost:
                wrong.append(f"row {number} has no {missing[0]}, which every row needs: add it, or leave out the row.")
            if not cells or missing:
                left_out += bool(cells or lost)
                continue
            if any(places.is_own(cell["place"]) for cell in cells):
                order = [each["name"] for each in wanted]
                rows.append({"cells": sorted(cells, key=lambda cell: order.index(cell["column"])), "lost": lost})
        if wrong and not asked[0]:
            asked[0] = True
            more = f" And {len(wrong) - SHOWN_PROBLEMS} more like these." if len(wrong) > SHOWN_PROBLEMS else ""
            raise Unusable(f"Correct these and give the whole answer again: {' '.join(wrong[:SHOWN_PROBLEMS])}{more}")
        return {"rows": rows, "left_out": left_out}

    kinds = {"text": "text", "number": "number", "integer": "whole number", "boolean": "yes or no"}
    about = "\n".join(
        f"- {each['name']} ({kinds[each['type']]}{', in ' + each['unit'] if each['unit'] else ''}{', every row needs it' if each['required'] else ''})"
        f"{': ' + each['means'] if each['means'] else ''}" for each in wanted)
    more = f"\n\nWhich rows, and what else the user asks: {instruction}" if instruction else ""
    selector = unit.selector
    title = " ".join(str(context.source["title"]).split())[:300]
    head = [f"The document: {title}"]
    if selector["before"]:
        head += ["What comes before this part, only to understand it:", *lines(index, selector["before"]), "", "The part to read:"]
    return await context.ask([
        {"role": "system", "content": f"{PROMPT}\n\nThe columns:\n{about}{more}"},
        {"role": "user", "content": "\n".join([*head, *lines(index, selector["own"])])}], read)


def signature(row: dict[str, Any]) -> frozenset[tuple[str, str]]:
    return frozenset((cell["column"], json.dumps(cell["place"]["selector"], sort_keys=True)) for cell in row["cells"])


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    if context.part == "write":
        analysis_outputs.publish_table(context)
    else:
        keep_rows(context, results)


def keep_rows(context: Any, results: list[dict[str, Any]]) -> None:
    rows: list[tuple[int, dict[str, Any], frozenset[tuple[str, str]]]] = []
    for position, result in enumerate(results, 1):
        for row in result["rows"]:
            mark = signature(row)
            # The same places are the same row, seen by two windows. The one with more values counts.
            if any(mark <= other for _, _, other in rows):
                continue
            rows = [each for each in rows if not each[2] < mark]
            rows.append((position, row, mark))
    left_out = sum(result["left_out"] for result in results)
    notes = {"rows": len(rows), "windows": len(results), "left_out": left_out, "complete": context.complete}
    if not rows:
        reasons = [f"{left_out} {'row was' if left_out == 1 else 'rows were'} left out, as the words were not in the document or a needed value is missing."
                   if left_out else "The text says nothing for these columns."]
        if not context.complete:
            reasons.append("Not all of the document could be read.")
        keep(context, [Kept(ROWS, None, [], " ".join(reasons), "none_found")], notes)
        return
    kept = []
    for number, (position, row, _) in enumerate(rows, 1):
        found = [Found({name: cell[name] for name in ("column", "value", "printed", "note")}, [cell["place"]], position,
                       "inferred" if isinstance(cell["value"], bool) else "transcribed") for cell in row["cells"]]
        lost = f"The model's words for {', '.join(row['lost'])} are not in the document, so it is left out." if row["lost"] else None
        kept.append(Kept(f"{ROW}{number}", {cell["column"]: cell["value"] if cell["value"] is not None else cell["printed"] for cell in row["cells"]},
                         found, lost))
    keep(context, kept, notes)


def check(options: dict[str, Any]) -> None:
    if not options["columns"]:
        raise AppError("Give the columns of the table, such as Model, Dataset and Score. Suggest some to the user when they gave none.")
    reserved = {name.casefold() for name in RESERVED}
    if taken := [each["name"] for each in options["columns"] if each["name"].casefold() in reserved]:
        raise AppError(f"{taken[0]} is a column that the table gets by itself: leave it out, or give it another name.")


def heading(column: dict[str, Any]) -> str:
    return f"{column['name']} ({column['unit']})" if column["unit"] else column["name"]


def table(request: dict[str, Any], results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    asked = request["options"]["columns"]
    columns = [{"name": "Document", "kind": "text"}, *({"name": heading(each), "kind": each["type"]} for each in asked),
               *({"name": name, "kind": "integer" if name == "Page" else "text"} for name in RESERVED[1:])]
    rows = []
    for each in results:
        cells = {found["value"]["column"]: found for found in each["found"]}
        notes = [f"{name}: {found['value']['note']}." for name, found in cells.items() if found["value"]["note"]]
        pages = [place["page"] for found in each["found"] for place in found["evidence"] if place["page"]]
        rows.append([each["title"], *(cells[one["name"]]["value"]["value"] if one["name"] in cells else None for one in asked),
                     " ".join([*notes, *([each["reason"]] if each["reason"] else [])]) or None, min(pages, default=None), each["document"], each["id"]])
    return columns, rows


def remarks(request: dict[str, Any], baselines: list[dict[str, Any]]) -> list[str]:
    return ["Reads the whole text and the tables, but not the pictures and the lists of references."]


OPERATION = Operation(
    NAME, "Extract a table", "Reads the whole text and the tables of each document, and collects rows with the columns that the user "
    "chooses, such as the model, dataset and score of each experiment, each value with its place in the document", 2,
    (Stage("rows", "Reading documents", ("part", "parts"), input_characters=50_000, output_tokens=24_000, timeout=300, together="reading", least_output=6_000),
     analysis_outputs.JOIN),
    units, run, finish,
    writes="Makes one new table in Assets. The documents don't change.",
    remarks=remarks,
    options={
        "columns": Option("columns", "Columns", hint="1 to 30 columns: what one row is follows from them. Suggest them when the user gave none"),
        "instruction": Option("text", "Which rows", hint="which rows to collect, and which not, in the user's words"),
        "title": Option("text", "Name of the table", longest=200),
    },
    check=check, table=table, steps=analysis_outputs.table_step, gaps=True, windows=(WINDOW, 8_000, 5_000, 3_000),
)
