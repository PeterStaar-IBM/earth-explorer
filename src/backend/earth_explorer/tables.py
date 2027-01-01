"""Reads and writes tables as Parquet files, and runs a model's SQL where it can't reach anything else."""

import json
import math
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from threading import Timer
from typing import Any

import duckdb

from earth_explorer.settings import AppError

# A tag gets its own column if at least this share of the rows has it.
MIN_TAG_SHARE = 0.05
MAX_TAG_COLUMNS = 30
QUERY_SECONDS = 15
MAX_RESULT_ROWS = 200_000
MAX_SAFE_INTEGER = 2**53
EARTH_RADIUS_KM = 6371.0088
SEARCH_TYPES = {"latitude": "DOUBLE", "longitude": "DOUBLE", "osm_id": "BIGINT", "distance_km": "DOUBLE"}
# What a column is for, by its name.
ROLES = {
    "name": "label", "title": "label", "latitude": "latitude", "lat": "latitude",
    "longitude": "longitude", "lon": "longitude", "lng": "longitude", "long": "longitude",
    "url": "url", "area": "category", "osm_id": "id", "wikidata_id": "id", "distance_km": "measure",
}


class TableError(AppError):
    """A mistake in a query or table, with a message that helps to correct it."""


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """The shortest way over the surface, at most 0.5% off because the Earth isn't a perfect ball."""
    a, b = math.radians(lat1), math.radians(lat2)
    part = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(part)))


# The same calculation for SQL.
DISTANCE_MACRO = f"""CREATE MACRO distance_km(lat1, lon1, lat2, lon2) AS
    2 * {EARTH_RADIUS_KM} * asin(least(1, sqrt(sin(radians(lat2 - lat1) / 2) ** 2
    + cos(radians(lat1)) * cos(radians(lat2)) * sin(radians(lon2 - lon1) / 2) ** 2)))"""


