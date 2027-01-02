"""Chat models behind OpenAI-compatible APIs.

Servers come from models.yaml, plus Ollama and LM Studio when they run on this computer.
"""

import asyncio
from datetime import date
import json
import os
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

import httpx

from earth_explorer import agents, analysis_operations, paths, screen_context, services, turns
from earth_explorer.agents import CHAT_MODEL, Agent
from earth_explorer.model_limits import OUTPUT_FIELDS, Budget, Limits, Loaded, Size, budget, meter, parse_tokens, size_of
from earth_explorer.model_slots import Endpoint, slots
from earth_explorer.permissions import ASK_AGENT, CHAT, GRANTS, GROUPS, HELPER, Permissions, asking, rendered
from earth_explorer.settings import AppError, parse_url, read_yaml, write_yaml
from earth_explorer.tools import TOOLS, Question, Toolbox, save_edits
from earth_explorer.trace import listening, trace_entry

LOCAL_SERVERS = (
    ("Ollama", "EARTH_EXPLORER_OLLAMA_URL", "http://127.0.0.1:11434/v1"),
    ("LM Studio", "EARTH_EXPLORER_LM_STUDIO_URL", "http://127.0.0.1:1234/v1"),
)
FIELDS = ("name", "url", "model", "api_key")
# Settings that only the file has, not the Models panel. The panel keeps them when it changes a server.
FILE_FIELDS = ("vision",)
# Numbers of a server that the panel can set and take away.
LIMIT_FIELDS = ("contextWindow", "maxTokens", "maxTokensField")
# The most requests that one server can be given at the same time.
MOST_PARALLEL = 1000
# The thinking levels in models.yaml, and what servers expect as reasoning_effort.
# "on" has no value of its own: it is what a model does when nothing is sent.
EFFORTS = {
    "off": "none", "on": None, "minimal": "minimal", "low": "low", "medium": "medium",
    "high": "high", "xhigh": "xhigh", "max": "max",
}
# Offered when a server doesn't say what its models support.
COMMON_LEVELS = ("off", "low", "medium", "high")
MODES = {"tools": "Tools", "vision": "Vision", "audio": "Audio", "thinking": "Thinking"}
LIST_TIMEOUT_SECONDS = 5.0
# The longest wait for the next part of a reply. Local servers may first load a large model.
CHAT_TIMEOUT_SECONDS = 180.0
MAX_MESSAGES = 400
MAX_CHARACTERS = 400_000
# How long Ollama keeps an unused model in memory. Its own default is 5 minutes.
KEEP_LOADED_MINUTES = 30
# Ollama remembers the start that two different questions share, which is the prompt and the tools.
WARM_UP_MESSAGES = ("Hi", "Are you ready?")
# How often a model may use tools before it has to answer.
# The most requests to the model in one answer, each of which may call tools: tool_steps in models.yaml changes it.
# When an answer reaches it, the chat says so and offers to go on with as many again.
TOOL_STEPS = 100
MOST_TOOL_STEPS = 1000
# For the test whether a model sees images: the most tokens, as some think first, and seconds.
SIGHT_TOKENS, SIGHT_SECONDS = 4_000, 120.0
# Tools that are of no use without seeing the picture.
LOOKING = frozenset({"read_document", "locate_map", "read_chart", "check_molecule"})
# The most of an agent that another agent asks.
MOST_HELP_STEPS = 30

def system_prompt(agent: Agent, allowed: Permissions, toolbox: Toolbox, asked_by: Agent | None = None) -> str:
    """What the model is told about its work: only of the tools that it has, and with today's date, so that "listed
    today" or "last month" can be written down. asked_by: the agent that asks, when it is not the user."""
    parts = [rendered(agent.lines(), allowed, "\n")]
    if asked_by:
        parts.append(f"Now the agent {asked_by.title} asks you, for its answer to the user. What you write goes to that agent, not to the user: give what it "
                     "asked for, with the names, numbers and sources, and the references of tables and documents, such as 3f0c1a2b_v1. You don't see their "
                     "conversation and can't ask back: when something is not clear, say what you took it to mean.")
    elif allowed.tools:
        parts.append(other_agents(agent, allowed, toolbox))
    if agent.instructions:
        parts.append(f"The user's own instructions for you:\n{agent.instructions}")
    parts.append(f"Today is {date.today().strftime('%A, %Y-%m-%d')}.")
    return "\n".join(filter(None, parts))


def other_agents(agent: Agent, allowed: Permissions, toolbox: Toolbox) -> str:
    """Who can do what this agent can't, as far as it works now."""
    found = []
    for other in agents.read().agents.values():
        if other.id == agent.id or ASK_AGENT in allowed.tools and other.id in allowed.agents:
            continue
        theirs = toolbox.permissions(other.grant).tools
        more = [group.title for group in GROUPS.values() if set(group.tools) & theirs and not set(group.tools) & allowed.tools]
        if more:
            found.append(f"/agents {other.id} ({', '.join(more)})")
    return ("When the user asks for something that none of your tools can do, say so, and name the command that switches to an agent "
            f"that can: {'; '.join(found)}.") if found else ""


def screen_note(toolbox: Toolbox, screen: Any) -> str:
    """What the user sees left of the chat, as a note for the system prompt (screen_context.py)."""
    return screen_context.resolve(toolbox, screen).note


class ModelError(AppError):
    """A problem with a model or its server."""


class KeyRejected(ModelError):
    """The server is there, but needs another API key."""


@dataclass(frozen=True)
class Server:
    name: str
    url: str
    model: str | None
    key: str | None = None
    key_variable: str | None = None
    detected: bool = False
    # Models that can see images, as models.yaml says: all models of the server (True), or these.
    vision: bool | tuple[str, ...] = False
    # How many requests of jobs it gets at the same time, as models.yaml says. None: see endpoint_of.
    parallel: int | None = None
    # For each of its models that has no limits of its own (model_limits.py).
    limits: Limits = Limits()

    def sees_images(self, model: str) -> bool:
        return self.vision is True or (isinstance(self.vision, tuple) and model in self.vision)

    @property
    def key_label(self) -> str:
        """Describes the key without revealing it."""
        if self.key_variable:
            return f"${self.key_variable}" + ("" if self.key else " (not set)")
        if not self.key:
            return "none"
        return "••••" + (self.key[-4:] if len(self.key) >= 16 else "")

    @property
    def address(self) -> tuple[str, int | None]:
        url = httpx.URL(self.url)
        host = "localhost" if url.host in ("127.0.0.1", "::1") else url.host
        return host, url.port or {"http": 80, "https": 443}[url.scheme]

    @property
    def headers(self) -> dict[str, str]:
        if self.key_variable and not self.key:
            raise ModelError(f"The environment variable {self.key_variable} is not set.")
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}


def models_file() -> Path:
    return paths.models_file()


def parse_server(entry: Any, where: str) -> Server:
    if not isinstance(entry, dict):
        raise ModelError(f"{where} needs a name and a URL.")
    unknown = [str(key) for key in entry if key not in (*FIELDS, *FILE_FIELDS, *LIMIT_FIELDS, "parallel")]
    if unknown:
        raise ModelError(f"{where} has an unknown setting: {', '.join(unknown)}.")
    for field in FIELDS:
        value = entry.get(field)
        if value is None and field in ("model", "api_key"):
            continue
        if not isinstance(value, str) or not value.strip():
            raise ModelError(f"{where} needs text for {field}. In YAML, put numbers in quotes.")

    name = entry["name"].strip()
    if "/" in name:
        raise ModelError(f"{where} has a name with a slash. Use a name without one.")
    url = parse_url(entry["url"])
    if not url:
        raise ModelError(f"{where} needs a URL such as http://localhost:11434/v1.")

    key = (entry.get("api_key") or "").strip() or None
    variable = re.fullmatch(r"\$\{(\w+)\}", key) if key else None
    if variable:
        key = os.getenv(variable[1])
    if key and not (key.isascii() and key.isprintable()):
        raise ModelError(f"{where} has an API key with unsupported characters.")
    model = entry.get("model")
    return Server(name, url, model.strip() if model else None, key, variable[1] if variable else None,
                  vision=parse_vision(entry.get("vision", False), where), parallel=parse_parallel(entry.get("parallel"), where), limits=parse_limits(entry, where, url))


def parse_limits(entry: Any, where: str, url: str) -> Limits:
    """contextWindow, maxTokens and maxTokensField of a server."""
    field = entry.get("maxTokensField")
    if field is not None and field not in OUTPUT_FIELDS:
        raise ModelError(f"{where} needs {' or '.join(OUTPUT_FIELDS)} for maxTokensField.")
    return Limits(parse_tokens(entry.get("contextWindow"), "contextWindow", where), parse_tokens(entry.get("maxTokens"), "maxTokens", where),
                  field or OUTPUT_FIELDS[httpx.URL(url).host == "api.openai.com"])


