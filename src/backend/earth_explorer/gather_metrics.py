"""The job that gathers every value that documents report for one thing, such as the scores of a model in all papers that
mention it, in one new table (plan of the analysis jobs, §7.3).

This computer first looks for the names of the thing in the text and the tables. Only documents that have one are
read, and then in full, as a paper names a model once and calls it "our model" from then on. Each document is read as
in extract_rows.py: every value comes from its place, as it is printed. No model joins the rows: they are put together
in the order of the documents, one for each value that is reported. Where documents report different values for the
same, both stay, and each says so.
"""

import re
import unicodedata
from typing import Any

from earth_explorer import analysis_outputs, evidence, extract_metadata, extract_rows
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, StepItem, Unit
from earth_explorer.document_index import DocumentIndex
from earth_explorer.document_windows import readable
from earth_explorer.settings import AppError

NAME = "gather_metrics"
COLUMNS = ("Subject", "Metric", "Value", "Unit", "Dataset", "Conditions")
# What makes two values be about the same: these are equal, and those of MAYBE when both give them.
SAME, MAYBE = ("Subject", "Metric", "Dataset"), ("Conditions", "Unit")
NO_MATCH = "no_match"
UNITS = {"%", "s", "ms", "min", "h", "KB", "MB", "GB", "mm", "cm", "m", "km", "°C", "°F", "Hz", "FPS", "fps", "mD", "MPa"}


def pattern_of(names: list[str]) -> re.Pattern[str]:
    """Finds a name however its parts are joined: Example OCR, Example-OCR and ExampleOCR. Not in a longer word."""
    found = []
    for name in names:
        parts = re.findall(r"[^\W\d_]+|\d+", unicodedata.normalize("NFKC", name))
        # Between capitals too: ExampleOCR is written Example OCR.
        parts = [piece for part in parts for piece in re.findall(r"[^\W\d_a-z]+(?![a-z])|[^\W\d_]?[a-z]+|\d+|[^\W\d_]+", part)]
        if parts:
            found.append(r"[\s\-_–‑.]*".join(map(re.escape, parts)))
    return re.compile(rf"(?<![^\W_])(?:{'|'.join(found)})(?![^\W_])", re.IGNORECASE)


def without_unit(name: Any) -> Any:
    """Accuracy, for "Accuracy (%)": a text and a table write the same metric in these ways."""
    if isinstance(name, str) and unit_in(name) in UNITS and name.rstrip().endswith((")", "]")):
        return re.sub(r"\s*[(\[][^()\[\]]*[)\]]\s*$", "", name)
    return name


def names_of(options: dict[str, Any]) -> list[str]:
    return [options["subject"], *(options["aliases"] or [])]


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    options = request["options"]
    listed = {element.order for element in extract_metadata.reference_elements(index)[0]}
    name = pattern_of(names_of(options))
    there = any(name.search(unicodedata.normalize("NFKC", text)) for element in readable(index, listed)
                for text in ([cell.text for cell in element.cells] if element.kind == "table" else [element.text]))
    if not there and not options["everywhere"]:
        raise Skip("None of the names is in its text or its tables.", NO_MATCH)
    return extract_rows.units(index, request, source)


def columns_of(options: dict[str, Any]) -> list[dict[str, Any]]:
    names = " or ".join(names_of(options))
    means = {
        "Subject": f"the words for {names}, with the variant or size when one is given, such as \"{options['subject']} large\". Where "
                   "the document calls it otherwise, such as \"our model\", those words",
        "Metric": "the name of what was measured, such as accuracy: in a table often the header of the column or the row. When the text "
                  "has no name for it, as in \"needs 5 s\", a short name in your own words, such as \"time\", without a place",
        "Value": "the value, always with its sign, <, ± or ≈",
        "Unit": "the unit of the value, such as %, s or MB, when it is printed: often in the header of the column. Only the unit",
        "Dataset": "what it was measured on, such as a dataset, a sample or a place: only its name",
        "Conditions": "what else the value holds for, such as a setting, a split, a depth or a year",
    }
    return [{"name": name, "type": "number" if name == "Value" else "text", "unit": None, "means": means[name],
             "required": name in ("Subject", "Metric", "Value"), "any_unit": name == "Value", "own_words": name == "Metric", "not_value": name in ("Dataset", "Conditions")}
            for name in COLUMNS]


async def run(context: Any, unit: Unit) -> Any:
    if unit.stage == "join":
        return {}  # The rows are joined and saved at once, in finish.
    options = context.request["options"]
    subject = ", also called ".join(names_of(options))
    wanted = f"only values that are reported for {subject}: one row for each value, also when a table compares it with others. " \
             "No values of other things. A value that this document repeats from another work counts too"
    more = f". {options['instruction']}" if options["instruction"] else ""
    result = await extract_rows.collect(context, unit, columns_of(options), wanted + more)
    for row in result["rows"]:
        add_unit(context.index, row["cells"])
    return result


def add_unit(index: DocumentIndex, cells: list[dict[str, Any]]) -> None:
    """A unit that the model left out and that is in the header of the value, such as Accuracy (%). Only well-known ones,
    as "(test)" is none."""
    value = next(cell for cell in cells if cell["column"] == "Value")
    if value["place"]["kind"] != "cell" or any(cell["column"] == "Unit" for cell in cells):
        return
    table = index.by_path[value["place"]["selector"]["table"]]
    own = next(cell for cell in table.cells if cell.path == value["place"]["selector"]["cell"])
    for header in index.headers(table, own):
        if unit_in(header.text) in UNITS and unit_in(header.text) != header.text:
            place = evidence.cell_evidence(index, f"{table.handle}:r{header.row}c{header.column}")
            cells.append({"column": "Unit", "value": unit_in(header.text), "printed": header.text, "note": None, "place": place})
            return


