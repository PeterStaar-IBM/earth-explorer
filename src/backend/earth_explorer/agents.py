"""The agents of the chat: General, Documents and Geo, with the choices saved in agents.yaml.

An agent is a prompt, what it may do (permissions.py), and maybe a model of its own."""

import hashlib
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any

from earth_explorer import analysis_operations, paths
from earth_explorer.model_limits import parse_tokens
from earth_explorer.permissions import EXPORT_TABLES, GRANTS, GROUPS, SAVE_TABLES, Grant, When, advice
from earth_explorer.settings import AppError, read_yaml, write_yaml
from earth_explorer.tools import TOOLS

PROMPTS = Path(__file__).parent / "prompts"
# The agent that answers when nothing else is chosen, and in sessions from before there were agents.
GENERAL = "general"
# As a model: the one that is chosen for the chat.
CHAT_MODEL = "chat"
# The most characters of the user's own instructions for an agent.
MOST_INSTRUCTIONS = 4_000
MOST_STEPS = 1_000
# One change of agents.yaml at a time.
SAVING = threading.Lock()


@dataclass(frozen=True)
class Agent:
    id: str
    title: str
    about: str
    # The prompt file of this version of the app. A changed prompt gets a new number.
    prompt: str
    grant: Grant
    # The user's own instructions, after the prompt.
    instructions: str = ""
    model: str = CHAT_MODEL
    # The level of thinking, or None for the one that is saved for the model.
    thinking: str | None = None
    # The most steps with tools, or None for tool_steps of models.yaml. The smaller of the two counts.
    max_steps: int | None = None
    # The most tokens of one reply in the chat. It can only lower what the model may write.
    max_tokens: int | None = None
    # The fields that agents.yaml sets. All others are built in.
    changed: frozenset[str] = frozenset()

    def lines(self) -> tuple[str | When, ...]:
        """What the prompt says, before it is known what the question may do."""
        return (*prompt_lines("common.v1"), *prompt_lines(self.prompt))


@cache
def prompt_lines(name: str) -> tuple[str | When, ...]:
    return advice((PROMPTS / f"{name}.md").read_text(encoding="utf-8"))


BUILT_IN = {agent.id: agent for agent in (
    Agent(GENERAL, "General", "Answers about everything: places, documents, tables and the web.", "general.v1", Grant()),
    Agent(
        "documents", "Documents", "Reads, compares and analyzes your documents, and cites them. It has no web and no maps.",
        "documents.v1", Grant(
            ("catalogue", "documents.read", "documents.edit", "documents.analyze", "collections.read", "collections.edit",
             "tables.read", "jobs.read", "jobs.manage", "navigation"), grants=frozenset({EXPORT_TABLES})),
    ),
    Agent(
        "geo", "Geo", "Finds places and things on the map, measures, and shows results on the globe.", "geo.v1", Grant(
            ("catalogue", "geo.search", "geo.calculate", "wikidata", "tables.read", "tables.edit", "charts", "globe", "geo.background", "jobs.read",
             "navigation"),
            grants=frozenset({SAVE_TABLES})),
    ),
)}


@dataclass(frozen=True)
class Agents:
    """What agents.yaml and the app say together."""
    default: str = GENERAL
    agents: Mapping[str, Agent] = field(default_factory=lambda: MappingProxyType(BUILT_IN))

    def find(self, wanted: Any) -> Agent:
        """An agent by its ID. None is for apps and sessions from before there were agents."""
        found = self.agents.get(GENERAL if wanted is None else wanted) if wanted is None or isinstance(wanted, str) else None
        if not found:
            raise AppError(f"There is no agent {str(wanted)[:80]}. Choose one of {', '.join(self.agents)}.")
        return found


def names(value: Any, where: str, known: Mapping[str, Any] | frozenset[str], star: bool = False) -> tuple[str, ...]:
    """A list of names that are known, each once."""
    choices = [*(["*"] if star else []), *known]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise AppError(f"{where} must be a list, such as [{choices[-1]}].")
    wrong = [item for item in value if item not in choices]
    if wrong:
        raise AppError(f"{where}: there is no {wrong[0]}. Choose from {', '.join(choices)}.")
    return tuple(dict.fromkeys(value))


FIELDS = ("instructions", "model", "thinking", "max_steps", "max_tokens", "tool_groups", "tools", "exclude_tools", "grants", "operations")


