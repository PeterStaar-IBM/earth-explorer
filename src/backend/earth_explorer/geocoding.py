"""Finds places by name with Nominatim, or with Open-Meteo when Nominatim can't help."""

import asyncio
import math
import re
import threading
from time import monotonic
from typing import Any

import httpx

from earth_explorer import services
from earth_explorer.place_cache import PlaceCache
from earth_explorer.settings import AppError
from earth_explorer.trace import fetch, report

MAX_RESULTS = 5
# Nominatim scores well-known places above this; chance matches score far lower.
WELL_KNOWN_IMPORTANCE = 0.5
GEOMETRY_LENGTHS = {
    "MultiPoint": (1,),
    "LineString": (2,),
    "MultiLineString": (1, 2),
    "Polygon": (1, 4),
    "MultiPolygon": (1, 1, 4),
}


def valid_coordinate(value: Any, limit: float) -> bool:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    try:
        number = float(value)
        return math.isfinite(number) and -limit <= number <= limit
    except (ValueError, OverflowError):
        return False


def valid_positions(value: Any, lengths: tuple[int, ...]) -> bool:
    if not isinstance(value, list):
        return False
    if lengths:
        return len(value) >= lengths[0] and all(valid_positions(item, lengths[1:]) for item in value)
    return (
        len(value) >= 2
        and all(type(component) in (int, float) for component in value)
        and valid_coordinate(value[0], 180)
        and valid_coordinate(value[1], 90)
        and all(valid_coordinate(component, math.inf) for component in value[2:])
    )


def valid_geometry(value: Any, depth: int = 0) -> bool:
    if not isinstance(value, dict) or depth > 8:
        return False
    kind = value.get("type")
    if kind == "GeometryCollection":
        children = value.get("geometries")
        return isinstance(children, list) and bool(children) and all(
            valid_geometry(child, depth + 1) for child in children
        )
    coordinates = value.get("coordinates")
    if kind == "Point":
        return valid_positions(coordinates, ())
    return isinstance(kind, str) and kind in GEOMETRY_LENGTHS and valid_positions(
        coordinates, GEOMETRY_LENGTHS[kind]
    )


def result_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("Invalid provider result list")
    return value


def result_for(
    lat: Any, lon: Any, name: Any, q: str, geometry: Any = None,
) -> dict[str, Any]:
    if not valid_coordinate(lat, 90) or not valid_coordinate(lon, 180):
        raise ValueError("Invalid geocoding coordinates")
    return {
        "kind": "shape" if geometry else "point",
        "lat": lat,
        "lon": lon,
        "display_name": name if isinstance(name, str) and name.strip() else q,
        "geometry": geometry,
        "bbox": None,
        "osm_type": None,
        "osm_id": None,
        "wikidata": None,
        "is_country": False,
        "category": None,
        "feature_type": None,
        "importance": None,
    }


def nominatim_result(item: dict[str, Any], q: str) -> dict[str, Any]:
    geometry = item.get("geojson")
    if not valid_geometry(geometry) or geometry["type"] == "Point":
        geometry = None
    result = result_for(item.get("lat"), item.get("lon"), item.get("display_name"), q, geometry)
    tags = item.get("extratags")
    wikidata = tags.get("wikidata") if isinstance(tags, dict) else None
    result.update(
        bbox=item.get("boundingbox"),
        osm_type=item.get("osm_type"),
        osm_id=item.get("osm_id") if type(item.get("osm_id")) is int else None,
        wikidata=wikidata if isinstance(wikidata, str) and re.fullmatch(r"Q\d+", wikidata) else None,
        category=item.get("class"),
        feature_type=item.get("type"),
        is_country=item.get("addresstype") == "country",
        importance=item.get("importance"),
    )
    return result


def importance_of(results: list[dict[str, Any]]) -> float:
    value = results[0]["importance"] if results else None
    return value if type(value) in (int, float) else 0.0


