"""The analysis that gives documents labels (plan of the analysis jobs, §6.5): the labels come with the request, each
with what it means, and a document gets one of them, or several when that was asked for.

One request for each document, about its start, its headings and the start of each section. A label is a conclusion of
the model, so it says why, and names words of the document that show it. A document that fits no label is unclear, with
the reason. Nothing in the library changes: the labels become one new table.
"""

from typing import Any

from earth_explorer import analysis_outputs, extract_metadata
from earth_explorer.analysis_calls import Unusable, json_of
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import LABELS, Found, Kept, keep
from earth_explorer.document_index import DocumentIndex, PlaceNotFound
from earth_explorer.document_windows import Part, Places, lines, readable
from earth_explorer.settings import AppError

NAME = "classify"
UNCLEAR = "unclear"
# What the request shows: the start, and of each later section its heading and so much of its first text.
START, SECTION, CAPTION, MOST = 8_000, 600, 200, 24_000
LONGEST_REASON = 400

PROMPT = f"""You classify a document. {extract_metadata.DATA}
Each line is an element of the document: its name, such as e12, and its text. You see the start of the document, its
headings and the start of each section. "…" marks text that is left out.

Choose only among the labels below, by what they mean, and by what this document itself is or does, not by what it
cites. For each label that you choose say why in one short sentence, and copy the words of the document that show it
best, letter by letter, from one element.

Answer with JSON only:
{{"labels": [{{"name": "a label", "why": "one sentence", "at": ["e12"], "quote": "the exact words"}}]}}
When no label fits, or the text doesn't tell: {{"labels": [], "unclear": "why, in one sentence"}}"""


def shown_parts(index: DocumentIndex) -> list[Part]:
    listed = {element.order for element in extract_metadata.reference_elements(index)[0]}
    parts, size, after_heading = [], 0, False
    for element in readable(index, listed):
        if element.kind == "table":
            continue
        length = len(element.text)
        if size >= START and element.kind != "heading":
            length = min(length, CAPTION if element.kind == "caption" else SECTION if after_heading else 0)
        after_heading = element.kind == "heading" or (after_heading and element.kind == "caption")
        length = min(length, MOST - size)
        if length:
            parts.append([element.path, 0, length])
            size += length
        if size >= MOST:
            break
    return parts


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    parts = shown_parts(index)
    if not parts:
        raise Skip("There is no text in it to read.", "nothing_found")
    return [Unit("classify", "classify", "the document", {"parts": parts})]


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    if unit.stage == analysis_outputs.JOIN.name:
        return {}  # The table is made in finish.
    options, asked = context.request["options"], [False]
    names = {each["name"].casefold(): each["name"] for each in options["labels"]}
    places = Places(context.index, unit.selector["parts"])

    def read(text: str) -> dict[str, Any]:
        again, asked[0] = asked[0], True
        answer = json_of(text)
        if not isinstance(answer, dict) or not isinstance(answer.get("labels"), list):
            raise Unusable('Answer with {"labels": [...]}.')
        reason = answer.get("unclear")
        if not answer["labels"]:
            if not isinstance(reason, str) or not reason.strip():
                raise Unusable("Without a label, say why in unclear.")
            return {"labels": [], "unclear": " ".join(reason.split())[:LONGEST_REASON]}
        found: dict[str, dict[str, Any]] = {}
        for item in answer["labels"]:
            wanted = item.get("name") if isinstance(item, dict) else None
            name = names.get(" ".join(wanted.split()).casefold()) if isinstance(wanted, str) else None
            if not name:
                raise Unusable(f"{str(wanted)[:60]} is not one of the labels. They are {', '.join(names.values())}.")
            place = None
            try:
                place = places.find(item)
            except PlaceNotFound as error:
                if not again:
                    raise Unusable(f"{name}: {error}") from error
            why = item.get("why")
            found.setdefault(name, {"name": name, "why": " ".join(why.split())[:LONGEST_REASON] if isinstance(why, str) else "", "place": place})
        if len(found) > 1 and not options["several"]:
            raise Unusable("Choose exactly one label: the one that fits best.")
        return {"labels": [found[name] for name in names.values() if name in found]}

    about = "\n".join(f"- {each['name']}: {each['means']}" if each["means"] else f"- {each['name']}" for each in options["labels"])
    how = "Choose every label that fits." if options["several"] else "Choose exactly one label: the one that fits best."
    more = f"\n\nWhat else the user asks: {options['instruction']}" if options["instruction"] else ""
    return await context.ask([
        {"role": "system", "content": f"{PROMPT}\n\n{how} The labels:\n{about}{more}"},
        {"role": "user", "content": "\n".join(lines(context.index, unit.selector["parts"]))}], read)


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    if context.part == "write":
        analysis_outputs.publish_table(context)
        return
    [result] = results
    found = [Found({"label": each["name"], "why": each["why"]}, [each["place"]] if each["place"] else [], 1, "inferred") for each in result["labels"]]
    lost = [each["name"] for each in result["labels"] if not each["place"]]
    reason = result.get("unclear") or (f"The words that the model gave for {', '.join(lost)} are not in the document." if lost else None)
    keep(context, [Kept(LABELS, [each["name"] for each in result["labels"]] or [UNCLEAR], found, reason)], {})


def check(options: dict[str, Any]) -> None:
    if not options["labels"]:
        raise AppError("Give the labels, each with what it means. Suggest some to the user when they gave none.")
    if len(options["labels"]) < 2 and not options["several"]:
        raise AppError("Give at least two labels to choose from.")
    if any(each["name"].casefold() == UNCLEAR for each in options["labels"]):
        raise AppError(f"{UNCLEAR} is what a document gets that fits no label: leave it out.")


def table(request: dict[str, Any], results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    """A row for each label of a document, so that labels can be counted."""
    options = [*(each["name"] for each in request["options"]["labels"]), UNCLEAR]
    columns = [{"name": "Document", "kind": "text"}, {"name": "Label", "kind": "choice", "options": options}, {"name": "Why", "kind": "text"},
               {"name": "Words", "kind": "text"}, {"name": "Page", "kind": "integer"}, {"name": "Document ID", "kind": "text"},
               {"name": "Result ID", "kind": "text"}]
    rows = []
    for each in results:
        for found in each["found"] or [{"value": {"label": UNCLEAR, "why": each["reason"]}, "evidence": []}]:
            place = next(iter(found["evidence"]), {})
            rows.append([each["title"], found["value"]["label"], found["value"]["why"], place.get("excerpt"), place.get("page"),
                         each["document"], each["id"]])
    return columns, rows


OPERATION = Operation(
    NAME, "Classify", "Gives each document one or several labels of a list that the user chooses, with the reason", 1,
    (Stage("classify", "Reading documents", ("document", "documents"), input_characters=50_000, output_tokens=8_000),
     analysis_outputs.JOIN),
    units, run, finish,
    writes="Makes one new table in Assets. The documents don't change.",
    remarks=lambda request, baselines: ["Reads the start of each document, its headings and the start of each section, not every word."],
    options={
        "labels": Option("labels", "Labels", hint="2 to 30 labels, each with a short meaning. Suggest them when the user gave none"),
        "several": Option("flag", "Several labels for a document", False),
        "instruction": Option("text", "What else to know"),
        "title": Option("text", "Name of the table", longest=200),
    },
    check=check, table=table, steps=analysis_outputs.table_step, gaps=True,
)
