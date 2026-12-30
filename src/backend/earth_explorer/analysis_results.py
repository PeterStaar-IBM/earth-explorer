"""What an analysis job found in documents, what it saved, and what the user decides about the rest (plan of the
analysis jobs, §4.2, §6.1 and §8).

A finding is a value with the places in the version that say it. What follows from the findings of a field is one
change: saved when the field was empty, also when something about it is uncertain, which its reason says. A value that
is there stays (kept), unless the job was asked to overwrite: then only what the user typed stays. Only a job that was
asked to wait for a review saves nothing by itself (pending). All that a document gets is written in one transaction with its receipt, so it is there once or not at all.

A decision names the revision of the results that was on screen, and has an ID for the click: a click that is sent
twice counts once. Accept and Undo look at the document as it is then. When somebody changed the field meanwhile,
nothing is overwritten: the user sees the new value, and decides again.
"""

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from earth_explorer import analysis_steps, document_metadata, evidence
from earth_explorer.analysis_operations import FULL_ID, digest
from earth_explorer.settings import AppError
from earth_explorer.store.database import now
from earth_explorer.store.sources import origin_number

# From which states each action works, and what comes out.
ACTIONS = {"accept": (("pending", "kept"), "accepted"), "reject": (("pending", "found"), "rejected"),
           "undo": (("saved", "accepted"), "undone"), "reopen": (("rejected", "undone"), "pending")}
# Results that stay in the job (keep): the field of the labels of a document, and of its rows: row:1, row:2 and so on. rows
# says that there is none.
LABELS, ROWS, ROW = "labels", "rows", "row:"
# What a document says for a summary (summarize.py): note:1, note:2 and so on. notes says that there is none.
NOTES, NOTE = "notes", "note:"
# The note of a cell with a name that the document doesn't print, such as "time" for "needs 5 s".
OWN_WORDS = "in the model's words"
STATES = ("pending", "saved", "accepted", "kept", "unchanged", "rejected", "undone", "unsavable", "none_found", "found")
PAGE_DOCUMENTS = 20
# Of the rows of one document, how many a page shows. The table that is saved has all.
PAGE_ROWS = 200
MOST_DECIDED = 1000
# Of a long list, how many items and places a page shows. One change alone has all.
SHOWN_ITEMS = 3
SHOWN_WORDS = 300


@dataclass
class Found:
    """One value and where it is. evidence: from evidence.text_evidence and its like, checked against the version."""
    value: Any
    evidence: list[dict[str, Any]]
    unit: int
    method: str = "transcribed"


@dataclass
class Proposal:
    """What the findings say about one field. value: as document_metadata stores it, or None when it can't be stored
    or when nothing was found."""
    field: str
    value: Any
    found: list[Found] = field(default_factory=list)
    # What is uncertain about it.
    doubts: list[str] = field(default_factory=list)
    # What else to know about it.
    remarks: list[str] = field(default_factory=list)
    # The value as it was found, when it can't be stored.
    unsavable: Any = None


@dataclass
class Kept:
    """A result that stays in the job: what it says in short, and its findings. state: found, or none_found."""
    field: str
    value: Any
    found: list[Found] = field(default_factory=list)
    reason: str | None = None
    state: str = "found"


def stays(name: str) -> bool:
    """Whether a result stays in the job, and is no field of the metadata."""
    return name in (LABELS, ROWS, NOTES) or name.startswith((ROW, NOTE))


def place_of(name: str) -> tuple[int, int]:
    """The order of the results of a document: the metadata in its order, and rows, pictures and tables by their number."""
    kind, _, number = name.partition(":")
    if number:
        return {"table": 2, "heading": 3}.get(kind, 1), int(number)
    return 0, list(document_metadata.FIELDS).index(name) if name in document_metadata.FIELDS else 99


def compared(name: str, value: Any) -> Any:
    """A value without what makes no difference: capitals, spaces and the kinds of dashes and quotes."""
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value).casefold()
        text = re.sub(r"[‐-―−]", "-", text).translate(str.maketrans("‘’“”", "''\"\""))
        if name == "doi":
            text = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text)
        return " ".join(text.split())
    if isinstance(value, list):
        return [compared(name, item) for item in value]
    if isinstance(value, dict):
        return {key: compared(name, item) for key, item in value.items()}
    return value


