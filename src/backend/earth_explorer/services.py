"""The online services that the app uses, with the choices saved in services.yaml."""

import asyncio
import ipaddress
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from earth_explorer import paths
from earth_explorer.settings import AppError, parse_url, read_yaml, write_yaml

CHECK_TIMEOUT_SECONDS = 10.0
BUSY_STATUSES = (429, 502, 503, 504)


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    purpose: str
    url: str
    variable: str | None = None
    # The map itself can't be changed or turned off.
    fixed: bool = False
    # Some services need an API key, such as some web searches.
    takes_key: bool = False
    # There is no single server to check, such as for web pages.
    any_site: bool = False
    # Off until you turn it on, such as Docling Serve.
    default_enabled: bool = True
    # The environment variable with the key, when none is saved.
    key_variable: str | None = None
    # It runs on this computer, in the app: no URL.
    in_app: bool = False

    def check_request(self, url: str) -> dict[str, Any]:
        """A small request that shows whether the service works."""
        if self.id == "web_search":
            provider = search_provider(url)
            if provider == "brave":
                return {"url": url, "params": {"q": "earth", "count": 1}, "headers": {"X-Subscription-Token": service_key(self.id) or ""}}
            if provider == "wikipedia":
                return {"url": url, "params": {"action": "query", "list": "search", "srsearch": "earth", "srlimit": 1, "format": "json"}}
            return {"url": url, "params": {"q": "earth", "format": "json"}}
        match self.id:
            case "docling_serve":
                key = service_key(self.id)
                return {"url": f"{url}/health", **({"headers": {"X-Api-Key": key}} if key else {})}
            case "map_tiles":
                return {"url": f"{url}/0/0/0.png"}
            case "nominatim":
                return {"url": f"{url.removesuffix('/search')}/status", "params": {"format": "json"}}
            case "open_meteo":
                return {"url": url, "params": {"name": "Paris", "count": 1}}
            case "pubchem":
                return {"url": f"{url}/compound/cid/962/property/MolecularFormula/JSON"}
            case "open_materials_database" | "materials_project" | "oqmd":
                return {"url": f"{url}/info"}
            case "overpass":
                return {"url": f"{url.removesuffix('/interpreter')}/status"}
            case _:
                return {"url": url, "params": {"query": "ASK {}", "format": "json"}}


SERVICES = {service.id: service for service in (
    Service(
        "map_tiles", "OpenStreetMap tiles", "The map on the globe",
        "https://tile.openstreetmap.org", fixed=True,
    ),
    Service(
        "nominatim", "Nominatim", "Finds places, borders and rivers by name, from OpenStreetMap",
        "https://nominatim.openstreetmap.org/search", "EARTH_EXPLORER_NOMINATIM_URL",
    ),
    Service(
        "open_meteo", "Open-Meteo", "Finds places by name when Nominatim can't",
        "https://geocoding-api.open-meteo.com/v1/search", "EARTH_EXPLORER_OPEN_METEO_URL",
    ),
    Service(
        "overpass", "Overpass", "Finds everything of one kind in an area, from OpenStreetMap",
        "https://overpass-api.de/api/interpreter", "EARTH_EXPLORER_OVERPASS_URL",
    ),
    Service(
        "wikidata", "Wikidata", "Finds notable things of one kind, regions that Nominatim doesn't know, and answers SPARQL queries",
        "https://query.wikidata.org/sparql", "EARTH_EXPLORER_WIKIDATA_URL",
    ),
    Service(
        "pubchem", "PubChem", "Finds molecules by name, formula or SMILES",
        "https://pubchem.ncbi.nlm.nih.gov/rest/pug", "EARTH_EXPLORER_PUBCHEM_URL",
    ),
    Service(
        "open_materials_database", "Open Materials Database", "Finds crystals by their formula or elements, with OPTIMADE",
        "https://openmaterialsdb.se/optimade/v1", "EARTH_EXPLORER_OPEN_MATERIALS_DATABASE_URL",
    ),
    Service(
        "materials_project", "Materials Project", "Finds crystals and how stable they are, with OPTIMADE",
        "https://optimade.materialsproject.org/v1", "EARTH_EXPLORER_MATERIALS_PROJECT_URL",
    ),
    Service(
        "oqmd", "OQMD", "Finds crystals with their calculated band gap and energies, with OPTIMADE",
        "https://oqmd.org/optimade/v1", "EARTH_EXPLORER_OQMD_URL",
    ),
    Service(
        "web_search", "Web search",
        "Searches the web. Without a key it only searches Wikipedia. For the whole web, use the Brave Search API "
        "(https://api.search.brave.com/res/v1/web/search, with a key) or your own SearXNG server",
        "https://en.wikipedia.org/w/api.php", "EARTH_EXPLORER_WEB_SEARCH_URL", takes_key=True,
        key_variable="EARTH_EXPLORER_WEB_SEARCH_KEY",
    ),
    Service(
        "web_pages", "Web pages", "Reads the web pages that you or a model ask for, and converts them with Docling",
        "Any public web page", any_site=True,
    ),
    Service(
        "docling_app", "Docling in the app", "Converts the documents that you add to the library, on this computer",
        "On this computer", in_app=True,
    ),
    Service(
        "docling_serve", "Docling Serve",
        "Converts documents on a Docling Serve server: what Docling in the app can't read, and what you choose to "
        "send to it. The files are sent to the server",
        "http://localhost:5001", "EARTH_EXPLORER_DOCLING_SERVE_URL", takes_key=True,
        key_variable="EARTH_EXPLORER_DOCLING_SERVE_KEY", default_enabled=False,
    ),
)}


