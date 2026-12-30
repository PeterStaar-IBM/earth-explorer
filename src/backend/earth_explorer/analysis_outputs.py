"""What a job makes of many documents: one new table or document (plan of the analysis jobs, §7.4 and §8.1).

The step that writes has an operation ID, which the version in the library keeps (storage_operations.job_item): when the
app stops while it saves, the next start finds the version and makes no other one. When a document is read after all by
a later Retry, the job writes a new version of the same table or document, unless somebody changed it meanwhile: then
it makes a new one, and leaves theirs as it is. The same holds for a row or label that the user leaves out or takes in
again when the job has ended (update_table).
"""

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from earth_explorer import analysis_results, analysis_tables, document_index
from earth_explorer.analysis_operations import OPERATIONS, Stage, StepItem, Unit
from earth_explorer.assets import insert
from earth_explorer.editing import MAX_EDIT_ROWS, checked_columns, checked_rows
from earth_explorer.settings import AppError
from earth_explorer.store.database import now


# The last step of an operation whose results become one table. It asks no model: publish_table does all of it.
JOIN = Stage("join", "Making the table", ("table", "tables"), None, seconds=1.0)


def table_step(readers: list[tuple[int, list[Unit]]], first: int, request: dict[str, Any]) -> list[StepItem]:
    return [StepItem("write", "Make the table", tuple(ordinal for ordinal, _ in readers), (Unit("join", "join", "all rows"),))]


def latest(db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
    """What a job made last, with the asset as it is now."""
    row = db.execute(
        "SELECT o.*, a.title, a.kind, a.state, a.current_number FROM analysis_outputs o LEFT JOIN assets a USING (asset_id) "
        "WHERE o.job_no = ? ORDER BY o.rowid DESC LIMIT 1", (job_no,)).fetchone()
    if not row:
        return None
    return {"operation": row["operation_id"], "ordinal": row["ordinal"], "outcome": row["outcome"], "notes": json.loads(row["notes"]),
            **({"id": row["asset_id"], "reference": f"{row['asset_id'][:8]}_v{row['number']}", "kind": row["kind"], "title": row["title"],
                "version": row["number"], "available": row["state"] == "live"} if row["asset_id"] else {})}


def sources_of(db: sqlite3.Connection, job_no: int, revision: int, used: dict[int, int]) -> list[dict[str, Any]]:
    """Every document of a job and what became of it, for analysis_artifact_sources. used: results by ordinal."""
    return [{
        "job_no": job_no, "ordinal": ordinal, "revision": revision, "rows": used.get(ordinal, 0),
        "disposition": "used" if ordinal in used else {"done": "none", "skipped": "excluded"}.get(state, "failed"),
    } for ordinal, state in db.execute(
        "SELECT i.ordinal, i.state FROM job_items i JOIN document_analysis_items d USING (job_no, ordinal) "
        "WHERE i.job_no = ? AND d.part = 'read' ORDER BY i.ordinal", (job_no,))]


def still_here(db: sqlite3.Connection, job_no: int, ordinals: set[int]) -> None:
    """Before saving: what is cited can be opened."""
    gone = [row["title"] for row in db.execute(
        "SELECT i.ordinal, s.title FROM document_analysis_items i JOIN analysis_sources s USING (job_no, position) "
        "LEFT JOIN versions v ON v.asset_id = s.asset_id AND v.number = s.number AND v.state = 'live' "
        "WHERE i.job_no = ? AND v.number IS NULL", (job_no,)) if row["ordinal"] in ordinals]
    if gone:
        raise AppError(f"In the trash since it was read: {', '.join(gone[:3])}. Put it back and click Retry, or ask for a new job.")


def counts_of(sources: list[dict[str, Any]]) -> dict[str, int]:
    found = {"used": 0, "none": 0, "failed": 0, "excluded": 0}
    for each in sources:
        found[each["disposition"]] += 1
    return found


def record(db: sqlite3.Connection, context: Any, outcome: str, asset_id: str | None, number: int | None, notes: dict[str, Any]) -> None:
    item = context.item
    db.execute("INSERT INTO analysis_outputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (item.operation_id, item.job_no, item.ordinal, context.run_revision, outcome, asset_id, number,
                json.dumps(notes, ensure_ascii=False), now()))
    analysis_results.next_revision(db, item.job_no, "document")


def recorded(db: sqlite3.Connection, context: Any) -> bool:
    return db.execute("SELECT 1 FROM analysis_outputs WHERE operation_id = ?", (context.item.operation_id,)).fetchone() is not None


