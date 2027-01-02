"""The tools that a chat model can use, with the choices saved in services.yaml."""

import asyncio
import hashlib
import html
import json
import re
import secrets
import shutil
import tempfile
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any

import httpx

from earth_explorer import analysis_operations, document_metadata, navigation, pdf_models, permissions, services
from earth_explorer.assets import AssetStore, age_of, age_text, reference, search_key
from earth_explorer.charts import AGGREGATES, make_chart, selected_rows
from earth_explorer.charts import KINDS as CHART_KINDS
from earth_explorer.collection_store import FULL_ID, checked_description, checked_topics
from earth_explorer.contents import PAGE_HEADINGS
from earth_explorer.contents import lines as contents_lines
from earth_explorer.document_index import Element, Unreadable
from earth_explorer.documents import (
    MAX_OUTLINE, MAX_PDF_BYTES, MAX_TABLE_PREVIEW_ROWS, PART_CHARACTERS, PDF_TYPE, DocumentError, Library, convert_page, download_name,
    fetch_page, passages,
)
from earth_explorer.editing import KINDS, checked_columns, checked_rows, edited
from earth_explorer.geocoding import Geocoder, result_for
from earth_explorer.jobs import STATES as JOB_STATES
from earth_explorer.jobs import last_name
from earth_explorer.permissions import (
    ASK_AGENT, CHAT, EFFECTS, EVERYTHING, EXPLORE, HELPER, EXPORT_TABLES, GRANTS, GROUPS, SAVE_TABLES, Grant, Permissions, Text, When, asking, groups_of,
    rendered, told,
)
from earth_explorer.settings import AppError
from earth_explorer.tables import TableError, distance_km, run_query, with_tag_columns, write_table
from earth_explorer.trace import fetch, report, trace_entry
from earth_explorer.workers import ConversionFailed, WorkerStopped

MAX_FEATURES = 100_000
MAX_WIKIDATA_ITEMS = 2_000
MAX_AREAS = 40
# Datasets stay in memory until together they have more items than this.
MAX_SAVED_ITEMS = 300_000
MAX_SAVED = 50
MAX_EXAMPLES = 25
# How long the results of a search are used again instead of searching.
FRESH_FOR = timedelta(days=1)
LICENSES = {
    "OpenStreetMap": "© OpenStreetMap contributors, ODbL 1.0 (openstreetmap.org/copyright)",
    "Wikidata": "Wikidata, CC0 1.0",
}
MAX_TEXT_LENGTH = 200
MAX_RADIUS_KM = 500
# Half of the way around the Earth.
MAX_CIRCLE_KM = 20_000
MAX_NEW_COLUMNS = 50
MAX_NEW_ROWS = 1_000
MAX_SQL_LENGTH = 10_000
# How many rows of a result the model can read.
MAX_PREVIEW_ROWS = 50
MAX_LISTED_ASSETS = 40
MAX_LISTED_COLUMNS = 40
SEARCH_TIMEOUT_SECONDS = 200.0
OVERPASS_TIMEOUT_SECONDS = 180
# Public servers are often busy for a moment. Wait longer after each attempt.
RETRY_DELAYS = (5, 15, 30)
MAX_RETRY_DELAY = 60
# Tools that change something without a button: when the answer ends (Question.edits). An answer that prepares a job
# changes nothing with them, whichever of the two came first.
DIRECT_CHANGES = ("edit_document_metadata",)
# One answer asks other agents at most this often, each time with a question of so many characters.
MOST_ASKED = 10
MOST_QUESTION = 4_000
# What the agent that asks gets of an answer.
MOST_ANSWER = 20_000
# Tools that make a job, which waits for Start.
PREPARES = ("prepare_analysis_job", "prepare_agent_task")

Notify = Callable[[dict[str, Any]], None]
Outcome = tuple[dict[str, Any], str]


class ToolError(AppError):
    """A problem that the model should know about, so that it can try something else."""


@dataclass
class Question:
    """One question in the chat, as the app knows it: never from the arguments of a model."""
    model: str
    session: str | None
    # Made by the app for this question, so that sending it again makes nothing twice.
    request_id: str
    # The answer prepares a job, so it changes nothing by itself: the user decides with Start.
    background: bool = False
    # What the app found on screen when the question was asked (screen_context.py): a collection_id or a document.
    subject: Mapping[str, Any] = field(default_factory=dict)
    # Rehearsed changes and their metadata revisions. Only a completed answer without a job can save them.
    edits: list[dict[str, Any]] = field(default_factory=list)
    # Changes that were refused because of the job. The model may still say that it made them.
    refused: int = 0
    # What this answer may do: the tools that the model was offered, and with which arguments. None only outside the chat.
    permissions: Permissions | None = None
    # The agent that answers, by its id and title.
    agent: Mapping[str, str] | None = None
    # Asks another agent, and gives the events of its answer (models.chat). None outside the chat.
    ask: Callable[[str, str], AsyncIterator[dict[str, Any]]] | None = None
    # How often it did.
    asked: int = 0
    # Whether its model can see images. Without that, one could make up what is in a picture.
    sees: bool = True
    # In a job with an agent for each picture (picture_agents.py): takes the columns and rows that would be saved in the document.
    hold: Callable[[list[tuple[str, str]], list[list[Any]]], None] | None = None

    def may_call(self, name: str) -> bool:
        return self.permissions is None or self.permissions.allows(name)

    def asked_for(self, names: list[str]) -> None:
        self.background = self.background or any(name in PREPARES and self.may_call(name) for name in names)


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    summary: str
    # Advice that names another tool is a When (permissions.py), here and in the properties.
    description: Text
    properties: dict[str, Any]
    required: tuple[str, ...]
    # The tool needs one service from each group.
    needs: tuple[tuple[str, ...], ...]
    run: Callable[["Toolbox", dict[str, Any], Notify], Awaitable[Outcome]]
    # Services that improve the results, but that the tool can do without.
    also: tuple[str, ...] = ()
    # What it does besides answering: a key of permissions.EFFECTS.
    effect: str = ""
    # Arguments that do more than the tool itself, with the permission that each needs.
    grants: Mapping[str, str] = field(default_factory=dict)
    # Who can use it. A tool for EXPLORE reads only what its resources name.
    modes: tuple[str, ...] = (CHAT,)
    # The arguments with the references of what it reads.
    resources: tuple[str, ...] = ()
    # Whether there is something to use it for now.
    offered: Callable[["Toolbox"], bool] = lambda box: True
    # Its properties, when they depend on what the app has now, or on the question.
    live_properties: Callable[["Toolbox", Permissions | None], dict[str, Any]] | None = None
    # Called with the question and the ID of the call too.
    asks: bool = False

    @property
    def helps(self) -> bool:
        """Whether an agent can use it when another agent asks. What waits for the user, changes metadata or opens a
        view is for the agent that the user asked, and nobody asks on and on."""
        return CHAT in self.modes and self.effect not in ("changes", "proposes", "asks") and self.name != "show_view"

    def properties_for(self, box: "Toolbox", allowed: Permissions | None) -> dict[str, Any]:
        """Its arguments, without those that this question may not give."""
        known = self.live_properties(box, allowed) if self.live_properties else self.properties
        return {name: rendered(about, allowed) for name, about in known.items()
                if allowed is None or allowed.allows(f"{self.name}.{name}")}

    def definition_for(self, box: "Toolbox", allowed: Permissions | None = None) -> dict[str, Any]:
        properties = self.properties_for(box, allowed)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": rendered(self.description, allowed),
                "parameters": {
                    "type": "object", "required": [name for name in self.required if name in properties],
                    "properties": properties,
                },
            },
        }


