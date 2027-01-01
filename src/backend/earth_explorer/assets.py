"""Datasets and documents that are stored once, and that any session can use.

The catalogue (store/database.py) has what is known of each asset and version. The files of a version are in
assets/<uuid>/v<N>/ and never change: a change is a new version. A version is written in steps that a crash can
stop at any point, without a half version that the app shows and without losing files (docs/database.md):

1. reserve: the number of the version, in storage_operations;
2. stage: the files in staging/<operation>/, and then all rows, with the version still pending. A document is
   converted before, in staging/convert_<id>/, without the store lock, and then moved in;
3. place: the staging folder is renamed to assets/<uuid>/v<N>/;
4. publish: the version becomes live.

At start, an operation that did not finish is finished, or its files go to the trash. Trash and restore are
operations too. The app never deletes files.
"""

import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache
from importlib import metadata
from itertools import count
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

import duckdb

from earth_explorer import agent_task_inputs, analysis_steps, document_metadata, paths
from earth_explorer.editing import all_rows, checked_columns, checked_rows, current_columns, kind_of, schema, writer
from earth_explorer.jobs import ItemFailed
from earth_explorer.settings import AppError
from earth_explorer.store import pages, sources
from earth_explorer.store.database import Catalogue, now
from earth_explorer.tables import describe_table, read_items, read_rows

MAX_PAGE_ROWS = 500
# The text that a list is filtered by.
MAX_QUERY_LENGTH = 200
STRUCTURED = "structured"
UNSTRUCTURED = "unstructured"
# The API says structured and unstructured, the catalogue says table and document.
KINDS = {STRUCTURED: "table", UNSTRUCTURED: "document"}
API_KINDS = {value: key for key, value in KINDS.items()}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The start of the UUID is enough, and is easier to repeat for a model.
REFERENCE = re.compile(r"([0-9a-f]{8})_v([1-9]\d{0,5})")
FILE_ROLES = {"data.parquet": "data", "areas.json.gz": "areas", "document.dclx": "document"}
# The recipes that are made from other tables, and so have a list of inputs.
WITH_INPUTS = ("derived", "copy", "extracted")
# What a search can tell the model next to its rows, each in its own place in the catalogue.
EXTRA_FACTS = {"kind_used", "other_kinds", "years"}
LIVE = "state = 'live' AND current_number IS NOT NULL"


def with_references(asset: dict[str, Any]) -> dict[str, Any]:
    """An asset as the views get it: each version with its reference, such as 3f0c1a2b_v1."""
    return {**asset, "versions": [{**version, "reference": reference(asset, version)} for version in asset["versions"]]}


def list_revision(db: sqlite3.Connection) -> str:
    """Changes when an asset is saved, moved to the trash or restored (raised in refresh_asset)."""
    return pages.revision_of(db, "assets")


def timestamp() -> str:
    return now()


def age_of(created: str) -> timedelta:
    return datetime.now(UTC) - datetime.fromisoformat(created)


