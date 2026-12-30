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
TEXT, YEAR, LIST, CHOICE, AUTHORS = "text", "year", "list", "choice", "authors"
ENTRY_TYPES = ("article", "book", "inbook", "incollection", "inproceedings", "proceedings", "phdthesis",
               "mastersthesis", "techreport", "manual", "unpublished", "misc")
FIELDS: dict[str, tuple[str, str]] = {
    "title": (TEXT, "The title, such as 'Lekhwair Field, Mender-Lekhwair Arch, Oman'"),
    "entry_type": (CHOICE, "The kind of document, as a BibTeX entry type: " + ", ".join(ENTRY_TYPES)),
    "document_type": (TEXT, "The type of document: its domain, family and type, such as 'Research, Academic & Intellectual Property › "
                            "Academic Literature › Journal Article'"),
    "subtitle": (TEXT, "A subtitle"),
    "authors": (AUTHORS, "The authors in their order, each with last_name, first_name and, when the document shows "
                         "them, orcid, affiliations (each one in full, as written), equal_contribution and "
                         "corresponding, such as [{'last_name': 'Müller', 'first_name': 'Anna', 'affiliations': "
                         "['Department of Biology, ETH Zurich, 8092 Zurich, Switzerland']}]"),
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
# A list of references is longer, and so is each item: some name every one of a thousand authors.
LIST_LIMITS = {"references": (1000, 20_000)}
# An author, as PubMed has them: names, an ORCID, and the affiliations of this author.
MOST_AUTHORS, MOST_AFFILIATIONS, LONGEST_NAME, LONGEST_AFFILIATION = 500, 20, 100, 300
AUTHOR_KEYS = ("last_name", "first_name", "orcid", "affiliations", "equal_contribution", "corresponding")
ORCID = re.compile(r"(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])", re.IGNORECASE)


def parsed_name(name: str) -> dict[str, str]:
    """An author written as a name, such as 'Anna Müller' or 'Müller, A.': the last name and the first."""
    name = " ".join(name.split())
    if "," in name:
        last, first = (part.strip() for part in name.split(",", 1))
    else:
        first, _, last = name.rpartition(" ")
    return {"last_name": last or first, **({"first_name": first} if first and last else {})}


def checked_author(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        item = parsed_name(item)
    if not isinstance(item, dict) or set(item) - set(AUTHOR_KEYS):
        raise AppError(f"An author is an object with {', '.join(AUTHOR_KEYS)}, or a name.")
    author: dict[str, Any] = {}
    for key in ("last_name", "first_name"):
        value = item.get(key)
        if value is None or (isinstance(value, str) and not value.strip() and key == "first_name"):
            continue
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > LONGEST_NAME:
            raise AppError(f"{key} of an author is a text of at most {LONGEST_NAME} characters.")
        author[key] = " ".join(value.split())
    if "last_name" not in author:
        raise AppError("Each author has a last_name (or the name of a group).")
    if item.get("orcid"):
        match = ORCID.fullmatch(str(item["orcid"]).strip())
        if not match:
            raise AppError("orcid is such as 0000-0002-1825-0097.")
        author["orcid"] = match.group(1).upper()
    affiliations = item.get("affiliations") or []
    if isinstance(affiliations, str):
        affiliations = [affiliations]
    if not isinstance(affiliations, list) or not all(isinstance(text, str) for text in affiliations):
        raise AppError("affiliations of an author is a list of texts.")
    affiliations = list(dict.fromkeys(" ".join(text.split()) for text in affiliations if text.strip()))
    if len(affiliations) > MOST_AFFILIATIONS or any(len(text) > LONGEST_AFFILIATION for text in affiliations):
        raise AppError(f"An author has at most {MOST_AFFILIATIONS} affiliations of at most {LONGEST_AFFILIATION} characters.")
    if affiliations:
        author["affiliations"] = affiliations
    for key in ("equal_contribution", "corresponding"):
        if item.get(key) not in (None, False, True):
            raise AppError(f"{key} is true or false.")
        if item.get(key):
            author[key] = True
    return author


def author_name(author: dict[str, Any]) -> str:
    """'Anna Müller'."""
    return " ".join(part for part in (author.get("first_name"), author["last_name"]) if part)


def author_names(authors: list[dict[str, Any]]) -> list[str]:
    return [author_name(author) for author in authors]


def affiliations(authors: list[dict[str, Any]]) -> list[str]:
    """All affiliations of the authors, each once, in the order they first come."""
    return list(dict.fromkeys(text for author in authors for text in author.get("affiliations", [])))
MOST_DOCUMENTS = 50
SHORT_ID = re.compile(r"[0-9a-f]{8}")
FULL_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def checked(field: Any, value: Any) -> Any:
    """The value as it is stored, or an error that says what is wrong."""
    if field not in FIELDS:
        raise AppError(f"{field} is not a field. The fields are {', '.join(FIELDS)}.")
    kind, _ = FIELDS[field]
    if kind == AUTHORS:
        items = [value] if isinstance(value, (str, dict)) else value
        if not isinstance(items, list) or not 1 <= len(items) <= MOST_AUTHORS:
            raise AppError(f"authors is a list of 1 to {MOST_AUTHORS} authors.")
        return [checked_author(item) for item in items]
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
        value = json.loads(row["value"])
        if row["field"] == "authors":
            # Authors set before they had their own affiliations were names: 'A. Smith'.
            value = [parsed_name(item) if isinstance(item, str) else item for item in value]
        found.setdefault(row["asset_id"], {})[row["field"]] = value
    return {asset_id: {field: values[field] for field in FIELDS if field in values} for asset_id, values in found.items()}


def converted_title(db: sqlite3.Connection, asset_id: str) -> str | None:
    """The title that the converter read from the current version."""
    row = db.execute("SELECT v.title FROM versions v JOIN assets a ON a.asset_id = v.asset_id "
                     "AND v.number = a.current_number WHERE a.asset_id = ?", (asset_id,)).fetchone()
    return row["title"] if row else None


def apply(db: sqlite3.Connection, asset_id: str, new: dict[str, Any], remove: list[str], set_by: str) -> list[dict[str, Any]]:
    """Sets (new, checked before) and removes fields in a transaction that is open. Returns what changed, each with the
    number of its entry in metadata_changes."""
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
        number = db.execute(
            "INSERT INTO metadata_changes (asset_id, field, old, new, set_by, time) VALUES (?, ?, ?, ?, ?, ?) RETURNING change_no",
            (asset_id, field, None if old is None else json.dumps(old, ensure_ascii=False),
             None if value is None else json.dumps(value, ensure_ascii=False), set_by, time)).fetchone()[0]
        changes.append({"field": field, "old": old, "new": value, "change_no": number})
    if any(item["field"] == "title" for item in changes):
        # assets.title is what lists show and search: the given title, or else the one the converter read.
        db.execute("UPDATE assets SET title = coalesce(?, ?, title) WHERE asset_id = ?",
                   (new.get("title"), converted_title(db, asset_id), asset_id))
    if changes:
        pages.raise_revision(db, "assets")
    return changes


def change(catalogue: Catalogue, wanted: Any, values: Any = None, remove: Any = None,
           set_by: str = "model") -> dict[str, Any]:
    """Sets fields (values) and removes fields (remove) of one document. Returns its id, its title and the changes,
    each with the value before and after. Removing the title gives back the one that the converter read."""
    return catalogue.write(lambda db: change_in(db, wanted, values, remove, set_by))


class Rehearsed(Exception):
    """Takes back a transaction that was only a try."""


def replay(db: sqlite3.Connection, edits: list[dict[str, Any]]) -> list[dict[str, Any] | AppError]:
    """Apply only the fields that changed in rehearsal. Compare with history as it was at the start of this
    transaction, so successive changes in this answer can build on each other. A conflict leaves that edit out."""
    through = db.execute("SELECT coalesce(max(change_no), 0) FROM metadata_changes").fetchone()[0]
    results = []
    protected: dict[str, set[str]] = {}
    for edit in edits:
        try:
            asset_id = document_id(db, edit["id"])
            fields = {each["field"]: each["new"] for each in edit["changes"]}
            # A later round of the same answer cannot override a conflict in an earlier round.
            changed = protected.setdefault(asset_id, set())
            changed.update(field for (field,) in db.execute(
                "SELECT DISTINCT field FROM metadata_changes WHERE asset_id = ? AND change_no > ? AND change_no <= ?",
                (asset_id, edit["revision"], through)) if field in fields)
            if conflicts := changed.intersection(fields):
                raise AppError(f"Newer changes to {', '.join(sorted(conflicts))} were kept. Check these fields before trying again.")
            results.append(change_in(db, asset_id, {key: value for key, value in fields.items() if value is not None},
                                     [key for key, value in fields.items() if value is None]))
        except AppError as error:
            results.append(error)
    return results


def rehearse(catalogue: Catalogue, before: list[dict[str, Any]], edits: list[dict[str, Any]]) -> list[dict[str, Any] | AppError]:
    """What each of these edits {document, set, remove} would change, after those before them. Nothing is saved."""
    found: list[dict[str, Any] | AppError] = []

    def attempt(db: sqlite3.Connection) -> None:
        revision = db.execute("SELECT coalesce(max(change_no), 0) FROM metadata_changes").fetchone()[0]
        replay(db, before)
        for edit in edits:
            try:
                change = change_in(db, edit.get("document"), edit.get("set"), edit.get("remove"))
                found.append({**change, "revision": revision})
            except AppError as error:
                found.append(error)
        raise Rehearsed

    try:
        catalogue.write(attempt)
    except Rehearsed:
        pass
    return found


def change_in(db: sqlite3.Connection, wanted: Any, values: Any, remove: Any, set_by: str = "model") -> dict[str, Any]:
    """change, in a transaction that is open. Everything is checked before anything is written."""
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
    asset_id = document_id(db, wanted)
    changes = [{name: each[name] for name in ("field", "old", "new")} for each in apply(db, asset_id, new, remove, set_by)]
    title = db.execute("SELECT title FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()["title"]
    return {"id": asset_id, "title": title, "changes": changes}


def history(catalogue: Catalogue, wanted: Any, limit: int = 50) -> list[dict[str, Any]]:
    """The latest changes of a document, the latest first."""
    with catalogue.reading() as db:
        asset_id = document_id(db, wanted)
        rows = db.execute("SELECT * FROM metadata_changes WHERE asset_id = ? ORDER BY change_no DESC LIMIT ?",
                          (asset_id, limit)).fetchall()
    return [{"field": row["field"], "old": None if row["old"] is None else json.loads(row["old"]),
             "new": None if row["new"] is None else json.loads(row["new"]), "set_by": row["set_by"], "time": row["time"]}
            for row in rows]
