"""Background work: jobs of any kind, each with an overview that waits for Start (plan of the library, §5).

A kind (such as library_add) registers what its jobs do: plan, the scan that adds the items and makes the
overview; run, which does one item; and the lane of an item, which limits how many run at the same time. This
module knows nothing of conversions.

Every job starts in scanning. Its plan adds its items (planned or skipped), and the job waits for Start
(waiting_for_start), or ends as a dry run. There is no other way to start a job, so no kind can skip the overview.
Start names the revision of the overview that was shown: a changed overview must be shown again.

The runner is one thread. It looks for items that can run, fairly between the jobs, and gives out as many as each lane
allows. Conversions have a few threads of their own, which mostly wait for Docling. Scans and other work on this
computer share the threads of /settings (local_pool.py). Items that ask a model are tasks of one event loop, so that
many can wait for answers without a thread each; what they do on this computer goes to those threads too (local).
Such an item can have parts that several agents do at the same time (together): it gets the agents that no item needs.
Both limits can change while jobs run (speed.py): more start at once, and fewer as the ones that run end.

The runner records the end of each item. An item's generation rises each time it is given out, so the answer of an older attempt is
not kept. After a restart, items that were running are given out again. Saving the result of an item twice saves
it once: the version names the item's operation id (assets.py, storage_operations.job_item).
"""

import asyncio
import re
import sqlite3
import sys
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx

from earth_explorer.local_pool import LocalPool
from earth_explorer.model_slots import Endpoint, Slots
from earth_explorer.settings import AppError
from earth_explorer.speed import Speed
from earth_explorer.speed import default as default_speed
from earth_explorer.store import pages
from earth_explorer.store.database import Catalogue, now

# How many conversions run at the same time: the Docling worker does one file at a time.
CONVERSIONS = {"worker": 1, "service": 4}
# default: work on this computer, in the threads of /settings. model: items that ask a model, up to agents.
LANES = (*CONVERSIONS, "default", "model")
# How many waiting items are read at a time, and how often the runner looks when nothing told it to.
LOOK_AT = 200
LOOK_EVERY = 1.0
# How long a model item may take in all, unless its kind says otherwise.
DEADLINE = 3600.0
# How long Resume waits for the items of a Stop to end.
SETTLE = 20.0
LEASE = timedelta(minutes=10)
WAIT_FOR_START = timedelta(hours=24)
# A file that stops the worker this many times fails.
MAX_WORKER_STOPS = 2
MAX_TRIES = 3

ACTIVE = ("scanning", "waiting_for_start", "running")
# A job by its number, or by its UUID or its first 8 characters or more.
NUMBER = re.compile(r"#?\d{1,7}")
ID_START = re.compile(r"[0-9a-f]{8}(?:-?[0-9a-f-]{0,28})")
# At start, the jobs from before without a name get one, up to this many.
NAME_AT_START = 20
ENDED = ("dry_run", "done", "done_with_errors", "failed", "stopped", "cancelled")
# Every state of a job, in the order in which it can have them.
STATES = ("scanning", "waiting_for_start", "running", *ENDED)
OPEN_ITEMS = ("waiting", "retry_wait", "running")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def last_name(locator: str) -> str:
    """The last name of a path or an address, for a model: no folders, no query, no fragment (review L5).
    A path can have / or \\ and spaces. An address with no path is its host."""
    if SCHEME.match(locator):
        parts = urlsplit(locator)
        path = unquote(parts.path).rstrip("/\\")
        if not path:
            return parts.hostname or "an address"
        name = re.split(r"[\\/]", path)[-1]
        # Encoded query strings, fragments, control characters and nested escapes are ambiguous.
        if not path.isprintable() or re.search(r"[?#]|%[0-9A-Fa-f]{2}", path):
            return "Document"
        return name
    return re.split(r"[\\/]", locator.rstrip("/\\"))[-1] or locator


class ItemFailed(Exception):
    """One item that could not be done. retry: try again later. review: it changed since Start. after: go on with it
    after so many seconds, however often: its kind counts. skipped: it is no longer wanted."""

    def __init__(self, reason: str, code: str = "failed", retry: bool = False, review: bool = False,
                 worker_stopped: bool = False, after: float | None = None, skipped: bool = False) -> None:
        super().__init__(reason)
        self.reason, self.code, self.retry, self.review, self.worker_stopped = reason, code, retry, review, worker_stopped
        self.after, self.skipped = after, skipped


@dataclass
class Item:
    job_no: int
    ordinal: int
    operation_id: str
    generation: int
    attempts: int
    session_id: str | None
    stopped: threading.Event = field(default_factory=threading.Event)
    # Held while the item changes something outside itself: an upload, a binding, a version (Jobs.side_effect).
    gate: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class Kind:
    name: str
    # "Add to the library", and what its items are: ("file", "files").
    title: str
    items: tuple[str, str]
    # Runs in a thread: adds the items of the job (add_item), and fails it with an AppError.
    plan: Callable[["Jobs", int], None]
    # Runs in a thread: does one item, and returns nothing or raises ItemFailed.
    run: Callable[["Jobs", Item], None] | None
    # The lane of an item (LANES), as an SQL expression over i, its row in job_items: the runner can then look for the
    # items of the lanes that are free, however many wait for the others.
    lane: str = "'default'"
    # Instead of run, for the lane model: does one item in the event loop of the jobs. It must not block: work on this
    # computer goes through Jobs.local, and each request to a model through Jobs.slots.
    run_async: Callable[["Jobs", Item], Awaitable[None]] | None = None
    # The server that a model item asks, so that no more items start than it takes. None for no server.
    endpoint: Callable[[sqlite3.Connection, int, int], Endpoint | None] = lambda db, job_no, ordinal: None
    # The most seconds that a model item takes in all, before it fails.
    deadline: float = DEADLINE
    # False while an item waits for another item of its job, such as a copy of a file for its first copy.
    ready: Callable[[sqlite3.Connection, int, int], bool] = lambda db, job_no, ordinal: True
    # When an item ended or a job goes on, in the same transaction and before the job is looked at: ends items that can
    # never be ready, so that no job waits for ever.
    settle: Callable[[sqlite3.Connection, int], None] | None = None
    # What the overview shows besides the counts, for the API and the model.
    overview: Callable[[sqlite3.Connection, int], dict[str, Any]] = lambda db, job_no: {}
    # Ends an item that runs, such as by ending the worker. Called from another thread.
    stop: Callable[[Item], None] = lambda item: None
    # The worker that does an item, for its attempt: app, app_models or service.
    worker: Callable[[sqlite3.Connection, int, int], str] = lambda db, job_no, ordinal: "app"
    # True when a dry run must not wait for Start.
    dry_run: Callable[[sqlite3.Connection, int], bool] = lambda db, job_no: False
    # What the list of items shows of each item of a page: {ordinal: {"label": …, "name": …, "detail": …}}.
    describe_items: Callable[[sqlite3.Connection, int, list[int]], dict[int, dict[str, Any]]] | None = None
    # Run in the same transaction as Retry, before the review reasons are cleared.
    before_retry: Callable[[sqlite3.Connection, int], None] | None = None
    # Restore an interrupted item's result from a durable publication receipt, if complete.
    restore_result: Callable[[sqlite3.Connection, sqlite3.Row], bool] | None = None
    # A change of what the overview selects, such as a format check box: returns the new revision (change_overview).
    select: Callable[["Jobs", int, Any], int] | None = None
    # What a name for people is made from, when the scan ends (job_names.py), or None for no name.
    name_facts: Callable[[sqlite3.Connection, int], dict[str, Any] | None] | None = None
    # How far a job is, for its progress bar: {"unit", "done", "total", "seconds_left", "current"}, or None to count
    # the items.
    progress: Callable[[sqlite3.Connection, int], dict[str, Any] | None] | None = None
    # Before Start, outside its transaction: returns what checks in the transaction that the overview still holds.
    starting: Callable[[int], Callable[[sqlite3.Connection], None]] | None = None
    # The same before Resume and Retry, with the states of the items to run again and what the user approved.
    resuming: Callable[[int, tuple[str, ...], Any], Callable[[sqlite3.Connection], None]] | None = None
    # What Retry would run again and at most send, for its button. Kinds that have it approve no other Retry.
    retry_offer: Callable[[sqlite3.Connection, int], dict[str, Any] | None] | None = None
    # Looks up again what an overview is about, for a new overview (Jobs.look_again).
    look_again: Callable[[sqlite3.Connection, int], None] | None = None
    # At start, in the transaction of recover: what the kind has of its own to repair.
    recover: Callable[[sqlite3.Connection], None] | None = None
    # The user must have seen the overview itself before Start: a name and a count are not enough.
    look_first: bool = False


