"""What the analysis jobs can do with documents (plan of the analysis jobs, §3.1): the operations, and the check of a
request for one.

An operation says which documents and options it takes, its stages with the most that each request may read and write,
how a document becomes steps, and what one step does. It is offered only when it is in OPERATIONS. A request can choose
among what the operation has, and nothing else: no other fields, tools, paths or servers.
"""

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from earth_explorer.permissions import When, told
from earth_explorer.settings import AppError

SCOPES = ("collection_id", "documents", "library")
# The results of an earlier job, for an operation that can go on with them without reading the documents again.
RESULTS = "results"
MOST_DOCUMENTS = 2000
MOST_PARTS = 500
FULL_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The role of a stage that writes the result: write_model chooses its model, and model that of all others.
WRITE = "write"


# The types of a column that an analysis can fill, and what people read.
TYPES = {"text": "text", "number": "number", "integer": "whole number", "boolean": "yes or no"}
TYPE_NAMES = {**{name: name for name in TYPES}, **{title: name for name, title in TYPES.items()}, "yes/no": "boolean"}
MOST_WORDS, LONGEST_WORDS = 20, 100
MOST_LABELS, MOST_COLUMNS, LONGEST_NAME, LONGEST_UNIT, LONGEST_MEANING = 30, 30, 60, 20, 300


def named_items(name: str, value: Any, keys: tuple[str, ...], most: int, parse: Callable[[str], dict[str, Any]]) -> list[dict[str, Any]]:
    """The items of a list of labels or columns, each with its own name, from objects, names or lines of text."""
    if isinstance(value, str):
        value = [line for line in value.splitlines() if line.strip()]
    if not isinstance(value, list) or len(value) > most:
        raise AppError(f"{name} is a list of 1 to {most} {name}.")
    found: list[dict[str, Any]] = []
    for item in value:
        item = parse(item) if isinstance(item, str) else item
        only(item, f"Each of {name}", keys)
        for key, longest in (("name", LONGEST_NAME), ("means", LONGEST_MEANING)):
            text = item.get(key)
            if not (isinstance(text, str) or text is None and key == "means") or len(" ".join((text or "").split())) > longest:
                raise AppError(f"{key} in {name} is text of at most {longest} characters.")
        made = {**item, "name": " ".join(item["name"].split()), "means": " ".join((item.get("means") or "").split())}
        if not made["name"]:
            raise AppError(f"Each of {name} needs a name.")
        if made["name"].casefold() in {other["name"].casefold() for other in found}:
            raise AppError(f"{made['name']} is twice in {name}.")
        found.append(made)
    return found


def label_of(line: str) -> dict[str, Any]:
    """model: Introduces a model"""
    name, _, means = line.partition(":")
    return {"name": name.strip(), "means": means.strip()}


def column_of(line: str) -> dict[str, Any]:
    """Porosity, number (%)*: Of the sample. The star is for a value that every row needs."""
    head, _, means = line.partition(":")
    head = head.strip()
    found: dict[str, Any] = {"means": means.strip(), "required": head.endswith("*")}
    head = head.rstrip("* ")
    for _ in range(2):  # The unit can be before the type or after it.
        name, _, kind = head.rpartition(",")
        if name and " ".join(kind.split()).casefold() in TYPE_NAMES:
            found["type"], head = " ".join(kind.split()).casefold(), name.strip()
        if "unit" not in found and (match := re.fullmatch(r"(.*\S)\s*\(([^()]+)\)", head)):
            head, found["unit"] = match[1], match[2]
    return {**found, "name": head}


def checked_labels(name: str, value: Any) -> list[dict[str, Any]]:
    return [{"name": each["name"], "means": each["means"]} for each in named_items(name, value, ("name", "means"), MOST_LABELS, label_of)]


def checked_table_columns(name: str, value: Any) -> list[dict[str, Any]]:
    columns = []
    for each in named_items(name, value, ("name", "type", "unit", "means", "required"), MOST_COLUMNS, column_of):
        kind, unit, required = each.get("type") or "text", each.get("unit"), each.get("required") or False
        if kind not in TYPE_NAMES:
            raise AppError(f"The type of {each['name']} is one of {', '.join(TYPES)}.")
        if unit is not None and (not isinstance(unit, str) or len(unit.strip()) > LONGEST_UNIT):
            raise AppError(f"The unit of {each['name']} is text of at most {LONGEST_UNIT} characters.")
        if not isinstance(required, bool):
            raise AppError(f"required of {each['name']} is true or false.")
        kind = TYPE_NAMES[kind]
        if (unit or "").strip() and kind not in ("number", "integer"):
            raise AppError(f"{each['name']} has a unit, so its type is number or integer.")
        columns.append({"name": each["name"], "type": kind, "unit": (unit or "").strip() or None, "means": each["means"], "required": required})
    return columns