def value_now(db: sqlite3.Connection, asset_id: str, name: str) -> tuple[Any, int | None]:
    """What the metadata of a document says for a field, and its latest change."""
    value = document_metadata.read(db, [asset_id]).get(asset_id, {}).get(name)
    change = db.execute("SELECT max(change_no) FROM metadata_changes WHERE asset_id = ? AND field = ?", (asset_id, name)).fetchone()[0]
    return value, change


def converted_again(db: sqlite3.Connection, asset_id: str, number: int) -> tuple[int, str] | None:
    """When a document was converted again since this version: the version of that, and what to say of a result that was read
    before. A version that a job or the user made by changing descriptions, classes or levels has the same text."""
    read, current = db.execute(
        f"SELECT {origin_number('a.asset_id', '?')}, {origin_number('a.asset_id', 'a.current_number')} FROM assets a WHERE a.asset_id = ?",
        (number, number, asset_id)).fetchone()
    return None if read == current else (current, f"It was read in version {number}, and the document was converted again since, as version {current}.")


def typed(db: sqlite3.Connection, asset_id: str, name: str) -> bool:
    """Whether the user typed the value that a field has now. A result that they accepted was found by a job, and Undo
    gives back a value of before, which was typed or not."""
    rows = db.execute("SELECT change_no, set_by FROM metadata_changes WHERE asset_id = ? AND field = ? ORDER BY change_no DESC",
                      (asset_id, name)).fetchall()
    decided = {row["change_no"]: row["state_after"] for row in db.execute(
        "SELECT d.change_no, d.state_after FROM analysis_changes c JOIN analysis_decisions d USING (change_id) "
        "WHERE c.asset_id = ? AND c.field = ? AND d.change_no IS NOT NULL", (asset_id, name))}
    place = 0
    while place < len(rows) and decided.get(rows[place]["change_no"]) == "undone":
        place += 2  # The undo, and the change that it took back, which was the latest one then.
    return place < len(rows) and rows[place]["set_by"] == "user" and rows[place]["change_no"] not in decided


def next_revision(db: sqlite3.Connection, job_no: int, action: str, action_id: str | None = None, asked: str | None = None) -> int:
    revision = revision_now(db, job_no) + 1
    db.execute("INSERT INTO analysis_result_revisions (job_no, revision, action, action_id, asked, created) VALUES (?, ?, ?, ?, ?, ?)",
               (job_no, revision, action, action_id, asked, now()))
    return revision


def revision_now(db: sqlite3.Connection, job_no: int) -> int:
    return db.execute("SELECT coalesce(max(revision), 0) FROM analysis_result_revisions WHERE job_no = ?", (job_no,)).fetchone()[0]


def write_findings(db: sqlite3.Connection, context: Any, name: str, findings: list[Found], stamp: str) -> None:
    """What was found for a field, each with its places."""
    item, source, index = context.item, context.source, context.index
    asset_id, number, model = source["asset_id"], source["number"], next(route.name for route in context.routes.values())
    for position, found in enumerate(findings, 1):
        finding = str(uuid4())
        db.execute("INSERT INTO analysis_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (finding, item.job_no, item.ordinal, found.unit, context.run_revision, asset_id, number, name, position,
                    json.dumps(found.value, ensure_ascii=False), found.method, model, context.operation.revision, stamp))
        kept = dict.fromkeys(evidence.save(db, asset_id, number, index, place) for place in found.evidence)
        db.executemany("INSERT INTO analysis_finding_evidence VALUES (?, ?, ?)",
                       [(finding, place, one) for place, one in enumerate(kept, 1)])


def write_receipt(db: sqlite3.Connection, item: Any, revision: int, notes: dict[str, Any], stamp: str) -> None:
    db.execute("INSERT INTO analysis_receipts VALUES (?, ?, ?, ?, ?, ?)",
               (item.operation_id, item.job_no, item.ordinal, revision, json.dumps(notes, ensure_ascii=False), stamp))


def has_receipt(db: sqlite3.Connection, operation_id: str) -> bool:
    return db.execute("SELECT 1 FROM analysis_receipts WHERE operation_id = ?", (operation_id,)).fetchone() is not None


