"""The job that writes one new document about many: what they say, by theme, where they disagree, and which document
says what (plan of the analysis jobs, §7.1 and §7.2).

Each document gives notes: one sentence each, with the exact words that say it. Up to eight documents go to the writer
as they are. With more, steps in between put the notes of up to eight at a time together, and keep where each came from.
The writer names the notes behind every sentence. Then a model compares each sentence with the words of the documents
themselves, not with the notes: what they don't say is left out. A number that is not in these words is never kept.
"""

import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

from earth_explorer import analysis_outputs, extract_metadata
from earth_explorer.analysis_calls import StepFailed, Unusable, json_of
from earth_explorer.analysis_operations import RESULTS, SCOPES, WRITE, Operation, Option, Skip, Stage, StepItem, Unit
from earth_explorer.analysis_results import NOTE, NOTES, Found, Kept, keep, result_texts, revision_now
from earth_explorer.document_index import DocumentIndex, PlaceNotFound
from earth_explorer.document_windows import WINDOW, Places, lines, windows
from earth_explorer.printed_numbers import numbers

NAME = "summarize"
# How many items a step puts together, and how many notes it reads and gives.
FAN_IN, MOST_READ, MOST_POINTS = 8, 200, 24
# Notes of one part of a document at most; and how many parts a document may have, as each gives one at least.
MOST_NOTES, MOST_PARTS = 8, 150
# Characters of a note, of its quote, and of a line of a result.
NOTE_LENGTH, QUOTE_LENGTH, RESULT_LENGTH = 300, 600, 300
# Characters of a passage with the text around its quote.
AROUND = 700
# Cells of a table that a note can name.
MOST_CELLS = 40
# Sentences of the document, how many are checked with one request, and how many passages of each.
MOST_SENTENCES, CHECKED_AT_ONCE, MOST_PASSAGES = 60, 15, 40
# All passages of one check: how many, with others of the same documents, and their characters.
MOST_SHOWN, PASSAGES_LENGTH = 300, 120_000
SENTENCES_IN_A_PARAGRAPH = 4
SHOWN_PROBLEMS = 10

READ_PROMPT = f"""You take notes from a part of a document, for a summary of many documents. {extract_metadata.DATA}
Each line is an element of the document: its name, such as e12, and its text; or a row of a table, such as
"e40:r3 | c1: a | c2: b".

Note what this document itself does, finds, claims, measures or leaves open: what somebody must know to compare it with
others. No remarks about its structure, and nothing that is only general knowledge. Each note is one sentence that can be
understood alone: say the name of a thing, not "our model" or "it". Keep numbers as they are printed, with what they
hold for. Quote the words that say it: "quote" is copied letter by letter from the elements in "at", a whole sentence
when there is one. For what a row of a table says, "at" is the row, such as ["e40:r3"], without "quote".

Answer with JSON only: {{"notes": [{{"text": "One sentence.", "at": ["e12"], "quote": "the exact words"}}]}}
When there is nothing to note in this part: {{"notes": []}}"""

COMBINE_PROMPT = f"""You put notes about several documents together, for a summary. {extract_metadata.DATA}
Each line is a note: its name, the numbers of the documents that it is from, and what they say.

Join notes that say the same or belong together in one point, and leave out what matters least. Each point is one or two
sentences that can be understood alone. Name the notes that it is from. When documents disagree, keep both sides and
say which document says what, by its title or the name of its subject. Never average or round numbers, and add nothing.
Every document must be in at least one point.

Answer with JSON only: {{"points": [{{"text": "What they say.", "from": ["n1", "n7"]}}]}}"""

WRITE_PROMPT = f"""You write a summary of several documents from notes about them. {extract_metadata.DATA}
Each line is a note: its name, the numbers of the documents that it is from, and what they say.

Write sections by theme, not one for each document. Start with a section that says what the documents are about
together. Where documents disagree, or report different values for the same, say so in a section of its own, with both
sides. Each sentence says one thing, is understood with the ones before it, and names in "from" all notes that it needs.
A sentence about several documents names a note of each, and one that joins two facts names the notes of both.
Say only what the notes say: no numbers, comparisons or conclusions that are not in them, and no counts of documents.
Don't write the numbers of documents or notes in the text: the app adds them.

Answer with JSON only:
{{"title": "A short title", "sections": [{{"heading": "A theme", "sentences": [{{"text": "One sentence.", "from": ["n3", "n8"]}}]}}]}}"""

CHECK_PROMPT = f"""You check sentences against passages of documents. {extract_metadata.DATA}
First come the passages, under the title of their document, then the sentences, each with the passages
that it is said to be based on. Other passages may support it too. "We", "our" and "this
paper" in a passage are the authors of that document, and what they call "our model" is what its title or text introduces.

For each sentence:
- "supported": the passages say it, all of it, in these or other words. Name in "passages" all that say it, or a part of
  it: for a sentence about several documents at least one of each, and none that says something else
- "contradicted": the passages say otherwise, such as another number
- "insufficient": the passages don't say all of it, or it says more than they do
Look at names, numbers, comparisons and what is claimed about whom. Don't use what you know yourself.

Answer with JSON only, with every sentence once:
{{"checks": [{{"sentence": "s1", "verdict": "supported", "passages": ["p2", "p5"]}},
{{"sentence": "s2", "verdict": "insufficient", "why": "in a few words"}}]}}"""