def changed_agent(base: Agent, settings: Any, where: str) -> Agent:
    """A built-in agent with the fields of agents.yaml over it. Only what is given changes: an empty list takes all away."""
    from earth_explorer.models import EFFORTS  # It needs this.

    if settings is None:
        return base
    if not isinstance(settings, dict):
        raise AppError(f"{where} must have settings, such as model: chat.")
    unknown = [name for name in settings if name not in FIELDS]
    if unknown:
        raise AppError(f"{where}.{unknown[0]} is not a setting. Use {', '.join(FIELDS)}.")
    given = {name: value for name, value in settings.items() if value is not None}
    changes: dict[str, Any] = {}
    if "instructions" in given:
        text = given["instructions"]
        if not isinstance(text, str) or len(text) > MOST_INSTRUCTIONS:
            raise AppError(f"{where}.instructions must be text of at most {MOST_INSTRUCTIONS:,} characters.")
        changes["instructions"] = text.strip()
    if "model" in given:
        if not isinstance(given["model"], str) or not given["model"].strip():
            raise AppError(f"{where}.model must be the name of a model, or {CHAT_MODEL} for the one that the chat uses.")
        changes["model"] = given["model"].strip()
    if "thinking" in given:
        # YAML reads a bare off and on as false and true in some editors.
        level = {False: "off", True: "on"}.get(given["thinking"]) if isinstance(given["thinking"], bool) else given["thinking"]
        if not isinstance(level, str) or level not in EFFORTS:
            raise AppError(f"{where}.thinking must be one of {', '.join(EFFORTS)}.")
        changes["thinking"] = level
    if "max_steps" in given:
        if type(given["max_steps"]) is not int or not 1 <= given["max_steps"] <= MOST_STEPS:
            raise AppError(f"{where}.max_steps must be a whole number from 1 to {MOST_STEPS:,}.")
        changes["max_steps"] = given["max_steps"]
    if "max_tokens" in given:
        changes["max_tokens"] = parse_tokens(given["max_tokens"], "max_tokens", where)
    grant: dict[str, Any] = {}
    if "tool_groups" in given:
        grant["groups"] = names(given["tool_groups"], f"{where}.tool_groups", GROUPS, star=True)
    if "tools" in given:
        grant["include"] = names(given["tools"], f"{where}.tools", TOOLS)
    if "exclude_tools" in given:
        grant["exclude"] = names(given["exclude_tools"], f"{where}.exclude_tools", TOOLS)
    if "grants" in given:
        grant["grants"] = frozenset(names(given["grants"], f"{where}.grants", GRANTS))
    if "operations" in given:
        grant["operations"] = frozenset(names(given["operations"], f"{where}.operations", analysis_operations.OPERATIONS))
    both = [name for name in grant.get("include", ()) if name in grant.get("exclude", ())]
    if both:
        raise AppError(f"{where}: {both[0]} is in tools and in exclude_tools. Take it out of one of them.")
    changes["grant"] = replace(base.grant, **grant)
    if "grants" in given:
        mine = changes["grant"].tools(TOOLS)
        for name in sorted(grant["grants"]):
            users = [tool for tool, about in TOOLS.items() if name in about.grants.values()]
            if not set(users) & set(mine):
                raise AppError(f"{where}.grants: {name} needs the tool {' or '.join(users)}, which this agent doesn't have.")
    return replace(base, **changes, changed=frozenset(given))


def parse(document: Mapping[str, Any]) -> Agents:
    """The agents with the settings of agents.yaml. Raises AppError with the field that is wrong, and the choices."""
    file = paths.agents_file().name
    unknown = [name for name in document if name not in ("default", "agents")]
    if unknown:
        raise AppError(f"{file}: {unknown[0]} is not a setting. Use default and agents.")
    default = document.get("default", GENERAL)
    if not isinstance(default, str) or default not in BUILT_IN:
        raise AppError(f"{file}: default must be one of {', '.join(BUILT_IN)}.")
    settings = document.get("agents")
    settings = {} if settings is None else settings
    if not isinstance(settings, dict):
        raise AppError(f"{file}: agents must have the settings of {', '.join(BUILT_IN)}.")
    unknown = [name for name in settings if name not in BUILT_IN]
    if unknown:
        raise AppError(f"{file}: there is no agent {unknown[0]}. The agents are {', '.join(BUILT_IN)}.")
    return Agents(default, MappingProxyType({
        name: changed_agent(agent, settings.get(name), f"{file}: agents.{name}") for name, agent in BUILT_IN.items()
    }))


def read() -> Agents:
    return parse(read_yaml(paths.agents_file())[1])


def read_all() -> tuple[Agents, dict[str, Any], str]:
    """The agents, what agents.yaml says itself, and which text of the file that was, for changed."""
    text, document = read_yaml(paths.agents_file())
    return parse(document), document, revision_of(text)


def revision_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def change(wanted: Any, settings: Any, revision: Any, write: bool = True) -> Agent:
    """Saves the settings of one agent, or only checks them. A setting of None goes back to the built-in one, and None
    for all of them resets the agent. revision: of the file that the user saw, so that nothing is lost that somebody
    else saved since."""
    with SAVING:
        text, document = read_yaml(paths.agents_file())
        if wanted not in BUILT_IN:
            raise AppError("There is no such agent.")
        if settings is not None and not isinstance(settings, dict):
            raise AppError("Give the settings of the agent.")
        if write and revision != revision_of(text):
            raise AppError(f"{paths.agents_file().name} changed since you opened this agent. Nothing was saved: open it again to see what it has now.")
        saved = document.get("agents")
        entries = saved if isinstance(saved, dict) else {}
        entry = entries.get(wanted)
        entry = entry if isinstance(entry, dict) else {}
        if settings is None:
            entry = {}
        for name, value in (settings or {}).items():
            if value is None:
                entry.pop(name, None)
            else:
                entry[name] = value
        # An error in the rest of the file is an error here too: it is for the user to correct.
        if entry:
            entries[wanted] = entry
        else:
            entries.pop(wanted, None)
        if entries:
            document["agents"] = entries
        else:
            document.pop("agents", None)
        found = parse(document).agents[wanted]
        if write:
            write_yaml(paths.agents_file(), text, document)
        return found


def set_default(wanted: Any) -> None:
    """The agent of new sessions."""
    with SAVING:
        text, document = read_yaml(paths.agents_file())
        if not isinstance(wanted, str) or wanted not in BUILT_IN:
            raise AppError("There is no such agent.")
        if wanted == GENERAL:
            document.pop("default", None)
        else:
            document["default"] = wanted
        parse(document)
        write_yaml(paths.agents_file(), text, document)