@dataclass(frozen=True)
class Option:
    """A choice of a request: flag (true or false), choice (one of choices), names (all, none or a list of choices),
    text, words (some names or terms), labels (a list of labels with what they mean) or columns (the columns of a table). Labels and columns can also
    be given as text, one on each line, as the form in Jobs does."""
    kind: str
    title: str
    default: Any = None
    choices: tuple[str, ...] = ()
    # What people read for each choice, where its name isn't enough.
    labels: tuple[str, ...] = ()
    # The most characters of a text.
    longest: int = 500
    # What the model in the chat has to know to choose.
    hint: str = ""

    def said(self, value: Any) -> str:
        if self.kind == "labels":
            return "; ".join(f"{each['name']} ({each['means']})" if each["means"] else each["name"] for each in value)
        if self.kind == "columns":
            return "; ".join(f"{each['name']} ({', '.join([TYPES[each['type']], *filter(None, (each['unit'], 'needed' if each['required'] else None))])})"
                             for each in value)
        if value in self.choices[:len(self.labels)]:
            return self.labels[self.choices.index(value)]
        return ", ".join(value) if isinstance(value, list) else {True: "yes", False: "no"}.get(value, str(value))

    def checked(self, name: str, value: Any) -> Any:
        if self.kind == "flag" and isinstance(value, bool):
            return value
        if self.kind == "choice" and isinstance(value, str) and value in self.choices:
            return value
        if self.kind == "text" and isinstance(value, str) and len(value.strip()) <= self.longest:
            return " ".join(value.split()) or None
        if self.kind == "words":
            given = value.split(",") if isinstance(value, str) else value
            if isinstance(given, list) and len(given) <= MOST_WORDS and all(isinstance(word, str) and len(word.strip()) <= LONGEST_WORDS for word in given):
                return list(dict.fromkeys(" ".join(word.split()) for word in given if word.strip())) or None
        if self.kind in ("labels", "columns"):
            return (checked_labels if self.kind == "labels" else checked_table_columns)(name, value)
        if self.kind == "names":
            named = value if isinstance(value, list) else [part for part in str(value).replace(",", " ").split()]
            if named in (["all"], ["none"]):
                return named[0]
            if named and all(isinstance(name, str) and name in self.choices for name in named):
                return [name for name in self.choices if name in named]
        wanted = {"names": f"all, none, or some of {', '.join(self.choices)}", "flag": "true or false", "choice": f"one of {', '.join(self.choices)}",
                  "words": f"a list of at most {MOST_WORDS} names, each of at most {LONGEST_WORDS} characters",
                  "text": f"text of at most {self.longest} characters"}[self.kind]
        raise AppError(f"{name} is {wanted}.")


@dataclass(frozen=True)
class Stage:
    """Steps of the same kind, with the limits of each. role: the part whose model it asks, or None for a step that
    this computer does without a model."""
    name: str
    # "Reading references", and what a step is: ("window", "windows").
    title: str
    unit: tuple[str, str]
    role: str | None = "read"
    # Of one request: the characters that it sends, the tokens that it may answer with, and the seconds that it may take.
    input_characters: int = 60_000
    output_tokens: int = 8_000
    timeout: float = 180.0
    # How often a step is asked for when the server fails, and how often again when its answer can't be used.
    tries: int = 3
    repairs: int = 1
    # The most images of one request. A stage with images needs a model that sees them.
    images: int = 0
    # How long a step takes, when that is known before the first one.
    seconds: float | None = None
    # Steps that follow each other and have the same word here don't need each other: several agents do them at the same
    # time. A step without one starts after all before it, and those after it wait for it.
    together: str | None = None
    # For a stage that reads windows (Operation.windows): the least tokens that the answer about a small one may need, also
    # with thinking. The answer about half a window needs half of output_tokens, and never less than this.
    least_output: int | None = None
    # For a step that is an agent of its own, with tools (picture_agents.py): the most requests of its whole conversation, with
    # those that failed.
    turns: int = 0

    @property
    def most_calls(self) -> int:
        """The most requests for one step in one run."""
        return self.turns or self.tries + self.repairs if self.role else 0


# The last step of a document with several steps: its result is put together and saved.
FINISH = Stage("finish", "Finishing", ("document", "documents"), None, seconds=0.2)


@dataclass(frozen=True)
class Unit:
    """One step of a document. key names it in the document, whatever else the document has."""
    key: str
    stage: str
    label: str
    selector: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StepItem:
    """A step of a job that makes one thing from many documents. part: combine or write. inputs: the ordinals of the
    items that it needs, documents or steps before it."""
    part: str
    label: str
    inputs: tuple[int, ...]
    units: tuple[Unit, ...]