def replaced(context: Any, db: sqlite3.Connection) -> str | None:
    """The asset that this job made before and nobody changed, to save a new version of."""
    before = latest(db, context.item.job_no)
    if not before or not before.get("available"):
        return None
    current = db.execute("SELECT current_number FROM assets WHERE asset_id = ?", (before["id"],)).fetchone()[0]
    return before["id"] if current == before["version"] else None


def table_of(db: sqlite3.Connection, job_no: int) -> tuple[str, bool] | None:
    """The table that a job made last, also after a click, and whether it is as the job left it."""
    row = db.execute(
        "SELECT v.asset_id, v.number = a.current_number AS same FROM analysis_artifact_sources s JOIN versions v USING (asset_id, number) "
        "JOIN assets a USING (asset_id) WHERE s.job_no = ? AND a.kind = 'table' AND a.state = 'live' AND v.state = 'live' "
        "ORDER BY v.created DESC, v.number DESC LIMIT 1", (job_no,)).fetchone()
    return (row["asset_id"], bool(row["same"])) if row else None


def outcome_of(sources: list[dict[str, Any]]) -> str:
    return "published_with_gaps" if any(each["disposition"] == "failed" for each in sources) else "published"


def title_of(context: Any) -> str:
    """What the user asked for, or what the job is called."""
    with context.assets.catalogue.reading() as db:
        job = db.execute("SELECT title, name FROM jobs WHERE job_no = ?", (context.item.job_no,)).fetchone()
    return (context.request["options"].get("title") or job["title"]).strip()[:200]


def update_table(assets: Any, job_no: int, action_id: str) -> bool:
    """After the user left out some results, or took them in again: a new version of the table that the job made. Returns
    whether there is one. action_id: the click, which saves once."""
    with assets.lock:
        with assets.catalogue.reading() as db:
            row = db.execute("SELECT operation, request FROM analysis_requests WHERE job_no = ?", (job_no,)).fetchone()
            operation = OPERATIONS.get(row["operation"]) if row else None
            if not operation or not operation.table or not table_of(db, job_no):
                return False
            made = db.execute("SELECT ordinal, run_revision FROM analysis_outputs WHERE job_no = ? ORDER BY rowid DESC LIMIT 1", (job_no,)).fetchone()
        # A table that was saved with a click has no step, and is in no list of what the job made.
        publish_table(SimpleNamespace(
            assets=assets, operation=operation, request=json.loads(row["request"]), run_revision=made["run_revision"] if made else None,
            item=SimpleNamespace(job_no=job_no, ordinal=made["ordinal"] if made else None, operation_id=action_id)), again=True)
        return True


def publish_table(context: Any, again: bool = False) -> None:
    """The rows of all documents as one table. Called in the guarded step of the item (Jobs.side_effect). again: after a
    decision of the user, when some documents may be in the trash and no row may be left."""
    assets, item = context.assets, context.item
    with assets.lock:
        saved = assets.saved_by(item.operation_id)
        with assets.catalogue.reading() as db:
            if recorded(db, context):
                return
            results = analysis_tables.results_of(db, item.job_no)
            used: dict[int, int] = {}
            for each in results:
                used[each["ordinal"]] = used.get(each["ordinal"], 0) + 1
            if not again:
                still_here(db, item.job_no, set(used))
            sources = sources_of(db, item.job_no, analysis_results.revision_now(db, item.job_no), used)
            before, licenses = table_of(db, item.job_no), analysis_tables.licenses_of(db, item.job_no)
        notes = counts_of(sources)
        if not results and not again:
            assets.catalogue.write(lambda db: record(db, context, "no_results", None, None, notes))
            return
        if not saved:
            columns, rows = context.operation.table(context.request, results)
            if len(rows) > MAX_EDIT_ROWS:
                raise AppError(f"These are {len(rows):,} rows. A table can have at most {MAX_EDIT_ROWS:,}: ask for fewer documents.")
            columns = checked_columns(columns)
            saved = assets.add_table(title_of(context), columns, checked_rows(columns, rows), {"type": "analysis"}, licenses,
                                     replaces=before[0] if before and before[1] else None, job_item=item.operation_id, sources=sources)
        asset, version = saved
        if item.ordinal is not None:
            assets.catalogue.write(lambda db: record(db, context, outcome_of(sources), asset["id"], version["number"],
                                                     {**notes, "rows": version["rows"]}))


