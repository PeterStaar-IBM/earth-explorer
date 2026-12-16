"""Chat models behind OpenAI-compatible APIs.

Servers come from models.yaml, plus Ollama and LM Studio when they run on this computer.
"""

import asyncio
import json
import os
import re
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from io import StringIO
from pathlib import Path
from typing import Any

import httpx
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

MODELS_FILE = Path(__file__).resolve().parents[1] / "models.yaml"
LOCAL_SERVERS = (
    ("Ollama", "EARTH_EXPLORER_OLLAMA_URL", "http://127.0.0.1:11434/v1"),
    ("LM Studio", "EARTH_EXPLORER_LM_STUDIO_URL", "http://127.0.0.1:1234/v1"),
)
FIELDS = ("name", "url", "model", "api_key")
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
MAX_MESSAGES = 40
MAX_CHARACTERS = 50_000
MAX_PLACE_LENGTH = 200

SYSTEM_PROMPT = (
    "You are the guide in Earth Explorer, a desktop app with a 3D globe. "
    "Reply briefly, in plain text without Markdown. "
    "When the user wants to see or go to a place, or when one place answers the question, "
    "call fly_to with its name. Use a name that OpenStreetMap search understands, and add the "
    "country if the name is ambiguous. The globe shows one place at a time."
)
FLY_TO = {
    "type": "function",
    "function": {
        "name": "fly_to",
        "description": "Move the globe to a place and highlight it.",
        "parameters": {
            "type": "object",
            "properties": {"place": {"type": "string", "description": "For example: Lyon, France"}},
            "required": ["place"],
        },
    },
}


class ModelError(Exception):
    """A problem to show to the user."""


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
    return Path(os.getenv("EARTH_EXPLORER_MODELS_FILE") or MODELS_FILE)


def parse_server(entry: Any, where: str) -> Server:
    if not isinstance(entry, dict):
        raise ModelError(f"{where} needs a name and a URL.")
    unknown = [str(key) for key in entry if key not in FIELDS]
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
    try:
        url = httpx.URL(entry["url"].strip().rstrip("/"))
    except httpx.InvalidURL:
        url = httpx.URL("")
    if url.scheme not in ("http", "https") or not url.host or url.userinfo:
        raise ModelError(f"{where} needs a URL such as http://localhost:11434/v1.")

    key = (entry.get("api_key") or "").strip() or None
    variable = re.fullmatch(r"\$\{(\w+)\}", key) if key else None
    if variable:
        key = os.getenv(variable[1])
    if key and not (key.isascii() and key.isprintable()):
        raise ModelError(f"{where} has an API key with unsupported characters.")
    model = entry.get("model")
    return Server(name, str(url), model.strip() if model else None, key, variable[1] if variable else None)


def read_document() -> tuple[str, dict[str, Any]]:
    """Returns the file's text and its parsed content, which remembers comments."""
    path = models_file()
    try:
        text = path.read_text(encoding="utf-8")
        document = YAML().load(text)
    except FileNotFoundError:
        return "", {}
    except (OSError, UnicodeDecodeError) as error:
        raise ModelError(f"Could not read {path.name}.") from error
    except YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = f" near line {mark.line + 1}" if mark else ""
        raise ModelError(f"{path.name} is not valid YAML{line}.") from error
    if document is None:
        return text, {}
    if not isinstance(document, dict) or not isinstance(document.get("models") or [], list):
        raise ModelError(f"{path.name} needs a list called models.")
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


def write_document(text: str, document: dict[str, Any]) -> None:
    yaml = YAML()
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 4096
    output = StringIO()
    yaml.dump(document, output)
    content = output.getvalue()
    if text.strip() and not isinstance(document, CommentedMap):
        # The file only had comments, which the parsed document doesn't include.
        content = f"{text.rstrip()}\n\n{content}"

    # Replace the file in one step. Temporary files are private, which suits API keys.
    path = models_file().resolve()
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=".models-", delete=False
        ) as file:
            temporary = file.name
            file.write(content)
        os.replace(temporary, path)
    except OSError as error:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
        raise ModelError(f"Could not save {path.name}.") from error


