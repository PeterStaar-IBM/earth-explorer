"""The analyses in which every picture gets an agent of its own: the geographic mapper places maps on Earth, and the chart
mapper measures charts. Many agents work at the same time, as many as /speed allows, each for one picture.

An agent works as in the chat, with its own prompt, instructions, model and tools, but only with those that look something
up or measure. It sees its picture at once, and can only work on that one. What it would save in the document is kept, and the
last of it counts: when all pictures of a document are done, all their data become one new version of it, in the place where
the tools of the chat put them (picture_tools.py), and each can be undone.

Which pictures: those with a class of the right kind (classify_pictures.py), or those that are named. A search in a
job makes no table in the library: the agent gets its rows.

After each step the conversation is written down (analysis_talks), so that Stop, a restart and Resume go on where it was.
"""

import json
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from threading import Lock
from time import monotonic
from types import MappingProxyType
from typing import Any

import httpx

from earth_explorer import agents, evidence, paths, services
from earth_explorer.analysis_calls import Halt, StepFailed
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import Found
from earth_explorer.archive_editor import DATA
from earth_explorer.assets import search_key
from earth_explorer.classify_pictures import CLASSES
from earth_explorer.describe_pictures import CHECK, ONLY_THIS, around, check_eyes, load, wanted
from earth_explorer.document_edits import Proposed, save
from earth_explorer.document_index import DocumentIndex, Element, Image, Unreadable, read_images, rows_text
from earth_explorer.geocoding import Geocoder
from earth_explorer.permissions import HELPER, Permissions, rendered
from earth_explorer.place_cache import PlaceCache
from earth_explorer.settings import AppError
from earth_explorer.store.database import now
from earth_explorer.tools import TOOLS, Question, Toolbox, ToolError
from earth_explorer.tools import Found as Rows
from earth_explorer.trace import listening

# The most requests to the model for one picture, with those that failed.
MOST_TURNS = 24
# Of one answer.
MOST_TOOLS_AT_ONCE = 8
# After so many answers in a row that can't be used, the agent stops.
MOST_INVALID = 3
LONGEST_RESULT, LONGEST_REPORT = 20_000, 600
# What an agent gets of a search, and how long another picture can use the same one.
MOST_ROWS, FRESH_SECONDS, MOST_SEARCHES = 300, 3600.0, 50
# Arguments that show something, or save outside the document. They are not offered.
WITHHELD = frozenset({"save_as", "show", "keep_existing", "replace", "image_size"})
WAS_SHOWN = "The app showed an image here. Use the tool again to see it again."
# What a search has for the map and the links, and a model doesn't need.
LEFT_OUT = ("url", "tags", "osm_type", "osm_id", "geometry")


@dataclass(frozen=True)
class Work:
    """What one of these agents does with a picture."""
    agent: str
    # The tool with which it measures, and those that help.
    measures: str
    helps: tuple[str, ...]
    # The classes of pictures that it is for, and those that it takes when nobody says.
    classes: tuple[str, ...]
    usual: tuple[str, ...]
    asked: str
    nothing: str

    @property
    def title(self) -> str:
        return agents.title_of(self.agent)


MAPS = Work(
    "geographic-mapper", "locate_map", ("read_document", "search_places", "find_features", "search_wikidata", "query_wikidata", "measure_distance"),
    ("geographical_map", "topographical_map", "stratigraphic_chart", "remote_sensing", "illustration", "engineering_drawing"),
    ("geographical_map", "topographical_map", "stratigraphic_chart"),
    "Find out where this picture is on Earth, and place what is drawn on it.",
    "it has no place on Earth of its own, such as a column of rock units without a location, or it can't be placed with what it shows")
CHARTS = Work(
    "chart-mapper", "read_chart", ("read_document",),
    ("line_chart", "scatter_plot", "bar_chart", "pie_chart", "other_chart", "stratigraphic_chart"),
    ("line_chart", "scatter_plot", "bar_chart", "pie_chart"),
    "Measure the numbers of this chart.",
    "it is no line, scatter, bar or pie chart, or it can't be measured")