def saved_limits(document: dict[str, Any]) -> dict[str, dict[str, int]]:
    """What limits says of single models: {"Workstation/llama3.2": {"contextWindow": 8192}}."""
    saved = document.get("limits") or {}
    if not isinstance(saved, dict):
        raise ModelError("limits needs contextWindow or maxTokens for each model.")
    for name, values in saved.items():
        if not isinstance(values, dict) or not values or set(values) - {"contextWindow", "maxTokens"}:
            raise ModelError(f"{name} in limits needs contextWindow or maxTokens.")
        for field, value in values.items():
            parse_tokens(value, field, f"{name} in limits")
    return saved


def limits_of(document: dict[str, Any], server: Server, model: str, name: str) -> Limits:
    """The limits of a model: its own before those of its server, and how it is loaded now."""
    own = saved_limits(document).get(name, {})
    return replace(server.limits, configured=own.get("contextWindow", server.limits.configured), output=own.get("maxTokens", server.limits.output)) \
        .with_loaded(loaded_models.get((server.url, model)))


def set_limits(name: Any, values: Any) -> None:
    """The limits of one model. None takes one away, so that the one of its server counts again."""
    text, document = read_document()
    if not isinstance(name, str) or not resolve(parse_document(document)[0], name):
        raise ModelError(f"{str(name)[:80]} is no longer available.")
    if not isinstance(values, dict) or set(values) - {"contextWindow", "maxTokens"}:
        raise ModelError("These limits are not valid.")
    saved = saved_limits(document)
    kept = {**saved.get(name, {}), **values}
    kept = {field: parse_tokens(value, field, name) for field, value in kept.items() if value is not None}
    if kept:
        if not document.get("limits"):
            document["limits"] = {}
        document["limits"][name] = kept
    elif name in saved:
        del document["limits"][name]
        if not document["limits"]:
            del document["limits"]
    write_yaml(models_file(), text, document)


