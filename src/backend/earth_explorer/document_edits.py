"""New versions of documents with other descriptions of their pictures and tables, other classes of their pictures, or
other levels of their headings: made from the version that is there then, saved once, and traced to the conversion that they come from (plan of the analysis jobs, §8).

A version never changes, so an edit makes the next one. Two that come at the same time can't overwrite each other: a
description is only put where the one is that was seen before, in the version that is current at that moment, and what
somebody else changed stays. After a new conversion the pictures and tables can be others, so nothing is put in them.
Undo is an edit too: it gives back the earlier descriptions, and keeps everything else, also what another job wrote since. The same goes for classes and levels. Those
that are accepted must also make a tree, with the headings around them as they are.
"""

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from earth_explorer import analysis_results, analysis_steps, archive_editor, document_index
from earth_explorer.analysis_operations import digest
from earth_explorer.analysis_results import Found
from earth_explorer.archive_editor import CALLED, HEADING, KINDS, OF, Edit, same, said
from earth_explorer.contents import jumps
from earth_explorer.settings import AppError
from earth_explorer.store.database import now
from earth_explorer.store.sources import origin_number

# How often a version is made again because another one was saved while its file was written.
TRIES = 5
SAID_ALREADY = "The document says so already, by another change, so there is nothing to undo."
CONVERTED_AGAIN = "The document was converted again since, so this may be about something else."


@dataclass(kw_only=True)
class Edited:
    """What came out of some edits: the version that has them, and why others were not done."""
    asset_id: str
    # The new version. None when nothing changed: the document said so already, or nothing could be done.
    number: int | None = None
    done: list[Edit] = field(default_factory=list)
    # What the document said already, by another edit than this one.
    unchanged: list[Edit] = field(default_factory=list)
    refused: list[tuple[Edit, str, str | None]] = field(default_factory=list)


@dataclass
class Proposed:
    """What a job says about a picture, a table or a heading: its description, its class, or its level. value: None when it
    could not be said. reason: why, or what else there is to know."""
    kind: str
    number: int
    value: str | int | None
    found: Found | None = None
    reason: str | None = None


def origin_of(db: sqlite3.Connection, asset_id: str, number: int) -> int:
    return db.execute(f"SELECT {origin_number('v.asset_id', 'v.number')} FROM versions v WHERE v.asset_id = ? AND v.number = ?",
                      (asset_id, number)).fetchone()[0]


def written_by_others(db: sqlite3.Connection, asset_id: str, number: int, edit: Edit, job_no: int | None) -> bool:
    """Whether what is at the place of an edit in this version was last written by another job, or by no job."""
    row = db.execute(
        "SELECT e.job_no FROM document_edit_changes c JOIN document_edits e USING (asset_id, number) WHERE c.asset_id = ? AND c.kind = ? "
        "AND c.item_number = ? AND c.number <= ? AND e.origin_number = ? AND EXISTS (SELECT 1 FROM versions v "
        "WHERE v.asset_id = c.asset_id AND v.number = c.number AND v.state IN ('live', 'trash')) ORDER BY c.number DESC LIMIT 1",
        (asset_id, edit.kind, edit.number, number, origin_of(db, asset_id, number))).fetchone()
    return not row or row["job_no"] != job_no


def saved_before(assets: Any, asset_id: str, edits: list[Edit], job_item: str) -> Edited | None:
    """What this effect did before, such as when the app stopped right after it."""
    saved = assets.saved_by(job_item)
    if not saved:
        return None
    number = saved[1]["number"]
    with assets.catalogue.reading() as db:
        there = {(row["kind"], row["item_number"]) for row in db.execute(
            "SELECT kind, item_number FROM document_edit_changes WHERE asset_id = ? AND number = ?", (asset_id, number))}
    result = Edited(asset_id=asset_id, number=number)
    # The written version records only actual edits. Look at that same version to tell an already
    # matching value from a refusal, even when another version has since become current.
    index = None
    for each in edits:
        if (each.kind, each.number) in there:
            result.done.append(each)
            continue
        if index is None and saved[1].get("state") != "trash":
            index = document_index.build(assets.document_path(*saved))
        element = archive_editor.element_of(index, each.kind, each.number) if index else None
        value = said(element, each.kind) if element is not None else None
        if element is not None and same(value, each.after):
            result.unchanged.append(each)
        else:
            result.refused.append((each, "It was changed meanwhile.", value))
    return result


