"""The earlier questions of a session, and what of them the next request gets.

The window keeps each question with its answer as a turn, as the backend made it, and sends the turns back with the
next question. Another agent, another server or fewer permissions get the question, the answer and what was saved: not
the steps in between."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from earth_explorer.assets import STRUCTURED, UNSTRUCTURED, reference
from earth_explorer.permissions import Permissions, When, asking, told
from earth_explorer.settings import AppError
from earth_explorer.tools import Question, Toolbox, version_title

MOST_TURNS = 50
MOST_REFERENCES = 20
KINDS = {"table": STRUCTURED, "document": UNSTRUCTURED}
# What a tool did with a table or document (tools.report_dataset), for who reads of it later.
PURPOSES = {"created": "saved", "updated": "saved as a new version", "reused": "found again", "shown": "shown on the globe", "used": "read"}
SAVING = ("created", "updated")
IMAGE_FOLLOWS = "The image follows in the next message."
IMAGE_WAS_SHOWN = "The app showed the image then. Use the tool again to see it again."


@dataclass(frozen=True)
class History:
    # The messages of each question that is kept, the oldest first.
    parts: list[list[dict[str, Any]]] = field(default_factory=list)
    # For the system prompt: the tables and documents of answers that are only here in short, and what is not here.
    note: str = ""
    # How many questions were left out, because the user keeps them from this server.
    withheld: int = 0

    @property
    def messages(self) -> list[dict[str, Any]]:
        return [message for messages in self.parts for message in messages]


def references_of(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tables and documents that the tools of an answer worked with, from their own reports: never from what a
    model wrote. Each once, with its last version; what was saved goes before what was only read."""
    found: dict[str, dict[str, Any]] = {}
    for entry in entries:
        known = found.pop(entry["id"], None)
        action = entry["action"]
        if known and known["action"] in SAVING and action not in SAVING:
            action = known["action"]
        number = entry["version"] if not known or action == entry["action"] else known["version"]
        found[entry["id"]] = {"kind": "document" if entry.get("document") else "table", "version": number, "action": action, "id": entry["id"]}
    ordered = sorted(found.values(), key=lambda each: each["action"] not in SAVING)
    return [{"kind": each["kind"], "asset": f"{each['id'][:8]}_v{each['version']}", "purpose": PURPOSES.get(each["action"], each["action"])}
            for each in ordered[:MOST_REFERENCES]]


def checked(turns: Any) -> list[dict[str, Any]]:
    """The turns of the window, as far as they can be read. One that is not complete is not history."""
    if turns is None:
        return []
    if not isinstance(turns, list):
        raise AppError("The conversation is not valid.")
    found = []
    for turn in turns[-MOST_TURNS:]:
        if not isinstance(turn, dict) or not isinstance(turn.get("question"), str) or not isinstance(turn.get("answer"), str):
            raise AppError("The conversation is not valid.")
        if turn.get("status", "complete") == "complete":
            found.append(turn)
    return found


def steps(messages: Any) -> list[dict[str, Any]] | None:
    """The messages of an answer with its tools, or None when a call and its results are not all there."""
    if not isinstance(messages, list) or not messages:
        return None
    found: list[dict[str, Any]] = []
    waiting: list[str] = []
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            return None
        role = message.get("role")
        if role == "user":
            continue  # The app's own note of an image, never a question.
        if role == "tool":
            if message.get("tool_call_id") not in waiting:
                return None
            waiting.remove(message["tool_call_id"])
            found.append({"role": "tool", "tool_call_id": message["tool_call_id"], "content": plain_json(message["content"])})
        elif role == "assistant" and not waiting:
            calls = message.get("tool_calls") or []
            try:
                made = [{"id": call["id"], "type": "function", "function": {
                    "name": call["function"]["name"], "arguments": plain_json(call["function"]["arguments"])}} for call in calls]
            except (KeyError, TypeError):
                return None
            waiting = [call["id"] for call in made]
            found.append({"role": "assistant", "content": message["content"].strip(), **({"tool_calls": made} if made else {})})
        else:
            return None
    return None if waiting or found[-1]["role"] != "assistant" else found


