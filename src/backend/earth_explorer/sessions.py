"""The session logs: one file for each session, with one JSON entry for each line, and their index in the catalogue.

A log is written in this order: the data file of an entry (new, never over an old one), the line (fsync), and then
the index (one transaction). An answer goes back only after the index. The index reads the log from the end of what
it has, so it always agrees with the file, also when a transaction failed. At start, it catches up with each log.
"""

import base64
import gzip
import json
import os
import re
import sqlite3
import sys
from collections import OrderedDict, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

from earth_explorer import paths
from earth_explorer.settings import AppError
from earth_explorer.store import pages
from earth_explorer.store.database import Catalogue

MAX_ENTRY_LENGTH = 1_000_000
MAX_SHOWN_LENGTH = 500_000
MAX_SUMMARY_LENGTH = 140
MAX_TITLE_LENGTH = 2_000
# The answers to the last requests of a session, so that a request that is sent again is written once.
REMEMBERED_REQUESTS = 200
# The order of the list of sessions.
SESSION_KEY = ("created", "file")
SESSION_FILE = re.compile(r"[\w-]+\.jsonl", re.ASCII)
DATA_FILE = re.compile(r"\d+\.json\.gz", re.ASCII)
GO_COMMAND = re.compile(r"/go\s", re.IGNORECASE)
# A command that only opens a view, such as /library or /jobs list: it doesn't name the session.
VIEW_COMMAND = re.compile(r"/\w+(?:\s+(?:list|jobs))?", re.IGNORECASE)
ACTIONS = {"created", "updated", "reused", "used", "shown", "attached", "detached"}
# Sessions from before sessions had an id get one from their file name.
FILE_ID = "file:"


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def file_stamp(moment: datetime) -> str:
    """For example 2026-12-17_06-11-31, in local time."""
    return moment.astimezone().strftime("%Y-%m-%d_%H-%M-%S")


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def parse_line(line: str) -> dict[str, Any]:
    """An entry, or else the text of a line that can't be read, such as after a crash."""
    try:
        entry = json.loads(line)
    except ValueError:
        entry = None
    return entry if isinstance(entry, dict) else {"type": "unreadable", "text": line}


def checked_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
        raise AppError("This log entry is not valid.")
    return {"time": iso(datetime.now(UTC)), **entry}


def summary(title: str | None) -> str | None:
    text = re.sub(r"\s+", " ", title or "")
    return f"{text[:MAX_SUMMARY_LENGTH - 1]}…" if len(text) > MAX_SUMMARY_LENGTH else text or None


def short_paths(text: str) -> str:
    """~ for the home folder, as the app shows paths."""
    home = str(Path.home())
    return text.replace(f"{home}/", "~/") if home != "/" else text


def apply_entry(state: dict[str, Any], entry: dict[str, Any], seq: int, events: list[tuple[Any, ...]]) -> None:
    """What one entry changes in the index of its session."""
    time = entry.get("time") if parse_time(entry.get("time")) else None
    if time and time > state["updated"]:
        state["updated"] = time
    kind = entry.get("type")
    if kind == "user" and isinstance(entry.get("text"), str) and entry["text"].strip():
        text, source = entry["text"].strip(), state["title_source"]
        if not text.startswith("/"):
            if source != "question":
                state["title"], state["title_source"] = text, "question"
        elif GO_COMMAND.match(text):
            if source in (None, "commands"):
                state["title"], state["title_source"] = text, "go"
        elif source in (None, "commands") and not VIEW_COMMAND.fullmatch(text):
            text = short_paths(text)
            state["title"] = f"{state['title']}, {text}" if state["title"] else text
            state["title_source"] = "commands"
        if state["title"]:
            state["title"] = state["title"][:MAX_TITLE_LENGTH]
    elif kind == "finished" and isinstance(entry.get("model"), str):
        state["model"] = entry["model"]
    elif kind == "asset" and isinstance(entry.get("id"), str) and type(entry.get("version")) is int:
        action = entry.get("action") if entry.get("action") in ACTIONS else "used"
        events.append((state["session_id"], seq, entry["id"], entry["version"], action, time or state["updated"]))