def search_provider(url: str) -> str:
    """Which kind of search a URL is: Brave, Wikipedia, or else a SearXNG server."""
    if "api.search.brave.com" in url:
        return "brave"
    return "wikipedia" if url.endswith("/w/api.php") else "searxng"


def service_key(service: str) -> str | None:
    """The API key of one service: saved in services.yaml, as ${VARIABLE} there, or in the service's own variable,
    such as EARTH_EXPLORER_DOCLING_SERVE_KEY. It never goes into logs, errors or what a model reads."""
    key = str(read_section("services").get(service, {}).get("api_key") or "").strip() or None
    variable = re.fullmatch(r"\$\{(\w+)\}", key) if key else None
    if variable:
        key = os.getenv(variable[1])
    own = SERVICES[service].key_variable
    key = key or (os.getenv(own) if own else None)
    if key and not (key.isascii() and key.isprintable()):
        raise AppError(f"The API key for {SERVICES[service].name} has unsupported characters.")
    return key


def key_label(service: str) -> str:
    """Describes the key without revealing it."""
    saved = str(read_section("services").get(service, {}).get("api_key") or "").strip()
    if saved.startswith("${"):
        return saved + ("" if service_key(service) else " (not set)")
    if saved:
        return "saved in the settings file"
    own = SERVICES[service].key_variable
    return f"${own}" if own and os.getenv(own) else "none"


def services_file() -> Path:
    return paths.services_file()


def read_section(name: str) -> dict[str, Any]:
    """Returns the saved settings for "services" or "tools"."""
    section = read_yaml(services_file())[1].get(name) or {}
    if not isinstance(section, dict) or not all(isinstance(item, dict) for item in section.values()):
        raise AppError(f"{services_file().name} needs settings under each name in {name}.")
    for item in section.values():
        if not isinstance(item.get("enabled", True), bool):
            raise AppError(f"enabled must be true or false in {services_file().name}.")
    return section


def save_setting(section: str, name: str, key: str, value: Any) -> None:
    """Saves one setting. None removes it, which restores the default."""
    read_section(section)
    text, document = read_yaml(services_file())
    if not document.get(section):
        document[section] = {}
    settings = document[section]
    if name not in settings:
        settings[name] = {}
    if value is None:
        settings[name].pop(key, None)
        if not settings[name]:
            del settings[name]
    else:
        settings[name][key] = value
    write_yaml(services_file(), text, document)


def is_enabled(service: str) -> bool:
    entry = SERVICES[service]
    return entry.fixed or read_section("services").get(service, {}).get("enabled", entry.default_enabled)


def on_this_computer(url: str) -> bool:
    """Whether a server is on this computer: localhost or a loopback address."""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def approved_servers() -> list[str]:
    saved = read_section("services").get("docling_serve", {}).get("approved") or []
    return [str(url) for url in saved] if isinstance(saved, list) else []


def serve_problem(url: str) -> str | None:
    """Why the app sends no files to this Docling Serve, or None. A server that is not on this computer needs https
    and your approval of its address, once (plan §10)."""
    if on_this_computer(url):
        return None
    if not url.startswith("https://"):
        return "A Docling Serve that is not on this computer needs an address with https://."
    if url not in approved_servers():
        return f"Approve {urlsplit(url).hostname} in /services first: the files are sent to it."
    return None


def docling_serve() -> tuple[str, str | None] | None:
    """The address and key of Docling Serve when files can go to it: on, and on this computer or approved."""
    if not is_enabled("docling_serve"):
        return None
    url = service_url("docling_serve").rstrip("/")
    return None if serve_problem(url) else (url, service_key("docling_serve"))


def service_url(service: str) -> str:
    entry = SERVICES[service]
    saved = None if entry.fixed else read_section("services").get(service, {}).get("url")
    if saved is not None:
        url = parse_url(saved) if isinstance(saved, str) else None
        if not url:
            raise AppError(f"{entry.name} needs a valid URL in {services_file().name}.")
        return url
    return (entry.variable and os.getenv(entry.variable)) or entry.url


