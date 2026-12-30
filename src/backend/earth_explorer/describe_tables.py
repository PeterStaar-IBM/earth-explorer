"""The analysis that describes the tables of documents (plan of the analysis jobs, §6.2): every row is read, a long table
in parts with its headers, whose descriptions then become one. The descriptions become one new version of the document.

A number in a description must be printed in the table, in its caption or in the text next to it. A sentence with
another number is asked for again, and then left out.
"""

import re
from typing import Any

from earth_explorer import evidence, extract_metadata
from earth_explorer.analysis_calls import StepFailed, Unusable, json_of
from earth_explorer.analysis_operations import Operation, Skip, Stage, Unit
from earth_explorer.analysis_results import Found
from earth_explorer.describe_pictures import FOCUS, ONLY_THIS, WRITE, around, description_of, wanted, writes
from earth_explorer.document_edits import Proposed, save
from earth_explorer.document_index import DocumentIndex, Element
from earth_explorer.document_windows import lines, row_line, table_rows
from earth_explorer.printed_numbers import numbers
from earth_explorer.summarize import invented

NAME = "describe_tables"
# The characters of a part of a table, and how many parts a table can have.
PART, MOST_PARTS = 20_000, 40
MOST_EXTREMES = 24
BELOW = re.compile(r"[<≤]|\b(?:less|fewer|lower|below|under|up to|at most)\b", re.IGNORECASE)
SENTENCES = re.compile(r"(?<=[.!?])\s+(?=[^\sa-z])")

RULES = f"""{extract_metadata.DATA}
Give numbers exactly as the table prints them, with their unit and their uncertainty, such as 12.5 ± 0.3 %. Never
calculate, round or convert one: no differences, averages or counts of your own. Say only what is there. Write in the
language of the document."""

TABLE_PROMPT = f"""You describe a table of a document for people who can't see it, and for search. {RULES}

Each line is a row: its name, such as e40:r3, and its cells with their columns. Say first what the table is about, what
its rows are and what its columns give, with units. Then say what matters most in it, such as the highest and lowest
values and what stands out, with whom each value belongs to. Write 2 to 6 plain sentences, without names such as e40 and without the number of the table.

Answer with JSON only: {{"description": "..."}}
When it makes no sense, such as a table that was converted badly: {{"description": null, "why": "in a few words"}}"""

PART_PROMPT = f"""You read a part of a long table of a document. Others read the other parts, and somebody then describes the
whole table from what you all say. {RULES}

Each line is a row: its name, such as e40:r3, and its cells with their columns. The first rows are its headers. Say what
the rows of this part are, which columns it has, with units, and the values that stand out, such as the highest and the
lowest of each important column, with whom each belongs to. Write at most 8 plain sentences.

Answer with JSON only: {{"description": "..."}}"""

WHOLE_PROMPT = f"""You describe a long table of a document for people who can't see it, and for search. You get what was said about
each part of it, in their order. {RULES}

Say first what the table is about, what its rows are and what its columns give, with units. Then say what matters most
in the whole table, such as its highest and lowest values, with whom each belongs to: compare the parts for that. Don't
speak of parts. Write 2 to 6 plain sentences, without the number of the table.

Answer with JSON only: {{"description": "..."}}"""


def pieces(index: DocumentIndex, number: int) -> list[Element]:
    """The parts of a table that goes on over a page, those with something in them."""
    return [element for element in index.table(number) if table_rows(element)]


def parts_of(index: DocumentIndex, number: int) -> list[list[list[Any]]]:
    """Every row of a table, in parts of a bounded size: each has the first and the last row of an element."""
    found: list[list[list[Any]]] = [[]]
    size = 0
    for element in pieces(index, number):
        for row, cells in table_rows(element).items():
            length = len(row_line(element, row, cells))
            if found[-1] and size + length > PART:
                found.append([])
                size = 0
            if found[-1] and found[-1][-1][0] == element.path:
                found[-1][-1][2] = row
            else:
                found[-1].append([element.path, row, row])
            size += length
    return [part for part in found if part]