def age_text(created: str) -> str:
    minutes = int(age_of(created).total_seconds() // 60)
    for size, unit in ((1440, "day"), (60, "hour"), (1, "minute")):
        if minutes >= size:
            count = minutes // size
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


def described(columns: list[dict[str, Any]], schema: list[dict[str, Any]]) -> None:
    """Adds the kind of each column, and the role that follows from it."""
    chosen = {column["name"]: column for column in schema}
    for column in columns:
        column.update({key: value for key, value in chosen.get(column["name"], {}).items() if key in ("kind", "options")})
        column["kind"] = kind_of(column)
        if column["kind"] in ("coordinate", "url"):
            column["role"] = column["kind"]


def reference(asset: dict[str, Any], version: dict[str, Any]) -> str:
    return f"{asset['id'][:8]}_v{version['number']}"


def search_key(request: dict[str, Any]) -> str:
    """The same search gives the same key, whatever the order of its fields. It finds the saved results."""
    canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"search:{hashlib.sha256(canonical.encode()).hexdigest()}"


def provider_of(request: dict[str, Any]) -> str:
    if request.get("source") == "Wikidata SPARQL":
        return "sparql"
    if "kind" in request:
        return "wikidata_kind"
    if "tags" in request:
        return "overpass"
    raise ValueError(f"A search that the catalogue doesn't know: {sorted(request)}")


def bounds(area: dict[str, Any]) -> tuple[float | None, ...]:
    """South, west, north and east, from Nominatim's bounding box: south, north, west, east."""
    try:
        south, north, west, east = (float(value) for value in area.get("bbox") or ())
    except (TypeError, ValueError):
        return None, None, None, None
    return south, west, north, east


@cache
def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def insert(db: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    names = ", ".join(row)
    db.execute(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))


def sync(path: Path) -> None:
    """Makes sure that a folder or file is on the disk, so that a crash can't undo it."""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def fingerprint(folder: Path) -> list[dict[str, Any]]:
    """The name, role, size and SHA-256 of each file of a version, once it is on the disk. Files become private."""
    files = []
    for path in sorted(folder.iterdir()):
        if path.name not in FILE_ROLES:
            raise AppError(f"A version can't have a file called {path.name}.")
        digest = hashlib.sha256()
        with path.open("rb") as file:
            while chunk := file.read(1 << 20):
                digest.update(chunk)
            os.fsync(file.fileno())
        path.chmod(0o600)
        files.append({
            "name": path.name, "role": FILE_ROLES[path.name], "bytes": path.stat().st_size, "sha256": digest.hexdigest(),
        })
    sync(folder)
    return files


def matches(folder: Path, files: list[dict[str, Any]]) -> bool:
    """Whether a folder has exactly the recorded files, with their sizes and SHA-256."""
    if not folder.is_dir() or sorted(path.name for path in folder.iterdir()) != sorted(file["name"] for file in files):
        return False
    for file in files:
        path = folder / file["name"]
        if path.stat().st_size != file["bytes"] or hashlib.sha256(path.read_bytes()).hexdigest() != file["sha256"]:
            return False
    return True


# Writing the facts of a version

def write_table_facts(
    db: sqlite3.Connection, key: dict[str, Any], measured: dict[str, Any], details: dict[str, Any],
    search: dict[str, Any] | None, areas: list[dict[str, Any]],
) -> None:
    extra = details.get("extra") or {}
    if set(extra) - EXTRA_FACTS:
        raise ValueError(f"The catalogue has no place for {sorted(set(extra) - EXTRA_FACTS)}.")
    insert(db, "table_versions", {
        **key, "rows": measured["rows"], "what": details["what"], "source": details.get("source"),
        "found": details.get("found"), "years_note": extra.get("years"),
    })
    for ordinal, column in enumerate(measured["columns"]):
        insert(db, "table_columns", {
            **key, "ordinal": ordinal, "name": column["name"], "type": column["type"], "role": column.get("role"),
            "kind": column["kind"], "filled": column["filled"],
        })
        for position, label in enumerate(column.get("options") or []):
            insert(db, "column_options", {**key, "column_ordinal": ordinal, "ordinal": position, "label": label})
    if search:
        request, circle = search["request"], details.get("circle") or {}
        insert(db, "searches", {
            **key, "provider": provider_of(request), "service_url": request.get("service"),
            "lookup_digest": search["key"].removeprefix("search:"), "kind_text": request.get("kind"),
            "query_text": search["query"], "around_lat": circle.get("lat"), "around_lon": circle.get("lon"),
            "around_km": circle.get("radius_km"), "circle_label": circle.get("label"),
        })
        for ordinal, (tag, value) in enumerate(sorted((request.get("tags") or {}).items())):
            insert(db, "search_tags", {**key, "ordinal": ordinal, "key": tag, "value": str(value)})
        kinds = [(extra["kind_used"], 1)] if extra.get("kind_used") else []
        for ordinal, (kind, used) in enumerate([*kinds, *((kind, 0) for kind in extra.get("other_kinds") or [])]):
            insert(db, "search_kinds", {
                **key, "ordinal": ordinal, "wikidata_id": kind["id"], "label": kind.get("label") or "",
                "description": kind.get("description") or "", "used": used,
            })
        # Each area of a search has its count of results, in the same order.
        by_area = details.get("by_area") or []
        for ordinal in range(max(len(areas), len(by_area))):
            area = areas[ordinal] if ordinal < len(areas) else {}
            counted = by_area[ordinal] if ordinal < len(by_area) else {}
            south, west, north, east = bounds(area)
            insert(db, "areas", {
                **key, "ordinal": ordinal,
                "name": counted.get("name") or str(area.get("display_name", "")).partition(",")[0],
                "osm_type": area.get("osm_type"), "osm_id": area.get("osm_id"), "wikidata_id": area.get("wikidata"),
                "south": south, "west": west, "north": north, "east": east, "found": counted.get("found"),
                "geojson_file": "areas.json.gz" if area else None, "geojson_index": ordinal if area else None,
            })
    recipe = details.get("recipe")
    if recipe:
        insert(db, "recipes", {
            **key, "type": recipe["type"], "sql": recipe.get("sql"), "from_number": recipe.get("from_version"),
            "table_number": recipe.get("table"),
        })
        for ordinal, item in enumerate(recipe.get("inputs") or []):
            insert(db, "recipe_inputs", {
                **key, "ordinal": ordinal, "input_asset_id": item["id"], "input_number": item["version"],
                "input_title": item["title"],
            })
    # A table from an analysis job: every document of the job, and what it gave.
    for source in details.get("sources") or []:
        insert(db, "analysis_artifact_sources", {**key, **source})


class PartialNotSaved(AppError):
    """A partial conversion of the original of a complete current version, which stays current."""


def keep_complete(db: sqlite3.Connection, asset_id: str, details: dict[str, Any]) -> None:
    """A partial conversion, such as when Docling Serve fails on some pages, does not replace a complete current
    version of the same original (with --again or /library reconvert). Of new or changed content it is saved: it is
    then the only conversion there is."""
    if details.get("status") != "partial":
        return
    origin = sources.origin_number("a.asset_id", "a.current_number")
    row = db.execute(f"""
        SELECT a.current_number FROM assets a
        JOIN acquisitions q ON q.asset_id = a.asset_id AND q.number = {origin}
        WHERE a.asset_id = ? AND a.state = 'live' AND q.original_sha256 = ?
          AND NOT EXISTS (SELECT 1 FROM conversions c WHERE c.asset_id = a.asset_id AND c.number = {origin}
                          AND c.status = 'partial')""", (asset_id, details.get("original_sha256"))).fetchone()
    if row:
        warnings = details.get("warnings") or []
        problem = f" The first problem: {str(warnings[0])[:200]}" if warnings else ""
        raise PartialNotSaved(
            f"Only part of it was converted ({len(warnings) or 'some'} problems), so it was not saved. Version "
            f"{row[0]} is complete and stays the current version.{problem}"
        )


def write_document_facts(db: sqlite3.Connection, key: dict[str, Any], origin: dict[str, Any], details: dict[str, Any]) -> None:
    insert(db, "document_versions", {
        **key, "format": details.get("format", "html"), "pages": details.get("pages"), "texts": details["texts"],
        "tables": details["tables"],
    })
    insert(db, "acquisitions", {
        "acquisition_id": str(uuid4()), **key, "source_kind": "web" if origin["type"] == "web" else "file",
        "locator": origin.get("url") or origin["path"], "final_url": details.get("url"),
        "original_sha256": details["original_sha256"], "bytes": details["original_bytes"], "retrieved": now(),
    })
    insert(db, "conversions", {
        # The worker says which Docling converted it. The app runs docling-slim; the command-line tools run docling.
        **key, "converter": details.get("converter", "docling"),
        "docling": details.get("docling") or package_version("docling-slim") or package_version("docling"),
        "docling_core": details.get("docling_core") or package_version("docling-core"), "endpoint": details.get("endpoint"),
        "status": details.get("status", "success"),
        **({"job_no": details["job_no"], "ordinal": details["ordinal"]} if details.get("job_no") else {}),
        # How it was made (plan of Docling's models, §3.6): only what the converter reported, else unknown.
        **{name: details.get(name) for name in MADE_BY},
    })
    for ordinal, message in enumerate(details.get("warnings") or [], 1):
        insert(db, "conversion_warnings", {**key, "ordinal": ordinal, "message": str(message)[:500]})


# Reading assets back, in the form that the API and the tools use

def grouped(db: sqlite3.Connection, table: str, ids: str, order: str = "") -> dict[tuple[str, int], list[sqlite3.Row]]:
    found = defaultdict(list)
    query = f"SELECT * FROM {table} WHERE asset_id IN (SELECT value FROM json_each(?)) ORDER BY asset_id, number"
    for row in db.execute(f"{query}{', ' + order if order else ''}", (ids,)):
        found[row["asset_id"], row["number"]].append(row)
    return found


FACT_TABLES = (
    ("table_versions", ""), ("table_columns", "ordinal"), ("column_options", "column_ordinal, ordinal"),
    ("searches", ""), ("search_tags", "ordinal"), ("search_kinds", "ordinal"), ("areas", "ordinal"),
    ("recipes", ""), ("recipe_inputs", "ordinal"), ("document_versions", ""), ("acquisitions", ""),
    ("conversions", ""), ("document_edits", ""),
)
# The columns of conversions that say how a version was made, as the converter reported them.
MADE_BY = ("pipeline", "model", "model_repo", "model_revision", "engine", "engine_version", "reported")


def wikidata_kind(row: sqlite3.Row) -> dict[str, str]:
    return {"id": row["wikidata_id"], "label": row["label"], "description": row["description"]}


def table_version(row: sqlite3.Row, facts: dict[str, Any]) -> dict[str, Any]:
    key = row["asset_id"], row["number"]
    table = facts["table_versions"][key][0]
    options = defaultdict(list)
    for option in facts["column_options"][key]:
        options[option["column_ordinal"]].append(option["label"])
    columns = []
    for column in facts["table_columns"][key]:
        item = {name: column[name] for name in ("name", "type", "role", "filled", "kind")}
        if column["ordinal"] in options:
            item["options"] = options[column["ordinal"]]
        columns.append(item)
    version = {
        "number": row["number"], "created": row["created"], "rows": table["rows"], "bytes": row["bytes"],
        "columns": columns, "what": table["what"], "source": table["source"], "by_area": [], "extra": {},
    }
    if table["found"] is not None:
        version["found"] = table["found"]
    if table["years_note"]:
        version["extra"]["years"] = table["years_note"]
    if facts["searches"][key]:
        search = facts["searches"][key][0]
        version["by_area"] = [
            {"name": area["name"], "found": area["found"]} for area in facts["areas"][key] if area["found"] is not None
        ]
        kinds = facts["search_kinds"][key]
        if used := [kind for kind in kinds if kind["used"]]:
            version["extra"]["kind_used"] = wikidata_kind(used[0])
        if others := [wikidata_kind(kind) for kind in kinds if not kind["used"]]:
            version["extra"]["other_kinds"] = others
        version["circle"] = {
            "lat": search["around_lat"], "lon": search["around_lon"], "radius_km": search["around_km"],
            "label": search["circle_label"],
        } if search["circle_label"] is not None else None
    if facts["recipes"][key]:
        made = facts["recipes"][key][0]
        recipe = {"type": made["type"]}
        if made["sql"] is not None:
            recipe["sql"] = made["sql"]
        if made["from_number"] is not None:
            recipe["from_version"] = made["from_number"]
        if made["table_number"] is not None:
            recipe["table"] = made["table_number"]
        if made["type"] in WITH_INPUTS or facts["recipe_inputs"][key]:
            recipe["inputs"] = [
                {"id": item["input_asset_id"], "version": item["input_number"], "title": item["input_title"]}
                for item in facts["recipe_inputs"][key]
            ]
        version["recipe"] = recipe
    return version


def converted_key(asset_id: str, number: int, facts: dict[str, Any]) -> tuple[str, int]:
    """The version whose acquisition and conversion count: an edited version has none (document_edits.py)."""
    edit = next(iter(facts["document_edits"][asset_id, number]), None)
    return asset_id, edit["origin_number"] if edit else number


def document_version(row: sqlite3.Row, facts: dict[str, Any]) -> dict[str, Any]:
    key = row["asset_id"], row["number"]
    origin = converted_key(*key, facts)
    # The description of a collection was written by the app: it has no acquisition.
    document, acquisition = facts["document_versions"][key][0], next(iter(facts["acquisitions"][origin]), None)
    version = {
        "number": row["number"], "created": row["created"], "bytes": row["bytes"], "title": row["title"],
        "texts": document["texts"], "tables": document["tables"], "format": document["format"],
    }
    # A file's path is for the app only: the tools give models the address of a web page, never a path.
    if acquisition and acquisition["source_kind"] == "web":
        version["url"] = acquisition["final_url"] or acquisition["locator"]
    elif acquisition:
        version["path"] = acquisition["locator"]
    if acquisition:
        version["original_bytes"] = acquisition["bytes"]
    if document["pages"] is not None:
        version["pages"] = document["pages"]
    # How it was made. The Docling Serve address stays in the catalogue.
    if conversion := next(iter(facts["conversions"][origin]), None):
        version["conversion"] = {
            name: conversion[name] for name in ("converter", "docling", "docling_core", "status", *MADE_BY)
            if conversion[name] is not None
        }
    if edit := next(iter(facts["document_edits"][key]), None):
        version["edited"] = {"from_version": edit["parent_number"], "converted_version": edit["origin_number"], "by": edit["made_by"],
                             "job": edit["job_no"]}
    return version


def origin_of(asset: sqlite3.Row, versions: list[sqlite3.Row], facts: dict[str, Any]) -> dict[str, Any]:
    """Where the asset came from: what its first version that is still here says."""
    origin = {"type": asset["origin_type"]}
    first = converted_key(asset["asset_id"], versions[0]["number"], facts)
    if asset["origin_type"] == "search" and facts["searches"][first]:
        origin.update(key=asset["origin_key"], query=facts["searches"][first][0]["query_text"])
    elif asset["origin_type"] == "web" and facts["acquisitions"][first]:
        acquisition = facts["acquisitions"][first][0]
        origin.update(key=asset["origin_key"], url=acquisition["locator"])
        if acquisition["final_url"] and acquisition["final_url"] != acquisition["locator"]:
            origin["final_url"] = acquisition["final_url"]
    elif asset["origin_type"] == "file" and facts["acquisitions"][first]:
        origin["path"] = facts["acquisitions"][first][0]["locator"]
    elif asset["origin_type"] == "collection":
        origin["key"] = asset["origin_key"]
    return origin


def assemble(db: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Assets as the API gives them, with their live versions. A few queries, whatever the number of assets."""
    if not rows:
        return []
    ids = json.dumps([row["asset_id"] for row in rows])
    versions = defaultdict(list)
    for row in db.execute(
        "SELECT * FROM versions WHERE state = 'live' AND asset_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY asset_id, number", (ids,),
    ):
        versions[row["asset_id"]].append(row)
    facts = {table: grouped(db, table, ids, order) for table, order in FACT_TABLES}
    memberships = defaultdict(list)
    for member in db.execute("""
            SELECT m.asset_id, c.collection_id, c.name, m.path FROM collection_members m
            JOIN collections c ON c.collection_id = m.collection_id AND c.state = 'live'
            WHERE m.asset_id IN (SELECT value FROM json_each(?)) ORDER BY c.name_key""", (ids,)):
        memberships[member["asset_id"]].append(
            {"id": member["collection_id"], "name": member["name"], "path": member["path"]})
    metadata = document_metadata.read(db, [row["asset_id"] for row in rows if row["kind"] == "document"])
    assets = []
    for row in rows:
        live = versions[row["asset_id"]]
        if not live:
            continue
        build = table_version if row["kind"] == "table" else document_version
        assets.append({
            "id": row["asset_id"], "kind": API_KINDS[row["kind"]], "title": row["title"], "created": row["created"],
            "origin": origin_of(row, live, facts), "license": row["license"], "last_version": row["last_number"],
            "versions": [build(version, facts) for version in live],
            "collections": memberships[row["asset_id"]],
            **({"metadata": {key: value for key, value in metadata.get(row["asset_id"], {}).items() if key != "title"},
                "title_set": "title" in metadata.get(row["asset_id"], {})} if row["kind"] == "document" else {}),
        })
    return assets


def refresh_asset(db: sqlite3.Connection, asset_id: str) -> None:
    """The current version of an asset is its latest live one. An asset without one is in the trash.

    A document has the title of its current version, unless the user or a model gave it one (document_metadata.py). A table
    version has no title of its own, so a table keeps its.
    """
    pages.raise_revision(db, "assets")
    db.execute("""
        UPDATE assets SET
          current_number = (SELECT max(number) FROM versions WHERE asset_id = ?1 AND state = 'live'),
          title = coalesce(
            (SELECT json_extract(value, '$') FROM document_metadata WHERE asset_id = ?1 AND field = 'title'),
            (SELECT title FROM versions WHERE asset_id = ?1 AND state = 'live' ORDER BY number DESC LIMIT 1), title),
          updated = coalesce(
            (SELECT created FROM versions WHERE asset_id = ?1 AND state = 'live' ORDER BY number DESC LIMIT 1), updated),
          state = CASE WHEN EXISTS (SELECT 1 FROM versions WHERE asset_id = ?1 AND state = 'live') THEN 'live' ELSE 'trash' END
        WHERE asset_id = ?1""", (asset_id,))
    follow_description(db, asset_id)


def follow_description(db: sqlite3.Connection, asset_id: str) -> None:
    """A collection is in the trash when its description document is, and comes back with it. A collection that
    comes back while another has its name gets "(restored)" after its name."""
    state = db.execute("SELECT state FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
    collection = db.execute("SELECT * FROM collections WHERE description_asset = ?", (asset_id,)).fetchone()
    if not state or not collection or collection["state"] == state[0]:
        return
    name = collection["name"]
    while state[0] == "live" and db.execute(
            "SELECT 1 FROM collections WHERE name_key = ? AND state = 'live'", (name.casefold(),)).fetchone():
        name = f"{name} (restored)"
    db.execute("UPDATE collections SET state = ?, name = ?, name_key = ?, updated = ? WHERE collection_id = ?",
               (state[0], name, name.casefold(), now(), collection["collection_id"]))
    pages.raise_revision(db, "collections")


def set_state(db: sqlite3.Connection, operation: dict[str, Any], state: str) -> None:
    db.execute(
        "UPDATE storage_operations SET state = ?, updated = ? WHERE operation_id = ?",
        (state, now(), operation["operation_id"]),
    )


def new_operation(
    db: sqlite3.Connection, action: str, asset_id: str, number: int, source: str | None, target: str,
    job_item: str | None = None,
) -> dict[str, Any]:
    identifier = str(uuid4())
    operation = {
        "operation_id": identifier, "action": action, "asset_id": asset_id, "number": number,
        "source_folder": source or f"staging/{identifier}", "target_folder": target, "state": "reserved",
        "created": now(), "updated": now(), "job_item": job_item,
    }
    insert(db, "storage_operations", operation)
    return operation


def new_asset_id(db: sqlite3.Connection) -> str:
    """An id whose first 8 characters no other asset has, also in the trash or still being written."""
    while True:
        identifier = str(uuid4())
        taken = db.execute(
            "SELECT 1 FROM assets WHERE substr(asset_id, 1, 8) = ?1 "
            "UNION ALL SELECT 1 FROM storage_operations WHERE substr(asset_id, 1, 8) = ?1", (identifier[:8],),
        ).fetchone()
        if not taken:
            return identifier


def commit_move(db: sqlite3.Connection, operation: dict[str, Any]) -> None:
    """The rows of a move to or from the trash, once its folder has moved."""
    asset_id, number = operation["asset_id"], operation["number"]
    # Before the fix of Astra's R2, the last version moved with its asset folder: then a folder is the asset's.
    whole_folder = f"assets/{asset_id}" in (operation["source_folder"], operation["target_folder"])
    if operation["action"] == "trash":
        # whole_asset: the version was the last live one, so the asset went to the trash with it.
        whole = whole_folder or not db.execute(
            "SELECT 1 FROM versions WHERE asset_id = ? AND number != ? AND state = 'live'", (asset_id, number),
        ).fetchone()
        insert(db, "trash_moves", {
            "move_id": operation["operation_id"], "asset_id": asset_id, "number": number, "whole_asset": int(whole),
            "moved": now(), "from_folder": operation["source_folder"], "to_folder": operation["target_folder"],
            "restored": None,
        })
        folder, state = operation["target_folder"] + (f"/v{number}" if whole_folder else ""), "trash"
    else:
        # A version is in the trash at most once.
        move = db.execute(
            "SELECT move_id FROM trash_moves WHERE asset_id = ? AND number = ? AND restored IS NULL", (asset_id, number),
        ).fetchone()
        db.execute("UPDATE trash_moves SET restored = ? WHERE move_id = ?", (now(), move["move_id"]))
        folder, state = operation["target_folder"] + (f"/v{number}" if whole_folder else ""), "live"
    db.execute("UPDATE versions SET state = ?, folder = ? WHERE asset_id = ? AND number = ?", (state, folder, asset_id, number))
    refresh_asset(db, asset_id)
    set_state(db, operation, "committed")


# The folders in staging/ of conversions that run outside the store lock.
CONVERTING = "convert_"


PIPELINES = ("standard", "vlm", "simple", "import")


def made_with(model: Any, pipeline: Any) -> tuple[str | None, str | None]:
    """The filters of /library --model and --pipeline, checked. A model is named as Docling does, or as its CLI does."""
    if model not in (None, ""):
        if not isinstance(model, str) or len(model.strip()) > 100:
            raise AppError("--model is the name of one of Docling's presets, such as granite_docling_v2_500m.")
        model = model.strip().lower().replace("-", "_")
    if pipeline not in (None, "") and pipeline not in PIPELINES:
        raise AppError(f"--pipeline is one of {', '.join(PIPELINES)}.")
    return model or None, pipeline or None


class AssetStore:
    def __init__(self, catalogue: Catalogue | None = None) -> None:
        """Without a catalogue, the store opens one of its own, and closes it."""
        self.home = paths.prepare()
        self.directory = paths.assets_dir()
        self.staging = paths.staging_dir()
        self.trash = paths.trash_dir()
        self.lock = RLock()
        self.owns_catalogue = catalogue is None
        self.catalogue = catalogue or Catalogue(paths.catalogue_file())
        try:
            self.recover()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.owns_catalogue:
            self.catalogue.close()

    # Reading

    def select(self, where: str, values: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.catalogue.reading() as db:
            rows = db.execute(f"SELECT * FROM assets WHERE {LIVE} AND {where}", values).fetchall()
            return assemble(db, rows)

    def read(self, identifier: str) -> dict[str, Any] | None:
        return next(iter(self.select("asset_id = ?", (identifier,))), None)

    def all(self, kind: str | None = None) -> list[dict[str, Any]]:
        """All assets, or those of one kind, with the one that changed last first."""
        condition, values = ("kind = ?", (KINDS[kind],)) if kind else ("1", ())
        return self.select(f"{condition} ORDER BY updated DESC, asset_id DESC", values)

    def find(self, key: str, kind: str = STRUCTURED) -> dict[str, Any] | None:
        """The asset with the results of a search, or the document of a web page."""
        return next(iter(self.select("kind = ? AND origin_key = ?", (KINDS[kind], key))), None)

    def resolve(self, wanted: str, kind: str = STRUCTURED) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """The asset and version that a reference such as 3f0c1a2b_v1 means: a table, or else a document."""
        match = REFERENCE.fullmatch(wanted) if isinstance(wanted, str) else None
        if not match:
            return None
        for asset in self.select("substr(asset_id, 1, 8) = ? AND kind = ?", (match[1], KINDS[kind])):
            for version in asset["versions"]:
                if version["number"] == int(match[2]):
                    return asset, version
        return None

    # Writing a version

    def save(
        self, existing: dict[str, Any] | None, kind: str, title: str | None, origin: dict[str, Any], license_text: str,
        stage: Callable[[Path], dict[str, Any]], facts: Callable[[sqlite3.Connection, dict[str, Any], dict[str, Any]], None],
        job_item: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Writes a new version, of the existing asset or of a new one. stage writes the files in a folder."""
        operation = self.reserve(existing["id"] if existing else None, job_item)
        asset_id, number = operation["asset_id"], operation["number"]
        key = {"asset_id": asset_id, "number": number}
        folder = self.home / operation["source_folder"]
        try:
            folder.mkdir(mode=0o700)
            measured = stage(folder)
            files = fingerprint(folder)
            created = now()

            def record(db: sqlite3.Connection) -> None:
                if not existing:
                    insert(db, "assets", {
                        "asset_id": asset_id, "kind": kind, "title": title or measured["title"], "created": created,
                        "updated": created, "license": license_text, "origin_type": origin["type"],
                        "origin_key": origin.get("key"), "last_number": number, "current_number": None, "state": "live",
                    })
                insert(db, "versions", {
                    **key, "created": created, "title": measured.get("title") if kind == "document" else None,
                    "folder": operation["target_folder"], "bytes": sum(file["bytes"] for file in files), "state": "pending",
                })
                for file in files:
                    insert(db, "files", {**key, **file})
                facts(db, key, measured)
                set_state(db, operation, "staged")

            self.catalogue.write(record)
        except Exception:
            self.abandon(operation)
            raise
        try:
            self.place(operation)
        except OSError as error:
            self.quarantine(operation)
            raise AppError("The new version could not be saved.") from error
        self.publish(operation)
        asset = self.read(asset_id)
        return asset, next(version for version in asset["versions"] if version["number"] == number)

    def reserve(self, asset_id: str | None, job_item: str | None = None) -> dict[str, Any]:
        def change(db: sqlite3.Connection) -> dict[str, Any]:
            if asset_id:
                number = db.execute(
                    "UPDATE assets SET last_number = last_number + 1 WHERE asset_id = ? RETURNING last_number", (asset_id,),
                ).fetchone()[0]
                identifier = asset_id
            else:
                identifier, number = new_asset_id(db), 1
            return new_operation(db, "publish", identifier, number, None, f"assets/{identifier}/v{number}", job_item)

        return self.catalogue.write(change)

    def place(self, operation: dict[str, Any]) -> None:
        source, target = self.home / operation["source_folder"], self.home / operation["target_folder"]
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.exists():
            # Not from this catalogue, such as a copy by hand. Kept, in the trash.
            target.rename(self.trash_folder(f"{operation['asset_id']}_{target.name}"))
        source.rename(target)
        sync(target.parent)

    def publish(self, operation: dict[str, Any]) -> None:
        def change(db: sqlite3.Connection) -> None:
            if operation["job_item"]:
                analysis_steps.check_publication(db, operation["job_item"])
                agent_task_inputs.check_publication(db, operation["job_item"])
            key = (operation["asset_id"], operation["number"])
            db.execute("UPDATE versions SET state = 'live' WHERE asset_id = ? AND number = ?", key)
            # Also the title of a document, from its new version.
            refresh_asset(db, operation["asset_id"])
            set_state(db, operation, "committed")

        try:
            self.catalogue.write(change)
        except ItemFailed:
            # The files have already been placed. Keep them out of the library and release this item for Retry.
            self.quarantine(operation)
            raise

    def abandon(self, operation: dict[str, Any]) -> None:
        """Stops an operation before anything is in the catalogue. Its staged files, if any, go to the trash."""
        folder = self.home / operation["source_folder"]
        if operation["action"] == "publish" and folder.is_dir():
            if any(folder.iterdir()):
                folder.rename(self.trash_folder(f"unfinished_{operation['asset_id']}_v{operation['number']}"))
            else:
                folder.rmdir()
        self.catalogue.write(lambda db: set_state(db, operation, "abandoned"))

    def quarantine(self, operation: dict[str, Any]) -> None:
        """An unsafe or withdrawn version. Keep its files in the trash and leave the last live version current."""
        moved = None
        for name in ("target_folder", "source_folder"):
            folder = self.home / operation[name]
            if folder.is_dir():
                moved = self.trash_folder(f"damaged_{operation['asset_id']}_v{operation['number']}")
                folder.rename(moved)
                break

        def change(db: sqlite3.Connection) -> None:
            db.execute(
                "UPDATE versions SET state = 'quarantined', folder = ? WHERE asset_id = ? AND number = ?",
                (str(moved.relative_to(self.home)) if moved else operation["target_folder"], operation["asset_id"],
                 operation["number"]),
            )
            refresh_asset(db, operation["asset_id"])
            set_state(db, operation, "quarantined")

        self.catalogue.write(change)

    def recover(self) -> None:
        """Finishes the operations that a crash stopped, or puts their files in the trash.

        Of the other folders, it reads only staging/: a conversion that a crash stopped left a convert_ folder there.
        """
        with self.catalogue.reading() as db:
            operations = [dict(row) for row in db.execute(
                "SELECT * FROM storage_operations WHERE state IN ('reserved', 'staged') ORDER BY created")]
        for operation in operations:
            with self.lock:
                self.recover_operation(operation)
        for folder in sorted(self.staging.glob(f"{CONVERTING}*")):
            self.discard_staged(folder, "unfinished_")

    def recover_operation(self, operation: dict[str, Any]) -> None:
        source, target = self.home / operation["source_folder"], self.home / operation["target_folder"]
        if operation["action"] != "publish":
            # The rename is the only change of files: it happened, or it didn't.
            if target.exists() and not source.exists():
                self.catalogue.write(lambda db: commit_move(db, operation))
            else:
                self.catalogue.write(lambda db: set_state(db, operation, "abandoned"))
            return
        if operation["state"] == "reserved":
            self.abandon(operation)
            return
        with self.catalogue.reading() as db:
            files = [dict(row) for row in db.execute(
                "SELECT name, bytes, sha256 FROM files WHERE asset_id = ? AND number = ?",
                (operation["asset_id"], operation["number"]))]
        if not target.exists() and matches(source, files):
            self.place(operation)
        elif source.exists() or not matches(target, files):
            self.quarantine(operation)
            return
        try:
            self.publish(operation)
        except ItemFailed:
            # publish quarantined the withdrawn output. The item will check its inputs on Resume.
            return

    # The trash

    def trash_folder(self, name: str) -> Path:
        """A new folder in the trash. Nothing in the trash is ever deleted by the app."""
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.trash.mkdir(parents=True, exist_ok=True, mode=0o700)
        for number in count(1):
            folder = self.trash / f"{stamp}{f'_{number}' if number > 1 else ''}" / name
            # mkdir itself decides: jobs move folders to the trash from several threads in the same second.
            try:
                folder.parent.mkdir(mode=0o700)
            except FileExistsError:
                continue
            return folder
        raise AssertionError

    def move(self, action: str, asset_id: str, number: int, source: str, target: str) -> None:
        """Moves a folder to or from the trash. Once the folder has moved, the move is always finished."""
        operation = self.catalogue.write(lambda db: new_operation(db, action, asset_id, number, source, target))
        source_path, target_path = self.home / source, self.home / target
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            source_path.rename(target_path)
        except OSError:
            # An error can also come after the rename: what is on the disk decides.
            if source_path.exists() or not target_path.exists():
                self.catalogue.write(lambda db: set_state(db, operation, "abandoned"))
                raise
        for folder in dict.fromkeys((target_path.parent, source_path.parent)):
            try:
                sync(folder)
            except OSError as error:
                # The rename is done, and the catalogue must say so. Only a power cut could still undo it.
                print(f"Earth Explorer: {folder} could not be synced: {error}", file=sys.stderr)
        self.catalogue.write(lambda db: commit_move(db, operation))

    def move_to_trash(self, identifier: Any, number: Any) -> None:
        """Moves one version to the trash, or the whole asset folder with its last version."""
        with self.lock:
            asset = self.read(identifier) if isinstance(identifier, str) and UUID.fullmatch(identifier) else None
            numbers = [version["number"] for version in asset["versions"]] if asset else []
            if type(number) is not int or number not in numbers:
                raise AppError("This dataset no longer exists.")
            # Only the folder of the version moves, also of the last one, so that versions come back in any order.
            target = self.trash_folder(identifier) / f"v{number}"
            try:
                self.move("trash", identifier, number, f"assets/{identifier}/v{number}", str(target.relative_to(self.home)))
            except OSError as error:
                raise AppError("This dataset could not be moved to the trash.") from error

    def named_documents(self, ids: Any, number: Any = None) -> list[tuple[dict[str, Any], list[int]]]:
        """The documents that /library delete or /library reconvert names: full ids, their first 8 characters, or
        references such as 08ea0d35_v2. Returns each with the numbers of its versions that are meant: number, the
        version in a reference, or all. Tables and descriptions of collections are refused."""
        if isinstance(ids, str):
            ids = [ids]
        if not isinstance(ids, list) or not 0 < len(ids) <= 100 or not all(isinstance(item, str) for item in ids):
            raise AppError("Give 1 to 100 documents, such as 08ea0d35.")
        if number is not None and (type(number) is not int or number < 1):
            raise AppError("--version is the number of a version, such as 2.")
        found: list[tuple[dict[str, Any], list[int]]] = []
        for wanted in ids:
            base, _, given = wanted.strip().lower().partition("_v")
            if given and not given.isdigit():
                base = ""
            with self.catalogue.reading() as db:
                row = db.execute(f"SELECT * FROM assets WHERE {LIVE} AND substr(asset_id, 1, 8) = ? "
                                 "AND (length(?) = 8 OR asset_id = ?)", (base[:8], base, base)).fetchone() \
                    if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f-]{27})?", base) else None
                asset = with_references(assemble(db, [row])[0]) if row else None
            if not asset:
                raise AppError(f"There is no document {wanted} in the library. It may be in the trash.")
            if asset["kind"] == STRUCTURED:
                raise AppError(f"{wanted} is a table: delete it in /assets.")
            if asset["origin"]["type"] == "collection":
                raise AppError(f"{wanted} is the description of a collection: use /collections.")
            numbers = [version["number"] for version in asset["versions"]]
            chosen = number if number is not None else int(given) if given else None
            if chosen is not None and chosen not in numbers:
                raise AppError(f"“{asset['title']}” has no version {chosen}. Its versions: "
                               f"{', '.join(str(item) for item in numbers)}.")
            if asset["id"] not in [item["id"] for item, _ in found]:
                found.append((asset, [chosen] if chosen is not None else numbers))
        return found

    def busy_with(self, asset_id: str) -> str | None:
        """The job that writes to a document now, or that reads it for an analysis, such as “#12”, or None."""
        with self.catalogue.reading() as db:
            row = db.execute("""
                SELECT i.job_no FROM library_add_items i
                JOIN job_items j ON j.job_no = i.job_no AND j.ordinal = i.ordinal JOIN jobs b ON b.job_no = i.job_no
                WHERE i.expected_asset = ? AND b.state = 'running' AND j.state IN ('waiting', 'running')
                UNION
                SELECT r.job_no FROM library_reconvert_items r
                JOIN job_items j ON j.job_no = r.job_no AND j.ordinal = r.ordinal JOIN jobs b ON b.job_no = r.job_no
                WHERE r.asset_id = ? AND b.state IN ('scanning', 'waiting_for_start', 'running')
                  AND j.state IN ('planned', 'waiting', 'running')
                UNION
                -- Also a document that was read already: the rest of the job may still need it.
                SELECT s.job_no FROM analysis_sources s JOIN jobs b USING (job_no)
                WHERE s.asset_id = ? AND s.excluded IS NULL AND b.state = 'running'
                LIMIT 1""", (asset_id, asset_id, asset_id)).fetchone()
            return f"#{row[0]}" if row else None

    def delete_documents(self, ids: Any, number: Any = None, expected: Any = None) -> int:
        """/library delete: moves the versions to the trash, all of a document or one. Refused while a job writes
        to one of them. expected: {asset id: [version numbers]} that the confirmation showed; anything else is
        refused before the first move (review L6). The lock keeps a save from coming between. Returns how many
        versions moved."""
        with self.lock:
            found = self.named_documents(ids, number)
            if expected is not None:
                if not isinstance(expected, dict) or set(expected) != {asset["id"] for asset, _ in found}:
                    raise AppError("The documents changed since you were asked. Nothing was moved. Ask again.")
                for asset, numbers in found:
                    shown = expected[asset["id"]]
                    if not isinstance(shown, list) or not all(type(item) is int for item in shown) \
                            or sorted(shown) != sorted(numbers):
                        raise AppError(f"“{asset['title']}” changed since you were asked: it has versions "
                                       f"{', '.join(str(item) for item in numbers)} now. Nothing was moved. Ask again.")
            for asset, _ in found:
                job = self.busy_with(asset["id"])
                if job:
                    raise AppError(f"Job {job} uses “{asset['title']}”. Wait for it, or stop it, and delete then.")
            moved = 0
            for asset, numbers in found:
                for version_number in numbers:
                    self.move_to_trash(asset["id"], version_number)
                    moved += 1
            return moved

    def in_trash(self) -> list[dict[str, Any]]:
        """What was moved to the trash and not restored, latest first."""
        with self.catalogue.reading() as db:
            return [dict(row) for row in db.execute("""
                SELECT m.move_id, m.asset_id, m.number, m.whole_asset, m.moved, m.to_folder, a.kind, a.title
                FROM trash_moves m JOIN assets a USING (asset_id)
                WHERE m.restored IS NULL ORDER BY m.moved DESC""")]

    def restore(self, move_id: str) -> dict[str, Any]:
        """Puts a version back from the trash, where it was."""
        with self.lock:
            with self.catalogue.reading() as db:
                move = db.execute("""
                    SELECT m.*, a.kind, a.origin_key, a.state FROM trash_moves m JOIN assets a USING (asset_id)
                    WHERE m.move_id = ? AND m.restored IS NULL""", (move_id,)).fetchone()
                other = move and move["state"] == "trash" and move["origin_key"] and db.execute(
                    f"SELECT title FROM assets WHERE {LIVE} AND kind = ? AND origin_key = ?",
                    (move["kind"], move["origin_key"])).fetchone()
            if not move:
                raise AppError(f"The trash has nothing called {move_id}.")
            if other:
                raise AppError(f"“{other['title']}” has the same origin. Move it to the trash first.")
            source, target = move["to_folder"], move["from_folder"]
            if target == f"assets/{move['asset_id']}" and (self.home / target).exists():
                # A whole asset folder from before the fix of R2, and other versions came back first.
                source, target = f"{source}/v{move['number']}", f"{target}/v{move['number']}"
            if (self.home / target).exists():
                raise AppError(f"{target} exists already.")
            if not (self.home / source).is_dir():
                raise AppError(f"{source} is no longer in the trash.")
            self.move("restore", move["asset_id"], move["number"], source, target)
            return self.read(move["asset_id"])

    # Tables

    def add(
        self, title: str, origin: dict[str, Any], license_text: str, write: Callable[[Path], Any], *,
        areas: list[dict[str, Any]], details: dict[str, Any], replaces: str | None = None,
        schema: list[dict[str, Any]] | None = None, job_item: str | None = None,
        check: Callable[[sqlite3.Connection], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Saves a table as a new asset, or as a new version of one.

        That is the asset to replace, or else the one with the results of the same search.
        The schema has the kinds of column that the Parquet file can't tell, such as a choice and its options.
        A search has its request and query in origin. job_item: the ID of what saves it, which saves only once (saved_by).
        check: called in the transaction that saves; when it raises, nothing is saved.
        """
        def facts(db: sqlite3.Connection, key: dict[str, Any], measured: dict[str, Any]) -> None:
            if check:
                check(db)
            write_table_facts(db, key, measured, details, search, areas)

        with self.lock:
            asset = self.read(replaces) if replaces else self.find(origin["key"]) if "key" in origin else None

            def stage(folder: Path) -> dict[str, Any]:
                write(folder / "data.parquet")
                rows, columns = describe_table(folder / "data.parquet")
                described(columns, schema or [])
                (folder / "areas.json.gz").write_bytes(gzip.compress(json.dumps(areas).encode()))
                return {"rows": rows, "columns": columns}

            search = origin if origin["type"] == "search" else None
            return self.save(
                asset, "table", title, origin, license_text, stage, facts, job_item,
            )

    def table_path(self, asset: dict[str, Any], version: dict[str, Any]) -> Path:
        return self.directory / asset["id"] / f"v{version['number']}" / "data.parquet"

    def load(
        self, asset: dict[str, Any], version: dict[str, Any], condition: str | None = None, values: tuple[Any, ...] = (),
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """What the map needs: the name, position and link of each row, and the areas. The condition chooses rows."""
        path = self.table_path(asset, version)
        try:
            areas = json.loads(gzip.decompress(path.with_name("areas.json.gz").read_bytes()))
            return read_items(path, version["columns"], condition, values), areas
        except (OSError, EOFError, ValueError, duckdb.Error) as error:
            raise AppError(f"The dataset “{asset['title']}” could not be read.") from error

    def page(self, wanted: Any, offset: Any, limit: Any, sort: Any, descending: Any) -> dict[str, Any]:
        """Some rows of a table, to read in the app."""
        found = self.resolve(wanted) if isinstance(wanted, str) else None
        if not found:
            raise AppError("This dataset no longer exists.")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_PAGE_ROWS:
            raise AppError("This part of the table does not exist.")
        asset, version = found
        columns = [column["name"] for column in version["columns"]]
        try:
            rows = read_rows(self.table_path(asset, version), columns, offset, limit, sort, descending is True)
        except (OSError, duckdb.Error) as error:
            raise AppError(f"The dataset “{asset['title']}” could not be read.") from error
        return {"columns": version["columns"], "rows": rows, "total": version["rows"]}

    # Tables that people make and change

    def add_table(
        self, title: str, columns: list[dict[str, Any]], rows: list[list[Any]], recipe: dict[str, Any],
        license_text: str = "", replaces: str | None = None, job_item: str | None = None,
        sources: list[dict[str, Any]] | None = None, check: Callable[[sqlite3.Connection], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Saves a table that was made or changed in the app or the chat. The rows must fit the columns."""
        try:
            return self.add(
                title, {"type": recipe["type"]}, license_text, writer(columns, rows), areas=[], replaces=replaces,
                details={"what": title, "source": None, "by_area": [], "extra": {}, "recipe": recipe, "sources": sources},
                schema=schema(columns), job_item=job_item, check=check,
            )
        except OSError as error:
            raise AppError("The table could not be saved.") from error

    def create_table(self, title: Any, columns: Any) -> dict[str, Any]:
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
            raise AppError("Give the table a name of at most 200 characters.")
        asset, version = self.add_table(title.strip(), checked_columns(columns), [], {"type": "app"})
        return {"reference": reference(asset, version)}

    def editable(self, wanted: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        """The latest version of a table that can be changed."""
        found = self.resolve(wanted) if isinstance(wanted, str) else None
        if not found:
            raise AppError("This table no longer exists.")
        asset, version = found
        if asset["origin"]["type"] == "search":
            raise AppError("The results of a search can't be changed. Make an editable copy instead.")
        if version["number"] != asset["versions"][-1]["number"]:
            raise AppError(f"Only the latest version can be changed. That is version {asset['versions'][-1]['number']}.")
        return asset, version

    def save_edit(self, wanted: Any, columns: Any, rows: Any) -> dict[str, Any]:
        """Saves a table that was changed in the app, as its next version."""
        with self.lock:
            asset, version = self.editable(wanted)
            checked = checked_columns(columns)
            new_asset, new_version = self.add_table(
                asset["title"], checked, checked_rows(checked, rows), {"type": "edited", "from_version": version["number"]},
                asset["license"], replaces=asset["id"],
            )
        return {"reference": reference(new_asset, new_version)}

    def copy(self, wanted: Any) -> dict[str, Any]:
        """A new table with the same columns and rows, which can be changed, such as of search results."""
        found = self.resolve(wanted) if isinstance(wanted, str) else None
        if not found:
            raise AppError("This table no longer exists.")
        asset, version = found
        columns = current_columns(version)
        try:
            rows = checked_rows(columns, all_rows(self.table_path(asset, version), version))
        except duckdb.Error as error:
            raise AppError(f"The dataset “{asset['title']}” could not be read.") from error
        recipe = {"type": "copy", "inputs": [{"id": asset["id"], "version": version["number"], "title": asset["title"]}]}
        new_asset, new_version = self.add_table(f"{asset['title']} (copy)", columns, rows, recipe, asset["license"])
        return {"reference": reference(new_asset, new_version)}

    # Documents

    def document_path(self, asset: dict[str, Any], version: dict[str, Any]) -> Path:
        return self.directory / asset["id"] / f"v{version['number']}" / "document.dclx"

    def add_document(
        self, origin: dict[str, Any], license_text: str, convert: Callable[[Path], dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Converts and saves a document, as a new version if the same source was saved before.

        convert writes the DCLX file, and returns its title, its counts, the address after redirects, the format of
        the original and the size and SHA-256 of the original. It runs without the store lock, so a long conversion
        doesn't stop other saves (Astra's review, S1).
        """
        folder = self.stage_document()
        try:
            details = convert(folder / "document.dclx")
        except BaseException:
            self.discard_staged(folder, "failed_")
            raise
        return self.publish_document(origin, license_text, folder, details)

    def stage_document(self) -> Path:
        """A new folder in staging/, for a converter to write a document in."""
        folder = self.staging / f"{CONVERTING}{uuid4()}"
        folder.mkdir(mode=0o700)
        return folder

    def publish_document(
        self, origin: dict[str, Any], license_text: str, staged: Path, details: dict[str, Any],
        job_item: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Saves a document that a converter wrote in a folder of stage_document(). Holds the lock only for this.

        The asset is found again inside the lock, so two conversions of the same source give two versions of it.
        With job_item, a job item that was saved before (such as before a crash) is not saved again: its version is
        returned, and the new files go to the trash.
        """
        def move_in(folder: Path) -> dict[str, Any]:
            for path in staged.iterdir():
                path.rename(folder / path.name)
            staged.rmdir()
            return details

        try:
            with self.lock:
                saved = self.saved_by(job_item) if job_item else None
                if saved:
                    self.discard_staged(staged, "again_")
                    return saved
                asset = self.find(origin["key"], UNSTRUCTURED)
                return self.save(
                    asset, "document", None, origin, license_text, move_in,
                    lambda db, key, facts: write_document_facts(db, key, origin, facts), job_item,
                )
        except BaseException:
            if staged.exists():
                self.discard_staged(staged, "failed_")
            raise

    def publish_source(
        self, kind: str, locator: str, staged: Path, details: dict[str, Any], job_item: str, again: bool,
    ) -> tuple[sources.Decision, dict[str, Any] | None, dict[str, Any] | None]:
        """Saves a document that a job converted from a file or an address (kind file or web), as plan §6.2 decides
        inside the lock. An address keeps the key web:<address>, so read_webpage finds the same document.

        Returns what was done, and the asset and version. When nothing is saved (the same content is in the library,
        or this job item was saved before), the staged folder goes to the trash.
        """
        def move_in(folder: Path) -> dict[str, Any]:
            for path in staged.iterdir():
                path.rename(folder / path.name)
            staged.rmdir()
            return details

        origin = {"type": "web", "key": f"web:{locator}", "url": locator} if kind == "web" else {"type": "file", "path": locator}

        def facts(db: sqlite3.Connection, key: dict[str, Any], measured: dict[str, Any]) -> None:
            write_document_facts(db, key, origin, measured)
            sources.bind(db, kind, locator, key["asset_id"])

        try:
            with self.lock:
                saved = self.saved_by(job_item)
                if saved:
                    self.discard_staged(staged, "again_")
                    return sources.Decision("new" if saved[1]["number"] == 1 else "version", saved[0]["id"]), *saved
                with self.catalogue.reading() as db:
                    decision = sources.decide(db, kind, locator, details["original_sha256"], again)
                    if decision.expected == "version":
                        keep_complete(db, decision.asset_id, details)
                if decision.expected in ("unchanged", "link", "trash"):
                    self.discard_staged(staged, "same_")
                    if decision.expected == "link":
                        self.catalogue.write(lambda db: sources.bind(db, kind, locator, decision.asset_id))
                    found = self.read(decision.asset_id)
                    return decision, found, found["versions"][-1] if found else None
                existing = {"id": decision.asset_id} if decision.expected == "version" else None
                asset, version = self.save(existing, "document", None, origin, "", move_in, facts, job_item)
                return decision, asset, version
        except BaseException:
            if staged.exists():
                self.discard_staged(staged, "failed_")
            raise

    def publish_reconverted(
        self, asset_id: str, staged: Path, details: dict[str, Any], job_item: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Saves a new conversion of a document's original as its new version (/library reconvert). The source and
        the original stay the same."""
        def move_in(folder: Path) -> dict[str, Any]:
            for path in staged.iterdir():
                path.rename(folder / path.name)
            staged.rmdir()
            return details

        try:
            with self.lock:
                saved = self.saved_by(job_item)
                if saved:
                    self.discard_staged(staged, "again_")
                    return saved
                asset = self.read(asset_id)
                if not asset:
                    raise AppError("The document went to the trash after the scan.")
                with self.catalogue.reading() as db:
                    keep_complete(db, asset_id, details)
                origin = asset["origin"]
                return self.save(
                    {"id": asset_id}, "document", None, origin, asset["license"], move_in,
                    lambda db, key, facts: write_document_facts(db, key, origin, facts), job_item,
                )
        except BaseException:
            if staged.exists():
                self.discard_staged(staged, "failed_")
            raise

    def link_source(self, kind: str, locator: str, sha256: str, again: bool) -> sources.Decision:
        """Before a conversion: a source whose content is in the library only gets bound to it, without converting."""
        with self.lock:
            def change(db: sqlite3.Connection) -> sources.Decision:
                decision = sources.decide(db, kind, locator, sha256, again)
                if decision.expected == "link":
                    sources.bind(db, kind, locator, decision.asset_id)
                return decision

            return self.catalogue.write(change)

    def saved_by(self, job_item: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """The asset and version that a job item saved, also if they are in the trash now."""
        with self.catalogue.reading() as db:
            row = db.execute(
                "SELECT asset_id, number FROM storage_operations WHERE job_item = ? AND state = 'committed'", (job_item,),
            ).fetchone()
            if not row:
                return None
            found = db.execute("SELECT * FROM assets WHERE asset_id = ?", (row["asset_id"],)).fetchall()
            assembled = assemble(db, found)
        if not assembled:  # The whole asset is in the trash now.
            return {"id": row["asset_id"], "title": found[0]["title"], "state": "trash", "versions": []}, \
                {"number": row["number"], "state": "trash"}
        asset = assembled[0]
        version = next((version for version in asset["versions"] if version["number"] == row["number"]), None)
        return asset, version or {"number": row["number"], "state": "trash"}

    def discard_staged(self, folder: Path, prefix: str) -> None:
        """A conversion folder that will not be saved goes to the trash, as the app never deletes files."""
        folder.rename(self.trash_folder(f"{prefix}{folder.name}"))

    # Lists in pages, and one item by its reference

    def list_page(self, kind: str = STRUCTURED, cursor: Any = None, limit: Any = None,
                  collection: str | None = None, query: Any = None, model: Any = None,
                  pipeline: Any = None) -> dict[str, Any]:
        """The assets of one kind, latest first, a page at a time. The first page also has the total count and size.

        The descriptions of collections are left out: they show with their collection. collection: only the members
        of the collection with this id. query: only the assets with this text in their title, their path or address,
        or the name of a collection that they are in (case is ignored for A to Z). model and pipeline: only the
        documents whose current version was converted with this preset, or this pipeline (plan of Docling's models,
        §3.7).
        """
        query = query.strip()[:MAX_QUERY_LENGTH] if isinstance(query, str) else ""
        model, pipeline = made_with(model, pipeline)
        name = f"assets:{kind}{':' + collection if collection else ''}"
        if query:
            name += f":q{hashlib.sha256(query.encode()).hexdigest()[:16]}"
        if model or pipeline:
            name += f":m{model or ''}:p{pipeline or ''}"
        size, key = pages.page_size(limit), ("updated", "asset_id")
        after = pages.decode(cursor, name, key)
        # Which assets: the same for the page and for the total.
        chosen, values = "kind = ? AND origin_type != 'collection'", [KINDS[kind]]
        if collection:
            chosen += " AND asset_id IN (SELECT asset_id FROM collection_members WHERE collection_id = ?)"
            values.append(collection)
        if query:
            pattern = "%" + re.sub(r"([\\%_])", r"\\\1", query) + "%"
            chosen += (
                " AND (title LIKE ? ESCAPE '\\'"
                " OR asset_id IN (SELECT asset_id FROM acquisitions WHERE locator LIKE ? ESCAPE '\\')"
                " OR asset_id IN (SELECT m.asset_id FROM collection_members m JOIN collections c USING (collection_id)"
                " WHERE c.state = 'live' AND c.name LIKE ? ESCAPE '\\'))"
            )
            values += [pattern] * 3
        for column, value in (("model", model), ("pipeline", pipeline)):
            if value:
                chosen += (f" AND EXISTS (SELECT 1 FROM conversions c WHERE c.asset_id = assets.asset_id"
                           f" AND c.number = {sources.origin_number('assets.asset_id', 'assets.current_number')} AND c.{column} = ?)")
                values.append(value)
        condition, page_values = chosen, list(values)
        if after:
            condition += " AND (updated, asset_id) < (?, ?)"
            page_values += after["last"]
        with self.catalogue.reading() as db:
            revision = list_revision(db)
            rows = db.execute(
                f"SELECT * FROM assets WHERE {LIVE} AND {condition} ORDER BY updated DESC, asset_id DESC LIMIT ?",
                (*page_values, size + 1),
            ).fetchall()
            found = {
                "directory": str(self.directory),
                "assets": [with_references(asset) for asset in assemble(db, rows[:size])],
                **pages.page(rows, size, name, key, revision, after),
            }
            if not after:
                total, size_on_disk = db.execute(
                    f"SELECT count(DISTINCT a.asset_id), coalesce(sum(v.bytes), 0) "
                    f"FROM (SELECT asset_id FROM assets WHERE {LIVE} AND {chosen}) a "
                    f"JOIN versions v ON v.asset_id = a.asset_id AND v.state = 'live'",
                    values,
                ).fetchone()
                found.update(total=total, bytes=size_on_disk)
        return found

    def by_reference(self, wanted: Any, kind: str = STRUCTURED) -> dict[str, Any]:
        """The asset and the version that a reference such as 3f0c1a2b_v1 means, without the list."""
        found = self.resolve(wanted, kind) if isinstance(wanted, str) else None
        if not found:
            what = "table" if kind == STRUCTURED else "document"
            raise AppError(f"This {what} is no longer here. It may be in the trash.")
        asset = with_references(found[0])
        return {"asset": asset, "version": next(version for version in asset["versions"] if version["number"] == found[1]["number"])}
