"""The saved table that a background task of an agent may read: one version, which is checked before each thing that the task does."""

import json
import re
import sqlite3
from typing import Any

from earth_explorer.jobs import ItemFailed
from earth_explorer.settings import AppError

REFERENCE = re.compile(r"([0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?)(?:_v([1-9]\d{0,8}))?")


def find_table(db: sqlite3.Connection, wanted: str) -> tuple[str, int, bool]:
    """The ID and the version of a table that a request names, and whether it named the version."""
    match = REFERENCE.fullmatch(wanted.strip().lower())
    row = match and db.execute(
        f"SELECT asset_id, kind, current_number FROM assets WHERE state = 'live' AND {'asset_id' if len(match[1]) > 8 else 'substr(asset_id, 1, 8)'} = ?",
        (match[1],)).fetchone()
    if not row or row["kind"] != "table":
        raise AppError(f"There is no table {wanted[:60]}. Give the asset_id of a table. No job was made.")
    return row["asset_id"], int(match[2]) if match[2] else row["current_number"], bool(match[2])


def input_of(db: sqlite3.Connection, asset_id: str, number: int) -> dict[str, Any]:
    """The version that a task reads, as it is now."""
    row = db.execute(
        "SELECT a.title, a.license, v.folder, f.name, f.sha256, t.rows FROM assets a JOIN versions v USING (asset_id) JOIN files f USING (asset_id, number) "
        "JOIN table_versions t USING (asset_id, number) WHERE a.asset_id = ? AND v.number = ? AND a.state = 'live' AND v.state = 'live' AND f.name = 'data.parquet'",
        (asset_id, number)).fetchone()
    if not row:
        raise AppError("The table is in the trash, or doesn't have this version.")
    return {"asset_id": asset_id, "number": number, "title": row["title"], "license": row["license"], "rows": row["rows"],
            "file": f"{row['folder']}/{row['name']}", "sha256": row["sha256"],
            "columns": [dict(each) for each in db.execute(
                "SELECT name, role, kind FROM table_columns WHERE asset_id = ? AND number = ? ORDER BY ordinal", (asset_id, number))]}


def check_input(db: sqlite3.Connection, job_no: int, _ordinal: int = 1) -> None:
    """Before each request, lookup and publication: the table may still be used."""
    row = db.execute("SELECT input FROM agent_tasks WHERE job_no = ?", (job_no,)).fetchone()
    approved = json.loads(row["input"]) if row and row["input"] else None
    if not approved:
        return
    try:
        now = input_of(db, approved["asset_id"], approved["number"])
    except AppError as error:
        raise ItemFailed(f"“{approved['title']}” can't be read any more. {error}", "source_gone") from error
    if now["sha256"] != approved["sha256"]:
        raise ItemFailed(f"“{approved['title']}” is not the file that was approved.", "source_changed")


def check_publication(db: sqlite3.Connection, operation_id: str) -> None:
    """When the table that a task made becomes live, also after a restart."""
    row = db.execute("SELECT job_no FROM job_items JOIN agent_tasks USING (job_no) WHERE operation_id = ?", (operation_id,)).fetchone()
    if row:
        check_input(db, row["job_no"])
