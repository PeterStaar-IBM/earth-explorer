"""The analysis that repairs the levels of headings (plan of the analysis jobs, §6.3). A converter often gives all the
headings of a document the same level, or puts 3.1 next to 3. A model reads every heading in its order and says how deep
each is; for a long document it first reads all of them to see how it is built, and then goes through them in parts, each
with the levels that the headings before it got. The changed levels become one new version of the document.

A program checks the answer: a number such as 3.1 puts its heading right below 3, a heading is at most one level below
the one before it, and a repeated heading keeps its level. What the model got wrong is asked for once again, and then
set by these rules. Nothing but levels can change: no words, no order, and no text becomes a heading.
"""

import re
from collections.abc import Sequence
from typing import Any

from earth_explorer import evidence, extract_metadata
from earth_explorer.analysis_calls import StepFailed, Unusable, json_of
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import Found
from earth_explorer.archive_editor import HEADING, fixed
from earth_explorer.contents import parents
from earth_explorer.document_edits import Proposed, save
from earth_explorer.document_index import DocumentIndex, Element, Span

NAME = "repair_headings"
# The headings of one request, and how many before them it shows with the levels that they got.
PART, SHOWN_BEFORE = 80, 12
MOST_HEADINGS = 1000
DEEPEST = 8
# Of a heading, and of the text below it.
WORDS, BELOW = 160, 90
LONGEST_PLAN, LONGEST_WHY = 1_200, 300
# 3, 3.1, A.2 or Appendix B, at the start of a heading. 3.0 is 3.
NUMBER = re.compile(r"(?:(?:appendix|annex|anhang|annexe|chapter|section|part)\s+)?(\d{1,3}|[A-Z])((?:\.\d{1,3})*)(?:[.):]|\.?\s*[–—-])?(?=\s|$)", re.IGNORECASE)

RULES = f"""{extract_metadata.DATA}

Level 1 is only for the title of the whole document. Its highest sections, such as chapters, Abstract and References,
have level 2, what is inside them level 3, and so on. A heading is at most one level below the heading before it.
Numbers count: 3.1 is one level below 3, and 3.1.2 one below 3.1. A heading without a number has the level of others of
its kind: look at its words, its capitals, the headings around it and the text below it. A heading that is repeated,
such as at the top of the next page, has the same level again. The level that a heading has now is often wrong: many
converters give all of them the same one."""

LINES = """Each line is a heading: its name, such as h12, its page, the level that it has now, its words, and the start of the
text below it. "No text" means that the next heading follows at once, which is often one below it."""

LEVELS_PROMPT = f"""You read the headings of a document, in their order, and say how deep each one is, so that they make its table of
contents. {RULES}

{LINES}

Answer with JSON only: {{"levels": {{"h1": 1, "h2": 2}}, "unsure": {{"h7": "why, in a few words"}}}}
levels has every heading that you are asked for, and no other. unsure has only those that could well be on another
level, or none."""

PLAN_PROMPT = f"""You read all the headings of a long document, in their order, to see how it is built. Others then go through them in
parts and give each its level, by what you say. {RULES}

{LINES}

Say in at most 8 short sentences what the levels of this document are: which headings have level 2, which kinds are below
them, how its numbers go, and what repeats. Give examples with their levels.

Answer with JSON only: {{"plan": "..."}}"""

WRITE = Option("choice", "Save", "overwrite", ("overwrite", "review"), ("the new levels in the document", "only after your review"),
               hint="review only when the user asks to check the levels before they are saved")


def number_of(text: str) -> tuple[str, ...] | None:
    """The number at the start of a heading, in its parts: ("3", "1")."""
    match = NUMBER.match(text.strip())
    if not match:
        return None
    parts = [match[1].upper(), *match[2].split(".")[1:]]
    while len(parts) > 1 and not parts[-1].strip("0"):
        parts.pop()
    return tuple(parts)


def by_numbers(headings: Sequence[Element]) -> list[tuple[int, int] | None]:
    """For each heading with a number such as 3.1, a heading before it that says its level, and how much deeper it is:
    its parent 3 and 1, or 3.1 for 3.2 and 0. Only when the numbers go on, so that "2.5 times more" says nothing."""
    found: list[tuple[int, int] | None] = []
    last: dict[tuple[str, ...], int] = {}
    for place, heading in enumerate(headings):
        parts, rule = number_of(heading.text), None
        if parts and len(parts) > 1:
            count = int(parts[-1])
            siblings = [last[one] for step in range(4) if (one := (*parts[:-1], str(count - step))) in last]
            above = last.get(parts[:-1])
            # The nearest one before it counts: an annex can start with 1 again.
            if siblings and (above is None or max(siblings) > above):
                rule = max(siblings), 0
            elif above is not None and count <= 3:
                rule = above, 1
        found.append(rule)
        if parts and (len(parts) == 1 or rule or int(parts[-1]) == 1):
            last[parts] = place
            # What is below it starts again.
            for each in [each for each in last if len(each) > len(parts) and each[:len(parts)] == parts]:
                del last[each]
    return found