def saved_levels(document: dict[str, Any]) -> dict[str, str]:
    levels = document.get("thinking") or {}
    if not isinstance(levels, dict) or any(
        not isinstance(level, str) or level not in EFFORTS for level in levels.values()
    ):
        raise ModelError(f"thinking needs a level for each model: {', '.join(EFFORTS)}.")
    return levels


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
    if not isinstance(values, dict) or any(key not in FIELDS for key in values):
        raise ModelError("These server settings are not valid.")
    values = {key: value.strip() if isinstance(value, str) else value for key, value in values.items()}
    parse_server({key: value for key, value in values.items() if value or key in ("name", "url")}, "The server")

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
    if original and belongs_to(default, original):
        set_default(document, values["name"] + default[len(original):])
    if original:
        levels = saved_levels(document)
        for name in [name for name in levels if belongs_to(name, original)]:
            levels[values["name"] + name[len(original):]] = levels.pop(name)
    servers, default = parse_document(document)
    if default and not resolve(servers, default):
        set_default(document, None)
    write_document(text, document)


def remove_server(name: Any) -> None:
    text, document = read_document()
    parse_document(document)
    document["models"].remove(find_entry(document, name))
    levels = saved_levels(document)
    for model in [model for model in levels if belongs_to(model, name)]:
        del levels[model]
    if not levels:
        document.pop("thinking", None)
    servers, default = parse_document(document)
    if default and not resolve(servers, default):
        set_default(document, None)
    write_document(text, document)


def use_model(name: str | None) -> None:
    """Remembers the model in use, so that it is used again after a restart."""
    text, document = read_document()
    servers, default = parse_document(document)
    if name and not resolve(servers, name):
        raise ModelError(f"{name} is no longer available.")
    if name != default:
        set_default(document, name)
        write_document(text, document)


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
    write_document(text, document)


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
    client: httpx.AsyncClient, server: Server, levels: dict[str, str]
) -> dict[str, Any] | None:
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
        thinking = about["thinking"]
        models.append({
            "name": name, "id": model, "ready": ready and about["chat"], "chat": about["chat"],
            "known": known is not None, "modes": [MODES[mode] for mode in about["modes"]],
            "thinking": {**thinking, "level": levels.get(name)} if thinking else None,
        })
    return {
        "name": server.name, "url": server.url, "model": server.model, "key": server.key_label,
        "key_variable": server.key_variable, "detected": server.detected,
        "status": status, "ready": ready, "models": models,
    }