LABELS_PROMPT = """

The user defined the labels below. A sentence may say that a document, or its subject, has a label, or why, when the passages
say what its definition asks for. A definition says nothing about a document by itself."""


# A word, or a number, of a title.
NAME_WORD = r"\w+"


def values_in(text: str) -> list[set[float]]:
    """Every number in a text, with all that it can mean."""
    return [set(one.readings) for one in numbers(text)]


def invented(text: str, said: list[str], titles: list[str] | tuple[str, ...] = ()) -> str | None:
    """A number of a text that is in none of these others, as people read it. One that belongs to the name of a document, such
    as "Study 13", is known from its title. The same number elsewhere is not: a title supplies no measurements."""
    there = {value for each in said for readings in values_in(each) for value in readings}
    names = [f" {' '.join(re.findall(NAME_WORD, title.casefold()))} " for title in titles]
    for one in numbers(text):
        before, after = re.findall(NAME_WORD, text[:one.start].casefold())[-1:], re.findall(NAME_WORD, text[one.end:].casefold())[:1]
        number = " ".join(re.findall(NAME_WORD, text[one.start:one.end].casefold()))
        # With the word before it, or for a title that begins with it, the word after it.
        named = before and any(f" {before[0]} {number} " in name for name in names) or after and any(name.startswith(f" {number} {after[0]} ") for name in names)
        if not named and not set(one.readings) & there:
            return text[one.start:one.end]
    return None


# Reading documents