@dataclass
class Running:
    item: Item
    kind: Kind
    lane: str
    endpoint: Endpoint | None = None
    # The task of a model item, to cancel it.
    task: asyncio.Task[None] | None = None
    # The parts of a model item that wait (Jobs.together), how many agents it has besides its own, and how many of
    # these have not begun yet. help starts a part with an agent that it got. Changed with Jobs.crew held.
    parts: deque[Any] = field(default_factory=deque)
    helpers: int = 0
    granted: int = 0
    help: Callable[[], None] | None = None


def later(delta: timedelta) -> str:
    return (datetime.now(UTC) + delta).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def add_item(db: sqlite3.Connection, job_no: int, ordinal: int, state: str = "planned", reason: str | None = None,
             code: str | None = None) -> None:
    """In a plan's transaction: one item, planned (to do after Start) or skipped (with the reason, and a code that
    the overview counts by)."""
    if state not in ("planned", "skipped"):
        raise ValueError(state)
    db.execute(
        "INSERT INTO job_items (job_no, ordinal, state, operation_id, reason, error_code, updated) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)", (job_no, ordinal, state, str(uuid4()), reason, code, now()),
    )


def change_job(db: sqlite3.Connection, job_no: int, **values: Any) -> None:
    names = ", ".join(f"{name} = ?" for name in values)
    db.execute(f"UPDATE jobs SET {names}, updated = ? WHERE job_no = ?", (*values.values(), now(), job_no))
    pages.raise_revision(db, "jobs")


