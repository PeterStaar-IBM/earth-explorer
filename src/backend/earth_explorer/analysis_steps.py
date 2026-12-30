"""The steps of a job that makes one thing from many documents, which need the results of others (plan of the analysis
jobs, §7.1 and §7.4): when a step can run, what happens when a document could not be read, and what the user decides.

A step waits until all that it needs has ended. When something that it needs failed, it is blocked (needs_review), and
the job ends without writing anything. The user then retries, or lets it write without the documents that failed. A
document that a later Retry does read makes the steps after it run again, and only those. An operation with gaps, such
as one that only puts rows in a table, goes on without what failed by itself.

A document that went to the trash, left the collection, or whose results of an earlier job the user turned down since is
not used any more (check): not in a request, and not in what is saved. The steps that used it lose what they made.
"""

import json
import sqlite3
from uuid import uuid4

from earth_explorer.analysis_operations import OPERATIONS, RESULTS
from earth_explorer.jobs import Item, ItemFailed
from earth_explorer.store.database import now

BLOCKED = "blocked"
# A document that failed counts as ended when the user chose to go on without it.
ACCEPTED = ("EXISTS (SELECT 1 FROM analysis_gaps g WHERE g.job_no = i.job_no AND g.ordinal = i.ordinal AND g.withdrawn IS NULL)")


class SourcesGone(ItemFailed):
    """A step uses documents that may not be used any more. sources: their ordinals, each with the code and the reason."""

    def __init__(self, sources: dict[int, tuple[str, str]], goes_on: bool) -> None:
        # Where the user decides, the step is blocked. Else it runs again at once, without them.
        super().__init__("Something that it needs may not be used any more.", BLOCKED, review=not goes_on, after=0 if goes_on else None)
        self.sources, self.goes_on = sources, goes_on


def gone(db: sqlite3.Connection, job_no: int, ordinals: list[int]) -> dict[int, tuple[str, str]]:
    """Which of these documents may not be used any more, each with the code and the reason."""
    scope = json.loads(db.execute("SELECT request FROM analysis_requests WHERE job_no = ?", (job_no,)).fetchone()[0])["scope"]
    collection, earlier = scope.get("collection_id"), scope.get(RESULTS)
    found = {}
    for row in db.execute(
            "SELECT i.ordinal, v.number IS NOT NULL AS live, (? IS NULL OR EXISTS (SELECT 1 FROM collection_members m JOIN collections c USING (collection_id) "
            "WHERE m.collection_id = ? AND m.asset_id = s.asset_id AND c.state = 'live')) AS member "
            "FROM document_analysis_items i JOIN analysis_sources s USING (job_no, position) LEFT JOIN versions v ON v.asset_id = s.asset_id "
            "AND v.number = s.number AND v.state = 'live' WHERE i.job_no = ? AND i.ordinal IN (SELECT value FROM json_each(?))",
            (collection, collection, job_no, json.dumps(ordinals))):
        if not row["live"]:
            found[row["ordinal"]] = "in_trash", "It went to the trash after Start."
        elif not row["member"]:
            found[row["ordinal"]] = "left_collection", "It left the collection after Start."
    if earlier:
        for (ordinal,) in db.execute(
                "SELECT DISTINCT f.ordinal FROM analysis_findings f JOIN analysis_changes c ON c.change_id = f.value ->> 'result' "
                "WHERE f.job_no = ? AND f.ordinal IN (SELECT value FROM json_each(?)) AND c.state != 'found'", (job_no, json.dumps(ordinals))):
            found.setdefault(ordinal, ("withdrawn", f"A result of it in job #{earlier['job']} was left out after Start. Ask for a new job to use its other results."))
    return found


def check(db: sqlite3.Connection, job_no: int, ordinal: int) -> None:
    """Before each request, and in the transaction that saves: all documents behind an item may still be used."""
    part = db.execute("SELECT part FROM document_analysis_items WHERE job_no = ? AND ordinal = ?", (job_no, ordinal)).fetchone()[0]
    if part == "read":
        for code, reason in gone(db, job_no, [ordinal]).values():
            # Where the user decides about what is missing, this is something that is missing.
            raise ItemFailed(reason, code, skipped=goes_on(db, job_no) or not has_steps(db, job_no))
        return
    before = [row[0] for row in db.execute("""
        WITH RECURSIVE earlier (ordinal) AS (
          SELECT input FROM analysis_step_inputs WHERE job_no = ? AND ordinal = ?
          UNION SELECT s.input FROM analysis_step_inputs s JOIN earlier e ON s.ordinal = e.ordinal WHERE s.job_no = ?)
        SELECT e.ordinal FROM earlier e JOIN document_analysis_items d ON d.job_no = ? AND d.ordinal = e.ordinal
        JOIN job_items i ON i.job_no = d.job_no AND i.ordinal = d.ordinal WHERE d.part = 'read' AND i.state = 'done'""",
        (job_no, ordinal, job_no, job_no))]
    if lost := gone(db, job_no, before):
        raise SourcesGone(lost, goes_on(db, job_no))


