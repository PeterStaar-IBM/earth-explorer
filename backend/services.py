"""The online services that the app uses, with the choices saved in services.yaml."""

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from backend.settings import ROOT, AppError, parse_url, read_yaml, write_yaml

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

    def check_request(self, url: str) -> dict[str, Any]:
        """A small request that shows whether the service works."""
        match self.id:
            case "map_tiles":
                return {"url": f"{url}/0/0/0.png"}
            case "nominatim":
                return {"url": f"{url.removesuffix('/search')}/status", "params": {"format": "json"}}
            case "open_meteo":
                return {"url": url, "params": {"name": "Paris", "count": 1}}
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
        "wikidata", "Wikidata", "Finds notable things of one kind, and regions that Nominatim doesn't know",
        "https://query.wikidata.org/sparql", "EARTH_EXPLORER_WIKIDATA_URL",
    ),
)}


def services_file() -> Path:
    return Path(os.getenv("EARTH_EXPLORER_SERVICES_FILE") or ROOT / "services.yaml")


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
    return SERVICES[service].fixed or read_section("services").get(service, {}).get("enabled", True)


def service_url(service: str) -> str:
    entry = SERVICES[service]
    saved = None if entry.fixed else read_section("services").get(service, {}).get("url")
    if saved is not None:
        url = parse_url(saved) if isinstance(saved, str) else None
        if not url:
            raise AppError(f"{entry.name} needs a valid URL in {services_file().name}.")
        return url
    return (entry.variable and os.getenv(entry.variable)) or entry.url


def save_service(service: Any, enabled: Any, url: Any) -> None:
    entry = SERVICES.get(service) if isinstance(service, str) else None
    if not entry or entry.fixed:
        raise AppError("This service can't be changed.")
    if url is not None:
        address = parse_url(url) if isinstance(url, str) else None
        if url and not address:
            raise AppError("Enter a URL that starts with http:// or https://.")
        save_setting("services", entry.id, "url", address)
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise AppError("This setting is not valid.")
        # On is the default, so only "off" needs to be saved.
        save_setting("services", entry.id, "enabled", None if enabled else False)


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


async def list_services(client: httpx.AsyncClient) -> dict[str, Any]:
    async def describe(service: Service) -> dict[str, Any]:
        enabled = is_enabled(service.id)
        url = service_url(service.id)
        status, ready = await check(client, service, url) if enabled else ("Off", False)
        return {
            "id": service.id, "name": service.name, "purpose": service.purpose, "url": url,
            "fixed": service.fixed, "enabled": enabled, "status": status, "ready": ready,
            "custom": "url" in read_section("services").get(service.id, {}),
        }

    return {
        "file": str(services_file()),
        "services": await asyncio.gather(*(describe(service) for service in SERVICES.values())),
    }
