"""The analysis that gives each document its type (plan of the analysis jobs, §6.5): one place in the list of
document_types.py, such as Research › Academic Literature › Journal Article, which becomes its document_type in the
metadata.

One request for each document, about its start, its headings and the start of each section, as in classify_documents.py,
whose labels the user gives. The model chooses by what the document is and does, not by what it is about, and stops at a
family or a domain when no type fits. It names words of the document that show it. A document that has a type is skipped.
"""

from typing import Any

from earth_explorer import extract_metadata
from earth_explorer.analysis_calls import Unusable, json_of
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import Found, Proposal, publish
from earth_explorer.classify_documents import LONGEST_REASON, shown_parts
from earth_explorer.document_index import DocumentIndex, PlaceNotFound
from earth_explorer.document_types import PLACES, VERSION, listed
from earth_explorer.document_windows import Places, lines

NAME = "classify_types"
FIELD = "document_type"

PROMPT = f"""You say which type of document a document is. {extract_metadata.DATA}
Each line is an element of the document: its name, such as e12, and its text. You see the start of the document, its
headings and the start of each section. "…" marks text that is left out.

Choose one place in the list below: a type, which has two dots in its name. How to choose:
- By what the document itself is and does, and how it is built: not by its subject, its publisher or what it cites. A
  journal article about laws is a journal article, and one about an oil field too.
- The most specific type that surely fits. When none fits, choose the family, with one dot, and when no family fits, the
  domain, without a dot. Never force a document into a type.
- When it serves two purposes, choose the main one.

Say why in one short sentence, and copy the words of the document that show it best, letter by letter, from one element.

{listed()}

Answer with JSON only: {{"type": "a name from the list", "why": "one sentence", "at": ["e12"], "quote": "the exact words"}}
When the text doesn't tell at all: {{"type": null, "why": "one sentence"}}"""


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    if source["baseline"][FIELD]["value"] is not None:
        if FIELD in source["typed"]:
            raise Skip("You typed its type, which stays.", "has_type")
        if request["options"]["write"] == "fill_missing":
            raise Skip("It has a type already.", "has_type")
    parts = shown_parts(index)
    if not parts:
        raise Skip("There is no text in it to read.", "nothing_found")
    return [Unit("type", "type", "the document", {"parts": parts})]


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    asked, places = [False], Places(context.index, unit.selector["parts"])

    def read(text: str) -> dict[str, Any]:
        again, asked[0] = asked[0], True
        answer = json_of(text)
        if not isinstance(answer, dict) or "type" not in answer:
            raise Unusable('Answer with {"type": "..."}.')
        why = " ".join(answer["why"].split())[:LONGEST_REASON] if isinstance(answer.get("why"), str) else ""
        if answer["type"] is None:
            return {"type": None, "why": why}
        chosen = PLACES.get(answer["type"].strip().lower()) if isinstance(answer["type"], str) else None
        if not chosen:
            raise Unusable(f"{str(answer['type'])[:80]} is not in the list. Give a name exactly as it is there, such as research.literature.journal_article.")
        place = None
        try:
            place = places.find(answer)
        except PlaceNotFound as error:
            if not again:
                raise Unusable(str(error)) from error
        return {"type": chosen.id, "why": why, "place": place, "version": VERSION}

    return await context.ask([
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": "\n".join(lines(context.index, unit.selector["parts"]))}], read)


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    [result] = results
    notes: dict[str, Any] = {}
    proposals = []
    if result["type"]:
        path = PLACES[result["type"]].path
        each = Proposal(FIELD, path, [Found(path, [result["place"]] if result["place"] else [], 1, "inferred")])
        each.remarks += [result["why"]] if result["why"] else []
        each.doubts += [] if result["place"] else ["The words that the model gave for it are not in the document."]
        proposals.append(each)
        notes = {"type": result["type"], "types_version": result["version"]}
    else:
        proposals.append(Proposal(FIELD, None, [], remarks=[result["why"] or "The text doesn't tell."]))
    publish(context, proposals, notes, context.request["options"]["write"])


def writes(request: dict[str, Any]) -> str:
    how = {"review": "Nothing is saved before you accept it.", "overwrite": "Each document gets its type, also in place of the one that is there. What you typed stays.",
           "fill_missing": "Each document gets its type. Those that have one are skipped."}[request["options"]["write"]]
    return f"{how} It is in the metadata, and each can be undone. The files stay as they are."


OPERATION = Operation(
    NAME, "Classify documents by type",
    "Says which type of document each one is, such as a journal article, a thesis or an invoice, from a fixed list of domains, families and types, "
    "and saves it as document_type in its metadata. For labels of the user's own, use classify", 1,
    (Stage("type", "Reading documents", ("document", "documents"), input_characters=60_000, output_tokens=6_000),),
    units, run, finish,
    options={"write": Option("choice", "Save", "fill_missing", ("fill_missing", "overwrite", "review"),
                             ("where there is no type", "overwrite the type that is there", "only after your review"),
                             hint="overwrite only when the user asks to classify again documents that have a type; what they typed stays. "
                                  "review only when the user asks to check the results before they are saved")},
    fields=(FIELD,), writes_for=writes, skips={"has_type": "They have a type already"},
    remarks=lambda request, baselines: ["Reads the start of each document, its headings and the start of each section, not every word."],
)
