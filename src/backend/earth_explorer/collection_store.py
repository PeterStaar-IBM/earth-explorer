"""Collections (plan of the library, §7): named, flat groups of documents and tables, each with a description.

The description is a document of its own (origin type 'collection'): the name as its title, a short description,
and the topics as a list. Each change is a new version of it, so its history is kept. It is written with
docling-core in the backend, without the worker, and it shows only with its collection. A collection is in the
trash when its description document is (assets.follow_description).
"""

import html
import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

from earth_explorer.assets import AssetStore, assemble, insert, with_references
from earth_explorer.settings import AppError
from earth_explorer.store import pages
from earth_explorer.store.database import now

MAX_NAME = 100
MAX_DESCRIPTION = 2000
MAX_TOPICS = 20
MAX_TOPIC = 100
MAX_IDS = 500
SHORT_ID = re.compile(r"[0-9a-f]{8}")
FULL_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def checked_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise AppError("Give the collection a name.")
    name = " ".join(name.split())
    if len(name) > MAX_NAME:
        raise AppError(f"The name of a collection has at most {MAX_NAME} characters.")
    # A name that looks like an ID would hide a collection, or be hidden by one (plan of the chat's screen context,
    # §11 R2). Older collections with such a name stay: they can be opened by their ID and renamed.
    if SHORT_ID.fullmatch(name.lower()) or FULL_ID.fullmatch(name.lower()):
        raise AppError("A collection can't be named like an ID, such as 594f977b. Choose a name with words.")
    return name


def checked_description(description: Any) -> str:
    if description is None:
        return ""
    if not isinstance(description, str) or len(description.strip()) > MAX_DESCRIPTION:
        raise AppError(f"A description has at most {MAX_DESCRIPTION} characters.")
    return description.strip()


def checked_topics(topics: Any) -> list[str]:
    if topics is None:
        return []
    if isinstance(topics, str):
        topics = topics.split(",")
    if not isinstance(topics, list) or not all(isinstance(topic, str) for topic in topics):
        raise AppError("Topics are a list of words, such as basins, Xinjiang.")
    found: list[str] = []
    for topic in topics:
        topic = " ".join(topic.split())
        if topic and topic.casefold() not in {known.casefold() for known in found}:
            if len(topic) > MAX_TOPIC:
                raise AppError(f"A topic has at most {MAX_TOPIC} characters.")
            found.append(topic)
    if len(found) > MAX_TOPICS:
        raise AppError(f"A collection has at most {MAX_TOPICS} topics.")
    return found


def write_description(target: Path, name: str, description: str, topics: list[str]) -> dict[str, Any]:
    """The description document: a title, a paragraph and a list of topics."""
    from docling_core.types.doc import DocItemLabel, DoclingDocument

    document = DoclingDocument(name=name[:100])
    document.add_title(text=name)
    texts = 1
    if description:
        document.add_text(label=DocItemLabel.TEXT, text=description)
        texts += 1
    if topics:
        document.add_heading(text="Topics", level=1)
        group = document.add_list_group(name="Topics")
        for topic in topics:
            document.add_list_item(text=topic, parent=group)
        texts += 1 + len(topics)
    document.save_as_doclang_archive(target)
    return {"title": name, "texts": texts, "tables": 0}


