"""What an agent can do in a background task: look at the approved table, search the approved services, and point at the
rows of the result (agent_task_jobs.py runs it).

What a search finds stays in files of the job, which nobody else sees. The model never gives a row or a position: it
names one of these files or the approved table, with a condition, and the app copies the rows from there. So each row
of the result has a source, whatever the model says.
"""

import hashlib
import json
import tempfile
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import httpx

from earth_explorer import analysis_operations
from earth_explorer.editing import URL
from earth_explorer.geocoding import Geocoder
from earth_explorer.settings import AppError
from earth_explorer.tables import TableError, connect, distance_km, quoted_text, read_items, run_query, sandbox, single_select, write_table
from earth_explorer.tools import LICENSES, MAX_PREVIEW_ROWS, MAX_SQL_LENGTH, Toolbox, ToolError, is_area, overpass_area, search_overpass, tag_filters

SAVED = "saved"
# The number of each row in the copies that a task reads.
ROW = "_row_number"
MAP = "OpenStreetMap"
# A place of the table is on the map when there is one of the search so near.
NEAR_KM = 1.0
LONGEST_NOTE, MOST_PARTS = 500, 12
# The tags that the places of a search have most: how many are told, and how long one can be.
MOST_TAGS, LONGEST_TAG = 25, 80
COLUMNS = [{"name": "region", "kind": "text"}, {"name": "name", "kind": "text"}, {"name": "latitude", "kind": "number"},
           {"name": "longitude", "kind": "number"}, {"name": "url", "kind": "url"}, {"name": "source", "kind": "text"},
           {"name": "confirmed_by", "kind": "url"}]
FOUND = {"osm_type": "VARCHAR", "osm_id": "BIGINT", "name": "VARCHAR", "latitude": "DOUBLE", "longitude": "DOUBLE", "url": "VARCHAR", "tags": "VARCHAR"}


def definitions(names: list[str], request: dict[str, Any]) -> list[dict[str, Any]]:
    """The tools as the model gets them."""
    region = {"type": "string", "enum": request["regions"]}
    searches = "find_features" in names
    tables = " or ".join([*([f"{SAVED}, for the saved table,"] if request["table"] else []), *(["the result of a search, such as r1"] if searches else [])])
    first = "r1" if searches else SAVED
    about_tags = " tags is JSON: tags->>'building' gives one of them." if searches else ""
    described = {
        "find_features": ("Find all places with some OpenStreetMap tags in one region. Returns the number found, some of them, the tags that they "
                          "have most, and the name of the result, such as r1.", {
            "region": region, "tags": {"type": "object", "additionalProperties": {"type": "string"},
                                       "description": "1 to 5 tags that must all match, such as {\"aeroway\": \"aerodrome\"}. '*' accepts any value."}},
                          ["region", "tags"]),
        "query_tables": (f"Read some of these tables with one SELECT statement in DuckDB SQL. Use their names in it, such as FROM {first}.{about_tags} "
                         f"Returns the first {MAX_PREVIEW_ROWS} rows. Nothing is saved.", {
            "tables": {"type": "array", "items": {"type": "string"}, "description": tables},
            "sql": {"type": "string"}}, ["tables", "sql"]),
        "finish": ("End the task: say which rows are the result. The app makes the table from them.", {
            "parts": {"type": "array", "items": {"type": "object", "required": ["region", "table"], "properties": {
                "region": region, "table": {"type": "string", "description": tables},
                "where": {"type": "string", "description": "A SQL condition for its rows, such as country = 'Iceland'" + (
                    " or tags->>'building' = 'church'. Leave it out for all rows of a search" if searches else "")}}}},
            "note": {"type": "string", "description": "What to know about the result, in one or two sentences, such as what the source may miss"}}, ["parts"]),
    }
    return [{"type": "function", "function": {"name": name, "description": described[name][0], "parameters": {
        "type": "object", "properties": described[name][1], "required": described[name][2]}}} for name in names]


def only(value: Any, where: str, allowed: tuple[str, ...]) -> None:
    """An argument that a tool doesn't have is for the model to take away: the task goes on."""
    try:
        analysis_operations.only(value, where, allowed)
    except AppError as error:
        raise ToolError(str(error)) from error


NOTHING_FOUND = ("Nothing here has all these tags. Don't guess on: search with one broad tag, and tags_they_have then tells which tags such places "
                 "really have. A condition on name or tags can choose among the rows.")


def common_tags(rows: list[dict[str, Any]]) -> dict[str, int]:
    """The tags that most places of a search have, and how many have them, so that the next search needs no guess. Names and
    addresses tell one place from another, and say nothing about the kind."""
    counts = Counter(f"{key}={value}" for row in rows for key, value in row["tags"].items()
                     if not key.startswith(("name", "addr:", "source", "ref", "wiki", "website", "contact:")) and len(f"{key}={value}") <= LONGEST_TAG)
    return dict(counts.most_common(MOST_TAGS))