def title_place(index: DocumentIndex, headings: Sequence[Element]) -> int | None:
    """The heading that can be the title: the one that is it already, or the first, when nothing comes before it. The
    text of a document starts at its title, so that of a later one would lose what is before it."""
    for place, heading in enumerate(headings):
        if (heading.level or 1) == 1:
            return place
    first = next((element for element in index.body() if element.text or element.kind in ("picture", "table")), None)
    return 0 if headings and first is headings[0] else None


def settled(headings: Sequence[Element], title: int | None, wanted: Sequence[int]) -> tuple[list[int], dict[int, str]]:
    """The levels as the rules have them, and for each that is not the wanted one, why. The heading of a form keeps its own:
    it is counted, and those after it go on from it."""
    levels: list[int] = []
    why: dict[int, str] = {}
    rules = by_numbers(headings)
    for place, (heading, level) in enumerate(zip(headings, wanted)):
        if place == title:
            levels.append(1 if (heading.level or 1) == 1 or level == 1 else 2)
            continue
        if fixed(heading, HEADING):
            levels.append(heading.level or 1)
            continue
        # A 1 that can't be is no mistake to ask again for: it means the top.
        level = asked = max(2, min(level, DEEPEST))
        if rule := rules[place]:
            other, deeper = rule
            level = min(DEEPEST, max(2, levels[other] + deeper))
            if level != asked:
                why[place] = f"Its number puts it {'right below' if deeper else 'on the level of'} “{headings[other].text[:80]}”."
        elif place and " ".join(headings[place - 1].text.casefold().split()) == " ".join(heading.text.casefold().split()):
            level = max(2, levels[-1])
            if level != asked:
                why[place] = "It repeats the heading before it."
        most = levels[-1] + 1 if levels else 2
        if level > most:
            level = most
            why[place] = f"It can be at most one level below “{headings[place - 1].text[:80]}”." if place else "The first heading is at the top."
        if level == asked:
            why.pop(place, None)
        levels.append(level)
    return levels, why


# The steps

def shown(index: DocumentIndex, headings: Sequence[Element], start: int, end: int, levels: Sequence[int] | None = None, below: bool = True) -> list[str]:
    """Headings as lines. levels: what they got, for those that are settled."""
    found = []
    for place in range(start, end):
        heading = headings[place]
        following = headings[place + 1].order if place + 1 < len(headings) else len(index.elements) + 1
        text = next((element.text for element in index.elements[heading.order:following - 1]
                     if element.body and element.text and element.kind != "heading"), None) if below else None
        said = "" if not below else f" | {' '.join(text[:BELOW * 2].split())[:BELOW]}" if text else " | No text"
        level = f"settled: level {levels[place]}" if levels is not None else f"now {heading.level or 1}"
        found.append(f"h{place + 1} | p{heading.page} | {level} | {' '.join(heading.text.split())[:WORDS]}{said}")
    return found


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    count = len(index.headings())
    if count < 2:
        raise Skip("It has no headings to order. When the document shows some, convert it again with another model." if not count else
                   "It has only one heading.", "nothing_found")
    if count > MOST_HEADINGS:
        raise Skip(f"It has {count:,} headings, more than the {MOST_HEADINGS:,} that can be read.", "too_large")
    if count <= PART:
        return [Unit("levels:1", "levels", f"{count} headings", {"start": 0, "end": count})]
    starts = range(0, count, PART)
    return [Unit("plan", "plan", f"all {count:,} headings", {"count": count}),
            *(Unit(f"levels:{part}", "levels", f"headings {start + 1:,} to {min(count, start + PART):,} of {count:,}",
                   {"start": start, "end": min(count, start + PART)}) for part, start in enumerate(starts, 1))]