def write_new(path: Path, content: bytes) -> bool:
    """Writes a file that must not exist yet. False if it exists."""
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    return True


class OpenSession:
    """A session that a window has open: its file once it has one, and the entries that wait for the first one."""

    def __init__(self, identifier: str, file: str | None) -> None:
        self.id = identifier
        self.file = file
        self.held: list[dict[str, Any]] = []
        self.data_files = 0
        self.lock = Lock()
        self.answers: OrderedDict[str, str] = OrderedDict()


class SessionStore:
    def __init__(self, catalogue: Catalogue) -> None:
        self.catalogue = catalogue
        self.directory = paths.sessions_dir()
        self.opened: dict[str, OpenSession] = {}
        self.lock = Lock()
        self.catch_up()

    # The index

    def catch_up(self) -> None:
        """Brings the index up to date with every log, such as after a crash. A cut-off last line is kept aside."""
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        for path in sorted(self.directory.iterdir()):
            if not SESSION_FILE.fullmatch(path.name) or not path.is_file():
                continue
            try:
                self.set_aside_cut_line(path)
                self.index(path.name)
            except (OSError, sqlite3.Error, AppError) as error:
                print(f"The session log {path.name} could not be indexed: {error}", file=sys.stderr)

    def set_aside_cut_line(self, path: Path) -> None:
        """A last line without its end was cut off by a crash. It goes to <file>.damaged-<n>, and the log ends before it."""
        content = path.read_bytes()
        if not content or content.endswith(b"\n"):
            return
        end = content.rfind(b"\n") + 1
        for number in range(1, 1000):
            aside = path.with_name(f"{path.name}.damaged-{number}")
            if write_new(aside, content[end:]):
                break
        else:
            raise AppError(f"There are too many damaged copies of {path.name}.")
        with path.open("r+b") as file:
            file.truncate(end)
            os.fsync(file.fileno())
        print(f"The last line of the session log {path.name} was cut off. It is kept in {aside.name}.", file=sys.stderr)

    def index(self, name: str) -> None:
        """Adds the complete lines of a log that the index doesn't have yet."""
        path = self.directory / name

        def change(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT * FROM sessions WHERE file = ?", (name,)).fetchone()
            start = row["indexed_bytes"] if row else 0
            size = path.stat().st_size
            if row and size < start:
                # The log was changed by hand: index it again.
                db.execute("DELETE FROM session_asset_events WHERE session_id = ?", (row["session_id"],))
                db.execute("DELETE FROM sessions WHERE session_id = ?", (row["session_id"],))
                row, start = None, 0
            if size == start:
                return
            with path.open("rb") as file:
                file.seek(start)
                chunk = file.read(size - start)
            end = chunk.rfind(b"\n") + 1
            if not end:
                return
            state = dict(row) if row else None
            seq = row["entries"] if row else 0
            events: list[tuple[Any, ...]] = []
            for line in chunk[:end].split(b"\n")[:-1]:
                entry = parse_line(line.decode("utf-8", errors="replace"))
                if state is None:
                    if not parse_time(entry.get("time")):
                        # Not a session log, or an empty one.
                        return
                    header = entry.get("type") == "session" and isinstance(entry.get("id"), str)
                    state = {
                        "session_id": entry["id"] if header else f"{FILE_ID}{name}", "file": name, "title": None,
                        "title_source": None, "created": entry["time"], "updated": entry["time"], "model": None,
                        "entries": 0, "indexed_bytes": 0,
                    }
                apply_entry(state, entry, seq, events)
                seq += 1
            state.update(entries=seq, indexed_bytes=start + end)
            names = ", ".join(state)
            db.execute(
                f"INSERT INTO sessions ({names}) VALUES ({', '.join('?' for _ in state)}) ON CONFLICT (session_id) DO UPDATE SET "
                + ", ".join(f"{key} = excluded.{key}" for key in state if key != "session_id"),
                tuple(state.values()),
            )
            db.executemany("INSERT INTO session_asset_events VALUES (?, ?, ?, ?, ?, ?)", events)

        self.catalogue.write(change)

    # Writing

    def session(self, identifier: Any, file: Any) -> OpenSession:
        """The open session with this id. A file continues a saved session."""
        if not isinstance(identifier, str) or not 1 <= len(identifier) <= 200:
            raise AppError("This session is not valid.")
        with self.lock:
            if identifier not in self.opened:
                if file is not None:
                    self.checked_file(file)
                    if not (self.directory / file).is_file():
                        raise AppError("This session no longer exists.")
                self.opened[identifier] = OpenSession(identifier, file)
            return self.opened[identifier]

    def close(self, identifier: Any) -> None:
        with self.lock:
            self.opened.pop(identifier, None)

    def create(self, session: OpenSession, first: dict[str, Any]) -> str:
        """The file of a session, made with its first entry that is worth one. Its name is the time of the first entry."""
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        started = parse_time((session.held[0] if session.held else first)["time"]) or datetime.now(UTC)
        header = {"time": iso(started), "type": "session", "id": session.id}
        stamp = file_stamp(started)
        for number in range(1, 10_000):
            name = f"{stamp}{f'_{number}' if number > 1 else ''}.jsonl"
            if write_new(self.directory / name, f"{dumps(header)}\n".encode()):
                return name
        raise AppError("Could not create the session log.")

    def write_data(self, session: OpenSession, content: bytes) -> str:
        """Large data of an entry, in a new file next to the log. A session that continues already has files."""
        folder = self.directory / session.file.replace(".jsonl", ".data")
        folder.mkdir(exist_ok=True, mode=0o700)
        while True:
            session.data_files += 1
            name = f"{session.data_files}.json.gz"
            if write_new(folder / name, content):
                return name

    def append(
        self, identifier: Any, file: Any, entry: Any, data: Any = None, data_gzip: Any = None, request: Any = None,
    ) -> str:
        """Writes an entry, with its large data in a file of its own. Returns the name of the log."""
        session = self.session(identifier, file)
        with session.lock:
            if isinstance(request, str) and request in session.answers:
                return session.answers[request]
            entry = checked_entry(entry)
            if len(dumps(entry)) > MAX_ENTRY_LENGTH:
                raise AppError("This log entry is too long.")
            if data_gzip is not None:
                try:
                    content = base64.b64decode(data_gzip, validate=True)
                except (TypeError, ValueError) as error:
                    raise AppError("The data of this log entry is not valid.") from error
            else:
                content = gzip.compress(dumps(data).encode()) if data is not None else None
            lines = []
            if session.file is None:
                session.file = self.create(session, entry)
                lines, session.held = session.held, []
            if content is not None:
                entry = {**entry, "data": self.write_data(session, content)}
            lines.append(entry)
            with (self.directory / session.file).open("ab") as log:
                log.write("".join(f"{dumps(line)}\n" for line in lines).encode())
                log.flush()
                os.fsync(log.fileno())
            self.index(session.file)
            if isinstance(request, str):
                session.answers[request] = session.file
                while len(session.answers) > REMEMBERED_REQUESTS:
                    session.answers.popitem(last=False)
            return session.file

    def hold(self, identifier: Any, file: Any, entry: Any) -> None:
        """For what happens by itself at the start: on its own, it doesn't create a file."""
        session = self.session(identifier, file)
        with session.lock:
            if session.file is None:
                session.held.append(checked_entry(entry))
                return
        self.append(identifier, file, entry)

    # Reading

    def checked_file(self, file: Any) -> str:
        if not isinstance(file, str) or not SESSION_FILE.fullmatch(file):
            raise AppError("This session is not valid.")
        return file

    def read(self, file: Any) -> list[dict[str, Any]]:
        path = self.directory / self.checked_file(file)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            raise AppError("This session no longer exists.") from None
        except OSError:
            raise AppError(f"Could not read {file}.") from None
        return [parse_line(line) for line in text.split("\n") if line]

    def data_text(self, file: Any, name: Any) -> str:
        self.checked_file(file)
        if not isinstance(name, str) or not DATA_FILE.fullmatch(name):
            raise AppError("This session is not valid.")
        try:
            return gzip.decompress((self.directory / file.replace(".jsonl", ".data") / name).read_bytes()).decode()
        except (OSError, EOFError, UnicodeDecodeError):
            raise AppError("Part of this session could not be read.") from None

    def data(self, file: Any, name: Any) -> Any:
        try:
            return json.loads(self.data_text(file, name))
        except ValueError:
            raise AppError("Part of this session could not be read.") from None

    def show(self, file: Any, name: Any) -> dict[str, Any]:
        """The data as text to read: indented if it is JSON, and cut off if it is very long."""
        text = self.data_text(file, name)
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
        return {"text": text[:MAX_SHOWN_LENGTH], "length": len(text)}

    def described(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "file": row["file"], "id": None if row["session_id"].startswith(FILE_ID) else row["session_id"],
            "started": row["created"], "updated": row["updated"], "summary": summary(row["title"]),
        }

    def used_assets(self, db: sqlite3.Connection, where: str, values: tuple[Any, ...]) -> dict[str, dict[str, list[int]]]:
        """For each session, the versions of each asset that it used, in the order of first use."""
        used: dict[str, dict[str, list[int]]] = defaultdict(dict)
        for event in db.execute(f"SELECT session_id, asset_id, number FROM session_asset_events WHERE {where} ORDER BY seq", values):
            versions = used[event["session_id"]].setdefault(event["asset_id"], [])
            if event["number"] not in versions:
                versions.append(event["number"])
        return used

    def list_page(self, cursor: Any = None, limit: Any = None) -> dict[str, Any]:
        """The sessions, latest first, a page at a time, each with the assets that it used."""
        size = pages.page_size(limit)
        after = pages.decode(cursor, "sessions", SESSION_KEY)
        condition, values = ("(created, file) < (?, ?)", tuple(after["last"])) if after else ("1", ())
        with self.catalogue.reading() as db:
            count, last = db.execute("SELECT count(*), max(updated) FROM sessions").fetchone()
            rows = db.execute(
                f"SELECT * FROM sessions WHERE {condition} ORDER BY created DESC, file DESC LIMIT ?", (*values, size + 1),
            ).fetchall()
            shown = rows[:size]
            used = self.used_assets(
                db, "session_id IN (SELECT value FROM json_each(?))", (json.dumps([row["session_id"] for row in shown]),),
            )
        return {
            "directory": str(self.directory),
            "sessions": [{**self.described(row), "assets": used.get(row["session_id"], {})} for row in shown],
            **pages.page(rows, size, "sessions", SESSION_KEY, f"{count}:{last}", after),
            **({} if after else {"total": count}),
        }

    def attach(self, overview: dict[str, Any]) -> dict[str, Any]:
        """Adds to each asset the sessions that used it, with the versions that they used."""
        ids = json.dumps([asset["id"] for asset in overview["assets"]])
        with self.catalogue.reading() as db:
            used = self.used_assets(db, "asset_id IN (SELECT value FROM json_each(?))", (ids,))
            rows = db.execute(
                "SELECT * FROM sessions WHERE session_id IN (SELECT value FROM json_each(?)) ORDER BY created DESC, file DESC",
                (json.dumps(list(used)),),
            ).fetchall()
        return {**overview, "assets": [{**asset, "sessions": [
            {**self.described(row), "versions": used[row["session_id"]][asset["id"]]}
            for row in rows if asset["id"] in used[row["session_id"]]
        ]} for asset in overview["assets"]]}
