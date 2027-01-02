"""The agents of the chat: those that are built in, and those of the user, with the choices saved in agents.yaml.

An agent is a prompt, what it may do (permissions.py), and maybe a model of its own."""

import hashlib
import re
import threading
import unicodedata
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
MOST_TITLE = 40
MOST_ABOUT = 1_000
# The ID of an agent of the user, as it is in agents.yaml and after /agents.
OWN_ID = re.compile(r"[a-z][a-z0-9-]{0,49}")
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
    # The built-in agent that an agent of the user started from, or None for a built-in one.
    based_on: str | None = None
    # The fields that agents.yaml sets. All others are built in.
    changed: frozenset[str] = frozenset()

    def lines(self) -> tuple[str | When, ...]:
        """What the prompt says, before it is known what the question may do."""
        return (*prompt_lines("common.v1"), *prompt_lines(self.prompt))


@cache
def prompt_lines(name: str) -> tuple[str | When, ...]:
    return advice((PROMPTS / f"{name}.md").read_text(encoding="utf-8"))


# The agents that know one kind of thing in documents. General and Documents ask them, and can't do the same by themselves.
SPECIALISTS = ("geographic-mapper", "chart-mapper", "materials-expert")
BUILT_IN = {agent.id: agent for agent in (
    Agent(GENERAL, "General", "Answers about everything: places, documents, tables and the web.", "general.v1",
          Grant(exclude=("locate_map", "read_chart", "check_molecule", "save_materials"), agents=SPECIALISTS)),
    Agent(
        "documents", "Documents", "Reads, compares and analyzes your documents, and cites them. It has no web and no maps.",
        "documents.v1", Grant(
            ("catalogue", "documents.read", "materials.read", "documents.edit", "documents.analyze", "collections.read", "collections.edit",
             "tables.read", "jobs.read", "jobs.manage", "navigation"), grants=frozenset({EXPORT_TABLES}), agents=SPECIALISTS),
    ),
    Agent(
        "geo", "Maps", "Finds places and things on the map, measures, and shows results on the globe.", "geo.v1", Grant(
            ("catalogue", "geo.search", "geo.calculate", "wikidata", "tables.read", "tables.edit", "charts", "globe", "geo.background", "jobs.read",
             "navigation"),
            grants=frozenset({SAVE_TABLES})),
    ),
    Agent(
        "geographic-mapper", "Geographic mapper",
        "Finds out where a map or a cross-section in a document is on Earth. It reads the numbers at the edges, known places, the scale bar and the north "
        "arrow, adds a table with the locations to the picture in the document, and shows them on the globe. Ask it with the document and the number or the "
        "caption of the picture, and say what on it matters. Its model needs Vision.",
        "geographic-mapper.v1", Grant(
            ("catalogue", "documents.read", "pictures.maps", "geo.search", "geo.calculate", "wikidata", "tables.read", "globe"), grants=frozenset({SAVE_TABLES})),
    ),
    Agent(
        "chart-mapper", "Chart mapper",
        "Turns a line, scatter, bar or pie chart in a document into a table with its numbers, measured in the image, and adds it to the picture in the document. "
        "Ask it with the document and the number or the caption of the picture. Its model needs Vision.",
        "chart-mapper.v1", Grant(("catalogue", "documents.read", "pictures.charts", "tables.read", "charts"), grants=frozenset({SAVE_TABLES})),
    ),
    Agent(
        "materials-expert", "Materials expert",
        "A chemist and solid-state physicist that reads a document and finds its materials: organic and inorganic compounds, polymers, alloys and minerals, with their "
        "measured properties, their compositions and how they are made. It reads drawn molecules as SMILES, checks them in PubChem and databases of crystals, and saves "
        "all of it in the document. Ask it with the document, and say which materials, properties, pages or pictures matter. Its model needs Vision for drawn molecules.",
        "materials-expert.v1", Grant(
            ("catalogue", "documents.read", "materials.read", "materials.find", "materials.databases", "tables.read", "charts"), grants=frozenset({SAVE_TABLES})),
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


FIELDS = ("title", "about", "instructions", "model", "thinking", "max_steps", "max_tokens", "tool_groups", "tools", "exclude_tools", "grants", "operations", "may_ask")
# What an agent of the user keeps when it is reset. Only it has based_on.
OWN_FIELDS = ("title", "about", "based_on")


def one_line(value: Any, where: str, most: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else None
    if text is None or len(text) > most:
        raise AppError(f"{where} must be text of at most {most} characters.")
    return text


def description(value: Any, where: str) -> str:
    if not isinstance(value, str) or len(value.strip()) > MOST_ABOUT:
        raise AppError(f"{where}.about must be text of at most {MOST_ABOUT:,} characters.")
    return value.strip()


def name_of(value: Any, where: str) -> str:
    title = one_line(value, f"{where}.title", MOST_TITLE)
    if not title or title.isdigit():
        raise AppError(f"{where}.title must be a name, and not only a number.")
    return title


def own_agent(name: Any, settings: Any, where: str) -> Agent:
    """An agent of the user, before its other settings: the built-in one that it is based on, with its own name."""
    if not isinstance(name, str) or not OWN_ID.fullmatch(name):
        raise AppError(f"{where}: the ID of an agent has small letters, digits and -, and starts with a letter, such as my-maps.")
    title = name_of(settings["title"], where)
    base = settings.get("based_on")
    base = GENERAL if base is None else base
    if not isinstance(base, str) or base not in BUILT_IN:
        raise AppError(f"{where}.based_on must be one of {', '.join(BUILT_IN)}.")
    about = settings.get("about")
    return replace(BUILT_IN[base], id=name, title=title, about=description("" if about is None else about, where), based_on=base)


def base_of(agent: Agent) -> Agent:
    """An agent without the settings of the user, for what is built in."""
    return replace(BUILT_IN[agent.based_on], id=agent.id, title=agent.title, about=agent.about, based_on=agent.based_on) if agent.based_on else BUILT_IN[agent.id]


def changed_agent(base: Agent, settings: Any, where: str, known: Mapping[str, Agent]) -> Agent:
    """An agent with the fields of agents.yaml over it. Only what is given changes: an empty list takes all away."""
    from earth_explorer.models import EFFORTS  # It needs this.

    if settings is None:
        return base
    if not isinstance(settings, dict):
        raise AppError(f"{where} must have settings, such as model: chat.")
    fields = ("based_on", *FIELDS) if base.based_on else FIELDS
    unknown = [name for name in settings if name not in fields]
    if unknown:
        raise AppError(f"{where}.{unknown[0]} is not a setting. Use {', '.join(fields)}.")
    given = {name: value for name, value in settings.items() if value is not None and name in FIELDS}
    changes: dict[str, Any] = {}
    if "title" in given:
        changes["title"] = name_of(given["title"], where)
    if "about" in given:
        changes["about"] = description(given["about"], where)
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
    if "may_ask" in given:
        if isinstance(given["may_ask"], list) and base.id in given["may_ask"]:
            raise AppError(f"{where}.may_ask: an agent can't ask itself.")
        grant["agents"] = names(given["may_ask"], f"{where}.may_ask", {name: each for name, each in known.items() if name != base.id})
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
    return replace(base, **changes, changed=frozenset(given) - (set(OWN_FIELDS) if base.based_on else set()))


def parse(document: Mapping[str, Any]) -> Agents:
    """The agents with the settings of agents.yaml. Raises AppError with the field that is wrong, and the choices."""
    file = paths.agents_file().name
    unknown = [name for name in document if name not in ("default", "agents")]
    if unknown:
        raise AppError(f"{file}: {unknown[0]} is not a setting. Use default and agents.")
    settings = document.get("agents")
    settings = {} if settings is None else settings
    if not isinstance(settings, dict):
        raise AppError(f"{file}: agents must have the settings of {', '.join(BUILT_IN)}.")
    bases = dict(BUILT_IN)
    for name, own in settings.items():
        if name in BUILT_IN:
            continue
        if not isinstance(own, dict) or own.get("title") is None:
            raise AppError(f"{file}: there is no agent {name}. The agents are {', '.join(BUILT_IN)}. One of your own needs a title.")
        bases[name] = own_agent(name, own, f"{file}: agents.{name}")
    default = document.get("default", GENERAL)
    if not isinstance(default, str) or default not in bases:
        raise AppError(f"{file}: default must be one of {', '.join(bases)}.")
    found = {name: changed_agent(agent, settings.get(name), f"{file}: agents.{name}", bases) for name, agent in bases.items()}
    # /agents takes an ID or a title, so that each must mean one agent.
    called: dict[str, str] = {}
    for name, agent in found.items():
        for word in (name, agent.title.casefold()):
            other = called.setdefault(word, name)
            if other != name:
                raise AppError(f"{file}: agents.{name}: there is already an agent {found[other].title}, with the ID {other}. Give it another name.")
    return Agents(default, MappingProxyType(found))


def read() -> Agents:
    return parse(read_yaml(paths.agents_file())[1])


def title_of(name: str) -> str:
    """What the user calls a built-in agent. A mistake in agents.yaml is no reason not to show a job."""
    try:
        return read().agents[name].title
    except AppError:
        return BUILT_IN[name].title


def read_all() -> tuple[Agents, dict[str, Any], str]:
    """The agents, what agents.yaml says itself, and which text of the file that was, for changed."""
    text, document = read_yaml(paths.agents_file())
    return parse(document), document, revision_of(text)


def revision_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def check_revision(revision: Any, text: str) -> None:
    if revision != revision_of(text):
        raise AppError(f"{paths.agents_file().name} changed since you opened this. Nothing was saved: open it again to see what it has now.")


def entries_of(document: Mapping[str, Any]) -> dict[str, Any]:
    saved = document.get("agents")
    return saved if isinstance(saved, dict) else {}


def add(settings: Any, revision: Any, write: bool = True) -> Agent:
    """Saves a new agent of the user, or only checks it. settings has its title, and maybe about, based_on and what
    every agent has. Its ID comes from its title, and stays when the title changes."""
    with SAVING:
        text, document = read_yaml(paths.agents_file())
        known = parse(document).agents
        if not isinstance(settings, dict):
            raise AppError("Give the settings of the agent.")
        title = settings.get("title")
        if not isinstance(title, str) or not title.strip():
            raise AppError("Give the agent a name.")
        if write:
            check_revision(revision, text)
        plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
        start = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:MOST_TITLE].strip("-")
        start = start if start[:1].isalpha() else f"agent-{start}".strip("-")
        taken = {*known, *(agent.title.casefold() for agent in known.values())}
        # A title that is there already is an error of parse, and not another number.
        for other in known.values():
            if " ".join(title.split()).casefold() in (other.id, other.title.casefold()):
                raise AppError(f"There is already an agent {other.title}, with the ID {other.id}. Give it another name.")
        name = next(each for each in (start, *(f"{start}-{number}" for number in range(2, len(taken) + 3))) if each not in taken)
        entries = entries_of(document)
        entries[name] = {key: value for key, value in settings.items() if value is not None}
        document["agents"] = entries
        found = parse(document).agents[name]
        if write:
            write_yaml(paths.agents_file(), text, document)
        return found


def remove(wanted: Any, revision: Any) -> None:
    """Takes an agent of the user away. When new sessions start with it, they start with General again."""
    with SAVING:
        text, document = read_yaml(paths.agents_file())
        entries = entries_of(document)
        if not isinstance(wanted, str) or wanted in BUILT_IN or wanted not in entries:
            raise AppError("Only an agent of your own can be removed.")
        check_revision(revision, text)
        entries.pop(wanted)
        # Nobody can ask it any more.
        for entry in entries.values():
            if isinstance(entry, dict) and isinstance(entry.get("may_ask"), list) and wanted in entry["may_ask"]:
                entry["may_ask"].remove(wanted)
        if not entries:
            document.pop("agents")
        if document.get("default") == wanted:
            document.pop("default")
        parse(document)
        write_yaml(paths.agents_file(), text, document)


def change(wanted: Any, settings: Any, revision: Any, write: bool = True) -> Agent:
    """Saves the settings of one agent, or only checks them. A setting of None goes back to the built-in one, and None
    for all of them resets the agent. revision: of the file that the user saw, so that nothing is lost that somebody
    else saved since."""
    with SAVING:
        text, document = read_yaml(paths.agents_file())
        entries = entries_of(document)
        if not isinstance(wanted, str) or wanted not in {*BUILT_IN, *entries}:
            raise AppError("There is no such agent.")
        if settings is not None and not isinstance(settings, dict):
            raise AppError("Give the settings of the agent.")
        if write:
            check_revision(revision, text)
        entry = entries.get(wanted)
        entry = entry if isinstance(entry, dict) else {}
        if settings is None:
            # An agent of the user keeps its name, and what it is based on.
            entry = {} if wanted in BUILT_IN else {name: entry[name] for name in OWN_FIELDS if name in entry}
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
        if not isinstance(wanted, str) or wanted not in {*BUILT_IN, *entries_of(document)}:
            raise AppError("There is no such agent.")
        if wanted == GENERAL:
            document.pop("default", None)
        else:
            document["default"] = wanted
        parse(document)
        write_yaml(paths.agents_file(), text, document)
