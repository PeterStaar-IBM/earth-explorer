"""Tables from the results of an analysis job (plan of the analysis jobs, §7.3 and §8.1), with a row for each result that
wasn't left out. A job makes its table by itself when it ends (analysis_outputs.py). Here, one click makes it for a job
that made none: one that was stopped, or one from before jobs did that.

A row names its document, its page and the ID of its result (analysis_changes.change_id), so that it can be traced back
after it was sorted, filtered or copied. analysis_artifact_sources has every document of the job, also those that gave
nothing. The same click sent twice makes one table: the version names the click (storage_operations.job_item).
"""

import json
import sqlite3
from typing import Any

from earth_explorer import analysis_results
from earth_explorer.analysis_operations import FULL_ID, OPERATIONS
from earth_explorer.editing import MAX_EDIT_ROWS, checked_columns, checked_rows
from earth_explorer.settings import AppError

NOT_ENDED = ("scanning", "waiting_for_start", "running")


def results_of(db: sqlite3.Connection, job_no: int) -> list[dict[str, Any]]:
    """Every result that stays in the job and was not left out, in the order of the documents and their rows."""
    evidence: dict[str, list[dict[str, Any]]] = {}
    for row in db.execute(
            "SELECT l.finding_id, e.page, e.excerpt FROM analysis_finding_evidence l JOIN analysis_findings f USING (finding_id) "
            "JOIN analysis_evidence e USING (evidence_id) WHERE f.job_no = ? ORDER BY l.finding_id, l.position", (job_no,)):
        evidence.setdefault(row["finding_id"], []).append({"page": row["page"], "excerpt": row["excerpt"]})
    findings: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for row in db.execute("SELECT finding_id, ordinal, field, value FROM analysis_findings WHERE job_no = ? ORDER BY ordinal, field, position",
                          (job_no,)):
        findings.setdefault((row["ordinal"], row["field"]), []).append(
            {"value": json.loads(row["value"]), "evidence": evidence.get(row["finding_id"], [])})
    rows = db.execute(
        "SELECT c.change_id, c.ordinal, c.field, c.reason, s.asset_id, s.number, s.title FROM analysis_changes c "
        "JOIN document_analysis_items i USING (job_no, ordinal) JOIN analysis_sources s ON s.job_no = i.job_no AND s.position = i.position "
        "JOIN job_items j ON j.job_no = c.job_no AND j.ordinal = c.ordinal WHERE c.job_no = ? AND c.state = 'found' AND j.state = 'done'", (job_no,)).fetchall()
    return [{"id": row["change_id"], "ordinal": row["ordinal"], "title": row["title"], "document": f"{row['asset_id'][:8]}_v{row['number']}",
             "reason": row["reason"], "found": findings.get((row["ordinal"], row["field"]), [])}
            for row in sorted(rows, key=lambda one: (one["ordinal"], *analysis_results.place_of(one["field"])))]


def licenses_of(db: sqlite3.Connection, job_no: int) -> str:
    return "; ".join(each[0] for each in db.execute(
        "SELECT DISTINCT a.license FROM analysis_sources s JOIN assets a USING (asset_id) WHERE s.job_no = ? AND a.license != '' "
        "ORDER BY a.license", (job_no,)))


def saved(assets: Any, job_no: int, action_id: str) -> dict[str, Any] | None:
    """The table that this click made before."""
    found = assets.saved_by(action_id)
    if not found:
        return None
    asset, version = found
    with assets.catalogue.reading() as db:
        source = db.execute("SELECT job_no FROM analysis_artifact_sources WHERE asset_id = ? AND number = ? LIMIT 1",
                            (asset["id"], version["number"])).fetchone()
    if not source or source["job_no"] != job_no:
        raise AppError("This click already saved something else.")
    return {"table": f"{asset['id'][:8]}_v{version['number']}", "id": asset["id"], "title": asset["title"], "rows": version.get("rows")}


def save(assets: Any, job_no: int, wanted: Any) -> dict[str, Any]:
    """Saves the results of a job as a new table: {"action_id", "revision", "title"}."""
    if not isinstance(wanted, dict) or set(wanted) - {"action_id", "revision", "title"}:
        raise AppError("Saving a table has action_id, revision and title.")
    action_id, seen, title = wanted.get("action_id"), wanted.get("revision"), wanted.get("title")
    if not isinstance(action_id, str) or not FULL_ID.fullmatch(action_id):
        raise AppError("This click has no ID from the app.")
    if title is not None and (not isinstance(title, str) or not 1 <= len(title.strip()) <= 200):
        raise AppError("Give the table a name of at most 200 characters.")
    with assets.lock:
        if before := saved(assets, job_no, action_id):
            return before
        with assets.catalogue.reading() as db:
            job = db.execute("SELECT state, title, name FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
            row = db.execute("SELECT operation, request FROM analysis_requests WHERE job_no = ?", (job_no,)).fetchone()
            operation = OPERATIONS.get(row["operation"]) if row else None
            if not operation or not operation.table:
                raise AppError("This job has no results to save as a table.")
            if job["state"] in NOT_ENDED:
                raise AppError("Save the table when the job has ended, or stop it first.")
            if type(seen) is not int or seen != analysis_results.revision_now(db, job_no):
                raise AppError("The results changed since you saw them. Look at them again.")
            results = results_of(db, job_no)
            items = db.execute("SELECT ordinal, state FROM job_items JOIN document_analysis_items USING (job_no, ordinal) "
                               "WHERE job_no = ? AND part = 'read' ORDER BY ordinal", (job_no,)).fetchall()
            licenses = licenses_of(db, job_no)
        columns, rows = operation.table(json.loads(row["request"]), results)
        if not rows:
            raise AppError("Nothing was found, so there is no table to save.")
        if len(rows) > MAX_EDIT_ROWS:
            raise AppError(f"These are {len(rows):,} rows. A table can have at most {MAX_EDIT_ROWS:,}: ask for fewer documents or rows.")
        columns = checked_columns(columns)
        counts: dict[int, int] = {}
        for each in results:
            counts[each["ordinal"]] = counts.get(each["ordinal"], 0) + 1
        sources = [{
            "job_no": job_no, "ordinal": item["ordinal"], "revision": seen, "rows": counts.get(item["ordinal"], 0),
            "disposition": "used" if item["ordinal"] in counts else {"done": "none", "skipped": "excluded"}.get(item["state"], "failed"),
        } for item in items]
        asset, version = assets.add_table(
            (title or job["name"] or job["title"]).strip()[:200], columns, checked_rows(columns, rows), {"type": "analysis"},
            licenses, job_item=action_id, sources=sources)
    return {"table": f"{asset['id'][:8]}_v{version['number']}", "id": asset["id"], "title": asset["title"], "rows": version["rows"]}