async def list_models(client: httpx.AsyncClient) -> dict[str, Any]:
    document = read_document()[1]
    servers, default = parse_document(document)
    levels = saved_levels(document)
    described = await asyncio.gather(*(describe(client, server, levels) for server in servers))
    return {
        "file": str(models_file()),
        "active": default,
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


def check_messages(messages: Any) -> list[dict[str, str]]:
    valid = isinstance(messages, list) and 1 <= len(messages) <= MAX_MESSAGES and all(
        isinstance(message, dict)
        and message.get("role") in ("user", "assistant")
        and isinstance(message.get("content"), str)
        for message in messages
    )
    if not valid or sum(len(message["content"]) for message in messages) > MAX_CHARACTERS:
        raise ModelError("The conversation is too long or not valid.")
    return [{"role": message["role"], "content": message["content"]} for message in messages]


def requested_place(calls: list[dict[str, str]]) -> str | None:
    for call in calls:
        try:
            place = json.loads(call["arguments"])["place"]
        except (KeyError, TypeError, ValueError):
            continue
        if call["name"] == "fly_to" and isinstance(place, str) and 1 <= len(place.strip()) <= MAX_PLACE_LENGTH:
            return place.strip()
    return None


def visible_text(text: str) -> str:
    """Leaves out reasoning that some servers put at the start of the reply."""
    text = text.lstrip()
    if text.startswith("<think>"):
        _, _, text = text.partition("</think>")
        return text.lstrip()
    return "" if "<think>".startswith(text) else text


async def read_chunks(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """Yields the message parts from a streamed reply, or from a server that doesn't stream."""
    if "text/event-stream" not in response.headers.get("content-type", ""):
        await response.aread()
        yield response.json()["choices"][0]["message"]
        return
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        chunk = json.loads(data)
        if chunk.get("error"):
            error = chunk["error"]
            detail = error.get("message") if isinstance(error, dict) else error
            raise ModelError(f"The server stopped with an error: {str(detail)[:300]}")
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
            abilities[item["key"]] = {"chat": item.get("type") != "embedding", "modes": modes, "thinking": thinking}
    elif isinstance(ollama, dict) and "version" in ollama:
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
            abilities[model] = {"chat": "completion" in item["capabilities"], "modes": modes, "thinking": thinking}
    return abilities


# What the servers last said about their models, by (url, model).
known_abilities: dict[tuple[str, str], dict[str, Any]] = {}


@dataclass
class Turn:
    """What the model has sent so far in one request."""

    reply: str = ""
    thinking: bool = False
    calls: dict[int, dict[str, str]] = field(default_factory=dict)

    @property
    def place(self) -> str | None:
        return requested_place([self.calls[index] for index in sorted(self.calls)])


async def stream_turn(
    client: httpx.AsyncClient, server: Server, model: str, level: str | None,
    messages: list[dict[str, Any]], turn: Turn,
) -> AsyncIterator[dict[str, Any]]:
    """Sends the messages, adds the reply to turn, and yields an event for each visible change."""
    body: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
    abilities = known_abilities.get((server.url, model))
    if not abilities or "tools" in abilities["modes"]:
        body["tools"] = [FLY_TO]
    if level and EFFORTS[level]:
        body["reasoning_effort"] = EFFORTS[level]
    raw = ""
    with connection_errors():
        async with client.stream(
            "POST", f"{server.url}/chat/completions", headers=server.headers, json=body,
            follow_redirects=False, timeout=request_timeout(CHAT_TIMEOUT_SECONDS),
        ) as response:
            if not response.is_success:
                await response.aread()
                raise response_error(response, server)
            try:
                async for part in read_chunks(response):
                    if not turn.thinking and (part.get("reasoning") or part.get("reasoning_content")):
                        turn.thinking = True
                        yield {"thinking": True}
                    for position, call in enumerate(part.get("tool_calls") or []):
                        function = call.get("function") or {}
                        saved = turn.calls.setdefault(call.get("index", position), {"name": "", "arguments": ""})
                        saved["name"] = function.get("name") or saved["name"]
                        arguments = function.get("arguments") or ""
                        saved["arguments"] += arguments if isinstance(arguments, str) else json.dumps(arguments)
                    raw += part.get("content") or ""
                    text = visible_text(raw)
                    if len(text) > len(turn.reply):
                        yield {"text": text[len(turn.reply):]}
                        turn.reply = text
            except (KeyError, IndexError, TypeError, AttributeError, ValueError, RecursionError) as error:
                raise ModelError("The model sent an unexpected reply.") from error


async def chat(client: httpx.AsyncClient, name: str, messages: Any) -> AsyncIterator[dict[str, Any]]:
    """Yields {"thinking": True}, {"place": ...} and {"text": ...} events, then {"reply": ...}."""
    conversation = check_messages(messages)
    document = read_document()[1]
    found = resolve(parse_document(document)[0], name)
    level = saved_levels(document).get(name)
    if not found:
        raise ModelError(f"{name} is no longer available. Type /model to choose another.")
    server, model = found
    history: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}, *conversation]

    turn = Turn()
    async for event in stream_turn(client, server, model, level, history, turn):
        yield event
    place = turn.place
    if place:
        yield {"place": place}
    if place and not turn.reply.strip():
        # Models stop after calling a tool. Report the result, so that they also answer.
        call = {
            "id": "fly_to_1", "type": "function",
            "function": {"name": "fly_to", "arguments": json.dumps({"place": place})},
        }
        history += [
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "fly_to_1",
             "content": f"The globe is moving to {place}. Now answer the user, without calling fly_to again."},
        ]
        turn = Turn(thinking=turn.thinking)
        async for event in stream_turn(client, server, model, level, history, turn):
            yield event
    if not turn.reply.strip() and not place:
        raise ModelError("The model sent an empty reply.")
    yield {"reply": turn.reply.strip()}


async def chat_lines(client: httpx.AsyncClient, name: str, messages: Any) -> AsyncIterator[str]:
    """The chat as JSON lines. Errors are a line too, because the reply may have started."""
    try:
        async for event in chat(client, name, messages):
            yield json.dumps(event) + "\n"
    except ModelError as error:
        yield json.dumps({"error": str(error)}) + "\n"