def check_publication(db: sqlite3.Connection, operation_id: str) -> None:
    """Check an analysis item by its durable ID when its pending version becomes live, including after restart.
    User decisions and other kinds of jobs have no document analysis item."""
    item = db.execute(
        "SELECT job_no, ordinal FROM job_items JOIN document_analysis_items USING (job_no, ordinal) WHERE operation_id = ?",
        (operation_id,)).fetchone()
    if item:
        check(db, item["job_no"], item["ordinal"])


def withdraw(db: sqlite3.Connection, item: Item, lost: SourcesGone) -> None:
    """Takes documents out of a job that may not be used any more, and what the steps after them made of them. The step
    that noticed it ends after this, and is then blocked, or runs again."""
    row = db.execute("SELECT state, generation FROM job_items WHERE job_no = ? AND ordinal = ?", (item.job_no, item.ordinal)).fetchone()
    if tuple(row) != ("running", item.generation):
        return
    for ordinal, (code, reason) in lost.sources.items():
        db.execute("UPDATE job_items SET state = ?, reason = ?, error_code = ?, updated = ? WHERE job_no = ? AND ordinal = ? AND state = 'done'",
                   ("skipped" if lost.goes_on else "failed", reason, code, now(), item.job_no, ordinal))
    for ordinal in after(db, item.job_no, list(lost.sources)):
        run_again(db, item.job_no, ordinal, None if ordinal == item.ordinal else "waiting")


def run_again(db: sqlite3.Connection, job_no: int, ordinal: int, state: str | None) -> None:
    """A step forgets what it made. state: of its item, or None for one that still runs. It is another operation then: what
    it saved before stays, and it saves once more."""
    if state:
        db.execute("UPDATE job_items SET state = ?, reason = NULL, error_code = NULL, operation_id = ?, updated = ? "
                   "WHERE job_no = ? AND ordinal = ?", (state, str(uuid4()), now(), job_no, ordinal))
    db.execute("UPDATE analysis_units SET state = 'waiting', result = NULL, code = NULL, reason = NULL, updated = ? "
               "WHERE job_no = ? AND ordinal = ?", (now(), job_no, ordinal))


def has_steps(db: sqlite3.Connection, job_no: int) -> bool:
    return db.execute("SELECT 1 FROM analysis_step_inputs WHERE job_no = ? LIMIT 1", (job_no,)).fetchone() is not None


def ready(db: sqlite3.Connection, job_no: int, ordinal: int) -> bool:
    """Whether all that an item needs has ended. A document needs nothing."""
    return db.execute(
        "SELECT 1 FROM analysis_step_inputs s JOIN job_items i ON i.job_no = s.job_no AND i.ordinal = s.input "
        f"WHERE s.job_no = ? AND s.ordinal = ? AND NOT (i.state IN ('done', 'skipped') OR (i.state = 'failed' AND {ACCEPTED})) LIMIT 1",
        (job_no, ordinal)).fetchone() is None


def after(db: sqlite3.Connection, job_no: int, ordinals: list[int]) -> list[int]:
    """The steps that need these items, also through other steps."""
    return [row[0] for row in db.execute("""
        WITH RECURSIVE later (ordinal) AS (
          SELECT ordinal FROM analysis_step_inputs WHERE job_no = ? AND input IN (SELECT value FROM json_each(?))
          UNION SELECT s.ordinal FROM analysis_step_inputs s JOIN later l ON s.input = l.ordinal WHERE s.job_no = ?)
        SELECT ordinal FROM later ORDER BY ordinal""", (job_no, json.dumps(ordinals), job_no))]


def goes_on(db: sqlite3.Connection, job_no: int) -> bool:
    """Whether the operation writes without what failed, with no decision of the user (Operation.gaps)."""
    operation = OPERATIONS.get(db.execute("SELECT operation FROM analysis_requests WHERE job_no = ?", (job_no,)).fetchone()[0])
    return bool(operation and operation.gaps)