def text_argument(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_TEXT_LENGTH:
        raise ToolError(f"{name} must be text of at most {MAX_TEXT_LENGTH} characters.")
    return value.strip()


def quoted(text: str) -> str:
    """Text for an Overpass or SPARQL query, which use the same quotes."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{re.sub(r"[\x00-\x1f]", " ", escaped)}"'


class Toolbox:
    """Runs the tools, and remembers what they found so that the model can refer to it by ID."""

    def __init__(self, client: httpx.AsyncClient, geocoder: Geocoder, assets: AssetStore) -> None:
        self.client = client
        self.assets = assets
        self.geocoder = geocoder
        # The background jobs (jobs.py), set by the backend when it starts.
        self.jobs: Any = None
        # The jobs that ask models about documents (analysis_jobs.py), set by the backend when it starts.
        self.analysis: Any = None
        # The tasks that agents do in the background (agent_task_jobs.py), set by the backend when it starts.
        self.tasks: Any = None
        # The collections (collection_store.py), set by the backend when it starts.
        self.collections: Any = None
        # The worker process that converts PDFs (workers.py), shared with the jobs; set by the backend.
        self.worker: Any = None
        self.places: OrderedDict[str, dict[str, Any]] = OrderedDict()
        # The datasets that were used last, by reference.
        self.datasets: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.counter = 0
        self.library = Library()
        # Sessions can continue after a restart, so an ID must never mean something else later.
        self.run_id = secrets.token_hex(2)

    # Which tools there are

    @staticmethod
    def missing_services(tool: Tool) -> list[str]:
        return [
            " or ".join(services.SERVICES[service].name for service in group)
            for group in tool.needs
            if not any(services.is_enabled(service) for service in group)
        ]

    def available(self) -> dict[str, Tool]:
        saved = services.read_section("tools")
        return {
            name: tool for name, tool in TOOLS.items()
            if saved.get(name, {}).get("enabled", True) and not self.missing_services(tool) and tool.offered(self)
        }

    def permissions(self, grant: Grant = EVERYTHING, mode: str = CHAT, can_call: bool = True,
                    resources: frozenset[str] | None = None) -> Permissions:
        """What a question may do now: what it is granted, as far as the app, the services and the model (can_call)
        have it. Everything else is in excluded, with the reason."""
        saved = services.read_section("tools")
        granted = grant.tools(TOOLS)
        excluded = {}
        for name, tool in TOOLS.items():
            missing = self.missing_services(tool)
            if name not in granted:
                excluded[name] = "This agent has no agents to ask. Choose them in /agents." if name == ASK_AGENT else "This agent doesn't have it."
            elif mode == HELPER and not tool.helps:
                excluded[name] = "It is only for the agent that the user asks."
            elif mode != HELPER and mode not in tool.modes:
                excluded[name] = "It is only for the chat."
            elif not can_call:
                excluded[name] = "The model can't use tools."
            elif not saved.get(name, {}).get("enabled", True):
                excluded[name] = "It is off in /tools."
            elif missing:
                excluded[name] = f"Turn on {' and '.join(missing)} in /services."
            elif not tool.offered(self):
                excluded[name] = "There is nothing to use it for now."
            elif name == "prepare_analysis_job" and grant.operations is not None and not (
                    grant.operations & set(analysis_operations.OPERATIONS)):
                excluded[name] = "This agent has no operations for jobs."
        withheld = {
            name: frozenset(argument for argument, needed in tool.grants.items() if needed not in grant.grants)
            for name, tool in TOOLS.items()
        }
        return Permissions(frozenset(TOOLS) - set(excluded), MappingProxyType(withheld), grant.operations, grant.agents, resources,
                           MappingProxyType(excluded))

    def refusal(self, name: str, arguments: str, question: Question | None) -> str | None:
        """Why a question may not make this call, before anything of it is looked up. A model can call what it was not
        offered, and give arguments that are not in the definition."""
        allowed = question.permissions if question else None
        if allowed is None:
            return None
        if not allowed.allows(name):
            return f"The tool {name} is not available."
        try:
            values = self.parse(arguments)
        except ToolError:
            return None  # run says so.
        forbidden = [argument for argument in values if values[argument] not in (None, "", False)
                     and not allowed.allows(f"{name}.{argument}")]
        if forbidden:
            return f"{name} can't be used with {' and '.join(forbidden)} here. Nothing was done."
        operation = values.get("operation")
        if name == "prepare_analysis_job" and isinstance(operation, str) and not allowed.prepares(operation):
            return f"The operation {operation[:80]} is not available. Nothing was prepared."
        if allowed.resources is not None:
            tool = TOOLS[name]
            wanted = [item for argument in tool.resources
                      for item in (values.get(argument) if isinstance(values.get(argument), list) else [values.get(argument)])]
            if not tool.resources or any(str(item) not in allowed.resources for item in wanted if item is not None):
                return "This is not among the documents and tables that may be read here."
        return None

    def definitions(self, allowed: Permissions | None = None) -> list[dict[str, Any]]:
        """What the model is told of the tools that a question may use."""
        allowed = allowed or self.permissions()
        return [tool.definition_for(self, allowed) for name, tool in TOOLS.items() if allowed.allows(name)]

    def overview(self, grant: Grant = EVERYTHING, can_call: bool = True) -> dict[str, Any]:
        """Every tool, in its groups, and why it can't be used now. The switches are for all agents."""
        saved = services.read_section("tools")
        allowed = self.permissions(grant, can_call=can_call)
        return {
            "file": str(services.services_file()),
            "groups": [{"id": name, "title": group.title, "tools": list(group.tools)} for name, group in GROUPS.items()],
            "tools": [{
                "name": tool.name, "title": tool.title, "summary": tool.summary,
                "groups": [GROUPS[group].title for group in groups_of(tool.name)],
                "effect": EFFECTS[tool.effect],
                "inputs": list(tool.properties_for(self, allowed)),
                "withheld": [{"input": argument, "about": GRANTS[needed]} for argument, needed in tool.grants.items()
                             if argument in allowed.withheld[tool.name]],
                "reason": allowed.excluded.get(tool.name),
                "services": [services.SERVICES[service].name for group in (*tool.needs, tool.also) for service in group],
                "enabled": saved.get(tool.name, {}).get("enabled", True),
                "missing": self.missing_services(tool),
            } for tool in TOOLS.values()],
        }

    @staticmethod
    def set_enabled(name: Any, enabled: Any) -> None:
        if not isinstance(name, str) or name not in TOOLS or not isinstance(enabled, bool):
            raise AppError("This tool setting is not valid.")
        services.save_setting("tools", name, "enabled", None if enabled else False)

    # Running them

    @staticmethod
    def parse(arguments: str) -> dict[str, Any]:
        try:
            parsed = json.loads(arguments)
        except (ValueError, RecursionError):
            parsed = None
        if not isinstance(parsed, dict):
            raise ToolError("The arguments must be a JSON object.")
        return parsed

    def describe(self, name: str, arguments: str) -> tuple[str, str]:
        """A title and the most important input, to show in the chat."""
        tool = TOOLS.get(name)
        try:
            values = self.parse(arguments)
        except ToolError:
            values = {}
        areas = requested_areas(values)
        area = ", ".join(self.places.get(name, {}).get("display_name", name).partition(",")[0] for name in areas[:3])
        area += f" and {len(areas) - 3} more" if len(areas) > 3 else ""
        near = str(values.get("near") or values.get("center") or values.get("from") or "")
        near = self.places.get(near, {}).get("display_name", near).partition(",")[0]
        if name == "find_features" and isinstance(values.get("tags"), dict):
            where = f"within {values.get('radius_km')} km of {near}" if near else f"in {area}"
            details = ", ".join(f"{key}={value}" for key, value in values["tags"].items()) + f" {where}"
        elif name == "draw_circle":
            details = f"{values.get('radius_km')} km around {near}"
        elif name == "measure_distance":
            places = [self.places.get(item, {}).get("display_name", item) for item in text_list(values.get("to"))]
            details = f"{near} to {', '.join(place.partition(',')[0] for place in places)}"
        elif name == "query_wikidata":
            details = str(values.get("find") or values.get("title") or values.get("sparql") or "")
        elif name == "search_web":
            details = str(values.get("query") or "")
        elif name == "read_webpage":
            details = str(values.get("url") or "")
        elif name == "read_document":
            what = (f"place {values['place']}" if values.get("place") is not None
                    else f"table {values['table']}" if values.get("table") is not None
                    else f"picture {values['picture']}" if values.get("picture") is not None
                    else f"“{values['find']}”" if values.get("find") else f"part {values.get('part') or 1}")
            details = f"{what} of {self.document_title(str(values.get('document') or ''))}"
        elif name == "check_molecule":
            details = str(values.get("smiles") or f"PubChem {values.get('pubchem_cid')}")
        elif name in ("save_materials", "read_materials"):
            details = self.document_title(str(values.get("document") or ""))
        elif name == "search_pubchem":
            details = next((str(values[given]) for given in ("name", "smiles", "inchikey", "formula", "cid") if values.get(given)), "")
        elif name == "search_crystals":
            details = str(values.get("formula") or "-".join(text_list(values.get("elements"))))
        elif name == "show_picture_places" and values.get("picture") is None:
            details = f"job #{values['job']}" if values.get("job") else self.document_title(str(values.get("document") or ""))
        elif name in ("locate_map", "show_picture_places", "read_chart"):
            details = f"picture {values.get('picture')} of {self.document_title(str(values.get('document') or ''))}"
        elif name == "edit_table":
            details = self.dataset_title(str(values.get("asset") or ""))
        elif name == "create_table":
            details = str(values.get("title") or "")
        elif name == "make_chart":
            details = str(values.get("title") or f"{values.get('type')} of {values.get('x')}")
        elif name == "query_tables":
            details = str(values.get("save_as") or values.get("sql") or "")
        elif name == "search_wikidata":
            details = f"{values.get('kind')} in {area}"
        elif name == ASK_AGENT:
            details = f"{agent_title(values.get('agent'))}: {values.get('question') or ''}"
        elif name == "show_view":
            details = " ".join(str(value) for value in values.values() if isinstance(value, (str, int)))
        elif name == "show_markers":
            details = ", ".join(self.dataset_title(item) for item in requested_datasets(values))
        else:
            value = str(values.get("place") or values.get("query") or "")
            details = self.places.get(value, {}).get("display_name", value)
        return tool.title if tool else name, details[:300]

    async def run(self, name: str, arguments: str, notify: Notify, question: Question | None = None,
                  call_id: str | None = None) -> tuple[str, str, bool, str | None]:
        """Returns the answer for the model, a summary for the user, whether it worked, and an image (a data URL)
        for a model that can see images, such as a picture of a document. The image is not in the answer."""
        try:
            if refused := self.refusal(name, arguments, question):
                raise ToolError(refused)
            # What was offered can be switched off since.
            tool = self.available().get(name)
            if not tool:
                raise ToolError(f"The tool {name} is not available.")
            if question and question.background and name in DIRECT_CHANGES:
                question.refused += 1
                raise ToolError("This answer prepares a job, which waits for the user's Start. Nothing is changed directly "
                                "in the same answer. If the user wants a direct change instead, they can ask for it next.")
            values = self.parse(arguments)
            with asking(question.permissions if question else None):
                content, summary = await (tool.run(self, values, notify, question, call_id) if tool.asks else
                                          tool.run(self, values, notify))
        except AppError as error:
            return json.dumps({"error": str(error)}), str(error), False, None
        image = content.pop("image", None)
        return json.dumps(content, ensure_ascii=False), summary, True, image

    def remember_place(self, place: dict[str, Any]) -> str:
        for identifier, known in self.places.items():
            if known == place:
                self.places.move_to_end(identifier)
                return identifier
        self.counter += 1
        identifier = f"place_{self.run_id}_{self.counter}"
        self.places[identifier] = place
        if len(self.places) > MAX_SAVED:
            self.places.popitem(last=False)
        return identifier

    def place_summary(self, place: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": self.remember_place(place),
            "name": place["display_name"],
            "type": " / ".join(part for part in (place["category"], place["feature_type"]) if part) or "place",
            "latitude": round(float(place["lat"]), 5),
            "longitude": round(float(place["lon"]), 5),
            "has_area": is_area(place),
        }

    async def find_places(self, text: str) -> list[dict[str, Any]]:
        if text in self.places:
            return [self.places[text]]
        found = await self.geocoder.search(text)
        name = text.partition(",")[0].strip().casefold()
        if any(place["display_name"].partition(",")[0].strip().casefold() == name for place in found):
            return found
        # OpenStreetMap doesn't have regions without a border, such as the Niger Delta.
        return [*await self.named_in_wikidata(name), *found]

    async def named_in_wikidata(self, name: str) -> list[dict[str, Any]]:
        """Places with exactly this name. Returns nothing when Wikidata can't help."""
        if not services.is_enabled("wikidata"):
            return []
        try:
            rows = await wikidata_rows(self, lambda _event: None, f"""
                SELECT ?item ?itemLabel ?itemDescription ?location WHERE {{
                  {entity_search(name)}
                  ?item wdt:P625 ?location.
                  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
                }} ORDER BY ?rank LIMIT 10""", retry=False)
        except ToolError:
            return []
        found: dict[str, dict[str, Any]] = {}
        for row in rows:
            lat, lon = coordinates(row)
            if lat is None or row.get("itemLabel", "").casefold() != name or row["item"] in found:
                continue
            place = result_for(lat, lon, row["itemLabel"], name)
            place.update(category=row.get("itemDescription"), feature_type="region")
            found[row["item"]] = place
        return list(found.values())[:2]

    async def find_point(self, text: str) -> tuple[str, float, float]:
        """The name, latitude and longitude of a place, or of coordinates such as "46.5, 10.1"."""
        typed = re.fullmatch(r"\(?\s*([-+]?\d+(?:\.\d+)?)°?\s*[,;\s]\s*([-+]?\d+(?:\.\d+)?)°?\s*\)?", text)
        if typed:
            lat, lon = float(typed[1]), float(typed[2])
            if abs(lat) > 90 or abs(lon) > 180:
                raise ToolError(f"'{text}' is not valid. Use latitude, longitude.")
            return f"{lat:g}, {lon:g}", lat, lon
        found = await self.find_places(text)
        if not found:
            raise ToolError(f"No place called '{text}' was found.")
        return found[0]["display_name"], float(found[0]["lat"]), float(found[0]["lon"])

    async def find_area(self, text: str) -> dict[str, Any]:
        found = await self.find_places(text)
        for place in found:
            if is_area(place) and place["osm_id"]:
                return place
        if found:
            raise ToolError(
                f"'{text}' matched {found[0]['display_name']}, which is not an area with a border. "
                "Use a country, state, district or city."
            )
        raise ToolError(f"No area called '{text}' was found.")

    async def request(self, service: str, notify: Notify, retry: bool = True, **options: Any) -> Any:
        """Sends a query, and tries again later when the server is busy."""
        name = services.SERVICES[service].name
        url = services.service_url(service)
        for delay in (*(RETRY_DELAYS if retry else ()), None):
            try:
                response = await fetch(self.client, name, "POST", url, timeout=SEARCH_TIMEOUT_SECONDS, **options)
            except httpx.TimeoutException as error:
                raise ToolError(f"{name} took too long. Try a smaller area.") from error
            except (httpx.HTTPError, httpx.InvalidURL) as error:
                raise ToolError(f"{name} is not reachable.") from error
            if service == "wikidata" and response.status_code == 400:
                # A mistake in the query. Wikidata says where, in a long error message.
                problem = re.search(r"(?:MalformedQueryException|QueryParseException|Exception): ([^\n]{1,300})", response.text)
                raise ToolError(f"Wikidata can't read this query. {problem[1] if problem else ''}".strip())
            if service == "wikidata" and response.status_code in (500, 504):
                # Wikidata answers like this after a minute. Trying again would not help.
                raise ToolError(told("This search is too large for Wikidata.", When("find_features", "Try find_features."), "Try another area."))
            if response.status_code not in services.BUSY_STATUSES:
                break
            if delay is None:
                raise ToolError(f"{name} is too busy right now. Try again in a few minutes.")
            wanted = response.headers.get("retry-after", "")
            delay = min(int(wanted), MAX_RETRY_DELAY) if wanted.isdecimal() else delay
            notify({"status": f"{name} is busy. Trying again in {delay} seconds…"})
            await asyncio.sleep(delay)
            notify({"status": "Trying again…"})
        if not response.is_success:
            raise ToolError(f"{name} could not answer this query (error {response.status_code}).")
        try:
            return response.json()
        except (ValueError, RecursionError) as error:
            raise ToolError(f"{name} sent an unexpected reply.") from error

    # Datasets

    def keep(self, asset: dict[str, Any], version: dict[str, Any], items: list[dict[str, Any]],
             areas: list[dict[str, Any]]) -> dict[str, Any]:
        """Keeps a dataset in memory, in the form that the map uses."""
        identifier = reference(asset, version)
        dataset = {
            "reference": identifier, "asset": asset, "version": version, "kind": version["what"],
            "source": version["source"], "found": version.get("found", version["rows"]), "by_area": version["by_area"],
            "areas": areas, "items": items,
        }
        self.datasets[identifier] = dataset
        self.datasets.move_to_end(identifier)
        while len(self.datasets) > 1 and sum(len(item["items"]) for item in self.datasets.values()) > MAX_SAVED_ITEMS:
            self.datasets.popitem(last=False)
        return dataset

    async def dataset(self, wanted: str) -> dict[str, Any] | None:
        # Always look on disk, because the user may have deleted it.
        found = await asyncio.to_thread(self.assets.resolve, wanted)
        if not found:
            self.datasets.pop(wanted, None)
            return None
        if wanted in self.datasets:
            self.datasets.move_to_end(wanted)
            return self.datasets[wanted]
        return self.keep(*found, *await asyncio.to_thread(self.assets.load, *found))

    def document_title(self, wanted: str) -> str:
        found = self.assets.resolve(wanted, "unstructured")
        return version_title(*found) if found else wanted

    def dataset_title(self, wanted: str) -> str:
        found = self.assets.resolve(wanted)
        return found[0]["title"] if found else wanted

    async def markers(self, wanted: list[str], selection: Any = None) -> dict[str, Any]:
        """What the map needs to show these datasets, or some rows of one, such as those behind a bar of a chart."""
        if selection is not None:
            return await self.selected_markers(wanted, selection)
        found = {item: await self.dataset(item) for item in dict.fromkeys(wanted)}
        missing = [item for item, dataset in found.items() if not dataset]
        if missing:
            raise ToolError(told(f"There is no dataset called {', '.join(missing)}. Give the asset_id of a table, not its name.",
                                 When("list_assets", "list_assets has those of the saved tables.")))
        datasets = list(found.values())
        for dataset in datasets:
            report_dataset("shown", dataset["asset"], dataset["version"])
        areas = {(area["osm_type"], area["osm_id"]): area for dataset in datasets for area in dataset["areas"]}
        return {
            "assets": list(found), "place": next(iter(areas.values())) if len(areas) == 1 else None,
            "sets": merge_results(datasets),
            "circles": [dataset["version"]["circle"] for dataset in datasets if dataset["version"].get("circle")],
        }

    async def selected_markers(self, wanted: list[str], selection: Any) -> dict[str, Any]:
        found = self.assets.resolve(wanted[0]) if len(wanted) == 1 else None
        if not found:
            raise ToolError("This dataset no longer exists.")
        asset, version = found
        try:
            condition, values, label = selected_rows(version["columns"], selection)
            items, areas = await asyncio.to_thread(self.assets.load, asset, version, condition, values)
        except TableError as error:
            raise ToolError(f"These rows can't be shown. {error}") from error
        report_dataset("shown", asset, version)
        title = f"{asset['title']} · {label}"
        return {
            "assets": wanted, "selection": selection, "place": areas[0] if len(areas) == 1 else None,
            "sets": [{"title": title, "source": version["source"], "found": len(items), "items": items, "areas": version["by_area"]}],
            "circles": [version["circle"]] if version.get("circle") else [],
        }

    async def search_once(
        self, query: dict[str, Any], refresh: bool, notify: Notify, search: Callable[[], Awaitable["Found"]],
    ) -> tuple[dict[str, Any], str]:
        """Uses the saved results of the same search if they are recent, and saves new ones."""
        key = search_key(query)
        asset = await asyncio.to_thread(self.assets.find, key)
        saved = asset["versions"][-1] if asset else None
        problem = None
        if saved and not refresh and age_of(saved["created"]) < FRESH_FOR:
            return await self.reuse(asset, saved)
        try:
            found = await search()
        except ToolError as error:
            if not saved:
                raise
            problem = str(error)
        if problem:
            content, summary = await self.reuse(asset, saved)
            content["note"] += f" A new search failed, so these are the older results. {problem}"
            return content, f"{summary}. The new search failed"
        if not found.rows:
            return {
                "source": found.source, "found": 0, "searched_in": [area["name"] for area in found.by_area] or found.what,
                **found.extra,
                "note": "Nothing found. The source may not have this, or may describe it differently.",
            }, f"Nothing found in {found.source}"

        notify({"status": "Saving the results…"})
        try:
            rows, types = await asyncio.to_thread(with_tag_columns, found.rows)
            types.update(found.types or {})
            asset, version = await asyncio.to_thread(
                self.assets.add, dataset_title(found.what, found.by_area),
                {"type": "search", "key": key, "request": query, "query": found.query},
                LICENSES[found.source], partial(write_table, rows=rows, types=types), areas=found.areas, details={
                    "what": found.what, "source": found.source, "found": found.total, "by_area": found.by_area,
                    "extra": found.extra, "circle": found.circle,
                },
            )
        except Exception as error:  # DuckDB has its own errors, next to those of the disk.
            raise ToolError(f"The results could not be saved. {error}") from error
        report_dataset("created" if version["number"] == 1 else "updated", asset, version)
        return describe_dataset(await self.dataset(reference(asset, version)))

    async def save_table(
        self, title: str, recipe: dict[str, Any], licenses: list[str], write: Callable[[Path], Any], replaces: Any,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Saves a table that was made in the chat."""
        target = None
        if replaces:
            found = self.assets.resolve(str(replaces))
            if not found:
                raise ToolError(f"There is no table called {replaces}.")
            if found[0]["origin"]["type"] == "search":
                raise ToolError("The results of a search can't be replaced. Save a new table, without replaces.")
            target, title = found[0]["id"], found[0]["title"]
        asset, version = await asyncio.to_thread(
            self.assets.add, title, {"type": recipe["type"]}, "; ".join(dict.fromkeys(licenses)), write, areas=[],
            details={"what": title, "source": None, "by_area": [], "extra": {}, "recipe": recipe}, replaces=target,
        )
        report_dataset("created" if version["number"] == 1 else "updated", asset, version)
        return asset, version

    async def reuse(self, asset: dict[str, Any], version: dict[str, Any]) -> tuple[dict[str, Any], str]:
        dataset = await self.dataset(reference(asset, version))
        if not dataset:
            raise ToolError("The saved results were just deleted. Search again.")
        report_dataset("reused", asset, version)
        content, summary = describe_dataset(dataset)
        age = age_text(version["created"])
        content["searched"] = f"{age}. Use refresh to search again, if the user wants that."
        return content, f"{summary}, from {age}"


@dataclass(frozen=True)
class Found:
    """What a search returned. The rows become a table."""

    what: str
    source: str
    query: str
    areas: list[dict[str, Any]]
    by_area: list[dict[str, Any]]
    total: int
    rows: list[dict[str, Any]]
    # What else the model should know, such as the kind that Wikidata used.
    extra: dict[str, Any]
    # The circle that was searched, instead of areas.
    circle: dict[str, Any] | None = None
    # The types of columns that aren't text, such as numbers from Wikidata.
    types: dict[str, str] | None = None


def report_dataset(action: str, asset: dict[str, Any], version: dict[str, Any]) -> None:
    """Links the session to this version, through its log."""
    report(
        "asset", action=action, id=asset["id"], version=version["number"], title=asset["title"],
        **({"rows": version["rows"]} if "rows" in version else {"document": True, "tables": version.get("tables")}),
    )


def describe_dataset(dataset: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Describes a dataset without sending every row to the model."""
    items, total, source = dataset["items"], dataset["found"], dataset["source"]
    located = sum(item["lat"] is not None for item in items)
    named = [item for item in items if item["name"]]
    if dataset["version"].get("circle"):
        examples = [{"name": item["name"], "distance_km": item["distance_km"]} for item in named[:MAX_EXAMPLES]]
        where = {"within": dataset["version"]["circle"]["label"], "nearest": examples}
    elif dataset["areas"]:
        areas = dataset["by_area"] if len(dataset["areas"]) > 1 else dataset["areas"][0]["display_name"]
        where = {"areas": areas, "example_names": [item["name"] for item in named[:MAX_EXAMPLES]]}
    else:
        where = {}
    content: dict[str, Any] = {
        "source": source, "found": total,
        "asset_id": dataset["reference"], "with_location": located, "with_name": len(named), **where,
        "columns": column_names(dataset["version"]),
        "note": f"{source} is edited by volunteers and may be incomplete.", **dataset["version"]["extra"],
    }
    summary = f"{total:,} found in {source}"
    if source == "Wikidata" and total == MAX_WIKIDATA_ITEMS:
        content["note"] += f" The search stopped at {total:,} results, so there are probably more."
        summary = f"The first {total:,} found in {source}"
    elif len(items) < total:
        content["loaded"] = len(items)
        summary += f", {len(items):,} loaded"
    if located < len(items):
        summary += f", {located:,} with a location"
    return content, summary


def column_names(version: dict[str, Any]) -> list[str]:
    return [column["name"] for column in version["columns"]][:MAX_LISTED_COLUMNS]


def dataset_title(what: str, by_area: list[dict[str, Any]]) -> str:
    if not by_area:
        return what
    return f"{what} in {by_area[0]['name'] if len(by_area) == 1 else f'{len(by_area)} areas'}"


def text_list(value: Any) -> list[str]:
    """A list of text. Models sometimes give one item without a list."""
    return [str(item) for item in ([value] if isinstance(value, str) else value if isinstance(value, list) else [])]


def requested_datasets(arguments: dict[str, Any]) -> list[str]:
    return text_list(arguments.get("assets"))


def number_argument(arguments: dict[str, Any], name: str, limit: float) -> float:
    value = arguments.get(name)
    try:
        number = float(value) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else 0.0
    except ValueError:
        number = 0.0
    if not 0 < number <= limit:
        raise ToolError(f"{name} must be a number above 0 and up to {limit:,}.")
    return number


def requested_areas(arguments: dict[str, Any]) -> list[str]:
    """The names in "areas" or "area". Models sometimes mix up one name and a list of names."""
    value = arguments.get("areas") or arguments.get("area") or []
    names = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return list(dict.fromkeys(name.strip() for name in names if isinstance(name, str) and name.strip()))


def short_name(area: dict[str, Any]) -> str:
    return area["display_name"].partition(",")[0]


def without_area(title: str, areas: list[dict[str, Any]]) -> str:
    """Turns "Oil wells in Odessa, Texas" into "Oil wells", because the area is added to every title."""
    kind, separator, rest = title.rpartition(" in ")
    names = {area["display_name"].split()[0].strip(",").casefold() for area in areas}
    return kind if separator and rest.split(maxsplit=1)[0].strip(",").casefold() in names else title


def merge_results(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combines results of the same kind and source, such as the oil wells of several counties."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in entries:
        groups.setdefault((entry["kind"].casefold(), entry["source"]), []).append(entry)
    merged = []
    for group in groups.values():
        first = group[0]
        items = first["items"]
        found = first["found"]
        if len(group) > 1:
            # Areas can overlap, such as a city and its county.
            items = list({
                item["url"] or (item["name"], item["lat"], item["lon"]): item for entry in group for item in entry["items"]
            }.values())
            complete = all(entry["found"] == len(entry["items"]) for entry in group)
            found = len(items) if complete else sum(entry["found"] for entry in group)
        by_area = list({area["name"]: area for entry in group for area in entry["by_area"]}.values())
        merged.append({
            "title": dataset_title(first["kind"], by_area), "source": first["source"], "found": found,
            "items": items, "areas": by_area,
        })
    return merged


def contains(geometry: dict[str, Any], lat: float, lon: float) -> bool:
    """Whether a point is in a polygon, and not in one of its holes."""
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    for rings in polygons:
        inside = False
        for ring in rings:
            for (x1, y1, *_), (x2, y2, *_) in zip(ring, ring[1:]):
                if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                    inside = not inside
        if inside:
            return True
    return False


def bounds(geometry: dict[str, Any]) -> tuple[float, float, float, float]:
    """The west, south, east and north of a polygon."""
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    points = [point for rings in polygons for point in rings[0]]
    longitudes, latitudes = [point[0] for point in points], [point[1] for point in points]
    return min(longitudes), min(latitudes), max(longitudes), max(latitudes)


def is_area(place: dict[str, Any]) -> bool:
    return bool(place["geometry"]) and place["category"] != "building" and place["geometry"]["type"] in ("Polygon", "MultiPolygon")


async def search_places(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    found = await box.find_places(text_argument(arguments, "query"))
    count = "1 place" if len(found) == 1 else f"{len(found)} places"
    return {"places": [box.place_summary(place) for place in found]}, f"{count} found" if found else "Nothing found"


async def show_place(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    text = text_argument(arguments, "place")
    found = await box.find_places(text)
    if not found:
        raise ToolError(f"No place called '{text}' was found.")
    notify({"place": found[0]})
    content = {"now_showing": box.place_summary(found[0])}
    if len(found) > 1:
        content["other_matches"] = [box.place_summary(place) for place in found[1:]]
    return content, f"Showing {found[0]['display_name']}"


def tag_filters(tags: Any) -> str:
    """The tags as Overpass takes them."""
    if not isinstance(tags, dict) or not 1 <= len(tags) <= 5:
        raise ToolError('tags must have 1 to 5 OpenStreetMap tags, such as {"aeroway": "aerodrome"}.')
    filters = ""
    for key, value in tags.items():
        if not re.fullmatch(r"[\w:-]{1,64}", key) or not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH:
            raise ToolError(f"The tag {key} is not valid. Use text for the key and the value.")
        filters += f"[{quoted(key)}]" if value in ("", "*") else f"[{quoted(key)}={quoted(value)}]"
    return filters


def overpass_area(area: dict[str, Any]) -> int | None:
    """Overpass gives areas their own IDs, based on the relation or way."""
    offset = {"relation": 3_600_000_000, "way": 2_400_000_000}.get(area["osm_type"])
    return offset + area["osm_id"] if offset and area["osm_id"] else None


async def find_features(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    title = text_argument(arguments, "title")
    tags = arguments.get("tags")
    filters = tag_filters(tags)

    refresh = arguments.get("refresh") is True
    wanted_tags = {key: value or "*" for key, value in tags.items()}
    if arguments.get("near"):
        radius = number_argument(arguments, "radius_km", MAX_RADIUS_KM)
        name, lat, lon = await box.find_point(text_argument(arguments, "near"))
        circle = {"lat": lat, "lon": lon, "radius_km": radius, "label": f"{radius:g} km around {name.partition(',')[0]}"}
        # "Hospitals near Livigno" would repeat the place.
        kind = re.sub(r"\s+(?:near|around|within|close to|in)\s.*$", "", title, flags=re.IGNORECASE)
        return await box.search_once(
            {"service": services.service_url("overpass"), "tags": wanted_tags, "around": [lat, lon, radius], "format": 1},
            refresh, notify,
            lambda: search_overpass(box, notify, filters, {}, f"{kind} within {circle['label'].replace('around', 'of')}", circle),
        )

    names = requested_areas(arguments)
    if not 1 <= len(names) <= MAX_AREAS:
        raise ToolError(f"Give 1 to {MAX_AREAS} areas, or near and radius_km.")
    areas: dict[int, dict[str, Any]] = {}
    problems = []
    for number, name in enumerate(names, 1):
        if len(names) > 1:
            notify({"status": f"Looking up area {number} of {len(names)}…"})
        try:
            area = await box.find_area(name)
        except AppError as error:
            # Search the other areas, and tell the model which ones are missing.
            problems.append(f"{name}: {error}")
            continue
        if identifier := overpass_area(area):
            areas[identifier] = area
    if not areas:
        raise ToolError(" ".join(problems) or "This area can't be searched. Use a country, state, district or city.")

    selected = list(areas.values())
    content, summary = await box.search_once(
        {
            "service": services.service_url("overpass"), "tags": wanted_tags, "areas": sorted(areas), "format": 1,
        },
        refresh, notify,
        lambda: search_overpass(box, notify, filters, areas, without_area(title, selected)),
    )
    if problems:
        content["not_searched"] = problems
        summary += f". {len(problems)} {'area' if len(problems) == 1 else 'areas'} not searched"
    return content, summary


async def search_overpass(
    box: Toolbox, notify: Notify, filters: str, areas: dict[int, dict[str, Any]], what: str,
    circle: dict[str, Any] | None = None,
) -> Found:
    notify({"status": "Searching OpenStreetMap…"})
    # One query for all areas: first the number and the IDs in each, then everything together.
    selected = "".join(f"area({identifier});" for identifier in areas)
    identifiers = f"out ids {MAX_FEATURES};" if len(areas) > 1 else ""
    query = (
        f"[out:json][timeout:{OVERPASS_TIMEOUT_SECONDS}];({selected})->.all;"
        f"foreach.all->.a(.a out ids;nwr{filters}(area.a);out count;{identifiers});"
        f"nwr{filters}(area.all)->.r;.r out count;.r out center tags {MAX_FEATURES};"
    )
    if circle:
        around = f"(around:{circle['radius_km'] * 1000:.0f},{circle['lat']},{circle['lon']})"
        query = (
            f"[out:json][timeout:{OVERPASS_TIMEOUT_SECONDS}];nwr{filters}{around}->.r;"
            f".r out count;.r out center tags {MAX_FEATURES};"
        )
    payload = await box.request("overpass", notify, data={"data": query})
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        raise ToolError("Overpass sent an unexpected reply.")
    if payload.get("remark") and "error" in str(payload["remark"]):
        raise ToolError("Overpass could not finish this search. Try a smaller area.")

    total, rows, counts = 0, [], dict.fromkeys(areas, 0)
    # The area that each result is in. Areas can overlap, and then the first one counts.
    area_of: dict[tuple[str, int], str] = {}
    # The results of an area follow its count. The count without an area is for everything.
    area, counted = None, True
    for element in elements:
        details = element.get("tags") or {}
        identity = (element.get("type"), element.get("id"))
        if element.get("type") == "area":
            area, counted = element.get("id"), False
        elif element.get("type") == "count":
            if counted:
                area, total = None, int(details.get("total", 0))
            elif area in counts:
                counts[area] = int(details.get("total", 0))
            counted = True
        elif area is not None and len(areas) > 1:
            if area in areas:
                area_of.setdefault(identity, short_name(areas[area]))
        else:
            position = element.get("center") or element
            lat, lon = position.get("lat"), position.get("lon")
            if circle:
                away = None if lat is None else round(distance_km(circle["lat"], circle["lon"], lat, lon), 2)
                where = {"distance_km": away}
            else:
                where = {"area": area_of.get(identity) if len(areas) > 1 else short_name(next(iter(areas.values())))}
            rows.append({
                "osm_type": element["type"], "osm_id": element["id"],
                "name": details.get("name:en") or details.get("name"),
                "latitude": lat, "longitude": lon, **where,
                "url": f"https://www.openstreetmap.org/{element['type']}/{element['id']}",
                "tags": {key: str(value) for key, value in details.items()},
            })
    by_area = [{"name": short_name(areas[identifier]), "found": count} for identifier, count in counts.items()]
    total = max(total, len(rows))
    if len(by_area) == 1:
        by_area[0]["found"] = total
    if circle:
        rows.sort(key=lambda row: (row["distance_km"] is None, row["distance_km"]))
    return Found(what, "OpenStreetMap", query, list(areas.values()), by_area, total, rows, {}, circle)


def entity_search(text: str) -> str:
    """The part of a Wikidata query that searches by name, and fills ?item and ?rank."""
    return f"""SERVICE wikibase:mwapi {{
        bd:serviceParam wikibase:endpoint "www.wikidata.org"; wikibase:api "EntitySearch";
          mwapi:search {quoted(text)}; mwapi:language "en"; mwapi:limit "10".
        ?item wikibase:apiOutputItem mwapi:item. ?rank wikibase:apiOrdinal true.
      }}"""


def coordinates(row: dict[str, str]) -> tuple[float | None, float | None]:
    """The latitude and longitude. Places on other worlds have another format, and are left out."""
    point = re.fullmatch(r"Point\((-?[\d.]+) (-?[\d.]+)\)", row.get("location", ""), re.IGNORECASE)
    return (float(point[2]), float(point[1])) if point else (None, None)


async def wikidata_rows(box: Toolbox, notify: Notify, query: str, retry: bool = True) -> list[dict[str, str]]:
    payload = await box.request(
        "wikidata", notify, retry, data={"query": query}, headers={"Accept": "application/sparql-results+json"}
    )
    try:
        return [
            {name: cell["value"] for name, cell in row.items()} for row in payload["results"]["bindings"]
        ]
    except (KeyError, TypeError, AttributeError) as error:
        raise ToolError("Wikidata sent an unexpected reply.") from error


async def search_wikidata(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    kind = text_argument(arguments, "kind")
    area = await box.find_area(text_argument(arguments, "area"))
    title = arguments.get("title") if isinstance(arguments.get("title"), str) else kind
    title = title.strip()[:MAX_TEXT_LENGTH] or kind
    return await box.search_once(
        {
            "service": services.service_url("wikidata"), "kind": kind.casefold(),
            "area": [area["osm_type"], area["osm_id"]], "format": 1,
        },
        arguments.get("refresh") is True, notify, lambda: search_kind(box, notify, kind, area, without_area(title, [area])),
    )


async def search_kind(box: Toolbox, notify: Notify, kind: str, area: dict[str, Any], what: str) -> Found:
    if re.fullmatch(r"Q\d+", kind):
        choices = [{"id": kind, "label": kind, "description": ""}]
    else:
        # Only accept things that are used as a kind, so that "oil field" doesn't find a painting.
        rows = await wikidata_rows(box, notify, f"""
            SELECT ?item ?itemLabel ?itemDescription WHERE {{
              {entity_search(kind)}
              FILTER EXISTS {{ [] wdt:P31|wdt:P279 ?item }}
              SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
            }} ORDER BY ?rank LIMIT 4""")
        choices = [{
            "id": row["item"].rsplit("/", 1)[-1], "label": row.get("itemLabel", ""),
            "description": row.get("itemDescription", ""),
        } for row in rows]
    if not choices:
        raise ToolError(f"Wikidata has no kind called '{kind}'. Try another English word, in the singular.")

    chosen = choices[0]
    by_country = area["is_country"] and area["wikidata"]
    if by_country:
        where = f"""?item wdt:P31/wdt:P279* wd:{chosen['id']}; wdt:P17 wd:{area['wikidata']}.
              OPTIONAL {{ ?item wdt:P625 ?place. }}"""
    else:
        # Following the districts within a region is too slow, so search the map instead.
        west, south, east, north = bounds(area["geometry"])
        where = f"""SERVICE wikibase:box {{
                ?item wdt:P625 ?place.
                bd:serviceParam wikibase:cornerSouthWest "Point({west} {south})"^^geo:wktLiteral;
                  wikibase:cornerNorthEast "Point({east} {north})"^^geo:wktLiteral.
              }}
              ?item wdt:P31/wdt:P279* wd:{chosen['id']}."""
    query = f"""
        SELECT ?item ?itemLabel ?location WHERE {{
          {{
            SELECT ?item (SAMPLE(?place) AS ?location) WHERE {{
              {where}
            }} GROUP BY ?item LIMIT {MAX_WIKIDATA_ITEMS}
          }}
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en,de,fr,es,it,pt,mul". }}
        }}"""
    rows = []
    for row in await wikidata_rows(box, notify, query):
        lat, lon = coordinates(row)
        if not by_country and (lat is None or not contains(area["geometry"], lat, lon)):
            continue
        identifier = row["item"].rsplit("/", 1)[-1]
        label = row.get("itemLabel")
        rows.append({
            "wikidata_id": identifier, "name": label if label != identifier else None,
            "latitude": lat, "longitude": lon, "area": short_name(area),
            "url": f"https://www.wikidata.org/wiki/{identifier}",
        })
    extra = {"kind_used": chosen, **({"other_kinds": choices[1:]} if len(choices) > 1 else {})}
    by_area = [{"name": short_name(area), "found": len(rows)}]
    return Found(what, "Wikidata", query, [area], by_area, len(rows), rows, extra)


async def show_markers(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    wanted = requested_datasets(arguments)
    if not wanted:
        raise ToolError("assets must be a list with the asset_id of earlier searches.")
    markers = await box.markers(wanted)
    shown = sum(item["lat"] is not None for entry in markers["sets"] for item in entry["items"])
    if not shown:
        raise ToolError(told("There are no locations to show: a table needs the columns latitude and longitude, or a coordinate "
                             "column, with values in them. Tell the user.",
                             When("search_places", "If a column has addresses or names of places, offer to look them up with search_places.")))
    notify({"markers": {"keep": arguments.get("keep_existing") is True, **markers}})
    return {"markers_shown": shown}, f"{shown:,} {'marker' if shown == 1 else 'markers'} on the globe"


async def measure_distance(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    targets = text_list(arguments.get("to"))
    if not 1 <= len(targets) <= MAX_AREAS:
        raise ToolError(f"to must have 1 to {MAX_AREAS} places.")
    name, lat, lon = await box.find_point(text_argument(arguments, "from"))
    distances = []
    for target in targets:
        try:
            other, other_lat, other_lon = await box.find_point(target.strip()[:MAX_TEXT_LENGTH])
            distances.append({"to": other, "km": round(distance_km(lat, lon, other_lat, other_lon), 2)})
        except AppError as error:
            distances.append({"to": target, "error": str(error)})
    measured = [item for item in distances if "km" in item]
    if not measured:
        raise ToolError(distances[0]["error"])
    content = {"from": name, "distances": distances, "note": "In a straight line, between the center points. Roads are longer."}
    if len(measured) == 1:
        return content, f"{measured[0]['km']:,} km to {measured[0]['to'].partition(',')[0]}"
    return content, f"{len(measured)} distances measured"


async def draw_circle(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    radius = number_argument(arguments, "radius_km", MAX_CIRCLE_KM)
    name, lat, lon = await box.find_point(text_argument(arguments, "center"))
    circle = {"lat": lat, "lon": lon, "radius_km": radius, "label": f"{radius:g} km around {name.partition(',')[0]}"}
    notify({"circle": {**circle, "keep": arguments.get("keep_existing") is True}})
    return {"circle_shown": {"center": name, **circle}}, f"Showing {circle['label']}"


async def create_table(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    title = text_argument(arguments, "title")
    given = arguments.get("rows") or []
    if not isinstance(given, list) or len(given) > MAX_NEW_ROWS:
        raise ToolError(f"rows must be a list of at most {MAX_NEW_ROWS:,} rows.")
    columns = checked_columns(arguments.get("columns"))
    rows = checked_rows(columns, given)
    replaces = None
    if arguments.get("replaces"):
        asset, _ = box.assets.editable(str(arguments["replaces"]))
        replaces, title = asset["id"], asset["title"]
    asset, version = await asyncio.to_thread(box.assets.add_table, title, columns, rows, {"type": "chat"}, "", replaces)
    report_dataset("created" if version["number"] == 1 else "updated", asset, version)
    return describe_table_for_model(asset, version), f"“{asset['title']}” saved, {count_rows(version['rows'])}"


EDITS = ("add_rows", "update", "delete_where", "add_columns", "remove_columns", "rename_columns", "change_columns")


async def edit_table(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    found = box.assets.resolve(arguments.get("asset")) if isinstance(arguments.get("asset"), str) else None
    if found and found[0]["origin"]["type"] == "search":
        raise ToolError(told("The results of a search can't be changed.",
                             When("query_tables.save_as", "Copy them first with query_tables, SELECT * FROM t1 and save_as, then edit the copy.")))
    asset, version = box.assets.editable(arguments.get("asset"))
    changes = {name: arguments[name] for name in EDITS if arguments.get(name)}
    if not changes:
        raise ToolError(f"Say what to change, with one or more of: {', '.join(EDITS)}.")
    try:
        columns, rows, counts = await asyncio.to_thread(edited, box.assets.table_path(asset, version), version, changes)
    except TableError as error:
        raise ToolError(f"{error} Nothing was changed.") from error
    recipe = {"type": "edited", "from_version": version["number"]}
    asset, version = await asyncio.to_thread(
        box.assets.add_table, asset["title"], columns, rows, recipe, asset["license"], asset["id"])
    report_dataset("updated", asset, version)
    done = ", ".join(f"{count_rows(number)} {action}" for action, number in counts.items() if number) or "columns changed"
    return {**describe_table_for_model(asset, version), **counts}, f"“{asset['title']}” saved: {done}"


def count_rows(count: int) -> str:
    return "1 row" if count == 1 else f"{count:,} rows"


def describe_table_for_model(asset: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    return {
        "asset_id": reference(asset, version), "title": asset["title"], "rows": version["rows"],
        "columns": column_names(version),
    }


async def query_tables(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    sql = arguments.get("sql")
    if not isinstance(sql, str) or not 1 <= len(sql.strip()) <= MAX_SQL_LENGTH:
        raise ToolError(f"sql must be text of at most {MAX_SQL_LENGTH:,} characters.")
    wanted = requested_datasets(arguments)
    if not 1 <= len(wanted) <= 10:
        raise ToolError("assets must have 1 to 10 asset_id values.")
    found = [box.assets.resolve(item) for item in wanted]
    missing = [item for item, known in zip(wanted, found) if not known]
    if missing:
        raise ToolError(told(f"There is no table called {', '.join(missing)}.", When("list_assets", "Use list_assets to see them.")))
    title = text_argument(arguments, "save_as") if arguments.get("save_as") else None
    for asset, version in found:
        report_dataset("used", asset, version)
    with tempfile.TemporaryDirectory(prefix="earth-explorer-") as folder:
        path = Path(folder).resolve()
        inputs = [box.assets.table_path(*item) for item in found]
        try:
            total, names, rows = await asyncio.to_thread(run_query, sql, inputs, path, MAX_PREVIEW_ROWS)
        except TableError as error:
            tables = {f"t{number}": column_names(version) for number, (_, version) in enumerate(found, 1)}
            message = f"{error} The tables and their columns are: {json.dumps(tables, ensure_ascii=False)}"
            # Columns such as "end" or "order" are also words of SQL.
            near = re.search(r'syntax error at or near "([^"]+)"', str(error))
            if near and any(near[1].casefold() == name.casefold() for names in tables.values() for name in names):
                message += f' Put the column name in double quotes: "{near[1]}".'
            raise ToolError(message) from error
        except OSError as error:
            raise ToolError("The tables could not be read.") from error
        content: dict[str, Any] = {"found": total, "columns": names, "rows": rows}
        if total > len(rows):
            content["note"] = f"These are the first {len(rows)} of {total:,} rows."
        if not title and not arguments.get("replaces"):
            return content, count_rows(total)
        recipe = {"type": "derived", "sql": sql.strip(), "inputs": [
            {"id": asset["id"], "version": version["number"], "title": asset["title"]} for asset, version in found
        ]}
        asset, version = await box.save_table(
            title or "", recipe, [asset["license"] for asset, _ in found if asset["license"]],
            partial(shutil.move, path / "data.parquet"), arguments.get("replaces"),
        )
    if version["number"] > 1:
        content["saved"] = f"Version {version['number']} of the same table. If the user has it open, Refresh above it shows this version."
    return {**describe_table_for_model(asset, version), **content}, \
        f"“{asset['title']}” saved{f' as version {version["number"]}' if version['number'] > 1 else ''}, {count_rows(total)}"


async def chart(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    wanted = arguments.get("asset")
    found = box.assets.resolve(wanted) if isinstance(wanted, str) else None
    if not found:
        raise ToolError(told(f"There is no table called {wanted}.", When("list_assets", "Use list_assets to see them.")))
    asset, version = found
    title = text_argument(arguments, "title") if arguments.get("title") else None
    try:
        drawn, summary = await asyncio.to_thread(make_chart, box.assets.table_path(asset, version), version["columns"], arguments)
    except TableError as error:
        raise ToolError(f"{error} The columns are: {json.dumps(column_names(version), ensure_ascii=False)}") from error
    except OSError as error:
        raise ToolError("The table could not be read.") from error
    report_dataset("used", asset, version)
    roles = {column.get("role") for column in version["columns"]}
    x, y = drawn["x"]["name"], drawn["y"]["name"]
    if not title:
        title = {"histogram": f"{x}", "scatter": f"{y} by {x}"}.get(drawn["type"]) or (
            f"{drawn['y']['aggregate']} of {y} by {x}" if y else f"Rows by {x}")
    drawn.update(
        title=title, asset=reference(asset, version), asset_title=asset["title"], license=asset["license"],
        mappable=({"latitude", "longitude"} <= roles or "coordinate" in roles) and drawn["type"] in ("histogram", "bar"),
    )
    notify({"chart": drawn})
    note = "The chart is shown to the user. Describe what it shows, with these numbers only."
    if drawn["used"] < drawn["rows"]:
        note += f" {drawn['rows'] - drawn['used']:,} of {drawn['rows']:,} rows have no value here: say so."
    shown = {"histogram": "Histogram", "bar": "Bar chart", "line": "Line chart", "scatter": "Scatter chart"}[drawn["type"]]
    return {"asset_id": reference(asset, version), "chart": title, **summary, "note": note}, f"{shown} of {count_rows(drawn['used'])}"


# Wikidata with SPARQL

WIKIDATA_ENTITY = re.compile(r"^https?://www\.wikidata\.org/entity/([QPL]\d+)$")
NUMBER_TYPES = ("#decimal", "#double", "#float", "#integer", "#int", "#long", "#short", "#nonNegativeInteger")
WKT = "http://www.opengis.net/ont/geosparql#wktLiteral"
DATE_TIME = "http://www.w3.org/2001/XMLSchema#dateTime"
SPARQL_DATE = re.compile(r"^([+-]?\d+)-(\d\d)-(\d\d)T")
MAX_SPARQL_ROWS = 10_000
MAX_FOUND_IDS = 10


def sparql_value(cell: dict[str, Any]) -> Any:
    """A value of a SPARQL result: Q123 for an item, a number for a number, and text for the rest."""
    value = cell.get("value")
    if cell.get("type") == "uri":
        match = WIKIDATA_ENTITY.match(value or "")
        return match[1] if match else value
    if cell.get("datatype", "").endswith(NUMBER_TYPES):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    return value


def sparql_table(payload: Any) -> tuple[list[dict[str, Any]], dict[str, str], int]:
    """The rows of a SPARQL result, with a position split into latitude and longitude, and the column types."""
    try:
        names = list(payload["head"]["vars"])
        bindings = payload["results"]["bindings"]
    except (KeyError, TypeError) as error:
        raise ToolError("Wikidata sent an unexpected reply.") from error
    if not names:
        raise ToolError("The query must SELECT some variables, such as ?item ?itemLabel.")
    point = next((name for name in names if any(row.get(name, {}).get("datatype") == WKT for row in bindings[:200])), None)
    rows = []
    for binding in bindings[:MAX_SPARQL_ROWS]:
        row = {name: sparql_value(binding[name]) if name in binding else None for name in names}
        if point:
            row["latitude"], row["longitude"] = coordinates({"location": str(row.pop(point) or "")})
        rows.append(row)
    columns = [name for name in names if name != point] + (["latitude", "longitude"] if point else [])
    # A column of items gets a link, so that each row can be opened on Wikidata.
    items = next((name for name in columns if rows and all(re.fullmatch(r"Q\d+", str(row[name] or "")) for row in rows)), None)
    if items and "url" not in columns:
        for row in rows:
            row["url"] = f"https://www.wikidata.org/wiki/{row[items]}"
    types: dict[str, str] = {}
    # Dates. Wikidata gives deep time as dates such as -295000000-01-01: those columns become years.
    years: list[str] = []
    for name in columns:
        if not any(binding.get(name, {}).get("datatype") == DATE_TIME for binding in bindings[:MAX_SPARQL_ROWS]):
            continue
        found = [SPARQL_DATE.match(str(row[name])) if row.get(name) is not None else None for row in rows]
        if all(match is None or 1 <= int(match[1]) <= 9999 for match in found):
            for row, match in zip(rows, found):
                if match:
                    row[name] = f"{int(match[1]):04d}-{match[2]}-{match[3]}"
            types[name] = "DATE"
        else:
            for row, match in zip(rows, found):
                if match:
                    row[name] = float(int(match[1]))
            types[name] = "DOUBLE"
            years.append(name)
    for name in columns:
        if name in types:
            continue
        values = [row[name] for row in rows if row.get(name) is not None]
        if values and all(isinstance(value, float) for value in values):
            types[name] = "DOUBLE"
        else:
            for row in rows:
                if isinstance(row.get(name), float):
                    row[name] = f"{row[name]:g}"
    if years:
        types["__years__"] = ",".join(years)
    return rows, types, len(bindings)


async def find_wikidata_ids(box: Toolbox, text: str, notify: Notify) -> Outcome:
    """Items and properties with this name, to write a SPARQL query with."""
    # Items by their name, and properties with a search of their pages, which are in namespace 120.
    searches = {
        "items": f"""SERVICE wikibase:mwapi {{
            bd:serviceParam wikibase:endpoint "www.wikidata.org"; wikibase:api "EntitySearch";
              mwapi:search {quoted(text)}; mwapi:language "en"; mwapi:limit "{MAX_FOUND_IDS}".
            ?item wikibase:apiOutputItem mwapi:item. ?rank wikibase:apiOrdinal true.
          }}""",
        "properties": f"""SERVICE wikibase:mwapi {{
            bd:serviceParam wikibase:endpoint "www.wikidata.org"; wikibase:api "Search";
              mwapi:srsearch {quoted(text)}; mwapi:srnamespace "120"; mwapi:srlimit "{MAX_FOUND_IDS}".
            ?title wikibase:apiOutput mwapi:title. ?rank wikibase:apiOrdinal true.
          }}
          BIND(IRI(CONCAT("http://www.wikidata.org/entity/", STRAFTER(?title, "Property:"))) AS ?item)""",
    }
    found: dict[str, list[dict[str, Any]]] = {}
    for kind, search in searches.items():
        query = f"""SELECT ?item ?itemLabel ?itemDescription WHERE {{
          {search}
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en,mul". }}
        }} ORDER BY ?rank"""
        rows = await wikidata_rows(box, notify, query)
        found[kind] = [{
            "id": row["item"].rpartition("/")[2], "label": row.get("itemLabel"), "description": row.get("itemDescription", ""),
        } for row in rows[:MAX_FOUND_IDS]]
    content = {**found, "note": "Use these ids in a SPARQL query, such as wd:Q4005761 for an item and wdt:P580 for a property."}
    return content, f"{len(found['items'])} items and {len(found['properties'])} properties found"


async def query_wikidata(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    if arguments.get("find") and arguments.get("sparql"):
        raise ToolError("Give either find, to look up ids, or sparql, to run a query. Not both.")
    if arguments.get("find"):
        return await find_wikidata_ids(box, text_argument(arguments, "find"), notify)
    sparql = arguments.get("sparql")
    if not isinstance(sparql, str) or not 1 <= len(sparql.strip()) <= MAX_SQL_LENGTH:
        raise ToolError(f"Give sparql, a query of at most {MAX_SQL_LENGTH:,} characters, or find, to look up ids.")
    title = text_argument(arguments, "title") if arguments.get("title") else "Wikidata query"
    query = " ".join(sparql.split())

    async def search() -> Found:
        payload = await box.request(
            "wikidata", notify, data={"query": sparql}, headers={"Accept": "application/sparql-results+json"},
        )
        rows, types, total = sparql_table(payload)
        years = [name for name in types.pop("__years__", "").split(",") if name]
        extra = {"years": f"{', '.join(years)}: the year, as a number. Negative is before year 1, such as -201400000 "
                 "for 201.4 million years ago. Some dates were too old to be dates."} if years else {}
        return Found(title, "Wikidata", sparql, [], [], total, rows, extra, types=types)

    content, summary = await box.search_once(
        {"source": "Wikidata SPARQL", "query": query}, arguments.get("refresh") is True, notify, search,
    )
    if content.get("asset_id"):
        page = await asyncio.to_thread(box.assets.page, content["asset_id"], 0, MAX_PREVIEW_ROWS, None, False)
        content = {
            **({"years": content["years"]} if "years" in content else {}),
            "asset_id": content["asset_id"], "found": content["found"], "columns": [column["name"] for column in page["columns"]],
            "rows": page["rows"], **({"searched": content["searched"]} if "searched" in content else {}),
            "note": told(f"These are the first {len(page['rows'])} rows.",
                         When("query_tables", "Use query_tables with the asset_id for more."),
                         When("make_chart", "make_chart can draw them all.")) if page["total"] > len(page["rows"]) else "These are all the rows.",
        }
        if content["found"] > MAX_SPARQL_ROWS:
            content["note"] += f" Only the first {MAX_SPARQL_ROWS:,} rows were kept: add LIMIT or a filter."
        summary = f"{content['found']:,} rows from Wikidata" + (f", {summary.rpartition(', from ')[2]}" if ", from " in summary else "")
    return content, summary


# The web

SNIPPET_TAGS = re.compile(r"<[^>]+>")
MAX_WEB_RESULTS = 8


async def search_web(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    query = text_argument(arguments, "query")
    url = services.service_url("web_search")
    provider = services.search_provider(url)
    name = {"wikipedia": "Wikipedia", "brave": "Brave Search", "searxng": "SearXNG"}[provider]
    options: dict[str, Any] = {"timeout": 30.0}
    if provider == "wikipedia":
        options["params"] = {"action": "query", "list": "search", "srsearch": query, "srlimit": MAX_WEB_RESULTS, "format": "json"}
    elif provider == "brave":
        key = services.service_key("web_search")
        if not key:
            raise ToolError("Brave Search needs an API key. Add it in /services.")
        options.update(params={"q": query, "count": MAX_WEB_RESULTS}, headers={"X-Subscription-Token": key, "Accept": "application/json"})
    else:
        options["params"] = {"q": query, "format": "json"}
    try:
        response = await fetch(box.client, name, "GET", url, **options)
    except httpx.TimeoutException as error:
        raise ToolError(f"{name} took too long.") from error
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise ToolError(f"{name} is not reachable.") from error
    if not response.is_success:
        raise ToolError(f"{name} could not search (error {response.status_code}).")
    try:
        payload = response.json()
        if provider == "wikipedia":
            base = url.removesuffix("/w/api.php") + "/wiki/"
            results = [{
                "title": item["title"], "url": base + item["title"].replace(" ", "_"),
                "snippet": html.unescape(SNIPPET_TAGS.sub("", item.get("snippet", ""))),
            } for item in payload["query"]["search"]]
        elif provider == "brave":
            results = [{
                "title": item["title"], "url": item["url"], "snippet": html.unescape(SNIPPET_TAGS.sub("", item.get("description", ""))),
            } for item in payload.get("web", {}).get("results", [])]
        else:
            results = [{"title": item.get("title"), "url": item["url"], "snippet": item.get("content", "")} for item in payload["results"]]
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ToolError(f"{name} sent an unexpected reply.") from error
    content: dict[str, Any] = {"searched_with": name, "results": results[:MAX_WEB_RESULTS]}
    if provider == "wikipedia":
        content["note"] = "Only Wikipedia was searched. The user can add a web search in /services."
    content["note"] = told(content.get("note", ""), When("read_webpage", "Use read_webpage to read a result."))
    if not content["note"]:
        del content["note"]
    return content, f"{len(content['results'])} results from {name}"


def version_title(asset: dict[str, Any], version: dict[str, Any]) -> str:
    """The title of a document version: an older version can have another title than the document now (review L7)."""
    return version.get("title") or asset["title"]


def describe_document(box: Toolbox, asset: dict[str, Any], version: dict[str, Any], text_length: int) -> dict[str, Any]:
    """What the model gets to read of a document: the start, the outline and the tables."""
    path = box.assets.document_path(asset, version)
    text = box.library.text(path)
    tables, outline, more = box.library.tables(path), box.library.outline(path), {}
    if len(outline) == MAX_OUTLINE:
        more = {"outline_note": told(f"These are the first {MAX_OUTLINE} headings.",
                                     When("read_document", "read_document with contents gives all, and with section the text of one."))}
    return {
        "document_id": reference(asset, version), "title": version_title(asset, version), "url": asset["origin"].get("url"),
        "characters": len(text), "parts": -(-len(text) // PART_CHARACTERS), "outline": outline, **more,
        "tables": [{**table, "header": table["header"][:12]} for table in tables[:40]],
        "start": text[:text_length],
    }


def web_address(wanted: Any) -> str:
    if not isinstance(wanted, str) or not re.match(r"^https?://\S+$", wanted.strip()) or len(wanted) > 2_000:
        raise ToolError("url must be the address of a web page, starting with https://.")
    return wanted.strip()


# A PDF that a model reads (plan §9): larger ones are for /library add. The time limit is that of a job.
MAX_PDF_PAGES = 100
PDF_SECONDS = 600


def too_many_pages(pages: int | None) -> str | None:
    if pages and pages > MAX_PDF_PAGES:
        return f"This PDF has {pages} pages, more than {MAX_PDF_PAGES}. Ask the user to add it with /library add."
    return None


def too_large(version: dict[str, Any]) -> str | None:
    """The size limit of a download, also for a document that /library add saved from the address (review L8)."""
    if (version.get("original_bytes") or 0) > MAX_PDF_BYTES:
        return f"This is larger than {MAX_PDF_BYTES // 1_000_000} MB. Ask the user to add it with /library add."
    return None


async def save_webpage(box: Toolbox, url: str, notify: Notify) -> tuple[dict[str, Any], dict[str, Any]]:
    """Downloads a web page or a PDF, converts it with Docling, and saves it in the library."""
    notify({"status": "Downloading the page…"})
    report("api_request", service="Web page", method="GET", url=url, parameters={})
    try:
        final, page, kind = await fetch_page(box.client, url, pdf=True)
    except DocumentError as error:
        report("api_response", service="Web page", error=str(error))
        raise ToolError(str(error)) from error
    report("api_response", service="Web page", status=200, bytes=len(page))
    origin = {"type": "web", "key": f"web:{url}", "url": url, **({"final_url": final} if final != url else {})}
    if kind == PDF_TYPE:
        return await save_pdf(box, origin, final, page, notify)
    notify({"status": "Converting the page with Docling…"})
    try:
        return await asyncio.to_thread(
            box.assets.add_document, origin, "", lambda target: {
                **convert_page(final, page, target), "url": final, "format": "html",
                "original_sha256": hashlib.sha256(page).hexdigest(), "original_bytes": len(page),
            },
        )
    except DocumentError as error:
        raise ToolError(str(error)) from error


async def save_pdf(box: Toolbox, origin: dict[str, Any], final: str, content: bytes,
                   notify: Notify) -> tuple[dict[str, Any], dict[str, Any]]:
    """A PDF from an address: converted in the worker with Docling's models, when they are installed."""
    why = pdf_models.missing()
    if why or box.worker is None:
        raise ToolError(f"{why or 'PDFs cannot be read here.'} Or ask the user to add it with /library add.")
    # The PDF waits in staging/ while it converts, and then goes to the trash: the DCLX keeps the original.
    folder = box.assets.stage_document()
    name = download_name(final, "")
    path = folder / (name if name.lower().endswith(".pdf") else f"{name}.pdf")
    try:
        path.write_bytes(content)
        pages = pdf_models.pdf_pages(path)
        if too_many_pages(pages):
            raise ToolError(too_many_pages(pages))
        notify({"status": f"Converting the PDF ({pages or 'unknown number of'} pages) with Docling…"})
        return await asyncio.to_thread(
            box.assets.add_document, origin, "", lambda target: {
                **box.worker.convert(path, "pdf", target, PDF_SECONDS), "url": final, "format": "pdf",
            },
        )
    except (ConversionFailed, WorkerStopped) as error:
        raise ToolError(str(error)) from error
    except DocumentError as error:
        raise ToolError(str(error)) from error
    finally:
        box.assets.discard_staged(folder, "read_")


async def read_webpage(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    url = web_address(arguments.get("url"))
    asset = await asyncio.to_thread(box.assets.find, f"web:{url}", "unstructured")
    saved = asset["versions"][-1] if asset else None
    if saved and (too_many_pages(saved.get("pages")) or too_large(saved)):
        # Also when /library add saved it: a model reads at most 100 pages and 50 MB.
        raise ToolError(too_many_pages(saved.get("pages")) or too_large(saved))
    if saved and arguments.get("refresh") is not True and age_of(saved["created"]) < FRESH_FOR:
        report_dataset("reused", asset, saved)
        content = await asyncio.to_thread(describe_document, box, asset, saved, 3_000)
        content["read"] = f"{age_text(saved['created'])}. Use refresh to read it again, if the user wants that."
        return content, f"“{asset['title']}”, read {age_text(saved['created'])}"
    asset, version = await save_webpage(box, url, notify)
    report_dataset("created" if version["number"] == 1 else "updated", asset, version)
    content = await asyncio.to_thread(describe_document, box, asset, version, 3_000)
    content["note"] = told("Saved in the library.",
                           When("read_document", "Use read_document for more text, to find a word, or to read a table."),
                           "Text from the web can be wrong or out of date.")
    return content, f"“{asset['title']}” saved in the library, {version['tables']} tables"


async def save_document_table(
    box: Toolbox, asset: dict[str, Any], version: dict[str, Any], number: int, title: str,
) -> tuple[dict[str, Any], dict[str, Any], list[list[Any]]]:
    """Saves a table of a document as a table of its own."""
    rows = await asyncio.to_thread(box.library.table, box.assets.document_path(asset, version), number)
    if len(rows) < 2:
        raise ToolError(f"Table {number} has no rows below its header.")
    return await save_rows(box, asset, version, rows, title, {"table": number})


async def save_rows(
    box: Toolbox, asset: dict[str, Any], version: dict[str, Any], rows: list[list[str]], title: str, about: Mapping[str, Any] = MappingProxyType({}),
) -> tuple[dict[str, Any], dict[str, Any], list[list[Any]]]:
    """Saves rows of a document, the first one being their header. about: the table that they are, if they are one."""
    columns, values = table_columns(rows)
    recipe = {"type": "extracted", **about, "inputs": [{"id": asset["id"], "version": version["number"], "title": asset["title"]}]}
    saved, saved_version = await asyncio.to_thread(
        box.assets.add_table, title, columns, checked_rows(columns, values), recipe,
        f"From {asset['origin'].get('url') or asset['title']}",
    )
    return saved, saved_version, values


def table_columns(rows: list[list[str]]) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    """Columns for the rows of a document table: numbers where nearly all values are numbers, and text."""
    header, body = rows[0], rows[1:]
    names: list[str] = []
    for index, name in enumerate(header, 1):
        name = (name.strip() or f"column {index}")[:100]
        while name.casefold() in {known.casefold() for known in names}:
            name = f"{name} ({index})"
        names.append(name)
    columns = []
    for index, name in enumerate(names):
        values = [row[index].strip() for row in body if index < len(row) and row[index].strip()]
        numeric = 0
        for value in values:
            try:
                float(value.replace(",", "").replace("−", "-").rstrip(" *"))
                numeric += 1
            except ValueError:
                pass
        columns.append({"name": name, "kind": "number" if values and numeric >= 0.9 * len(values) else "text"})
    cleaned = []
    for row in body:
        values = []
        for column, value in zip(columns, [*row, *[""] * len(columns)]):
            value = value.strip()
            if column["kind"] == "number" and value:
                try:
                    value = float(value.replace(",", "").replace("−", "-").rstrip(" *"))
                except ValueError:
                    value = None
            values.append(value or None)
        cleaned.append(values)
    return columns, cleaned


# The places of a part of the text that are named with it, and the words that each is shown with.
MAX_PLACES = 60
PLACE_WORDS = 24


def place_line(element: Element) -> str:
    """An element for a model: its place, its page, what it is, and its first words."""
    what = f"{element.kind} {element.number}" if element.number else element.kind.replace("_", " ")
    words = element.text[:PLACE_WORDS] + ("…" if len(element.text) > PLACE_WORDS else "")
    return f"{element.handle} p{element.page} {what}{f': {words}' if words else ''}"


def places_of(box: Toolbox, path: Path, start: int, end: int) -> list[str]:
    """The exact places that a part of the text comes from."""
    found = box.library.elements(path, start, end)
    left = len(found) - MAX_PLACES
    return [place_line(element) for element in found[:MAX_PLACES]] + ([f"and {left} more: use find to see the places around a word"] if left > 0 else [])


def describe_place(box: Toolbox, path: Path, wanted: Any) -> tuple[dict[str, Any], str]:
    """One element as the document has it, with where it is: what a place such as e12 or e40:r3c2 stands for."""
    index = box.library.index(path)
    element, cell = index.at(wanted)
    content: dict[str, Any] = {"place": wanted.strip(), "kind": element.kind, "page": element.page}
    if section := index.section_of(element):
        content["section"] = section
    if element.number:
        content[element.kind] = element.number
    if cell:
        content |= {"kind": "cell", "text": cell.text, "row": cell.row, "column": cell.column,
                    "headers": [header.text for header in index.headers(element, cell)]}
        return content, f"Row {cell.row}, column {cell.column} on page {element.page}"
    if element.kind == "table":
        content["note"] = f"Name a cell as {element.handle}:r2c1 (row 2, column 1), or read it with table."
    else:
        content["text"] = element.text[:PART_CHARACTERS]
        if len(element.text) > PART_CHARACTERS:
            content["note"] = f"These are the first {PART_CHARACTERS} of {len(element.text)} characters."
    return content, f"{element.kind.replace('_', ' ').capitalize()} on page {element.page}"


async def read_document(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    found = box.assets.resolve(arguments.get("document"), "unstructured")
    if not found:
        raise ToolError(told("There is no document with this document_id.", When("list_assets", "Use list_assets to see them.")))
    asset, version = found
    path = box.assets.document_path(asset, version)
    report_dataset("used", asset, version)
    try:
        if arguments.get("place") is not None:
            content, summary = await asyncio.to_thread(describe_place, box, path, arguments["place"])
            return {"document_id": reference(asset, version), **content}, summary
        if arguments.get("contents") is not None:
            found = await asyncio.to_thread(box.library.contents, path)
            if not found:
                return {"document_id": reference(asset, version), "headings": 0, "note": "This document has no headings."}, "No headings"
            page, pages = arguments["contents"], -(-len(found) // PAGE_HEADINGS)
            if type(page) is not int or not 1 <= page <= pages:
                raise ToolError(f"contents is a page of the contents, from 1 to {pages}.")
            shown = found[(page - 1) * PAGE_HEADINGS:page * PAGE_HEADINGS]
            return {"document_id": reference(asset, version), "headings": len(found), "page": page, "pages": pages,
                    "contents": contents_lines(shown)}, f"{len(found):,} headings"
        if arguments.get("section") is not None:
            wanted = str(arguments["section"]).strip()
            found = await asyncio.to_thread(box.library.contents, path)
            heading = next((each for each in found if each["place"] == wanted), None)
            if not heading:
                raise ToolError("section is the place of a heading, such as e40, from contents.")
            section = await asyncio.to_thread(box.library.section, path, heading["heading"])
            parts, part = max(1, -(-len(section["text"]) // PART_CHARACTERS)), arguments.get("part") or 1
            if type(part) is not int or not 1 <= part <= parts:
                raise ToolError(f"part must be from 1 to {parts}.")
            return {"document_id": reference(asset, version), "section": section["title"], "place": wanted, "page": section["page"], "part": part,
                    "parts": parts, "text": section["text"][(part - 1) * PART_CHARACTERS:part * PART_CHARACTERS]}, f"“{section['title'][:80]}”"
        if arguments.get("picture") is not None:
            number = arguments["picture"]
            if type(number) is not int:
                raise ToolError("picture must be the number of a picture, such as 2, from a [Picture 2] line of the text.")
            found_picture = await asyncio.to_thread(box.library.picture, path, number)
            if data := found_picture.pop("data", None):
                found_picture["data"] = {"header": data[0], "rows": data[1:MAX_TABLE_PREVIEW_ROWS + 1], "total_rows": len(data) - 1,
                                         "note": "A model measured these in the image: they are not printed in the document."}
                if arguments.get("save_as"):
                    saved, saved_version, _ = await save_rows(box, asset, version, data, text_argument(arguments, "save_as"))
                    report_dataset("created", saved, saved_version)
                    found_picture["table"] = describe_table_for_model(saved, saved_version)
            elif arguments.get("save_as"):
                raise ToolError(f"Picture {number} has no data to save.")
            return {"document_id": reference(asset, version), "picture": number, **found_picture}, f"Picture {number}"
        if arguments.get("table") is not None:
            number = arguments["table"]
            if type(number) is not int:
                raise ToolError("table must be the number of a table, such as 2.")
            rows = await asyncio.to_thread(box.library.table, path, number)
            if not arguments.get("save_as"):
                content = {"table": number, "header": rows[0], "rows": rows[1:MAX_TABLE_PREVIEW_ROWS + 1], "total_rows": len(rows) - 1}
                if len(rows) - 1 > MAX_TABLE_PREVIEW_ROWS:
                    content["note"] = told(f"These are the first {MAX_TABLE_PREVIEW_ROWS} rows.",
                                           When("read_document.save_as", "Use save_as to save the whole table."))
                return content, f"Table {number}: {count_rows(len(rows) - 1)}"
            saved, saved_version, values = await save_document_table(box, asset, version, number, text_argument(arguments, "save_as"))
            report_dataset("created", saved, saved_version)
            content = {**describe_table_for_model(saved, saved_version), "first_rows": values[:10],
                       "note": told("Check the columns: cells that span rows or have notes may need cleaning.",
                                    When("query_tables.replaces", "query_tables can do that, with replaces."))}
            return content, f"“{saved['title']}” saved, {count_rows(saved_version['rows'])}"
        text = await asyncio.to_thread(box.library.text, path)
        if arguments.get("find"):
            found_text = passages(text, text_argument(arguments, "find"))
            places = [await asyncio.to_thread(places_of, box, path, start, end) for _, start, end in found_text]
            return {
                "document_id": reference(asset, version), "passages": [passage for passage, _, _ in found_text],
                **({"places": places} if any(places) else {}),
            }, f"{len(found_text)} passages found"
        part = arguments.get("part") or 1
        parts = -(-len(text) // PART_CHARACTERS)
        if type(part) is not int or not 1 <= part <= max(1, parts):
            raise ToolError(f"part must be from 1 to {parts}.")
        start = (part - 1) * PART_CHARACTERS
        places = await asyncio.to_thread(places_of, box, path, start, start + PART_CHARACTERS)
        return {
            "document_id": reference(asset, version), "part": part, "parts": parts, "text": text[start:start + PART_CHARACTERS],
            **({"places": places} if places else {}),
        }, f"Part {part} of {parts}"
    except (DocumentError, Unreadable) as error:
        raise ToolError(str(error)) from error


def wanted_collection(box: Toolbox, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """The collection that a tool names: collection_id, a whole UUID found exactly, or collection, a name. Not both.
    A collection_id that is not there fails, and is never looked up as a name (plan of the chat's screen context, §9.1).
    None when neither is given. Call it outside the event loop."""
    name, wanted_id = arguments.get("collection"), arguments.get("collection_id")
    if name is not None and wanted_id is not None:
        raise ToolError("Give collection (a name) or collection_id, not both.")
    if wanted_id is not None:
        if not isinstance(wanted_id, str) or not FULL_ID.fullmatch(wanted_id.strip().lower()):
            raise ToolError(told("collection_id is the whole UUID of a collection.", When("list_collections", "list_collections gives it.")))
        found = box.collections.live(wanted_id.strip().lower())
        if found is None:
            raise ToolError(told("There is no collection with this collection_id.", When("list_collections", "Use list_collections to see them.")))
        return found
    if name is None:
        return None
    if not isinstance(name, str) or not name.strip():
        raise ToolError(told("collection is the name of a collection.", When("list_collections", "Use list_collections to see them.")))
    try:
        return box.collections.read(html.unescape(name))
    except AppError as error:
        raise ToolError(told(str(error), When("list_collections", "Use list_collections to see them."))) from error


async def list_assets(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """The latest tables and documents, 40 of each at a time; or only those of a collection. A cursor gives the
    next page of one kind (Astra's review, S4)."""
    cursor, kind = arguments.get("cursor"), arguments.get("kind")
    if kind not in (None, "tables", "documents"):
        raise ToolError("kind is tables or documents.")
    if cursor is not None and (not isinstance(cursor, str) or not kind):
        raise ToolError("With cursor, give kind: tables or documents, as the note of the last answer says.")
    chosen = await asyncio.to_thread(wanted_collection, box, arguments)
    kinds = [kind] if kind else ["tables", "documents"]
    found = {}
    for name in kinds:
        found[name] = await asyncio.to_thread(
            box.assets.list_page, "structured" if name == "tables" else "unstructured", cursor, MAX_LISTED_ASSETS,
            chosen["id"] if chosen else None)
    content: dict[str, Any] = {}
    if "tables" in found:
        content["tables"] = [{
            **describe_table_for_model(asset, asset["versions"][-1]), "saved": age_text(asset["versions"][-1]["created"]),
            **({"collections": [item["name"] for item in asset["collections"]]} if asset["collections"] else {}),
        } for asset in found["tables"]["assets"]]
    if "documents" in found:
        content["documents"] = [{
            "document_id": reference(asset, asset["versions"][-1]), "title": asset["title"],
            "url": asset["origin"].get("url"), "tables": asset["versions"][-1].get("tables"),
            "saved": age_text(asset["versions"][-1]["created"]),
            **({"collections": [item["name"] for item in asset["collections"]]} if asset["collections"] else {}),
            **({"metadata": metadata_for_model(asset["metadata"])} if asset.get("metadata") else {}),
        } for asset in found["documents"]["assets"]]
    if chosen:
        content["collection"] = {"collection_id": chosen["id"], "name": chosen["name"], "description": chosen["description"],
                                 "topics": chosen["topics"]}
    # A cursor belongs to its list: the next page of a collection needs the same collection (Codex's review, R4).
    scope = f", collection_id {chosen['id']}" if chosen else ""
    notes = [
        told(f"There are more {name}:", When("list_assets", f"call list_assets with kind {name}{scope} and cursor {page['next_cursor']}."))
        for name, page in found.items() if page["has_more"]
    ]
    if notes:
        content["note"] = " ".join(notes)
    counts = [f"{len(page['assets'])} {name}" for name, page in found.items()]
    return content, " and ".join(counts) + (f" in “{chosen['name']}”" if chosen else "")


async def list_collections(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """Read only: the collections, with their descriptions, topics and the number of members."""
    cursor, topic = arguments.get("cursor"), arguments.get("topic")
    if cursor is not None and not isinstance(cursor, str):
        raise ToolError("cursor is the cursor from the note of the last answer.")
    try:
        page = await asyncio.to_thread(box.collections.list_page, cursor, MAX_LISTED_ASSETS, topic)
    except AppError as error:
        raise ToolError(str(error)) from error
    content: dict[str, Any] = {"collections": [{
        "collection_id": found["id"], "name": found["name"], "description": found["description"],
        "topics": found["topics"],
        "documents": found["documents"], "tables": found["tables"],
    } for found in page["collections"]]}
    if page["has_more"]:
        content["note"] = told("There are more:", When("list_collections", f"call list_collections with cursor {page['next_cursor']}."))
    return content, f"{len(page['collections'])} {'collection' if len(page['collections']) == 1 else 'collections'}"


async def propose_collection_description(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """Writes nothing: the chat shows the draft with Save and Cancel, and only Save makes a new version."""
    current = await asyncio.to_thread(wanted_collection, box, arguments)
    if current is None:
        raise ToolError("Give collection_id, or collection: the name of a collection.")
    try:
        description = checked_description(arguments.get("description"))
        topics = checked_topics(arguments.get("topics")) if arguments.get("topics") is not None else current["topics"]
    except AppError as error:
        raise ToolError(str(error)) from error
    if not description:
        raise ToolError("Write a short description of the collection.")
    proposal = {"collection": current["id"], "name": current["name"], "description": description, "topics": topics}
    return {
        "proposal": proposal, "current": {"description": current["description"], "topics": current["topics"]},
        "note": "Shown to the user with Save and Cancel. Nothing is saved until the user clicks Save.",
    }, f"A description of “{current['name']}”, to save or cancel"


MAX_LISTED_JOBS = 20


# What a model reads of a failed item: a fixed text for each code, never the text of an error, which can hold a
# path, an address or a key (review L5). The user sees the whole reason in /jobs.
MODEL_REASONS = {
    "changed": "The file's size or content changed after the scan.",
    "gone": "The file or its download is not there any more.",
    "stopped": "Stopped.",
    "first_copy_failed": "Its first copy in this job was not added.",
    "in_trash": "Its document went to the trash after the scan.",
    "no_converter": "No converter in the app can read it.",
    "model_changed": "The weights of the model changed since the overview.",
    "no_model": "The job's model can't run: its engine could not be installed, or its weights are missing.",
    "docling": "Docling could not convert this file.",
    "docling_serve": "Docling Serve could not convert this file.",
    "worker_stopped": "The converter stopped while it converted this file.",
    "worker_mixup": "The converter's answer was not for this file.",
    "partial": "The result was not complete, so it was not saved.",
    "service_off": "Docling Serve is off, or its address is not approved.",
    "service_unreachable": "Docling Serve could not be reached.",
    "service_changed": "Docling Serve's address changed after the overview. The file was not sent.",
    "service_unapproved": "The job has no approved address of Docling Serve. The file was not sent.",
    "service_sending": "Docling Serve may have the file. Retry may duplicate a conversion.",
    "error": "The app had an error with this item.",
    "left_collection": "It left the collection after Start.",
    "withdrawn": "A result that it was read from was left out after Start.",
    "excluded": "It is not a document to read.",
    "nothing_to_do": "There was nothing to do for it.",
    "unreadable": "The document could not be read.",
    "tries": "It was asked for as often as approved, without an answer to use.",
    "no_calls_left": "All approved requests were sent.",
    "invalid": "The model gave no answer that can be used.",
    "too_large": "It is longer than one request may be.",
    "refused": "The model's server refused the request.",
    "unreachable": "The model's server could not be reached.",
    "server_error": "The model's server had an error.",
    "timeout": "The model took too long to answer.",
    "rate_limited": "The model's server asked to wait.",
    "deadline": "It took longer than one document may.",
    "not_saved": "Its result could not be saved.",
}
OTHER_REASON = "It failed. The user can see why in /jobs."
# The messages of a job that the app writes itself. Any other message can hold a path.
MODEL_MESSAGES = re.compile(r"Nothing to do\.|Cancelled\.|Not started within 24 hours\.|Scanning… [\d,]+ (?:files?|documents?(?: of [\d,]+)?)")
MORE = re.compile(r"(.*?)( and \d+ more)?")


def title_for_model(kind: str, title: str) -> str:
    """The title of a library_add job is what was typed: paths and addresses, and maybe "and 2 more". Only the
    last name of the first one is kept. Other kinds name documents."""
    if kind != "library_add":
        return title
    first, more = MORE.fullmatch(title).groups()
    return last_name(first) + (more or "")


def message_for_model(job: dict[str, Any]) -> str | None:
    message = job["message"]
    if message is None or MODEL_MESSAGES.fullmatch(message):
        return message
    return "The scan failed. The user can see why in /jobs." if job["state"] == "failed" else "The user can see it in /jobs."


def job_for_model(job: dict[str, Any]) -> dict[str, Any]:
    """What a model sees of a job: counts and states, and names without the folders they are in."""
    counts = job["counts"]
    return {
        "job": job["number"], "job_id": job.get("id"), "name": job.get("name"),
        "kind": job["kind"], "title": title_for_model(job["kind"], job["title"]),
        "state": job["state"].replace("_", " "),
        "items": job["total"], "done": counts.get("done", 0), "failed": counts.get("failed", 0),
        "to_review": counts.get("needs_review", 0), "skipped": counts.get("skipped", 0),
        "waiting": counts.get("waiting", 0) + counts.get("retry_wait", 0) + counts.get("planned", 0),
        "running": counts.get("running", 0), "minutes_left": max(1, round(job["seconds_left"] / 60)) if job["seconds_left"] else None,
        "message": message_for_model(job), "started": age_text(job["started"]) if job["started"] else None,
        **steps_for_model(job),
    }


def steps_for_model(job: dict[str, Any]) -> dict[str, Any]:
    """The steps of a job that counts them, with the same numbers as the views."""
    progress = job.get("progress")
    if not progress or progress["unit"] != "steps" or not job["started"]:
        return {}
    return {
        "steps_done": progress["done"], "steps": progress["total"], "seconds_left": job["seconds_left"],
        "stages": [{"stage": each["title"], "done": each["done"], "of": each["total"], "unit": each["unit"][1]}
                   for each in progress["stages"]],
        **({"waits_because": progress["wait_reason"]} if progress["wait_reason"] else {}),
        **({"results": progress["results"]["states"], "documents_to_review": progress["results"]["documents_to_review"]}
           if progress.get("results") else {}),
        **made_for_model(progress),
    }


def made_for_model(progress: dict[str, Any]) -> dict[str, Any]:
    """What a job made of many documents, or why it made nothing yet."""
    made, gap = progress.get("output"), progress.get("gap")
    return {
        **({"made": {"outcome": made["outcome"].replace("_", " "), **({"id": made["reference"], "kind": made["kind"], "title": made["title"]}
                                                                      if "reference" in made else {})}} if made else {}),
        **({"waits_for_the_user": f"{gap['documents']} documents could not be read, so nothing was written. In Jobs, the user can retry them "
                                  "or write without them."} if gap else {}),
    }


MAX_LISTED_ITEMS = 100


def found_job(box: Toolbox, reference: Any) -> int:
    """The number of a job that the model names: its number, its UUID, or the first 8 characters of its UUID."""
    if box.jobs is None:
        raise ToolError("Background jobs are not available.")
    try:
        number = box.jobs.find(reference)
        box.jobs.read(number)
        return number
    except AppError as error:
        raise ToolError(told(str(error), When("list_jobs", "list_jobs shows the jobs."))) from error


def item_for_model(item: dict[str, Any], every: bool) -> dict[str, Any]:
    """An item of a job: its name and why it failed; with every, also its state and the document it made. Never a
    path: the reason is a fixed text for each kind of failure."""
    name = item.get("name") or f"item {item['ordinal']}"
    reason = MODEL_REASONS.get(item.get("code"), OTHER_REASON)
    if not every:
        return {"name": name, "reason": reason}
    return {
        "name": name, "state": item["state"].replace("_", " "),
        **({"document_id": item["asset"]} if item.get("asset") else {}),
        **({"reason": reason} if item["state"] in ("failed", "needs_review") or
           (item["state"] == "skipped" and item.get("code") in MODEL_REASONS) else {}),
    }


async def list_jobs(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """Read only: the jobs and their counts, or the items of one job. Never paths or keys."""
    if box.jobs is None:
        raise ToolError("Background jobs are not available.")
    kind, reference = arguments.get("kind"), arguments.get("job")
    cursor = arguments.get("cursor")
    if cursor is not None and not isinstance(cursor, str):
        raise ToolError("cursor is the cursor from the note of the last answer.")
    if reference is not None:
        number = await asyncio.to_thread(found_job, box, reference)
        which = arguments.get("items") or "failed"
        if which not in ("failed", "all"):
            raise ToolError("items is failed or all.")
        job = await asyncio.to_thread(box.jobs.read, number)
        describe = getattr(box.jobs.kinds.get(job["kind"]), "describe_items", None)
        page = await asyncio.to_thread(box.jobs.items_page, number, "failed" if which == "failed" else None, cursor,
                                       MAX_LISTED_ITEMS, describe)
        items = [item_for_model(item, which == "all") for item in page["items"]]
        content = {**job_for_model(job), f"{which}_items": items}
        if page["has_more"]:
            content["note"] = told("There are more items:", When("list_jobs", f"call list_jobs with job {job['id']}, items {which} and "
                                                                                f"cursor {page['next_cursor']}."))
        return content, f"Job #{number}: {job['state'].replace('_', ' ')}"
    if kind is not None and not isinstance(kind, str):
        raise ToolError("kind is the kind of job, such as library_add.")
    state = arguments.get("state") or None
    page = await asyncio.to_thread(box.jobs.list_page, kind or None, cursor, MAX_LISTED_JOBS, False, state)
    content = {"jobs": [job_for_model(job) for job in page["jobs"]]}
    if page["has_more"]:
        same = "".join(f", {name} {value}" for name, value in (("kind", kind), ("state", state)) if value)
        content["note"] = told("There are older jobs:", When("list_jobs", f"call list_jobs with the same filters{same} and cursor "
                                                                                f"{page['next_cursor']}."))
    return content, f"{len(page['jobs'])} {'job' if len(page['jobs']) == 1 else 'jobs'}"


# An ID that the user gives in the chat: a UUID, its first 8 characters or more, maybe with a version (_v2).
ID_TEXT = re.compile(r"([0-9a-f]{8}(?:-[0-9a-f-]{0,28})?)(?:_v(\d+))?")


def identified(box: Toolbox, wanted: str) -> list[dict[str, Any]]:
    """Everything whose ID starts with wanted: jobs, collections, documents, tables and sessions."""
    text = wanted.strip().lower().lstrip("#")
    if text.isdigit() and len(text) <= 7 and box.jobs is not None:
        try:
            return [job_found(box.jobs.read(int(text)))]
        except AppError:
            return []
    match = ID_TEXT.fullmatch(text)
    if not match:
        raise ToolError(told("Give an ID such as c43bdddd-5e7a-4658-922d-10217bae6968, its first 8 characters, a reference "
                             "such as 3f0c1a2b_v1, or a job number such as #3.",
                             When("list_assets", "To find the ID of a document or a table by its name, use list_assets.")))
    start, version = match[1], int(match[2]) if match[2] else None
    span = (start, start + "~")
    found: list[dict[str, Any]] = []
    with box.assets.catalogue.reading() as db:
        jobs = [row[0] for row in db.execute("SELECT job_no FROM jobs WHERE job_id >= ? AND job_id < ? LIMIT 5", span)]
        collections = [row[0] for row in db.execute(
            "SELECT collection_id FROM collections WHERE collection_id >= ? AND collection_id < ? LIMIT 5", span)]
        assets = [row[0] for row in db.execute(
            "SELECT asset_id FROM assets WHERE asset_id >= ? AND asset_id < ? LIMIT 5", span)]
        sessions = db.execute("SELECT session_id, title, created FROM sessions WHERE session_id >= ? AND session_id < ? "
                              "LIMIT 5", span).fetchall()
    if box.jobs is not None:
        found += [job_found(box.jobs.read(job_no)) for job_no in jobs]
    for collection_id in collections:
        collection = box.collections.live(collection_id) if box.collections else None
        if collection:
            found.append({"kind": "collection", "collection_id": collection["id"], "name": collection["name"],
                          "documents": collection["documents"], "tables": collection["tables"],
                          **use(When("list_assets", "list_assets with collection_id for its members."),
                                When("propose_collection_change", "propose_collection_change to add or remove members."))})
    for asset_id in assets:
        found.append(asset_found(box, asset_id, version))
    found += [{"kind": "session", "session_id": row["session_id"], "title": row["title"], "started": row["created"]}
              for row in sessions]
    return found


def use(*parts: When) -> dict[str, str]:
    """What to do next with something that was found, if this question can."""
    text = told(*parts)
    return {"use": text} if text else {}


def job_found(job: dict[str, Any]) -> dict[str, Any]:
    about = job_for_model(job)
    return {"kind": "job", "job_kind": about.pop("kind"), **about,
            **use(When("list_jobs", "list_jobs with job and items all for the documents that it made."),
                  When("propose_collection_change", "propose_collection_change with job to put them in a collection."))}


def asset_found(box: Toolbox, asset_id: str, version: int | None) -> dict[str, Any]:
    with box.assets.catalogue.reading() as db:
        row = db.execute("SELECT kind, state, origin_type, current_number FROM assets WHERE asset_id = ?",
                         (asset_id,)).fetchone()
    asset = box.assets.read(asset_id)
    number = version or row["current_number"]
    table = row["kind"] == "table"
    reference_text = f"{asset_id[:8]}_v{number}"
    if row["state"] != "live" or asset is None:
        return {"kind": "table" if table else "document", "asset_uuid": asset_id, "state": "in the trash"}
    if row["origin_type"] == "collection":
        return {"kind": "collection description", "document_id": reference_text, "title": asset["title"],
                **use(When("read_document", "read_document"))}
    if table:
        return {"kind": "table", "asset_id": reference_text, "title": asset["title"],
                **use(When("query_tables", "query_tables"))}
    return {"kind": "document", "document_id": reference_text, "title": asset["title"],
            **({"collections": [item["name"] for item in asset["collections"]]} if asset["collections"] else {}),
            **({"metadata": metadata_for_model(asset["metadata"])} if asset.get("metadata") else {}),
            **use(When("read_document", "read_document to read it."),
                  When("edit_document_metadata", "edit_document_metadata to change its title or metadata."))}


async def identify(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """Read only: what an ID that the user gave stands for."""
    wanted = arguments.get("id")
    if not isinstance(wanted, str) or not wanted.strip():
        raise ToolError("Give the ID, such as c43bdddd-5e7a-4658-922d-10217bae6968.")
    found = await asyncio.to_thread(identified, box, wanted)
    if not found:
        return {"id": wanted, "found": [], "note": "No job, collection, document, table or session has this ID."}, \
            "Nothing has this ID"
    content: dict[str, Any] = {"id": wanted, "found": found}
    if len(found) > 1:
        content["note"] = "More than one thing starts with this ID: ask the user which one, or for more of the ID."
    return content, ", ".join(item["kind"] for item in found)


async def edit_document_metadata(box: Toolbox, arguments: dict[str, Any], _notify: Notify, question: Question | None = None,
                                 _call_id: str | None = None) -> Outcome:
    """Sets or removes the title and metadata of documents. Never their content: no version or file changes. In an answer
    of the chat they are only tried here, and save_edits saves them when it ends."""
    edits = arguments.get("documents")
    if not isinstance(edits, list) or not edits or not all(isinstance(edit, dict) for edit in edits):
        raise ToolError("documents is a list of {document, set, remove}.")
    if len(edits) > document_metadata.MOST_DOCUMENTS:
        raise ToolError(f"Change at most {document_metadata.MOST_DOCUMENTS} documents at a time.")

    if question:
        tried = await asyncio.to_thread(document_metadata.rehearse, box.assets.catalogue, question.edits, edits)
        question.edits.extend(result for result in tried if isinstance(result, dict) and result["changes"])
        done = await asyncio.to_thread(lambda: [edit_result(box, edit, result) for edit, result in zip(edits, tried, strict=True)])
    else:
        done = await asyncio.to_thread(direct_edits, box, edits)
    changed = [item for item in done if item.get("changes")]
    failed = [item for item in done if "error" in item]
    if failed and not changed and len(failed) == len(done):
        raise ToolError("; ".join(f"{item['document']}: {item['error']}" for item in failed))
    count = len(changed)
    summary = f"{'Changes' if question else 'Changed'} {count} {'document' if count == 1 else 'documents'}" if count else "Nothing changed"
    note = "Only the title and metadata change, never the content. "
    note += ("Other tools show the old values until this answer finishes. Stopping or preparing a job discards the edits. "
             "Newer edits to the same fields are preserved.") if question else "The library shows them at once."
    return {"documents": done, "note": note}, \
        summary + (" when the answer ends" if question and count else "") + (f", {len(failed)} failed" if failed else "")


def edit_result(box: Toolbox, edit: dict[str, Any], outcome: dict[str, Any] | AppError) -> dict[str, Any]:
    """What an edit changed, or why it could not, for the model."""
    if isinstance(outcome, AppError):
        return {"document": edit.get("document"), "error": str(outcome)}
    asset = box.assets.read(outcome["id"])
    return {"document_id": reference(asset, asset["versions"][-1]) if asset else outcome["id"][:8],
            "title": outcome["title"], "changes": outcome["changes"]}


def save_edits(box: Toolbox, edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Save the rehearsed changes of a finished answer, checking for conflicts in the same transaction."""
    results = box.assets.catalogue.write(lambda db: document_metadata.replay(db, edits))
    return [edit_result(box, {"document": edit["id"]}, result) for edit, result in zip(edits, results, strict=True)]


def direct_edits(box: Toolbox, edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Saves changes of titles and metadata, each by itself: one that fails doesn't stop the others."""
    done = []
    for edit in edits:
        try:
            outcome = document_metadata.change(box.assets.catalogue, edit.get("document"), edit.get("set"), edit.get("remove"))
        except AppError as error:
            outcome = error
        done.append(edit_result(box, edit, outcome))
    return done


def metadata_for_model(metadata: dict[str, Any]) -> dict[str, Any]:
    """The metadata of a document in a list: a list of references, which can be long, as its count."""
    if "references" not in metadata:
        return metadata
    return {**{field: value for field, value in metadata.items() if field != "references"},
            "references": f"{len(metadata['references'])} references"}


# The JSON schema of each kind of metadata field.
METADATA_TYPES = {
    document_metadata.TEXT: {"type": "string"}, document_metadata.YEAR: {"type": "integer"},
    document_metadata.LIST: {"type": "array", "items": {"type": "string"}},
    document_metadata.CHOICE: {"type": "string", "enum": list(document_metadata.ENTRY_TYPES)},
    document_metadata.AUTHORS: {"type": "array", "items": {
        "type": "object", "required": ["last_name"],
        "properties": {
            "last_name": {"type": "string", "description": "The family name, or the name of a group"},
            "first_name": {"type": "string", "description": "The given names, or the initials, as written"},
            "orcid": {"type": "string", "description": "Such as 0000-0002-1825-0097"},
            "affiliations": {"type": "array", "items": {"type": "string"},
                             "description": "The affiliations of this author, each in full, as written"},
            "equal_contribution": {"type": "boolean"}, "corresponding": {"type": "boolean"},
        },
    }},
}


# What each action of a job does, and the states in which it can.
JOB_ACTIONS = {
    "start": ("Start", ("waiting_for_start",), "It can start only when it waits for Start, after its scan."),
    "cancel": ("Cancel", ("scanning", "waiting_for_start"), "Only a job that has not started can be cancelled: "
                                                           "stop it instead."),
    "stop": ("Stop", ("running",), "Only a running job can be stopped."),
    "resume": ("Resume", ("stopped",), "Only a stopped job can be resumed."),
    "retry": ("Retry", None, "Only the failed items, and those to review, of a job that has started can be retried."),
}


async def propose_job_action(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """Changes nothing: the chat shows the job with a button for the action, and Cancel."""
    action = arguments.get("action")
    if action not in JOB_ACTIONS:
        raise ToolError(f"action is one of {', '.join(JOB_ACTIONS)}.")
    number = await asyncio.to_thread(found_job, box, arguments.get("job"))
    job = await asyncio.to_thread(box.jobs.read, number)
    verb, states, refusal = JOB_ACTIONS[action]
    counts = job["counts"]
    again = counts.get("failed", 0) + counts.get("needs_review", 0)
    possible = (again and job["state"] not in ("scanning", "waiting_for_start", "dry_run", "cancelled")
                if action == "retry" else job["state"] in states)
    about = job_for_model(job)
    if not possible:
        raise ToolError(f"Job #{number} is {about['state']}. {refusal}")
    name = job.get("name") or about["title"]
    detail = {"start": f"{about['items']} items", "retry": f"{again} item{'' if again == 1 else 's'}",
              "resume": f"{counts.get('stopped', 0)} stopped items"}.get(action)
    proposal = {"job": number, "job_id": job["id"], "name": name, "action": action, "verb": verb,
                "revision": job["revision"], "detail": detail,
                # The user must see the whole overview first, or what Retry may send.
                **({"look_first": True} if job.get("look_first") and action in ("start", "retry") else {})}
    return {
        "job_proposal": proposal, "job_state": about["state"],
        "note": "Shown to the user with a button and Cancel. Nothing changes until the user clicks it.",
    }, f"{verb} job #{number}{f' ({detail})' if detail else ''}"


# What a model may give for a job. The Jobs form can also choose models (analysis_operations.checked), which the chat
# never does: the user chooses them in /model.
JOB_ARGUMENTS = ("scope", "operation", "options", "parts", "dry_run")


async def prepare_analysis_job(box: Toolbox, arguments: dict[str, Any], _notify: Notify, question: Question | None,
                               call_id: str | None) -> Outcome:
    """Makes a job that scans and then waits for Start. The app shows its overview in the chat."""
    if box.jobs is None or question is None:
        raise ToolError("Background jobs are not available.")
    analysis_operations.only(arguments, "The request", JOB_ARGUMENTS)
    scope = arguments.get("scope")
    if isinstance(scope, dict) and analysis_operations.RESULTS in scope:
        # Its revision is for the form, which showed the results.
        analysis_operations.only(scope[analysis_operations.RESULTS], "results", ("job",))
    if isinstance(scope, dict) and "on_screen" in scope:
        if scope != {"on_screen": True}:
            raise ToolError("on_screen is true, with nothing else in the scope.")
        # The app knows what is on screen. A model that copies an ID can copy the wrong one.
        if "collection_id" in question.subject:
            scope = {"collection_id": question.subject["collection_id"]}
        elif "document" in question.subject:
            scope = {"documents": [question.subject["document"]]}
        else:
            raise ToolError("No collection or document was on screen when the user asked. Ask the user which one they mean.")
        arguments = {**arguments, "scope": scope}
    number = await asyncio.to_thread(partial(
        box.analysis.prepare, box.jobs, arguments, "chat", question.request_id, question.session, call_id, question.model,
        on_screen=question.subject, requester=question.agent))
    job = await asyncio.to_thread(box.jobs.read, number)
    return {
        "prepared_job": {"job": number, "job_id": job["id"]}, "operation": arguments.get("operation"),
        "state": job["state"].replace("_", " "),
        **({"not_on_screen": other} if (other := box.analysis.elsewhere(number)) else {}),
        "note": "The chat shows the overview of the job, with Start and Cancel, as soon as the documents are scanned. "
                "Nothing is read by a model and nothing changes until the user clicks Start. Say in one sentence what "
                "the job will do, and don't do its work yourself.",
    }, f"Job #{number}: {job['title']}"


async def prepare_agent_task(box: Toolbox, arguments: dict[str, Any], _notify: Notify, question: Question | None,
                             call_id: str | None) -> Outcome:
    """Makes a task for an agent that works by itself, after the user's Start. The app shows its overview in the chat."""
    if box.jobs is None or question is None:
        raise ToolError("Background jobs are not available.")
    number = await asyncio.to_thread(partial(
        box.tasks.prepare, box.jobs, arguments, "chat", question.request_id, question.session, call_id, question.model, question.permissions,
        question.agent))
    job = await asyncio.to_thread(box.jobs.read, number)
    return {
        "prepared_job": {"job": number, "job_id": job["id"]}, "done_by": job["overview"]["agent"]["title"],
        # So that it tells the user what this agent does, and not what another one would.
        "what_it_does": job["overview"]["lines"][0], "state": job["state"].replace("_", " "),
        "note": "The chat shows the overview of the job, with Start and Cancel. Nothing is looked up until the user clicks Start. Say in one "
                "sentence what the job will do, and don't do its work yourself.",
    }, f"Job #{number}: {job['title']}"


def task_properties(box: Toolbox, allowed: Permissions | None) -> dict[str, Any]:
    """What prepare_agent_task takes. Who does it is only there when two can: else there is nothing to choose."""
    from earth_explorer import agent_tasks

    texts = {"type": "string"}
    able = agent_tasks.choices(agent_tasks.COMPARE_REGIONS, box, allowed)
    chosen = {"agent": {
        "type": "string", "enum": [each.agent for each in able],
        "description": "Who does it, only together with table. Looking things up takes longer and sends the regions to other services, so choose it only when the "
        "user wants to know what the map has, or what the table misses. " + " ".join(f"{each.agent}: {each.about}" for each in able)
        + f" Leave it out when it makes no difference to the user: {able[0].agent} does it then. Ask first when it does, and you can't tell",
    }} if len(able) > 1 else {}
    return {
        "subject": {**texts, "description": "The kind of place, in the plural, such as 'geothermal power plants'"},
        "regions": {"type": "array", "items": texts, "description": "2 to 4 regions with a border, such as ['Iceland', 'Tuscany, Italy']"},
        "table": {**texts, "description": "The asset_id of a saved table with such places and their positions, when the user has one"},
        "title": {**texts, "description": "A name for the table that it makes, when the user gives one"},
        "no_lookups": {"type": "boolean", "description": "true when the user says that only the saved table may be used, or that nothing may be looked up"},
        **chosen,
    }


def analysis_properties(_box: Toolbox, allowed: Permissions | None) -> dict[str, Any]:
    """What prepare_analysis_job takes, with the operations of this version that the question may prepare."""
    offered = [each for each in analysis_operations.OPERATIONS.values() if allowed is None or allowed.prepares(each.name)]
    using = [each.name for each in offered if analysis_operations.RESULTS in each.scopes]
    options: dict[str, Any] = {}
    texts = {"type": "string"}
    kinds = {
        "labels": {"type": "array", "items": {"type": "object", "properties": {"name": texts, "means": texts}, "required": ["name", "means"]}},
        "words": {"type": "array", "items": texts},
        "columns": {"type": "array", "items": {"type": "object", "required": ["name", "type"], "properties": {
            "name": texts, "type": {"type": "string", "enum": list(analysis_operations.TYPES)},
            "unit": {"type": "string", "description": "Of a number, such as % or m"},
            "means": {"type": "string", "description": "What belongs in it"},
            "required": {"type": "boolean", "description": "true for a value that a row can't miss"}}}},
    }
    for operation in offered:
        for name, option in operation.options.items():
            among = f"; one of {', '.join(option.choices)}" if option.kind == "choice" else ""
            about = f"{option.title} ({operation.name}{among}; default {json.dumps(option.default)}){f': {option.hint}' if option.hint else ''}"
            if name in options:  # Two operations have it.
                options[name]["description"] += f"; {about}"
                # Each operation has its own choices: all are in the list, and the description says whose they are.
                known = options[name].get("enum") or options[name].get("items", {}).get("enum")
                if known is not None:
                    known += [choice for choice in option.choices if choice not in known]
                continue
            options[name] = {**kinds[option.kind], "description": about} if option.kind in kinds else {
                             "type": "array", "items": {"type": "string", "enum": list(option.choices)},
                             "description": f"{about}: leave it out for all" if option.default == "all" else about} if option.kind == "names" else {
                             "type": "boolean" if option.kind == "flag" else "string", "description": about,
                             **({"enum": list(option.choices)} if option.kind == "choice" else {})}
    return {
        "operation": {"type": "string", "enum": [each.name for each in offered],
                      "description": "; ".join(f"{each.name}: {each.about}" for each in offered)},
        "scope": {
            "type": "object", "description": "Exactly one of these. library only when the user says the whole library.",
            "properties": {
                "on_screen": {"type": "boolean", "description": "true for the collection or the document that is on the user's screen: "
                                                                "this collection, this document, it. The app fills it in"},
                "collection_id": {"type": "string", "description": "The whole ID of another collection that the user names, for all its documents"},
                "documents": {"type": "array", "items": {"type": "string"},
                              "description": "Documents, such as ['3f0c1a2b_v1']"},
                "library": {"type": "boolean", "description": "true for every document of the library"},
                **({"results": {"type": "object", "properties": {"job": {"type": "integer"}}, "required": ["job"],
                                "description": "The labels or rows of an earlier job by its number, without reading the documents again. "
                                               f"Only for {', '.join(using)}"}} if using else {}),
            },
        },
        "options": {"type": "object", "properties": options, "description": "Only what the user asked for"},
        **({"parts": {
            "type": "object", "description": "Only some parts, such as {'kind': 'picture', 'select': 'all'} or, for one "
                                             "document, {'kind': 'picture', 'numbers': [1, 6]}",
            "properties": {"kind": {"type": "string", "enum": sorted({each.parts for each in offered if each.parts})},
                           "select": {"type": "string", "enum": ["all"]},
                           "numbers": {"type": "array", "items": {"type": "integer"}}},
        }} if any(each.parts for each in offered) else {}),
        "dry_run": {"type": "boolean", "description": "true to only show the overview, without Start"},
    }


async def propose_collection_change(box: Toolbox, arguments: dict[str, Any], _notify: Notify) -> Outcome:
    """Writes nothing: the chat shows the documents and tables with Add (or Remove) and Cancel."""
    if box.collections is None:
        raise ToolError("Collections are not available.")
    action = arguments.get("action") or "add"
    if action not in ("add", "remove"):
        raise ToolError("action is add or remove.")
    wanted, ids, job = arguments.get("collection"), arguments.get("ids") or [], arguments.get("job")
    if arguments.get("collection_id") is None and (not isinstance(wanted, str) or not wanted.strip()):
        raise ToolError("Give collection_id, or collection: the name or the ID of a collection.")
    if arguments.get("collection_id") is not None and arguments.get("create"):
        raise ToolError("create makes a new collection from a name: give collection, not collection_id.")
    # Some models write & as &amp;.
    wanted = html.unescape(wanted) if isinstance(wanted, str) else None
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        raise ToolError("ids is a list of documents or tables, such as ['3f0c1a2b_v1'].")

    def gather() -> dict[str, Any]:
        create = False
        try:
            collection = wanted_collection(box, arguments)
        except ToolError:
            if arguments.get("collection_id") is not None:
                raise
            if action == "remove" or not arguments.get("create"):
                raise ToolError(told(f"There is no collection “{wanted}”.", When("list_collections", "Use list_collections to see them."), "With create true, "
                                     "a new one of that name is proposed.")) from None
            collection, create = {"id": None, "name": " ".join(wanted.split())}, True
        chosen = list(ids)
        if job is not None:
            number = found_job(box, job)
            cursor = None
            while True:
                page = box.jobs.items_page(number, None, cursor, MAX_LISTED_ITEMS,
                                           getattr(box.jobs.kinds.get(box.jobs.read(number)["kind"]), "describe_items", None))
                chosen += [item["asset_id"] for item in page["items"] if item.get("asset_id")]
                if not page["has_more"]:
                    break
                cursor = page["next_cursor"]
        if not chosen:
            raise ToolError("Name the documents or tables (ids), or a job that added them (job).")
        with box.assets.catalogue.reading() as db:
            asset_ids = box.collections.asset_ids(db, chosen)
            rows = {row[0]: row for row in db.execute(
                f"SELECT asset_id, title, kind FROM assets WHERE asset_id IN ({', '.join('?' for _ in asset_ids)})",
                asset_ids)}
        tables = sum(rows[asset_id]["kind"] == "table" for asset_id in asset_ids)
        documents = len(asset_ids) - tables
        what = " and ".join(f"{count} {name}{'' if count == 1 else 's'}"
                            for count, name in ((documents, "document"), (tables, "table")) if count)
        return {"collection": collection["id"], "name": collection["name"],
                "create": create, "action": action, "what": what,
                "members": [{"id": asset_id, "title": rows[asset_id]["title"] or asset_id[:8]} for asset_id in asset_ids]}

    try:
        proposal = await asyncio.to_thread(gather)
    except AppError as error:
        raise ToolError(str(error)) from error
    what = proposal["what"]
    return {
        "proposal": proposal,
        "note": "Shown to the user with a button and Cancel. Nothing changes until the user clicks it.",
    }, f"{'Add' if action == 'add' else 'Remove'} {what} {'to' if action == 'add' else 'from'} “{proposal['name']}”"


async def clear_map(_box: Toolbox, _arguments: dict[str, Any], notify: Notify) -> Outcome:
    notify({"clear": True})
    return {"cleared": True}, "Map cleared"


async def show_view(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    """Asks the app to open a view. The app decides: see navigation.py."""
    where, name = await asyncio.to_thread(navigation.destination, box, arguments, permissions.CURRENT.get())
    # The ID joins what was asked for and what became of it, in the log.
    notify({"navigation": {"id": secrets.token_hex(6), **where}})
    return {"requested": where, "note": "The app was asked to open this. If the user went elsewhere or is editing, the chat gives "
                                        "them a button for it instead. You don't see what is in it."}, name


def agent_title(wanted: Any) -> str:
    from earth_explorer import agents  # It needs the tools.

    found = agents.read().agents.get(wanted) if isinstance(wanted, str) else None
    return found.title if found else str(wanted)[:80]


def askable(allowed: Permissions | None) -> list[Any]:
    """The agents that a question may ask, as they are now."""
    from earth_explorer import agents

    known = agents.read().agents
    return [known[name] for name in (allowed.agents if allowed else ()) if name in known]


def ask_properties(box: Toolbox, allowed: Permissions | None) -> dict[str, Any]:
    there = askable(allowed)
    return {
        "agent": {"type": "string", **({"enum": [each.id for each in there]} if there else {}),
                  "description": "Who to ask. " + " ".join(f"{each.id}: {each.title}. {each.about}".strip() for each in there)},
        "question": {"type": "string", "description": "All that it needs to know: names, units, and references such as 3f0c1a2b_v1. It doesn't see this conversation"},
    }


# What an answer logs about itself. In the log of the agent that asks, these have another name, as its own steps are
# what a session is restored from.
OWN_TRACES = {
    "model_request": "agent_request", "model_response": "agent_response", "screen": None, "history": "agent_history",
    "stopped": "agent_stopped", "incomplete": "agent_incomplete", "metadata": None,
}


async def ask_agent(box: Toolbox, arguments: dict[str, Any], notify: Notify, question: Question | None, call_id: str | None) -> Outcome:
    """Another agent answers a question of this one, with its own tools and model. What it shows and saves is there for
    the user at once; what it writes goes only to the agent that asks."""
    there = askable(question.permissions if question else None)
    found = next((each for each in there if each.id == arguments.get("agent")), None)
    if not found:
        raise ToolError(f"Choose the agent from {', '.join(each.id for each in there) or 'nobody: there is none to ask now'}.")
    text = arguments.get("question")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= MOST_QUESTION:
        raise ToolError(f"question must be text of at most {MOST_QUESTION:,} characters.")
    if not question or not question.ask:
        raise ToolError("Agents can only be asked in the chat.")
    if question.asked >= MOST_ASKED:
        raise ToolError(f"One answer can ask other agents {MOST_ASKED} times. Answer with what you have.")
    question.asked += 1
    notify({"status": f"{found.title} is working on it…"})
    used: list[str] = []
    running: dict[str, str] = {}
    last: dict[str, Any] = {}
    async with aclosing(question.ask(found.id, text.strip())) as events:
        async for event in events:
            if "turn" in event:
                last = event
            elif trace := event.get("trace"):
                kind = OWN_TRACES.get(trace["type"], trace["type"])
                if kind == trace["type"]:
                    notify(event)
                elif kind:
                    # The whole request would repeat the prompt with each step: the log of the steps has what is new.
                    notify({"trace": {**{name: value for name, value in trace.items() if name != "body"}, "type": kind, "agent": found.id}})
            elif tool := event.get("tool"):
                running[tool["id"]] = ": ".join(filter(None, (tool["title"], tool["details"])))
                notify({"status": f"{found.title}: {running[tool['id']]}"[:200] + "…"})
                notify({"trace": trace_entry("agent_tool_call", agent=found.id, **tool)})
            elif done := event.get("tool_result"):
                used.append(running.pop(done["id"], "") + ("" if done["ok"] else f" (failed: {done['summary']})"))
                notify({"trace": trace_entry("agent_tool_result", agent=found.id, id=done["id"], ok=done["ok"], summary=done["summary"], output=done["content"])})
            elif status := event.get("status"):
                notify({"status": f"{found.title}: {status}"})
            elif {"place", "markers", "circle", "shapes", "clear", "chart", "library"} & set(event):
                notify(event)
    turn = last.get("turn") or {}
    answer = str(turn.get("answer") or "")
    complete = last.get("status") == "complete"
    return {
        "agent": found.title, "answer": answer[:MOST_ANSWER], **({"cut_off": True} if len(answer) > MOST_ANSWER else {}),
        **({} if complete else {"note": "This answer is not complete."}),
        "used": used, "tables_and_documents": turn.get("references") or [],
    }, f"{found.title} {'answered' if complete else 'could not finish its answer'}{f', with {len(used)} tool' + ('s' if len(used) > 1 else '') if used else ''}"


async def locate_map(box: Toolbox, arguments: dict[str, Any], notify: Notify, question: Question | None, call_id: str | None) -> Outcome:
    from earth_explorer import picture_tools  # It needs the tools.

    return await picture_tools.locate_map(box, arguments, notify, question, call_id)


async def show_picture_places(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    from earth_explorer import picture_tools

    return await picture_tools.show_picture_places(box, arguments, notify)


async def read_chart(box: Toolbox, arguments: dict[str, Any], notify: Notify, question: Question | None, call_id: str | None) -> Outcome:
    from earth_explorer import picture_tools

    return await picture_tools.read_chart(box, arguments, notify, question, call_id)


async def check_molecule(box: Toolbox, arguments: dict[str, Any], notify: Notify, question: Question | None, call_id: str | None) -> Outcome:
    from earth_explorer import material_tools  # It needs the tools.

    return await material_tools.check_molecule(box, arguments, notify, question, call_id)


async def save_materials(box: Toolbox, arguments: dict[str, Any], notify: Notify, question: Question | None, call_id: str | None) -> Outcome:
    from earth_explorer import material_tools

    return await material_tools.save_materials(box, arguments, notify, question, call_id)


async def read_materials(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    from earth_explorer import material_tools

    return await material_tools.read_materials(box, arguments, notify)


async def search_pubchem(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    from earth_explorer import material_databases

    return await material_databases.search_pubchem(box, arguments, notify)


async def search_crystals(box: Toolbox, arguments: dict[str, Any], notify: Notify) -> Outcome:
    from earth_explorer import material_databases

    return await material_databases.search_crystals(box, arguments, notify)


PIXEL = {"type": "array", "items": {"type": "number"}, "description": "[x, y] from the top left corner of the image, y down"}
BOX = {"type": "array", "items": {"type": "number"}}


def objects_of(description: Text, required: tuple[str, ...], properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "description": description, "items": {"type": "object", "required": list(required), "properties": properties}}


# What the tools that measure a picture have in common.
OF_PICTURE = {
    "document": {"type": "string", "description": "The document_id"},
    "picture": {"type": "integer", "description": "The number of the picture, from its [Picture N] line"},
}
MEASURED_PICTURE = {
    **OF_PICTURE,
    "image_size": {**BOX, "description": ("[width, height] that your pixels are counted in, such as [1000, 1000]. Without it, those of the image that you got.",
                                          When("read_document", "read_document gives them as width and height."))},
}
SAVE_MEASURED = {
    "save_in_document": {"type": "boolean", "description": "True to add the table to this picture in the document, as a new version. First check the result without it"},
    "replace": {"type": "boolean", "description": "With save_in_document: true to put it in the place of the data that the picture has already"},
    "save_as": {"type": "string", "description": "A name, to save the result as a table of its own too, when the user asks for one"},
}
AXIS = {
    "type": "object", "required": ["numbers"],
    "properties": {
        "label": {"type": "string", "description": "What it shows, with its unit, as printed, such as 'Depth (m)'"},
        "log": {"type": "boolean", "description": "True when it is logarithmic"},
        "numbers": objects_of("Two or more numbers printed at the axis, far from each other", ("value", "pixel"), {
            "value": {"type": "number"}, "pixel": {"type": "number", "description": "Of its tick: the x for a horizontal axis, and the y for a vertical one"},
        }),
    },
}

# A molecule, as it is or by its number in PubChem.
MOLECULE = {
    "smiles": {"type": "string"},
    "pubchem_cid": {"type": "string", "description": "Instead of smiles: a compound that was looked up. For a large molecule always use this, as a long SMILES can't be copied without mistakes"},
    "open_place": {"type": "object", "description": "To make an R in that compound, for a Markush structure",
                   "properties": {"on": {"type": "string", "description": "The element of the only atom that R is on, such as Co"},
                                  "instead_of": {"type": "string", "description": "The group that R takes the place of, as SMILES, such as C#N"}}},
}
# Where a document says something.
SAID = {
    "place": {"type": "string", "description": "The handle of the element or the cell that says it, from the text of the document, such as e12 or e40:r3c2. Or that of the heading above it"},
    "text": {"type": "string", "description": "The exact words there, short, such as 'band gap of 3.2 eV'"},
}
MUCH = {
    "value": {"type": "number", "description": "As the document has it, in its unit. It must be in text"},
    "to": {"type": "number", "description": "The other end of a range"},
    "value_text": {"type": "string", "description": "Instead of value, when it is no number, such as 'n-type' or 'trace'"},
    "qualifier": {"type": "string", "enum": ["about", "at_least", "at_most", "above", "below"]},
    "unit": {"type": "string", "description": "As printed, such as eV, MPa, wt%, mol% or mL"},
}
CONFIDENCE = {"confidence": {"type": "number", "description": "0 to 1, when you are not sure"}}
CONDITIONS = {"type": "array", "items": {"type": "string"}, "description": "Each as the document says it, such as '300 K', 'in N2', 'for 2 h' or 'by XRD'"}
MATERIAL_NAME = {"type": "string", "description": "The name or a synonym of a material in materials, or of one that was saved before"}


PLACE_SEARCH = ("nominatim", "open_meteo")
AREA = {
    "type": "string",
    "description": "A country, state, district or city, such as 'Nigeria' or 'Bavaria, Germany', or the id of a place",
}
POINT = "A name such as 'Lyon, France', the id of a place, or coordinates such as '46.54, 10.14'."
REPLACES = {
    "type": "string",
    "description": "The asset_id of a table that is there, to save the result as its next version. Use this whenever the user asks "
    "to change a table, such as to clean, filter or sort it. Not for the results of a search",
}
COLUMNS = {
    "type": "array", "description": "The columns, each with a name and a type. A choice also needs options",
    "items": {
        "type": "object", "required": ["name", "type"],
        "properties": {
            "name": {"type": "string"}, "type": {"type": "string", "enum": list(KINDS)},
            "options": {"type": "array", "items": {"type": "string"}, "description": "For a choice, such as ['rent', 'buy']"},
        },
    },
}
COLLECTION_ID = {"type": "string", "description": "The whole collection_id (UUID) of a collection, from the screen note or "
                                                  "another tool. Instead of collection"}
REFRESH = {"type": "boolean", "description": "True to search again, only if the user asks for the latest data"}
TOOLS = {tool.name: tool for tool in (
    Tool(
        "search_places", "Search places", "Looks up a place name and compares the matches, without moving the globe.",
        "Look up a place by name. Returns up to 5 matches with their type and an id, without moving the globe. "
        "Use it when a name is ambiguous.",
        {"query": {"type": "string", "description": "A name that OpenStreetMap knows, such as 'Lyon, France'"}},
        ("query",), (PLACE_SEARCH,), search_places, ("wikidata",),
        effect="reads",
    ),
    Tool(
        "show_place", "Show place", "Moves the globe to a place and highlights it.",
        "Move the globe to one place and highlight its border or route. Returns what is really shown, "
        "which may differ from what you meant, and the other matches.",
        {"place": {"type": "string", "description": "A name such as 'Lyon, France', or the id of a place"}},
        ("place",), (PLACE_SEARCH,), show_place, ("wikidata",),
        effect="shows",
    ),
    Tool(
        "find_features", "Find map features", "Finds everything of one kind in an area, such as airports or oil wells.",
        ("Find all features with certain OpenStreetMap tags, either in one or more areas, or within a distance of a "
        "place with near and radius_km. That also gives the distance of each result. Searches are slow, so search "
        "all areas in one call. For a region without a border, such as an oil basin, list the counties or "
        "states that it covers. Good for physical things such as "
        'airports {"aeroway": "aerodrome"}, hospitals {"amenity": "hospital"}, power plants {"power": "plant"}, '
        'oil wells {"man_made": "petroleum_well"} or water wells {"man_made": "water_well"}. Returns the number '
        "found, some names, and an asset_id. Earlier results are reused for a day.",
         When("show_markers", "Show them on the globe with show_markers.")),
        {
            "title": {"type": "string", "description": "What the results are, in the plural, such as 'Airports'"},
            "tags": {
                "type": "object", "additionalProperties": {"type": "string"},
                "description": "OpenStreetMap tags that must all match. Use '*' to accept any value.",
            },
            "areas": {
                "type": "array", "items": {"type": "string"},
                "description": f"1 to {MAX_AREAS} areas, such as ['Nigeria'] or ['Ector County, Texas', 'Lea County, New Mexico']",
            },
            "near": {"type": "string", "description": f"{POINT} Use this with radius_km, instead of areas."},
            "radius_km": {"type": "number", "description": f"The distance from near, up to {MAX_RADIUS_KM}"},
            "refresh": REFRESH,
        },
        ("title", "tags"), (("nominatim",), ("overpass",)), find_features,
        effect="saves",
    ),
    Tool(
        "search_wikidata", "Search Wikidata", "Finds notable things of one kind in an area, such as oil fields or volcanoes.",
        ("Find notable things of one kind with a location in an area, with Wikidata.",
         When("query_wikidata", "For things without a place, such as periods or people, use query_wikidata."),
        "Good for things that have a name and an "
        "article, such as oil fields, volcanoes, castles, museums or universities. Returns the number found, "
        "some names, the kind that was used, and an asset_id. Earlier results are reused for a day.",
         When("show_markers", "Show them on the globe with show_markers.")),
        {
            "title": {"type": "string", "description": "What the results are, in the plural, such as 'Oil fields'"},
            "kind": {
                "type": "string",
                "description": "The kind in English, in the singular, such as 'oil field', or the id of a kind from an earlier search",
            },
            "area": AREA, "refresh": REFRESH,
        },
        ("title", "kind", "area"), (("nominatim",), ("wikidata",)), search_wikidata,
        effect="saves",
    ),
    Tool(
        "show_markers", "Show markers", "Puts search results on the globe, as dots or as hexagons when there are many.",
        "Show the rows of saved tables on the globe: results of a search, or any other table with "
        "latitude and longitude or a coordinate column. When the user wants to see a table on the globe, call this: it "
        "looks for the locations, and says so when there are none. With the results of a search comes the outline of the "
        "area if there is only one. Many results are grouped into hexagons until the user zooms in. Replaces earlier markers. To compare searches, pass several in one call.",
        {
            "assets": {
                "type": "array", "items": {"type": "string"},
                "description": "One or more asset_id values of tables",
            },
            "keep_existing": {"type": "boolean", "description": "True to keep the markers that are already shown"},
        },
        ("assets",), (), show_markers,
        effect="shows",
    ),
    Tool(
        "measure_distance", "Measure distance", "Calculates the distance in a straight line between places.",
        ("Calculate the distance in km, in a straight line, from one place to one or more others.",
         When("query_tables", "For the distance of every row in a table, use query_tables with distance_km instead.")),
        {
            "from": {"type": "string", "description": POINT},
            "to": {"type": "array", "items": {"type": "string"}, "description": f"1 to {MAX_AREAS} places. {POINT}"},
        },
        ("from", "to"), (PLACE_SEARCH,), measure_distance, ("wikidata",),
        effect="reads",
    ),
    Tool(
        "draw_circle", "Draw circle", "Draws a circle with a radius in km around a place.",
        ("Draw a circle on the globe around a place. It replaces earlier circles, and stays until the map is cleared.",
         When("clear_map", "clear_map does that."),
         When("show_markers", "show_markers already draws the circle of a search with near.")),
        {
            "center": {"type": "string", "description": POINT},
            "radius_km": {"type": "number", "description": "The radius in km"},
            "keep_existing": {"type": "boolean", "description": "True to keep the circles that are already shown"},
        },
        ("center", "radius_km"), (PLACE_SEARCH,), draw_circle, ("wikidata",),
        effect="shows",
    ),
    Tool(
        "create_table", "Create table", "Makes a new table with the columns and rows that you ask for.",
        ("Create and save a new table from values that the user gave, or that tools returned. It can also be empty. "
        "A choice column only accepts its options. A coordinate column holds a position, such as '46.54, 10.13': "
        "never guess one.", When("search_places", "Look the address up with search_places."),
         When("show_markers", "Tables with a coordinate can be shown on the globe."),
         When("query_tables.save_as",
              "To make a table from saved results, use query_tables with save_as instead: it copies all values exactly.")),
        {
            "title": {"type": "string", "description": "A short name for the table"},
            "columns": COLUMNS,
            "rows": {
                "type": "array", "items": {},
                "description": "Each row is a list with one value per column, in the same order, or an object with "
                "column names. Use null for unknown values",
            },
            "replaces": REPLACES,
        },
        ("title", "columns"), (), create_table,
        effect="saves",
    ),
    Tool(
        "edit_table", "Edit table", "Adds, changes and deletes rows and columns of a table made in a chat or the app.",
        ("Change a table that was made in a chat or in the app, and save it as a new version. "
        "Rows are chosen with a SQL condition on the table as it was before this edit, such as name = 'Casa Rossa'. "
        "Look at its columns and values first.", When("list_assets", "list_assets gives the columns."),
         When("query_tables", "query_tables gives the values.")),
        {
            "asset": {"type": "string", "description": "The asset_id of the table"},
            "add_rows": {"type": "array", "items": {"type": "object"}, "description": "New rows, as objects with column names"},
            "update": {
                "type": "array", "description": "Changes, such as [{\"where\": \"name = 'Casa Rossa'\", \"set\": {\"price\": 450000}}]",
                "items": {"type": "object", "properties": {"where": {"type": "string"}, "set": {"type": "object"}}},
            },
            "delete_where": {"type": "string", "description": "A SQL condition for the rows to delete"},
            "add_columns": COLUMNS,
            "remove_columns": {"type": "array", "items": {"type": "string"}},
            "rename_columns": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Old names to new names"},
            "change_columns": {**COLUMNS, "description": "New types or options for existing columns. The values must fit"},
        },
        ("asset",), (), edit_table,
        effect="saves",
    ),
    Tool(
        "query_tables", "Query tables", "Filters, calculates and combines saved tables, and can save the result.",
        ("Read, filter, count, sort or combine saved tables with one SELECT statement in DuckDB SQL. The tables are "
        "called t1, t2 and so on, in the order of assets. Quote column names with special characters, such as "
        '"addr:city". distance_km(lat1, lon1, lat2, lon2) gives the distance in km. A coordinate column has '
        "coordinate.latitude and coordinate.longitude. Returns the first "
        f"{MAX_PREVIEW_ROWS} rows.",
         When("query_tables.replaces",
              "With replaces, the result becomes the next version of a table that is there: use this when the user asks to "
              "change it, in one statement if you can, and keep its other columns with their names."),
         When("query_tables.save_as", "With save_as, the result becomes a new table: only when the user wants another one."),
         When(("query_tables.save_as", "show_markers"), "Keep latitude, longitude, name and url in it, so that show_markers can show it.")),
        {
            "assets": {"type": "array", "items": {"type": "string"}, "description": "The asset_id of each table"},
            "sql": {
                "type": "string",
                "description": "Such as: SELECT name, latitude, longitude, url, round(distance_km(latitude, longitude, "
                "46.54, 10.14), 1) AS distance_km FROM t1 WHERE distance_km <= 50 ORDER BY distance_km",
            },
            "save_as": {"type": "string", "description": "A name, to save the result as a new table, next to the old one"},
            "replaces": REPLACES,
        },
        ("assets", "sql"), (), query_tables,
        effect="reads", grants={"save_as": SAVE_TABLES, "replaces": SAVE_TABLES},
        modes=(CHAT, EXPLORE), resources=("assets",),
    ),
    Tool(
        "make_chart", "Make chart", "Draws a histogram, bar, line or scatter chart of a saved table.",
        "Draw a chart of a saved table in the chat. histogram: how the numbers in x are spread. bar: how many rows "
        "have each value of x, or an aggregate of y for each value of x. line: y, or the number of rows, along x "
        "when x is a date or a number. scatter: x against y, both numbers. Returns the numbers behind the chart. "
        "For rows of a search with a position, the user can click a bar to see those rows on the globe.",
        {
            "asset": {"type": "string", "description": "The asset_id of the table"},
            "type": {"type": "string", "enum": list(CHART_KINDS)},
            "x": {"type": "string", "description": "A column name"},
            "y": {"type": "string", "description": "A column with numbers, for aggregate, line or scatter"},
            "aggregate": {"type": "string", "enum": list(AGGREGATES), "description": "What to calculate of y for a bar or line. Default: count of rows"},
            "where": {"type": "string", "description": "Optional SQL condition to use only some rows, such as distance_km < 20"},
            "bins": {"type": "integer", "description": "For a histogram: about how many bars. Default: chosen from the number of rows"},
            "limit": {"type": "integer", "description": "For a bar chart: how many groups, up to 30. Default 15"},
            "order": {"type": "string", "enum": ["value", "label"], "description": "For a bar chart: largest first, or by label"},
            "title": {"type": "string", "description": "A short title"},
        },
        ("asset", "type", "x"), (), chart,
        effect="shows",
    ),
    Tool(
        "query_wikidata", "Query Wikidata", "Runs a SPARQL query on Wikidata, or looks up the ids of items and properties.",
        "Query Wikidata with SPARQL, for anything it knows, also things without a place, such as geological periods, "
        "elements or people. First use find to look up the ids of items and properties by name. The result is saved as "
        "a table with an asset_id, and the first rows are returned. Item columns hold ids such as Q42; add "
        "SERVICE wikibase:label { bd:serviceParam wikibase:language \"en,mul\". } and ?xLabel for names (mul holds the names of many items). Coordinates "
        "(P625) become latitude and longitude, so the rows can be shown on the globe. Results are reused for a day.",
        {
            "find": {"type": "string", "description": "A name to look up ids for, such as 'geochronological unit' or 'start time'"},
            "sparql": {
                "type": "string",
                "description": "A SELECT query, such as: SELECT ?unit ?unitLabel ?start WHERE { ?unit wdt:P31/wdt:P279* "
                "wd:Q4005761. OPTIONAL { ?unit wdt:P580 ?start. } SERVICE wikibase:label { bd:serviceParam "
                "wikibase:language \"en,mul\". } } LIMIT 500",
            },
            "title": {"type": "string", "description": "What the rows are, such as 'Geological periods'"},
            "refresh": REFRESH,
        },
        (), (("wikidata",),), query_wikidata,
        effect="saves",
    ),
    Tool(
        "search_web", "Search the web", "Searches the web, or only Wikipedia when no web search is set up.",
        ("Search the web for pages about a topic. Returns titles, addresses and short snippets. Snippets are not "
         "enough to answer from.", When("read_webpage", "Read the best page with read_webpage.")),
        {"query": {"type": "string", "description": "What to search for, such as 'geologic time scale'"}},
        ("query",), (("web_search",),), search_web,
        effect="reads",
    ),
    Tool(
        "read_webpage", "Read web page", "Reads a web page or a PDF, converts it with Docling, and saves it in the library.",
        ("Read a web page or a PDF that the user named or that a search found. It is converted with Docling and saved "
        "in the library as a document. Returns its title, outline, tables and the start of its text, and a document_id.",
         When("read_document", "Read more of it with read_document."), "Pages are reused for a day. PDFs need Docling's models, and at most 100 pages and 50 MB; "
        "other files are for the user to add with /library add."),
        {"url": {"type": "string", "description": "The address, starting with https://"}, "refresh": REFRESH},
        ("url",), (("web_pages",),), read_webpage,
        effect="saves",
    ),
    Tool(
        "read_document", "Read document", "Reads more of a saved document, finds words in it, looks at its pictures, or turns its tables into tables.",
        ("Read a document from the library: a part of its text, the passages with a word, one of its tables, or one of "
        "its pictures. A picture is a line such as [Picture 2, page 3: caption] in the text; with picture, a model that "
        "can see images gets the image. [Description of picture 2: …] and [Description of table 1: …] were written by a "
        "model that looked at it, and are not the words of the document: say so when you use them. [Data of picture 2, …] says that "
        "its numbers or places were measured: picture 2 gives them too.",
         When("read_document.save_as", "With table and save_as, the table becomes a saved table with an asset_id. So does the data of a picture with picture and save_as."),
        "places says where the text comes from, such as e12 p3 (element 12, page "
        "3); with place, you get that element exactly as the document has it. contents gives all headings with their places, "
        "pages and levels, and section the text below one of them."),
        {
            "document": {"type": "string", "description": "The document_id"},
            "contents": {"type": "integer", "description": "All headings of the document: which page of them, from 1"},
            "section": {"type": "string", "description": "The place of a heading from contents, such as e40, to read its text. With part for the next parts"},
            "part": {"type": "integer", "description": "Which part of the text, from 1"},
            "find": {"type": "string", "description": "A word or name to find in the text"},
            "table": {"type": "integer", "description": "The number of a table, from the list of tables"},
            "save_as": {"type": "string", "description": "With table, or with a picture that has data: a name, to save it as a table"},
            "picture": {"type": "integer", "description": "The number of a picture, from its [Picture N] line, to look at it"},
            "place": {"type": "string", "description": "A place from places, such as e12, or a cell of a table, such as e40:r3c2"},
        },
        ("document",), (), read_document,
        effect="reads", grants={"save_as": EXPORT_TABLES},
        modes=(CHAT, EXPLORE), resources=("document",),
    ),
    Tool(
        "list_assets", "List assets", "Lists the saved tables and documents, also those of other sessions.",
        "List the saved tables with their asset_id and columns, and the documents with their document_id, including "
        "those from other sessions, 40 of each at a time, latest first. With collection_id or collection, only the "
        "members of that collection. When there are more, the note gives a cursor: call again with that cursor, its kind "
        "and the same collection_id, as the note says. "
        "Use it when the user refers to a table that this conversation doesn't mention.",
        {
            "collection": {"type": "string", "description": ("The name of a collection.", When("list_collections", "list_collections gives them."))},
            "collection_id": COLLECTION_ID,
            "kind": {"type": "string", "enum": ["tables", "documents"], "description": "Only tables or documents"},
            "cursor": {"type": "string", "description": "The cursor from the note of the last answer, with its kind"},
        },
        (), (), list_assets,
        effect="reads",
    ),
    Tool(
        "list_collections", "List collections", "Shows the collections of documents and tables, with their topics.",
        ("List the collections: named groups of documents and tables, with their ID (collection_id), a short description, topics and the number "
        "of members, 40 at a time. With topic, only the collections with that topic. It only reads.",
         When("list_assets", "Use list_assets with collection to see the members of one.")),
        {
            "topic": {"type": "string", "description": "Only collections with this topic"},
            "cursor": {"type": "string", "description": "The cursor from the note of the last answer"},
        },
        (), (), list_collections,
        effect="reads",
    ),
    Tool(
        "propose_collection_description", "Propose a description",
        "Drafts the description and topics of a collection, for the user to save.",
        ("Draft a short description (at most 2000 characters) and topics of a collection. It saves nothing: the user "
        "sees the draft and clicks Save or Cancel. Use it only when the user asks for a description of a collection, "
        "after you read its members.",
         When(("list_assets", "read_document"), "list_assets lists them, and read_document reads them.")),
        {
            "collection": {"type": "string", "description": "The name of the collection"},
            "collection_id": COLLECTION_ID,
            "description": {"type": "string", "description": "A few sentences on what the collection holds"},
            "topics": {"type": "array", "items": {"type": "string"}, "description": "Short topics, such as basins"},
        },
        ("description",), (), propose_collection_description,
        effect="proposes",
    ),
    Tool(
        "list_jobs", "List jobs",
        "Shows the background jobs, such as documents that are being added, the documents they made and why items failed.",
        ("List the background jobs, newest first, with their number, UUID (job_id), name, state and counts: how many "
        "items are done, failed or waiting, and the minutes left. With job, one job: its failed items and why they "
        "failed, or with items all, every item with the document that it made (document_id), 100 at a time. It only "
        "reads.", When("propose_job_action", "To start, stop or retry a job, use propose_job_action."), "Use it when the user asks about work in the background, such "
        "as 'is the conversion of my papers done?', or about the documents that a job added."),
        {
            "kind": {"type": "string", "description": "Only jobs of this kind, such as library_add"},
            "state": {"type": "string", "enum": list(JOB_STATES),
                      "description": "Only jobs in this state now. running doesn't include scanning and waiting_for_start"},
            "job": {"type": "string", "description": "One job: its number such as 3, its UUID, or the first 8 "
                                                     "characters of its UUID"},
            "items": {"type": "string", "enum": ["failed", "all"], "description": "With job: only the failed items "
                                                                                 "(the default), or all"},
            "cursor": {"type": "string", "description": "The cursor from the note of the last answer"},
        },
        (), (), list_jobs,
        effect="reads",
    ),
    Tool(
        "locate_map", "Place a map", "Finds where a map or a cross-section in a document is on Earth, and adds the locations to its picture.",
        ("Calculate where a map, or a vertical section, in a picture of a document is on Earth, and the latitude and longitude of what is drawn on it. You read "
         "the picture, and give what is where in pixels. A map needs one of these: two numbers on each edge (edge_numbers), two places that are far from each "
         "other, or one place with scale_bar and north or north_up. Give all that you can read: the rest checks it. A section needs two places on it, such as "
         "its ends or wells, or one with scale_bar and bearing. Returns the positions with their uncertainty, or what is missing or contradicts, and the "
         "picture with all of it drawn over it.",
         When("search_places", "Look up the position of a place with search_places first."), "Never give a position from memory."),
        {
            **MEASURED_PICTURE,
            "kind": {"type": "string", "enum": ["map", "section"], "description": "section for a cut through the ground, with depth or time down. Without it, map"},
            "places": objects_of("Places on the picture whose position is known", ("name", "pixel", "latitude", "longitude"), {
                "name": {"type": "string"}, "pixel": PIXEL, "latitude": {"type": "number"}, "longitude": {"type": "number"},
            }),
            "edge_numbers": objects_of("Longitudes and latitudes printed at the edges or on the grid of a map, each with the pixel of its tick", ("axis", "degrees", "pixel"), {
                "axis": {"type": "string", "enum": ["longitude", "latitude"]},
                "degrees": {"type": "number", "description": "As a decimal number, below 0 for west and south: 24°30′S is -24.5"}, "pixel": PIXEL,
            }),
            "scale_bar": {
                "type": "object", "required": ["from", "to", "length", "unit"], "description": "The two ends of the scale bar, and the length between them",
                "properties": {"from": PIXEL, "to": PIXEL, "length": {"type": "number"}, "unit": {"type": "string", "enum": ["m", "km", "mi", "ft", "nmi"]}},
            },
            "north": {"type": "object", "required": ["tail", "tip"], "description": "The north arrow", "properties": {"tail": PIXEL, "tip": PIXEL}},
            "north_up": {"type": "boolean", "description": "True to assume that north is up, when a map has no arrow. Tell the user"},
            "map_area": {**BOX, "description": "[left, top, right, bottom] of the map or the section itself, without its margin and legend, to place its edge too"},
            "features": objects_of("What to place: areas, wells, profiles, faults", ("name", "type", "pixels"), {
                "name": {"type": "string", "description": "As on the picture"}, "type": {"type": "string", "enum": ["point", "line", "polygon"]},
                "pixels": {"type": "array", "items": PIXEL, "description": "One for a point. For a line, its bends in order. For a polygon, its corners in order"},
            }),
            "bearing": {"type": "number", "description": "For a section with one place: the direction on Earth in which it goes to the right, in degrees clockwise from north"},
            "vertical_numbers": objects_of("For a section: two or more numbers of its vertical axis", ("value", "pixel"), {
                "value": {"type": "number"}, "pixel": {"type": "number", "description": "The y of its tick"},
            }),
            "vertical_name": {"type": "string", "description": "For a section: what its vertical axis shows, with its unit, such as 'depth (km)' or 'time (ms)'"},
            **SAVE_MEASURED,
            "show": {"type": "boolean", "description": "True to show the features on the globe"},
            "keep_existing": {"type": "boolean", "description": "With show: true to keep the features of other maps that are shown"},
        },
        ("document", "picture"), (), locate_map,
        effect="saves", grants={"save_as": SAVE_TABLES}, asks=True,
    ),
    Tool(
        "show_picture_places", "Show places of a picture", "Shows the locations of a map or a section in a document on the globe.",
        ("Show on the globe what was placed on a map or a section in a document: its areas, lines and points, from the data of its picture, which a [Data of "
         "picture N] line in the text names. It replaces what was shown of other maps. Without picture, it shows all that were placed in the document, and with "
         "job instead of a document all that a job of locate_maps saved.",
         When("locate_map", "A picture without such data is placed with locate_map.")),
        {**OF_PICTURE, "job": {"type": "string", "description": "Instead of document and picture: a job of locate_maps, by its number, such as 12"},
         "keep_existing": {"type": "boolean", "description": "True to keep the features of other maps that are shown"}},
        (), (), show_picture_places,
        effect="shows",
    ),
    Tool(
        "read_chart", "Read chart", "Turns a line, scatter, bar or pie chart in a document into a table, and adds it to its picture.",
        "Measure the numbers of a chart in a picture of a document. You say what is where in pixels: plot_area, numbers of each axis, and the color of each series "
        "or a pixel on it. The lines, dots, bars or slices of that color are then measured. Numbers that are printed on bars or slices go in values, and count "
        "more than what is measured. Returns the table, and the picture with what was measured drawn over it.",
        {
            **MEASURED_PICTURE,
            "type": {"type": "string", "enum": ["line", "scatter", "bar", "pie"]},
            "plot_area": {**BOX, "description": "[left, top, right, bottom] of the area inside the axes. Not for a pie"},
            "leave_out": {"type": "array", "items": BOX, "description": "Parts of it that are no data, such as a legend, each [left, top, right, bottom]"},
            "x_axis": {**AXIS, "description": "The horizontal axis. For bars only when they are horizontal. For years or dates, use numbers such as 1998.5"},
            "y_axis": {**AXIS, "description": "The vertical axis. Not for horizontal bars"},
            "right_axis": {**AXIS, "description": "A second vertical axis, for the series with axis right"},
            "categories": objects_of("For bars: each category or interval in order", ("name", "pixel"), {
                "name": {"type": "string"}, "pixel": {"type": "number", "description": "The middle of its bars: the x, or the y when they are horizontal"},
            }),
            "horizontal": {"type": "boolean", "description": "True for bars that lie"},
            "stacked": {"type": "boolean", "description": "True for bars that are on top of each other: each then gets its own length"},
            "series": objects_of("The lines, the groups of dots or bars, or the slices of a pie", ("name",), {
                "name": {"type": "string", "description": "As in the legend"},
                "color": {"type": "string", "description": "Such as #1f77b4"}, "at": {**PIXEL, "description": "A pixel [x, y] on it, which is better than a color"},
                "points": {"type": "array", "items": PIXEL, "description": "For a line or dots whose color is not its own: the pixel of each point"},
                "values": {"type": "array", "items": {"type": ["number", "null"]}, "description": "The numbers printed on its bars, one for each category, or the percentage printed on a slice"},
                "axis": {"type": "string", "enum": ["left", "right"]},
            }),
            "at_x": {"type": "array", "items": {"type": "number"}, "description": "For lines: the values of x to read, such as each year. Without it, 41 evenly spaced ones"},
            "pie": {"type": "object", "required": ["center", "radius"], "properties": {"center": PIXEL, "radius": {"type": "number", "description": "In pixels"}}},
            "total": {"type": "number", "description": "For a pie: what 100% is, if the chart says so"},
            **SAVE_MEASURED,
        },
        ("document", "picture", "type", "series"), (), read_chart,
        effect="saves", grants={"save_as": SAVE_TABLES}, asks=True,
    ),
    Tool(
        "check_molecule", "Check molecule", "Checks the SMILES of a molecule, and draws it next to the picture that it was read from.",
        "Check a SMILES: whether it is a possible molecule, and its formula, weight and InChIKey. With document and picture, returns an image of the picture next to a "
        "drawing of the SMILES, to compare them. An open place, such as R, is * in SMILES, and can have its name: *c1ccccc1 |$R1;;;;;;$|, with one field for each atom.",
        {
            **MOLECULE,
            "document": {"type": "string", "description": "The document_id"},
            "picture": {"type": "integer", "description": "The number of the picture with the molecule"},
            "area": {**BOX, "description": "[left, top, right, bottom] of this molecule in the picture, when it has more than one"},
            "image_size": MEASURED_PICTURE["image_size"],
        },
        (), (), check_molecule,
        effect="reads", asks=True,
    ),
    Tool(
        "search_pubchem", "Search PubChem", "Looks up a molecule by its name, SMILES, InChIKey or formula.",
        "Look up a molecule in PubChem. Give one of name, smiles, inchikey, formula or cid. Returns the compounds with their CID, names, formula, weight, SMILES and InChIKey.",
        {
            "name": {"type": "string", "description": "A name, a trade name or a CAS number"}, "smiles": {"type": "string", "description": "Without open places"},
            "inchikey": {"type": "string"}, "formula": {"type": "string", "description": "Such as C9H8O4. It gives 10 of the compounds that have it"}, "cid": {"type": "integer"},
        },
        (), (("pubchem",),), search_pubchem,
        effect="reads",
    ),
    Tool(
        "search_crystals", "Search crystals", "Looks up crystal structures by their formula or elements in databases of materials.",
        "Look up crystals in the Open Materials Database, the Materials Project or OQMD. Give a formula, or all the elements of a compound. Returns their ids, unit cells in Å "
        "and, where the database has them, the space group, the calculated band gap and how stable they are.",
        {
            "formula": {"type": "string", "description": "With whole numbers, such as TiO2 or Ca(OH)2"},
            "elements": {"type": "array", "items": {"type": "string"}, "description": "All elements of it, such as ['Ti', 'Al', 'V']"},
            "database": {"type": "string", "enum": ["open_materials_database", "materials_project", "oqmd"],
                         "description": "Without it, the Open Materials Database. oqmd has band gaps and space groups, and materials_project how stable a crystal is"},
        },
        (), (("open_materials_database", "materials_project", "oqmd"),), search_crystals,
        effect="reads",
    ),
    Tool(
        "save_materials", "Save materials", "Saves the materials in a document with their properties, compositions and how they are made.",
        "Save what a document says about materials in the document itself, as a new version: the materials with where they are mentioned, their measured values, what they "
        "are made of, and how they are made. It adds to what was saved before. Each place, text and number is looked up in the document, and what is not there is refused. "
        "Other mentions of each name are found by the app. Each call makes a new version of the document, so give much in one call.",
        {
            "document": {"type": "string", "description": "The document_id"},
            "materials": objects_of("The materials", ("name", "kind"), {
                "name": {"type": "string", "description": "As the document has it most often"},
                "kind": {"type": "string", "enum": ["element", "compound", "polymer", "alloy", "mineral", "ceramic", "glass", "composite", "mixture", "solution", "markush", "other"]},
                "class": {"type": "string", "enum": ["organic", "inorganic", "hybrid"]},
                "synonyms": {"type": "array", "items": {"type": "string"}, "description": "Other names, abbreviations and labels in this document"},
                "identifiers": {"type": "object", "description": "Only what is in the document, was read from a picture or was looked up. Never from memory", "properties": {
                    "formula": {"type": "string"}, "smiles": {"type": "string"}, "pubchem_cid": {"type": "string"}, "cas": {"type": "string"},
                    "crystal_id": {"type": "string", "description": "From a database of crystals, such as mp-2657"}, "grade": {"type": "string", "description": "Such as AISI 316L"}}},
                "mentions": objects_of("One place for each way of writing it", ("place", "text"), {
                    "place": SAID["place"], "text": {"type": "string", "description": "Only the name of the material, as it is there"}}),
                "structures": objects_of(("Pictures that draw this molecule, each with smiles, or pubchem_cid and open_place.", When("check_molecule", "Check it with check_molecule before.")),
                                         ("picture",), {"picture": {"type": "integer"}, **MOLECULE}),
                "components": objects_of("What it is made of, such as the elements of an alloy", ("material",), {
                    "material": {"type": "string", "description": "A symbol such as Al, or a material in materials"}, **MUCH,
                    "balance": {"type": "boolean", "description": "True for the one that is the rest"}, "role": {"type": "string", "description": "Such as dopant or matrix"}, **SAID}),
                "values": {"type": "array", "items": {"type": "object"}, "description": "Its values, as in values below but without material. Or give them there"},
                "composition_from": {"type": "object", "properties": SAID, "description": "For components without a place of their own: the place that has all of them"},
                **CONFIDENCE,
            }),
            "values": objects_of("The measured or calculated properties", ("material", "property", "place", "text"), {
                "material": MATERIAL_NAME, "property": {"type": "string", "description": "In lower case, such as 'band gap' or 'yield strength'"}, **MUCH, "conditions": CONDITIONS, **SAID, **CONFIDENCE,
            }),
            "formulations": objects_of("How something is made", ("name", "place", "text"), {
                "name": {"type": "string", "description": "Such as 'Synthesis of PANI by oxidative polymerization'"}, **SAID, "produces": MATERIAL_NAME,
                "ingredients": objects_of("What goes in", ("material",), {"material": MATERIAL_NAME, **MUCH, "role": {"type": "string", "description": "Such as monomer, catalyst, solvent or filler"}, **SAID}),
                "steps": objects_of("In order", ("step", "place", "text"), {"step": {"type": "string", "description": "Short, such as 'Stir at room temperature'"}, "conditions": CONDITIONS, **SAID}),
                **CONFIDENCE,
            }),
            "remove": {"type": "array", "items": {"type": "string"}, "description": "Names of saved materials or formulations that are wrong, to take out before the rest is added"},
        },
        ("document",), (), save_materials,
        effect="saves", asks=True,
    ),
    Tool(
        "read_materials", "Read materials", "Shows the materials that were found in a document, with their values and how they are made.",
        ("Read the catalogue of materials that is saved in a document: names, identifiers, values, compositions and formulations, each with its place.",
         When("save_materials", "It is made with save_materials."), When(("query_tables", "read_materials.save_as"), "To compare several documents, save each as a table, and query those.")),
        {
            "document": {"type": "string", "description": "The document_id"}, "name": {"type": "string", "description": "Only those with this in their name, synonyms or identifiers"},
            "start": {"type": "integer", "description": "To go on in a long list"},
            "save_as": {"type": "string", "description": "A name, to save it as a table too, with one row for each value and component, when the user asks for one"},
        },
        ("document",), (), read_materials,
        effect="saves", grants={"save_as": SAVE_TABLES},
    ),
    Tool(
        "edit_document_metadata", "Edit document metadata",
        "Sets the title and metadata of documents, such as authors, year, journal and DOI. Never their content.",
        ("Set or remove the title and metadata of documents in the library: " + ", ".join(document_metadata.FIELDS) +
        ". It never changes the content: the text, pages, pictures and tables stay as the converter made them, and "
        "removing the title gives back the one it read. Use it when the user asks to give documents a title or "
        "metadata, after reading what the document says: write only what the document shows.",
         When("list_assets", "list_assets shows the metadata that documents have."), "Up to 50 documents at a time. Give each author with "
        "the affiliations that the document gives this author (by its numbers or marks), and references from its list "
        "of references, often on its last pages."),
        {
            "documents": {
                "type": "array", "description": "The documents and what to change in each",
                "items": {
                    "type": "object", "required": ["document"],
                    "properties": {
                        "document": {"type": "string", "description": "The document_id, such as fb2ffbbf_v1, or the UUID"},
                        "set": {
                            "type": "object", "description": "The fields to set, with their new values",
                            "properties": {field: {**METADATA_TYPES[kind], "description": text}
                                           for field, (kind, text) in document_metadata.FIELDS.items()},
                        },
                        "remove": {"type": "array", "items": {"type": "string", "enum": list(document_metadata.FIELDS)},
                                   "description": "The fields to remove"},
                    },
                },
            },
        },
        ("documents",), (), edit_document_metadata, asks=True,
        effect="changes",
    ),
    Tool(
        "propose_job_action", "Propose a job action",
        "Proposes to start, cancel, stop, resume or retry a job, for the user to confirm.",
        "Propose to start a job that waits for Start, cancel one that hasn't started, stop a running one, resume a "
        "stopped one, or retry the failed items (and those to review) of one. It changes nothing: the user sees the "
        "job with a button for it and Cancel. Look the job up first, and say what it is.",
        {
            "job": {"type": "string", "description": "The job: its number such as 3, its UUID, or the first 8 "
                                                     "characters of its UUID"},
            "action": {"type": "string", "enum": list(JOB_ACTIONS)},
        },
        ("job", "action"), (), propose_job_action,
        effect="proposes",
    ),
    Tool(
        "prepare_analysis_job", "Prepare an analysis job",
        "Prepares a background job that asks a model about many documents. It waits for Start.",
        "Prepare a background job that reads many documents with a model: a whole collection, some documents or the "
        "library. Use it when the user asks for a job, for work in the background, or for the same work on more than a "
        "few documents. The user sees an overview with the documents, the model and the most requests, and starts it "
        "there. It changes nothing by itself. Don't read the documents one by one instead, and don't make the changes "
        "of the job yourself. For what is on the user's screen, such as this collection, use the scope {'on_screen': true}.",
        {}, ("scope", "operation"), (), prepare_analysis_job,
        offered=lambda box: box.analysis is not None and bool(analysis_operations.OPERATIONS),
        live_properties=analysis_properties, asks=True,
        effect="proposes",
    ),
    Tool(
        "prepare_agent_task", "Prepare a comparison of regions",
        "Prepares a background job in which an agent compares places in some regions. It waits for Start.",
        "Prepare a background job that compares places of one kind in 2 to 4 regions, and makes one table of them that can be shown on the globe. "
        "Use it when the user asks for that in the background, or as a job. The user sees an overview with the sources and the limits, and starts it "
        "there. Nothing is looked up before. Don't search yourself for the same question.",
        {}, ("subject", "regions"), (), prepare_agent_task,
        offered=lambda box: box.tasks is not None, live_properties=task_properties, asks=True,
        effect="proposes",
    ),
    Tool(
        "identify", "Identify an ID", "Tells what an ID is: a job, a collection, a document, a table or a session.",
        "Find what an ID that the user gives stands for: a job, a collection, a document, a table or a session. "
        "It takes a UUID such as c43bdddd-5e7a-4658-922d-10217bae6968, its first 8 characters, a reference such as "
        "3f0c1a2b_v1, or a job number such as #3, and returns each match with its kind and name, and what "
        "to do next. Use it first whenever the user names something by an ID. It only reads.",
        {"id": {"type": "string", "description": "The ID as the user gave it"}},
        ("id",), (), identify,
        effect="reads",
    ),
    Tool(
        "propose_collection_change", "Propose a collection change",
        "Proposes documents and tables to add to a collection, or to take out of it, for the user to confirm.",
        ("Propose to add documents and tables to a collection, or to remove them from it: by their IDs, or all the "
        "documents that a job added. It changes nothing: the user sees the list and clicks Add (or Remove) or Cancel. "
        "With create true, a collection that doesn't exist yet is proposed with that name.",
         When("identify", "Use identify first when the user names a job, a collection or a document by an ID.")),
        {
            "collection": {"type": "string", "description": "The name or the ID of the collection"},
            "collection_id": COLLECTION_ID,
            "action": {"type": "string", "enum": ["add", "remove"], "description": "add (the default) or remove"},
            "ids": {"type": "array", "items": {"type": "string"},
                    "description": "Documents or tables: document_id or asset_id such as 3f0c1a2b_v1, or their UUIDs"},
            "job": {"type": "string", "description": "A job whose documents to add: its number, UUID or first 8 "
                                                     "characters of its UUID"},
            "create": {"type": "boolean", "description": "True to propose a new collection of that name"},
        },
        (), (), propose_collection_change,
        effect="proposes",
    ),
    Tool(
        "clear_map", "Clear map", "Removes the markers, circles, the features of maps and the highlighted place.",
        "Remove all markers, circles, features of maps and the highlighted place from the globe.", {}, (), (), clear_map,
        effect="shows",
    ),
    Tool(
        "show_view", "Open a view", "Opens a list, a document, a table or a job left of the chat.",
        "Open a view of the app left of the chat, when the user asks to see or open something there, such as 'show my "
        "running jobs' or 'open this document'. Don't list things first: the view does that. It only opens, and it "
        "changes nothing.",
        {}, ("view",), (), show_view,
        live_properties=navigation.properties, effect="shows", resources=("document", "asset"),
    ),
    Tool(
        ASK_AGENT, "Ask another agent", "Gives a question to another agent, and gets its answer.",
        ("Ask another agent of the app, when a part of the work needs what you can't do yourself, or what it is made for. It works with its own "
        "tools, and answers you, not the user: use what it found in your answer, and say which agent it came from. Ask for one clear thing at a "
         "time. Don't ask it for what you can do yourself.",
         When("prepare_analysis_job", "For more than three pictures, or for the pictures of a whole document or collection, don't ask it one by one: prepare_analysis_job has "
                                      "locate_maps for maps and read_charts for charts, which give every picture an agent of its own in the background.")),
        {}, ("agent", "question"), (), ask_agent,
        live_properties=ask_properties, effect="asks", asks=True,
    ),
)}
