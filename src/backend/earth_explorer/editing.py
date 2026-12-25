"""Tables that people make and change: their columns, the values that fit them, and the edits.

A version never changes, so every saved edit becomes a new version of the table.
"""

import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from earth_explorer.tables import TableError, read_rows, sandbox, single_select, write_table

# The kinds of column that a table can have, and how DuckDB stores them.
KINDS = {
    "text": "VARCHAR", "number": "DOUBLE", "integer": "BIGINT", "boolean": "BOOLEAN", "date": "DATE",
    "timestamp": "TIMESTAMP", "choice": "VARCHAR", "url": "VARCHAR",
    "coordinate": "STRUCT(latitude DOUBLE, longitude DOUBLE)",
}
DESCRIPTIONS = {
    "text": "any text", "number": "a number such as 1250.5", "integer": "a whole number", "boolean": "true or false",
    "date": "a date such as 2026-12-18", "timestamp": "a date and time such as 2026-12-18T14:30",
    "choice": "one of the options", "url": "a link that starts with https://",
    "coordinate": "latitude and longitude, such as 46.54, 10.13",
}
MAX_COLUMNS = 50
MAX_OPTIONS = 100
MAX_NAME_LENGTH = 100
MAX_TEXT_LENGTH = 10_000
# Larger tables can be changed with SQL in query_tables.
MAX_EDIT_ROWS = 50_000
NUMBER_TYPE = re.compile(r"^(?:DOUBLE|FLOAT|REAL|DECIMAL)")
INTEGER_TYPE = re.compile(r"^U?(?:BIG|HUGE|SMALL|TINY)?INT|^INTEGER")
COORDINATE_TYPE = re.compile(r"^STRUCT\(\"?latitude\"? DOUBLE, \"?longitude\"? DOUBLE\)$")
URL = re.compile(r"^https?://\S+$")


def kind_of(column: dict[str, Any]) -> str:
    """The kind of a column, from what was chosen for it or else from how it is stored.

    "other" is for values such as the tags of a search, which are kept as they are.
    """
    if column.get("kind") in KINDS:
        return column["kind"]
    stored = column["type"]
    if NUMBER_TYPE.match(stored):
        return "number"
    if INTEGER_TYPE.match(stored):
        return "integer"
    if COORDINATE_TYPE.match(stored):
        return "coordinate"
    for kind in ("boolean", "date", "timestamp"):
        if stored.startswith(KINDS[kind]):
            return kind
    if stored == "VARCHAR":
        return "url" if column["name"].casefold() == "url" else "text"
    return "other"


def checked_columns(given: Any) -> list[dict[str, Any]]:
    """The columns of a table, each with a name, a kind and the options of a choice."""
    if not isinstance(given, list) or not 1 <= len(given) <= MAX_COLUMNS:
        raise TableError(f"A table needs 1 to {MAX_COLUMNS} columns.")
    columns: list[dict[str, Any]] = []
    for column in given:
        column = {"name": column} if isinstance(column, str) else column
        if not isinstance(column, dict):
            raise TableError("Each column needs a name and a type.")
        name = column.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_NAME_LENGTH:
            raise TableError(f"Each column needs a name of at most {MAX_NAME_LENGTH} characters.")
        name = name.strip()
        if name.casefold() in {known["name"].casefold() for known in columns}:
            raise TableError(f"There are two columns called {name}.")
        kind = column.get("kind") or column.get("type") or "text"
        if kind == "other" and column.get("stored"):
            columns.append({"name": name, "kind": "other", "stored": str(column["stored"])})
            continue
        if kind not in KINDS:
            raise TableError(f"{kind} is not a type. Use one of: {', '.join(KINDS)}.")
        checked: dict[str, Any] = {"name": name, "kind": kind}
        if kind == "choice":
            options = column.get("options")
            if isinstance(options, str):
                options = re.split(r"[|,]", options)
            if not isinstance(options, list) or not all(isinstance(option, str) for option in options):
                raise TableError(f"{name} is a choice, so it needs options, such as [\"rent\", \"buy\"].")
            options = list(dict.fromkeys(option.strip() for option in options if option.strip()))
            if not 1 <= len(options) <= MAX_OPTIONS:
                raise TableError(f"{name} needs 1 to {MAX_OPTIONS} options.")
            checked["options"] = options
        columns.append(checked)
    return columns