def extremes(elements: list[Element]) -> list[str]:
    """The highest and the lowest value of each column of numbers, as they are printed, with what their row is called. A
    model that compares hundreds of rows misses some."""
    names: dict[tuple[str, int], str] = {}
    columns: dict[int, list[tuple[float, str, str]]] = {}
    # Values such as <5 and 3–7, which can be lower or higher than all others: their number, text, row, and which way.
    open_ended: dict[int, list[tuple[float, str, str, str]]] = {}
    texts: dict[int, int] = {}
    titles: dict[int, str] = {}
    for element in elements:
        for cell in element.cells:
            if not cell.text:
                continue
            if cell.column_header:
                titles[cell.column] = f"{titles[cell.column]} {cell.text}" if cell.column in titles and cell.text not in titles[cell.column] else cell.text
                continue
            if cell.column == 1:
                names[element.path, cell.row] = cell.text
                continue
            texts[cell.column] = texts.get(cell.column, 0) + 1
            found = numbers(cell.text)
            name = names.get((element.path, cell.row), "")
            if len(found) == 1 and found[0].kind in (None, "about"):
                columns.setdefault(cell.column, []).append((found[0].readings[0], cell.text, name))
            elif found and found[0].kind:
                way = "range" if found[0].kind == "range" else "below" if BELOW.search(cell.text) else "above"
                open_ended.setdefault(cell.column, []).append((found[0].readings[0], cell.text, name, way))
    said = []
    for column, values in sorted(columns.items()):
        if len(values) < max(2, 0.6 * texts[column]):
            continue  # A column of words, or one with too few numbers to say something about.
        for what, choose, way in (("highest", max, "above"), ("lowest", min, "below")):
            value = choose(value for value, _, _ in values)
            unsure = [each for each in open_ended.get(column, []) if each[3] in (way, "range")]
            if unsure:
                # <5 is the lowest when all others are 5 or more. Else nobody knows, and nothing is said.
                if len(unsure) > 1 or unsure[0][3] == "range" or choose(value, unsure[0][0]) == value and value != unsure[0][0]:
                    continue
                said.append(f"{titles.get(column, f'Column {column}')[:80]}: {what} {unsure[0][1][:40]}{f' ({unsure[0][2][:200]})' if unsure[0][2] else ''}")
                continue
            rows = [(text, name) for number, text, name in values if number == value]
            where = ", ".join(dict.fromkeys(name for _, name in rows if name))[:200]
            said.append(f"{titles.get(column, f'Column {column}')[:80]}: {what} {rows[0][0][:40]}{f' ({where})' if where else ''}")
    return said[:MOST_EXTREMES]


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    elements, there = wanted("table", request, index.elements)
    # What is told of a whole table needs all its parts, so it comes after those of every table.
    found, wholes = [], []
    for number in (element.number for element in elements):
        parts = parts_of(index, number)
        if not parts or len(parts) > MOST_PARTS:
            continue
        if len(parts) == 1:
            found.append(Unit(f"table:{number}", "table", f"table {number}", {"number": number, "parts": parts[0]}))
            continue
        found += [Unit(f"table:{number}:{place}", "part", f"table {number}, part {place} of {len(parts)}", {"number": number, "parts": part})
                  for place, part in enumerate(parts, 1)]
        wholes.append(Unit(f"table:{number}:whole", "whole", f"table {number}, the whole", {"number": number, "count": len(parts)}))
    if not found:
        if there and len(there) == len({element.number for element in index.elements if element.kind == "table" and element.number}):
            raise Skip("Its tables have descriptions already.", "described")
        raise Skip("It has no table to describe.", "nothing_found")
    return [*found, *wholes]