def keep(context: Any, results: list[Kept], notes: dict[str, Any]) -> None:
    """Writes results that stay in the job, all of a document at once. Called in the guarded step of its item, as
    publish is. Nothing in the library changes, so a new conversion of the document only adds a note."""
    item, source = context.item, context.source

    def write(db: sqlite3.Connection) -> None:
        if has_receipt(db, item.operation_id):
            return
        asset_id, number = source["asset_id"], source["number"]
        analysis_steps.check(db, item.job_no, item.ordinal)
        current = db.execute("SELECT current_number FROM assets WHERE asset_id = ? AND state = 'live'", (asset_id,)).fetchone()
        if not current:
            raise AppError("The document is in the trash.")
        revision, stamp = next_revision(db, item.job_no, "document"), now()
        again = converted_again(db, asset_id, number)
        newer = {"newer_version": again[0]} if again else {}
        for each in results:
            write_findings(db, context, each.field, each.found, stamp)
            db.execute("INSERT INTO analysis_changes VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, NULL)", (
                str(uuid4()), item.job_no, item.ordinal, asset_id, number, each.field,
                None if each.value is None else json.dumps(each.value, ensure_ascii=False),
                None if each.value is None else digest(each.value), each.state, each.reason))
        write_receipt(db, item, revision, {**notes, **newer}, stamp)

    context.jobs.catalogue.write(write)


def publish(context: Any, proposals: list[Proposal], notes: dict[str, Any], mode: str) -> None:
    """Writes all results of a document at once. mode: fill_missing fills in its empty fields, overwrite also replaces
    what the user didn't type, and review only shows them. Called in the guarded step of its item (Jobs.side_effect)."""
    item, source = context.item, context.source

    def write(db: sqlite3.Connection) -> None:
        if has_receipt(db, item.operation_id):
            return  # It was written, and the app stopped before it could say so.
        asset_id, number = source["asset_id"], source["number"]
        analysis_steps.check(db, item.job_no, item.ordinal)
        current = db.execute("SELECT current_number FROM assets WHERE asset_id = ? AND state = 'live'", (asset_id,)).fetchone()
        if not current:
            raise AppError("The document is in the trash.")
        revision, stamp = next_revision(db, item.job_no, "document"), now()
        again = converted_again(db, asset_id, number)
        decided: list[tuple[Proposal, str, str | None, Any, int | None, str | None]] = []
        fills: dict[str, Any] = {}
        for each in proposals:
            write_findings(db, context, each.field, each.found, stamp)
            before, change = value_now(db, asset_id, each.field)
            sign = digest(compared(each.field, each.value)) if each.value is not None else None
            doubts = [*each.doubts]
            baseline = source["baseline"].get(each.field)
            touched = bool(baseline) and baseline["change"] != change
            if again:  # It may say something else now, so the user decides.
                doubts.append(again[1])
            if each.value is None:
                state = "unsavable" if each.unsavable is not None else "none_found"
            elif before is not None and compared(each.field, before) == compared(each.field, each.value):
                state, doubts = "unchanged", []
            elif refused := refused_before(db, asset_id, number, each.field, sign):
                state, doubts = "rejected", [refused]
            elif mode != "review" and not again and not touched and (before is None or (mode == "overwrite" and not typed(db, asset_id, each.field))):
                state = "saved"
                fills[each.field] = each.value
            else:
                state = "pending" if mode == "review" or again and before is None and not touched else "kept"
                doubts = [*(["The field was changed after Start."] if touched else [] if before is None else
                            ["You typed the value that is there."] if mode == "overwrite" else ["The document already had another value."]), *doubts]
            decided.append((each, state, " ".join([*doubts, *each.remarks]) or None, before, change, sign))
        saved = {}
        if fills:
            for done in document_metadata.apply(db, asset_id, fills, [], "model"):
                saved[done["field"]] = done["change_no"]
        for each, state, reason, before, change, sign in decided:
            after = each.value if each.value is not None else each.unsavable
            db.execute("INSERT INTO analysis_changes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                str(uuid4()), item.job_no, item.ordinal, asset_id, number, each.field,
                None if before is None else json.dumps(before, ensure_ascii=False), change,
                None if after is None else json.dumps(after, ensure_ascii=False), sign, state, reason, saved.get(each.field)))
        write_receipt(db, item, revision, notes, stamp)

    context.jobs.catalogue.write(write)


