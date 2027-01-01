"""The session of each document in an analysis job, and of each task of an agent: every request with its messages, every answer as
it came, and what the app made of it.

One file for each, sessions/jobs/<UUID of the job>/<UUID of the document in the job>.jsonl, with one JSON entry for
each line. That UUID is job_items.operation_id: Resume and Retry go on in the same file. An entry is written before the
request is sent and as soon as the answer is there, so the file also tells what happened before a stop. It never has
the key of a server. An image is only named, with its digest: it is in the document.
"""

import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from threading import Lock
from typing import Any

from earth_explorer import paths
from earth_explorer.analysis_operations import FULL_ID
from earth_explorer.settings import AppError
from earth_explorer.store.database import now

# Of an answer that is no chat answer, such as a page with an error.
MOST_OF_AN_ERROR = 4_000


def file_of(job_id: str, session_id: str) -> Path:
    return paths.sessions_dir() / "jobs" / job_id / f"{session_id}.jsonl"


class JobSession:
    """Writes the session of one document. Its methods wait for the disk: call them outside the event loop."""

    def __init__(self, job_id: str, session_id: str, about: dict[str, Any]) -> None:
        self.id, self.path, self.lock = session_id, file_of(job_id, session_id), Lock()
        self.new = not self.path.exists()
        if self.new:
            self.write("session", id=session_id, job=job_id, **about)
        elif self.cut_off():
            self.append(b"\n")  # The app stopped in the middle of a line. The next one starts well.

    def cut_off(self) -> bool:
        with self.path.open("rb") as file:
            size = file.seek(0, os.SEEK_END)
            file.seek(max(0, size - 1))
            return size > 0 and file.read(1) != b"\n"

    def append(self, content: bytes) -> None:
        for folder in (self.path.parent.parent, self.path.parent):
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)

    def write(self, kind: str, **entry: Any) -> None:
        """One entry. A disk that is full must not lose an answer that was paid for: the job goes on without it."""
        line = json.dumps({"time": now(), "type": kind, **entry}, ensure_ascii=False, separators=(",", ":"))
        try:
            with self.lock:
                self.append(line.encode("utf-8", "replace") + b"\n")
        except OSError as error:
            print(f"The session {self.id} could not be written: {error}", file=sys.stderr)


def without_images(body: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """A request with the name and the digest of each image in place of its data. names: by their data."""
    def named(part: dict[str, Any]) -> dict[str, Any]:
        if part.get("type") != "image_url":
            return part
        data = part["image_url"]["url"]
        about = f"{names.get(data, 'an image')}, {data[5:].partition(';')[0]}, SHA-256 {hashlib.sha256(data.encode()).hexdigest()}"
        return {"type": "image", "image": about}

    return {**body, "messages": [message if isinstance(message["content"], str) else {**message, "content": [named(part) for part in message["content"]]}
                                 for message in body["messages"]]}


def without_key(text: str, headers: dict[str, str]) -> str:
    """What a server says about an error, without the key that it may repeat."""
    for value in headers.values():
        for secret in (value, value.removeprefix("Bearer ")):
            if len(secret) >= 6:
                text = text.replace(secret, "[key]")
    return re.sub(r"\bsk-[\w-]{8,}", "[key]", text)[:MOST_OF_AN_ERROR]


def read(db: sqlite3.Connection, session_id: str) -> dict[str, Any]:
    """The entries of a session, in their order, and the document and the job that it belongs to."""
    row = FULL_ID.fullmatch(session_id) and db.execute(
        "SELECT i.job_no, i.ordinal, j.job_id, coalesce(s.title, d.label, j.title) AS title, s.asset_id, s.number FROM job_items i JOIN jobs j USING (job_no) "
        "LEFT JOIN document_analysis_items d USING (job_no, ordinal) LEFT JOIN analysis_sources s ON s.job_no = d.job_no "
        "AND s.position = d.position WHERE i.operation_id = ?", (session_id,)).fetchone()
    path = row and file_of(row["job_id"], session_id)
    if not path or not path.exists():
        raise AppError("There is no session with this ID.")
    entries = []
    with path.open(encoding="utf-8", errors="replace") as file:
        for line in file:
            try:
                entry = json.loads(line)
            except ValueError:
                entry = None
            if line.strip():
                entries.append(entry if isinstance(entry, dict) else {"type": "unreadable"})
    return {"id": session_id, "job": row["job_no"], "ordinal": row["ordinal"], "title": row["title"],
            "asset": f"{row['asset_id'][:8]}_v{row['number']}" if row["asset_id"] else None, "file": str(path.relative_to(paths.home())), "entries": entries}