def save_service(service: Any, enabled: Any, url: Any, key: Any = None, approve: Any = None) -> None:
    entry = SERVICES.get(service) if isinstance(service, str) else None
    if not entry or entry.fixed:
        raise AppError("This service can't be changed.")
    if approve is not None:
        # The address that you approve is the one in use now: files may then go to it.
        if entry.id != "docling_serve" or approve != service_url(entry.id).rstrip("/"):
            raise AppError("Only the address of Docling Serve in use now can be approved.")
        if not approve.startswith("https://"):
            raise AppError("A Docling Serve that is not on this computer needs an address with https://.")
        if approve not in approved_servers():
            save_setting("services", entry.id, "approved", [*approved_servers(), approve])
    if key is not None:
        if not entry.takes_key or not isinstance(key, str) or len(key) > 500 or not (key.isascii() and key.isprintable()):
            raise AppError("This key is not valid.")
        save_setting("services", entry.id, "api_key", key.strip() or None)
    if url is not None and (entry.any_site or entry.in_app):
        raise AppError("This service has no URL to change.")
    if url is not None:
        address = parse_url(url) if isinstance(url, str) else None
        if url and not address:
            raise AppError("Enter a URL that starts with http:// or https://.")
        save_setting("services", entry.id, "url", address)
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise AppError("This setting is not valid.")
        # Only a change from the default needs to be saved.
        save_setting("services", entry.id, "enabled", None if enabled == entry.default_enabled else enabled)


async def check(client: httpx.AsyncClient, service: Service, url: str) -> tuple[str, bool]:
    try:
        response = await client.get(**service.check_request(url), timeout=CHECK_TIMEOUT_SECONDS)
    except httpx.TimeoutException:
        return "Not responding", False
    except (httpx.HTTPError, httpx.InvalidURL):
        return "Not reachable", False
    if response.status_code in BUSY_STATUSES:
        return "Busy right now", False
    return ("Connected", True) if response.is_success else (f"Error {response.status_code}", False)


async def serve_version(client: httpx.AsyncClient, url: str) -> str | None:
    """The Docling version of a Docling Serve, from its /version."""
    key = service_key("docling_serve")
    try:
        response = await client.get(f"{url}/version", headers={"X-Api-Key": key} if key else {},
                                    timeout=CHECK_TIMEOUT_SECONDS)
        found = response.json() if response.is_success else {}
    except (httpx.HTTPError, ValueError):
        return None
    version = found.get("docling") or found.get("docling-serve") if isinstance(found, dict) else None
    return str(version)[:40] if version else None


async def list_services(client: httpx.AsyncClient) -> dict[str, Any]:
    async def describe(service: Service) -> dict[str, Any]:
        enabled = is_enabled(service.id)
        url = service_url(service.id)
        extra: dict[str, Any] = {}
        if not enabled:
            status, ready = "Off", False
        elif service.in_app:
            from earth_explorer import pdf_models

            status, ready = ("Web and office formats" if pdf_models.missing() else
                             "Web, office, PDF and images (with models)"), True
            from earth_explorer import vlm_models

            # The vision-language models that --model can use here, and the engine (plan of Docling's models, §3.8).
            extra = await asyncio.to_thread(vlm_models.here)
        elif service.any_site:
            status, ready = "On", True
        elif service.id == "docling_serve" and serve_problem(url.rstrip("/")):
            status, ready = serve_problem(url.rstrip("/")), False
            extra = {"approve": url.rstrip("/")} if url.startswith("https://") else {}
        else:
            status, ready = await check(client, service, url)
            if ready and service.id == "docling_serve":
                version = await serve_version(client, url.rstrip("/"))
                status += f" · docling {version}" if version else ""
        if service.id == "docling_serve" and not on_this_computer(url):
            extra["sent_to"] = urlsplit(url).hostname
        described = {
            "id": service.id, "name": service.name, "purpose": service.purpose, "url": url,
            "fixed": service.fixed, "enabled": enabled, "status": status, "ready": ready,
            "custom": "url" in read_section("services").get(service.id, {}), "any_site": service.any_site,
            "in_app": service.in_app, **extra,
        }
        if service.takes_key:
            described["key"] = key_label(service.id)
            if service.id == "web_search":
                provider = search_provider(url)
                described["status"] += {"wikipedia": " · Wikipedia only", "brave": " · Brave", "searxng": " · SearXNG"}[provider]
        return described

    return {
        "file": str(services_file()),
        "services": await asyncio.gather(*(describe(service) for service in SERVICES.values())),
    }