class Jobs:
    def __init__(self, catalogue: Catalogue, kinds: list[Kind], speed: Callable[[], Speed] = default_speed,
                 namer: Callable[[dict[str, Any]], str] | None = None, slots: Slots | None = None) -> None:
        self.catalogue = catalogue
        # Names a job for people from its facts (job_names.name_for), or None for no names.
        self.namer = namer
        self.kinds = {kind.name: kind for kind in kinds}
        # The settings, asked for again and again, and what they are now.
        self.speed_now = speed
        self.speed = speed()
        self.pool = LocalPool(self.speed.threads)
        self.conversions = ThreadPoolExecutor(max_workers=sum(CONVERSIONS.values()), thread_name_prefix="job-convert")
        # Whose turn it is at each model server.
        self.slots = slots or Slots()
        self.slots.set_agents(self.speed.agents)
        # The event loop of the model items, in a thread of its own, and their HTTP client.
        self.loop = asyncio.new_event_loop()
        # For looking up the names of servers and recording what ended: never the loop's own pool of many threads.
        self.loop.set_default_executor(ThreadPoolExecutor(2, thread_name_prefix="job-records"))
        self.loop_thread: threading.Thread | None = None
        self.client: httpx.AsyncClient | None = None
        # What runs now, by job and ordinal; and the scans by job.
        self.running: dict[tuple[int, int], Running] = {}
        self.scanning: set[int] = set()
        # Held while the parts and the helpers of a model item change, which two threads do.
        self.crew = threading.Lock()
        # Why items of a job wait, by job, as the runner last saw it.
        self.waiting: dict[int, str] = {}
        self.changed = threading.Condition()
        # Something changed since the runner last looked for items, and when it looked.
        self.look = True
        self.looked = 0.0
        self.closing = False
        self.thread: threading.Thread | None = None

    # The runner

    def start_runner(self) -> None:
        """Recovers what a crash or a restart stopped, and starts the runner thread."""
        self.recover()
        # The jobs from before names, the latest first: those that a list shows.
        with self.catalogue.reading() as db:
            unnamed = [row[0] for row in db.execute(
                "SELECT job_no FROM jobs WHERE name IS NULL AND state NOT IN ('scanning', 'failed', 'cancelled') "
                "ORDER BY job_no DESC LIMIT ?", (NAME_AT_START,))]
        for job_no in unnamed:
            self.name_later(job_no)
        self.loop_thread = threading.Thread(target=self.run_loop, name="job-agents", daemon=True)
        self.loop_thread.start()
        self.thread = threading.Thread(target=self.run_forever, name="job-runner", daemon=True)
        self.thread.start()

    def run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def close(self) -> None:
        """Ends what runs. Its items are given out again at the next start (recover)."""
        with self.changed:
            if self.closing:
                return
            self.closing = True
            self.changed.notify_all()
        # The runner first, so that nothing starts after this.
        if self.thread:
            self.thread.join(10)
        self.end_items(list(self.running.values()))
        if self.loop_thread:
            try:
                asyncio.run_coroutine_threadsafe(self.end_loop(), self.loop).result(20)
            except TimeoutError:
                print("Some items of jobs did not end in time.", file=sys.stderr)
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.loop_thread.join(5)
        if not self.loop.is_running():
            self.loop.close()
        self.conversions.shutdown(wait=True, cancel_futures=True)
        self.pool.close()

    async def end_loop(self) -> None:
        tasks = [running.task for running in list(self.running.values()) if running.task]
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.client:
            await self.client.aclose()
        await self.loop.shutdown_default_executor()

    def end_items(self, running: list[Running]) -> None:
        """Tells items that run to end: a conversion by ending its worker, a model item by cancelling its request."""
        for each in running:
            each.item.stopped.set()
            if each.kind.run_async:
                self.loop.call_soon_threadsafe(self.cancel_task, each)
            each.kind.stop(each.item)

    @staticmethod
    def cancel_task(running: Running) -> None:
        if running.task:
            running.task.cancel()

    def wake(self) -> None:
        with self.changed:
            self.look = True
            self.changed.notify_all()

    def run_forever(self) -> None:
        while not self.closing:
            try:
                self.adjust()
                self.expire()
                self.extend_leases()
                given = self.give_out()
            except Exception as error:  # noqa: BLE001 - a fault must not end the runner: no job would run again.
                print(f"The job runner had an error: {type(error).__name__}: {error}", file=sys.stderr)
                given = False
            with self.changed:
                if not given and not self.look and not self.closing:
                    self.changed.wait(0.5)

    def adjust(self) -> None:
        """Takes over new settings, also from a file that was changed by hand."""
        speed = self.speed_now()
        if speed != self.speed:
            self.speed = speed
            self.pool.resize(speed.threads)
            self.slots.set_agents(speed.agents)
            self.wake()

    def give_out(self) -> bool:
        """Starts scans and items, as far as the limits allow. True when it started something."""
        with self.changed:
            if not self.look and time.monotonic() - self.looked < LOOK_EVERY:
                return False
            self.look, self.looked = False, time.monotonic()
        started = False
        with self.catalogue.reading() as db:
            scans = [row[0] for row in db.execute("SELECT job_no FROM jobs WHERE state = 'scanning' ORDER BY job_no")]
        for job_no in scans:
            if job_no not in self.scanning and self.pool.free(scan=True):
                self.scanning.add(job_no)
                self.pool.submit(self.scan, job_no, scan=True)
                started = True
        # Looked for while others can write, and taken in one short transaction.
        found = self.runnable()
        if self.closing:
            return started
        if not found:
            return self.give_help() or started
        try:
            taken = self.catalogue.write(lambda db: [running for each in found if (running := self.claim(db, *each))])
        except BaseException:
            for job_no, ordinal, *_ in found:
                self.running.pop((job_no, ordinal), None)
            raise
        for running in taken:
            if running.lane == "model":
                asyncio.run_coroutine_threadsafe(self.do_async(running), self.loop)
            elif running.lane == "default":
                self.pool.submit(self.do, running)
            else:
                self.conversions.submit(self.do, running)
        return self.give_help() or started or bool(taken)

    def give_help(self) -> bool:
        """Gives the agents that no item needs to items with parts that can be done at the same time, in turn to the one
        that has the fewest. Each is given for one part, so that an item that waits is never kept waiting for long."""
        free, given = self.free_lanes()["model"], False
        asked = self.asked_now()
        while free > 0:
            with self.crew:
                wanting = [each for each in list(self.running.values()) if each.help and len(each.parts) > each.granted
                           and not each.item.stopped.is_set() and not (each.endpoint and (
                               self.slots.pause(each.endpoint) or asked.get(each.endpoint.key, 0) >= self.slots.limit(each.endpoint)))]
                if not wanting:
                    break
                chosen = min(wanting, key=lambda each: (each.helpers, each.item.job_no, each.item.ordinal))
                chosen.helpers += 1
                chosen.granted += 1
                help_ = chosen.help
            if chosen.endpoint:
                asked[chosen.endpoint.key] = asked.get(chosen.endpoint.key, 0) + 1
            free, given = free - 1, True
            self.loop.call_soon_threadsafe(help_)
        return given

    def asked_now(self) -> dict[str, int]:
        """How many agents work with each server now."""
        asked: dict[str, int] = {}
        for each in list(self.running.values()):
            if each.endpoint:
                asked[each.endpoint.key] = asked.get(each.endpoint.key, 0) + 1 + each.helpers
        return asked

    def free_lanes(self) -> dict[str, int]:
        """How many more items each lane takes now. Fewer than none, after a limit was lowered, is none."""
        busy = dict.fromkeys(LANES, 0)
        for running in list(self.running.values()):
            busy[running.lane] += 1 + running.helpers
        free = {lane: limit - busy[lane] for lane, limit in CONVERSIONS.items()}
        return {**free, "default": self.pool.free(), "model": max(0, self.speed.agents - busy["model"])}

    def runnable(self) -> list[tuple[int, int, str, Endpoint | None]]:
        """The items to start now: in turn from the job that runs the fewest, the oldest first."""
        free, asked, running = self.free_lanes(), self.asked_now(), {}
        for (job_no, _), each in list(self.running.items()):
            running[job_no] = running.get(job_no, 0) + 1 + each.helpers
        self.waiting = {}
        found: list[tuple[int, int, str, Endpoint | None]] = []
        with self.catalogue.reading() as db:
            queues = {job_no: self.candidates(db, job_no, self.kinds[kind], free, asked) for job_no, kind in db.execute(
                "SELECT job_no, kind FROM jobs WHERE state = 'running' ORDER BY job_no") if kind in self.kinds}
            while queues:
                job_no = min(queues, key=lambda number: (running.get(number, 0), number))
                item = next(queues[job_no], None)
                if item is None:
                    del queues[job_no]
                    continue
                _, _, lane, endpoint = item
                free[lane] -= 1
                if endpoint:
                    asked[endpoint.key] = asked.get(endpoint.key, 0) + 1
                running[job_no] = running.get(job_no, 0) + 1
                found.append(item)
        return found

    def candidates(self, db: sqlite3.Connection, job_no: int, kind: Kind, free: dict[str, int],
                   asked: dict[str, int]) -> Iterator[tuple[int, int, str, Endpoint | None]]:
        """The items of a job that can run now, in their order. free and asked change between two items."""
        after = 0
        while lanes := [lane for lane, count in free.items() if count > 0]:
            rows = db.execute(f"""
                SELECT i.ordinal, {kind.lane} AS lane FROM job_items i
                WHERE i.job_no = ? AND i.ordinal > ? AND lane IN ({", ".join("?" for _ in lanes)})
                  AND (i.state = 'waiting' OR (i.state = 'retry_wait' AND i.retry_at <= ?))
                ORDER BY i.ordinal LIMIT {LOOK_AT}""", (job_no, after, *lanes, now())).fetchall()
            for ordinal, lane in rows:
                after = ordinal
                if free[lane] <= 0:
                    break  # Look again, without this lane.
                if (job_no, ordinal) in self.running or not kind.ready(db, job_no, ordinal):
                    continue
                endpoint = kind.endpoint(db, job_no, ordinal) if lane == "model" else None
                if endpoint and (pause := self.slots.pause(endpoint)):
                    self.waiting[job_no] = f"{endpoint.name} asked to wait {round(pause) or 1} s."
                    continue
                if endpoint and asked.get(endpoint.key, 0) >= self.slots.limit(endpoint):
                    self.waiting[job_no] = f"{endpoint.name} takes {self.slots.limit(endpoint)} at a time."
                    continue
                yield job_no, ordinal, lane, endpoint
            else:
                if len(rows) < LOOK_AT:
                    break
        full = [lane for lane, count in free.items() if count <= 0]
        if full and job_no not in self.waiting:
            row = db.execute(f"""
                SELECT {kind.lane} AS lane FROM job_items i WHERE i.job_no = ? AND lane IN ({", ".join("?" for _ in full)})
                  AND i.state IN ('waiting', 'retry_wait') LIMIT 1""", (job_no, *full)).fetchone()
            if row:
                self.waiting[job_no] = {
                    "model": f"All {self.speed.agents} concurrent model tasks are busy.",
                    "default": f"All {self.speed.threads} threads are busy.",
                }.get(row[0], "Other files are being converted.")

    def claim(self, db: sqlite3.Connection, job_no: int, ordinal: int, lane: str,
              endpoint: Endpoint | None) -> Running | None:
        """Takes an item, unless its job was stopped since it was found. It is in running before Stop can look for it,
        as both write in turn."""
        stamp = now()
        row = db.execute(
            "UPDATE job_items SET state = 'running', generation = generation + 1, attempts = attempts + 1, "
            "lease_until = ?, retry_at = NULL, updated = ? WHERE job_no = ? AND ordinal = ? "
            "AND state IN ('waiting', 'retry_wait') "
            "AND (SELECT state FROM jobs WHERE jobs.job_no = job_items.job_no) = 'running' "
            "RETURNING operation_id, generation, attempts", (later(LEASE), stamp, job_no, ordinal),
        ).fetchone()
        if not row:
            return None
        job = db.execute("SELECT kind, session_id FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
        kind = self.kinds[job["kind"]]
        db.execute(
            "INSERT INTO job_attempts (job_no, ordinal, generation, started, worker) VALUES (?, ?, ?, ?, ?)",
            (job_no, ordinal, row["generation"], stamp, kind.worker(db, job_no, ordinal)),
        )
        item = Item(job_no, ordinal, row["operation_id"], row["generation"], row["attempts"], job["session_id"])
        running = self.running[job_no, ordinal] = Running(item, kind, lane, endpoint)
        return running

    def do(self, running: Running) -> None:
        """One item, in a thread."""
        outcome, failure = "done", None
        try:
            running.kind.run(self, running.item)
        except Exception as error:  # noqa: BLE001 - a fault in the kind: the item fails, the runner goes on.
            outcome, failure = "failed", self.failure_of(error)
        self.ended(running, outcome, failure)

    @staticmethod
    def failure_of(error: Exception) -> ItemFailed:
        return error if isinstance(error, ItemFailed) else \
            ItemFailed(f"{type(error).__name__}: {str(error)[:300]}", "error")

    def ended(self, running: Running, outcome: str, failure: ItemFailed | None) -> None:
        item = running.item
        try:
            self.catalogue.write(lambda db: self.finish_item(db, item, outcome, failure))
        finally:
            self.running.pop((item.job_no, item.ordinal), None)
            self.wake()

    # Items that ask a model, in the event loop

    async def do_async(self, running: Running) -> None:
        outcome, failure = "done", None
        # Known only once it runs: a task that is cancelled before that would never come to its end below.
        running.task = asyncio.current_task()
        try:
            if running.item.stopped.is_set():
                raise asyncio.CancelledError
            try:
                if self.client is None:
                    # Its own client: no redirects, so that a document goes only to the server that was approved. The
                    # places of the servers limit its connections. Made here, so that a failure ends the item.
                    self.client = httpx.AsyncClient(follow_redirects=False, timeout=60.0, limits=httpx.Limits(
                        max_connections=None, max_keepalive_connections=32))
                async with asyncio.timeout(running.kind.deadline) as limit:
                    await running.kind.run_async(self, running.item)
            except TimeoutError:
                if not limit.expired():
                    raise
                raise ItemFailed(f"It took longer than {round(running.kind.deadline / 60) or 1} min.", "deadline") from None
        except asyncio.CancelledError:
            outcome, failure = "failed", ItemFailed("Stopped.", "stopped")
        except Exception as error:  # noqa: BLE001 - as in do.
            outcome, failure = "failed", self.failure_of(error)
        # Not in the threads of /settings: they can all be busy. A Stop that comes now must not cancel this: the job would
        # never hear that the item ended.
        await asyncio.shield(self.loop.run_in_executor(None, self.ended, running, outcome, failure))

    async def together(self, item: Item, parts: Sequence[Callable[[], Awaitable[None]]]) -> None:
        """Does parts of a model item, several at the same time: one after the other with the agent of the item, and
        more with agents that are free (give_help). When one raises, no other begins, and those that run end first, so
        that no answer is lost."""
        running, waiting = self.running[item.job_no, item.ordinal], deque(parts)
        tasks: set[asyncio.Task[None]] = set()
        failures: list[Exception] = []
        ended = False

        async def one(part: Callable[[], Awaitable[None]]) -> None:
            try:
                await part()
            except Exception as error:  # noqa: BLE001 - raised below, when the others have ended.
                failures.append(error)
                waiting.clear()

        async def own() -> None:
            while waiting:
                await one(waiting.popleft())

        def give_back(_task: Any = None) -> None:
            with self.crew:
                running.helpers -= 1
            self.wake()

        def help_() -> None:
            with self.crew:
                running.granted -= 1
            if ended or not waiting:
                give_back()
                return
            task = asyncio.create_task(one(waiting.popleft()))
            task.add_done_callback(give_back)
            tasks.add(task)

        with self.crew:
            running.parts, running.help = waiting, help_
        self.wake()
        tasks.add(asyncio.create_task(own()))
        try:
            while tasks:  # A helper adds its own.
                tasks -= (await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED))[0]
        finally:
            ended = True
            with self.crew:
                running.parts, running.help = deque(), None
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        if failures:
            # What ends the item for good says more than what is only asked for again later.
            raise next((error for error in failures if not (isinstance(error, ItemFailed) and error.after is not None)), failures[0])

    async def record(self, change: Callable[..., Any], *values: Any) -> Any:
        """A short change or look in the catalogue for a model item, outside the event loop and the threads of
        /settings. It ends before the item does, also when that is told to stop meanwhile."""
        future = self.loop.run_in_executor(None, change, *values)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            if not future.done():
                await asyncio.wait([future])
                future.exception()
            raise

    async def local(self, work: Callable[..., Any], *values: Any) -> Any:
        """Work of a model item on this computer, such as reading a document: in the threads of /settings."""
        return await asyncio.wrap_future(self.pool.submit(work, *values))

    def activity(self) -> dict[str, Any]:
        """What runs now, with the limits, for /settings."""
        running = list(self.running.values())
        servers: dict[str, dict[str, Any]] = {}
        for each in running:
            if each.endpoint:
                server = servers.setdefault(each.endpoint.key, {
                    "name": each.endpoint.name, "active": 0, "limit": self.slots.limit(each.endpoint)})
                server["active"] += 1 + each.helpers
        return {
            "threads": {"active": self.pool.active(), "limit": self.speed.threads},
            "agents": {"active": sum(1 + each.helpers for each in running if each.lane == "model"), "limit": self.speed.agents},
            "conversions": sum(each.lane in CONVERSIONS for each in running),
            "servers": list(servers.values()),
            "waiting": [{"job": job_no, "reason": reason} for job_no, reason in sorted(self.waiting.items())],
        }

    def finish_item(self, db: sqlite3.Connection, item: Item, outcome: str, failure: ItemFailed | None) -> None:
        row = db.execute("SELECT state, generation, attempts FROM job_items WHERE job_no = ? AND ordinal = ?",
                         (item.job_no, item.ordinal)).fetchone()
        job_state = db.execute("SELECT state FROM jobs WHERE job_no = ?", (item.job_no,)).fetchone()[0]
        if row["generation"] != item.generation:
            return  # Given out again since: this answer is old.
        if outcome != "done" and self.closing and job_state == "running":
            # The app ends, not the job: recover() gives the item out again, and this try doesn't count.
            db.execute("UPDATE job_items SET attempts = attempts - 1 WHERE job_no = ? AND ordinal = ?",
                       (item.job_no, item.ordinal))
            return
        if outcome == "done":
            state, reason, code = "done", None, None
        elif job_state == "stopped" or item.stopped.is_set():
            state, reason, code = "stopped", "Stopped.", "stopped"
        elif failure.skipped:
            state, reason, code = "skipped", failure.reason, failure.code
        elif failure.after is not None:
            state, reason, code = "retry_wait", failure.reason, failure.code
        elif failure.review:
            state, reason, code = "needs_review", failure.reason, failure.code
        elif failure.worker_stopped and row["attempts"] < MAX_WORKER_STOPS:
            state, reason, code = "retry_wait", failure.reason, failure.code
        elif failure.retry and row["attempts"] < MAX_TRIES:
            state, reason, code = "retry_wait", failure.reason, failure.code
        else:
            state, reason, code = "failed", failure.reason, failure.code
        retry_at = later(timedelta(seconds=failure.after if failure.after is not None else
                                   0 if failure.worker_stopped else 60 * row["attempts"])) \
            if state == "retry_wait" else None
        db.execute(
            "UPDATE job_items SET state = ?, reason = ?, error_code = ?, retry_at = ?, lease_until = NULL, updated = ? "
            "WHERE job_no = ? AND ordinal = ?", (state, reason, code, retry_at, now(), item.job_no, item.ordinal),
        )
        db.execute(
            "UPDATE job_attempts SET ended = ?, outcome = ?, message = ? WHERE job_no = ? AND ordinal = ? AND generation = ?",
            (now(), "done" if state == "done" else "stopped" if state in ("stopped", "skipped") else "failed", reason,
             item.job_no, item.ordinal, item.generation),
        )
        self.end_if_finished(db, item.job_no)

    def end_if_finished(self, db: sqlite3.Connection, job_no: int) -> None:
        state, kind = db.execute("SELECT state, kind FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
        if (known := self.kinds.get(kind)) and known.settle:
            known.settle(db, job_no)
        if state != "running":
            pages.raise_revision(db, "jobs")
            return
        counts = dict(db.execute("SELECT state, count(*) FROM job_items WHERE job_no = ? GROUP BY state", (job_no,)))
        if any(counts.get(open_state) for open_state in OPEN_ITEMS):
            pages.raise_revision(db, "jobs")
            return
        failed = counts.get("failed", 0) + counts.get("needs_review", 0)
        done = counts.get("done", 0)
        final = "done" if not failed else "failed" if not done else "done_with_errors"
        change_job(db, job_no, state=final, ended=now())

    def scan(self, job_no: int) -> None:
        try:
            with self.catalogue.reading() as db:
                kind_name, state = db.execute("SELECT kind, state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
            # give_out() may give out a scan that has just ended: its job is no longer scanning, and is left alone.
            if state != "scanning":
                return
            kind = self.kinds[kind_name]
            kind.plan(self, job_no)

            def done(db: sqlite3.Connection) -> None:
                if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] != "scanning":
                    return  # Cancelled during the scan.
                planned = db.execute("SELECT count(*) FROM job_items WHERE job_no = ? AND state = 'planned'",
                                     (job_no,)).fetchone()[0]
                # A lane that doesn't exist would never be free: the job would wait for ever.
                unknown = {row[0] for row in db.execute(
                    f"SELECT DISTINCT {kind.lane} FROM job_items i WHERE i.job_no = ? AND i.state = 'planned'",
                    (job_no,))} - set(LANES)
                if unknown or (kind.run_async is None) != (kind.lane != "'model'"):
                    raise AppError(f"This kind of job has a lane that can't run: {kind.name}.")
                if kind.dry_run(db, job_no):
                    change_job(db, job_no, state="dry_run", ended=now())
                elif not planned:
                    change_job(db, job_no, state="done", ended=now(), message="Nothing to do.")
                else:
                    change_job(db, job_no, state="waiting_for_start", expires=later(WAIT_FOR_START))

            self.catalogue.write(done)
            self.name_later(job_no)
        except Exception as error:
            message = str(error) if isinstance(error, AppError) else f"The scan failed: {type(error).__name__}: {error}"

            def failed(db: sqlite3.Connection) -> None:
                # Only a job that is still scanning: one that was cancelled, or scanned already, keeps its state.
                if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] == "scanning":
                    change_job(db, job_no, state="failed", ended=now(), message=message[:500])

            self.catalogue.write(failed)
        finally:
            self.scanning.discard(job_no)
            self.wake()

    def name_later(self, job_no: int) -> None:
        """Gives a job a name for people, in a thread of its own: a model may take seconds. A job keeps a name that
        it has."""
        if not self.namer:
            return

        def name() -> None:
            try:
                with self.catalogue.reading() as db:
                    row = db.execute("SELECT kind, name, state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
                    kind = self.kinds.get(row["kind"]) if row and row["name"] is None else None
                    found = kind.name_facts(db, job_no) if kind and kind.name_facts else None
                if not found:
                    return
                # A dry run is only looked at: its names go to no model (implementation review 1).
                named = self.namer({**found, "dry_run": row["state"] == "dry_run"})

                def save(db: sqlite3.Connection) -> None:
                    db.execute("UPDATE jobs SET name = ? WHERE job_no = ? AND name IS NULL", (named, job_no))
                    pages.raise_revision(db, "jobs")

                self.catalogue.write(save)
            except Exception:  # noqa: BLE001 - a name is a nicety: the job works without one.
                pass

        threading.Thread(target=name, name=f"job-name-{job_no}", daemon=True).start()

    def expire(self) -> None:
        def change(db: sqlite3.Connection) -> None:
            for (job_no,) in db.execute(
                    "SELECT job_no FROM jobs WHERE state = 'waiting_for_start' AND expires < ?", (now(),)).fetchall():
                change_job(db, job_no, state="cancelled", ended=now(), message="Not started within 24 hours.")

        self.catalogue.write(change)

    def extend_leases(self) -> None:
        running = list(self.running)
        if running:
            self.catalogue.write(lambda db: db.executemany(
                "UPDATE job_items SET lease_until = ? WHERE job_no = ? AND ordinal = ? AND state = 'running'",
                [(later(LEASE), job_no, ordinal) for job_no, ordinal in running]))

    def recover(self) -> None:
        """At start: items that ran when the app stopped are given out again; scans start again."""
        def change(db: sqlite3.Connection) -> None:
            stamp = now()
            db.execute(
                "UPDATE job_attempts SET ended = ?, outcome = 'lost', message = 'The app stopped.' "
                "WHERE ended IS NULL", (stamp,))
            # Also repair waiting items left under a stopped parent by older recovery code.
            interrupted = db.execute("""
                SELECT i.job_no, i.ordinal, i.operation_id, j.kind, j.state AS parent
                FROM job_items i JOIN jobs j USING (job_no)
                WHERE i.state = 'running' OR (j.state = 'stopped' AND i.state IN ('waiting', 'retry_wait'))
            """).fetchall()
            completed = set()
            for row in interrupted:
                kind = self.kinds.get(row["kind"])
                if kind and kind.restore_result and kind.restore_result(db, row):
                    state = "done"
                    completed.add(row["job_no"])
                else:
                    state = "stopped" if row["parent"] == "stopped" else "waiting"
                db.execute("UPDATE job_items SET state = ?, lease_until = NULL, retry_at = NULL, "
                           "reason = NULL, error_code = NULL, updated = ? "
                           "WHERE job_no = ? AND ordinal = ?", (state, stamp, row["job_no"], row["ordinal"]))
            for number in completed:
                self.end_if_finished(db, number)
            for kind in self.kinds.values():
                if kind.recover:
                    kind.recover(db)
            for (job_no,) in db.execute("SELECT job_no FROM jobs WHERE state = 'scanning'").fetchall():
                self.forget_scan(db, job_no)
            pages.raise_revision(db, "jobs")

        self.catalogue.write(change)

    def forget_scan(self, db: sqlite3.Connection, job_no: int) -> None:
        """The scan starts from the beginning: what it found before is forgotten."""
        for table in self.kind_tables(db, job_no):
            db.execute(f"DELETE FROM {table} WHERE job_no = ?", (job_no,))
        db.execute("DELETE FROM job_items WHERE job_no = ?", (job_no,))

    def kind_tables(self, db: sqlite3.Connection, job_no: int) -> list[str]:
        """The tables of a kind that hold one row for each item: <kind>_items, if it exists."""
        kind = db.execute("SELECT kind FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0]
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (f"{kind}_items",)).fetchone()
        return [f"{kind}_items"] if exists else []

    # Asking for work, and changing it

    def create(self, kind: str, title: str, session_id: str | None = None,
               setup: Callable[[sqlite3.Connection, int], None] | None = None) -> int:
        """A new job, in scanning. setup writes the request of the kind (such as its paths) in the same transaction."""
        if kind not in self.kinds:
            raise AppError(f"Unknown kind of job: {kind}.")

        def change(db: sqlite3.Connection) -> int:
            stamp = now()
            job_no = db.execute(
                "INSERT INTO jobs (job_id, kind, state, title, session_id, created, updated, revision) "
                "VALUES (?, ?, 'scanning', ?, ?, ?, ?, 1) RETURNING job_no",
                (str(uuid4()), kind, title, session_id, stamp, stamp),
            ).fetchone()[0]
            if setup:
                setup(db, job_no)
            pages.raise_revision(db, "jobs")
            return job_no

        job_no = self.catalogue.write(change)
        self.wake()
        return job_no

    def find(self, reference: Any) -> int:
        """The number of the job that a reference names: its number (12 or "#12"), its UUID, or the first 8 or more
        characters of its UUID, when no other job starts with them."""
        if type(reference) is int:
            return reference
        text = str(reference).strip().lower() if isinstance(reference, str) else ""
        if NUMBER.fullmatch(text):
            return int(text.lstrip("#"))
        if not ID_START.fullmatch(text):
            raise AppError("Give the number of a job, such as 12, or its UUID, or its first 8 characters.")
        with self.catalogue.reading() as db:
            found = [row[0] for row in db.execute(
                "SELECT job_no FROM jobs WHERE job_id >= ? AND job_id < ? LIMIT 2", (text, text + "~"))]
        if not found:
            raise AppError(f"There is no job {text}.")
        if len(found) > 1:
            raise AppError(f"More than one job starts with {text}: give more of its UUID, or its number.")
        return found[0]

    def job_row(self, db: sqlite3.Connection, job_no: Any) -> sqlite3.Row:
        row = db.execute("SELECT * FROM jobs WHERE job_no = ?", (job_no,)).fetchone() if type(job_no) is int else None
        if not row:
            raise AppError(f"There is no job #{job_no}.")
        return row

    def change_overview(self, job_no: int, change: Callable[[sqlite3.Connection], None]) -> int:
        """A change of what the overview selects, before Start. Returns the new revision."""
        def run(db: sqlite3.Connection) -> int:
            if self.job_row(db, job_no)["state"] != "waiting_for_start":
                raise AppError(f"Job #{job_no} doesn't wait for Start any more.")
            change(db)
            db.execute("UPDATE jobs SET revision = revision + 1, updated = ? WHERE job_no = ?", (now(), job_no))
            pages.raise_revision(db, "jobs")
            return db.execute("SELECT revision FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0]

        return self.catalogue.write(run)

    def kind_of(self, job_no: Any) -> Kind | None:
        with self.catalogue.reading() as db:
            return self.kinds.get(self.job_row(db, job_no)["kind"])

    def look_again(self, job_no: int, revision: Any) -> None:
        """A new overview of a job that waits for Start, of what is there now. It needs another look, and Start."""
        kind = self.kind_of(job_no)
        if not kind or not kind.look_again:
            raise AppError(f"Job #{job_no} can't be looked at again. Cancel it, and ask for it again.")

        def change(db: sqlite3.Connection) -> None:
            job = self.job_row(db, job_no)
            if job["state"] != "waiting_for_start" or revision != job["revision"]:
                raise AppError(f"Job #{job_no} changed since it was shown. Look at it again.")
            self.forget_scan(db, job_no)
            kind.look_again(db, job_no)
            change_job(db, job_no, state="scanning", revision=job["revision"] + 1, expires=None, message=None)

        self.catalogue.write(change)
        self.wake()

    def start(self, job_no: int, revision: Any) -> None:
        kind = self.kind_of(job_no)
        check = kind.starting(job_no) if kind and kind.starting else None

        def change(db: sqlite3.Connection) -> None:
            job = self.job_row(db, job_no)
            if job["state"] != "waiting_for_start":
                raise AppError(f"Job #{job_no} can't start: it is {job['state'].replace('_', ' ')}.")
            if revision != job["revision"]:
                raise AppError("The overview changed since it was shown. Look at it again, then start.")
            if job["expires"] and job["expires"] < now():
                raise AppError(f"Job #{job_no} waited for Start for too long. Ask for it again.")
            if check:
                check(db)
            db.execute("UPDATE job_items SET state = 'waiting', updated = ? WHERE job_no = ? AND state = 'planned'",
                       (now(), job_no))
            change_job(db, job_no, state="running", started=now(), approved_revision=revision, expires=None)

        self.catalogue.write(change)
        self.wake()

    def cancel(self, job_no: int) -> None:
        def change(db: sqlite3.Connection) -> None:
            job = self.job_row(db, job_no)
            if job["state"] not in ("scanning", "waiting_for_start"):
                raise AppError(f"Job #{job_no} has started; stop it instead.")
            db.execute("UPDATE job_items SET state = 'skipped', reason = 'Cancelled.', updated = ? "
                       "WHERE job_no = ? AND state = 'planned'", (now(), job_no))
            change_job(db, job_no, state="cancelled", ended=now(), message="Cancelled.")

        self.catalogue.write(change)

    def stop(self, job_no: int) -> None:
        """Waiting items stop at once; running items are ended. What is done stays."""
        def change(db: sqlite3.Connection) -> None:
            job = self.job_row(db, job_no)
            if job["state"] != "running":
                raise AppError(f"Job #{job_no} doesn't run.")
            db.execute("UPDATE job_items SET state = 'stopped', reason = 'Stopped.', updated = ? "
                       "WHERE job_no = ? AND state IN ('waiting', 'retry_wait')", (now(), job_no))
            change_job(db, job_no, state="stopped", ended=now())

        self.catalogue.write(change)
        stopping = [running for (running_job, _), running in list(self.running.items()) if running_job == job_no]
        self.end_items(stopping)
        # A step that started before Stop ends first; no step starts after it (side_effect, review §20 L10).
        for running in stopping:
            with running.item.gate:
                pass
        self.wake()

    def halt(self, job_no: int, message: str) -> None:
        """Stops a job that can't go on, such as when its server is gone, with the reason. Requests that are on their
        way may still end; Resume goes on with the rest."""
        def change(db: sqlite3.Connection) -> None:
            if self.job_row(db, job_no)["state"] != "running":
                return
            db.execute("UPDATE job_items SET state = 'stopped', reason = 'Stopped.', error_code = 'stopped', "
                       "retry_at = NULL, updated = ? WHERE job_no = ? AND state IN ('waiting', 'retry_wait')",
                       (now(), job_no))
            change_job(db, job_no, state="stopped", ended=now(), message=message[:500])

        self.catalogue.write(change)
        self.wake()

    @contextmanager
    def side_effect(self, item: Item) -> Iterator[None]:
        """Around each step of an item that changes something outside it: an upload, a binding, a version, a
        collection. Stop takes the same lock, so either the step ends before Stop returns, or it does not start:
        the job must still run, and the item must still be this attempt."""
        with item.gate:
            with self.catalogue.reading() as db:
                row = db.execute("SELECT j.state, i.state, i.generation FROM jobs j JOIN job_items i USING (job_no) "
                                 "WHERE i.job_no = ? AND i.ordinal = ?", (item.job_no, item.ordinal)).fetchone()
            if item.stopped.is_set() or tuple(row) != ("running", "running", item.generation):
                raise ItemFailed("Stopped.", "stopped")
            yield

    def stopping(self, job_no: int) -> int:
        """How many items of a job were told to stop, and have not ended yet."""
        return sum(number == job_no and running.item.stopped.is_set() for (number, _), running in list(self.running.items()))

    def resume(self, job_no: int, states: tuple[str, ...] = ("stopped",), approval: Any = None) -> int:
        """Runs again the items in these states: stopped (resume) or failed (retry). Returns how many. approval: what
        the button said that Retry may do (Kind.retry_offer)."""
        kind = self.kind_of(job_no)
        check = kind.resuming(job_no, states, approval) if kind and kind.resuming else None
        # An item that is still ending would end as stopped in a job that runs again, and be left out.
        deadline = time.monotonic() + SETTLE
        while self.stopping(job_no):
            if time.monotonic() > deadline:
                raise AppError(f"Job #{job_no} is still stopping. Try again in a moment.")
            time.sleep(0.02)

        def change(db: sqlite3.Connection) -> int:
            job = self.job_row(db, job_no)
            if job["state"] in ("scanning", "waiting_for_start", "dry_run", "cancelled"):
                raise AppError(f"Job #{job_no} has not started.")
            if check:
                check(db)
            if "needs_review" in states and kind and kind.before_retry:
                kind.before_retry(db, job_no)
            marks = ", ".join("?" for _ in states)
            count = db.execute(
                f"UPDATE job_items SET state = 'waiting', reason = NULL, error_code = NULL, updated = ? "
                f"WHERE job_no = ? AND state IN ({marks})", (now(), job_no, *states)).rowcount
            if not count and job["state"] != "running":
                raise AppError(f"Job #{job_no} has no {' or '.join(states)} items.")
            if count:
                change_job(db, job_no, state="running", ended=None, message=None)
                if kind and kind.settle:
                    self.end_if_finished(db, job_no)
            return count

        count = self.catalogue.write(change)
        self.wake()
        return count

    def retry(self, job_no: int, approval: Any = None) -> int:
        kind = self.kind_of(job_no)
        # What was approved is requests for what failed. An item to review needs a decision, not another try.
        return self.resume(job_no, ("failed",) if kind and kind.retry_offer else ("failed", "needs_review"), approval)

    def hide_finished(self, kind: str | None = None) -> int:
        def change(db: sqlite3.Connection) -> int:
            marks = ", ".join("?" for _ in ENDED)
            condition, values = (" AND kind = ?", (kind,)) if kind else ("", ())
            count = db.execute(f"UPDATE jobs SET hidden = ? WHERE hidden IS NULL AND state IN ({marks}){condition}",
                               (now(), *ENDED, *values)).rowcount
            pages.raise_revision(db, "jobs")
            return count

        return self.catalogue.write(change)

    # Reading

    def described(self, db: sqlite3.Connection, job: sqlite3.Row) -> dict[str, Any]:
        kind = self.kinds.get(job["kind"])
        counts = dict(db.execute("SELECT state, count(*) FROM job_items WHERE job_no = ? GROUP BY state", (job["job_no"],)))
        seconds = db.execute(
            "SELECT avg((julianday(ended) - julianday(started)) * 86400), count(*) FROM job_attempts "
            "WHERE job_no = ? AND outcome = 'done'", (job["job_no"],)).fetchone()
        open_count = sum(counts.get(state, 0) for state in OPEN_ITEMS)
        at_once = self.speed.agents if kind and kind.run_async else CONVERSIONS["worker"]
        lanes = max(1, min(at_once, open_count)) if open_count else 1
        progress = kind.progress(db, job["job_no"]) if kind and kind.progress else None
        left = round(seconds[0] * open_count / lanes) if seconds[0] and open_count else None
        # A job that counts its steps knows its time, or says that it doesn't.
        if progress and progress["unit"] == "steps":
            left = progress["seconds_left"]
        return {
            "number": job["job_no"], "id": job["job_id"], "name": job["name"], "kind": job["kind"], "kind_title": kind.title if kind else job["kind"],
            "items_name": list(kind.items) if kind else ["item", "items"], "state": job["state"], "title": job["title"],
            "session": job["session_id"], "created": job["created"], "started": job["started"], "ended": job["ended"],
            "revision": job["revision"], "expires": job["expires"], "message": job["message"],
            "hidden": job["hidden"] is not None, "counts": counts, "stopping": self.stopping(job["job_no"]),
            "total": sum(count for state, count in counts.items() if state != "skipped"),
            "seconds_left": left, "progress": progress, "look_first": bool(kind and kind.look_first),
            "retry": kind.retry_offer(db, job["job_no"]) if kind and kind.retry_offer else None,
        }

    def read(self, job_no: Any) -> dict[str, Any]:
        with self.catalogue.reading() as db:
            job = self.job_row(db, job_no)
            kind = self.kinds.get(job["kind"])
            return {**self.described(db, job), "overview": kind.overview(db, job["job_no"]) if kind else {}}

    def list_page(self, kind: str | None = None, cursor: Any = None, limit: Any = None,
                  hidden: bool = False, state: Any = None) -> dict[str, Any]:
        """Jobs, newest first, a page at a time; or only those in one state, however many newer ones there are."""
        if state is not None and state not in STATES:
            raise AppError(f"The state of a job is one of {', '.join(STATES)}.")
        size, name = pages.page_size(limit), f"jobs:{kind or 'all'}:{state or 'any'}:{'hidden' if hidden else 'shown'}"
        after = pages.decode(cursor, name, ("job_no",)) if cursor else None
        conditions, values = ["1"], []
        if kind:
            conditions.append("kind = ?")
            values.append(kind)
        if state:
            conditions.append("state = ?")
            values.append(state)
        if not hidden:
            conditions.append("hidden IS NULL")
        if after:
            if not after["last"][0].isdigit():
                raise AppError("This list is out of date. Open it again.")
            conditions.append("job_no < ?")
            values.append(int(after["last"][0]))
        with self.catalogue.reading() as db:
            revision = pages.revision_of(db, "jobs")
            rows = db.execute(f"SELECT * FROM jobs WHERE {' AND '.join(conditions)} ORDER BY job_no DESC LIMIT ?",
                              (*values, size + 1)).fetchall()
            keys = [{"job_no": str(row["job_no"])} for row in rows]
            return {"jobs": [self.described(db, row) for row in rows[:size]],
                    **pages.page(keys, size, name, ("job_no",), revision, after)}

    def items_page(self, job_no: Any, state: str | None = None, cursor: Any = None, limit: Any = None,
                   describe: Callable[[sqlite3.Connection, int, list[int]], dict[int, dict[str, Any]]] | None = None,
                   ) -> dict[str, Any]:
        """The items of a job in their order, a page at a time, with what its kind tells of each."""
        size, name = pages.page_size(limit), f"job_items:{job_no}:{state or 'all'}"
        after = pages.decode(cursor, name, ("ordinal",)) if cursor else None
        conditions, values = ["job_no = ?"], [job_no]
        if state:
            conditions.append("state = ?")
            values.append(state)
        if after:
            if not after["last"][0].isdigit():
                raise AppError("This list is out of date. Open it again.")
            conditions.append("ordinal > ?")
            values.append(int(after["last"][0]))
        with self.catalogue.reading() as db:
            job = self.job_row(db, job_no)
            rows = db.execute(f"SELECT * FROM job_items WHERE {' AND '.join(conditions)} ORDER BY ordinal LIMIT ?",
                              (*values, size + 1)).fetchall()
            shown = rows[:size]
            details = describe(db, job["job_no"], [row["ordinal"] for row in shown]) if describe else {}
            keys = [{"ordinal": str(row["ordinal"])} for row in rows]
            return {
                "items": [{"ordinal": row["ordinal"], "state": row["state"], "reason": row["reason"],
                           "code": row["error_code"], "attempts": row["attempts"], **details.get(row["ordinal"], {})} for row in shown],
                # The items keep their order while their states change, so the pages never miss one.
                **pages.page(keys, size, name, ("ordinal",), "0", after),
            }

    def wait(self, job_no: int, states: tuple[str, ...] = ENDED + ("waiting_for_start",), seconds: float = 30) -> str:
        """For tests and the by-hand checks: waits until the job is in one of these states."""
        deadline = datetime.now(UTC) + timedelta(seconds=seconds)
        while datetime.now(UTC) < deadline:
            with self.catalogue.reading() as db:
                state = self.job_row(db, job_no)["state"]
            if state in states:
                return state
            with self.changed:
                self.changed.wait(0.05)
        raise TimeoutError(f"Job #{job_no} is still {state}.")
