"""The catalogue: one SQLite database with what is known of every asset. The tables are in migrations/.

One connection writes, in one thread, so that writes never compete: from the request loop, from tool threads or
at start. Each read opens its own connection, and sees the last finished write (WAL).
"""

import hashlib
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

from earth_explorer import paths
from earth_explorer.settings import AppError

MIGRATIONS = Path(__file__).with_name("migrations")
MIGRATION_NAME = re.compile(r"(\d{4})_([a-z0-9_]+)\.sql")
BUSY_MILLISECONDS = 5000
# The first line of a migration that makes a table again, such as to change a CHECK.
FOREIGN_KEYS_OFF = "-- foreign_keys: off\n"
Result = TypeVar("Result")


def now() -> str:
    """The time in UTC with milliseconds, so that text order is time order."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def migrations() -> list[tuple[int, str, str, str]]:
    """Each migration: its number, name, SQL and checksum."""
    found = []
    for file in sorted(MIGRATIONS.glob("*.sql")):
        match = MIGRATION_NAME.fullmatch(file.name)
        if not match:
            raise AppError(f"{file.name} is not a migration name such as 0001_catalogue.sql.")
        sql = file.read_text(encoding="utf-8")
        found.append((int(match[1]), match[2], sql, hashlib.sha256(sql.encode()).hexdigest()))
    if [number for number, *_ in found] != list(range(1, len(found) + 1)):
        raise AppError("The migrations must be numbered 0001, 0002, … without gaps.")
    return found


def connect(path: Path) -> sqlite3.Connection:
    # isolation_level None: this code starts and ends each transaction itself.
    connection = sqlite3.connect(path, isolation_level=None, check_same_thread=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(f"PRAGMA busy_timeout = {BUSY_MILLISECONDS}")
    return connection


class Catalogue:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="catalogue-writer")
        self.connection: sqlite3.Connection | None = None
        self.closed = False
        try:
            self.writer.submit(self.open).result()
        except BaseException:
            self.close()
            raise

    def open(self) -> None:
        """Runs in the writer thread: makes the database if needed, and brings its tables up to date."""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        existed = self.path.exists()
        if not existed:
            # SQLite gives the WAL files the mode of the database.
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
        self.connection = connect(self.path)
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.migrate(existed)

    def migrate(self, existed: bool) -> None:
        db = self.connection
        db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            number INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied TEXT NOT NULL) STRICT""")
        known = migrations()
        applied = {row["number"]: row for row in db.execute("SELECT * FROM schema_migrations")}
        if applied and max(applied) > len(known):
            raise AppError(f"The data in {paths.home()} needs a newer Earth Explorer.")
        for number, name, _, checksum in known:
            if number in applied and applied[number]["checksum"] != checksum:
                raise AppError(
                    f"Migration {number:04d}_{name}.sql changed after it was applied to {self.path}. "
                    "Applied migrations must not change: add a new one instead."
                )
        pending = [migration for migration in known if migration[0] not in applied]
        if pending and existed and applied:
            self.backup()
        for number, name, sql, checksum in pending:
            # A migration that makes a table again turns foreign keys off, as SQLite asks; this can't change inside
            # a transaction. All foreign keys are then checked before the commit.
            rebuilds = sql.startswith(FOREIGN_KEYS_OFF)
            try:
                if rebuilds:
                    db.execute("PRAGMA foreign_keys = OFF")
                # executescript runs the statements as they are, so the transaction is part of the script.
                db.executescript(
                    f"BEGIN IMMEDIATE;\n{sql}\n"
                    f"INSERT INTO schema_migrations VALUES ({number}, '{name}', '{checksum}', '{now()}');"
                )
                broken = db.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise sqlite3.IntegrityError(
                        f"{len(broken)} rows refer to rows that are not there, such as in {broken[0][0]}.")
                db.execute("COMMIT")
            except sqlite3.Error as error:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise AppError(f"Migration {number:04d}_{name}.sql failed: {error}") from error
            finally:
                if rebuilds:
                    db.execute("PRAGMA foreign_keys = ON")

    def backup(self) -> Path:
        """A copy of the whole catalogue, before its tables change."""
        folder = paths.backups_dir()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = folder / f"catalogue-{now().replace(':', '-')}.sqlite"
        os.close(os.open(target, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
        copy = sqlite3.connect(target)
        try:
            self.connection.backup(copy)
        finally:
            copy.close()
        return target

    def write(self, change: Callable[[sqlite3.Connection], Result]) -> Result:
        """Runs a change in one transaction, in the writer thread. Never call it from inside a change."""
        return self.writer.submit(self.transaction, change).result()

    def transaction(self, change: Callable[[sqlite3.Connection], Result]) -> Result:
        db = self.connection
        db.execute("BEGIN IMMEDIATE")
        try:
            result = change(db)
            db.execute("COMMIT")
        except BaseException:
            # Also after a failed COMMIT: else the connection stays in the transaction, and no write works again.
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        return result

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        """A connection that sees one state of the catalogue until it is closed."""
        db = connect(self.path)
        try:
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True

        def finish() -> None:
            if self.connection is not None:
                self.connection.close()
                self.connection = None

        self.writer.submit(finish).result()
        self.writer.shutdown()