def refused_before(db: sqlite3.Connection, asset_id: str, number: int, name: str, sign: str | None) -> str | None:
    """Whether the user turned down this value for this version before, unless they opened it again since."""
    row = db.execute(
        "SELECT c.state, c.job_no FROM analysis_changes c JOIN analysis_decisions d USING (change_id) "
        "JOIN analysis_result_revisions r ON r.job_no = d.job_no AND r.revision = d.revision "
        "WHERE c.asset_id = ? AND c.number = ? AND c.field = ? AND c.digest = ? ORDER BY r.created DESC, r.rowid DESC LIMIT 1",
        (asset_id, number, name, sign)).fetchone()
    if not row or row["state"] not in ("rejected", "undone"):
        return None
    return f"You {'rejected' if row['state'] == 'rejected' else 'undid'} this value in job #{row['job_no']}."


def restored(db: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """At start: a document whose results were written is done, also when the app stopped before it said so."""
    if not has_receipt(db, row["operation_id"]):
        return False
    db.execute("UPDATE analysis_units SET state = 'done', updated = ? WHERE job_no = ? AND ordinal = ? "
               "AND state IN ('waiting', 'answered')", (now(), row["job_no"], row["ordinal"]))
    return True


# What the views show

def counts(db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
    """How many results a job has in each state, or None when it has none."""
    revision = revision_now(db, job_no)
    if not revision:
        return None
    found = dict(db.execute("SELECT state, count(*) FROM analysis_changes WHERE job_no = ? GROUP BY state", (job_no,)))
    waiting = db.execute("SELECT count(DISTINCT ordinal) FROM analysis_changes WHERE job_no = ? AND state = 'pending'", (job_no,)).fetchone()[0]
    return {"revision": revision, "states": {state: found[state] for state in STATES if state in found}, "documents_to_review": waiting,
            # The tables that were saved from it, the latest first.
            "tables": [{"id": row["asset_id"], "table": f"{row['asset_id'][:8]}_v{row['current_number']}", "title": row["title"]}
                       for row in db.execute(
                "SELECT asset_id, title, current_number FROM assets WHERE state = 'live' AND asset_id IN "
                "(SELECT asset_id FROM analysis_artifact_sources WHERE job_no = ?) AND asset_id NOT IN "
                "(SELECT asset_id FROM analysis_outputs WHERE job_no = ? AND asset_id IS NOT NULL) ORDER BY created DESC", (job_no, job_no))]}


def places(db: sqlite3.Connection, change: sqlite3.Row, most: int | None) -> list[dict[str, Any]]:
    """The findings of a change with their evidence, in their order."""
    rows = db.execute(
        "SELECT f.finding_id, f.position, f.value, f.method, f.model FROM analysis_findings f WHERE f.job_no = ? AND f.ordinal = ? "
        "AND f.field = ? ORDER BY f.position LIMIT ?", (change["job_no"], change["ordinal"], change["field"], -1 if most is None else most))
    found = []
    for row in rows.fetchall():
        kept = db.execute("SELECT e.evidence_id, e.page, e.kind, e.excerpt FROM analysis_finding_evidence l JOIN analysis_evidence e "
                          "USING (evidence_id) WHERE l.finding_id = ? ORDER BY l.position", (row["finding_id"],)).fetchall()
        found.append({"id": row["finding_id"], "value": json.loads(row["value"]), "method": row["method"], "model": row["model"], "evidence": [
            {"id": one["evidence_id"], "page": one["page"], "kind": one["kind"], "excerpt": (one["excerpt"] or "")[:SHOWN_WORDS]}
            for one in kept]})
    return found


def described(db: sqlite3.Connection, change: sqlite3.Row, whole: bool) -> dict[str, Any]:
    before, after = (None if change[name] is None else json.loads(change[name]) for name in ("before", "after"))
    short = {}
    if stays(change["field"]):
        whole = True  # A row is short, and is shown with all its values.
    if not whole:
        for name, value in (("before", before), ("after", after)):
            if isinstance(value, list) and len(value) > SHOWN_ITEMS and change["field"] != "authors":
                short[f"{name}_count"] = len(value)
        before = before[:SHOWN_ITEMS] if "before_count" in short else before
        after = after[:SHOWN_ITEMS] if "after_count" in short else after
    return {
        "id": change["change_id"], "field": change["field"], "state": change["state"], "before": before, "after": after, **short,
        "reason": change["reason"], "actions": [name for name, (states, _) in ACTIONS.items()
                                              if change["state"] in states and not change["field"].startswith(NOTE)],
        "found": places(db, change, None if whole else SHOWN_ITEMS),
    }


def page(db: sqlite3.Connection, job_no: int, state: str | None, cursor: str | None, ordinal: int | None = None) -> dict[str, Any]:
    """The results of some documents, in their order, or of the one with this ordinal. The cursor belongs to one
    revision. The next of a document is a cursor too, for the rest of its results."""
    if state is not None and state not in STATES:
        raise AppError(f"state is one of {', '.join(STATES)}.")
    known, after, start = counts(db, job_no), 0, 0
    if cursor and (match := re.fullmatch(r"(\d{1,9}):(\d{1,9}):(\d{1,9}):([a-z_]*)", cursor)):
        # Inside a document. It holds as long as nothing of this document changes, also while the job goes on with others.
        if not known or match[4] != (state or "") or ordinal not in (None, int(match[2])):
            raise AppError("This is no page of these results.")
        ordinal, start = int(match[2]), int(match[3])
        if int(match[1]) != document_revision(db, job_no, ordinal):
            raise AppError("The results of this document changed since.")
    elif cursor:
        match = re.fullmatch(r"(\d{1,9}):(\d{1,9})", cursor)
        if not match or not known:
            raise AppError("This is no page of these results.")
        if int(match[1]) != known["revision"]:
            raise AppError("The results changed. Open them again.")
        after = int(match[2])
    if not known:
        return {"revision": 0, "counts": None, "documents": [], "has_more": False, "next_cursor": None}
    rows = db.execute(
        "SELECT r.ordinal, r.notes, s.asset_id, s.number, s.title, a.state = 'live' AS here FROM analysis_receipts r "
        "JOIN document_analysis_items i USING (job_no, ordinal) JOIN analysis_sources s ON s.job_no = i.job_no AND s.position = i.position "
        "LEFT JOIN assets a ON a.asset_id = s.asset_id WHERE r.job_no = ? AND r.ordinal > ? AND (? IS NULL OR r.ordinal = ?) AND (? IS NULL OR EXISTS "
        "(SELECT 1 FROM analysis_changes c WHERE c.job_no = r.job_no AND c.ordinal = r.ordinal AND c.state = ?)) "
        "ORDER BY r.ordinal LIMIT ?", (job_no, after, ordinal, ordinal, state, state, PAGE_DOCUMENTS + 1)).fetchall()
    documents = []
    for row in rows[:PAGE_DOCUMENTS]:
        changes = db.execute("SELECT * FROM analysis_changes WHERE job_no = ? AND ordinal = ? AND (? IS NULL OR state = ?)",
                             (job_no, row["ordinal"], state, state)).fetchall()
        changes.sort(key=lambda one: place_of(one["field"]))
        documents.append({
            "ordinal": row["ordinal"], "asset": f"{row['asset_id'][:8]}_v{row['number']}", "asset_id": row["asset_id"],
            "version": row["number"], "title": row["title"], "available": bool(row["here"]), "notes": json.loads(row["notes"]),
            "changes": [described(db, change, False) for change in changes[start:start + PAGE_ROWS]],
            "more": max(0, len(changes) - start - PAGE_ROWS),
            "next": f"{document_revision(db, job_no, row['ordinal'])}:{row['ordinal']}:{start + PAGE_ROWS}:{state or ''}"
                    if len(changes) > start + PAGE_ROWS else None})
    more = len(rows) > PAGE_DOCUMENTS
    return {"revision": known["revision"], "counts": known, "documents": documents, "has_more": more,
            "next_cursor": f"{known['revision']}:{documents[-1]['ordinal']}" if more else None}


def document_revision(db: sqlite3.Connection, job_no: int, ordinal: int) -> int:
    """The last revision that changed something of this document."""
    return db.execute(
        "SELECT max(coalesce((SELECT max(revision) FROM analysis_receipts WHERE job_no = ?1 AND ordinal = ?2), 0), coalesce((SELECT max(d.revision) "
        "FROM analysis_decisions d JOIN analysis_changes c USING (change_id) WHERE c.job_no = ?1 AND c.ordinal = ?2), 0))", (job_no, ordinal)).fetchone()[0]


def one(db: sqlite3.Connection, job_no: int, change_id: str) -> dict[str, Any]:
    row = db.execute("SELECT * FROM analysis_changes WHERE job_no = ? AND change_id = ?", (job_no, change_id)).fetchone()
    if not row:
        raise AppError("This job has no such result.")
    return {"revision": revision_now(db, job_no), **described(db, row, True)}


def result_texts(db: sqlite3.Connection, job_no: int, asset_id: str) -> list[tuple[str, str, str | None, list[sqlite3.Row]]]:
    """The labels and rows that a job found in a document and that were not left out, for a job that goes on with them: each
    as a line of text, what of that line the document itself prints, and its places. A label and why it was given are what a
    model says, and never what the document says. The values of a row are printed in it."""
    found = []
    changes = db.execute("SELECT * FROM analysis_changes WHERE job_no = ? AND asset_id = ? AND state = 'found'", (job_no, asset_id)).fetchall()
    for change in sorted(changes, key=lambda one: place_of(one["field"])):
        parts, printed, places = [], [], []
        for row in db.execute("SELECT finding_id, value FROM analysis_findings WHERE job_no = ? AND ordinal = ? AND field = ? ORDER BY position",
                              (job_no, change["ordinal"], change["field"])).fetchall():
            value = json.loads(row["value"])
            parts.append(f"{value['label']}: {value.get('why') or ''}".strip(" :") if "label" in value else f"{value['column']}: {value['printed']}")
            if "label" not in value and value.get("note") != OWN_WORDS:
                printed.append(parts[-1])
            places += db.execute("SELECT e.* FROM analysis_finding_evidence l JOIN analysis_evidence e USING (evidence_id) "
                                 "WHERE l.finding_id = ? ORDER BY l.position", (row["finding_id"],)).fetchall()
        if parts and places:
            found.append((change["change_id"], "; ".join(parts), "; ".join(printed) if len(printed) == len(parts) else None, places))
    return found


def open_evidence(box: Any, job_no: int, evidence_id: str) -> dict[str, Any]:
    """The place in the document with its surroundings, when a finding of this job points to it."""
    with box.assets.catalogue.reading() as db:
        cited = db.execute("SELECT 1 FROM analysis_finding_evidence l JOIN analysis_findings f USING (finding_id) "
                           "WHERE f.job_no = ? AND l.evidence_id = ?", (job_no, evidence_id)).fetchone()
    if not cited:
        raise AppError("This job has no such evidence.")
    return evidence.open_evidence(box, evidence_id)


# What the user decides

def open_decision(db: sqlite3.Connection, job_no: int, action: str, review: Any) -> tuple[str, dict[str, Any] | None, list[sqlite3.Row]]:
    """Checks a decision: the digest of what it asks, what came out of it when it was made before, and its results."""
    if not isinstance(review, dict) or set(review) - {"action_id", "revision", "changes"}:
        raise AppError("A decision has action_id, revision and changes.")
    action_id, seen, wanted = review.get("action_id"), review.get("revision"), review.get("changes")
    if not isinstance(action_id, str) or not FULL_ID.fullmatch(action_id):
        raise AppError("This decision has no ID from the app.")
    if not isinstance(wanted, list) or not 1 <= len(wanted) <= MOST_DECIDED or len(set(map(str, wanted))) != len(wanted):
        raise AppError(f"Choose 1 to {MOST_DECIDED} results.")
    asked = digest([job_no, action, seen, sorted(map(str, wanted))])
    if before := db.execute("SELECT asked, result FROM analysis_result_revisions WHERE action_id = ?", (action_id,)).fetchone():
        if before["asked"] != asked:
            raise AppError("This decision was already made about other results.")
        return asked, json.loads(before["result"]), []
    job = db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
    if not job or job["state"] in ("scanning", "waiting_for_start", "running"):
        raise AppError("Decide when the job has ended, or stop it first.")
    if type(seen) is not int or seen != revision_now(db, job_no):
        raise AppError("The results changed since you saw them. Look at them again.")
    rows = [db.execute("SELECT * FROM analysis_changes WHERE job_no = ? AND change_id = ?", (job_no, str(change))).fetchone()
            for change in wanted]
    if any(row is None or row["state"] not in ACTIONS[action][0] or row["field"].startswith(NOTE) for row in rows):
        raise AppError("One of these results can't be changed this way. Look at them again.")
    return asked, None, rows


def close_decision(db: sqlite3.Connection, job_no: int, revision: int, done: list[str], changed: list[dict[str, str]]) -> dict[str, Any]:
    result = {"revision": revision, "done": done, "changed": changed}
    db.execute("UPDATE analysis_result_revisions SET result = ? WHERE job_no = ? AND revision = ?",
               (json.dumps(result, ensure_ascii=False), job_no, revision))
    return result


def decide(catalogue: Any, job_no: int, action: str, review: Any) -> dict[str, Any]:
    """accept, reject, undo or reopen some changes: {"action_id", "revision", "changes": [ids]}. Returns the new
    revision, the changes that were done, and those that somebody changed meanwhile, which are left as they are.
    Descriptions of pictures and tables are in the files: document_edits.decide is for them."""
    outcome = ACTIONS[action][1]

    def write(db: sqlite3.Connection) -> dict[str, Any]:
        asked, earlier, rows = open_decision(db, job_no, action, review)
        if earlier is not None:
            return earlier
        action_id = review["action_id"]
        revision = next_revision(db, job_no, action, action_id, asked)
        done, changed = [], []
        for row in rows:
            if stays(row["field"]):  # Left out, or taken in again. No document changes.
                after = "found" if action == "reopen" else outcome
                db.execute("UPDATE analysis_changes SET state = ? WHERE change_id = ?", (after, row["change_id"]))
                db.execute("INSERT INTO analysis_decisions VALUES (?, ?, ?, ?, ?, NULL)", (job_no, revision, row["change_id"], row["state"], after))
                done.append(row["change_id"])
                continue
            # Why it waited is said while it waits, and with what was turned down.
            made, reason = None, row["reason"] if action == "reject" else None
            if action != "reject":
                live = db.execute("SELECT 1 FROM assets WHERE asset_id = ? AND state = 'live'", (row["asset_id"],)).fetchone()
                if not live:
                    changed.append({"id": row["change_id"], "reason": "The document is in the trash."})
                    continue
                value, latest = value_now(db, row["asset_id"], row["field"])
            if action in ("accept", "reopen"):
                before = None if row["before"] is None else json.loads(row["before"])
                if (value, latest) != (before, row["baseline"]):
                    # Show what is there now. Accept then needs another look.
                    db.execute("UPDATE analysis_changes SET before = ?, baseline = ? WHERE change_id = ?",
                               (None if value is None else json.dumps(value, ensure_ascii=False), latest, row["change_id"]))
                    if action == "accept":
                        changed.append({"id": row["change_id"], "reason": "The document was changed meanwhile. Look at it again."})
                        continue
                again = converted_again(db, row["asset_id"], row["number"]) if action == "accept" else None
                if again and again[1] not in (row["reason"] or ""):
                    # Say so next to the result first.
                    db.execute("UPDATE analysis_changes SET reason = ? WHERE change_id = ?",
                               (" ".join(filter(None, [row["reason"], again[1]])), row["change_id"]))
                    changed.append({"id": row["change_id"], "reason": "The document was converted again since. Look at it again."})
                    continue
            if action == "accept":
                changes = document_metadata.apply(db, row["asset_id"], {row["field"]: json.loads(row["after"])}, [], "user")
                made = changes[0]["change_no"] if changes else None
            elif action == "undo":
                if row["change_no"] is None or latest != row["change_no"]:
                    changed.append({"id": row["change_id"], "reason": "The field was changed again since, and stays as it is."})
                    continue
                old = db.execute("SELECT old FROM metadata_changes WHERE change_no = ?", (row["change_no"],)).fetchone()["old"]
                changes = document_metadata.apply(db, row["asset_id"], {} if old is None else {row["field"]: json.loads(old)},
                                                  [row["field"]] if old is None else [], "user")
                made = changes[0]["change_no"] if changes else None
            db.execute("UPDATE analysis_changes SET state = ?, change_no = coalesce(?, change_no), reason = ? WHERE change_id = ?",
                       (outcome, made, reason, row["change_id"]))
            db.execute("INSERT INTO analysis_decisions VALUES (?, ?, ?, ?, ?, ?)",
                       (job_no, revision, row["change_id"], row["state"], outcome, made))
            done.append(row["change_id"])
        return close_decision(db, job_no, revision, done, changed)

    return catalogue.write(write)
