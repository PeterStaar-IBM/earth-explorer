import asyncio
import base64
import os
import re
import socket
import sys
from contextlib import asynccontextmanager
from hmac import compare_digest
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

try:
    from doclang import DoclangXDocument  # noqa: F401 - Before the modules that need it, to say what is wrong.
except ImportError:
    # The doclang 0.12.0 on PyPI has no native engine, and neither has an environment from before.
    print("Earth Explorer backend stopped: DocLang's native engine is not installed. Close Earth Explorer and run npm run setup.", flush=True)
    raise

from earth_explorer import analysis_operations, analysis_outputs, analysis_results, analysis_tables, classify_documents, classify_pictures, classify_types
from earth_explorer import agents, document_edits, document_metadata, extract_metadata
from earth_explorer import describe_pictures, describe_tables, extract_rows, gather_metrics, job_names, job_sessions, models, paths, picture_agents, picture_tools, repair_headings, services, speed, summarize, tools
from earth_explorer import agent_task_jobs, agent_tasks
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import archive_for_viewer, page_thumbnail
from earth_explorer.geocoding import Geocoder
from earth_explorer.jobs import Jobs
from earth_explorer.library_add import LibraryAdd, LibraryReconvert
from earth_explorer.model_slots import slots
from earth_explorer.place_cache import PlaceCache
from earth_explorer.sessions import SessionStore
from earth_explorer.settings import AppError
from earth_explorer.store.database import Catalogue
from earth_explorer.tools import Toolbox
from earth_explorer.trace import listening

USER_AGENT = "EarthExplorer/1.0 (desktop-app)"
MAX_QUERY_LENGTH = 200


# Only one backend uses the data of a home. The operating system frees the lock when the process ends.
data_lock = None


def hold_data_lock():
    try:
        return paths.hold_lock()
    except AppError as error:
        # The desktop app shows this line as the reason.
        print(f"Earth Explorer backend stopped: {error}", flush=True)
        raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    headers = {
        "Accept": "application/json",
        "User-Agent": os.getenv("EARTH_EXPLORER_USER_AGENT", USER_AGENT),
    }
    global data_lock
    if data_lock is None:
        data_lock = hold_data_lock()
    for old in paths.old_data():
        print(f"Old data in {old} is not used. Run src/scripts/move-legacy-data.sh to move it aside.", file=sys.stderr)
    async with httpx.AsyncClient(headers=headers, timeout=8.0, follow_redirects=True) as client:
        app.state.client = client
        try:
            catalogue = Catalogue(paths.catalogue_file())
        except AppError as error:
            print(f"Earth Explorer backend stopped: {error}", flush=True)
            raise
        app.state.assets = AssetStore(catalogue)
        app.state.sessions = SessionStore(catalogue)
        app.state.geocoder = Geocoder(client, PlaceCache(paths.cache_file()))
        app.state.toolbox = Toolbox(client, app.state.geocoder, app.state.assets)
        app.state.collections = CollectionStore(app.state.assets)
        app.state.toolbox.collections = app.state.collections
        app.state.library_add = LibraryAdd(app.state.assets, collections=app.state.collections)
        app.state.library_reconvert = LibraryReconvert(app.state.library_add)
        # read_webpage converts PDFs in the same worker process as the jobs: one conversion at a time.
        app.state.toolbox.worker = app.state.library_add.worker
        for each in (extract_metadata, classify_types, classify_documents, extract_rows, gather_metrics, summarize, classify_pictures, describe_pictures,
                     describe_tables, repair_headings):
            analysis_operations.install(each.OPERATION)
        for each in picture_agents.OPERATIONS:
            analysis_operations.install(each)
        app.state.analysis = AnalysisJobs(app.state.assets, app.state.toolbox.library)
        app.state.analysis.box = picture_agents.APP["box"] = app.state.toolbox
        # With the places and the pace of the chat: Nominatim gets one request a second from both together.
        app.state.tasks = agent_task_jobs.install(app.state.assets, app.state.toolbox, pace=app.state.geocoder.pace,
                                                  headers={name: headers[name] for name in ("Accept", "User-Agent")})
        app.state.jobs = Jobs(catalogue, [app.state.library_add.kind, app.state.library_reconvert.kind,
                                          app.state.analysis.kind, app.state.tasks.kind], speed.SpeedFile(), job_names.name_for, slots)
        app.state.analysis.jobs = app.state.tasks.jobs = app.state.toolbox.jobs = app.state.jobs
        app.state.toolbox.analysis, app.state.toolbox.tasks = app.state.analysis, app.state.tasks
        # Downloads and originals of jobs that ended before this start go to the trash.
        app.state.library_add.tidy(app.state.jobs)
        app.state.jobs.start_runner()
        try:
            yield
        finally:
            app.state.jobs.close()
            app.state.library_add.close()
            catalogue.close()