def quoted_text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def quoted_name(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def connect(**config: Any) -> duckdb.DuckDBPyConnection:
    database = duckdb.connect(config={
        "autoinstall_known_extensions": False, "autoload_known_extensions": False, **config,
    })
    database.execute("SET enable_progress_bar = false")
    return database


def first_line(error: Exception) -> str:
    return str(error).strip().partition("\n\n")[0][:600]


def with_tag_columns(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Gives common tags their own column. Returns the rows, and the type of each column."""
    types = {name: SEARCH_TYPES.get(name, "VARCHAR") for name in rows[0] if name != "tags"}
    if "tags" not in rows[0]:
        return rows, types
    used = {name.casefold() for name in (*types, "tags")}
    chosen = []
    for key, count in Counter(key for row in rows for key in row["tags"]).most_common():
        if count < len(rows) * MIN_TAG_SHARE or len(chosen) == MAX_TAG_COLUMNS:
            break
        # Upper and lower case are the same for a column name. Such a tag is still in "tags".
        if key.casefold() not in used:
            used.add(key.casefold())
            chosen.append(key)
    types.update(dict.fromkeys(chosen, "VARCHAR"), tags="MAP(VARCHAR, VARCHAR)")
    return [{**{key: row["tags"].get(key) for key in chosen}, **row} for row in rows], types


def write_table(path: Path, rows: list[dict[str, Any]], types: dict[str, str]) -> None:
    source = path.with_suffix(".jsonl")
    with source.open("w", encoding="utf-8") as file:
        file.writelines(json.dumps(row) + "\n" for row in rows)
    columns = ", ".join(f"{quoted_text(name)}: {quoted_text(kind)}" for name, kind in types.items())
    try:
        with connect() as database:
            database.execute(
                f"COPY (SELECT * FROM read_json({quoted_text(str(source))}, format = 'newline_delimited', "
                f"columns = {{{columns}}}, maximum_object_size = 100000000)) "
                f"TO {quoted_text(str(path))} (FORMAT parquet, COMPRESSION zstd)"
            )
    except duckdb.Error as error:
        raise TableError(f"A value doesn't fit its column. {first_line(error)}") from error
    finally:
        source.unlink(missing_ok=True)


def describe_table(path: Path) -> tuple[int, list[dict[str, Any]]]:
    """The number of rows, and each column with its type and how many rows have a value."""
    with connect() as database:
        found = database.execute("DESCRIBE FROM read_parquet(?)", [str(path)]).fetchall()
        counts = ", ".join(f"count({quoted_name(row[0])})" for row in found)
        total, *filled = database.execute(f"SELECT count(*), {counts} FROM read_parquet(?)", [str(path)]).fetchone()
    return total, [
        {"name": name, "type": kind, "role": ROLES.get(name.casefold()) or ("label" if name.endswith("Label") else None), "filled": count}
        for (name, kind, *_), count in zip(found, filled)
    ]


def plain(value: Any) -> Any:
    """A value that JSON and JavaScript can represent."""
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, float, str)) or isinstance(value, int) and abs(value) <= MAX_SAFE_INTEGER:
        return value
    return str(value)


def read_rows(
    path: Path, columns: list[str], offset: int, limit: int, sort: str | None, descending: bool,
) -> list[list[Any]]:
    """One page of a table."""
    order = f"ORDER BY {quoted_name(sort)} {'DESC' if descending else 'ASC'} NULLS LAST" if sort in columns else ""
    names = ", ".join(quoted_name(name) for name in columns)
    with connect() as database:
        rows = database.execute(
            f"SELECT {names} FROM read_parquet(?) {order} LIMIT ? OFFSET ?", [str(path), limit, offset]
        ).fetchall()
    return [plain(row) for row in rows]


def read_items(
    path: Path, columns: list[dict[str, Any]], condition: str | None = None, values: tuple[Any, ...] = (),
) -> list[dict[str, Any]]:
    """What the map needs of each row: its name, position, link and distance.

    The condition chooses some rows. It can come from a model, so it runs in the sandbox.
    """
    by_role: dict[str, str] = {}
    for column in columns:
        by_role.setdefault(column.get("role") or ROLES.get(column["name"].casefold(), ""), column["name"])
    distance = next((column["name"] for column in columns if column["name"].casefold() == "distance_km"), None)
    fields = [
        (by_role.get("label"), "VARCHAR"), (by_role.get("latitude"), "DOUBLE"), (by_role.get("longitude"), "DOUBLE"),
        (by_role.get("url"), "VARCHAR"), (distance, "DOUBLE"),
    ]
    parts = [f"TRY_CAST({quoted_name(name)} AS {kind})" if name else "NULL" for name, kind in fields]
    # A table that people make has one column with both, such as coordinate.
    if "coordinate" in by_role and not ("latitude" in by_role and "longitude" in by_role):
        position = quoted_name(by_role["coordinate"])
        parts[1:3] = [f"struct_extract({position}, 'latitude')", f"struct_extract({position}, 'longitude')"]
    selected = ", ".join(parts)
    if condition:
        single_select(f"SELECT 1 FROM t1 WHERE {condition}")
        with sandbox([path]) as database:
            rows = database.execute(f"SELECT {selected} FROM t1 WHERE {condition}", list(values)).fetchall()
    else:
        with connect() as database:
            rows = database.execute(f"SELECT {selected} FROM read_parquet(?)", [str(path)]).fetchall()
    items = []
    for name, lat, lon, url, away in rows:
        valid = lat is not None and lon is not None and abs(lat) <= 90 and abs(lon) <= 180
        item = {"name": name, "lat": lat if valid else None, "lon": lon if valid else None, "url": url}
        if distance:
            item["distance_km"] = plain(away)
        items.append(item)
    return items


@contextmanager
def sandbox(inputs: list[Path], folder: Path | None = None, names: Sequence[str] = ()) -> Iterator[duckdb.DuckDBPyConnection]:
    """A database with the inputs as tables t1, t2 and so on, for SQL from a model; also under their names, if they have some.

    Its queries can only see these tables: no other files, no network, and no changes to these settings.
    Only the folder can be written to, if there is one.
    """
    with connect(memory_limit="1GB", threads=4, temp_directory="") as database:
        for number, path in enumerate(inputs, 1):
            database.execute(f"CREATE TABLE t{number} AS FROM read_parquet(?)", [str(path)])
        for number, name in enumerate(names, 1):
            database.execute(f"CREATE OR REPLACE VIEW {quoted_name(name)} AS FROM t{number}")
        database.execute(DISTANCE_MACRO)
        if folder:
            database.execute(f"SET allowed_directories = [{quoted_text(str(folder))}]")
        database.execute("SET enable_external_access = false")
        database.execute("SET lock_configuration = true")
        timer = Timer(QUERY_SECONDS, database.interrupt)
        timer.start()
        try:
            yield database
        except duckdb.InterruptException as error:
            raise TableError(f"The query took longer than {QUERY_SECONDS} seconds.") from error
        except duckdb.Error as error:
            raise TableError(first_line(error)) from error
        finally:
            timer.cancel()


def single_select(sql: str) -> None:
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as error:
        raise TableError(first_line(error)) from error
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise TableError("Use exactly one SELECT statement.")


def run_query(sql: str, inputs: list[Path], folder: Path, preview: int, names: Sequence[str] = ()) -> tuple[int, list[str], list[list[Any]]]:
    """Runs one SELECT on the inputs, which are called t1, t2 and so on, and writes the result to the folder."""
    single_select(sql)
    with sandbox(inputs, folder, names) as database:
        database.execute(f"CREATE TABLE result AS\n{sql.strip().rstrip(';')}")
        total = database.execute("SELECT count(*) FROM result").fetchone()[0]
        if total > MAX_RESULT_ROWS:
            raise TableError(f"The result has {total:,} rows. The limit is {MAX_RESULT_ROWS:,}.")
        rows = database.execute(f"FROM result LIMIT {int(preview)}").fetchall()
        names = [column[0] for column in database.description]
        database.execute(f"COPY result TO {quoted_text(str(folder / 'data.parquet'))} (FORMAT parquet, COMPRESSION zstd)")
    return total, names, [plain(row) for row in rows]