def parse_parallel(value: Any, where: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= MOST_PARALLEL:
        raise ModelError(f"{where} needs a whole number from 1 to {MOST_PARALLEL} for parallel.")
    return value


def runs_here(server: Server, model: str) -> bool:
    """Whether a model runs on this computer, so that what it reads stays here. Ollama passes a model whose name ends
    in "cloud" on to its own servers, though its address is this computer's."""
    return services.on_this_computer(server.url) and not model.lower().endswith("cloud")


def endpoint_of(server: Server, model: str) -> Endpoint:
    """The places at a server for a model (model_slots.py): one request of jobs at a time on this computer, and
    elsewhere as many as there are agents, unless models.yaml says otherwise. Ollama's cloud models don't use the
    places of the models on this computer."""
    here = runs_here(server, model)
    host, port = server.address
    key = f"{host}:{port}" + (" cloud" if not here and services.on_this_computer(server.url) else "")
    return Endpoint(key, server.name, here, server.parallel or (1 if here else None))


def sees_images(server: Server, model: str) -> bool | None:
    """Whether a model sees images: models.yaml says so, or the server says what the model can do. None: nobody says."""
    if server.sees_images(model):
        return True
    abilities = known_abilities.get((server.url, model))
    return "vision" in abilities["modes"] if abilities else known_sight.get((server.url, model))


def remember_sight(server: Server, model: str, sees: bool = True) -> None:
    known_sight[server.url, model] = sees


async def test_sight(client: httpx.AsyncClient, server: Server, model: str, limits: Limits) -> bool:
    """Has a model that nobody knows this of read a number from an image that the app made, once for each run of the app. Nothing
    of the user is sent. A server that doesn't answer is asked again the next time."""
    from earth_explorer.describe_pictures import WHICH_NUMBER, reads, test_image  # They need this.

    digits = str(1000 + uuid4().int % 9000)
    image = await asyncio.to_thread(test_image, digits)
    body = {"model": model, "stream": False, limits.field: min(SIGHT_TOKENS, limits.output or SIGHT_TOKENS), "messages": [{"role": "user", "content": [
        {"type": "text", "text": WHICH_NUMBER}, {"type": "image_url", "image_url": {"url": image["image"]}}]}]}
    try:
        async with slots.chat(endpoint_of(server, model)):
            response = await client.post(f"{server.url}/chat/completions", headers=server.headers, json=body, timeout=SIGHT_SECONDS, follow_redirects=False)
        if response.status_code in (400, 404, 415, 422, 500, 501):  # How servers refuse an image.
            remember_sight(server, model, False)
            return False
        if not response.is_success:
            return False
        said = split_thinking(response.json()["choices"][0]["message"].get("content") or "")[1]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return False
    remember_sight(server, model, reads(digits, said))
    return known_sight[server.url, model]


def parse_vision(value: Any, where: str) -> bool | tuple[str, ...]:
    """vision: true for every model of the server, or a list of the models that can see images."""
    if isinstance(value, bool):
        return value
    if isinstance(value, list) and value and all(isinstance(item, str) and item.strip() for item in value):
        return tuple(item.strip() for item in value)
    raise ModelError(f"{where} needs true, false or a list of model names for vision.")


def read_document() -> tuple[str, dict[str, Any]]:
    text, document = read_yaml(models_file())
    if not isinstance(document.get("models") or [], list):
        raise ModelError(f"{models_file().name} needs a list called models.")
    return text, document


def parse_document(document: dict[str, Any]) -> tuple[list[Server], str | None]:
    servers = [
        parse_server(entry, f"Server {position} in {models_file().name}")
        for position, entry in enumerate(document.get("models") or [], 1)
    ]
    names = [server.name.casefold() for server in servers]
    if len(set(names)) != len(names):
        raise ModelError("Two servers have the same name.")
    default = document.get("default")
    if default is not None and not isinstance(default, str):
        raise ModelError("default must be the name of a model.")

    # Add the local servers, unless the file already lists all models of that server.
    addresses = {server.address for server in servers if not server.model}
    for name, variable, url in LOCAL_SERVERS:
        url = os.getenv(variable, url)
        if not url:
            continue
        server = replace(parse_server({"name": name, "url": url}, variable), detected=True)
        if server.address not in addresses:
            if name.casefold() in names:
                server = replace(server, name=f"{name} (detected)")
            servers.append(server)
    return servers, default


def saved_levels(document: dict[str, Any]) -> dict[str, str]:
    levels = document.get("thinking") or {}
    if not isinstance(levels, dict) or any(
        not isinstance(level, str) or level not in EFFORTS for level in levels.values()
    ):
        raise ModelError(f"thinking needs a level for each model: {', '.join(EFFORTS)}.")
    return levels


def keep_loaded_minutes(document: dict[str, Any]) -> int:
    minutes = document.get("keep_loaded_minutes", KEEP_LOADED_MINUTES)
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ModelError("keep_loaded_minutes must be a whole number from 1 to 1440.")
    return minutes


def tool_steps(document: dict[str, Any]) -> int:
    steps = document.get("tool_steps", TOOL_STEPS)
    if type(steps) is not int or not 1 <= steps <= MOST_TOOL_STEPS:
        raise ModelError(f"tool_steps must be a whole number from 1 to {MOST_TOOL_STEPS}.")
    return steps


# How a reply ends well, as finish_reason says it.
GOOD_ENDS = ("stop", "tool_calls")
ENDS = {
    "length": "it reached the most tokens that the model may write",
    "content_filter": "the content filter of the server stopped it",
    "refusal": "the model refused to answer",
    "disconnected": "the connection to the model ended too early",
    "unreadable": "the end of the reply is missing or can't be read",
    "context": "what the tools found no longer fits in the context of the model",
    "no_calls": "the model announced a tool call that did not arrive",
}


def incomplete_note(reason: str, calls: int, unsaved: bool, ran: bool) -> str:
    """What the user reads below an answer that broke off: why, what did not happen, and what did."""
    return " ".join(filter(None, (
        f"This answer is not complete: {ENDS.get(reason, f'the server ended it with “{reason}”')}.",
        calls and f"Its last {'tool call' if calls == 1 else f'{calls} tool calls'} did not run.",
        unsaved and "The changes of titles and metadata were not saved.",
        ran and "Anything else that earlier steps did stays.",
        "Ask again to get a complete answer.")))


def stopped_note(steps: int) -> str:
    return (f"I stopped after {steps} {'step' if steps == 1 else 'steps'} with tools, before I was done. Click Continue to let me go on, or raise "
            "tool_steps in models.yaml.")


@dataclass(frozen=True)
class Task:
    """Something that the app asks a model for by itself, for which /model can choose another model than the chat's."""
    title: str
    about: str
    # The parts of a task that can have a model each, such as read and write.
    roles: tuple[str, ...] = ()


# The tasks that this version has. Each operation of the analysis jobs adds its own.
TASKS = {
    "name_jobs": Task("Name jobs", "Only a model on this computer, as it sees file names."),
}
# The model of the chat that asks, or for a job without a chat, the model in use.
CHAT = "chat"


@dataclass(frozen=True)
class TaskModel:
    server: Server
    model: str
    name: str
    level: str | None
    # Why this model: task, default (of all tasks) or chat.
    reason: str


def parse_choice(value: Any, where: str) -> tuple[str, str | None]:
    """A model in tasks: its name, or its name and how much it thinks."""
    model, level = (value.get("model"), value.get("thinking")) if isinstance(value, dict) else (value, None)
    if not isinstance(model, str) or not model.strip() or (isinstance(value, dict) and set(value) - {"model", "thinking"}):
        raise ModelError(f"{where} in tasks needs the name of a model, or model and thinking.")
    if level is not None and (not isinstance(level, str) or level not in EFFORTS):
        raise ModelError(f"{where} in tasks has an unknown thinking level. Use one of {', '.join(EFFORTS)}, in quotes.")
    return model.strip(), level


def task_choices(document: dict[str, Any]) -> dict[tuple[str, str | None], tuple[str, str | None]]:
    """The models chosen in tasks, by task and role: {("default", None): ("chat", None), …}."""
    saved = document.get("tasks") or {}
    if not isinstance(saved, dict):
        raise ModelError("tasks needs a model for each task.")
    choices = {}
    for task, value in saved.items():
        roles = TASKS[task].roles if task in TASKS else ()
        if roles and isinstance(value, dict) and not set(value) & {"model", "thinking"}:
            unknown = [str(role) for role in value if role not in roles]
            if unknown:
                raise ModelError(f"{task} in tasks has an unknown part: {', '.join(unknown)}.")
            choices |= {(task, role): parse_choice(choice, f"{task}, {role}") for role, choice in value.items()}
        else:
            choices[str(task), None] = parse_choice(value, str(task))
    return choices


def resolve_task(document: dict[str, Any], task: str, role: str | None = None, chat: str | None = None) -> TaskModel | None:
    """The model for a task: chosen for its role, for the task, or for all tasks, and else the model of the chat (chat,
    or the model in use). None when that leads to no model. A chosen model that is gone is an error: another one is
    never taken in its place."""
    servers, active = parse_document(document)
    choices = task_choices(document)
    name, level, reason = CHAT, None, "chat"
    for key, why in (((task, role), "task"), ((task, None), "task"), (("default", None), "default")):
        if key in choices:
            name, level = choices[key]
            reason = "chat" if name == CHAT else why
            break
    chosen = (chat or active) if name == CHAT else name
    if not chosen:
        return None
    found = resolve(servers, chosen)
    if not found:
        raise ModelError(f"{chosen}, the model for {TASKS[task].title if task in TASKS else task}, is no longer available. "
                         "Choose another in /model.")
    return TaskModel(*found, chosen, level or saved_levels(document).get(chosen), reason)


def set_task(task: Any, role: Any, model: Any) -> None:
    """Chooses the model of a task, or of all tasks (default). None takes the choice away."""
    if task != "default" and task not in TASKS or role is not None and role not in (TASKS[task].roles if task in TASKS else ()):
        raise ModelError("There is no such task.")
    text, document = read_document()
    servers, _ = parse_document(document)
    choices = task_choices(document)
    if model is not None and model != CHAT and (not isinstance(model, str) or not resolve(servers, model)):
        raise ModelError(f"{model} is no longer available.")
    if model is None and (task, role) not in choices:
        return
    tasks = document.get("tasks")
    if not tasks:
        tasks = document["tasks"] = {}
    if role is None:
        holder, key = tasks, task
    else:
        if (task, None) in choices or task not in tasks:
            # One model for the whole task becomes one for each part.
            tasks[task] = {each: tasks[task] for each in TASKS[task].roles} if task in tasks else {}
        holder, key = tasks[task], role
    if model is None:
        holder.pop(key, None)
    elif isinstance(holder.get(key), dict) and "model" in holder[key]:
        holder[key]["model"] = model
    else:
        holder[key] = model
    if role is not None and not tasks[task]:
        del tasks[task]
    if not tasks:
        del document["tasks"]
    write_yaml(models_file(), text, document)


def rename_in_tasks(document: dict[str, Any], old: str, new: str) -> None:
    """The choices of tasks follow a server that gets another name."""
    def walk(holder: Any) -> None:
        for key, value in holder.items():
            if isinstance(value, dict):
                walk(value)
            elif key != "thinking" and belongs_to(value, old):
                holder[key] = new + value[len(old):]

    walk(document.get("tasks") or {})


def described_tasks(document: dict[str, Any], servers: list[Server]) -> list[dict[str, Any]]:
    """The tasks with their choices, for the Models view. missing: a chosen model that is gone."""
    choices = task_choices(document)

    def row(task: str, role: str | None, title: str, about: str) -> dict[str, Any]:
        name, level = choices.get((task, role), (None, None))
        return {"task": task, "role": role, "title": title, "about": about, "model": name, "thinking": level,
                "missing": name not in (None, CHAT) and not resolve(servers, name)}

    rows = [row("default", None, "All tasks", "The model for every task that has none of its own.")]
    for task, about in TASKS.items():
        for role in about.roles or (None,):
            rows.append(row(task, role, about.title + (f": {role}" if role else ""), about.about))
    # A task that this version doesn't have, or a mistake in the file: shown, so that it isn't believed to work.
    rows += [{**row(task, None, task, "This version has no such task."), "missing": True}
             for task, role in choices if task != "default" and task not in TASKS]
    return rows


def belongs_to(name: Any, server: str) -> bool:
    return isinstance(name, str) and (name == server or name.startswith(f"{server}/"))


def set_default(document: dict[str, Any], name: str | None) -> None:
    if name:
        document["default"] = name
    else:
        document.pop("default", None)


def find_entry(document: dict[str, Any], name: Any) -> dict[str, Any]:
    for entry in document.get("models") or []:
        if entry["name"].strip() == name:
            return entry
    raise ModelError(f"{name} is no longer in {models_file().name}.")


def save_server(original: str | None, values: Any) -> None:
    """Adds a server, or changes the one named original. A missing api_key keeps the saved key."""
    if not isinstance(values, dict) or any(key not in (*FIELDS, *LIMIT_FIELDS, "parallel") for key in values):
        raise ModelError("These server settings are not valid.")
    values = {key: value.strip() if isinstance(value, str) else value for key, value in values.items()}
    parse_server({key: value for key, value in values.items() if value not in (None, "") or key in ("name", "url")}, "The server")

    text, document = read_document()
    _, default = parse_document(document)
    if original is None:
        entry: dict[str, Any] = {}
        if not document.get("models"):
            document["models"] = []
        document["models"].append(entry)
    else:
        entry = find_entry(document, original)
    for key, value in values.items():
        if value:
            entry[key] = value
        else:
            entry.pop(key, None)

    # Keep the model in use and the thinking levels when the server is renamed.
    if original:
        task_choices(document)
        rename_in_tasks(document, original, values["name"])
    if original and belongs_to(default, original):
        set_default(document, values["name"] + default[len(original):])
    if original:
        levels = saved_levels(document)
        for name in [name for name in levels if belongs_to(name, original)]:
            levels[values["name"] + name[len(original):]] = levels.pop(name)
        limits = saved_limits(document)
        for name in [name for name in limits if belongs_to(name, original)]:
            limits[values["name"] + name[len(original):]] = limits.pop(name)
    servers, default = parse_document(document)
    if default and not resolve(servers, default):
        set_default(document, None)
    write_yaml(models_file(), text, document)


def remove_server(name: Any) -> None:
    text, document = read_document()
    parse_document(document)
    document["models"].remove(find_entry(document, name))
    levels = saved_levels(document)
    for model in [model for model in levels if belongs_to(model, name)]:
        del levels[model]
    if not levels:
        document.pop("thinking", None)
    limits = saved_limits(document)
    for model in [model for model in limits if belongs_to(model, name)]:
        del limits[model]
    if not limits:
        document.pop("limits", None)
    servers, default = parse_document(document)
    if default and not resolve(servers, default):
        set_default(document, None)
    write_yaml(models_file(), text, document)


def use_model(name: str | None) -> None:
    """Remembers the model in use, so that it is used again after a restart."""
    text, document = read_document()
    servers, default = parse_document(document)
    if name and not resolve(servers, name):
        raise ModelError(f"{name} is no longer available.")
    if name != default:
        set_default(document, name)
        write_yaml(models_file(), text, document)


def set_thinking(name: Any, level: Any) -> None:
    """Saves the thinking level for a model. None goes back to the server's default."""
    text, document = read_document()
    servers, _ = parse_document(document)
    if not isinstance(name, str) or not resolve(servers, name):
        raise ModelError(f"{name} is no longer available.")
    if level is not None and (not isinstance(level, str) or level not in EFFORTS):
        raise ModelError("This thinking level is not valid.")
    levels = saved_levels(document)
    if level is None:
        levels.pop(name, None)
        if not levels:
            document.pop("thinking", None)
    else:
        if not document.get("thinking"):
            document["thinking"] = {}
        document["thinking"][name] = level
    write_yaml(models_file(), text, document)


def error_message(response: httpx.Response, server: Server) -> str:
    if response.status_code in (401, 403):
        return "The server rejected the API key." if server.key else "The server needs an API key."
    try:
        detail = response.json()["error"]
        detail = detail["message"] if isinstance(detail, dict) else detail
    except (ValueError, KeyError, TypeError):
        detail = None
    text = f"The server returned an error ({response.status_code})."
    if isinstance(detail, str) and detail:
        if server.key:
            detail = detail.replace(server.key, "••••")
        text = f"{text[:-1]}: {detail[:300]}"
    return text


def response_error(response: httpx.Response, server: Server) -> ModelError:
    problem = KeyRejected if response.status_code in (401, 403) else ModelError
    return problem(error_message(response, server))


def request_timeout(seconds: float) -> httpx.Timeout:
    return httpx.Timeout(seconds, connect=LIST_TIMEOUT_SECONDS)


@contextmanager
def connection_errors() -> Iterator[None]:
    try:
        yield
    except httpx.ConnectError as error:
        raise ModelError("The server is not reachable.") from error
    except httpx.TimeoutException as error:
        raise ModelError("The server took too long to reply.") from error
    except httpx.HTTPError as error:
        raise ModelError("The connection to the server failed.") from error


async def available_models(client: httpx.AsyncClient, server: Server) -> list[str]:
    with connection_errors():
        response = await client.get(
            f"{server.url}/models", headers=server.headers, follow_redirects=False,
            timeout=request_timeout(LIST_TIMEOUT_SECONDS),
        )
    if not response.is_success:
        raise response_error(response, server)
    try:
        payload = response.json()
    except (ValueError, RecursionError):
        payload = None
    data = payload.get("data") if isinstance(payload, dict) else None
    if data is None and isinstance(payload, dict) and payload.get("object") == "list":
        data = []  # Ollama sends null when no models are installed.
    if not isinstance(data, list):
        raise ModelError("The server sent an unexpected reply. Check that the URL ends in /v1.")
    return [item["id"] for item in data if isinstance(item, dict) and isinstance(item.get("id"), str)]


async def describe(
    client: httpx.AsyncClient, server: Server, document: dict[str, Any]
) -> dict[str, Any] | None:
    levels = saved_levels(document)
    status, ready = "Connected", True
    model_ids = [server.model] if server.model else []
    abilities = {}
    try:
        available = await available_models(client, server)
    except ModelError as error:
        if server.detected and not isinstance(error, KeyRejected):
            return None
        status, ready = str(error), False
    else:
        if not server.model:
            model_ids = available
            if not available:
                status, ready = "The server has no models.", False
        elif server.model not in available:
            # Ollama lists "llama3.2" as "llama3.2:latest".
            if f"{server.model}:latest" not in available:
                status, ready = "The server does not list this model.", False
        if ready:
            abilities = await read_abilities(client, server, model_ids)

    models = []
    for model in model_ids:
        name = server.name if server.model else f"{server.name}/{model}"
        known = abilities.get(model)
        if known:
            known_abilities[server.url, model] = known
        # Without information, assume that the model can chat and offer the common levels.
        about = known or {"chat": True, "modes": [], "thinking": {"options": list(COMMON_LEVELS), "default": None}}
        if server.sees_images(model) and "vision" not in about["modes"]:
            about = {**about, "modes": [*about["modes"], "vision"]}
        thinking = about["thinking"]
        models.append({
            "name": name, "id": model, "ready": ready and about["chat"], "chat": about["chat"],
            "known": known is not None, "modes": [MODES[mode] for mode in about["modes"]],
            "thinking": {**thinking, "level": levels.get(name)} if thinking else None,
            "facts": about.get("facts") or {}, "limits": described_limits(document, server, model, name),
        })
    return {
        "name": server.name, "url": server.url, "model": server.model, "key": server.key_label,
        "key_variable": server.key_variable, "detected": server.detected, "parallel": server.parallel,
        "contextWindow": server.limits.configured, "maxTokens": server.limits.output, "maxTokensField": saved_field(document, server),
        "status": status, "ready": ready, "models": models,
    }


def saved_field(document: dict[str, Any], server: Server) -> str | None:
    """The chosen field for the most tokens to write, or None when nobody chose."""
    return None if server.detected else find_entry(document, server.name).get("maxTokensField")


def described_limits(document: dict[str, Any], server: Server, model: str, name: str) -> dict[str, Any]:
    """What is set for a model, what its server has loaded, and what counts."""
    limits, own, loaded = limits_of(document, server, model, name), saved_limits(document).get(name, {}), loaded_models.get((server.url, model))
    return {
        "own": {"contextWindow": own.get("contextWindow"), "maxTokens": own.get("maxTokens")},
        "configured": limits.configured, "loaded": limits.loaded, "loadedNote": loaded.note if loaded else None,
        "context": limits.context, "output": limits.output, "field": limits.field,
    }


async def list_models(client: httpx.AsyncClient) -> dict[str, Any]:
    document = read_document()[1]
    servers, default = parse_document(document)
    saved_levels(document)
    saved_limits(document)
    described = await asyncio.gather(*(describe(client, server, document) for server in servers))
    return {
        "file": str(models_file()),
        "active": default,
        "tasks": described_tasks(document, servers),
        "servers": [server for server in described if server],
    }


def resolve(servers: list[Server], name: str) -> tuple[Server, str] | None:
    """Finds the server and model ID for a name such as "Gateway" or "Ollama/llama3.2"."""
    for server in servers:
        if server.model and server.name == name:
            return server, server.model
        if not server.model and name.startswith(f"{server.name}/"):
            return server, name[len(server.name) + 1:]
    return None


def check_messages(messages: Any) -> list[dict[str, Any]]:
    """Accepts the user's messages, and the model's messages and tool results from earlier replies."""
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise ModelError("The conversation is too long or not valid.")
    checked = []
    for message in messages:
        if (
            not isinstance(message, dict)
            or message.get("role") not in ("user", "assistant", "tool")
            or not isinstance(message.get("content"), str)
        ):
            raise ModelError("The conversation is not valid.")
        checked.append({key: message[key] for key in ("role", "content", "tool_calls", "tool_call_id") if key in message})
    if len(json.dumps(checked)) > MAX_CHARACTERS:
        raise ModelError("The conversation is too long.")
    return checked


def split_thinking(text: str) -> tuple[str, str]:
    """Separates the thinking that some servers put in <think> tags at the start of the reply."""
    text = text.lstrip()
    if text.startswith("<think>"):
        thinking, _, reply = text.removeprefix("<think>").partition("</think>")
        # While streaming, the end may be the first part of the closing tag.
        if "</think>" not in text:
            for length in range(min(len(thinking), len("</think>") - 1), 0, -1):
                if "</think>".startswith(thinking[-length:]):
                    thinking = thinking[:-length]
                    break
        return thinking.lstrip(), reply.lstrip()
    return "", "" if "<think>".startswith(text) else text


async def read_chunks(response: httpx.Response, about: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    """Yields the message parts from a streamed reply, or from a server that doesn't stream.

    Adds why the model stopped, how many tokens it used and whether the reply came to its end, to about.
    """

    def note(payload: dict[str, Any]) -> None:
        if payload.get("usage"):
            about["usage"] = payload["usage"]
        if payload.get("choices") and (reason := payload["choices"][0].get("finish_reason")):
            # A bad end stays one, whatever follows it.
            if about.get("finishReason") in (None, *GOOD_ENDS):
                about["finishReason"] = str(reason)[:40]

    if "text/event-stream" not in response.headers.get("content-type", ""):
        await response.aread()
        payload = response.json()
        note(payload)
        about["ended"] = True
        yield payload["choices"][0]["message"]
        return
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            about["ended"] = True
            return
        chunk = json.loads(data)
        if chunk.get("error"):
            error = chunk["error"]
            detail = error.get("message") if isinstance(error, dict) else error
            raise ModelError(f"The server stopped with an error: {str(detail)[:300]}")
        note(chunk)
        if chunk.get("choices"):
            yield chunk["choices"][0].get("delta") or {}


def thinking_options(values: Any, default: Any) -> dict[str, Any]:
    """Translates a server's levels, such as [False, "low", "high"], to the names in EFFORTS."""
    names = {False: "off", "none": "off", "off": "off", True: "on", "on": "on"}

    def level(value: Any) -> str | None:
        return names.get(value, value if value in EFFORTS else None) if isinstance(value, (bool, str)) else None

    found = {level(value) for value in values} if isinstance(values, list) else set()
    options = [name for name in EFFORTS if name in found]
    if len(options) > 2 and "on" in options:
        options.remove("on")  # The levels already say more than "on".
    return {"options": options or ["off", "on"], "default": level(default)}


async def fetch_json(client: httpx.AsyncClient, server: Server, method: str, path: str, **options: Any) -> Any:
    """Reads extra information. Returns None if the server doesn't offer it."""
    try:
        response = await client.request(
            method, f"{server.url.removesuffix('/v1')}{path}", headers=server.headers,
            follow_redirects=False, timeout=request_timeout(LIST_TIMEOUT_SECONDS), **options,
        )
        return response.json() if response.is_success else None
    except (httpx.HTTPError, ValueError, RecursionError):
        return None


async def read_abilities(client: httpx.AsyncClient, server: Server, model_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Asks Ollama or LM Studio what each model can do. Other servers have no standard for this."""
    if not server.url.endswith("/v1"):
        return {}
    ollama, studio = await asyncio.gather(
        fetch_json(client, server, "GET", "/api/version"), fetch_json(client, server, "GET", "/api/v1/models")
    )
    abilities = {}
    if isinstance(studio, dict) and isinstance(studio.get("models"), list):
        studio_servers.add(server.url)
        ollama_servers.discard(server.url)
        for model in model_ids:
            loaded_models[server.url, model] = loaded_in_studio(studio, model)
        for item in studio["models"]:
            if not isinstance(item, dict) or item.get("key") not in model_ids:
                continue
            given = item.get("capabilities")
            given = given if isinstance(given, dict) else {}
            reasoning = given.get("reasoning")
            modes = [mode for mode, key in (("tools", "trained_for_tool_use"), ("vision", "vision")) if given.get(key)]
            thinking = None
            if isinstance(reasoning, dict):
                modes.append("thinking")
                thinking = thinking_options(reasoning.get("allowed_options"), reasoning.get("default"))
            quantization = item.get("quantization")
            abilities[item["key"]] = {"chat": item.get("type") != "embedding", "modes": modes, "thinking": thinking,
                                      "facts": model_facts(
                                          item.get("params_string"),
                                          quantization.get("name") if isinstance(quantization, dict) else None,
                                          item.get("format"), item.get("max_context_length"), None)}
    elif isinstance(ollama, dict) and "version" in ollama:
        ollama_servers.add(server.url)
        studio_servers.discard(server.url)
        running = await fetch_json(client, server, "GET", "/api/ps")
        for model in model_ids:
            loaded_models[server.url, model] = loaded_in_ollama(running, model)
        details = await asyncio.gather(*(
            fetch_json(client, server, "POST", "/api/show", json={"model": model}) for model in model_ids
        ))
        for model, item in zip(model_ids, details):
            if not isinstance(item, dict) or not isinstance(item.get("capabilities"), list):
                continue
            modes = [mode for mode in MODES if mode in item["capabilities"]]
            thinking = None
            if "thinking" in modes:
                levels = item.get("thinking")
                levels = levels if isinstance(levels, dict) else {}
                thinking = thinking_options(levels.get("values"), levels.get("default", True))
            about = item.get("details") if isinstance(item.get("details"), dict) else {}
            info = item.get("model_info") if isinstance(item.get("model_info"), dict) else {}
            context = next((value for key, value in info.items() if key.endswith(".context_length")), None)
            temperature = re.search(r"^temperature\s+(\S+)", str(item.get("parameters") or ""), re.MULTILINE)
            abilities[model] = {"chat": "completion" in item["capabilities"], "modes": modes, "thinking": thinking,
                                "facts": model_facts(about.get("parameter_size"), about.get("quantization_level"),
                                                     about.get("runner"), context,
                                                     temperature[1] if temperature else None)}
    return abilities


def model_facts(parameters: Any, quantization: Any, runner: Any, context: Any, temperature: Any) -> dict[str, Any]:
    """What a server says about a model, for the user to see: its size, quantization, runner, longest context and
    default temperature. Only what the server gave, and only short texts and numbers."""
    facts = {
        "parameters": parameters, "quantization": quantization, "runner": runner,
        "context": context if type(context) is int and context > 0 else None, "temperature": temperature,
    }
    return {key: value if isinstance(value, int) else str(value)[:40]
            for key, value in facts.items() if value not in (None, "")}


# What the servers last said about their models, by (url, model).
known_abilities: dict[tuple[str, str], dict[str, Any]] = {}
# Whether a model saw a test image, where neither models.yaml nor the server says it: by address and model.
known_sight: dict[tuple[str, str], bool] = {}
# The URLs of servers that are known to be Ollama.
ollama_servers: set[str] = set()
studio_servers: set[str] = set()
# How the models on this computer are loaded, by (url, model), as their servers last said.
loaded_models: dict[tuple[str, str], Loaded] = {}
# How many questions were asked, so that a warm-up can stop when it is no longer useful.
questions_asked = 0


def runs_in_ollama(server: Server, model: str) -> bool:
    """Whether the model runs in Ollama itself, and not in its cloud."""
    return server.url in ollama_servers and not model.endswith("cloud")


def tokens_or_none(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def loaded_in_ollama(payload: Any, model: str) -> Loaded:
    """What GET /api/ps says of a model: whether it is in memory, and with which context."""
    models = payload.get("models") if isinstance(payload, dict) else None
    for item in models if isinstance(models, list) else []:
        if isinstance(item, dict) and item.get("name") in (model, f"{model}:latest"):
            context = tokens_or_none(item.get("context_length"))
            return Loaded(True, context, None if context else "Ollama does not say with which context it is loaded.")
    return Loaded()


def loaded_in_studio(payload: Any, model: str) -> Loaded:
    """What GET /api/v1/models says of a model. It can be loaded more than once, and nobody says which one answers."""
    models = payload.get("models") if isinstance(payload, dict) else None
    for item in models if isinstance(models, list) else []:
        if not isinstance(item, dict) or item.get("key") != model:
            continue
        found = item.get("loaded_instances")
        found = [each for each in found if isinstance(each, dict)] if isinstance(found, list) else []
        contexts = {tokens_or_none(each["config"].get("context_length") if isinstance(each.get("config"), dict) else None) for each in found}
        if not found:
            return Loaded()
        if len(contexts) > 1:
            return Loaded(True, None, "It is loaded more than once, with different contexts.")
        [context] = contexts
        return Loaded(True, context, None if context else "LM Studio does not say with which context it is loaded.")
    return Loaded()


async def read_loaded(client: httpx.AsyncClient, server: Server, model: str) -> Loaded | None:
    """How the server has the model in memory now, or None for a server that doesn't say. What was known before is gone: a model can
    be unloaded, or loaded again with another context."""
    if server.url in ollama_servers:
        found = loaded_in_ollama(await fetch_json(client, server, "GET", "/api/ps"), model)
    elif server.url in studio_servers:
        found = loaded_in_studio(await fetch_json(client, server, "GET", "/api/v1/models"), model)
    else:
        return None
    loaded_models[server.url, model] = found
    return found


async def is_loaded(client: httpx.AsyncClient, server: Server, model: str) -> bool:
    """Whether Ollama has the model in memory."""
    found = await read_loaded(client, server, model)
    return bool(found and found.there)


async def load_model(client: httpx.AsyncClient, server: Server, model: str, minutes: int) -> dict[str, Any]:
    """Loads the model, and keeps it in memory for this long after each use. Returns a trace entry."""
    started = monotonic()
    with connection_errors():
        response = await client.post(
            f"{server.url.removesuffix('/v1')}/api/generate", headers=server.headers,
            json={"model": model, "keep_alive": f"{minutes}m"},
            follow_redirects=False, timeout=request_timeout(CHAT_TIMEOUT_SECONDS),
        )
    if not response.is_success:
        raise response_error(response, server)
    return trace_entry("model_load", model=model, seconds=round(monotonic() - started, 1), keepLoadedMinutes=minutes)


@dataclass
class Turn:
    """What the model has sent so far in one request."""

    reply: str = ""
    tagged_thinking: str = ""
    calls: dict[int, dict[str, str]] = field(default_factory=dict)
    # Why the model stopped, the tokens and whether the reply came to its end (read_chunks).
    about: dict[str, Any] = field(default_factory=dict)
    # What the model said instead of an answer, when it refused.
    refusal: str = ""

    @property
    def unreadable(self) -> set[int]:
        """The positions of the calls that can't be run: without a name, or with arguments that are no JSON object."""
        def readable(call: dict[str, str]) -> bool:
            try:
                return bool(call["name"]) and isinstance(json.loads(call["arguments"] or "{}"), dict)
            except (ValueError, RecursionError):
                return False

        return {position for position, (_, call) in enumerate(sorted(self.calls.items())) if not readable(call)}

    @property
    def broken_off(self) -> str | None:
        """Why this reply is not complete, or None. Nothing of an incomplete one may run or be saved."""
        reason = self.about.get("finishReason")
        if self.refusal:
            return "refusal"
        if reason is not None:
            # Ollama says stop after tool calls too.
            return reason if reason not in GOOD_ENDS else "no_calls" if reason == "tool_calls" and not self.calls else None
        # Some servers leave the reason out: then the end and the reply itself must be whole.
        if not self.about.get("ended"):
            return "disconnected"
        return "unreadable" if self.unreadable else None

    @property
    def message(self) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": self.reply.strip()}
        if self.calls:
            message["tool_calls"] = [
                {"id": call["id"], "type": "function",
                 "function": {"name": call["name"], "arguments": call["arguments"] or "{}"}}
                for _, call in sorted(self.calls.items())
            ]
        return message


def request_body(
    model: str, level: str | None, messages: list[dict[str, Any]], tools: list[dict[str, Any]], limits: Limits, output: int | None,
) -> dict[str, Any]:
    """output: the most tokens to write, in the one field that the server takes. The context stays here: no server asks for it."""
    body: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
    if output:
        body[limits.field] = output
    if tools:
        body["tools"] = tools
    if level and EFFORTS[level]:
        body["reasoning_effort"] = EFFORTS[level]
    return body


def without_images(body: dict[str, Any]) -> dict[str, Any]:
    """The request for the session log: an image is only its size, as the document keeps the picture."""
    def short(message: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(message.get("content"), list):
            return message
        return {**message, "content": [
            {**part, "image_url": {"url": f"{part['image_url']['url'][:30]}… ({len(part['image_url']['url']):,} characters)"}}
            if part.get("type") == "image_url" else part for part in message["content"]
        ]}

    return {**body, "messages": [short(message) for message in body["messages"]]}


# A server that says this does not know the option, and did nothing else with the request.
NO_USAGE = re.compile(r"stream_options|include_usage", re.IGNORECASE)


@asynccontextmanager
async def opened(client: httpx.AsyncClient, server: Server, body: dict[str, Any], key: Any) -> AsyncIterator[httpx.Response]:
    """Sends a request that streams, and asks for the count of tokens at its end. A server that refuses that option gets the request
    once more without it, and is not asked again. Nothing else is sent twice."""
    if key not in meter.without_usage:
        body = {**body, "stream_options": {"include_usage": True}}
    while True:
        async with client.stream(
            "POST", f"{server.url}/chat/completions", headers=server.headers, json=body,
            follow_redirects=False, timeout=request_timeout(CHAT_TIMEOUT_SECONDS),
        ) as response:
            if response.is_success:
                yield response
                return
            await response.aread()
            if "stream_options" not in body or response.status_code not in (400, 422) or not NO_USAGE.search(response.text):
                raise response_error(response, server)
        meter.without_usage.add(key)
        body = {name: value for name, value in body.items() if name != "stream_options"}


async def stream_turn(
    client: httpx.AsyncClient, server: Server, model: str, level: str | None,
    messages: list[dict[str, Any]], tools: list[dict[str, Any]], limits: Limits, size: Size, planned: Budget,
    may_call: bool, turn: Turn, step: int,
) -> AsyncIterator[dict[str, Any]]:
    """Sends the messages, adds the reply to turn, and yields an event for each visible change."""
    body = request_body(model, level, messages, tools, limits, planned.output)
    if tools and not may_call:
        body["tool_choice"] = "none"
    url = f"{server.url}/chat/completions"
    yield {"trace": trace_entry(
        "model_request", step=step, model=model, url=url, thinkingLevel=level, messages=len(messages),
        budget=planned.trace(), body=without_images(body),
    )}
    started = monotonic()
    about = turn.about
    raw = ""
    with connection_errors():
        async with opened(client, server, body, (server, model)) as response:
            try:
                async for part in read_chunks(response, about):
                    thinking = part.get("reasoning") or part.get("reasoning_content")
                    if thinking and isinstance(thinking, str):
                        yield {"thinking": thinking}
                    for position, call in enumerate(part.get("tool_calls") or []):
                        function = call.get("function") or {}
                        if not turn.calls:
                            yield {"status": f"{model} is preparing a tool call…"}
                        saved = turn.calls.setdefault(
                            call.get("index", position), {"id": "", "name": "", "arguments": ""}
                        )
                        # Some servers leave out the id, which links a call to its result.
                        saved["id"] = call.get("id") or saved["id"] or f"call_{uuid4().hex[:12]}"
                        saved["name"] = function.get("name") or saved["name"]
                        arguments = function.get("arguments") or ""
                        saved["arguments"] += arguments if isinstance(arguments, str) else json.dumps(arguments)
                    raw += part.get("content") or ""
                    turn.refusal += part.get("refusal") or ""
                    thinking, text = split_thinking(raw)
                    if len(thinking) > len(turn.tagged_thinking):
                        yield {"thinking": thinking[len(turn.tagged_thinking):]}
                        turn.tagged_thinking = thinking
                    if len(text) > len(turn.reply):
                        yield {"text": text[len(turn.reply):]}
                        turn.reply = text
            except (KeyError, IndexError, TypeError, AttributeError, ValueError, RecursionError) as error:
                raise ModelError("The model sent an unexpected reply.") from error
    meter.add((server, model), size, about.get("usage"))
    yield {"trace": trace_entry(
        "model_response", step=step, seconds=round(monotonic() - started, 1), toolCalls=len(turn.calls), **about
    )}


def looks(call: dict[str, Any]) -> bool:
    """Whether a tool call is about the image of a picture."""
    name = call["function"]["name"]
    return name in LOOKING and (name != "read_document" or json.loads(call["function"]["arguments"] or "{}").get("picture") is not None)


async def run_tool(
    toolbox: Toolbox, call: dict[str, Any], result: dict[str, str], images: list[dict[str, str]], sees_images: bool,
    question: Question | None = None, problem: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Runs one tool call, passes on its events while it runs, and stores the answer for the model. problem: why it
    does not run, which the model gets instead.

    An image that the tool gives, such as a picture of a document, goes to images for a model that can see images.
    Other models get a note instead.
    """
    identifier, function = call["id"], call["function"]
    events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    # Nothing is looked up for a call that won't run.
    runs = not problem and not toolbox.refusal(function["name"], function["arguments"], question)
    title, details = toolbox.describe(function["name"], function["arguments"]) if runs else (function["name"] or "Tool", "")
    yield {"tool": {
        "id": identifier, "name": function["name"], "title": title, "details": details,
        "arguments": function["arguments"],
    }}

    async def work() -> tuple[str, str, bool, str | None]:
        try:
            if problem:
                return json.dumps({"error": problem}), problem, False, None
            with listening(lambda entry: events.put_nowait({"trace": entry})):
                return await toolbox.run(function["name"], function["arguments"], events.put_nowait, question, identifier)
        finally:
            events.put_nowait(None)

    task = asyncio.create_task(work())
    try:
        while (event := await events.get()) is not None:
            yield event
        content, summary, succeeded, image = await task
    finally:
        task.cancel()
    shown = False
    if image:
        answer = json.loads(content)
        shown = sees_images
        if sees_images:
            answer["note"] = turns.IMAGE_FOLLOWS
            images.append({"url": image, "label": details or summary})
        else:
            answer["note"] = "This model can't see images, so only the caption and the size are given."
        content = json.dumps(answer, ensure_ascii=False)
    result.update(role="tool", tool_call_id=identifier, content=content)
    # shown: the model got an image, which the chat shows too.
    yield {"tool_result": {"id": identifier, "summary": summary, "ok": succeeded, "content": content,
                           **({"shown": True} if shown else {})}}


@dataclass(frozen=True)
class Answerer:
    """Who answers one question: the agent with its model, and what it may do. Made once, when the user asks: a change
    of the settings is for the next question."""
    agent: Agent
    # The name of the model, as models.yaml and the window know it.
    name: str
    server: Server
    model: str
    level: str | None
    allowed: Permissions
    minutes: int
    steps: int
    # What the agent asks for and doesn't get, for the user.
    problems: tuple[str, ...] = ()
    # As the files say, and how the model is loaded when the question is asked.
    limits: Limits = Limits()

    @property
    def endpoint(self) -> Endpoint:
        return endpoint_of(self.server, self.model)


def find_answerer(toolbox: Toolbox, agent_id: Any, chat_model: str, mode: str = CHAT) -> Answerer:
    """The agent (or the one with this ID), with the model of the chat or its own. A model that is gone is an error: another one is
    never taken in its place."""
    agent = agent_id if isinstance(agent_id, Agent) else agents.read().find(agent_id)
    document = read_document()[1]
    own = agent.model != CHAT_MODEL
    name = agent.model if own else chat_model
    found = resolve(parse_document(document)[0], name)
    if not found:
        raise ModelError(f"{agent.title} uses the model {name}, which is no longer available. Type /agents to choose another for it." if own
                         else f"{name} is no longer available. Type /model to choose another." if name
                         else "Choose a chat model first: type /model.")
    server, model = found
    abilities = known_abilities.get((server.url, model))
    level, problems = saved_levels(document).get(name), ()
    if agent.thinking:
        options = (abilities["thinking"] or {}).get("options", ()) if abilities else None
        if options is None or agent.thinking in options:
            level = agent.thinking
        else:
            problems = (f"{name} has no thinking level {agent.thinking}"
                        + (f": it has {', '.join(options)}." if options else ", as it can't think."),)
    allowed = toolbox.permissions(agent.grant, mode, not abilities or "tools" in abilities["modes"])
    return Answerer(agent, name, server, model, level, allowed, keep_loaded_minutes(document),
                    min(tool_steps(document), agent.max_steps or MOST_TOOL_STEPS), problems, limits_of(document, server, model, name))


def can_call_tools(agent: Agent, chat_model: str | None) -> bool:
    """Whether the model of an agent can use tools, as far as its server says."""
    found = resolve(parse_document(read_document()[1])[0], agent.model if agent.model != CHAT_MODEL else chat_model or "")
    abilities = known_abilities.get((found[0].url, found[1])) if found else None
    return not abilities or "tools" in abilities["modes"]


def describe_agent(toolbox: Toolbox, agent: Agent, chat_model: str | None) -> dict[str, Any]:
    """An agent for the panel: its settings, what is built in, and what it can do now."""
    built_in, granted = agents.base_of(agent), agent.grant.tools(TOOLS)

    def settings(of: Agent) -> dict[str, Any]:
        return {
            "title": of.title, "about": of.about, "instructions": of.instructions, "model": of.model, "thinking": of.thinking, "max_steps": of.max_steps, "max_tokens": of.max_tokens,
            "tool_groups": list(of.grant.groups), "tools": list(of.grant.include), "exclude_tools": list(of.grant.exclude),
            "grants": sorted(of.grant.grants), "operations": None if of.grant.operations is None else sorted(of.grant.operations),
            "may_ask": list(of.grant.agents),
        }

    try:
        answerer = find_answerer(toolbox, agent, chat_model or "")
        problems, now = list(answerer.problems), {"model": answerer.name, "thinking": answerer.level, "max_steps": answerer.steps,
                                                "max_tokens": min(filter(None, (agent.max_tokens, answerer.limits.output)), default=None)}
        allowed, endpoint = answerer.allowed, answerer.endpoint
    except ModelError as error:
        endpoint = None
        problems, allowed = [str(error)], toolbox.permissions(agent.grant)
        now = {"model": None, "thinking": None, "max_steps": None, "max_tokens": None}
    return {
        "id": agent.id, "title": agent.title, "about": agent.about, "based_on": agent.based_on,
        "settings": settings(agent), "built_in": settings(built_in),
        "changed": sorted(agent.changed), "problems": problems, "now": now,
        # Where its questions go, and why it can't ask the agents that it may ask.
        "server": {"name": endpoint.name, "local": endpoint.local} if endpoint else None,
        "cannot_ask": allowed.excluded.get(ASK_AGENT) if agent.grant.agents else None,
        "tools": [{"name": tool.name, "title": tool.title, "granted": tool.name in granted, "reason": allowed.excluded.get(tool.name),
                   "withheld": sorted(allowed.withheld.get(tool.name, ()))} for tool in TOOLS.values() if tool.name != ASK_AGENT],
    }


def agents_overview(toolbox: Toolbox, chat_model: str | None) -> dict[str, Any]:
    known, _, revision = agents.read_all()
    return {
        "file": str(paths.agents_file()), "default": known.default, "revision": revision,
        "agents": [describe_agent(toolbox, agent, chat_model) for agent in known.agents.values()],
        "most_instructions": agents.MOST_INSTRUCTIONS, "most_title": agents.MOST_TITLE, "most_about": agents.MOST_ABOUT, "most_steps": agents.MOST_STEPS, "thinking": list(EFFORTS),
        "groups": [{"id": name, "title": group.title, "tools": list(group.tools)} for name, group in GROUPS.items() if ASK_AGENT not in group.tools],
        "grants": [{"id": name, "title": about, "tools": [tool.name for tool in TOOLS.values() if name in tool.grants.values()]}
                   for name, about in GRANTS.items()],
        "operations": [{"id": name, "title": operation.title, "tools": ["prepare_analysis_job"]} for name, operation in analysis_operations.OPERATIONS.items()],
    }


def check_model(settings: Any) -> None:
    model = settings.get("model") if isinstance(settings, dict) else None
    if isinstance(model, str) and model.strip() != CHAT_MODEL and not resolve(parse_document(read_document()[1])[0], model.strip()):
        raise ModelError(f"There is no model {model[:80]}. Choose one of /model, or the one that the chat uses.")


def add_agent(toolbox: Toolbox, settings: Any, revision: Any, chat_model: str | None, write: bool) -> dict[str, Any]:
    """Checks a new agent of the user and its model, and saves it if write. Gives the agent as it is then."""
    check_model(settings)
    return describe_agent(toolbox, agents.add(settings, revision, write), chat_model)


def change_agent(toolbox: Toolbox, wanted: Any, settings: Any, revision: Any, chat_model: str | None, write: bool) -> dict[str, Any]:
    """Checks the settings of an agent and its model, and saves them if write. Gives the agent as it is then."""
    check_model(settings)
    return describe_agent(toolbox, agents.change(wanted, settings, revision, write), chat_model)


def destination(toolbox: Toolbox, agent_id: Any, chat_model: str, earlier: Any) -> dict[str, Any]:
    """Where the next question goes, and how many earlier ones would go there for the first time. The window asks the
    user before it sends those. earlier: the destination of each turn, or null for one from before they were kept."""
    answerer = find_answerer(toolbox, agent_id, chat_model)
    endpoint = answerer.endpoint
    if not isinstance(earlier, list):
        raise ModelError("The conversation is not valid.")
    return {
        "agent": answerer.agent.id, "model": answerer.name, "destination": endpoint.key, "server": endpoint.name, "local": endpoint.local,
        "elsewhere": 0 if endpoint.local else sum(each != endpoint.key for each in earlier),
    }


async def prepare(client: httpx.AsyncClient, toolbox: Toolbox, name: str, agent: Any = None) -> AsyncIterator[dict[str, Any]]:
    """Makes the first answer faster: loads the model, and lets it read the system prompt and the tools.

    Only for Ollama. Other servers manage their memory themselves, and may charge for each request.
    """
    answerer = find_answerer(toolbox, agent, name)
    server, model, level, minutes = answerer.server, answerer.model, answerer.level, answerer.minutes
    tools = toolbox.definitions(answerer.allowed)
    prompt = system_prompt(answerer.agent, answerer.allowed, toolbox)
    yield {"trace": trace_entry("system", prompt=prompt, tools=tools)}
    if runs_in_ollama(server, model):
        asked = questions_asked
        endpoint = endpoint_of(server, model)
        async with slots.chat(endpoint):
            loaded = await load_model(client, server, model, minutes)
        yield {"trace": loaded}
        for message in WARM_UP_MESSAGES:
            if questions_asked != asked:
                break  # The question warms up the model too, and should not have to wait.
            messages = [{"role": "system", "content": prompt}, {"role": "user", "content": message}]
            body = {**request_body(model, level, messages, tools, answerer.limits, 1), "stream": False}
            started = monotonic()
            with connection_errors():
                async with slots.chat(endpoint):
                    response = await client.post(
                        f"{server.url}/chat/completions", headers=server.headers, json=body,
                        follow_redirects=False, timeout=request_timeout(CHAT_TIMEOUT_SECONDS),
                    )
            if not response.is_success:
                raise response_error(response, server)
            yield {"trace": trace_entry(
                "warm_up", model=model, message=message, seconds=round(monotonic() - started, 1)
            )}
    yield {"ready": True}


async def chat(
    client: httpx.AsyncClient, toolbox: Toolbox, name: str, messages: Any, screen: Any = None,
    session: str | None = None, request_id: str | None = None, agent: Any = None, earlier: Any = None, forward: bool = False,
    asked_by: Agent | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yields events while the model thinks, writes and uses tools. Trace events are for the session log.

    screen is what the user has open left of the chat (screen_context.py), such as {"v": 1, "view": "library",
    "mode": "document", "status": "ready", "document": "3f0c1a2b_v1"}. session and request_id come from the app: the
    open session, and this question. agent is the ID of who answers. earlier is the turns that the app keeps (turns.py),
    and messages has the new question; forward: the user lets turns of another server go to this one.

    The last event has the new messages, a status and the turn: a complete one belongs in earlier of the next question,
    an incomplete one doesn't.

    asked_by: the agent that asks, when it is not the user (tools.ask_agent). It gets the answer, and the chat shows
    only what it makes.
    """
    global questions_asked
    conversation = check_messages(messages)
    known = turns.checked(earlier)
    answerer = find_answerer(toolbox, agent, name, HELPER if asked_by else CHAT)
    chat_model = name
    name, server, model, level = answerer.name, answerer.server, answerer.model, answerer.level
    allowed, minutes, most_steps = answerer.allowed, answerer.minutes, min(answerer.steps, MOST_HELP_STEPS if asked_by else MOST_TOOL_STEPS)
    tools = toolbox.definitions(allowed)
    questions_asked += 1
    question = Question(name, session, request_id or str(uuid4()), permissions=allowed,
                        agent={"id": answerer.agent.id, "title": answerer.agent.title},
                        # An agent without a model of its own uses the one of the chat, also when one that has its own asks.
                        ask=lambda other, text: chat(client, toolbox, chat_model, [{"role": "user", "content": text}], session=session,
                                                     agent=other, asked_by=answerer.agent))
    if not tools:
        # The session may have used tools before, with another model.
        conversation = [
            {"role": message["role"], "content": message["content"]} for message in conversation
            if message["role"] != "tool" and (message["content"] or not message.get("tool_calls"))
        ]
    can_see = sees_images(server, model)
    question.sees = bool(can_see)
    # The messages with images, and the text that replaces each in the conversation that the app keeps.
    shown: dict[int, str] = {}
    # Resolved once: every step of this answer has the same screen, and later navigation is for the next question.
    with asking(allowed):
        screen_now = await asyncio.to_thread(screen_context.resolve, toolbox, screen)
    question.subject = screen_now.subject
    endpoint = answerer.endpoint
    past = await asyncio.to_thread(turns.build, known, toolbox, allowed, answerer.agent.id, endpoint.key, endpoint.local, forward is True,
                                   MAX_CHARACTERS - len(json.dumps(conversation)))
    # The earlier questions, each with its steps: the oldest go first when they don't fit in the context.
    older = [(len(messages), size_of(messages)) for messages in past.parts]
    conversation = [*past.messages, *conversation]
    asked_text = conversation[-1]["content"]
    prompt = "\n".join(filter(None, (system_prompt(answerer.agent, allowed, toolbox, asked_by), past.note, screen_now.note)))
    history: list[dict[str, Any]] = [{"role": "system", "content": prompt}, *conversation]
    start = len(history)
    yield {"trace": trace_entry("screen", **screen_now.trace())}

    if runs_in_ollama(server, model) and not await is_loaded(client, server, model):
        yield {"status": f"Loading {name} into memory…"}
        async with slots.chat(endpoint):
            loaded = await load_model(client, server, model, minutes)
        await read_loaded(client, server, model)
        yield {"trace": loaded}
        yield {"status": f"Waiting for {name}…"}

    def new_messages() -> list[dict[str, Any]]:
        return [{"role": "user", "content": shown[id(message)]} if id(message) in shown else message for message in history[start:]]

    # What the tools of this answer report of tables and documents.
    touched: list[dict[str, Any]] = []

    def last_event(status: str, **more: Any) -> dict[str, Any]:
        return {"messages": new_messages(), "status": status, **more, "turn": {
            "agent": answerer.agent.id, "model": name, "destination": endpoint.key, "status": status, "question": asked_text,
            "answer": history[-1]["content"], "references": turns.references_of(touched),
        }}

    limits, meter_key = answerer.limits, (server, model)

    def planned() -> tuple[Size, Budget]:
        """The next request against the limits, after leaving out as many of the oldest questions as needed."""
        nonlocal start
        size = size_of(history, tools)
        while True:
            found = budget(limits, size, meter.correction(meter_key), (answerer.agent.max_tokens,))
            if not older or found.state not in ("tight", "too_large"):
                return size, found
            count, part = older.pop(0)
            del history[1:1 + count]
            start -= count
            size = Size(size.text - part.text, size.images - part.images)

    stopped, broken_off, ran = False, None, False
    for step in range(1, most_steps + 1):
        turn = Turn()
        # LM Studio loads a model with its first request, so its context can be known only then.
        if step == 1 or not limits.loaded:
            limits = limits.with_loaded(loaded_models.get((server.url, model)) if server.url in ollama_servers
                                        else await read_loaded(client, server, model))
        before = len(older)
        size, plan = planned()
        if len(older) < before:
            yield {"trace": trace_entry("history", left_out=before - len(older), kept=len(older))}
        if not plan.possible:
            if step == 1:
                raise ModelError(plan.problem("Your question, with the instructions and tools of the agent,", name)
                                 + " Use an agent with fewer tools, or a model with a longer context.")
            broken_off = "context"
            break
        if slots.counts(endpoint.key)[1]:
            yield {"status": f"{name} is also answering in another session. Waiting for its turn…"}
        elif slots.chat_must_wait(endpoint):
            yield {"status": f"A job is using {name}. Your question is next…"}
        async with slots.chat(endpoint):
            async for event in stream_turn(client, server, model, level, history, tools, limits, size, plan, step < most_steps, turn, step):
                yield event
        # Before any of its calls runs: what came may be only a part.
        if broken_off := turn.broken_off:
            break
        if step == most_steps and turn.calls:
            # The last request asks for no tools, but some models (in Ollama) call one anyway: it is not run, and
            # the user hears that the answer stopped, instead of an empty "Done.".
            turn.calls.clear()
            stopped = True
        history.append(turn.message)
        if not turn.calls:
            break
        images: list[dict[str, str]] = []
        # All calls are looked at before the first one runs.
        unreadable = turn.unreadable
        if can_see is None and not unreadable and any(looks(call) for call in turn.message["tool_calls"]):
            yield {"status": f"Checking whether {name} sees images…"}
            can_see = question.sees = await test_sight(client, server, model, limits)
            yield {"trace": trace_entry("sight", model=name, sees=can_see)}
        if not unreadable:
            question.asked_for([call["function"]["name"] for call in turn.message["tool_calls"]])
        for position, call in enumerate(turn.message["tool_calls"]):
            result: dict[str, str] = {}
            reported = []
            # One call that can't be read keeps the others of the step from running: they may belong together.
            problem = None if not unreadable else "The arguments must be a JSON object." if position in unreadable else \
                "This call did not run, because another call of this step can't be read. Send all of them again."
            async for event in run_tool(toolbox, call, result, images, bool(can_see), question, problem):
                if event.get("trace", {}).get("type") == "asset":
                    reported.append(event["trace"])
                if event.get("tool_result", {}).get("ok"):
                    ran = True
                    touched += reported
                yield event
            history.append(result)
        if images:
            # Images can't be in a tool result, so they follow the results as one message. Only this answer
            # sends them: the conversation that the app keeps has a line of text in their place.
            message = {"role": "user", "content": [
                part for image in images
                for part in ({"type": "text", "text": f"The image of {image['label']}:"},
                             {"type": "image_url", "image_url": {"url": image["url"]}})
            ]}
            history.append(message)
            shown[id(message)] = "The app showed " + "; ".join(image["label"] for image in images) + \
                ". Use the tool again to see it again."

    if broken_off:
        # Nothing is saved, and the app doesn't send this answer with the next question.
        text = "" if turn.reply.strip() else turn.refusal.strip()
        note = incomplete_note(broken_off, len(turn.calls), bool(question.edits or question.refused), ran)
        content = "\n\n".join(filter(None, (turn.reply.strip() or text, note)))
        history.append({"role": "assistant", "content": content})
        yield {"text": f"\n\n{note}" if turn.reply.strip() else content}
        yield {"trace": trace_entry("incomplete", reason=broken_off, calls=len(turn.calls))}
        if question.edits or question.refused:
            yield {"trace": trace_entry("metadata", saved=0, not_saved=len(question.edits) + question.refused)}
        yield last_event("incomplete", reason=broken_off)
        return
    if stopped:
        note = f"I stopped after {most_steps} steps with tools, before I was done." if asked_by else stopped_note(most_steps)
        history[-1]["content"] = f"{history[-1]['content']}\n\n{note}".strip()
        yield {"text": f"\n\n{note}" if history[-1]["content"] != note else note}
        yield {"trace": trace_entry("stopped", steps=most_steps)}
        yield {"stopped": {"steps": most_steps}}
    elif not history[-1]["content"]:
        if len(history) == start + 1:
            raise ModelError("The model sent an empty reply.")
        history[-1]["content"] = "Done."
        yield {"text": "Done."}
    if question.edits or question.refused:
        # Now it is known whether the answer prepared a job (tools.Question).
        done = [] if stopped or question.background else await asyncio.to_thread(save_edits, toolbox, question.edits)
        failed = [f"{each['document']}: {each['error']}" for each in done if "error" in each]
        yield {"trace": trace_entry("metadata", saved=len(done) - len(failed), not_saved=len(question.edits) - len(done) + len(failed) + question.refused)}
        if stopped or question.background or failed:
            if stopped:
                note = "The changes of titles and metadata were not saved because the answer stopped."
            elif question.background:
                note = "The changes of titles and metadata were not saved, because this answer also asked for a job. Ask for them again to save them."
            else:
                note = f"Some changes of titles and metadata could not be saved. {'; '.join(failed)}"
            history[-1]["content"] += f"\n\n{note}"
            yield {"text": f"\n\n{note}"}
        if len(done) > len(failed):
            yield {"library": {"changed": len(done) - len(failed)}}
    yield last_event("complete")


async def json_lines(events: AsyncIterator[dict[str, Any]]) -> AsyncIterator[str]:
    """The events as JSON lines. Errors are a line too, because the reply may have started."""
    try:
        async for event in events:
            yield json.dumps(event) + "\n"
    except AppError as error:
        yield json.dumps({"error": str(error)}) + "\n"