class Skip(Exception):
    """A document that the operation has nothing to do for, with the reason for people and a code."""

    def __init__(self, reason: str, code: str = "nothing_to_do") -> None:
        super().__init__(reason)
        self.reason, self.code = reason, code


@dataclass(frozen=True)
class Operation:
    name: str
    title: str
    about: str
    # Raised with each change of its prompts, its steps or its checks: answers of another revision are not mixed.
    revision: int
    stages: tuple[Stage, ...]
    # The steps of a document (index, request, source with its path), or Skip. Runs in a thread, before Start: it asks no
    # model. sees_images in the request says whether the model of the images is known to see them.
    units: Callable[[Any, dict[str, Any], dict[str, Any]], list[Unit]]
    # One step: asks with the Context of its document (analysis_jobs.py), and returns the checked answer as JSON values.
    run: Callable[[Any, Unit], Awaitable[Any]]
    # In a thread, after all steps: puts the answers together, and saves them.
    finish: Callable[[Any, list[Any]], None] = lambda context, results: None
    # What it writes, for the overview, also from the request.
    writes: str = "Nothing is changed in the library."
    writes_for: Callable[[dict[str, Any]], str] | None = None
    # What else the overview says, from the request and the baselines of the documents.
    remarks: Callable[[dict[str, Any], list[dict[str, Any]]], list[str]] = lambda request, baselines: []
    # Refuses options that make no sense together, with an AppError.
    check: Callable[[dict[str, Any]], None] = lambda options: None
    scopes: tuple[str, ...] = SCOPES
    options: dict[str, Option] = field(default_factory=dict)
    # For results that become a table: its columns and rows.
    table: Callable[[dict[str, Any], list[dict[str, Any]]], tuple[list[dict[str, Any]], list[list[Any]]]] | None = None
    # For an operation that makes one new document or table: its steps after the documents, from the ordinal and the
    # steps of each document that is read and the ordinal of the first step. The last one writes.
    steps: Callable[[list[tuple[int, list[Unit]]], int, dict[str, Any]], list[StepItem]] | None = None
    # Whether the last step goes on without the documents that failed, and writes again when a Retry reads them. If not,
    # the user decides.
    gaps: bool = False
    # What the overview says of documents that units left out, by the code of Skip.
    skips: dict[str, str] = field(default_factory=dict)
    # The kind of element that parts can choose, such as picture.
    parts: str | None = None
    # How many characters a window of the text has, from the usual size to the smallest. The scan takes the largest with which
    # every request fits in the model, and gives it to units as window in the request. Empty: it has no windows to make smaller.
    windows: tuple[int, ...] = ()
    # The agent (agents.py) whose kind of work it is, for people. Without by_agent it adds no request, and its prompt is not used.
    specialization: str = "documents"
    # Whether its steps are that agent at work, with its prompt, its tools and its own model (picture_agents.py).
    by_agent: bool = False
    # The metadata that it may change: a change of one of them before Start asks for another look.
    fields: tuple[str, ...] = ()

    def stage(self, name: str) -> Stage:
        return next(stage for stage in (*self.stages, FINISH) if stage.name == name)

    def stage_of(self, name: str, selector: dict[str, Any]) -> Stage:
        """The stage of one step, whose answer can need less room than usual."""
        stage = self.stage(name)
        return replace(stage, output_tokens=selector["output_tokens"]) if "output_tokens" in selector else stage

    def smaller(self, unit: Unit, window: int) -> Unit:
        """The step with the room that its answer needs, when it reads a window smaller than usual."""
        stage = self.stage(unit.stage)
        if not stage.least_output or window >= self.windows[0]:
            return unit
        output = max(stage.least_output, stage.output_tokens * window // self.windows[0])
        return replace(unit, selector={**unit.selector, "output_tokens": output})

    def groups(self, stages: list[str]) -> list[list[int]]:
        """The steps of a document, by their places: those of one group can run at the same time (Stage.together), and
        each group needs the ones before it."""
        found: list[list[int]] = []
        word = None
        for place, name in enumerate(stages):
            together = self.stage(name).together
            if together and together == word:
                found[-1].append(place)
            else:
                found.append([place])
            word = together
        return found

    @property
    def roles(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(stage.role for stage in self.stages if stage.role))

    @property
    def seeing_roles(self) -> set[str]:
        return {stage.role for stage in self.stages if stage.role and stage.images}


# The operations that this version offers, by name.
OPERATIONS: dict[str, Operation] = {}


def install(operation: Operation) -> None:
    """Offers an operation, and the choice of its models in /model."""
    from earth_explorer import models  # It needs the tools, which need this.

    OPERATIONS[operation.name] = operation
    models.TASKS[operation.name] = models.Task(
        operation.title, operation.about, operation.roles if len(operation.roles) > 1 else ())


def described() -> list[dict[str, Any]]:
    """The operations for the form in Jobs."""
    return [{
        "name": each.name, "title": each.title, "about": each.about, "specialization": each.specialization, "writes": each.writes, "makes": each.steps is not None, "scopes": list(each.scopes),
        "parts": each.parts,
        "options": [{"name": name, "kind": option.kind, "title": option.title, "default": option.default,
                     "choices": list(option.choices), "labels": list(option.labels)} for name, option in each.options.items()],
    } for each in OPERATIONS.values()]


def only(value: Any, where: str, allowed: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AppError(f"{where} is an object.")
    unknown = sorted(str(name) for name in set(value) - set(allowed))
    if unknown:
        raise AppError(f"{where} has no {', '.join(unknown)[:200]}. It has {', '.join(allowed) or 'nothing to choose'}.")
    return value


def checked_scope(scope: Any, operation: Operation) -> dict[str, Any]:
    """The scope alone, before anything is looked up. Its documents stay as they were given."""
    only(scope, "scope", operation.scopes)
    if len(scope) != 1:
        raise AppError(f"scope has exactly one of {', '.join(operation.scopes)}.")
    [(kind, value)] = scope.items()
    if kind == "library":
        if value is not True:
            raise AppError("library is true, for every document of the library.")
    elif kind == "collection_id":
        value = value.strip().lower() if isinstance(value, str) else ""
        if not FULL_ID.fullmatch(value):
            raise AppError(told("collection_id is the whole ID of a collection.", When("list_collections", "list_collections shows it.")))
    elif kind == RESULTS:
        only(value, "results", ("job", "revision"))
        if type(value.get("job")) not in (int, str) or type(value.get("revision")) not in (int, type(None)):
            raise AppError("results has the job, by its number or its ID, such as {'job': 12}.")
    elif not isinstance(value, list) or not 1 <= len(value) <= MOST_DOCUMENTS or \
            not all(isinstance(item, str) and item.strip() for item in value):
        raise AppError(f"documents is a list of 1 to {MOST_DOCUMENTS} documents, such as ['3f0c1a2b_v1'].")
    return {kind: value}


def checked_parts(parts: Any, operation: Operation, scope: dict[str, Any]) -> dict[str, Any] | None:
    if parts is None:
        return None
    if not operation.parts:
        raise AppError(f"{operation.title} takes whole documents, without parts.")
    only(parts, "parts", ("kind", "select", "numbers"))
    if parts.get("kind") != operation.parts:
        raise AppError(f"The parts of {operation.title} are of the kind {operation.parts}.")
    if ("numbers" in parts) == ("select" in parts):
        raise AppError("parts has either select or numbers.")
    if "select" in parts:
        if parts["select"] != "all":
            raise AppError("select is all.")
        return {"kind": operation.parts, "select": "all"}
    numbers = parts["numbers"]
    if not isinstance(numbers, list) or not 1 <= len(numbers) <= MOST_PARTS or \
            not all(type(number) is int and number >= 1 for number in numbers) or len(set(numbers)) != len(numbers):
        raise AppError(f"numbers is a list of 1 to {MOST_PARTS} different numbers from 1.")
    if len(scope.get("documents", [])) != 1:
        raise AppError("numbers names parts of one document: give one document.")
    return {"kind": operation.parts, "numbers": sorted(numbers)}


def checked(request: Any) -> dict[str, Any]:
    """The request with its defaults filled in, always in the same form. Raises AppError for anything else."""
    only(request, "The request", ("scope", "operation", "options", "parts", "model", "write_model", "dry_run"))
    operation = OPERATIONS.get(request.get("operation")) if isinstance(request.get("operation"), str) else None
    if not operation:
        raise AppError(f"operation is one of {', '.join(OPERATIONS)}." if OPERATIONS else
                       "This version of Earth Explorer has no analysis yet.")
    given = only(request.get("options") or {}, "options", tuple(operation.options))
    options = {name: option.checked(name, given[name]) if given.get(name) is not None else option.default
               for name, option in operation.options.items()}
    operation.check(options)
    dry_run = request.get("dry_run")
    if dry_run is not None and not isinstance(dry_run, bool):
        raise AppError("dry_run is true or false.")
    chosen = {}
    for name in ("model", "write_model"):
        value = request.get(name)
        if value is None:
            continue
        roles = [role for role in operation.roles if (role == WRITE) == (name == "write_model")]
        if not roles or not isinstance(value, str) or not value.strip():
            raise AppError(f"{operation.title} has no {name} to choose." if not roles else f"{name} is the name of a model.")
        chosen |= dict.fromkeys(roles, value.strip())
    scope = checked_scope(request.get("scope"), operation)
    return {"operation": operation.name, "scope": scope, "options": options,
            "parts": checked_parts(request.get("parts"), operation, scope), "models": chosen, "dry_run": bool(dry_run)}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