RULES = """Now you work by yourself in the background, on one picture: nobody can answer a question, and nobody sees the globe. The picture is in the first message, with its size in pixels.
- The tools only work on this document and this picture, whatever you give for them.
- Call {measures} first without save_in_document, and look at the image that comes back. When it is right, call it again with save_in_document: the app keeps the last result with it, and saves it in the document when the other pictures are done too. Without it, nothing is saved.
- A search gives its rows at once. No table is saved.
- Don't save anything when {nothing}. Then say why in one sentence: that is a good answer.
- You have at most {turns} requests. Don't look up one name after another: go on with what you have.
- When you are done, answer without a tool, in 1 to 3 sentences: what was found, with what, and how certain it is."""

FOCUS = Option("text", "What to look at", hint="what the user wants to know of each picture, such as only the wells, if they said so")
AGAIN = Option("flag", "Do again pictures that have data", False,
               hint="true only when the user asks to do again pictures that have data already. They are skipped otherwise")
WRITE = Option("choice", "Save", "save", ("save", "review"), ("what was measured", "only after your review"),
               hint="review only when the user asks to check the results before they are saved")


def no_kinds(options: dict[str, Any]) -> None:
    if options["kinds"] == "none":
        raise AppError("Choose at least one kind of picture.")


# Which pictures

def choose(work: Work, index: DocumentIndex, images: Mapping[str, Image | None], request: dict[str, Any]) -> tuple[dict[str, list[Element]], dict[str, Any]]:
    """The pictures to work on by the digest of their image, and the numbers of the others with why."""
    elements, there = wanted("picture", request, index.elements, lambda element: element.data and not request["options"]["again"])
    kinds, named = request["options"]["kinds"], "numbers" in (request.get("parts") or {})
    kinds = work.classes if kinds == "all" else kinds
    chosen: dict[str, list[Element]] = {}
    notes: dict[str, list[int]] = {"missing_images": [], "unreadable_images": [], "no_class": []}
    for element in elements:
        if not named and element.label not in kinds:
            if not element.label:
                notes["no_class"].append(element.number)
            continue
        if not element.image:
            notes["missing_images"].append(element.number)
        elif not (image := images[element.image]):
            notes["unreadable_images"].append(element.number)
        else:
            chosen.setdefault(image.sha256, []).append(element)
    notes["measured_before"] = [number for number in there if named or index.numbered("picture", number).label in kinds]
    return chosen, {name: numbers for name, numbers in notes.items() if numbers}


