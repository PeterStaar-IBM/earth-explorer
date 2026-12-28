"""What is said about a document, besides its content: its title and the metadata of a reference, such as its
authors, year, journal and DOI: what a BibTeX entry needs.

A model (or later the user) can set and remove them. The content never changes here: the versions, their files and
the title that the converter read stay as they are, and a new version keeps the title and the metadata. Every change
is in metadata_changes, with the value before and after, so that it can be looked up and undone.
"""

import json
import re
import sqlite3
from typing import Any

from earth_explorer.store import pages
from earth_explorer.settings import AppError
from earth_explorer.store.database import Catalogue, now

# The fields: the ones that a BibTeX entry needs. A text, a year, a list of texts, or one of a few choices (the entry
# type). Each with a short description for the model.
TEXT, YEAR, LIST, CHOICE = "text", "year", "list", "choice"
ENTRY_TYPES = ("article", "book", "inbook", "incollection", "inproceedings", "proceedings", "phdthesis",
               "mastersthesis", "techreport", "manual", "unpublished", "misc")
FIELDS: dict[str, tuple[str, str]] = {
    "title": (TEXT, "The title, such as 'Lekhwair Field, Mender-Lekhwair Arch, Oman'"),
    "entry_type": (CHOICE, "The kind of document, as a BibTeX entry type: " + ", ".join(ENTRY_TYPES)),
    "subtitle": (TEXT, "A subtitle"),
    "authors": (LIST, "The authors, such as ['A. Smith', 'B. Jones']"),
    "affiliations": (LIST, "The institutions of the authors, such as ['Sultan Qaboos University, Muscat, Oman']"),
    "editors": (LIST, "The editors, of a book or proceedings"),
    "year": (YEAR, "The year of publication, such as 2006"),
    "month": (TEXT, "The month of publication, such as March"),
    "journal": (TEXT, "The journal of an article, such as 'GeoArabia'"),
    "booktitle": (TEXT, "The title of the book or proceedings that a chapter or paper is in"),
    "publisher": (TEXT, "The publisher, such as 'Gulf PetroLink'"),
    "address": (TEXT, "Where it was published, such as Bahrain"),
    "volume": (TEXT, "The volume, such as 11"),
    "number": (TEXT, "The issue or report number, such as 2"),
    "pages": (TEXT, "The pages, such as 45-78"),
    "edition": (TEXT, "The edition of a book, such as Second"),
    "series": (TEXT, "The series, such as 'AAPG Memoir'"),
    "institution": (TEXT, "The institution of a report, such as 'British Geological Survey'"),
    "school": (TEXT, "The university of a thesis"),
    "organization": (TEXT, "The organization of a conference or manual"),
    "doi": (TEXT, "The DOI, such as 10.2113/geoarabia0101001"),
    "url": (TEXT, "The web address of the document"),
    "isbn": (TEXT, "The ISBN of a book"),
    "issn": (TEXT, "The ISSN of a journal or series"),
    "summary": (TEXT, "The abstract, or a short summary of what the document is about"),
    "keywords": (LIST, "Keywords, such as ['fractured carbonate', 'Kharaib Formation']"),
    "language": (TEXT, "The language, such as English"),
    "note": (TEXT, "Anything else a reference needs, such as 'In Arabic'"),
    "references": (LIST, "The works that the document cites, from its list of references, each as it is written "
                         "there, such as 'Smith, A., 2001. Carbonate reservoirs of Oman. GeoArabia 6, 45-78.'"),
}
LONGEST = {"title": 300, "subtitle": 300, "booktitle": 300, "url": 1000, "summary": 2000, "note": 500}
LONGEST_TEXT = 200
MOST_ITEMS = 50
# A list of references is longer, and so is each item.
LIST_LIMITS = {"references": (1000, 1000), "affiliations": (50, 300)}
MOST_DOCUMENTS = 50
SHORT_ID = re.compile(r"[0-9a-f]{8}")
FULL_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def checked(field: Any, value: Any) -> Any:
    """The value as it is stored, or an error that says what is wrong."""
    if field not in FIELDS:
        raise AppError(f"{field} is not a field. The fields are {', '.join(FIELDS)}.")
    kind, _ = FIELDS[field]
    if kind == CHOICE:
        choice = value.strip().lower() if isinstance(value, str) else value
        if choice not in ENTRY_TYPES:
            raise AppError(f"{field} is one of {', '.join(ENTRY_TYPES)}.")
        return choice
    if kind == YEAR:
        year = int(value) if isinstance(value, str) and value.strip().isdigit() else value
        if type(year) is not int or not 1000 <= year <= 2100:
            raise AppError("year is a year, such as 2006.")
        return year
    if kind == LIST:
        items = [value] if isinstance(value, str) else value
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise AppError(f"{field} is a list of texts.")
        items = list(dict.fromkeys(" ".join(item.split()) for item in items if item.strip()))
        most, longest = LIST_LIMITS.get(field, (MOST_ITEMS, LONGEST_TEXT))
        if not items or len(items) > most or any(len(item) > longest for item in items):
            raise AppError(f"{field} has 1 to {most} items of at most {longest} characters.")
        return items
    if not isinstance(value, str) or not value.strip():
        raise AppError(f"{field} is a text.")
    text = " ".join(value.split()) if field != "summary" else value.strip()
    if len(text) > LONGEST.get(field, LONGEST_TEXT):
        raise AppError(f"{field} has at most {LONGEST.get(field, LONGEST_TEXT)} characters.")
    return text