def digest_of(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class Lookups:
    """The only way out of a task: it has the services that were approved, at their addresses, and each request is counted before
    it is sent. In the place of an httpx client, for the geocoder and search_overpass."""

    def __init__(self, client: httpx.AsyncClient, services: dict[str, str], headers: dict[str, str], send: Callable[..., Any]) -> None:
        self.client, self.addresses, self.headers = client, {url: service for service, url in services.items()}, headers
        # Counts a request, checks that it still may be sent, sends it, and writes down how it ended.
        self.send = send

    async def request(self, method: str, url: str, **options: Any) -> httpx.Response:
        service = self.addresses.get(str(url))
        if not service:
            raise ToolError("This address is not among those that were approved.")
        headers = {**self.headers, **options.pop("headers", {})}
        identity = {"method": method, "url": str(url), "asked": options.get("params") or options.get("data")}
        return await self.send(service, identity, partial(self.client.request, method, url, headers=headers, follow_redirects=False, **options))


class Desk:
    """The tables of one task, and its tools. Everything but find_features waits for the disk: call it outside the event loop."""

    def __init__(self, folder: Path, request: dict[str, Any], approved: dict[str, Any] | None, home: Path, lookups: Lookups, cache: Any, pace: Any) -> None:
        self.folder, self.request, self.approved, self.home = folder, request, approved, home
        self.lookups, self.geocoder = lookups, Geocoder(lookups, cache, pace)
        # What earlier searches found, by name, as their entries say: also those from before a restart.
        self.found: dict[str, dict[str, Any]] = {}

    # The tables

    def saved_path(self) -> Path:
        """A copy of the approved version with numbers on its rows, made again when it is not there."""
        source = self.home / self.approved["file"]
        try:
            if digest_of(source) != self.approved["sha256"]:
                raise AppError(f"The file of “{self.approved['title']}” is not the one that was approved.")
            path = self.folder / f"{SAVED}.parquet"
            if not path.exists():
                self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                self.number_rows(source, path)
            return path
        except (OSError, duckdb.Error) as error:
            raise AppError(f"“{self.approved['title']}” could not be read.") from error

    @staticmethod
    def number_rows(source: Path, path: Path) -> None:
        made = path.with_name(f"{path.name}.new")
        with connect() as database:
            database.execute(f"COPY (SELECT row_number() OVER () AS {ROW}, * FROM read_parquet({quoted_text(str(source))})) "
                             f"TO {quoted_text(str(made))} (FORMAT parquet, COMPRESSION zstd)")
        made.replace(path)

    def path_of(self, name: Any) -> Path:
        if name == SAVED and self.approved:
            return self.saved_path()
        if not isinstance(name, str) or name not in self.found:
            there = [*([SAVED] if self.approved else []), *self.found]
            raise ToolError(f"There is no table {str(name)[:60]} here. " + (f"There are {', '.join(there)}." if there else "Search first."))
        about, path = self.found[name], self.folder / f"{name}.parquet"
        if not path.exists() or digest_of(path) != about["sha256"]:
            raise AppError(f"The file with what {name} found is gone or changed.")
        return path

    def rows_where(self, path: Path, where: str | None) -> list[int]:
        """The numbers of the rows that a condition of the model chooses. Only numbers of rows that are there count, so a condition
        can't make one up."""
        if not where:
            where = "true"
        sql = f"SELECT {ROW} FROM t1 WHERE (\n{where}\n)"
        single_select(sql)
        with sandbox([path], names=[path.stem]) as database:
            known = {row[0] for row in database.execute(f"SELECT {ROW} FROM t1").fetchall()}
            chosen = {row[0] for row in database.execute(sql).fetchall()}
        return sorted(chosen & known)

    # The tools

    def query(self, arguments: dict[str, Any]) -> dict[str, Any]:
        only(arguments, "query_tables", ("tables", "sql"))
        sql, names = arguments.get("sql"), arguments.get("tables")
        if not isinstance(sql, str) or not 1 <= len(sql.strip()) <= MAX_SQL_LENGTH:
            raise ToolError(f"sql must be text of at most {MAX_SQL_LENGTH:,} characters.")
        if not isinstance(names, list) or not 1 <= len(names) <= 10:
            raise ToolError("tables must have 1 to 10 names of tables.")
        paths = [self.path_of(name) for name in names]
        with tempfile.TemporaryDirectory(prefix="earth-explorer-") as folder:
            try:
                total, columns, rows = run_query(sql, paths, Path(folder).resolve(), MAX_PREVIEW_ROWS, names)
            except TableError as error:
                raise ToolError(f"{error} The columns are: {json.dumps(self.columns_of(names, paths), ensure_ascii=False)}") from error
        return {"found": total, "columns": columns, "rows": rows,
                **({"note": f"These are the first {len(rows)} of {total:,} rows."} if total > len(rows) else {})}

    @staticmethod
    def columns_of(names: list[str], paths: list[Path]) -> dict[str, list[str]]:
        with connect() as database:
            return {name: [row[0] for row in database.execute("DESCRIBE FROM read_parquet(?)", [str(path)]).fetchall()][:60]
                    for name, path in zip(names, paths)}

    async def find_features(self, arguments: dict[str, Any], local: Callable[..., Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """What the model hears, and what to remember of the search."""
        only(arguments, "find_features", ("region", "tags"))
        region, tags = self.region_of(arguments.get("region")), arguments.get("tags")
        filters = tag_filters(tags)
        try:
            places = await self.geocoder.nominatim_best(region)
        except (httpx.HTTPError, ValueError, RecursionError) as error:
            raise ToolError("Nominatim could not look up this region. Try once more.") from error
        area = next((place for place in places if is_area(place) and place["osm_id"]), None)
        identifier = overpass_area(area) if area else None
        if not identifier:
            raise ToolError(f"{region} is not an area with a border in OpenStreetMap, so it can't be searched.")
        asking = SimpleNamespace(client=self.lookups)
        asking.request = partial(Toolbox.request, asking)
        found = await search_overpass(asking, lambda _event: None, filters, {identifier: area}, self.request["subject"])
        name = f"r{len(self.found) + 1}"
        about = {"name": name, "region": region, "tags": {key: value or "*" for key, value in tags.items()}, "area": area["display_name"],
                 "found": found.total, "rows": len(found.rows), "source": found.source}
        about["sha256"] = await local(self.keep, name, found.rows)
        self.found[name] = about
        named = [row["name"] for row in found.rows if row["name"]]
        return {"table": name, "region": region, "searched_in": area["display_name"], "found": found.total,
                "with_name": len(named), "examples": named[:15], "columns": [*FOUND],
                **({"tags_they_have": common_tags(found.rows)} if found.rows else {"hint": NOTHING_FOUND}),
                **({"note": f"Only the first {len(found.rows):,} are in {name}."} if found.total > len(found.rows) else {})}, about

    def keep(self, name: str, rows: list[dict[str, Any]]) -> str:
        """Writes what a search found to a file of the job."""
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.folder / f"{name}.parquet"
        plain = [{key: json.dumps(row[key], ensure_ascii=False) if key == "tags" else row[key] for key in FOUND} for row in rows]
        with tempfile.TemporaryDirectory(prefix="earth-explorer-") as folder:
            first = Path(folder) / "found.parquet"
            write_table(first, plain, FOUND)
            self.number_rows(first, path)
        return digest_of(path)

    def region_of(self, wanted: Any) -> str:
        known = {each.casefold(): each for each in self.request["regions"]}
        if not isinstance(wanted, str) or wanted.strip().casefold() not in known:
            raise ToolError(f"The regions of this task are {', '.join(self.request['regions'])}.")
        return known[wanted.strip().casefold()]

    # The result

    def finish(self, arguments: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Checks what the model points at. Returns what it hears, and the parts to make the table from."""
        only(arguments, "finish", ("parts", "note"))
        parts, note = arguments.get("parts"), arguments.get("note") or ""
        if not isinstance(parts, list) or not 1 <= len(parts) <= MOST_PARTS:
            raise ToolError(f"parts is a list of 1 to {MOST_PARTS} parts.")
        if not isinstance(note, str) or len(note) > LONGEST_NOTE:
            raise ToolError(f"note is text of at most {LONGEST_NOTE} characters.")
        checked, region_of_row = [], {}
        for part in parts:
            only(part, "Each of parts", ("region", "table", "where"))
            region, name, where = self.region_of(part.get("region")), part.get("table"), part.get("where") or None
            if where is not None and (not isinstance(where, str) or len(where) > MAX_SQL_LENGTH):
                raise ToolError("where is a SQL condition.")
            path = self.path_of(name)
            if name != SAVED and self.found[name]["region"] != region:
                raise ToolError(f"{name} is a search in {self.found[name]['region']}, not in {region}.")
            if name == SAVED and not where:
                raise ToolError(f"Give a where for {SAVED}: which of its rows are in {region}.")
            try:
                rows = self.rows_where(path, where)
            except TableError as error:
                raise ToolError(f"The condition for {region} can't be used: {error} The columns are: "
                                f"{json.dumps(self.columns_of([name], [path]), ensure_ascii=False)}") from error
            for row in rows:
                if region_of_row.setdefault((name, row), region) != region:
                    raise ToolError(f"Some rows of {name} are in {region_of_row[name, row]} and in {region}. Each place belongs to one region.")
            checked.append({"region": region, "table": name, "where": where, "rows": len(rows)})
        if missing := [each for each in self.request["regions"] if each not in {part["region"] for part in checked}]:
            raise ToolError(f"There is no part for {' and '.join(missing)}. Point at its search, also when it found nothing.")
        # Each source that the overview promised is used in each region: else a table that was to be checked could be left out silently.
        for region in self.request["regions"]:
            used = {part["table"] == SAVED for part in checked if part["region"] == region}
            if self.approved and True not in used:
                raise ToolError(f"The saved table is not used for {region}. Add a part with table {SAVED} and a where for its rows in {region}, also when "
                                "it has none there. The app compares them with the search.")
            if self.lookups.addresses and False not in used:
                raise ToolError(f"The map is not used for {region}. Add a part with a search there, also when it found nothing.")
        return {"rows": sum(part["rows"] for part in checked)}, {"parts": checked, "note": " ".join(note.split())}

    def basis(self, part: dict[str, Any]) -> str:
        """What a part of the result took, for the user, who can see then that it was too much or too little."""
        source = f"“{self.approved['title']}”" if part["table"] == SAVED else \
            f"{MAP} with " + " and ".join(f"{key}={value}" for key, value in self.found[part["table"]]["tags"].items())
        return f"{source}, where {' '.join(part['where'].split())}" if part["where"] else source

    def compose(self, final: dict[str, Any]) -> tuple[list[list[Any]], dict[str, Any], list[str]]:
        """The rows of the table, what to know about them, and the licenses of their sources."""
        items: dict[str, list[dict[str, Any]]] = {}
        chosen: dict[tuple[str, str], set[int]] = {}
        for part in final["parts"]:
            path = self.path_of(part["table"])
            if part["table"] not in items:
                items[part["table"]] = read_items(path, self.approved["columns"] if part["table"] == SAVED else [{"name": name} for name in FOUND])
            numbers = self.rows_where(path, part["where"])
            if len(numbers) != part["rows"]:
                raise AppError("The rows of the result are not the ones that were checked.")
            chosen.setdefault((part["region"], part["table"]), set()).update(numbers)
        rows, regions, licenses = [], [], []
        for region in self.request["regions"]:
            searched = {name: about for name, about in self.found.items() if (region, name) in chosen}
            # The same place can be in two searches with other tags.
            on_map = list({item["url"]: item for name in searched for number in sorted(chosen[region, name])
                           for item in [items[name][number - 1]]}.values())
            saved = [items[SAVED][number - 1] for number in sorted(chosen.get((region, SAVED), ()))]
            confirmed = nearest(saved, on_map)
            same = {item["url"] for item in confirmed if item}
            for item, there in zip(saved, confirmed):
                rows.append(row_of(region, item, f"“{self.approved['title']}”, version {self.approved['number']}", there and there["url"]))
            added = [item for item in on_map if item["url"] not in same]
            rows += [row_of(region, item, MAP, None) for item in added]
            licenses += [self.approved["license"]] if saved else []
            licenses += [LICENSES[MAP]] if on_map else []
            regions.append({
                "region": region, "counted": [self.basis(part) for part in final["parts"] if part["region"] == region], "places": len(saved) + len(added), "without_position": sum(item["lat"] is None for item in (*saved, *added)),
                **({"from_table": len(saved)} if (region, SAVED) in chosen else {}),
                **({"from_map": len(added), "confirmed": len(same) if saved else None, "searches": [
                    {key: about[key] for key in ("tags", "area", "found", "rows")} for about in searched.values()]} if searched else {})})
        return rows, {"regions": regions, "note": final["note"]}, list(dict.fromkeys(filter(None, licenses)))


def row_of(region: str, item: dict[str, Any], source: str, confirmed_by: str | None) -> list[Any]:
    url = item["url"] if isinstance(item["url"], str) and URL.match(item["url"]) else None
    return [region, item["name"], item["lat"], item["lon"], url, source, confirmed_by]


def nearest(places: list[dict[str, Any]], others: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """For each place the nearest of the others within NEAR_KM, each of these for one place at most."""
    there = sorted((item for item in others if item["lat"] is not None), key=lambda item: item["lat"])
    latitudes, degrees = [item["lat"] for item in there], NEAR_KM / 110.0
    pairs = []
    for place, item in enumerate(places):
        if item["lat"] is None:
            continue
        for at in range(bisect_left(latitudes, item["lat"] - degrees), bisect_right(latitudes, item["lat"] + degrees)):
            away = distance_km(item["lat"], item["lon"], there[at]["lat"], there[at]["lon"])
            if away <= NEAR_KM:
                pairs.append((away, place, at))
    found: list[dict[str, Any] | None] = [None] * len(places)
    taken = set()
    for _, place, at in sorted(pairs):
        if found[place] is None and at not in taken:
            found[place] = there[at]
            taken.add(at)
    return found
