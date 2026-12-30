"""New versions of documents with other descriptions of their pictures and tables: made from the version that is there
then, saved once, and traced to the conversion that they come from (plan of the analysis jobs, §8).

A version never changes, so an edit makes the next one. Two that come at the same time can't overwrite each other: a
description is only put where the one is that was seen before, in the version that is current at that moment, and what
somebody else changed stays. After a new conversion the pictures and tables can be others, so nothing is put in them.
Undo is an edit too: it gives back the earlier descriptions, and keeps everything else.
"""

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from earth_explorer import analysis_results, archive_editor, document_index
from earth_explorer.analysis_operations import digest
from earth_explorer.analysis_results import Found
from earth_explorer.archive_editor import Edit, same
from earth_explorer.settings import AppError
from earth_explorer.store.database import now
from earth_explorer.store.sources import origin_number

# How often a version is made again because another one was saved while its file was written.
TRIES = 5
CONVERTED_AGAIN = "The document was converted again since, so this may be about something else."


@dataclass
class Edited:
    """What came out of some edits: the version that has them, and why others were not done."""
    asset_id: str
    # The new version. None when nothing changed: the document said so already, or nothing could be done.
    number: int | None = None
    done: list[Edit] = field(default_factory=list)
    refused: list[tuple[Edit, str, str | None]] = field(default_factory=list)


@dataclass
class Described:
    """What a job says about a picture or a table. text: None when it could not be described, for this reason."""
    kind: str
    number: int
    text: str | None
    found: Found | None = None
    reason: str | None = None


def origin_of(db: sqlite3.Connection, asset_id: str, number: int) -> int:
    return db.execute(f"SELECT {origin_number('v.asset_id', 'v.number')} FROM versions v WHERE v.asset_id = ? AND v.number = ?",
                      (asset_id, number)).fetchone()[0]


def saved_before(assets: Any, asset_id: str, edits: list[Edit], job_item: str) -> Edited | None:
    """What this effect did before, such as when the app stopped right after it."""
    saved = assets.saved_by(job_item)
    if not saved:
        return None
    number = saved[1]["number"]
    with assets.catalogue.reading() as db:
        there = {(row["kind"], row["item_number"]) for row in db.execute(
            "SELECT kind, item_number FROM document_edit_changes WHERE asset_id = ? AND number = ?", (asset_id, number))}
    done = [each for each in edits if (each.kind, each.number) in there]
    return Edited(asset_id, number, done, [(each, "It was changed meanwhile.", None) for each in edits if each not in done])


def publish(assets: Any, library: Any, asset_id: str, base: int, edits: list[Edit], made_by: str, job_no: int | None,
            job_item: str) -> Edited:
    """Saves the edits, which were made for the version base, as at most one new version. Their numbers must differ.
    job_item: the ID of this effect, which happens once. The file is written without the lock of the store."""
    for _ in range(TRIES):
        if before := saved_before(assets, asset_id, edits, job_item):
            return before
        with assets.catalogue.reading() as db:
            row = db.execute(
                "SELECT a.current_number, v.title, v.folder, f.name, f.sha256 FROM assets a JOIN versions v ON v.asset_id = a.asset_id "
                "AND v.number = a.current_number JOIN files f ON f.asset_id = v.asset_id AND f.number = v.number AND f.role = 'document' "
                "WHERE a.asset_id = ? AND a.state = 'live'", (asset_id,)).fetchone()
            if not row:
                raise AppError("The document is in the trash.")
            parent = row["current_number"]
            origin = origin_of(db, asset_id, parent)
            other = origin != origin_of(db, asset_id, base)
        result = Edited(asset_id)
        if other:
            result.refused = [(each, CONVERTED_AGAIN, None) for each in edits]
            return result
        path = assets.home / row["folder"] / row["name"]
        if document_index.file_digest(path) != row["sha256"]:
            raise AppError("The file of this document is not the one that was saved in the library.")
        index, todo = library.index(path), []
        for each in edits:
            element = archive_editor.element_of(index, each.kind, each.number)
            if element is None:
                result.refused.append((each, f"The document has no {each.kind} {each.number}.", None))
            elif same(element.description, each.after):
                result.done.append(each)
            elif not same(element.description, each.before):
                result.refused.append((each, "Somebody else changed this description meanwhile. It stays as it is.", element.description))
            else:
                todo.append(each)
        if not todo:
            return result
        if number := write(assets, asset_id, parent, origin, path, index, row["title"], todo, made_by, job_no, job_item):
            result.number = number
            result.done += todo
            return result
    raise AppError("Other versions of this document were saved again and again. Nothing was changed. Try again.")