def publish_document(
    context: Any, statements: list[dict[str, Any]], write: Callable[[Path, list[dict[str, Any]]], dict[str, Any]],
    find: Callable[[Any], dict[int, dict[str, Any]]],
) -> None:
    """A document with the sentences that hold. statements: heading, text, verdict, reason and support, which is a list
    of finding_id, evidence_ids and ordinal. write makes the file from the sources; find says where each statement is in
    its index, by its position."""
    assets, item = context.assets, context.item
    kept = [each for each in statements if each["verdict"] == "supported"]
    with assets.lock:
        saved = assets.saved_by(item.operation_id)
        with assets.catalogue.reading() as db:
            if recorded(db, context):
                return
            used: dict[int, int] = {}
            for each in kept:
                for ordinal in {one["ordinal"] for one in each["support"]}:
                    used[ordinal] = used.get(ordinal, 0) + 1
            still_here(db, item.job_no, set(used))
            sources = sources_of(db, item.job_no, analysis_results.revision_now(db, item.job_no), used)
            existing, licenses = replaced(context, db), analysis_tables.licenses_of(db, item.job_no)
        notes = {**counts_of(sources), "statements": len(kept), "left_out": len(statements) - len(kept)}

        def keep(db: sqlite3.Connection, outcome: str, asset_id: str | None, number: int | None, places: dict[int, dict[str, Any]]) -> None:
            record(db, context, outcome, asset_id, number, notes)
            for position, each in enumerate(statements, 1):
                statement = str(uuid4())
                db.execute("INSERT INTO analysis_statements VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                    statement, item.operation_id, position, each["heading"], each["text"], each["verdict"], each["reason"],
                    json.dumps(places[position], ensure_ascii=False) if position in places else None))
                db.executemany("INSERT INTO analysis_statement_sources VALUES (?, ?, ?, ?)", [
                    (statement, place, finding, evidence) for place, (finding, evidence) in enumerate(
                        ((one["finding_id"], evidence) for one in each["support"] for evidence in one["evidence_ids"]), 1)])

        if not kept:
            assets.catalogue.write(lambda db: keep(db, "no_results", None, None, {}))
            return
        if not saved:
            def facts(db: sqlite3.Connection, key: dict[str, Any], measured: dict[str, Any]) -> None:
                insert(db, "document_versions", {**key, "format": "dclx", "pages": None, "texts": measured["texts"], "tables": 0})
                for source in sources:
                    insert(db, "analysis_artifact_sources", {**key, **source})

            saved = assets.save({"id": existing} if existing else None, "document", None, {"type": "analysis"}, licenses,
                                lambda folder: write(folder / "document.dclx", sources), facts, item.operation_id)
        asset, version = saved
        # Where each sentence is, read from the file that was saved.
        places = find(document_index.build(assets.document_path(asset, version))) if version.get("state") != "trash" else {}
        assets.catalogue.write(lambda db: keep(db, outcome_of(sources), asset["id"], version["number"], places))


def written(db: sqlite3.Connection, job_no: int) -> dict[str, Any]:
    """The sentences of the document that a job made last, each with its passages, also those that were left out."""
    made = latest(db, job_no)
    if not made:
        raise AppError("This job has not written anything yet.")
    support: dict[str, list[dict[str, Any]]] = {}
    for row in db.execute(
            "SELECT l.statement_id, e.evidence_id, e.page, e.excerpt, s.title, s.asset_id, s.number FROM analysis_statement_sources l "
            "JOIN analysis_statements t USING (statement_id) JOIN analysis_evidence e USING (evidence_id) "
            "JOIN analysis_sources s ON s.job_no = ? AND s.asset_id = e.asset_id AND s.number = e.number "
            "WHERE t.operation_id = ? ORDER BY l.statement_id, l.position", (job_no, made["operation"])):
        support.setdefault(row["statement_id"], []).append({
            "id": row["evidence_id"], "page": row["page"], "excerpt": (row["excerpt"] or "")[:analysis_results.SHOWN_WORDS],
            "title": row["title"], "asset": f"{row['asset_id'][:8]}_v{row['number']}"})
    return {"output": made, "statements": [
        {"id": row["statement_id"], "heading": row["heading"], "text": row["text"], "verdict": row["verdict"], "reason": row["reason"],
         "evidence": support.get(row["statement_id"], [])}
        for row in db.execute("SELECT * FROM analysis_statements WHERE operation_id = ? ORDER BY position", (made["operation"],))]}