def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    if RESULTS in request["scope"]:
        count = sum(-(-len(text) // RESULT_LENGTH) for text in source["texts"])
        if count > MOST_READ:
            raise Skip(f"It has {len(source['texts'])} results, which is too much for a summary.", "too_long")
        return [Unit("load", "load", "its results", {"job": request["scope"][RESULTS]["job"], "most": count})]
    listed = {element.order for element in extract_metadata.reference_elements(index)[0]}
    found = windows(index, listed, request.get("window") or WINDOW)
    if not found:
        raise Skip("There is no text in it to read.", "nothing_found")
    if len(found) > MOST_PARTS:
        raise Skip(f"It is too long for a summary with others: {len(found)} parts, and at most {MOST_PARTS} can be read.", "too_long")
    most = max(1, min(MOST_NOTES, MOST_POINTS // len(found)))
    return [Unit(f"read:{number}", "read", f"page {window['page']}", {**window, "most": most}) for number, window in enumerate(found, 1)]


async def read_part(context: Any, unit: Unit) -> dict[str, Any]:
    index, selector, asked, most = context.index, unit.selector, [False], unit.selector["most"]
    places = Places(index, selector["own"], selector["before"])

    def read(text: str) -> dict[str, Any]:
        answer = json_of(text)
        given = answer if isinstance(answer, list) else answer.get("notes") if isinstance(answer, dict) else None
        if not isinstance(given, list) or not all(isinstance(note, dict) for note in given):
            raise Unusable('Answer with {"notes": [...]}, each with text, at and quote.')
        wrong, notes = [], []
        for number, note in enumerate(given, 1):
            said = " ".join(str(note.get("text") or "").split())
            if not said or len(said) > NOTE_LENGTH * 2:
                wrong.append(f"note {number}: give one sentence of at most {NOTE_LENGTH} characters in text.")
                continue
            try:
                found = places.cells(note.get("at")) or [places.find({"at": note.get("at"), "quote": note.get("quote")}, first=True)]
            except PlaceNotFound as error:
                wrong.append(f"note {number}: {error}")
                continue
            if len(found) > MOST_CELLS or sum(len(place["excerpt"]) for place in found) > QUOTE_LENGTH * 2:
                wrong.append(f"note {number}: quote at most {QUOTE_LENGTH} characters.")
                continue
            if number_ := invented(said, [passage_of(index, found)], [str(context.source["title"])]):
                wrong.append(f"note {number}: the number {number_} is not in the words that it quotes.")
                continue
            if any(places.is_own(place) for place in found):
                notes.append({"text": said, "places": found})
        if len(notes) > most and not asked[0]:
            wrong.append(f"these are {len(notes)} notes: give the {most} that matter most.")
        if wrong and not asked[0]:
            asked[0] = True
            raise Unusable(f"Correct these and give the whole answer again: {' '.join(wrong[:SHOWN_PROBLEMS])}")
        return {"notes": notes[:most], "left_out": len(wrong) + max(0, len(notes) - most)}

    focus = f"\n\nWhat the user wants to know, which these notes are for: {context.request['options']['instruction']}" \
        if context.request["options"]["instruction"] else ""
    head = [f"The document: {' '.join(str(context.source['title']).split())[:300]}"]
    if selector["before"]:
        head += ["What comes before this part, only to understand it:", *lines(index, selector["before"]), "", "The part to read:"]
    return await context.ask([
        {"role": "system", "content": f"{READ_PROMPT}\n\nAt most {most} {'note' if most == 1 else 'notes'}, fewer when less matters.{focus}"},
        {"role": "user", "content": "\n".join([*head, *lines(index, selector["own"])])}], read)


def passage_of(index: DocumentIndex, places: list[dict[str, Any]], *, cited_cells_only: bool = False) -> str:
    """The words around a quote or the cells of its row, with the document's own headers. For a prior extraction
    use only the cited cells, as other cells in the row may belong to a different result."""
    found = []
    for place in places:
        if place["kind"] != "cell":
            path, start, end = place["selector"]["spans"][0]
            text = index.by_path[path].text
            if len(place["selector"]["spans"]) > 1 or end - start >= AROUND:
                found.append(place["excerpt"])
                continue
            # With the text around it, as "The approach needs 5 s" says little without the sentence before it.
            room = (AROUND - (end - start)) // 2
            first = 0 if start <= room else text.find(" ", start - room, start) + 1 or start
            last = len(text) if len(text) - end <= room else max(text.rfind(" ", end, end + room), end)
            found.append(text[first:last])
            continue
        table = index.by_path[place["selector"]["table"]]
        if cited_cells_only:
            cell = next(cell for cell in table.cells if cell.path == place["selector"]["cell"])
            found.append(": ".join([*(header.text for header in index.headers(table, cell)), cell.text]))
            continue
        found.append(" | ".join(": ".join([*(header.text for header in index.headers(table, cell)), cell.text])
                                for cell in table.cells if cell.row == place["selector"]["row"] and cell.text))
    return ("; " if cited_cells_only else " / ").join(dict.fromkeys(found))


async def load_results(context: Any, unit: Unit) -> dict[str, Any]:
    """The labels or rows of an earlier job as notes, with the places that they had."""
    wanted = context.request["scope"][RESULTS]

    def load() -> list[dict[str, Any]]:
        with context.assets.catalogue.reading() as db:
            if revision_now(db, wanted["job"]) != wanted["revision"]:
                raise StepFailed(f"The results of job #{wanted['job']} changed after Start. Ask for a new job.", "changed")
            return [{"text": text, "result": change, "labels": labels, "places": [
                {"kind": row["kind"], "selector": json.loads(row["selector"]), "excerpt": row["excerpt"], "content_sha256": row["content_sha256"],
                 "page": row["page"]} for row in places]} for change, text, labels, places in result_texts(db, wanted["job"], context.source["asset_id"])]

    return {"notes": await context.jobs.record(load), "left_out": 0}


def finish_reading(context: Any, results: list[dict[str, Any]]) -> None:
    kept, seen = [], set()
    for position, result in enumerate(results, 1):
        for note in result["notes"]:
            places = note["places"]
            mark = (note["text"].casefold(), json.dumps([place["selector"] for place in places], sort_keys=True))
            if mark in seen:
                continue
            seen.add(mark)
            # The passage is what sentences are checked against: only words of the document, also when the note is a label that
            # an earlier job gave, with its reasons.
            passage = passage_of(context.index, places, cited_cells_only="result" in note and not note.get("labels"))
            value = {"text": note["text"], "passage": passage[:QUOTE_LENGTH * 2],
                     **({"result": note["result"], "labels": note.get("labels", [])} if "result" in note else {})}
            kept.append(Kept(f"{NOTE}{len(kept) + 1}", note["text"], [Found(value, places, position, "transcribed" if "result" in note else "inferred")]))
    left_out = sum(result["left_out"] for result in results)
    notes = {"notes": len(kept), "windows": len(results), "left_out": left_out, "complete": context.complete}
    keep(context, kept or [Kept(NOTES, None, [], "It has nothing for this summary.", "none_found")], notes)


# Putting notes together

def steps(readers: list[tuple[int, list[Unit]]], first: int, request: dict[str, Any]) -> list[StepItem]:
    """At most FAN_IN neighbours in one step, and no more notes than fit in a request, layer by layer until the writer can
    read all. So the plan is known before Start: 27 documents make groups of 8, 8, 8 and 3."""
    layer = [(ordinal, sum(unit.selector["most"] for unit in units), f"document {ordinal}") for ordinal, units in readers]
    places = {ordinal: place for place, (ordinal, _) in enumerate(readers, 1)}
    found: list[StepItem] = []
    level = 1
    while len(layer) > FAN_IN or sum(most for _, most, _ in layer) > MOST_READ:
        groups: list[list[tuple[int, int, str]]] = [[]]
        for each in layer:
            if groups[-1] and (len(groups[-1]) == FAN_IN or sum(most for _, most, _ in groups[-1]) + each[1] > MOST_READ):
                groups.append([])
            groups[-1].append(each)
        layer = []
        for group in groups:
            if len(group) == 1 and group[0][1] <= MOST_POINTS:
                layer.append(group[0])  # Nothing to put together.
                continue
            ordinal = first + len(found)
            if level == 1:
                numbers_ = [places[each[0]] for each in group]
                label = f"Combine {f'documents {numbers_[0]} to {numbers_[-1]}' if len(group) > 1 else f'the notes of document {numbers_[0]}'}"
            else:
                label = f"Combine {len(group)} parts"
            found.append(StepItem("combine", label, tuple(each[0] for each in group), (Unit("combine", "combine", "their notes"),)))
            layer.append((ordinal, MOST_POINTS, label))
        level += 1
    checks = tuple(Unit(f"check:{number}", "check", f"sentences {number * CHECKED_AT_ONCE - CHECKED_AT_ONCE + 1} to {number * CHECKED_AT_ONCE}",
                        {"part": number}) for number in range(1, -(-MOST_SENTENCES // CHECKED_AT_ONCE) + 1))
    return [*found, StepItem("write", "Write the summary", tuple(each[0] for each in layer), (Unit("draft", "draft", "the text"), *checks))]


def entries_of(context: Any) -> list[dict[str, Any]]:
    """What the items before this one gave, in their order: text, and the findings that it is from."""
    job, found = context.item.job_no, []
    with context.assets.catalogue.reading() as db:
        for row in db.execute("SELECT s.input, i.part, j.state FROM analysis_step_inputs s JOIN document_analysis_items i ON i.job_no = s.job_no "
                              "AND i.ordinal = s.input JOIN job_items j ON j.job_no = s.job_no AND j.ordinal = s.input "
                              "WHERE s.job_no = ? AND s.ordinal = ? ORDER BY s.input", (job, context.item.ordinal)).fetchall():
            if row["state"] != "done":
                continue  # Left out by the user, or no longer there.
            if row["part"] == "read":
                notes = db.execute("SELECT f.finding_id, f.value, f.field FROM analysis_findings f JOIN analysis_changes c USING (job_no, ordinal, field) "
                                   "WHERE f.job_no = ? AND f.ordinal = ? AND c.state = 'found'", (job, row["input"])).fetchall()
                notes.sort(key=lambda note: int(note["field"].partition(":")[2]))
                found += [{"text": json.loads(note["value"])["text"], "findings": [note["finding_id"]], "input": row["input"]} for note in notes]
            else:
                result = json.loads(db.execute("SELECT result FROM analysis_units WHERE job_no = ? AND ordinal = ? AND position = 1",
                                               (job, row["input"])).fetchone()[0])
                found += [{**point, "input": row["input"]} for point in result["points"]]
    return found


def support_of(context: Any, findings: list[str]) -> dict[str, dict[str, Any]]:
    """The place and the document of each finding."""
    with context.assets.catalogue.reading() as db:
        rows = db.execute(
            "SELECT f.finding_id, f.ordinal, f.value, s.title, e.evidence_id, e.page, e.excerpt FROM analysis_findings f "
            "JOIN document_analysis_items i USING (job_no, ordinal) JOIN analysis_sources s ON s.job_no = i.job_no AND s.position = i.position "
            "JOIN analysis_finding_evidence l USING (finding_id) JOIN analysis_evidence e USING (evidence_id) "
            "WHERE f.job_no = ? AND f.finding_id IN (SELECT value FROM json_each(?)) ORDER BY f.ordinal, l.position",
            (context.item.job_no, json.dumps(findings))).fetchall()
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        value = json.loads(row["value"])
        # Older summaries could store a model's unit in the passage of a result. Fall back to its original excerpts.
        if "result" in value and "labels" not in value:
            value.pop("passage", None)
        if row["finding_id"] in found:  # A row of an earlier job has a place for each value.
            found[row["finding_id"]]["evidence_ids"].append(row["evidence_id"])
            if "passage" not in value:
                found[row["finding_id"]]["passage"] += f" / {row['excerpt']}"
        else:
            # A job of an earlier version of the app may have no passage, and then has its places.
            found[row["finding_id"]] = {"finding_id": row["finding_id"], "evidence_ids": [row["evidence_id"]], "ordinal": row["ordinal"], "title": row["title"],
                                        "page": row["page"], "passage": value.get("passage") or row["excerpt"], "labels": value.get("labels", [])}
    return found


def notes_of(context: Any, ordinals: list[int]) -> list[str]:
    """The findings of all notes of these documents."""
    with context.assets.catalogue.reading() as db:
        return [row[0] for row in db.execute(
            "SELECT f.finding_id FROM analysis_findings f JOIN analysis_changes c USING (job_no, ordinal, field) WHERE f.job_no = ? "
            "AND c.state = 'found' AND f.ordinal IN (SELECT value FROM json_each(?)) ORDER BY f.ordinal, f.rowid",
            (context.item.job_no, json.dumps(ordinals)))]


def note_lines(entries: list[dict[str, Any]], support: dict[str, dict[str, Any]]) -> list[str]:
    """The titles of the documents, and each note with its name and theirs."""
    titles = {each["ordinal"]: each["title"] for each in support.values()}
    found = ["The documents:", *(f"{ordinal}. {' '.join(title.split())[:200]}" for ordinal, title in sorted(titles.items())), "", "The notes:"]
    for number, entry in enumerate(entries, 1):
        documents = sorted({support[one]["ordinal"] for one in entry["findings"]})
        found.append(f"n{number} [{', '.join(map(str, documents))}]: {entry['text']}")
    return found


def named(value: Any, entries: list[dict[str, Any]]) -> list[int]:
    """The notes that an answer names, by their place. Raises PlaceNotFound for one that isn't there."""
    given = [value] if isinstance(value, str) else value
    if not isinstance(given, list) or not given:
        raise PlaceNotFound('name its notes in "from", such as ["n1"].')
    found = []
    for name in given:
        match = re.fullmatch(r"\s*n?(\d{1,4})\s*", str(name), re.IGNORECASE)
        if not match or not 1 <= int(match[1]) <= len(entries):
            raise PlaceNotFound(f"there is no note {str(name)[:20]}.")
        found.append(int(match[1]) - 1)
    return list(dict.fromkeys(found))


def plain(text: Any) -> str:
    """A sentence without the numbers of notes or documents that a model may add at its end."""
    return " ".join(re.sub(r"\s*[\[(](?:n?\d{1,4}(?:\s*[,;]\s*)?)+[\])](?=\s*[.!?]?\s*$)", "", str(text or "")).split())


async def combine(context: Any, unit: Unit) -> dict[str, Any]:
    entries = await context.jobs.record(entries_of, context)
    if len(entries) <= 1:
        return {"points": [{"text": each["text"], "findings": each["findings"]} for each in entries], "left_out": 0}
    support = await context.jobs.record(support_of, context, [one for each in entries for one in each["findings"]])
    asked = [False]
    needed = {support[one]["ordinal"] for each in entries for one in each["findings"]}

    def read(text: str) -> dict[str, Any]:
        answer = json_of(text)
        given = answer if isinstance(answer, list) else answer.get("points") if isinstance(answer, dict) else None
        if not isinstance(given, list) or not given or not all(isinstance(point, dict) for point in given):
            raise Unusable('Answer with {"points": [...]}, each with text and from.')
        wrong, points, used = [], [], set()
        for number, point in enumerate(given, 1):
            said = plain(point.get("text"))
            try:
                chosen = named(point.get("from"), entries)
            except PlaceNotFound as error:
                wrong.append(f"point {number}: {error}")
                continue
            if not said or len(said) > NOTE_LENGTH * 2:
                wrong.append(f"point {number}: give at most {NOTE_LENGTH} characters in text.")
                continue
            if number_ := invented(said, [support[f]["passage"] for one in chosen for f in entries[one]["findings"]],
                                    [support[f]["title"] for one in chosen for f in entries[one]["findings"]]):
                wrong.append(f"point {number}: the number {number_} is not in the notes that it is from.")
                continue
            used |= set(chosen)
            points.append({"text": said, "findings": list(dict.fromkeys(finding for one in chosen for finding in entries[one]["findings"]))})
        if len(points) > MOST_POINTS:
            wrong.append(f"these are {len(points)} points: give at most {MOST_POINTS}.")
        missing = needed - {support[finding]["ordinal"] for point in points[:MOST_POINTS] for finding in point["findings"]}
        if missing:
            wrong.append(f"no point is from document {', '.join(map(str, sorted(missing)))}.")
        if wrong and not asked[0]:
            asked[0] = True
            raise Unusable(f"Correct these and give the whole answer again: {' '.join(wrong[:SHOWN_PROBLEMS])}")
        points = points[:MOST_POINTS]
        # No document is lost here: one that the model left out twice keeps its first note, in the place of a point from
        # documents that have others.
        for ordinal in sorted(needed - {support[finding]["ordinal"] for point in points for finding in point["findings"]}):
            first = next(each for each in entries if support[each["findings"][0]]["ordinal"] == ordinal)
            points.append({"text": first["text"], "findings": first["findings"]})
        if not points:
            raise Unusable("None of these points can be used.")
        while len(points) > MOST_POINTS:
            counts: dict[int, int] = {}
            for point in points:
                for ordinal in {support[finding]["ordinal"] for finding in point["findings"]}:
                    counts[ordinal] = counts.get(ordinal, 0) + 1
            spare = next((place for place in range(len(points) - 1, -1, -1)
                          if all(counts[support[finding]["ordinal"]] > 1 for finding in points[place]["findings"])), len(points) - 1)
            del points[spare]
        return {"points": points, "left_out": len(entries) - len(used)}

    return await context.ask([
        {"role": "system", "content": f"{COMBINE_PROMPT}\n\nAt most {MOST_POINTS} points.{focus_of(context)}"},
        {"role": "user", "content": "\n".join(note_lines(entries, support))}], read)


def labels_of(context: Any, passages: list[dict[str, Any]]) -> list[str]:
    """Only define labels assigned to results in this check. Definitions explain a category and supply no measurements."""
    wanted = context.request["scope"].get(RESULTS)
    assigned = {name for passage in passages for name in passage["labels"]}
    if not wanted or not assigned:
        return []
    with context.assets.catalogue.reading() as db:
        row = db.execute("SELECT request FROM analysis_requests WHERE job_no = ?", (wanted["job"],)).fetchone()
    labels = json.loads(row["request"])["options"].get("labels") if row else None
    return [f"{each['name']}: {each['means']}" for each in labels or () if each["name"] in assigned and each.get("means")]


def focus_of(context: Any) -> str:
    wanted = context.request["options"]["instruction"]
    return f"\n\nWhat the user asks for, which decides what matters: {wanted}" if wanted else ""


# Writing and checking

async def draft(context: Any, unit: Unit) -> dict[str, Any]:
    entries = await context.jobs.record(entries_of, context)
    if not entries:
        return {"title": None, "sentences": [], "left_out": 0}
    support = await context.jobs.record(support_of, context, [one for each in entries for one in each["findings"]])
    asked = [False]

    def read(text: str) -> dict[str, Any]:
        answer = json_of(text)
        sections = answer.get("sections") if isinstance(answer, dict) else None
        if not isinstance(sections, list) or not sections or not all(isinstance(each, dict) and isinstance(each.get("sentences"), list) for each in sections):
            raise Unusable('Answer with {"title": ..., "sections": [{"heading": ..., "sentences": [{"text": ..., "from": [...]}]}]}.')
        wrong, found = [], []
        for section in sections:
            heading = " ".join(str(section.get("heading") or "").split())[:200] or "Summary"
            for sentence in section["sentences"]:
                said = plain(sentence.get("text")) if isinstance(sentence, dict) else ""
                number = f"“{said[:60]}”"
                try:
                    chosen = named(sentence.get("from") if isinstance(sentence, dict) else None, entries)
                except PlaceNotFound as error:
                    wrong.append(f"{number}: {error}")
                    continue
                if not said or len(said) > NOTE_LENGTH * 3:
                    wrong.append(f"{number}: give one sentence.")
                    continue
                findings = list(dict.fromkeys(finding for one in chosen for finding in entries[one]["findings"]))
                passages = [support[finding] for finding in findings]
                if number_ := invented(said, [each["passage"] for each in passages], [each["title"] for each in passages]):
                    wrong.append(f"{number}: the number {number_} is not in what the documents say there.")
                    found.append({"heading": heading, "text": said, "findings": findings, "invented": number_})
                    continue
                found.append({"heading": heading, "text": said, "findings": findings})
        if len(found) > MOST_SENTENCES:
            wrong.append(f"these are {len(found)} sentences: write at most {MOST_SENTENCES}.")
        if (wrong or not found) and not asked[0]:
            asked[0] = True
            raise Unusable(f"Correct these and give the whole answer again: {' '.join(wrong[:SHOWN_PROBLEMS]) or 'there is no sentence.'}")
        if not found:
            raise Unusable("There is no sentence to use.")
        title = " ".join(str(answer.get("title") or "").split())[:200] or None
        return {"title": title, "sentences": found[:MOST_SENTENCES], "left_out": max(0, len(found) - MOST_SENTENCES)}

    return await context.ask([
        {"role": "system", "content": f"{WRITE_PROMPT}\n\nAt most {MOST_SENTENCES} sentences.{focus_of(context)}"},
        {"role": "user", "content": "\n".join(note_lines(entries, support))}], read)


def chosen_support(findings: list[str], support: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The passages that a sentence is checked against: at most MOST_PASSAGES, first one of each document."""
    found = [support[finding] for finding in dict.fromkeys(findings)]
    first, seen = [], set()
    for each in found:
        if each["ordinal"] not in seen:
            seen.add(each["ordinal"])
            first.append(each)
    return sorted([*first, *(each for each in found if each not in first)][:MOST_PASSAGES], key=lambda each: each["ordinal"])


async def check_part(context: Any, unit: Unit) -> dict[str, Any]:
    part = unit.selector["part"]
    # A number that is not in the passages was found without a model.
    batch = {f"s{number}": each for number, each in enumerate(context.results[0]["sentences"], 1)
             if (number - 1) // CHECKED_AT_ONCE == part - 1 and "invented" not in each}
    if not batch:
        return {"verdicts": {}}
    support = await context.jobs.record(support_of, context, [one for each in batch.values() for one in each["findings"]])
    given = {name: chosen_support(each["findings"], support) for name, each in batch.items()}
    # Each passage once, under its document, with what else its documents say: a writer names the note with a result, and
    # not always the one with the method.
    shown_ = {one["finding_id"]: one for each in given.values() for one in each}
    others = await context.jobs.record(notes_of, context, sorted({one["ordinal"] for one in shown_.values()}))
    support |= await context.jobs.record(support_of, context, [one for one in others if one not in support])
    for finding in others[:max(0, MOST_SHOWN - len(shown_))]:
        shown_.setdefault(finding, support[finding])
    passages = sorted(shown_.values(), key=lambda one: one["ordinal"])
    names = {one["finding_id"]: f"p{number}" for number, one in enumerate(passages, 1)}
    by_name = {name: support[finding] for finding, name in names.items()}
    room = max(300, PASSAGES_LENGTH // len(passages))
    labels = await context.jobs.record(labels_of, context, passages)
    asked = [False]

    def read(text: str) -> dict[str, Any]:
        answer = json_of(text)
        checks = answer if isinstance(answer, list) else answer.get("checks") if isinstance(answer, dict) else None
        if not isinstance(checks, list):
            raise Unusable('Answer with {"checks": [...]}, each with sentence, verdict and why.')
        found: dict[str, dict[str, Any]] = {}
        wrong: list[str] = []
        for each in checks:
            name = str(each.get("sentence") or "").strip().casefold() if isinstance(each, dict) else ""
            verdict = str(each.get("verdict") or "").strip().casefold() if isinstance(each, dict) else ""
            if name in batch and verdict in ("supported", "contradicted", "insufficient"):
                found[name] = {"verdict": verdict, "why": " ".join(str(each.get("why") or "").split())[:300] or None}
                if verdict == "supported":
                    named_ = each.get("passages") if isinstance(each.get("passages"), list) else []
                    chosen = [by_name[one] for one in dict.fromkeys(str(one).strip().casefold() for one in named_) if one in by_name]
                    number = invented(batch[name]["text"], [one["passage"][:room] for one in chosen], [one["title"] for one in chosen])
                    if not chosen or number:
                        reason = f"the number {number} is not in the passages that you name" if chosen else "name the passages that say it"
                        wrong.append(f"{name}: {reason}.")
                        found[name] = {"verdict": "insufficient", "why": f"The number {number} is not in what supports it." if chosen else "No passage was named for it."}
                    else:
                        found[name]["findings"] = [one["finding_id"] for one in chosen]
        missing = [name for name in batch if name not in found]
        if missing:
            wrong.append(f"there is no verdict for {', '.join(missing[:10])}: give one for every sentence, supported, contradicted or insufficient.")
        if wrong and not asked[0]:
            asked[0] = True
            raise Unusable(f"Correct these and give the whole answer again: {' '.join(wrong[:SHOWN_PROBLEMS])}")
        return {"verdicts": {**{name: {"verdict": "insufficient", "why": "The model gave no verdict."} for name in missing}, **found}}

    shown, title = [], None
    for one in passages:
        if one["ordinal"] != title:
            title = one["ordinal"]
            shown.append(f"“{' '.join(one['title'].split())[:200]}”:")
        shown.append(f"{names[one['finding_id']]}: {one['passage'][:room]}")
    shown += ["", "The sentences:"]
    shown += [f"{name} [{', '.join(names[one['finding_id']] for one in given[name])}]: {each['text']}" for name, each in batch.items()]
    defined = "\n- ".join((LABELS_PROMPT, *labels)) if labels else ""
    return await context.ask([{"role": "system", "content": CHECK_PROMPT + defined}, {"role": "user", "content": "\n".join(shown)}], read)


async def run(context: Any, unit: Unit) -> Any:
    return await {"read": read_part, "load": load_results, "combine": combine, "draft": draft, "check": check_part}[unit.stage](context, unit)


def finish(context: Any, results: list[Any]) -> None:
    if context.part == "read":
        finish_reading(context, results)
    elif context.part == "write":
        finish_writing(context, results)


def finish_writing(context: Any, results: list[Any]) -> None:
    drafted, verdicts = results[0], {name: verdict for result in results[1:] for name, verdict in result["verdicts"].items()}
    support = support_of(context, [one for each in [*drafted["sentences"], *verdicts.values()] for one in each.get("findings") or []])
    statements = []
    for number, each in enumerate(drafted["sentences"], 1):
        verdict = {"verdict": "insufficient", "why": f"The number {each['invented']} is not in the documents there."} if "invented" in each \
            else verdicts[f"s{number}"]
        statements.append({"heading": each["heading"], "text": each["text"], "support": sorted(
            (support[one] for one in verdict.get("findings") or each["findings"]), key=lambda one: one["ordinal"]), "verdict": verdict["verdict"],
                           "reason": None if verdict["verdict"] == "supported" else verdict["why"]})
    title = context.request["options"]["title"] or drafted["title"] or analysis_outputs.title_of(context)
    paragraphs = laid_out(statements)

    def write(target: Path, sources: list[dict[str, Any]]) -> dict[str, Any]:
        return write_document(target, title, paragraphs, sources_shown(context, statements, sources), context)

    analysis_outputs.publish_document(context, statements, write, lambda index: places_of(index, paragraphs))


def laid_out(statements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The paragraphs, with where each sentence is in its text. Documents have numbers in the order that they are cited."""
    cited: dict[int, int] = {}
    found: list[dict[str, Any]] = []
    for position, each in enumerate(statements, 1):
        if each["verdict"] != "supported":
            continue
        last = found[-1] if found else None
        if not last or last["heading"] != each["heading"] or len(last["sentences"]) == SENTENCES_IN_A_PARAGRAPH:
            last = {"heading": each["heading"], "text": "", "sentences": []}
            found.append(last)
        marks = sorted({cited.setdefault(one["ordinal"], len(cited) + 1) for one in each["support"]})
        text = f"{each['text']} [{', '.join(map(str, marks))}]"
        start = len(last["text"]) + (1 if last["text"] else 0)
        last["text"] = f"{last['text']} {text}".strip()
        last["sentences"].append((position, start, start + len(text)))
    return found


def sources_shown(context: Any, statements: list[dict[str, Any]], sources: list[dict[str, Any]]) -> dict[str, list[str]]:
    """The documents under the text: cited, with the pages, and the others with what became of them."""
    cited: dict[int, set[int]] = {}
    for each in statements:
        if each["verdict"] == "supported":
            for one in each["support"]:
                cited.setdefault(one["ordinal"], set()).add(one["page"])
    with context.assets.catalogue.reading() as db:
        about = {row["ordinal"]: row for row in db.execute(
            "SELECT i.ordinal, s.title, s.asset_id, s.number, j.reason FROM document_analysis_items i JOIN analysis_sources s USING (job_no, position) "
            "JOIN job_items j USING (job_no, ordinal) WHERE i.job_no = ?", (context.item.job_no,))}

    def named_(ordinal: int) -> str:
        row = about[ordinal]
        return f"{' '.join(row['title'].split())}, {row['asset_id'][:8]}_v{row['number']}"

    found: dict[str, list[str]] = {"used": [], "none": [], "failed": [], "excluded": []}
    for number, (ordinal, pages) in enumerate(cited.items(), 1):
        there = sorted(page for page in pages if page)
        found["used"].append(f"[{number}] {named_(ordinal)}" + (f", {'page' if len(there) == 1 else 'pages'} {', '.join(map(str, there))}" if there else ""))
    for each in sources:
        if each["ordinal"] not in cited:
            reason = about[each["ordinal"]]["reason"]
            found[each["disposition"]].append(named_(each["ordinal"]) + (f": {reason}" if reason and each["disposition"] != "none" else ""))
    return found


def write_document(target: Path, title: str, paragraphs: list[dict[str, Any]], sources: dict[str, list[str]], context: Any) -> dict[str, Any]:
    from docling_core.types.doc import DocItemLabel, DoclingDocument

    document = DoclingDocument(name=title[:100])
    document.add_title(text=title)
    model = context.routes[WRITE].name
    count = sum(len(each) for each in sources.values())
    document.add_text(label=DocItemLabel.TEXT, text=(
        f"Written by {model} on {date.today().isoformat()} from {len(sources['used'])} of {count} {'document' if count == 1 else 'documents'}, in job "
        f"#{context.item.job_no} of Earth Explorer. Each sentence was compared with the passages that it cites, by a model. It can still be "
        "wrong or miss something: the numbers in brackets lead to the sources."))
    texts, heading = 2, None
    for each in paragraphs:
        if each["heading"] != heading:
            heading = each["heading"]
            document.add_heading(text=heading, level=1)
            texts += 1
        document.add_text(label=DocItemLabel.TEXT, text=each["text"])
        texts += 1
    for name, heading in (("used", "Sources"), ("none", "Read, and not cited"), ("failed", "Could not be read"), ("excluded", "Not read")):
        if sources[name]:
            document.add_heading(text=heading, level=1)
            group = document.add_list_group(name=heading)
            for line in sources[name]:
                document.add_list_item(text=line, parent=group)
            texts += 1 + len(sources[name])
    document.save_as_doclang_archive(target)
    return {"title": title, "texts": texts, "tables": 0}


def places_of(index: DocumentIndex, paragraphs: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Where each sentence is in the document as it was saved, by its position."""
    def same(text: str) -> str:
        return " ".join(unicodedata.normalize("NFC", text).split())

    found: dict[int, dict[str, Any]] = {}
    order = 0
    for each in paragraphs:
        element = next((one for one in index.elements if one.order > order and same(one.text) == same(each["text"])), None)
        if element:
            order = element.order
            for position, start, end in each["sentences"]:
                found[position] = {"spans": [[element.path, start, end]]}
    return found


OPERATION = Operation(
    NAME, "Summarize", "Reads each document, puts what they say together, and writes one new document about all of them, by theme, with "
    "where they disagree. Every sentence cites its documents", 2,
    (Stage("read", "Reading documents", ("part", "parts"), input_characters=50_000, output_tokens=8_000, timeout=240, together="reading", least_output=4_000),
     Stage("load", "Taking the results", ("document", "documents"), None, seconds=0.2),
     Stage("combine", "Combining", ("step", "steps"), input_characters=100_000, output_tokens=16_000, timeout=300),
     Stage("draft", "Writing", ("text", "texts"), WRITE, input_characters=100_000, output_tokens=24_000, timeout=420),
     Stage("check", "Checking the sentences", ("part", "parts"), input_characters=160_000, output_tokens=8_000, timeout=300, together="checking")),
    units, run, finish,
    writes="Makes one new document in the library. The documents that it is about don't change.",
    remarks=lambda request, baselines: [
        "Sentences that the documents don't say, or with a number that is not in them, are left out. The check gets the passages that are cited, "
        "with the titles of their documents, and names those that say it." + ("" if RESULTS in request["scope"] else " Pictures and lists of references are not read.")],
    scopes=(*SCOPES, RESULTS),
    options={
        "instruction": Option("text", "What it is about", hint="what the user wants to know, such as compare the approaches to table structure"),
        "title": Option("text", "Title", longest=200, hint="only when the user gives one"),
    },
    steps=steps, windows=(WINDOW, 8_000, 5_000, 3_000),
)