def publish(assets: Any, library: Any, asset_id: str, base: int, edits: list[Edit], made_by: str, job_no: int | None,
            job_item: str, tree: bool = True, own: bool = False, check: Callable[[sqlite3.Connection], None] | None = None) -> Edited:
    """Saves the edits, which were made for the version base, as at most one new version. Their numbers must differ.
    job_item: the ID of this effect, which happens once. tree: levels that leave out one are refused. own: only
    where this job wrote last what is there, as for Undo. check: called in the transaction that saves; when it raises, nothing
    is saved. The file is written without the lock of the store."""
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
            others = {(each.kind, each.number) for each in edits if own and written_by_others(db, asset_id, parent, each, job_no)}
        result = Edited(asset_id=asset_id)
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
                result.refused.append((each, f"The document has no {OF.get(each.kind, each.kind)} {each.number}.", None))
            elif same(there := said(element, each.kind), each.after):
                result.unchanged.append(each)
            elif why := archive_editor.fixed(element, each.kind):
                result.refused.append((each, why, there))
            elif not same(there, each.before) or (each.kind, each.number) in others:
                what = CALLED.get(each.kind, "description")
                result.refused.append((each, f"Somebody else changed this {what} meanwhile. It stays as it is.", there))
            else:
                todo.append(each)
        if tree:
            todo, alone = whole_tree(index, todo)
            result.refused += [(each, reason, None) for each, reason in alone]
        if not todo:
            return result
        changes = [(each.kind, each.number, *(None if value is None else str(value) for value in (each.before, each.after))) for each in todo]
        if number := write(assets, asset_id, parent, origin, row["title"], lambda target: archive_editor.edit(path, target, index, todo),
                           changes, made_by, job_no, job_item, check):
            result.number = number
            result.done += todo
            return result
    raise AppError("Other versions of this document were saved again and again. Nothing was changed. Try again.")


# The kind of a change of the annotations, in document_edit_changes. Its number is always 1.
ANNOTATIONS = "annotations"


def annotate(assets: Any, library: Any, asset_id: str, change: Callable[[Path, Any], tuple[dict[str, list[dict[str, Any]]], str | None, str] | None],
             made_by: str, effect: str) -> int | None:
    """Saves other annotations of the latest version (materials.py) as a new one. change gets its file and its index, and gives
    all rows, and what there was and is, in short. It is asked again when another version was saved meanwhile. None: nothing changed."""
    for _ in range(TRIES):
        if saved := assets.saved_by(effect):
            return saved[1]["number"]
        with assets.catalogue.reading() as db:
            row = db.execute(
                "SELECT a.current_number, v.title, v.folder, f.name, f.sha256 FROM assets a JOIN versions v ON v.asset_id = a.asset_id "
                "AND v.number = a.current_number JOIN files f ON f.asset_id = v.asset_id AND f.number = v.number AND f.role = 'document' "
                "WHERE a.asset_id = ? AND a.state = 'live'", (asset_id,)).fetchone()
            if not row:
                raise AppError("The document is in the trash.")
            origin = origin_of(db, asset_id, row["current_number"])
        path = assets.home / row["folder"] / row["name"]
        if document_index.file_digest(path) != row["sha256"]:
            raise AppError("The file of this document is not the one that was saved in the library.")
        found = change(path, library.index(path))
        if found is None:
            return None
        rows, before, after = found
        if number := write(assets, asset_id, row["current_number"], origin, row["title"], lambda target: archive_editor.annotate(path, target, rows),
                           [(ANNOTATIONS, 1, before, after)], made_by, None, effect):
            return number
    raise AppError("Other versions of this document were saved again and again. Nothing was changed. Try again.")


def whole_tree(index: Any, edits: list[Edit]) -> tuple[list[Edit], list[tuple[Edit, str]]]:
    """The edits without the levels that would put a heading two levels below the one before it, where it was not so
    before, and these with the reason. Such a level needs others that were not accepted with it."""
    if not any(each.kind == HEADING for each in edits):
        return edits, []
    headings, refused = index.headings(), []
    levels = [heading.level or 1 for heading in headings]
    before = jumps(levels)
    while True:
        new = list(levels)
        for each in edits:
            if each.kind == HEADING:
                new[each.number - 1] = each.after
        if not (wrong := jumps(new) - before):
            return edits, refused
        changed = {each.number - 1: each for each in edits if each.kind == HEADING}
        for place in wrong:
            # Either this heading would be too deep, or the one before it no longer deep enough.
            at = place if place in changed and new[place] > levels[place] or place - 1 not in changed else place - 1
            if at in changed and changed[at] in edits:
                deep, above = headings[place].text[:80], headings[place - 1].text[:80]
                edits = [each for each in edits if each is not changed[at]]
                refused.append((changed[at], f"“{deep}” would then be on level {new[place]}, right after “{above}” on level {new[place - 1]}. "
                                             "Accept the changes of the headings around it too."))