def plain_json(text: str) -> str:
    """The same text for the same data, from this run or from the session log."""
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return json.dumps(value, ensure_ascii=False).replace(IMAGE_FOLLOWS, IMAGE_WAS_SHOWN)


def same_as_before(turn: dict[str, Any], box: Toolbox, allowed: Permissions, agent: str, destination: str) -> list[dict[str, Any]] | None:
    """All messages of a turn, when the same agent goes on at the same server and may still do all that it did."""
    if turn.get("agent") != agent or turn.get("destination") != destination:
        return None
    messages = steps(turn.get("messages"))
    question = Question("", None, "", permissions=allowed)
    for message in messages or []:
        for call in message.get("tool_calls", ()):
            if box.refusal(call["function"]["name"], call["function"]["arguments"], question):
                return None
    return messages


def described(turns: list[dict[str, Any]], box: Toolbox, allowed: Permissions) -> str:
    """The tables and documents of these turns that are still there, and that this agent can work with."""
    usable = {"table": any(map(allowed.allows, ("query_tables", "show_markers", "make_chart", "edit_table"))),
              "document": allowed.allows("read_document")}
    lines: dict[str, str] = {}
    for turn in reversed(turns):
        given = turn.get("references")
        for each in given if isinstance(given, list) else []:
            kind, wanted = (each.get("kind"), each.get("asset")) if isinstance(each, dict) else (None, None)
            if kind not in KINDS or not usable[kind] or not isinstance(wanted, str) or len(lines) >= MOST_REFERENCES:
                continue
            if allowed.resources is not None and wanted not in allowed.resources:
                continue
            found = box.assets.resolve(wanted, KINDS[kind])
            if not found or found[0]["id"] in lines:
                continue
            asset, version = found
            purpose = each.get("purpose") if each.get("purpose") in PURPOSES.values() else "used"
            about = f", {version['rows']:,} rows" if kind == "table" else ""
            lines[asset["id"]] = (f"- {kind} {reference(asset, version)}, {json.dumps(version_title(asset, version), ensure_ascii=False)}{about}: {purpose}")
    if not lines:
        return ""
    with asking(allowed):
        return "\n".join((told(
            "The app kept these from earlier answers of this conversation, latest first. When the user means one of them, use its ID. "
            "When more than one fits, ask which.", When("show_markers", "A table needs positions to be shown on the globe.")), *lines.values()))


def build(turns: list[dict[str, Any]], box: Toolbox, allowed: Permissions, agent: str, destination: str, local: bool,
          forward: bool, most_characters: int) -> History:
    """What the next request gets of the earlier questions. Reads the library: call it outside the event loop.

    forward: the user lets questions go to this server that were answered by another. They always may when its models run
    on this computer (local)."""
    kept = [turn for turn in turns if local or forward or turn.get("destination") == destination]
    parts: list[tuple[list[dict[str, Any]], dict[str, Any] | None]] = []
    for turn in kept:
        question = {"role": "user", "content": turn["question"]}
        whole = same_as_before(turn, box, allowed, agent, destination)
        if whole:
            parts.append(([question, *whole], None))
        elif turn["answer"].strip():
            parts.append(([question, {"role": "assistant", "content": turn["answer"].strip()}], turn))
    # The oldest questions go first, each with all its steps.
    size = [len(json.dumps(messages)) for messages, _ in parts]
    while parts and sum(size) > most_characters:
        parts.pop(0)
        size.pop(0)
    withheld = len(turns) - len(kept)
    note = described([turn for _, turn in parts if turn], box, allowed)
    if withheld:
        note = "\n".join(filter(None, (note, "Earlier questions of this conversation were answered by a model elsewhere, and the user keeps "
                                             "them from you. If one is needed, ask the user to say it again.")))
    return History([messages for messages, _ in parts], note, withheld)