def finish(context: Any, results: list[Any]) -> None:
    if context.part == "write":
        analysis_outputs.publish_table(context)
    else:
        extract_rows.finish(context, results)


def steps(readers: list[tuple[int, list[Unit]]], first: int, request: dict[str, Any]) -> list[StepItem]:
    return [StepItem("write", "Make the table", tuple(ordinal for ordinal, _ in readers), (Unit("join", "join", "all rows"),))]


def alike(text: Any) -> str:
    """For comparing: without spaces and signs, but 1.5 is not 15."""
    return re.sub(r"(?!(?<=\d)\.(?=\d))[\W_]+", "", unicodedata.normalize("NFKC", str(text or "")).casefold()) or str(text or "").strip()


def unit_in(printed: str, value: str = "") -> str:
    """The unit in the words that a model gave for it: % in "Accuracy (%)", in "an accuracy of 96.2 %" and in "%". value:
    what is printed as the value."""
    if value and value in printed and (rest := printed.rpartition(value)[2].strip()):
        first = rest.split()[0].strip(".,;")
        return first if first in UNITS else rest
    if match := re.search(r"[(\[]([^()\[\]]{1,20})[)\]]\s*$", printed):
        return match[1].strip()
    return re.sub(r"^[<>≤≥≈~±\s]*\d[\d.,\s]*(?=\D)", "", printed).strip() or printed


def table(request: dict[str, Any], results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    kinds = {"Value": "number", "Page": "integer"}
    columns = [{"name": name, "kind": kinds.get(name, "text")} for name in (
        "Document", *COLUMNS[:3], "Printed", *COLUMNS[3:], "Notes", "Page", "Document ID", "Result ID")]
    name = pattern_of(names_of(request["options"]))
    found = []
    for each in results:
        cells = {one["value"]["column"]: dict(one["value"]) for one in each["found"]}
        if "Unit" in cells:
            cells["Unit"]["value"] = unit_in(cells["Unit"]["value"], cells["Value"]["printed"])
        found.append((each, cells,
                      min((place["page"] for one in each["found"] for place in one["evidence"] if place["page"]), default=None)))

    def key(cells: dict[str, Any], columns: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(alike(without_unit(cells.get(column, {}).get("value"))) for column in columns)

    reported: dict[tuple[str, ...], list[tuple[str, str, tuple[str, ...]]]] = {}
    for each, cells, _ in found:
        reported.setdefault(key(cells, SAME), []).append((cells["Value"]["printed"], each["title"], key(cells, MAYBE)))
    rows = []
    for each, cells, page in found:
        printed, notes = cells["Value"]["printed"], []
        if note := cells["Value"]["note"]:
            notes.append(f"Value: {note}.")
        if cells["Metric"]["note"]:
            notes.append(f"Metric: {cells['Metric']['note']}.")
        if not name.search(unicodedata.normalize("NFKC", cells["Subject"]["value"])):
            notes.append(f"Called “{cells['Subject']['value'][:80]}” here: check that it is {request['options']['subject']}.")
        maybe = key(cells, MAYBE)
        others = list(dict.fromkeys(
            f"{value} ({title[:80]})" for value, title, other in reported[key(cells, SAME)]
            if value != printed and all(not one or not two or one == two for one, two in zip(maybe, other))))
        if others:
            notes.append(f"Also reported for the same: {', '.join(others[:5])}{' and more' if len(others) > 5 else ''}.")
        values = {column: cells[column]["value"] if column in cells else None for column in COLUMNS}
        rows.append([each["title"], values["Subject"], values["Metric"], values["Value"], printed, values["Unit"], values["Dataset"],
                     values["Conditions"], " ".join([*notes, *([each["reason"]] if each["reason"] else [])]) or None, page, each["document"], each["id"]])
    return columns, rows


def check(options: dict[str, Any]) -> None:
    if not options["subject"]:
        raise AppError("Give the subject: the name of what the values are about, such as a model.")
    for name in names_of(options):
        if sum(character.isalnum() for character in name) < 2:
            raise AppError(f"“{name}” is too short to look for.")


OPERATION = Operation(
    NAME, "Gather values", "Finds the documents that name something, such as a model, reads them in full, and makes one new table of every "
    "value that they report for it, each with its place in the document", 1,
    (Stage("rows", "Reading documents", ("part", "parts"), input_characters=50_000, output_tokens=24_000, timeout=300),
     Stage("join", "Making the table", ("table", "tables"), None, seconds=1.0)),
    units, run, finish,
    writes="Makes one new table in Assets. The documents don't change.",
    remarks=lambda request, baselines: [
        "Each document is read in full, but not its pictures and lists of references. No value is converted or averaged."],
    options={
        "subject": Option("text", "Values of", longest=100, hint="the name of what the values are about, such as a model"),
        "aliases": Option("words", "Also called", hint="other names of the same, as documents write them"),
        "instruction": Option("text", "Which values", hint="which values to gather, and which not, in the user's words"),
        "everywhere": Option("flag", "Also documents without the name", False, hint="reads every document, also those where no name was found"),
        "title": Option("text", "Name of the table", longest=200),
    },
    check=check, table=table, steps=steps,
    skips={NO_MATCH: "none of the names is in the text or the tables. Pictures and lists of references were not searched. Choose "
                     "“Also documents without the name” to read them too."},
)