def write(assets: Any, asset_id: str, parent: int, origin: int, title: str, make: Callable[[Path], None], changes: list[tuple[str, int, str | None, str | None]],
          made_by: str, job_no: int | None, job_item: str, check: Callable[[sqlite3.Connection], None] | None = None) -> int | None:
    """Has make write the file, and saves it, if parent is still the current version then. changes: the kind, the number, and
    what was there before and after. Returns the new number, or None."""
    staged = assets.stage_document()

    def move_in(folder: Path) -> dict[str, Any]:
        for each in staged.iterdir():
            each.rename(folder / each.name)
        staged.rmdir()
        return {"title": title}

    def facts(db: sqlite3.Connection, key: dict[str, Any], _measured: dict[str, Any]) -> None:
        number = key["number"]
        if check:
            check(db)
        db.execute("INSERT INTO document_versions (asset_id, number, format, pages, texts, tables) "
                   "SELECT asset_id, ?, format, pages, texts, tables FROM document_versions WHERE asset_id = ? AND number = ?",
                   (number, asset_id, parent))
        db.execute("INSERT INTO document_edits VALUES (?, ?, ?, ?, ?, ?)", (asset_id, number, parent, origin, made_by, job_no))
        db.executemany("INSERT INTO document_edit_changes VALUES (?, ?, ?, ?, ?, ?)",
                       [(asset_id, number, *each) for each in changes])

    try:
        make(staged / "document.dclx")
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


# What a job found

def save(context: Any, proposed: list[Proposed], notes: dict[str, Any], nothing: tuple[str, str] | None = None, mode: str | None = None) -> None:
    """Saves what a job says about a document: at most one new version, and the results. Called in the guarded step of
    its item (Jobs.side_effect). Both have the ID of the item, so that a stop between them does nothing twice. nothing: the
    field and the reason of the only result when all is right already. mode: fill_missing, overwrite or review, when the
    option write says something else."""
    item, source, mode = context.item, context.source, mode or context.request["options"]["write"]
    with context.jobs.catalogue.reading() as db:
        if analysis_results.has_receipt(db, item.operation_id):
            return
    reasons = {(each.kind, each.number): each.reason for each in proposed}
    results: dict[tuple[str, int], tuple[str, str | None, str | int | None]] = {}
    edits, saved = [], None
    for each in proposed:
        before, key = said(archive_editor.element_of(context.index, each.kind, each.number), each.kind), (each.kind, each.number)
        if each.value is None:
            results[key] = "none_found", each.reason, before
        elif same(before, each.value):
            results[key] = "unchanged", None, before
        elif mode == "review" or before and mode != "overwrite":
            results[key] = "pending" if mode == "review" else "kept", each.reason if mode == "review" else f"It already had another {CALLED.get(each.kind, 'description')}.", before
        else:
            edits.append(Edit(each.kind, each.number, before, each.value))
    if edits:
        done = publish(context.assets, context.library, source["asset_id"], source["number"], edits, context.operation.name, item.job_no,
                       item.operation_id, check=lambda db: analysis_steps.check(db, item.job_no, item.ordinal))
        results |= {(each.kind, each.number): ("saved", reasons[each.kind, each.number], each.before) for each in done.done}
        results |= {(each.kind, each.number): ("unchanged", None, each.after) for each in done.unchanged}
        results |= {(each.kind, each.number): ("kept" if there else "unsavable", reason, there) for each, reason, there in done.refused}
        saved = done.number
        if saved:
            notes = {**notes, "saved_version": saved}

    def write_results(db: sqlite3.Connection) -> None:
        if analysis_results.has_receipt(db, item.operation_id):
            return
        if not saved:
            analysis_steps.check(db, item.job_no, item.ordinal)
        revision, stamp = analysis_results.next_revision(db, item.job_no, "document"), now()
        for each in proposed:
            name, (state, reason, before) = f"{each.kind}:{each.number}", results[each.kind, each.number]
            analysis_results.write_findings(db, context, name, [each.found] if each.found else [], stamp)
            db.execute("INSERT INTO analysis_changes VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, NULL)", (
                str(uuid4()), item.job_no, item.ordinal, source["asset_id"], source["number"], name,
                None if before is None else json.dumps(before, ensure_ascii=False),
                None if each.value is None else json.dumps(each.value, ensure_ascii=False),
                None if each.value is None else digest(each.value), state, reason))
        if not proposed and nothing:
            db.execute("INSERT INTO analysis_changes VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 'unchanged', ?, NULL)", (
                str(uuid4()), item.job_no, item.ordinal, source["asset_id"], source["number"], *nothing))
        analysis_results.write_receipt(db, item, revision, notes, stamp)

    context.jobs.catalogue.write(write_results)