def number_from(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError
    if isinstance(value, str):
        # Spaces, apostrophes and underscores often separate thousands: 1'250'000 or 1 250 000.
        value = re.sub(r"[\s'_]", "", value)
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def coordinate_from(value: Any) -> dict[str, float]:
    if isinstance(value, dict):
        latitude, longitude = value.get("latitude", value.get("lat")), value.get("longitude", value.get("lon"))
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        latitude, longitude = value
    elif isinstance(value, str) and len(parts := re.split(r"[,;]\s*|\s+", value.strip())) == 2:
        latitude, longitude = parts
    else:
        raise ValueError
    latitude, longitude = number_from(latitude), number_from(longitude)
    if abs(latitude) > 90 or abs(longitude) > 180:
        raise ValueError
    return {"latitude": latitude, "longitude": longitude}


def value_for(column: dict[str, Any], value: Any) -> Any:
    """The value in the form that the column stores, or a ValueError that says what fits."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    kind = column["kind"]
    if kind == "other":
        return value
    try:
        if kind in ("text", "url"):
            text = value.strip() if isinstance(value, str) else str(value)
            if len(text) > MAX_TEXT_LENGTH or (kind == "url" and not URL.match(text)):
                raise ValueError
            return text
        if kind == "number":
            return number_from(value)
        if kind == "integer":
            number = number_from(value)
            if number != int(number):
                raise ValueError
            return int(number)
        if kind == "boolean":
            if isinstance(value, bool):
                return value
            text = str(value).strip().casefold()
            if text not in ("true", "false", "yes", "no", "1", "0"):
                raise ValueError
            return text in ("true", "yes", "1")
        if kind == "date":
            text = str(value).strip()
            # A date that went through a timestamp, such as 2026-12-18 00:00:00.
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]00:00(?::00)?", text):
                text = text[:10]
            return date.fromisoformat(text).isoformat()
        if kind == "timestamp":
            return datetime.fromisoformat(str(value).strip()).isoformat()
        if kind == "choice":
            wanted = str(value).strip().casefold()
            return next(option for option in column["options"] if option.casefold() == wanted)
        return coordinate_from(value)
    except (ValueError, TypeError, OverflowError, StopIteration):
        fits = f"one of: {', '.join(column['options'])}" if kind == "choice" else DESCRIPTIONS[kind]
        shown = str(value)
        raise ValueError(f"“{shown[:60]}{'…' if len(shown) > 60 else ''}” doesn't fit {column['name']}, which needs {fits}.") from None


def checked_rows(columns: list[dict[str, Any]], rows: Any, first_row: int = 1) -> list[list[Any]]:
    """Each row as a list with one value per column, in the form that the column stores."""
    if not isinstance(rows, list) or len(rows) > MAX_EDIT_ROWS:
        raise TableError(f"A table can have at most {MAX_EDIT_ROWS:,} rows here.")
    checked = []
    names = {column["name"].casefold(): index for index, column in enumerate(columns)}
    for number, row in enumerate(rows, first_row):
        if isinstance(row, dict):
            unknown = [name for name in row if str(name).casefold() not in names]
            if unknown:
                raise TableError(f"Row {number}: there is no column called {unknown[0]}.")
            values = [None] * len(columns)
            for name, value in row.items():
                values[names[str(name).casefold()]] = value
        elif isinstance(row, list) and len(row) == len(columns):
            values = row
        else:
            raise TableError(f"Row {number} must have one value for each of the {len(columns)} columns. Use null if it is not known.")
        try:
            checked.append([value_for(column, value) for column, value in zip(columns, values)])
        except ValueError as error:
            raise TableError(f"Row {number}: {error}") from None
    return checked


def writer(columns: list[dict[str, Any]], rows: list[list[Any]]) -> Any:
    """A function that writes the rows to a Parquet file."""
    types = {column["name"]: column.get("stored") or KINDS[column["kind"]] for column in columns}
    named = [dict(zip(types, row)) for row in rows]
    return lambda path: write_table(path, named, types)


def schema(columns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the catalogue remembers of each column, next to what the Parquet file says."""
    return [{key: column[key] for key in ("name", "kind", "options") if key in column} for column in columns]


def current_columns(version: dict[str, Any]) -> list[dict[str, Any]]:
    columns = []
    for column in version["columns"]:
        kind = kind_of(column)
        current = {"name": column["name"], "kind": kind}
        if kind == "choice":
            current["options"] = column.get("options") or []
        if kind == "other":
            current["stored"] = column["type"]
        columns.append(current)
    return columns


def all_rows(path: Path, version: dict[str, Any]) -> list[list[Any]]:
    if version["rows"] > MAX_EDIT_ROWS:
        raise TableError(f"This table has {version['rows']:,} rows. Tables of up to {MAX_EDIT_ROWS:,} rows can be edited.")
    names = [column["name"] for column in version["columns"]]
    return read_rows(path, names, 0, MAX_EDIT_ROWS, None, False)


def matching_rows(path: Path, where: Any) -> set[int]:
    """The positions of the rows that match a SQL condition, such as name = 'Casa Rossa'."""
    if not isinstance(where, str) or not where.strip():
        raise TableError("where must be a SQL condition, such as name = 'Casa Rossa'.")
    single_select(f"SELECT * FROM t1 WHERE {where}")
    with sandbox([path]) as database:
        return {row[0] for row in database.execute(f"SELECT rowid FROM t1 WHERE {where}").fetchall()}


def edited(path: Path, version: dict[str, Any], changes: dict[str, Any]) -> tuple[list[dict[str, Any]], list[list[Any]], dict[str, int]]:
    """Applies the changes that a model asked for. Conditions use the table as it was before.

    Returns the new columns and rows, and how many rows were added, changed and deleted.
    """
    columns = current_columns(version)
    rows = all_rows(path, version)
    # Rows that match each condition, before anything changes.
    updates = [(matching_rows(path, item.get("where")), item.get("set")) for item in changes.get("update") or []]
    deleted = matching_rows(path, changes["delete_where"]) if changes.get("delete_where") else set()

    def position(name: Any) -> int:
        for index, column in enumerate(columns):
            if isinstance(name, str) and column["name"].casefold() == name.strip().casefold():
                return index
        raise TableError(f"There is no column called {name}. The columns are: {', '.join(column['name'] for column in columns)}.")

    renames = changes.get("rename_columns") or {}
    if not isinstance(renames, dict):
        raise TableError("rename_columns must map old names to new names.")
    for old, new in renames.items():
        columns[position(old)] = {**columns[position(old)], "name": new}
    for column in changes.get("change_columns") or []:
        index = position(column.get("name") if isinstance(column, dict) else None)
        changed = checked_columns([{**columns[index], **column, "kind": column.get("type") or columns[index]["kind"]}])[0]
        try:
            rows = [[*row[:index], value_for(changed, row[index]), *row[index + 1:]] for row in rows]
        except ValueError as error:
            raise TableError(f"The values can't all be converted. {error} Change or delete those rows first.") from None
        columns[index] = changed
    for name in changes.get("remove_columns") or []:
        index = position(name)
        del columns[index]
        rows = [[*row[:index], *row[index + 1:]] for row in rows]
    added = checked_columns(columns + list(changes.get("add_columns") or []))[len(columns):]
    columns += added
    rows = [row + [None] * len(added) for row in rows]
    columns = checked_columns(columns)

    changed_rows = set()
    for matched, values in updates:
        if not isinstance(values, dict) or not values:
            raise TableError("Each update needs set, such as {\"price\": 450000}.")
        for name, value in values.items():
            index = position(name)
            try:
                value = value_for(columns[index], value)
            except ValueError as error:
                raise TableError(str(error)) from None
            for row in matched:
                rows[row][index] = value
        changed_rows |= matched
    rows = [row for number, row in enumerate(rows) if number not in deleted]
    new_rows = checked_rows(columns, changes.get("add_rows") or [], len(rows) + 1)
    if len(rows) + len(new_rows) > MAX_EDIT_ROWS:
        raise TableError(f"A table can have at most {MAX_EDIT_ROWS:,} rows here.")
    counts = {"added": len(new_rows), "changed": len(changed_rows - deleted), "deleted": len(deleted)}
    return columns, rows + new_rows, counts

