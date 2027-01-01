"""Evidence: places in versions of documents that were checked against the file, and that can be opened again (plan of
the analysis jobs, §4.2).

A place comes from the index of the document (document_index.py), never from a path that somebody sends. The same place
in the same version is one row, so that many findings can point to it. A new version of the document is another text:
its places are checked again, and nothing is carried over.

Evidence is only as good as its file. open_evidence reads the file again, and says when the version is in the trash or
the file is not the one that was read.
"""

import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from earth_explorer import document_index
from earth_explorer.document_index import DocumentIndex, Image, PlaceNotFound, Span, Unreadable
from earth_explorer.settings import AppError
from earth_explorer.store.database import now

# How many characters before and after a quote are shown with it, to see what it means there.
CONTEXT = 300


class NotAvailable(AppError):
    """Evidence whose document can't be shown now, with the reason."""


def text_evidence(index: DocumentIndex, quote: str, handles: Sequence[str] = ()) -> dict[str, Any]:
    """Words of the document, in one element or in several that follow each other."""
    return span_evidence(index, index.find_quote(quote, handles))


def span_evidence(index: DocumentIndex, spans: Sequence[Span]) -> dict[str, Any]:
    """Parts of elements, in their order."""
    elements = [index.by_path[span.path] for span in spans]
    return {
        "kind": "text", "selector": {"spans": [[span.path, span.start, span.end] for span in spans]},
        "excerpt": index.read(spans), "content_sha256": digest_of([element.digest for element in elements]),
        "page": elements[0].page,
    }


def cell_evidence(index: DocumentIndex, handle: str) -> dict[str, Any]:
    """One cell of a table, such as e40:r3c2, by the element of the cell."""
    element, cell = index.at(handle)
    if cell is None or element.kind != "table":
        raise PlaceNotFound("Name a cell of a table, such as e40:r3c2.")
    # A table that goes on over a page: the part that has the cell.
    owner = next(part for part in (index.table(element.number) if element.number else [element]) if cell in part.cells)
    return {
        "kind": "cell", "selector": {"table": owner.path, "cell": cell.path, "row": cell.row, "column": cell.column},
        "excerpt": cell.text, "content_sha256": owner.digest, "page": owner.page,
    }


def picture_evidence(index: DocumentIndex, path: Path, handle: str, box: Sequence[int] | None = None,
                     images: Mapping[str, Image | None] | None = None) -> dict[str, Any]:
    """A picture, or a part of it: left, top, right and bottom in the pixels of the image in the file. images: what
    document_index.read_images found in this file just before, so that many pictures don't open it again and again."""
    element, _ = index.at(handle)
    image = (images or {}).get(element.image or "") or document_index.read_image(path, element)
    width, height = image.width, image.height
    if box is not None:
        if len(box) != 4 or any(type(side) is not int for side in box) or \
                not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height):
            raise PlaceNotFound(f"A part of this picture is left, top, right, bottom within {width} x {height} pixels.")
    return {
        "kind": "picture", "excerpt": None, "content_sha256": image.sha256, "page": element.page,
        "selector": {"picture": element.path, "width": width, "height": height, **({"box": list(box)} if box is not None else {})},
    }


def digest_of(digests: list[str]) -> str:
    return digests[0] if len(digests) == 1 else hashlib.sha256("\n".join(digests).encode()).hexdigest()