def headings(assets: Any, library: Any, job_no: int, ordinal: int) -> dict[str, Any]:
    """Every heading of a document in the version that a job read, with its level then and the one that it has with the
    job's changes: those that are saved, or that wait for the user."""
    with assets.catalogue.reading() as db:
        row = db.execute(
            "SELECT v.folder, v.state, f.name, f.sha256 FROM document_analysis_items i JOIN analysis_sources s USING (job_no, position) "
            "JOIN versions v ON v.asset_id = s.asset_id AND v.number = s.number JOIN files f ON f.asset_id = v.asset_id "
            "AND f.number = v.number AND f.role = 'document' WHERE i.job_no = ? AND i.ordinal = ?", (job_no, ordinal)).fetchone()
        changes = {int(change["field"].partition(":")[2]): change for change in db.execute(
            "SELECT * FROM analysis_changes WHERE job_no = ? AND ordinal = ? AND field LIKE 'heading:%'", (job_no, ordinal)).fetchall()}
        revision = analysis_results.revision_now(db, job_no)
        allowed = {number: [name for name, (states, _) in analysis_results.ACTIONS.items() if change["state"] in states]
                   for number, change in changes.items()}
    if not row or row["state"] != "live":
        raise AppError("The version that this job read is in the trash.")
    path = assets.home / row["folder"] / row["name"]
    if document_index.file_digest(path) != row["sha256"]:
        raise AppError("The file of this document is not the one that was saved in the library.")
    found = library.contents(path)
    for each in found:
        if change := changes.get(each["heading"]):
            each["change"] = {"id": change["change_id"], "state": change["state"], "reason": change["reason"], "actions": allowed[each["heading"]],
                              "level": json.loads(change["after"])}
    return {"revision": revision, "headings": found}


# What the user decides

def in_files(db: sqlite3.Connection, job_no: int) -> bool:
    """Whether the results of a job are in the files of the documents, and not in the catalogue."""
    return db.execute(f"SELECT 1 FROM analysis_changes WHERE job_no = ? AND ({' OR '.join('field LIKE ?' for _ in KINDS)}) LIMIT 1",
                      (job_no, *(f"{kind}:%" for kind in KINDS))).fetchone() is not None


def decide(assets: Any, library: Any, job_no: int, action: str, review: Any) -> dict[str, Any]:
    """analysis_results.decide for descriptions, classes and levels. Accept and undo make one new version of each document. The lock lets
    one decision after the other in, as the new versions come before what is written about them."""
    with assets.lock:
        with assets.catalogue.reading() as db:
            _, earlier, rows = analysis_results.open_decision(db, job_no, action, review)
            if earlier is not None:
                return earlier
            live = {row["asset_id"] for row in rows if db.execute(
                "SELECT 1 FROM assets WHERE asset_id = ? AND state = 'live'", (row["asset_id"],)).fetchone()}
        refused: dict[str, tuple[str, str | None]] = {}
        already: set[str] = set()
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
                               str(uuid5(UUID(review["action_id"]), f"{asset_id}:{number}")), tree=action == "accept", own=action == "undo")
                if action == "accept":  # It was there without this job, so there is nothing to undo.
                    already |= {changes[each.kind, each.number]["change_id"] for each in done.unchanged}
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
                    # Next to the result, where it stays when the view is drawn again.
                    db.execute("UPDATE analysis_changes SET reason = ? WHERE change_id = ?", (reason, row["change_id"]))
                    if action == "accept" and there is not None:  # Show what is there now. Accept then needs another look.
                        db.execute("UPDATE analysis_changes SET before = ? WHERE change_id = ?",
                                   (json.dumps(there, ensure_ascii=False), row["change_id"]))
                    continue
                after = "unchanged" if row["change_id"] in already else analysis_results.ACTIONS[action][1]
                db.execute("UPDATE analysis_changes SET state = ?, reason = ? WHERE change_id = ?",
                           (after, row["reason"] if action == "reject" else SAID_ALREADY if after == "unchanged" else None, row["change_id"]))
                db.execute("INSERT INTO analysis_decisions VALUES (?, ?, ?, ?, ?, NULL)",
                           (job_no, revision, row["change_id"], row["state"], after))
                done.append(row["change_id"])
            return analysis_results.close_decision(db, job_no, revision, done, changed)

        return assets.catalogue.write(write_decision)