class CollectionStore:
    def __init__(self, assets: AssetStore) -> None:
        self.assets = assets
        self.catalogue = assets.catalogue
        # Making a collection by name (such as from two items of a job) happens once.
        self.lock = threading.Lock()

    # Finding

    def row(self, db: sqlite3.Connection, wanted: Any) -> sqlite3.Row:
        """A live collection by its name (case not counted), its id, or the first 8 characters of its id.

        A whole UUID is always an id, looked up exactly: never a name that looks like one, and never the collection
        named like a deleted one (plan of the chat's screen context, §9.1). The app sends whole ids.
        """
        if not isinstance(wanted, str) or not wanted.strip():
            raise AppError("Give the name of a collection.")
        text = " ".join(wanted.split())
        if FULL_ID.fullmatch(text.lower()):
            found = db.execute("SELECT * FROM collections WHERE state = 'live' AND collection_id = ?",
                               (text.lower(),)).fetchone()
            if not found:
                raise AppError("There is no collection with this ID. /collections lists them.")
            return found
        found = db.execute("SELECT * FROM collections WHERE state = 'live' AND name_key = ?", (text.casefold(),)).fetchone()
        if not found and "&" in text:
            # Some models write & as &amp;.
            text = html.unescape(text)
            found = db.execute("SELECT * FROM collections WHERE state = 'live' AND name_key = ?",
                               (text.casefold(),)).fetchone()
        if not found and SHORT_ID.fullmatch(text.lower()):
            found = db.execute("SELECT * FROM collections WHERE state = 'live' AND substr(collection_id, 1, 8) = ?",
                               (text.lower(),)).fetchone()
        if not found:
            raise AppError(f"There is no collection called “{text}”. /collections lists them.")
        return found

    def described(self, db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        counts = dict(db.execute("""
            SELECT a.kind, count(*) FROM collection_members m JOIN assets a ON a.asset_id = m.asset_id
            WHERE m.collection_id = ? AND a.state = 'live' GROUP BY a.kind""", (row["collection_id"],)).fetchall())
        in_trash = db.execute("""
            SELECT count(*) FROM collection_members m JOIN assets a ON a.asset_id = m.asset_id
            WHERE m.collection_id = ? AND a.state = 'trash'""", (row["collection_id"],)).fetchone()[0]
        number = db.execute("SELECT current_number FROM assets WHERE asset_id = ?",
                            (row["description_asset"],)).fetchone()[0]
        return {
            "id": row["collection_id"], "name": row["name"], "description": row["description"],
            "topics": [topic for (topic,) in db.execute(
                "SELECT topic FROM collection_topics WHERE collection_id = ? ORDER BY ordinal", (row["collection_id"],))],
            "created": row["created"], "updated": row["updated"], "state": row["state"],
            "documents": counts.get("document", 0), "tables": counts.get("table", 0), "in_trash": in_trash,
            "description_document": f"{row['description_asset'][:8]}_v{number}" if number else None,
            "description_version": number,
        }

    def read(self, wanted: Any) -> dict[str, Any]:
        with self.catalogue.reading() as db:
            return self.described(db, self.row(db, wanted))

    def live(self, collection_id: Any) -> dict[str, Any] | None:
        """A live collection by its full ID only, never by a name that looks like one (plan of the chat's screen
        context, §9.1). None when there is no such live collection."""
        if not isinstance(collection_id, str) or not FULL_ID.fullmatch(collection_id):
            return None
        with self.catalogue.reading() as db:
            found = db.execute("SELECT * FROM collections WHERE state = 'live' AND collection_id = ?",
                               (collection_id,)).fetchone()
            return self.described(db, found) if found else None

    def list_page(self, cursor: Any = None, limit: Any = None, topic: Any = None) -> dict[str, Any]:
        """Collections by name, a page at a time; with topic, only those with that topic."""
        if topic is not None and (not isinstance(topic, str) or not topic.strip()):
            raise AppError("Give a topic, such as basins.")
        size, key = pages.page_size(limit), ("name_key", "collection_id")
        name = f"collections:{topic.strip().casefold() if topic else ''}"
        after = pages.decode(cursor, name, key)
        conditions, values = ["state = 'live'"], []
        if topic:
            conditions.append("collection_id IN (SELECT collection_id FROM collection_topics WHERE lower(topic) = lower(?))")
            values.append(topic.strip())
        if after:
            conditions.append("(name_key, collection_id) > (?, ?)")
            values += after["last"]
        with self.catalogue.reading() as db:
            revision = pages.revision_of(db, "collections")
            rows = db.execute(f"SELECT * FROM collections WHERE {' AND '.join(conditions)} "
                              "ORDER BY name_key, collection_id LIMIT ?", (*values, size + 1)).fetchall()
            found = {"collections": [self.described(db, row) for row in rows[:size]],
                     **pages.page(rows, size, name, key, revision, after)}
            if not after:
                found["total"] = db.execute("SELECT count(*) FROM collections WHERE state = 'live'").fetchone()[0]
            return found

    def members_page(self, wanted: Any, cursor: Any = None, limit: Any = None, kind: Any = None) -> dict[str, Any]:
        """The members of a collection, latest added first, documents and tables together. A member in the trash
        stays, shown as in the trash."""
        if kind not in (None, "structured", "unstructured"):
            raise AppError("kind is structured (tables) or unstructured (documents).")
        size, key = pages.page_size(limit), ("added", "asset_id")
        with self.catalogue.reading() as db:
            collection = self.row(db, wanted)
            name = f"collection_members:{collection['collection_id']}:{kind or ''}"
            after = pages.decode(cursor, name, key)
            conditions, values = ["m.collection_id = ?"], [collection["collection_id"]]
            if kind:
                conditions.append("a.kind = ?")
                values.append("table" if kind == "structured" else "document")
            if after:
                conditions.append("(m.added, m.asset_id) < (?, ?)")
                values += after["last"]
            rows = db.execute(f"""
                SELECT m.asset_id, m.path, m.added, m.added_by_job, a.title, a.kind, a.state FROM collection_members m
                JOIN assets a ON a.asset_id = m.asset_id WHERE {' AND '.join(conditions)}
                ORDER BY m.added DESC, m.asset_id DESC LIMIT ?""", (*values, size + 1)).fetchall()
            shown = rows[:size]
            live = {asset["id"]: with_references(asset) for asset in assemble(db, db.execute(
                "SELECT * FROM assets WHERE asset_id IN (SELECT value FROM json_each(?))",
                (json.dumps([row["asset_id"] for row in shown]),)).fetchall())}
            members = []
            for row in shown:
                member = {"path": row["path"], "added": row["added"], "added_by_job": row["added_by_job"]}
                asset = live.get(row["asset_id"])
                members.append({**member, "asset": asset} if asset else {**member, "asset": {
                    "id": row["asset_id"], "title": row["title"], "state": "trash",
                    "kind": "structured" if row["kind"] == "table" else "unstructured", "versions": [],
                }})
            revision = pages.revision_of(db, "collections")
            return {"collection": self.described(db, collection), "members": members,
                    **pages.page(rows, size, name, key, revision, after)}

    def asset_ids(self, db: sqlite3.Connection, ids: Any) -> list[str]:
        """The assets that ids mean: full ids, their first 8 characters, or references such as 08ea0d35_v1."""
        if isinstance(ids, str):
            ids = [ids]
        if not isinstance(ids, list) or not ids or len(ids) > MAX_IDS or not all(isinstance(item, str) for item in ids):
            raise AppError(f"Give 1 to {MAX_IDS} documents or tables, such as 08ea0d35.")
        found = []
        for wanted in ids:
            base = re.sub(r"_v\d+$", "", wanted.strip().lower())
            if SHORT_ID.fullmatch(base):
                row = db.execute("SELECT asset_id, origin_type FROM assets WHERE substr(asset_id, 1, 8) = ?",
                                 (base,)).fetchone()
            elif FULL_ID.fullmatch(base):
                row = db.execute("SELECT asset_id, origin_type FROM assets WHERE asset_id = ?", (base,)).fetchone()
            else:
                row = None
            if not row:
                raise AppError(f"There is no document or table {wanted}.")
            if row["origin_type"] == "collection":
                raise AppError(f"{wanted} is the description of a collection, which can't be in a collection.")
            if row["asset_id"] not in found:
                found.append(row["asset_id"])
        return found

    # Changing

    def save_description(self, collection_id: str, existing: str | None, name: str, description: str,
                         topics: list[str], change: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        """A new version of the description document. change(db, asset_id) updates the collection in the same
        transaction, and may refuse."""
        def facts(db: sqlite3.Connection, key: dict[str, Any], measured: dict[str, Any]) -> None:
            insert(db, "document_versions", {**key, "format": "dclx", "pages": None, "texts": measured["texts"],
                                             "tables": 0})
            change(db, key["asset_id"])

        with self.assets.lock:
            return self.assets.save(
                {"id": existing} if existing else None, "document", name,
                {"type": "collection", "key": f"collection:{collection_id}"}, "",
                lambda folder: write_description(folder / "document.dclx", name, description, topics), facts,
            )

    def new(self, name: str, description: str, topics: list[str]) -> str:
        """Makes a collection and its description document. Call it with self.lock."""
        collection_id = str(uuid4())

        def change(db: sqlite3.Connection, asset_id: str) -> None:
            if db.execute("SELECT 1 FROM collections WHERE name_key = ? AND state = 'live'", (name.casefold(),)).fetchone():
                raise AppError(f"There is already a collection called “{name}”.")
            stamp = now()
            db.execute("INSERT INTO collections VALUES (?, ?, ?, ?, ?, ?, ?, 'live')",
                       (collection_id, name, name.casefold(), asset_id, description, stamp, stamp))
            self.write_topics(db, collection_id, topics)
            pages.raise_revision(db, "collections")

        self.save_description(collection_id, None, name, description, topics, change)
        return collection_id

    def create(self, name: Any, description: Any = None, topics: Any = None) -> dict[str, Any]:
        name, description, topics = checked_name(name), checked_description(description), checked_topics(topics)
        with self.lock:
            collection_id = self.new(name, description, topics)
        return self.read(collection_id)

    def write_topics(self, db: sqlite3.Connection, collection_id: str, topics: list[str]) -> None:
        db.execute("DELETE FROM collection_topics WHERE collection_id = ?", (collection_id,))
        db.executemany("INSERT INTO collection_topics VALUES (?, ?, ?)",
                       [(collection_id, ordinal, topic) for ordinal, topic in enumerate(topics, 1)])

    def describe(self, wanted: Any, description: Any = None, topics: Any = None, name: Any = None) -> dict[str, Any]:
        """Changes the description, the topics or the name: a new version of the description document. What is
        not given stays."""
        with self.catalogue.reading() as db:
            row = self.row(db, wanted)
            collection = self.described(db, row)
        # The name as it is (the edit form sends it back) is kept as it is, also an older one that looks like an ID.
        unchanged = name is None or (isinstance(name, str) and " ".join(name.split()) == row["name"])
        new_name = row["name"] if unchanged else checked_name(name)
        new_description = checked_description(description) if description is not None else row["description"]
        new_topics = checked_topics(topics) if topics is not None else collection["topics"]
        if (new_name, new_description, new_topics) == (row["name"], row["description"], collection["topics"]):
            return collection

        def change(db: sqlite3.Connection, asset_id: str) -> None:
            if new_name.casefold() != row["name_key"] and db.execute(
                    "SELECT 1 FROM collections WHERE name_key = ? AND state = 'live'", (new_name.casefold(),)).fetchone():
                raise AppError(f"There is already a collection called “{new_name}”.")
            db.execute("UPDATE collections SET name = ?, name_key = ?, description = ?, updated = ? "
                       "WHERE collection_id = ?",
                       (new_name, new_name.casefold(), new_description, now(), row["collection_id"]))
            self.write_topics(db, row["collection_id"], new_topics)
            pages.raise_revision(db, "collections")

        with self.lock:
            self.save_description(row["collection_id"], row["description_asset"], new_name, new_description, new_topics,
                                  change)
        return self.read(row["collection_id"])

    def rename(self, wanted: Any, name: Any) -> dict[str, Any]:
        return self.describe(wanted, name=name)

    def delete(self, wanted: Any) -> dict[str, Any]:
        """Moves the collection and its description document to the trash. Its members stay in the library."""
        with self.catalogue.reading() as db:
            row = self.row(db, wanted)
            collection = self.described(db, row)
            numbers = [number for (number,) in db.execute(
                "SELECT number FROM versions WHERE asset_id = ? AND state = 'live' ORDER BY number",
                (row["description_asset"],))]
        for number in numbers:
            self.assets.move_to_trash(row["description_asset"], number)
        return collection

    def add(self, wanted: Any, ids: Any, path: str | None = None, job: int | None = None,
            create: bool = False) -> dict[str, Any]:
        """Puts documents or tables in a collection. With create, a collection of that name is made if needed."""
        with self.lock:
            if create:
                with self.catalogue.reading() as db:
                    exists = db.execute("SELECT 1 FROM collections WHERE name_key = ? AND state = 'live'",
                                        (checked_name(wanted).casefold(),)).fetchone()
                if not exists:
                    self.new(checked_name(wanted), "", [])

            def change(db: sqlite3.Connection) -> tuple[str, int]:
                collection = self.row(db, wanted)
                added = 0
                for asset_id in self.asset_ids(db, ids):
                    added += db.execute(
                        "INSERT INTO collection_members VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
                        "path = coalesce(excluded.path, path)",
                        (collection["collection_id"], asset_id, path, now(), job)).rowcount
                db.execute("UPDATE collections SET updated = ? WHERE collection_id = ?",
                           (now(), collection["collection_id"]))
                pages.raise_revision(db, "collections")
                pages.raise_revision(db, "assets")
                return collection["collection_id"], added

            collection_id, _ = self.catalogue.write(change)
        return self.read(collection_id)

    def remove(self, wanted: Any, ids: Any) -> dict[str, Any]:
        """Takes documents or tables out of a collection. Nothing is deleted."""
        def change(db: sqlite3.Connection) -> str:
            collection = self.row(db, wanted)
            for asset_id in self.asset_ids(db, ids):
                db.execute("DELETE FROM collection_members WHERE collection_id = ? AND asset_id = ?",
                           (collection["collection_id"], asset_id))
            db.execute("UPDATE collections SET updated = ? WHERE collection_id = ?", (now(), collection["collection_id"]))
            pages.raise_revision(db, "collections")
            pages.raise_revision(db, "assets")
            return collection["collection_id"]

        return self.read(self.catalogue.write(change))