def save(db: sqlite3.Connection, asset_id: str, number: int, index: DocumentIndex, found: dict[str, Any]) -> str:
    """Keeps evidence, in the transaction of what points to it. Returns its id: the one that it had, if it was found
    before. The index must be that of the version's own file."""
    row = db.execute(
        "SELECT f.sha256 FROM files f JOIN versions v USING (asset_id, number) "
        "WHERE f.asset_id = ? AND f.number = ? AND f.role = 'document' AND v.state = 'live'", (asset_id, number)).fetchone()
    if not row:
        raise NotAvailable("This version of the document is no longer here. It may be in the trash.")
    if row["sha256"] != index.sha256:
        raise NotAvailable("This is not the file of this version of the document.")
    selector = json.dumps(found["selector"], ensure_ascii=False, sort_keys=True)
    db.execute(
        "INSERT INTO analysis_evidence VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (asset_id, number, index_revision, selector) DO NOTHING",
        (str(uuid4()), asset_id, number, index.sha256, document_index.REVISION, found["kind"], selector, found["excerpt"],
         found["content_sha256"], found["page"], now()))
    return db.execute(
        "SELECT evidence_id FROM analysis_evidence WHERE asset_id = ? AND number = ? AND index_revision = ? AND selector = ?",
        (asset_id, number, document_index.REVISION, selector)).fetchone()[0]


def open_evidence(box: Any, evidence_id: str) -> dict[str, Any]:
    """The evidence with its surroundings, read from its version again. box has assets and library, as the tools do.
    Raises NotAvailable when the version is in the trash or its file changed: the citation stays, but it isn't shown."""
    with box.assets.catalogue.reading() as db:
        row = db.execute(
            "SELECT e.*, v.state, v.folder, f.name, f.sha256 FROM analysis_evidence e "
            "LEFT JOIN versions v ON v.asset_id = e.asset_id AND v.number = e.number "
            "LEFT JOIN files f ON f.asset_id = e.asset_id AND f.number = e.number AND f.role = 'document' "
            "WHERE e.evidence_id = ?", (evidence_id,)).fetchone()
    if not row:
        raise AppError("There is no evidence with this ID.")
    if row["state"] != "live":
        raise NotAvailable("The document of this evidence is in the trash, or is gone.")
    path = box.assets.home / row["folder"] / row["name"]
    # The digest is that of the file as it is now, not as the catalogue remembers it.
    if document_index.file_digest(path) != row["archive_sha256"]:
        raise NotAvailable("The file of this document is not the one that the evidence was read from.")
    if row["index_revision"] != document_index.REVISION:
        raise NotAvailable("This evidence was read by another version of Earth Explorer, and must be checked again.")
    index, selector = box.library.index(path), json.loads(row["selector"])
    shown: dict[str, Any] = {
        "id": evidence_id, "document_id": f"{row['asset_id'][:8]}_v{row['number']}", "kind": row["kind"],
        "page": row["page"], "excerpt": row["excerpt"],
    }
    try:
        if row["kind"] == "text":
            spans = [Span(*span) for span in selector["spans"]]
            elements = [index.by_path[span.path] for span in spans]
            same = digest_of([element.digest for element in elements]) == row["content_sha256"] and \
                index.read(spans) == row["excerpt"]
            first, last = elements[0], elements[-1]
            shown |= {"places": [element.handle for element in elements], "section": index.section_of(first),
                      "before": first.text[max(0, spans[0].start - CONTEXT):spans[0].start],
                      "after": last.text[spans[-1].end:spans[-1].end + CONTEXT]}
        elif row["kind"] == "cell":
            table = index.by_path[selector["table"]]
            cell = next(cell for cell in table.cells if cell.path == selector["cell"])
            same = table.digest == row["content_sha256"] and cell.text == row["excerpt"]
            shown |= {"places": [f"{table.handle}:r{cell.row}c{cell.column}"], "table": table.number, "row": cell.row,
                      "column": cell.column, "headers": [header.text for header in index.headers(table, cell)],
                      "section": index.section_of(table)}
        else:
            picture = index.by_path[selector["picture"]]
            same = document_index.read_image(path, picture).sha256 == row["content_sha256"]
            shown |= {"places": [picture.handle], "picture": picture.number, "box": selector.get("box"),
                      "width": selector["width"], "height": selector["height"], "section": index.section_of(picture)}
    except (KeyError, StopIteration, Unreadable):
        same = False
    if not same:
        raise NotAvailable("This place is not in the document as it was read.")
    return shown