def write(assets: Any, asset_id: str, parent: int, origin: int, path: Path, index: Any, title: str, edits: list[Edit], made_by: str,
          job_no: int | None, job_item: str) -> int | None:
    """Writes the file and saves it, if parent is still the current version then. Returns the new number, or None."""
    staged = assets.stage_document()

    def move_in(folder: Path) -> dict[str, Any]:
        for each in staged.iterdir():
            each.rename(folder / each.name)
        staged.rmdir()
        return {"title": title}

    def facts(db: sqlite3.Connection, key: dict[str, Any], _measured: dict[str, Any]) -> None:
        number = key["number"]
        db.execute("INSERT INTO document_versions (asset_id, number, format, pages, texts, tables) "
                   "SELECT asset_id, ?, format, pages, texts, tables FROM document_versions WHERE asset_id = ? AND number = ?",
                   (number, asset_id, parent))
        db.execute("INSERT INTO document_edits VALUES (?, ?, ?, ?, ?, ?)", (asset_id, number, parent, origin, made_by, job_no))
        db.executemany("INSERT INTO document_edit_changes VALUES (?, ?, ?, ?, ?, ?)",
                       [(asset_id, number, each.kind, each.number, each.before, each.after) for each in edits])

    try:
        archive_editor.edit(path, staged / "document.dclx", index, edits)
        with assets.lock:
            with assets.catalogue.reading() as db:
                current = db.execute("SELECT current_number FROM assets WHERE asset_id = ? AND state = 'live'", (asset_id,)).fetchone()
            if not current or current[0] != parent or assets.saved_by(job_item):
                assets.discard_staged(staged, "again_")
                return None
            asset = assets.read(asset_id)
            _, version = assets.save({"id": asset_id}, "document", None, asset["origin"], asset["license"], move_in, facts, job_item)
            return version["number"]
    except BaseException:
        if staged.exists():
            assets.discard_staged(staged, "failed_")
        raise


# The descriptions of a job

def save_descriptions(context: Any, described: list[Described], notes: dict[str, Any]) -> None:
    """Saves what a job says about a document: at most one new version, and the results. Called in the guarded step of
    its item (Jobs.side_effect). Both have the ID of the item, so that a stop between them does nothing twice."""
    item, source, mode = context.item, context.source, context.request["options"]["write"]
    with context.jobs.catalogue.reading() as db:
        if analysis_results.has_receipt(db, item.operation_id):
            return
    results: dict[tuple[str, int], tuple[str, str | None, str | None]] = {}
    edits = []
    for each in described:
        before, key = archive_editor.element_of(context.index, each.kind, each.number).description, (each.kind, each.number)
        if each.text is None:
            results[key] = "none_found", each.reason, before
        elif same(before, each.text):
            results[key] = "unchanged", None, before
        elif mode == "review" or before and mode != "overwrite":
            results[key] = "pending" if mode == "review" else "kept", None if mode == "review" else "It already had another description.", before
        else:
            edits.append(Edit(each.kind, each.number, before, each.text))
    if edits:
        done = publish(context.assets, context.library, source["asset_id"], source["number"], edits, context.operation.name, item.job_no,
                       item.operation_id)
        results |= {(each.kind, each.number): ("saved", None, each.before) for each in done.done}
        results |= {(each.kind, each.number): ("kept" if there else "unsavable", reason, there) for each, reason, there in done.refused}
        if done.number:
            notes = {**notes, "saved_version": done.number}

    def write_results(db: sqlite3.Connection) -> None:
        if analysis_results.has_receipt(db, item.operation_id):
            return
        revision, stamp = analysis_results.next_revision(db, item.job_no, "document"), now()
        for each in described:
            name, (state, reason, before) = f"{each.kind}:{each.number}", results[each.kind, each.number]
            analysis_results.write_findings(db, context, name, [each.found] if each.found else [], stamp)
            db.execute("INSERT INTO analysis_changes VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, NULL)", (
                str(uuid4()), item.job_no, item.ordinal, source["asset_id"], source["number"], name,
                None if before is None else json.dumps(before, ensure_ascii=False),
                None if each.text is None else json.dumps(each.text, ensure_ascii=False),
                None if each.text is None else digest(each.text), state, reason))
        analysis_results.write_receipt(db, item, revision, notes, stamp)

    context.jobs.catalogue.write(write_results)