class Pace:
    """One request a second at most, as Nominatim asks, for the chat and the jobs together: they have their own event loops."""

    def __init__(self, seconds: float = 1.0) -> None:
        self.seconds, self.lock, self.next = seconds, threading.Lock(), 0.0

    async def turn(self) -> None:
        with self.lock:
            at = max(monotonic(), self.next)
            self.next = at + self.seconds
        await asyncio.sleep(max(0, at - monotonic()))


class Geocoder:
    def __init__(self, client: httpx.AsyncClient, cache: PlaceCache, pace: Pace | None = None) -> None:
        self.client = client
        self.cache = cache
        self.nominatim_lock = asyncio.Lock()
        self.pace = pace or Pace()

    def cached(self, url: str, q: str) -> list[dict[str, Any]] | None:
        results = self.cache.get(f"{url} {q.casefold()}")
        if results:
            report("api_cached", service="Nominatim", parameters={"q": q}, found=len(results))
        return results

    async def nominatim(self, q: str) -> list[dict[str, Any]]:
        url = services.service_url("nominatim")
        # Look before waiting for the lock, so that saved results are available right away.
        results = self.cached(url, q)
        if results is not None:
            return results
        async with self.nominatim_lock:
            results = self.cached(url, q)
            if results is not None:
                return results
            await self.pace.turn()
            response = await fetch(self.client, "Nominatim", "GET", url, params={
                "q": q, "format": "json", "limit": MAX_RESULTS, "polygon_geojson": 1, "extratags": 1,
                "accept-language": "en",
            })
            response.raise_for_status()
            results = []
            items = result_list(response.json())
            for item in items:
                try:
                    results.append(nominatim_result(item, q))
                except ValueError:
                    continue
            if items and not results:
                raise ValueError("Invalid geocoding results")

            # A place that isn't found may be added later, or was typed wrong.
            if results:
                self.cache.set(f"{url} {q.casefold()}", results)
            return results

    async def nominatim_best(self, q: str) -> list[dict[str, Any]]:
        """Search as typed, then without a leading "the" unless the match is well known.

        "the Sahara" otherwise finds a street, while "The Hague" needs no second search.
        """
        results = await self.nominatim(q)
        bare = re.sub(r"^the\s+", "", q, flags=re.IGNORECASE)
        if bare == q or importance_of(results) >= WELL_KNOWN_IMPORTANCE:
            return results
        try:
            alternatives = await self.nominatim(bare)
        except (httpx.HTTPError, ValueError, RecursionError):
            if not results:
                raise
            return results
        if not results or importance_of(alternatives) > importance_of(results):
            return alternatives
        return results

    async def open_meteo(self, q: str) -> list[dict[str, Any]]:
        response = await fetch(
            self.client, "Open-Meteo", "GET", services.service_url("open_meteo"),
            params={"name": q, "count": MAX_RESULTS, "language": "en", "format": "json"},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("error"):
            raise ValueError("Invalid Open-Meteo response")
        results = []
        for item in result_list(payload.get("results") or []):
            parts = (item.get(field) for field in ("name", "admin1", "country"))
            name = ", ".join(part for part in parts if isinstance(part, str) and part)
            results.append(result_for(item.get("latitude"), item.get("longitude"), name, q))
        return results

    async def search(self, q: str) -> list[dict[str, Any]]:
        """Returns the matching places, best first."""
        failures = []
        providers = [
            (name, provider)
            for service, name, provider in (
                ("nominatim", "Nominatim", self.nominatim_best), ("open_meteo", "Open-Meteo", self.open_meteo)
            )
            if services.is_enabled(service)
        ]
        if not providers:
            raise AppError("Place search is turned off. Type /services to turn it on.")
        for name, provider in providers:
            try:
                results = await provider(q)
                if results:
                    return results
            except (httpx.HTTPError, ValueError, RecursionError):
                failures.append(name)
        if failures:
            raise AppError(f"Could not complete the lookup via {' or '.join(failures)}.")
        return []