def settle(db: sqlite3.Connection, job_no: int) -> None:
    """When an item ended or a job goes on, in the same transaction: steps that can't run are blocked, so that no job
    waits for ever; and steps after a document that was read after all run again."""
    if not has_steps(db, job_no):
        return
    running = db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] == "running"
    read = [row[0] for row in db.execute(
        "SELECT g.ordinal FROM analysis_gaps g JOIN job_items i USING (job_no, ordinal) WHERE g.job_no = ? "
        "AND g.withdrawn IS NULL AND i.state = 'done'", (job_no,))]
    if read:
        db.execute("UPDATE analysis_gaps SET withdrawn = ? WHERE job_no = ? AND withdrawn IS NULL "
                   "AND ordinal IN (SELECT value FROM json_each(?))", (now(), job_no, json.dumps(read)))
        for ordinal in after(db, job_no, read):
            run_again(db, job_no, ordinal, "waiting" if running else "stopped")
    if goes_on(db, job_no):
        reads = dict(db.execute("SELECT i.state, count(*) FROM job_items i JOIN document_analysis_items d USING (job_no, ordinal) "
                                "WHERE i.job_no = ? AND d.part = 'read' GROUP BY i.state", (job_no,)))
        if set(reads) - {"done", "failed", "skipped"}:
            return  # What failed is looked at when all documents have ended.
        if reads.get("done"):
            db.execute("INSERT INTO analysis_gaps (job_no, ordinal, run_revision, reason, accepted) "
                       "SELECT i.job_no, i.ordinal, (SELECT max(run_revision) FROM analysis_runs r WHERE r.job_no = i.job_no), i.reason, ? "
                       "FROM job_items i JOIN document_analysis_items d USING (job_no, ordinal) "
                       f"WHERE i.job_no = ? AND d.part = 'read' AND i.state = 'failed' AND NOT {ACCEPTED}", (now(), job_no))
    # A step comes after all that it needs, so one pass is enough.
    for (ordinal,) in db.execute(
            "SELECT DISTINCT s.ordinal FROM analysis_step_inputs s JOIN job_items i USING (job_no, ordinal) "
            "WHERE s.job_no = ? AND i.state = 'waiting' ORDER BY s.ordinal", (job_no,)).fetchall():
        if db.execute("SELECT 1 FROM analysis_step_inputs s JOIN job_items i ON i.job_no = s.job_no AND i.ordinal = s.input "
                      "WHERE s.job_no = ? AND s.ordinal = ? AND (i.state = 'needs_review' OR (i.state = 'failed' "
                      f"AND NOT {ACCEPTED})) LIMIT 1", (job_no, ordinal)).fetchone():
            db.execute("UPDATE job_items SET state = 'needs_review', error_code = ?, reason = ?, updated = ? WHERE job_no = ? AND ordinal = ?",
                       (BLOCKED, "Something that it needs could not be read or made.", now(), job_no, ordinal))


def unblock(db: sqlite3.Connection, job_no: int) -> None:
    """Before Retry. What still can't run is blocked again by settle."""
    db.execute("UPDATE job_items SET state = 'waiting', reason = NULL, error_code = NULL, updated = ? "
               "WHERE job_no = ? AND state = 'needs_review' AND error_code = ?", (now(), job_no, BLOCKED))


def failed_documents(db: sqlite3.Connection, job_no: int) -> list[sqlite3.Row] | None:
    """The documents that a job could be written without, or None when that is no choice: nothing is blocked, a step
    itself failed, or no document was read."""
    rows = db.execute(
        f"SELECT i.ordinal, i.state, i.reason, d.part, {ACCEPTED} AS accepted FROM job_items i "
        "JOIN document_analysis_items d USING (job_no, ordinal) WHERE i.job_no = ?", (job_no,)).fetchall()
    failed = [row for row in rows if row["state"] == "failed" and not row["accepted"]]
    if not failed or any(row["part"] != "read" for row in failed) or not any(row["state"] == "needs_review" for row in rows) \
            or not any(row["part"] == "read" and row["state"] == "done" for row in rows):
        return None
    return failed


def accept(db: sqlite3.Connection, job_no: int, run_revision: int) -> None:
    """Write without the documents that failed: kept as a decision, with why each failed."""
    db.executemany("INSERT INTO analysis_gaps (job_no, ordinal, run_revision, reason, accepted) VALUES (?, ?, ?, ?, ?)",
                   [(job_no, row["ordinal"], run_revision, row["reason"], now()) for row in failed_documents(db, job_no) or []])