def units(work: Work, index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    chosen, notes = choose(work, index, read_images(source["path"], index.elements), request)
    if not chosen:
        if notes.get("measured_before"):
            raise Skip("Its pictures of this kind have data already.", "measured")
        if notes.get("no_class"):
            raise Skip(f"{len(notes['no_class'])} of its pictures have no class yet, and none has one of these kinds. Classify its pictures first.", "unclassified")
        if left := [*notes.get("missing_images", []), *notes.get("unreadable_images", [])]:
            raise Skip(f"The images of its pictures of this kind are missing or can't be read: {', '.join(map(str, left[:20]))}.", "nothing_found")
        raise Skip("It has no pictures of this kind.", "nothing_found")
    return [*([] if request["sees_images"] else [Unit(CHECK, CHECK, "whether the model sees images")]),
            *(Unit(f"picture:{same[0].number}", "agent", f"picture {same[0].number}{f' and {len(same) - 1} with the same image' if len(same) > 1 else ''}",
                   {"path": same[0].path, "numbers": [element.number for element in same]}) for same in chosen.values())]


# The tools of an agent in a job

class Searches:
    """What was found a moment ago, for all pictures: several of one document ask for the same."""

    def __init__(self) -> None:
        self.found: OrderedDict[str, tuple[float, Rows]] = OrderedDict()
        self.lock = Lock()

    def get(self, key: str) -> Rows | None:
        with self.lock:
            at, found = self.found.get(key, (0.0, None))
            return found if found and monotonic() - at < FRESH_SECONDS else None

    def keep(self, key: str, found: Rows) -> None:
        with self.lock:
            self.found[key] = monotonic(), found
            self.found.move_to_end(key)
            while len(self.found) > MOST_SEARCHES:
                self.found.popitem(last=False)


SEARCHES = Searches()


class JobToolbox(Toolbox):
    """The tools of the chat on the loop of the jobs. A search gives its rows, and makes no table in the library."""

    async def search_once(self, query: dict[str, Any], refresh: bool, notify: Any, search: Any) -> tuple[dict[str, Any], str]:
        key = search_key(query)
        found = SEARCHES.get(key)
        if not found:
            found = await search()
            SEARCHES.keep(key, found)
        columns = [name for name in (found.rows[0] if found.rows else ()) if name not in LEFT_OUT]
        # Those without a name or a place say nothing here.
        rows = [row for row in found.rows if row.get("name", True) and row.get("latitude", True) is not None]
        more = {"note": f"These are the first {MOST_ROWS}. Search a smaller area or a rarer kind for the others."} if len(rows) > MOST_ROWS else {}
        return {"source": found.source, "found": found.total, "columns": columns, "rows": [[row.get(name) for name in columns] for row in rows[:MOST_ROWS]],
                **found.extra, **more}, f"{found.total:,} found in {found.source}"


def permissions_of(work: Work, box: Toolbox) -> Permissions:
    """What the agent may use here: of its own tools, those of this work. What is off in /agents, /tools or /services stays off."""
    allowed = box.permissions(agents.read().find(work.agent).grant, HELPER)
    if work.measures not in allowed.tools:
        raise AppError(f"{work.title} can't use {work.measures}. {allowed.excluded.get(work.measures, '')}".strip())
    return replace(allowed, tools=allowed.tools & {work.measures, *work.helps},
                   withheld=MappingProxyType({name: frozenset(allowed.withheld.get(name, ())) | WITHHELD for name in (work.measures, *work.helps)}), agents=())


def sources_of(allowed: Permissions) -> list[str]:
    """The services that these tools ask, as far as they are on."""
    named = {service for name in allowed.tools for group in (*TOOLS[name].needs, TOOLS[name].also) for service in group if services.is_enabled(service)}
    return sorted(services.SERVICES[each].name for each in named)


# One agent

@dataclass
class Talk:
    """What was said after the opening, and what the agent wants to save."""
    messages: list[dict[str, Any]] = field(default_factory=list)
    kept: dict[str, Any] | None = None
    invalid: int = 0
    # What it said at the end.
    report: str | None = None


def without_old_images(messages: list[dict[str, Any]], keep: int) -> list[dict[str, Any]]:
    """Only the last images stay: each is large, and the others were looked at."""
    found = []
    for message in reversed(messages):
        if not isinstance(message["content"], str):
            keep -= 1
            message = message if keep >= 0 else {**message, "content": WAS_SHOWN}
        found.append(message)
    return found[::-1]


def read_talk(context: Any) -> Talk:
    step = context.step
    with context.jobs.catalogue.reading() as db:
        row = db.execute("SELECT talk, run_revision FROM analysis_talks WHERE job_no = ? AND ordinal = ? AND position = ?",
                         (step.job_no, step.ordinal, step.position)).fetchone()
    talk = Talk(**json.loads(row["talk"])) if row else Talk()
    if row and row["run_revision"] != step.run_revision:
        talk.invalid = 0  # Retry goes on where it was, with new requests.
    return talk


def write_talk(context: Any, talk: Talk) -> None:
    step = context.step
    text = json.dumps({"messages": without_old_images(talk.messages, 0), "kept": talk.kept, "invalid": talk.invalid, "report": talk.report}, ensure_ascii=False)
    context.jobs.catalogue.write(lambda db: db.execute(
        "INSERT INTO analysis_talks VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (job_no, ordinal, position) DO UPDATE SET "
        "run_revision = excluded.run_revision, talk = excluded.talk, updated = excluded.updated",
        (step.job_no, step.ordinal, step.position, step.run_revision, text, now())))


def requests_used(context: Any) -> int:
    with context.jobs.catalogue.reading() as db:
        return context.caller.used(db, context.step)


def opening(work: Work, allowed: Permissions, context: Any, element: Element, image: dict[str, Any], turns: int) -> list[dict[str, Any]]:
    agent = agents.read().find(work.agent)
    focus = context.request["options"]["focus"]
    reference = f"{context.source['asset_id'][:8]}_v{context.source['number']}"
    about = [f"{work.asked} It is picture {element.number} of the document {reference}, “{context.source['title']}”, and {image['width']} x {image['height']} pixels.",
             *([f"What the user wants to know: {focus}"] if focus else []), around(context.index, element),
             *([f"Description, by another model: {element.description}"] if element.description else [])]
    return [
        {"role": "system", "content": "\n".join(filter(None, (
            rendered(agent.lines(), allowed, "\n"), RULES.format(measures=work.measures, nothing=work.nothing, turns=turns),
            f"The user's own instructions for you:\n{agent.instructions}" if agent.instructions else "", f"Today is {date.today():%Y-%m-%d}.")))},
        {"role": "user", "content": [{"type": "text", "text": "\n".join(about)}, context.image(image, f"picture {element.number} of {reference}")]},
    ]


def calls_of(answer: Any, place: int) -> list[dict[str, Any]]:
    """The tools that an answer calls, as they go back into the conversation."""
    found = []
    for number, call in enumerate(answer.tool_calls[:MOST_TOOLS_AT_ONCE]):
        function = call.get("function") if isinstance(call, dict) else None
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            given = function.get("arguments")
            found.append({"id": str(call.get("id") or f"call_{place}_{number}")[:200], "type": "function", "function": {
                "name": function["name"][:100], "arguments": given if isinstance(given, str) else json.dumps(given or {})}})
    return found


async def use(work: Work, context: Any, box: Toolbox, question: Question, element: Element, call: dict[str, Any], left: int) -> tuple[dict[str, Any], str | None]:
    """One tool that the agent called: the message for it, and an image. The document and the picture are always its own."""
    name, given = call["function"]["name"], call["function"]["arguments"]
    session, position = context.step.session, context.step.position
    asked: list[dict[str, Any]] = []

    def listen(entry: dict[str, Any]) -> None:
        if entry["type"] == "api_request":
            asked.append({"service": entry["service"], "asked": entry["parameters"], "outcome": "uncertain", "number": entry["request"]})
        elif entry["type"] == "api_response":
            for each in asked:
                if each.get("number") == entry["request"]:
                    status = entry.get("status")
                    each.update(outcome="answered" if status and status < 400 else "failed", status=status)

    try:
        arguments = Toolbox.parse(given)
        if name in TOOLS and "document" in TOOLS[name].properties:
            arguments["document"] = f"{context.source['asset_id'][:8]}_v{context.source['number']}"
        if name == work.measures:
            arguments["picture"] = element.number
        given = json.dumps(arguments, ensure_ascii=False)
    except ToolError:
        pass  # run says what is wrong with them.
    with listening(listen):
        content, _, worked, image = await box.run(name, given, lambda _event: None, question, call["id"])
    said = {**json.loads(content), **({"note": "The image follows in the next message."} if image else {}), "requests_left": left}

    def write() -> None:
        for each in asked:
            session.write("lookup", position=position, **{key: value for key, value in each.items() if key != "number"})
        session.write("tool", position=position, name=name, arguments=given, worked=worked, result=said)

    await context.jobs.record(write)
    return {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(said, ensure_ascii=False)[:LONGEST_RESULT]}, image


async def run(work: Work, context: Any, unit: Unit) -> dict[str, Any]:
    if unit.stage == CHECK:
        return await check_eyes(context)
    element = context.index.by_path[unit.selector["path"]]
    result = {"stage": "agent", "numbers": unit.selector["numbers"], "data": None}
    try:
        image = await context.local(load, context.path, element)
    except Unreadable as error:
        return {**result, "reason": str(error), "unreadable": True}
    jobs, app = context.jobs, context.box
    try:
        allowed = await jobs.record(permissions_of, work, app)
    except AppError as error:
        raise Halt(f"{error} Nothing more was done. Resume goes on when it is back.") from error
    talk = await jobs.record(read_talk, context)
    question = Question(context.step.route.name, None, context.item.operation_id, permissions=allowed, agent={"id": work.agent, "title": work.title})
    question.hold = lambda columns, rows: setattr(talk, "kept", {"columns": columns, "rows": rows})
    turns = context.step.stage.turns
    start = opening(work, allowed, context, element, image, turns)
    reason = None
    async with httpx.AsyncClient(headers=app.client.headers, timeout=8.0, follow_redirects=True) as client:
        box = JobToolbox(client, Geocoder(client, PlaceCache(paths.cache_file()), app.geocoder.pace), app.assets)
        box.library = app.library
        context.step.tools = box.definitions(allowed)
        try:
            while talk.report is None:
                if talk.invalid >= MOST_INVALID:
                    reason = "The model gave no answer that can be used."
                    break
                left = turns - await jobs.record(requests_used, context) - 1
                answer = await context.caller.converse(jobs, context.step, [*start, *talk.messages])
                calls = calls_of(answer, len(talk.messages))
                problem = "The answer was too long and was cut off. Answer shorter." if answer.cut_off else \
                    None if calls or answer.text else f"The answer was empty. Use {work.measures}, or say why nothing can be saved."
                await context.caller.settled(jobs, context.step, answer, problem)
                if problem:
                    talk.invalid += 1
                    talk.messages += [{"role": "assistant", "content": answer.text[:2_000] or "(empty)"}, {"role": "user", "content": problem}]
                elif not calls:
                    talk.report = answer.text
                else:
                    talk.invalid = 0
                    talk.messages.append({"role": "assistant", "content": answer.text, "tool_calls": calls})
                    images = []
                    for call in calls:
                        message, drawn = await use(work, context, box, question, element, call, left)
                        talk.messages.append(message)
                        images += [drawn] if drawn else []
                    if images:
                        context.step.images[images[-1]] = f"what {work.measures} drew on picture {element.number}"
                        talk.messages.append({"role": "user", "content": [{"type": "text", "text": "The image of the last tool:"},
                                                                         {"type": "image_url", "image_url": {"url": images[-1]}}]})
                    # With the picture itself, a request has two images.
                    talk.messages = without_old_images(talk.messages, context.step.stage.images - 1)
                await jobs.record(write_talk, context, talk)
        except StepFailed as failure:
            # What it kept before counts, and one picture doesn't keep the others from being saved.
            if failure.code not in (*ONLY_THIS, "tries"):
                raise
            reason = f"The agent was not done after {turns} requests." if failure.code == "tries" else failure.reason
    said = " ".join((talk.report or reason or "").split())[:LONGEST_REPORT]
    if not talk.kept:
        return {**result, "reason": said or "The agent saved nothing."}
    return {**result, "data": [[name for name, _ in talk.kept["columns"]], *talk.kept["rows"]], "reason": said}


# Saving

def finish(work: Work, context: Any, results: list[dict[str, Any]]) -> None:
    from earth_explorer.picture_tools import plain

    proposed, unreadable, images = [], [], read_images(context.path, context.index.elements)
    for position, result in enumerate(results, 1):
        if result["stage"] == CHECK:
            continue
        if result.get("unreadable"):
            unreadable += result["numbers"]
        data = rows_text([[plain(each) for each in row] for row in result["data"]]) if result["data"] else None
        for number in result["numbers"]:
            found = Found(f"{len(result['data']) - 1} rows", [evidence.picture_evidence(
                context.index, context.path, context.index.numbered("picture", number).handle, images=images)], position, "inferred") if data else None
            proposed.append(Proposed(DATA, number, data, found, result.get("reason")))
    notes = choose(work, context.index, images, context.request)[1]
    if unreadable:
        notes["unreadable_images"] = sorted({*notes.get("unreadable_images", []), *unreadable})
    save(context, sorted(proposed, key=lambda each: each.number), notes, mode="review" if context.request["options"]["write"] == "review" else "overwrite")


def writes(what: str) -> Callable[[dict[str, Any]], str]:
    def said(request: dict[str, Any]) -> str:
        return " ".join((
            "Nothing is saved before you accept it." if request["options"]["write"] == "review" else f"Each document gets one new version with {what} in its pictures.",
            "Data that are there are replaced." if request["options"]["again"] else "Pictures that have data are skipped.",
            "The pictures and the text stay as they are, and the data of each picture can be undone."))
    return said


def remarks(work: Work, box: Callable[[], Any], _request: dict[str, Any], _baselines: list[dict[str, Any]]) -> list[str]:
    lines = [f"Each picture gets an agent of its own, the {work.title}, with at most {MOST_TURNS} requests. Several work at the same time, as /speed allows."]
    try:
        if asked := sources_of(permissions_of(work, box())):
            lines.append(f"The agents can look things up at {', '.join(asked)}: names of places and kinds of places from the documents are sent there.")
    except AppError as error:
        lines.append(f"It can't run now: {error}")
    return lines


# The toolbox of the app, set by the backend when it starts.
APP: dict[str, Toolbox] = {}


def operation(name: str, title: str, about: str, work: Work, what: str) -> Operation:
    kinds = Option("names", "Kinds of pictures", list(work.usual), work.classes,
                   hint=f"only when the user says which kinds. {'; '.join(f'{each}: {CLASSES[each]}' for each in work.classes)}")
    return Operation(
        name, title, about, 1,
        (Stage(CHECK, "Checking the model", ("check", "checks"), input_characters=1_000, output_tokens=4_000, timeout=120, images=1),
         Stage("agent", "Agents at work", ("picture", "pictures"), input_characters=200_000, output_tokens=8_000, timeout=300, images=2, together="agents", turns=MOST_TURNS)),
        partial(units, work), partial(run, work), partial(finish, work), check=no_kinds, options={"kinds": kinds, "focus": FOCUS, "again": AGAIN, "write": WRITE},
        writes=f"Each document gets one new version with {what} in its pictures.", writes_for=writes(what), remarks=partial(remarks, work, lambda: APP["box"]),
        skips={"measured": "Their pictures of this kind have data already", "unclassified": "Their pictures have no class yet. Classify them first, with the job Classify pictures"},
        parts="picture", specialization=work.agent, by_agent=True)


OPERATIONS = (
    operation("locate_maps", "Locate maps",
              "Gives every map of each document an agent of its own, the geographic mapper, which finds out where it is on Earth and saves the places in the document. Use it "
              "to geo-locate maps, sections or stratigraphic charts of more than a few pictures. The pictures need their classes first: when they have none, prepare classify_pictures before "
              "it. It needs a model that sees images", MAPS, "the places of maps"),
    operation("read_charts", "Read charts",
              "Gives every line, scatter, bar and pie chart of each document an agent of its own, the chart mapper, which measures its numbers and saves them in the document. Use it for "
              "more than a few charts. The pictures need their classes first, as for locate_maps. It needs a model that sees images", CHARTS, "the numbers of charts"),
)