def document_id(db: sqlite3.Connection, wanted: Any) -> str:
    """A live document by its whole UUID, its first 8 characters, or a reference such as fb2ffbbf_v1."""
    text = re.sub(r"_v\d+$", "", wanted.strip().lower()) if isinstance(wanted, str) else ""
    if FULL_ID.fullmatch(text):
        rows = db.execute("SELECT asset_id, kind, state, origin_type FROM assets WHERE asset_id = ?", (text,)).fetchall()
    elif SHORT_ID.fullmatch(text):
        rows = db.execute("SELECT asset_id, kind, state, origin_type FROM assets WHERE substr(asset_id, 1, 8) = ?",
                          (text,)).fetchall()
    else:
        raise AppError("Give a document by its document_id, such as fb2ffbbf_v1, or its UUID.")
    rows = [row for row in rows if row["state"] == "live"]
    if not rows:
        raise AppError(f"There is no document {wanted} in the library.")
    if rows[0]["kind"] != "document":
        raise AppError(f"{wanted} is a table, not a document.")
    if rows[0]["origin_type"] == "collection":
        raise AppError(f"{wanted} is the description of a collection: change it with the collection.")
    return rows[0]["asset_id"]


def read(db: sqlite3.Connection, asset_ids: list[str]) -> dict[str, dict[str, Any]]:
    """The metadata of these documents, by asset, with the fields in the order of FIELDS, the title first."""
    found: dict[str, dict[str, Any]] = {}
    for row in db.execute("SELECT asset_id, field, value FROM document_metadata WHERE asset_id IN "
                          "(SELECT value FROM json_each(?))", (json.dumps(asset_ids),)):
        found.setdefault(row["asset_id"], {})[row["field"]] = json.loads(row["value"])
    return {asset_id: {field: values[field] for field in FIELDS if field in values} for asset_id, values in found.items()}


def converted_title(db: sqlite3.Connection, asset_id: str) -> str | None:
    """The title that the converter read from the current version."""
    row = db.execute("SELECT v.title FROM versions v JOIN assets a ON a.asset_id = v.asset_id "
                     "AND v.number = a.current_number WHERE a.asset_id = ?", (asset_id,)).fetchone()
    return row["title"] if row else None


def change(catalogue: Catalogue, wanted: Any, values: Any = None, remove: Any = None,
           set_by: str = "model") -> dict[str, Any]:
    """Sets fields (values) and removes fields (remove) of one document. Returns its id, its title and the changes,
    each with the value before and after. Removing the title gives back the one that the converter read."""
    values = values if values is not None else {}
    remove = remove if remove is not None else []
    if not isinstance(values, dict) or not isinstance(remove, list) or not all(isinstance(item, str) for item in remove):
        raise AppError("set is an object of fields and values; remove is a list of fields.")
    if not values and not remove:
        raise AppError("Give the fields to set or to remove.")
    both = set(values) & set(remove)
    if both:
        raise AppError(f"{', '.join(sorted(both))} is both set and removed.")
    for field in remove:
        checked(field, {YEAR: 2000, CHOICE: "misc"}.get(FIELDS.get(field, (TEXT,))[0], "x"))
    new = {field: checked(field, value) for field, value in values.items()}

    def write(db: sqlite3.Connection) -> dict[str, Any]:
        asset_id = document_id(db, wanted)
        before = read(db, [asset_id]).get(asset_id, {})
        changes = []
        time = now()
        for field, value in [*new.items(), *((field, None) for field in remove)]:
            old = before.get(field)
            if old == value:
                continue
            if value is None:
                db.execute("DELETE FROM document_metadata WHERE asset_id = ? AND field = ?", (asset_id, field))
            else:
                db.execute("INSERT INTO document_metadata VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
                           "value = excluded.value, set_by = excluded.set_by, updated = excluded.updated",
                           (asset_id, field, json.dumps(value, ensure_ascii=False), set_by, time))
            db.execute("INSERT INTO metadata_changes (asset_id, field, old, new, set_by, time) VALUES (?, ?, ?, ?, ?, ?)",
                       (asset_id, field, None if old is None else json.dumps(old, ensure_ascii=False),
                        None if value is None else json.dumps(value, ensure_ascii=False), set_by, time))
            changes.append({"field": field, "old": old, "new": value})
        if any(item["field"] == "title" for item in changes):
            # assets.title is what lists show and search: the given title, or else the one the converter read.
            given = new.get("title")
            db.execute("UPDATE assets SET title = coalesce(?, ?, title) WHERE asset_id = ?",
                       (given, converted_title(db, asset_id), asset_id))
        if changes:
            pages.raise_revision(db, "assets")
        title = db.execute("SELECT title FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()["title"]
        return {"id": asset_id, "title": title, "changes": changes}

    return catalogue.write(write)


def history(catalogue: Catalogue, wanted: Any, limit: int = 50) -> list[dict[str, Any]]:
    """The latest changes of a document, the latest first."""
    with catalogue.reading() as db:
        asset_id = document_id(db, wanted)
        rows = db.execute("SELECT * FROM metadata_changes WHERE asset_id = ? ORDER BY change_no DESC LIMIT ?",
                          (asset_id, limit)).fetchall()
    return [{"field": row["field"], "old": None if row["old"] is None else json.loads(row["old"]),
             "new": None if row["new"] is None else json.loads(row["new"]), "set_by": row["set_by"], "time": row["time"]}
            for row in rows]
