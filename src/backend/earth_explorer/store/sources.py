"""Where documents come from (plan of the library, §6.2): a source is a file path or an address, bound to one
document at a time. The same content from another source is the same document; a changed copy splits off.

decide() is used twice: by the scan, for the overview, and inside the store lock just before a version is saved,
because the library can change between the two.
"""

import sqlite3
from dataclasses import dataclass

from earth_explorer.store.database import now


@dataclass(frozen=True)
class Decision:
    """new: a new document. version: a new version of asset_id. split: a changed copy, as a new document.
    link: the same content as asset_id, which gets this source too. unchanged: nothing to do.
    trash: the source's document is in the trash."""

    expected: str
    asset_id: str | None = None
    title: str | None = None


def source_id(db: sqlite3.Connection, kind: str, locator: str, create: bool = False) -> int | None:
    row = db.execute("SELECT source_id FROM sources WHERE kind = ? AND locator = ?", (kind, locator)).fetchone()
    if row or not create:
        return row[0] if row else None
    return db.execute("INSERT INTO sources (kind, locator) VALUES (?, ?) RETURNING source_id", (kind, locator)).fetchone()[0]


def bound_to(db: sqlite3.Connection, kind: str, locator: str) -> str | None:
    """The document of a source. A web page that read_webpage saved has no binding: its address is its key."""
    row = db.execute("""
        SELECT b.asset_id FROM source_bindings b JOIN sources s ON s.source_id = b.source_id
        WHERE s.kind = ? AND s.locator = ? AND b.unbound IS NULL""", (kind, locator)).fetchone()
    if not row and kind == "web" and source_id(db, kind, locator) is None:
        row = db.execute("SELECT asset_id FROM assets WHERE kind = 'document' AND origin_key = ? "
                         "ORDER BY state = 'live' DESC, updated DESC LIMIT 1", (f"web:{locator}",)).fetchone()
    return row[0] if row else None


def bind(db: sqlite3.Connection, kind: str, locator: str, asset_id: str) -> None:
    """Binds the source to the document, and unbinds it from the one it had. Nothing changes if it is bound to it."""
    source = source_id(db, kind, locator, create=True)
    current = db.execute("SELECT asset_id FROM source_bindings WHERE source_id = ? AND unbound IS NULL",
                         (source,)).fetchone()
    if current and current[0] == asset_id:
        return
    stamp = now()
    if current:
        db.execute("UPDATE source_bindings SET unbound = ? WHERE source_id = ? AND unbound IS NULL", (stamp, source))
    db.execute("INSERT INTO source_bindings (source_id, asset_id, bound) VALUES (?, ?, ?)", (source, asset_id, stamp))


def sources_of(db: sqlite3.Connection, asset_id: str) -> list[tuple[str, str]]:
    """The sources that are bound to a document now: (kind, locator)."""
    return [tuple(row) for row in db.execute("""
        SELECT s.kind, s.locator FROM source_bindings b JOIN sources s ON s.source_id = b.source_id
        WHERE b.asset_id = ? AND b.unbound IS NULL ORDER BY s.locator""", (asset_id,))]


def origin_number(asset: str, number: str) -> str:
    """SQL: the converted version that a version of a document goes back to, which has its acquisition and conversion.
    That is the version itself, unless it was made by changing another one (document_edits.py). asset and number: SQL
    names of columns with their table, as a bare name would mean the inner one."""
    return f"coalesce((SELECT e.origin_number FROM document_edits e WHERE e.asset_id = {asset} AND e.number = {number}), {number})"


def current_digest(db: sqlite3.Connection, asset_id: str) -> str | None:
    """The SHA-256 of the original of the document's current version."""
    row = db.execute(f"""
        SELECT q.original_sha256 FROM assets a
        JOIN acquisitions q ON q.asset_id = a.asset_id AND q.number = {origin_number("a.asset_id", "a.current_number")}
        WHERE a.asset_id = ?""", (asset_id,)).fetchone()
    return row[0] if row else None


def with_digest(db: sqlite3.Connection, sha256: str) -> sqlite3.Row | None:
    """A document whose current version has this content: the one that changed last. A document that had it only in
    an older version is something else now, so the content becomes a new document (review L3)."""
    return db.execute(f"""
        SELECT a.asset_id, a.title FROM acquisitions q
        JOIN assets a ON a.asset_id = q.asset_id AND q.number = {origin_number("a.asset_id", "a.current_number")} AND a.kind = 'document'
          AND a.state = 'live' AND a.origin_type IN ('file', 'web')
        WHERE q.original_sha256 = ? ORDER BY a.updated DESC LIMIT 1""", (sha256,)).fetchone()


def decide(db: sqlite3.Connection, kind: str, locator: str, sha256: str, again: bool) -> Decision:
    """What saving this content from this source does. again: a new version, also when the content is known."""
    bound = bound_to(db, kind, locator)
    if bound:
        row = db.execute("SELECT title, state FROM assets WHERE asset_id = ?", (bound,)).fetchone()
        if row["state"] == "trash":
            return Decision("version" if again else "trash", bound, row["title"])
        if current_digest(db, bound) == sha256:
            return Decision("version" if again else "unchanged", bound, row["title"])
        # A changed copy splits off. An address is its document's identity: a change is always a new version.
        others = len(sources_of(db, bound)) - 1 if kind == "file" else 0
        return Decision("split" if others else "version", None if others else bound, row["title"])
    found = with_digest(db, sha256)
    if found:
        return Decision("version" if again else "link", found["asset_id"], found["title"])
    return Decision("new")