def check_numbers(text: str, said: list[str], again: bool) -> str:
    """The description, or without the sentences whose numbers are nowhere, when it was asked for again."""
    kept = []
    for sentence in SENTENCES.split(text):
        if wrong := invented(sentence, said):
            if not again:
                raise Unusable(f"{wrong} is not printed in the table. Give only numbers that are printed there, exactly, and write counts in words.")
            continue
        kept.append(sentence)
    if not kept:
        raise Unusable("None of its numbers are printed in the table.")
    return " ".join(kept)


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    index, selector, number, asked = context.index, unit.selector, unit.selector["number"], [False]
    elements = pieces(index, number)
    rows = {row for element in elements for row in table_rows(element)}
    columns = max(cell.column + cell.columns - 1 for element in elements for cell in element.cells)
    about = "\n".join(filter(None, (f"Table {number} of the document “{context.source['title']}”: {len(rows):,} rows, {columns:,} columns.",
                                    around(index, elements[0], r"tab(?:le|\.)?"))))
    result = {"stage": unit.stage, "number": number, "text": None}
    if unit.stage == "whole":
        parts = [each["text"] for each in context.results if each["stage"] == "part" and each["number"] == number]
        if len(parts) != selector["count"]:
            raise StepFailed("Not every part of this table could be read.", "blocked")
        if not all(parts):
            return {**result, "reason": "A part of it could not be described."}
        shown = "\n\n".join(f"Part {place}: {text}" for place, text in enumerate(parts, 1))
    else:
        shown = "\n".join(lines(index, selector["parts"]))
    if unit.stage != "part" and (most := extremes(elements)):
        about += "\nThe highest and lowest values, as a program found them in all rows:\n" + "\n".join(most)
    printed = [about, *(cell.text for element in elements for cell in element.cells)]

    def read(said: str) -> tuple[str | None, str | None]:
        again, asked[0] = asked[0], True
        text, reason = description_of(json_of(said))
        return check_numbers(text, printed, again) if text else None, reason

    focus = context.request["options"]["focus"]
    prompt = {"table": TABLE_PROMPT, "part": PART_PROMPT, "whole": WHOLE_PROMPT}[unit.stage]
    try:
        text, reason = await context.ask([
            {"role": "system", "content": f"{prompt}{f'{chr(10) * 2}What the user wants to know: {focus}' if focus else ''}"},
            {"role": "user", "content": f"{about}\n\n{shown}"}], read)
    except StepFailed as failure:
        if failure.code not in ONLY_THIS:
            raise
        text, reason = None, failure.reason
    return {**result, "text": text, "reason": reason}


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    index, described = context.index, []
    for position, result in enumerate(results, 1):
        if result["stage"] == "part":
            continue
        found = None
        if result["text"]:
            table = pieces(index, result["number"])[0]
            cell = next(each for each in table.cells if each.text)
            found = Found(result["text"], [evidence.cell_evidence(index, f"{table.handle}:r{cell.row}c{cell.column}")], position, "inferred")
        described.append(Proposed("table", result["number"], result["text"], found, result.get("reason")))
    elements, there = wanted("table", context.request, index.elements)
    parts = {element.number: len(parts_of(index, element.number)) for element in elements}
    notes = {"described_before": there, "empty_tables": [number for number, count in parts.items() if not count],
             "long_tables": [number for number, count in parts.items() if count > MOST_PARTS]}
    save(context, described, {name: numbers for name, numbers in notes.items() if numbers})


OPERATION = Operation(
    NAME, "Describe tables", "Reads each table of each document, and writes a description of it into a new version of the document", 1,
    (Stage("table", "Reading tables", ("table", "tables"), input_characters=60_000, output_tokens=6_000, timeout=240, together="tables"),
     Stage("part", "Reading long tables", ("part", "parts"), input_characters=60_000, output_tokens=6_000, timeout=240, together="tables"),
     Stage("whole", "Describing long tables", ("table", "tables"), input_characters=90_000, output_tokens=6_000, timeout=240, together="wholes")),
    units, run, finish, options={"write": WRITE, "focus": FOCUS}, writes="Each document gets one new version with the descriptions.",
    writes_for=writes("tables"), skips={"described": "Their tables have descriptions already"}, parts="table",
)