def levels_of(answer: Any, names: Sequence[str]) -> tuple[list[int], dict[str, str]]:
    """The levels in the order of the names, and why the model is unsure about some."""
    given = answer.get("levels") if isinstance(answer, dict) else None
    if not isinstance(given, dict):
        raise Unusable('Answer with {"levels": {"h1": 1, "h2": 2}, "unsure": {}}.')
    if missing := [name for name in names if name not in given]:
        raise Unusable(f"{len(missing)} headings have no level: {', '.join(missing[:30])}. Give every heading that you are asked for.")
    if more := [str(name)[:20] for name in given if name not in names]:
        raise Unusable(f"You were not asked for {', '.join(more[:30])}.")
    if wrong := [name for name in names if type(given[name]) is not int or not 1 <= given[name] <= DEEPEST]:
        raise Unusable(f"A level is a whole number from 1 to {DEEPEST}. That of {', '.join(wrong[:10])} is not.")
    unsure = answer.get("unsure") or {}
    if not isinstance(unsure, dict):
        raise Unusable('unsure is an object, such as {"h7": "why"}, or {}.')
    return [given[name] for name in names], {
        name: " ".join(str(why).split())[:LONGEST_WHY] for name, why in unsure.items() if name in names and why}


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    index, headings = context.index, context.index.headings()
    title = f"The document “{context.source['title']}” has {len(headings):,} headings."
    if unit.stage == "plan":
        def read_plan(said: str) -> str:
            answer = json_of(said)
            plan = answer.get("plan") if isinstance(answer, dict) else None
            if not isinstance(plan, str) or not plan.strip():
                raise Unusable('Answer with {"plan": "..."}.')
            return " ".join(plan.split())[:LONGEST_PLAN]

        plan = await context.ask([
            {"role": "system", "content": PLAN_PROMPT},
            {"role": "user", "content": "\n".join((title, "", *shown(index, headings, 0, len(headings), below=False)))}], read_plan)
        return {"stage": "plan", "plan": plan}
    start, end = unit.selector["start"], unit.selector["end"]
    parts = [each for each in context.results if each["stage"] == "levels"]
    before = [level for each in parts for level in each["levels"]]
    if len(before) != start:
        raise StepFailed("The headings before these have no levels yet.", "blocked")
    names = [f"h{place + 1}" for place in range(start, end)]
    top, asked = title_place(index, headings), [False]

    def read(said: str) -> dict[str, Any]:
        again, asked[0] = asked[0], True
        given, unsure = levels_of(json_of(said), names)
        levels, why = settled(headings[:end], top, [*before, *given])
        # Those of the parts before it are settled already, and stay.
        why = {place: reason for place, reason in why.items() if place >= start}
        if why and not again:
            wrong = "\n".join(f"h{place + 1} got level {given[place - start]}. {reason}" for place, reason in list(why.items())[:20])
            raise Unusable(f"These levels can't be right:\n{wrong}\nGive all levels again.")
        return {"stage": "levels", "levels": levels[start:], "notes": {
            **{str(place): reason for place, reason in why.items()},
            **{str(int(name[1:]) - 1): f"The model was unsure: {reason}" for name, reason in unsure.items() if int(name[1:]) - 1 not in why}}}

    about = [title]
    if plan := next((each["plan"] for each in context.results if each["stage"] == "plan"), None):
        about += ["", f"How it is built, as somebody said who read all its headings: {plan}"]
    if start:
        above, place = [], start - 1
        tree = parents(before)
        while place is not None:
            above.append(place)
            place = tree[place]
        near = [line for each in sorted({*above, *range(max(0, start - SHOWN_BEFORE), start)})
                for line in shown(index, headings, each, each + 1, before, below=False)]
        about += ["", "Headings before these, which have their levels already. Go on from them:", *near]
    return await context.ask([
        {"role": "system", "content": LEVELS_PROMPT},
        {"role": "user", "content": "\n".join((*about, "", f"Give the levels of these {end - start} headings, {names[0]} to {names[-1]}:",
                                               *shown(index, headings, start, end)))}], read)


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    index, headings, proposed = context.index, context.index.headings(), []
    wanted = [level for each in results if each["stage"] == "levels" for level in each["levels"]]
    reasons = {int(place): reason for each in results if each["stage"] == "levels" for place, reason in each["notes"].items()}
    # The parts make one tree already. This only makes sure of it.
    levels, _ = settled(headings, title_place(index, headings), wanted)
    for place, (heading, level) in enumerate(zip(headings, levels)):
        if level != (heading.level or 1):
            quoted = [evidence.span_evidence(index, [Span(heading.path, 0, len(heading.text))])] if heading.text else []
            unit = 1 if len(results) == 1 else 2 + place // PART
            proposed.append(Proposed("heading", place + 1, level, Found(level, quoted, unit, "inferred"), reasons.get(place)))
    save(context, proposed, {"headings": len(headings), "changed_headings": len(proposed)},
         ("headings", f"All {len(headings):,} headings have the right level already."))


def writes(request: dict[str, Any]) -> str:
    how = "Nothing is saved before you accept it." if request["options"]["write"] == "review" else \
        "Each document gets one new version with the new levels, unless all are right already."
    return f"{how} The words and their order stay as they are, also a printed table of contents, and each change can be undone."


OPERATION = Operation(
    NAME, "Repair headings", "Reads all headings of each document, and gives each the level that it has in the contents", 1,
    (Stage("plan", "Reading all headings", ("document", "documents"), input_characters=260_000, output_tokens=8_000, timeout=300),
     Stage("levels", "Finding the levels", ("part", "parts"), input_characters=60_000, output_tokens=10_000, timeout=300)),
    units, run, finish, options={"write": WRITE}, writes="Each document gets one new version with the levels of its headings.",
    writes_for=writes, skips={"nothing_found": "They have no headings to order"},
)
