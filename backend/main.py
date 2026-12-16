import asyncio
import math
import os
import re
import socket
from collections import OrderedDict
from contextlib import asynccontextmanager
from hmac import compare_digest
from time import monotonic
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend import models

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OPEN_METEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "EarthExplorer/1.0 (desktop-app)"
MAX_QUERY_LENGTH = 200
CACHE_TTL_SECONDS = 900
CACHE_MAX_ENTRIES = 256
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


def first_item(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, list) or (value and not isinstance(value[0], dict)):
        raise ValueError("Invalid provider result list")
    return value[0] if value else None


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
        "category": None,
        "feature_type": None,
        "importance": None,
    }


def importance_of(result: dict[str, Any] | None) -> float:
    value = result["importance"] if result else None
    return value if type(value) in (int, float) else 0.0


class Geocoder:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.nominatim_url = os.getenv("EARTH_EXPLORER_NOMINATIM_URL", NOMINATIM_URL)
        self.open_meteo_url = os.getenv("EARTH_EXPLORER_OPEN_METEO_URL", OPEN_METEO_URL)
        self.nominatim_lock = asyncio.Lock()
        self.next_nominatim_request = 0.0
        self.cache: OrderedDict[str, tuple[float, dict[str, Any] | None]] = OrderedDict()

    async def nominatim(self, q: str) -> dict[str, Any] | None:
        key = q.casefold()
        async with self.nominatim_lock:
            cached = self.cache.get(key)
            if cached and cached[0] > monotonic():
                self.cache.move_to_end(key)
                return cached[1]

            await asyncio.sleep(max(0, self.next_nominatim_request - monotonic()))
            self.next_nominatim_request = monotonic() + 1.0
            response = await self.client.get(
                self.nominatim_url,
                params={"q": q, "format": "json", "limit": 1, "polygon_geojson": 1},
            )
            response.raise_for_status()
            item = first_item(response.json())
            result = None
            if item is not None:
                geometry = item.get("geojson")
                if not valid_geometry(geometry) or geometry["type"] == "Point":
                    geometry = None
                result = result_for(item.get("lat"), item.get("lon"), item.get("display_name"), q, geometry)
                result.update(
                    bbox=item.get("boundingbox"),
                    osm_type=item.get("osm_type"),
                    category=item.get("class"),
                    feature_type=item.get("type"),
                    importance=item.get("importance"),
                )

            self.cache[key] = (monotonic() + CACHE_TTL_SECONDS, result)
            self.cache.move_to_end(key)
            if len(self.cache) > CACHE_MAX_ENTRIES:
                self.cache.popitem(last=False)
            return result

    async def nominatim_best(self, q: str) -> dict[str, Any] | None:
        """Search as typed, then without a leading "the" unless the match is well known.

        "the Sahara" otherwise finds a street, while "The Hague" needs no second search.
        """
        result = await self.nominatim(q)
        bare = re.sub(r"^the\s+", "", q, flags=re.IGNORECASE)
        if bare == q or importance_of(result) >= WELL_KNOWN_IMPORTANCE:
            return result
        try:
            alternative = await self.nominatim(bare)
        except (httpx.HTTPError, ValueError, RecursionError):
            if result is None:
                raise
            return result
        if result is None or importance_of(alternative) > importance_of(result):
            return alternative
        return result

    async def open_meteo(self, q: str) -> dict[str, Any] | None:
        response = await self.client.get(
            self.open_meteo_url,
            params={"name": q, "count": 1, "language": "en", "format": "json"},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("error"):
            raise ValueError("Invalid Open-Meteo response")
        results = payload.get("results")
        item = first_item(results) if results is not None else None
        if item is None:
            return None
        parts = (item.get(field) for field in ("name", "admin1", "country"))
        name = ", ".join(part for part in parts if isinstance(part, str) and part)
        return result_for(item.get("latitude"), item.get("longitude"), name, q)

    async def lookup(self, q: str) -> dict[str, Any]:
        failures = []
        for name, provider in (("Nominatim", self.nominatim_best), ("Open-Meteo", self.open_meteo)):
            try:
                result = await provider(q)
                if result is not None:
                    return {"result": result}
            except (httpx.HTTPError, ValueError, RecursionError):
                failures.append(name)

        if failures:
            raise HTTPException(502, f"Could not complete the lookup via {' or '.join(failures)}.")
        return {"result": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    headers = {
        "Accept": "application/json",
        "User-Agent": os.getenv("EARTH_EXPLORER_USER_AGENT", USER_AGENT),
    }
    async with httpx.AsyncClient(headers=headers, timeout=8.0, follow_redirects=True) as client:
        app.state.client = client
        app.state.geocoder = Geocoder(client)
        yield


app = FastAPI(title="Earth Explorer Backend", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def require_desktop_token(request: Request, call_next):
    token = os.environ.get("EARTH_EXPLORER_BACKEND_TOKEN")
    if token and not compare_digest(
        request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()
    ):
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


@app.exception_handler(models.ModelError)
async def show_model_error(_request: Request, error: models.ModelError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=502)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def validate_query(value: Any) -> str:
    q = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(q) <= MAX_QUERY_LENGTH:
        raise HTTPException(400, f"Enter a place name between 1 and {MAX_QUERY_LENGTH} characters.")
    return q


@app.get("/api/geocode")
async def geocode(request: Request, q: str = Query(..., min_length=1)) -> dict[str, Any]:
    return await request.app.state.geocoder.lookup(validate_query(q))


@app.post("/api/query")
async def query(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action", "")).strip().lower()
    if not action:
        raise HTTPException(400, "Missing required field: action")
    if action != "geocode":
        raise HTTPException(400, f"Unsupported action: {action}")
    q = validate_query(payload.get("q") or payload.get("query") or payload.get("location"))
    return {"action": action, **(await request.app.state.geocoder.lookup(q))}


@app.get("/api/models")
async def list_models(request: Request) -> dict[str, Any]:
    return {"result": await models.list_models(request.app.state.client)}


@app.post("/api/models/save")
async def save_server(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    models.save_server(payload.get("original"), payload.get("server"))
    return await list_models(request)


@app.post("/api/models/remove")
async def remove_server(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    models.remove_server(payload.get("name"))
    return await list_models(request)


@app.post("/api/models/use")
async def use_model(payload: dict[str, Any]) -> dict[str, Any]:
    name = payload.get("name")
    models.use_model(str(name) if name else None)
    return {"result": None}


@app.post("/api/models/thinking")
async def set_thinking(payload: dict[str, Any]) -> dict[str, Any]:
    models.set_thinking(payload.get("name"), payload.get("level"))
    return {"result": None}


@app.post("/api/chat")
async def chat(request: Request, payload: dict[str, Any]) -> StreamingResponse:
    name = str(payload.get("model") or "")
    lines = models.chat_lines(request.app.state.client, name, payload.get("messages"))
    return StreamingResponse(lines, media_type="application/x-ndjson")


if __name__ == "__main__":
    with socket.create_server(("127.0.0.1", 0)) as listener:
        host, port = listener.getsockname()
        print(f"Earth Explorer backend port: {port}", flush=True)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, access_log=False))
        server.run(sockets=[listener])