app = FastAPI(title="Earth Explorer Backend", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def require_desktop_token(request: Request, call_next):
    token = os.environ.get("EARTH_EXPLORER_BACKEND_TOKEN")
    if token and not compare_digest(
        request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()
    ):
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


@app.exception_handler(AppError)
async def show_error(request: Request, error: AppError) -> JSONResponse:
    trace = getattr(request.state, "trace", [])
    return JSONResponse({"detail": str(error), "trace": trace}, status_code=502)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def validate_query(value: Any) -> str:
    q = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(q) <= MAX_QUERY_LENGTH:
        raise HTTPException(400, f"Enter a place name between 1 and {MAX_QUERY_LENGTH} characters.")
    return q


async def lookup(request: Request, q: str) -> dict[str, Any]:
    results = await request.app.state.geocoder.search(q)
    return {"result": results[0] if results else None}


@app.get("/api/geocode")
async def geocode(request: Request, q: str = Query(..., min_length=1)) -> dict[str, Any]:
    return await lookup(request, validate_query(q))


@app.post("/api/query")
async def query(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action", "")).strip().lower()
    if not action:
        raise HTTPException(400, "Missing required field: action")
    if action != "geocode":
        raise HTTPException(400, f"Unsupported action: {action}")
    q = validate_query(payload.get("q") or payload.get("query") or payload.get("location"))
    request.state.trace = []
    with listening(request.state.trace.append):
        found = await lookup(request, q)
    return {"action": action, **found, "trace": request.state.trace}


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


@app.post("/api/models/limits")
async def set_limits(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    models.set_limits(payload.get("name"), payload.get("limits"))
    return {"result": await models.list_models(request.app.state.client)}


@app.post("/api/models/task")
async def set_task(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    models.set_task(payload.get("task"), payload.get("role"), payload.get("model"))
    return await list_models(request)


@app.get("/api/settings")
def read_settings(request: Request) -> dict[str, Any]:
    now, problem = request.app.state.jobs.speed, None
    try:
        now = speed.read()
    except AppError as error:
        # The jobs go on with what they had: the page says so, and shows what counts.
        problem = str(error)
    return {"result": {
        "file": str(speed.settings_file()), "problem": problem, "ranges": speed.RANGES,
        "settings": vars(now), "default": vars(speed.default()), "activity": request.app.state.jobs.activity(),
    }}


@app.post("/api/settings/save")
def save_settings(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    speed.save(payload.get("settings"))
    request.app.state.jobs.wake()
    return read_settings(request)


@app.get("/api/services")
async def list_services(request: Request) -> dict[str, Any]:
    return {"result": await services.list_services(request.app.state.client)}


@app.post("/api/services/save")
async def save_service(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    services.save_service(payload.get("id"), payload.get("enabled"), payload.get("url"), payload.get("key"),
                          payload.get("approve"))
    return await list_services(request)


@app.get("/api/agents")
def list_agents(request: Request, model: str | None = None) -> dict[str, Any]:
    return {"result": models.agents_overview(request.app.state.toolbox, model)}


@app.post("/api/agents/save")
def save_agent(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    model = payload.get("model") if isinstance(payload.get("model"), str) else None
    check = payload.get("check") is True
    agent = models.change_agent(request.app.state.toolbox, payload.get("id"), payload.get("settings"), payload.get("revision"), model, not check)
    return {"result": {"agent": agent}} if check else list_agents(request, model)


@app.post("/api/agents/add")
def add_agent(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    model = payload.get("model") if isinstance(payload.get("model"), str) else None
    check = payload.get("check") is True
    agent = models.add_agent(request.app.state.toolbox, payload.get("settings"), payload.get("revision"), model, not check)
    return {"result": {"agent": agent}} if check else {"result": {**list_agents(request, model)["result"], "added": agent["id"]}}


@app.post("/api/agents/remove")
def remove_agent(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    agents.remove(payload.get("id"), payload.get("revision"))
    return list_agents(request, payload.get("model") if isinstance(payload.get("model"), str) else None)


@app.post("/api/agents/default")
def save_default_agent(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    agents.set_default(payload.get("id"))
    return list_agents(request, payload.get("model") if isinstance(payload.get("model"), str) else None)


@app.get("/api/tools")
def list_tools(request: Request, agent: str | None = None, model: str | None = None) -> dict[str, Any]:
    """The tools, for everybody or as one agent has them now, with the model of the chat."""
    toolbox = request.app.state.toolbox
    if agent is None:
        return {"result": toolbox.overview()}
    chosen = agents.read().find(agent)
    return {"result": {**toolbox.overview(chosen.grant, models.can_call_tools(chosen, model)), "agent": {"id": chosen.id, "title": chosen.title}}}


@app.post("/api/tools/save")
def save_tool(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    request.app.state.toolbox.set_enabled(payload.get("name"), payload.get("enabled"))
    agent, model = payload.get("agent"), payload.get("model")
    return list_tools(request, agent if isinstance(agent, str) else None, model if isinstance(model, str) else None)


def asset_page(request: Request, kind: str, cursor: str | None = None, limit: int | None = None,
               collection: str | None = None, query: str | None = None, model: str | None = None,
               pipeline: str | None = None) -> dict[str, Any]:
    """A page of a list, with the sessions that used each asset on it; or only the members of a collection, or only
    the assets that have a text in their title, path or collection."""
    chosen = request.app.state.collections.read(collection) if collection else None
    found = request.app.state.assets.list_page(kind, cursor, limit, chosen["id"] if chosen else None, query, model,
                                               pipeline)
    if chosen:
        found["collection"] = chosen
    return {"result": request.app.state.sessions.attach(found)}


@app.get("/api/assets")
def list_assets(request: Request, cursor: str | None = None, limit: int | None = None,
                collection: str | None = None) -> dict[str, Any]:
    return asset_page(request, "structured", cursor, limit, collection)


@app.get("/api/assets/by-reference/{reference}")
def asset_by_reference(request: Request, reference: str, kind: str = "structured") -> dict[str, Any]:
    if kind not in ("structured", "unstructured"):
        raise AppError("There is no such kind of asset.")
    found = request.app.state.assets.by_reference(reference, kind)
    attached = request.app.state.sessions.attach({"assets": [found["asset"]]})
    return {"result": {**found, "asset": attached["assets"][0]}}


@app.post("/api/assets/markers")
async def asset_markers(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    wanted = payload.get("assets")
    if not isinstance(wanted, list) or not wanted or not all(isinstance(item, str) for item in wanted):
        raise HTTPException(400, "Choose a dataset to show.")
    return {"result": await request.app.state.toolbox.markers(wanted, payload.get("selection"))}


@app.post("/api/assets/rows")
def asset_rows(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.assets.page(
        payload.get("asset"), payload.get("offset"), payload.get("limit"), payload.get("sort"), payload.get("descending")
    )}


@app.post("/api/assets/create")
def create_asset(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.assets.create_table(payload.get("title"), payload.get("columns"))}


@app.post("/api/assets/edit")
def edit_asset(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.assets.save_edit(payload.get("asset"), payload.get("columns"), payload.get("rows"))}


@app.post("/api/assets/copy")
def copy_asset(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.assets.copy(payload.get("asset"))}


@app.post("/api/assets/delete")
def delete_asset(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    request.app.state.assets.move_to_trash(payload.get("id"), payload.get("version"))
    return asset_page(request, "structured")


# The library: documents, such as web pages that were read.

def found_document(request: Request, reference: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    found = request.app.state.assets.resolve(reference, "unstructured")
    if not found:
        raise AppError("This document is no longer here. It may be in the trash.")
    return found


@app.get("/api/library")
def list_library(request: Request, cursor: str | None = None, limit: int | None = None,
                 collection: str | None = None, query: str | None = None, model: str | None = None,
                 pipeline: str | None = None) -> dict[str, Any]:
    return asset_page(request, "unstructured", cursor, limit, collection, query, model, pipeline)


@app.get("/api/vlm-models")
async def vlm_models_here() -> dict[str, Any]:
    """The presets that --model can use on this computer, and the MLX line (plan of Docling's models, §3.8)."""
    from earth_explorer import vlm_models

    return {"result": await asyncio.to_thread(vlm_models.here)}


@app.post("/api/library/add")
async def add_to_library(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    if "sources" in payload:
        # Files and folders: a job, which scans in the background and waits for Start.
        number = await asyncio.to_thread(
            request.app.state.library_add.create, request.app.state.jobs, payload,
            payload.get("session") if isinstance(payload.get("session"), str) else None)
        return {"result": {"job": number}}
    if not services.is_enabled("web_pages"):
        raise AppError("Reading web pages is turned off in /services.")
    box = request.app.state.toolbox
    asset, version = await tools.save_webpage(box, tools.web_address(payload.get("url")), lambda _event: None)
    return {"result": {"reference": tools.reference(asset, version), **asset_page(request, "unstructured")["result"]}}


@app.post("/api/library/view")
async def view_document(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """The DCLX file, for the DocLang viewer, with its tables, pictures and contents."""
    asset, version = found_document(request, payload.get("reference"))
    box = request.app.state.toolbox
    path = box.assets.document_path(asset, version)

    def read() -> dict[str, Any]:
        data, pages = archive_for_viewer(path)
        name = re.sub(r"[^\w .-]+", "_", asset["title"]).strip()[:100] or "document"
        return {
            "name": f"{name}.dclx", "pages": pages, "data": base64.b64encode(data).decode(),
            "tables": box.library.tables(path), "pictures": box.library.pictures(path), "contents": box.library.contents(path),
        }

    return {"result": await asyncio.to_thread(read)}


@app.post("/api/library/materials")
async def document_materials(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """The materials and the formulations that an agent found in this version (materials.py)."""
    from earth_explorer import material_tools

    box = request.app.state.toolbox
    found = await asyncio.to_thread(material_tools.of_document, box, box.assets.document_path(*found_document(request, payload.get("reference"))))
    return {"result": found or {"materials": [], "formulations": []}}


@app.post("/api/library/section")
async def document_section(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """The text below a heading, by its number in the contents, for a document without pages to go to."""
    asset, version = found_document(request, payload.get("reference"))
    box = request.app.state.toolbox
    return {"result": await asyncio.to_thread(box.library.section, box.assets.document_path(asset, version), payload.get("heading"))}


@app.post("/api/library/thumbnail")
async def document_thumbnail(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """A small picture of the first page, as a data address, or None for a document without page images. A version
    never changes, so its picture is kept in thumbnails/; an empty file there means that it has none."""
    asset, version = found_document(request, payload.get("reference"))
    path = request.app.state.assets.document_path(asset, version)
    kept = paths.thumbnails_dir() / f"{asset['id']}_v{version['number']}.webp"

    def read() -> bytes | None:
        if kept.is_file():
            return kept.read_bytes() or None
        data = page_thumbnail(path)
        kept.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        partial = kept.with_name(f"{kept.name}.{os.urandom(6).hex()}.part")
        partial.touch(mode=0o600)
        partial.write_bytes(data or b"")
        partial.replace(kept)
        return data

    data = await asyncio.to_thread(read)
    return {"result": {"image": f"data:image/webp;base64,{base64.b64encode(data).decode()}" if data else None}}


@app.post("/api/library/picture")
async def document_picture(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """A picture of a document as read_document gives it to a model, for the chat to show what the model saw."""
    asset, version = found_document(request, payload.get("reference"))
    number = payload.get("number")
    if type(number) is not int:
        raise AppError("Give the number of a picture.")
    path = request.app.state.assets.document_path(asset, version)
    return {"result": await asyncio.to_thread(request.app.state.toolbox.library.picture, path, number)}


@app.post("/api/library/picture-places")
async def document_picture_places(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """What was placed on a map or a section in a document (picture_tools.py), to show on the globe."""
    shown: dict[str, Any] = {}
    await picture_tools.show_picture_places(request.app.state.toolbox, {"document": payload.get("reference"), "picture": payload.get("number")}, shown.update)
    return {"result": shown}


@app.post("/api/library/table-rows")
async def document_table_rows(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """A table of a document, to show: its rows (the first one is its header), caption and page. Nothing is saved."""
    asset, version = found_document(request, payload.get("reference"))
    number = payload.get("table")
    if type(number) is not int:
        raise AppError("Give the number of a table.")
    path = request.app.state.assets.document_path(asset, version)
    library = request.app.state.toolbox.library

    def read() -> dict[str, Any]:
        rows = library.table(path, number)
        about = library.tables(path)[number - 1]
        return {"table": number, "page": about["page"], "caption": about["caption"], "description": about.get("description"), "rows": rows[:MAX_SHOWN_ROWS + 1],
                "total_rows": max(0, len(rows) - 1)}

    return {"result": await asyncio.to_thread(read)}


# The rows of a table of a document that the Library shows; all of them are in Save as table.
MAX_SHOWN_ROWS = 2000


@app.post("/api/library/table")
async def document_table(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    asset, version = found_document(request, payload.get("reference"))
    number, title = payload.get("table"), payload.get("title")
    if type(number) is not int or not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
        raise AppError("Give the number of a table and a name of at most 200 characters.")
    saved, saved_version, _ = await tools.save_document_table(request.app.state.toolbox, asset, version, number, title.strip())
    return {"result": {"reference": tools.reference(saved, saved_version)}}


@app.post("/api/library/metadata")
def edit_metadata(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """The title and metadata of a document, from the Library view: {"document", "set", "remove"}. Never its content.
    Answers with the document, as by-reference does."""
    changed = document_metadata.change(request.app.state.assets.catalogue, payload.get("document"), payload.get("set"),
                                       payload.get("remove"), set_by="user")
    asset = request.app.state.assets.read(changed["id"])
    return asset_by_reference(request, f"{asset['id'][:8]}_v{asset['versions'][-1]['number']}", "unstructured")


@app.post("/api/library/delete")
def delete_document(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """One version from the Library view ({"id", "version"}), or /library delete ({"ids", "version", "check"}):
    with check, only what the confirmation shows; then "expected" must name the versions that it showed."""
    store = request.app.state.assets
    if "ids" not in payload:
        # The same checks as /library delete, such as a job that writes to it.
        version, identifier = payload.get("version"), payload.get("id")
        if type(version) is not int or not isinstance(identifier, str):
            raise AppError("This dataset no longer exists.")
        store.delete_documents([identifier], version)
        return asset_page(request, "unstructured")
    if payload.get("check") is True:
        found = store.named_documents(payload.get("ids"), payload.get("version"))
        # The same order as found, each with the sessions that used it.
        documents = request.app.state.sessions.attach({"assets": [asset for asset, _ in found]})["assets"]
        shown = []
        for asset, (_, numbers) in zip(documents, found, strict=True):
            shown.append({
                "id": asset["id"], "title": asset["title"], "sessions": asset["sessions"],
                "collections": asset["collections"], "versions": numbers, "all": len(numbers) == len(asset["versions"]),
                "bytes": sum(version["bytes"] for version in asset["versions"] if version["number"] in numbers),
                "busy": store.busy_with(asset["id"]),
            })
        return {"result": {"documents": shown}}
    # Only what the confirmation showed moves (review §20 L6).
    if not isinstance(payload.get("expected"), dict):
        raise AppError("The confirmation didn't say which versions it showed. Nothing was moved. Ask again.")
    return {"result": {"moved": store.delete_documents(payload.get("ids"), payload.get("version"),
                                                      payload["expected"])}}


@app.post("/api/library/reconvert")
async def reconvert_documents(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """Converts the originals of documents again: a library_reconvert job, which waits for Start."""
    number = await asyncio.to_thread(
        request.app.state.library_reconvert.create, request.app.state.jobs, payload,
        payload.get("session") if isinstance(payload.get("session"), str) else None)
    return {"result": {"job": number}}


# Collections of documents and tables (collection_store.py). A collection is named by its whole id (found exactly), its
# name or its short id.

@app.get("/api/collections")
def list_collections(request: Request, cursor: str | None = None, limit: int | None = None,
                     topic: str | None = None) -> dict[str, Any]:
    return {"result": request.app.state.collections.list_page(cursor, limit, topic)}


@app.get("/api/collections/members")
def collection_members(request: Request, collection: str, cursor: str | None = None, limit: int | None = None,
                       kind: str | None = None) -> dict[str, Any]:
    found = request.app.state.collections.members_page(collection, cursor, limit, kind)
    return {"result": found}


@app.post("/api/collections/change")
def change_collection(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """new, describe (description, topics, name), rename, delete, add or remove (ids). Answers with the collection."""
    store, action, wanted = request.app.state.collections, payload.get("action"), payload.get("collection")
    if action == "new":
        return {"result": store.create(payload.get("name"), payload.get("description"), payload.get("topics"))}
    if action == "describe":
        return {"result": store.describe(wanted, payload.get("description"), payload.get("topics"), payload.get("name"))}
    if action == "rename":
        return {"result": store.rename(wanted, payload.get("name"))}
    if action == "delete":
        return {"result": store.delete(wanted)}
    if action in ("add", "remove"):
        return {"result": getattr(store, action)(wanted, payload.get("ids"))}
    raise AppError("Choose new, describe, rename, delete, add or remove.")


# Background work (jobs.py): all kinds; /library jobs is the kind library_add.

def job_number(request: Request, reference: Any) -> int:
    """A job by its number, its UUID or the first 8 characters of its UUID."""
    return request.app.state.jobs.find(reference)


@app.get("/api/jobs")
def list_jobs(request: Request, kind: str | None = None, cursor: str | None = None, limit: int | None = None,
              hidden: bool = False, state: str | None = None) -> dict[str, Any]:
    return {"result": request.app.state.jobs.list_page(kind, cursor, limit, hidden, state)}


@app.get("/api/jobs/operations")
def list_operations() -> dict[str, Any]:
    """What the analysis jobs of this version can do, for the form in Jobs. Empty when there is nothing yet."""
    return {"result": {"operations": analysis_operations.described()}}


@app.post("/api/jobs/analysis")
def prepare_analysis(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """The form in Jobs: {"request_id", "request", "session"}. The same request_id with the same request answers with
    the job that it made first."""
    session = payload.get("session")
    number = request.app.state.analysis.prepare(
        request.app.state.jobs, payload.get("request"), "jobs", payload.get("request_id"),
        session if isinstance(session, str) else None)
    return {"result": {"job": number}}


@app.get("/api/jobs/tasks")
def list_tasks(request: Request) -> dict[str, Any]:
    """What an agent can do by itself, and which agents can do it now, for the form in Jobs."""
    return {"result": {"tasks": agent_tasks.described(request.app.state.toolbox)}}


@app.post("/api/jobs/task")
def prepare_task(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """The form in Jobs for a task that an agent does by itself: {"request_id", "request", "session"}."""
    session = payload.get("session")
    number = request.app.state.tasks.prepare(
        request.app.state.jobs, payload.get("request"), "jobs", payload.get("request_id"), session if isinstance(session, str) else None)
    return {"result": {"job": number}}


@app.get("/api/jobs/{reference}")
def read_job(request: Request, reference: str) -> dict[str, Any]:
    return {"result": request.app.state.jobs.read(job_number(request, reference))}


@app.get("/api/jobs/sessions/{session}")
def job_session(request: Request, session: str) -> dict[str, Any]:
    """Everything that was asked and answered for one document of an analysis job."""
    with request.app.state.jobs.catalogue.reading() as db:
        return {"result": job_sessions.read(db, session)}


@app.get("/api/jobs/{reference}/items")
def job_items(request: Request, reference: str, state: str | None = None, cursor: str | None = None,
              limit: int | None = None) -> dict[str, Any]:
    jobs = request.app.state.jobs
    number = job_number(request, reference)
    with jobs.catalogue.reading() as db:
        kind = jobs.kinds.get(jobs.job_row(db, number)["kind"])
    describe = getattr(kind, "describe_items", None)
    return {"result": jobs.items_page(number, state, cursor, limit, describe)}


@app.get("/api/jobs/{reference}/results")
def job_results(request: Request, reference: str, state: str | None = None, cursor: str | None = None,
                ordinal: int | None = None) -> dict[str, Any]:
    """What an analysis found, by document, with what became of it. ordinal: only one document of the job."""
    number = job_number(request, reference)
    with request.app.state.jobs.catalogue.reading() as db:
        return {"result": analysis_results.page(db, number, state, cursor, ordinal)}


@app.get("/api/jobs/{reference}/results/{change}")
def job_result(request: Request, reference: str, change: str) -> dict[str, Any]:
    """One result with all its values and places, such as a whole list of references."""
    number = job_number(request, reference)
    with request.app.state.jobs.catalogue.reading() as db:
        return {"result": analysis_results.one(db, number, change)}


@app.get("/api/jobs/{reference}/headings")
def job_headings(request: Request, reference: str, ordinal: int) -> dict[str, Any]:
    """All headings of a document of a job that repairs them, with their levels before and after."""
    number = job_number(request, reference)
    return {"result": document_edits.headings(request.app.state.assets, request.app.state.toolbox.library, number, ordinal)}


@app.get("/api/jobs/{reference}/written")
def job_written(request: Request, reference: str) -> dict[str, Any]:
    """The sentences of the document that a job made, each with the passages behind it, also those that were left out."""
    number = job_number(request, reference)
    with request.app.state.jobs.catalogue.reading() as db:
        return {"result": analysis_outputs.written(db, number)}


@app.get("/api/jobs/{reference}/evidence/{evidence}")
def job_evidence(request: Request, reference: str, evidence: str) -> dict[str, Any]:
    """A place in a document that a result points to, with its surroundings."""
    return {"result": analysis_results.open_evidence(request.app.state.toolbox, job_number(request, reference), evidence)}


@app.post("/api/jobs/change")
def change_job(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """Start, cancel, stop, resume or retry a job; or hide the finished jobs."""
    jobs, action = request.app.state.jobs, payload.get("action")
    if action == "hide":
        return {"result": {"hidden": jobs.hide_finished(payload.get("kind"))}}
    number = job_number(request, payload.get("job"))
    if action == "start":
        jobs.start(number, payload.get("revision"))
    elif action == "select":
        with jobs.catalogue.reading() as db:
            kind = jobs.kinds.get(jobs.job_row(db, number)["kind"])
        if not kind or not kind.select:
            raise AppError(f"Job #{number} has nothing to choose.")
        kind.select(jobs, number, payload.get("selection"))
    elif action in ("cancel", "stop"):
        getattr(jobs, action)(number)
    elif action == "resume":
        jobs.resume(number)
    elif action == "retry":
        # approval: what the button said, for a job whose Retry sends requests to a model.
        jobs.retry(number, payload.get("approval"))
    elif action == "write_without":
        # Without the documents that could not be read, for a job that makes one table or document.
        request.app.state.analysis.write_without(number, payload.get("approval"))
    elif action in analysis_results.ACTIONS:
        with jobs.catalogue.reading() as db:
            in_files = document_edits.in_files(db, number)
        if in_files:
            decided = document_edits.decide(request.app.state.assets, request.app.state.toolbox.library, number, action, payload.get("review"))
            return {"result": {**jobs.read(number), "review": decided}}
        decided = analysis_results.decide(jobs.catalogue, number, action, payload.get("review"))
        # A row that was left out is not in the table that the job made either.
        analysis_outputs.update_table(request.app.state.assets, number, payload["review"]["action_id"])
        return {"result": {**jobs.read(number), "review": decided}}
    elif action == "save_table":
        table = analysis_tables.save(request.app.state.assets, number, payload.get("review"))
        return {"result": {**jobs.read(number), "saved": table}}
    elif action == "look_again":
        jobs.look_again(number, payload.get("revision"))
    else:
        raise AppError("Choose start, select, look_again, cancel, stop, resume, retry, write_without, accept, reject, undo, reopen, save_table or hide.")
    return {"result": jobs.read(number)}


@app.post("/api/chat")
async def chat(request: Request, payload: dict[str, Any]) -> StreamingResponse:
    name = str(payload.get("model") or "")
    # The session and the question, from the desktop app: it knows which window asks.
    session, request_id = payload.get("session"), payload.get("request_id")
    events = models.chat(
        request.app.state.client, request.app.state.toolbox, name, payload.get("messages"), payload.get("screen"),
        session if isinstance(session, str) else None, request_id if isinstance(request_id, str) else None,
        payload.get("agent"), payload.get("turns"), payload.get("forward") is True,
    )
    return StreamingResponse(models.json_lines(events), media_type="application/x-ndjson")


@app.post("/api/chat/destination")
def chat_destination(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": models.destination(request.app.state.toolbox, payload.get("agent"), str(payload.get("model") or ""),
                                         payload.get("earlier") or [])}


@app.post("/api/models/prepare")
async def prepare_model(request: Request, payload: dict[str, Any]) -> StreamingResponse:
    events = models.prepare(request.app.state.client, request.app.state.toolbox, str(payload.get("name") or ""), payload.get("agent"))
    return StreamingResponse(models.json_lines(events), media_type="application/x-ndjson")

# The session logs. Electron sends the entries of each session in order.


@app.post("/api/sessions/append")
def append_session_entry(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    file = request.app.state.sessions.append(
        payload.get("id"), payload.get("file"), payload.get("entry"), payload.get("data"), payload.get("data_gzip"),
        payload.get("request_id"),
    )
    return {"result": {"file": file}}


@app.post("/api/sessions/hold")
def hold_session_entry(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    request.app.state.sessions.hold(payload.get("id"), payload.get("file"), payload.get("entry"))
    return {"result": None}


@app.post("/api/sessions/close")
def close_session(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    request.app.state.sessions.close(payload.get("id"))
    return {"result": None}


@app.get("/api/sessions")
def list_sessions(request: Request, cursor: str | None = None, limit: int | None = None) -> dict[str, Any]:
    return {"result": request.app.state.sessions.list_page(cursor, limit)}


@app.post("/api/sessions/read")
def read_session(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.sessions.read(payload.get("file"))}


@app.post("/api/sessions/data")
def read_session_data(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.sessions.data(payload.get("file"), payload.get("name"))}


@app.post("/api/sessions/show")
def show_session_data(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": request.app.state.sessions.show(payload.get("file"), payload.get("name"))}


if __name__ == "__main__":
    try:
        data_lock = hold_data_lock()
    except AppError:
        sys.exit(3)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        host, port = listener.getsockname()
        print(f"Earth Explorer backend port: {port}", flush=True)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, access_log=False))
        server.run(sockets=[listener])