# What the user decides

def has_descriptions(db: sqlite3.Connection, job_no: int) -> bool:
    return db.execute("SELECT 1 FROM analysis_changes WHERE job_no = ? AND (field LIKE 'picture:%' OR field LIKE 'table:%') LIMIT 1",
                      (job_no,)).fetchone() is not None


def decide(assets: Any, library: Any, job_no: int, action: str, review: Any) -> dict[str, Any]:
    """analysis_results.decide for descriptions. Accept and undo make one new version of each document. The lock lets
    one decision after the other in, as the new versions come before what is written about them."""
    with assets.lock:
        with assets.catalogue.reading() as db:
            _, earlier, rows = analysis_results.open_decision(db, job_no, action, review)
            if earlier is not None:
                return earlier
            live = {row["asset_id"] for row in rows if db.execute(
                "SELECT 1 FROM assets WHERE asset_id = ? AND state = 'live'", (row["asset_id"],)).fetchone()}
        refused: dict[str, tuple[str, str | None]] = {}
        if action in ("accept", "undo"):
            documents: dict[tuple[str, int], dict[tuple[str, int], sqlite3.Row]] = {}
            for row in rows:
                kind, _, number = row["field"].partition(":")
                documents.setdefault((row["asset_id"], row["number"]), {})[kind, int(number)] = row
            for (asset_id, number), changes in documents.items():
                if asset_id not in live:
                    refused |= {row["change_id"]: ("The document is in the trash.", None) for row in changes.values()}
                    continue
                edits = []
                for key, row in changes.items():
                    before, after = (None if row[name] is None else json.loads(row[name]) for name in ("before", "after"))
                    edits.append(Edit(*key, before, after) if action == "accept" else Edit(*key, after, before))
                done = publish(assets, library, asset_id, number, edits, action, job_no,
                               str(uuid5(UUID(review["action_id"]), f"{asset_id}:{number}")))
                refused |= {changes[each.kind, each.number]["change_id"]: (reason, there) for each, reason, there in done.refused}

        def write_decision(db: sqlite3.Connection) -> dict[str, Any]:
            asked, before, again = analysis_results.open_decision(db, job_no, action, review)
            if before is not None:
                return before
            revision = analysis_results.next_revision(db, job_no, action, review["action_id"], asked)
            done, changed = [], []
            for row in again:
                if row["change_id"] in refused:
                    reason, there = refused[row["change_id"]]
                    changed.append({"id": row["change_id"], "reason": reason})
                    if action == "accept" and there is not None:  # Show what is there now. Accept then needs another look.
                        db.execute("UPDATE analysis_changes SET before = ? WHERE change_id = ?",
                                   (json.dumps(there, ensure_ascii=False), row["change_id"]))
                    continue
                after = analysis_results.ACTIONS[action][1]
                db.execute("UPDATE analysis_changes SET state = ?, reason = ? WHERE change_id = ?",
                           (after, row["reason"] if action == "reject" else None, row["change_id"]))
                db.execute("INSERT INTO analysis_decisions VALUES (?, ?, ?, ?, ?, NULL)",
                           (job_no, revision, row["change_id"], row["state"], after))
                done.append(row["change_id"])
            return analysis_results.close_decision(db, job_no, revision, done, changed)

        return assets.catalogue.write(write_decision)
