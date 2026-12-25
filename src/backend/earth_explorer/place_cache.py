"""Remembers places and their borders, which rarely change, in one small database."""

import json
import sqlite3
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import time
from typing import Any

MAX_AGE_SECONDS = 30 * 24 * 3600
MAX_ENTRIES = 2_000


class PlaceCache:
    """A problem with the database only means that a place is looked up again."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        database = sqlite3.connect(self.path, timeout=2)
        try:
            with database:
                database.execute("CREATE TABLE IF NOT EXISTS places (key TEXT PRIMARY KEY, saved REAL, results BLOB)")
                yield database
        finally:
            database.close()

    def get(self, key: str) -> list[dict[str, Any]] | None:
        try:
            with self.connect() as database:
                row = database.execute(
                    "SELECT results FROM places WHERE key = ? AND saved > ?", (key, time() - MAX_AGE_SECONDS)
                ).fetchone()
            return json.loads(zlib.decompress(row[0])) if row else None
        except (sqlite3.Error, OSError, zlib.error, ValueError):
            return None

    def set(self, key: str, results: list[dict[str, Any]]) -> None:
        try:
            with self.connect() as database:
                database.execute(
                    "INSERT OR REPLACE INTO places VALUES (?, ?, ?)", (key, time(), zlib.compress(json.dumps(results).encode()))
                )
                database.execute(
                    "DELETE FROM places WHERE saved <= ? OR key NOT IN "
                    "(SELECT key FROM places ORDER BY saved DESC LIMIT ?)", (time() - MAX_AGE_SECONDS, MAX_ENTRIES)
                )
        except (sqlite3.Error, OSError):
            pass
