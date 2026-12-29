"""The threads for the work of jobs on this computer, whose number can change while they work.

One place is kept for the scans that make an overview, so that a new job shows up while others work. Nothing is
queued without a limit: the runner gives work only when free() says so, and an item that waits for a model gives one
piece at a time.
"""

import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

MOST_SCANS = 2


class LocalPool:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.changed = threading.Condition()
        self.waiting: dict[bool, deque[tuple[Future, Callable[..., Any], tuple[Any, ...]]]] = {True: deque(), False: deque()}
        # How many work now, by whether they scan.
        self.busy = {True: 0, False: 0}
        self.threads: set[threading.Thread] = set()
        self.closing = False

    def places(self, scan: bool) -> int:
        return min(MOST_SCANS, self.limit - 1) if scan else self.limit - 1

    def free(self, scan: bool = False) -> int:
        """How much more work of this sort can start now."""
        with self.changed:
            own = self.places(scan) - self.busy[scan] - len(self.waiting[scan])
            return max(0, min(own, self.limit - sum(self.busy.values()) - sum(map(len, self.waiting.values()))))

    def active(self) -> int:
        with self.changed:
            return sum(self.busy.values())

    def submit(self, work: Callable[..., Any], *values: Any, scan: bool = False) -> Future:
        future: Future = Future()
        with self.changed:
            if self.closing:
                raise RuntimeError("The app is closing.")
            self.waiting[scan].append((future, work, values))
            self.grow()
            self.changed.notify()
        return future

    def resize(self, limit: int) -> None:
        """More places at once; fewer as the work that runs ends."""
        with self.changed:
            self.limit = limit
            self.grow()
            self.changed.notify_all()

    def grow(self) -> None:
        idle = len(self.threads) - sum(self.busy.values())
        for _ in range(min(self.limit - len(self.threads), sum(map(len, self.waiting.values())) - idle)):
            thread = threading.Thread(target=self.serve, name="job-local", daemon=True)
            self.threads.add(thread)
            thread.start()

    def next(self) -> bool | None:
        """Whether the next piece of work is a scan, or None when none can start."""
        if sum(self.busy.values()) >= self.limit:
            return None
        return next((scan for scan in (True, False) if self.waiting[scan] and self.busy[scan] < self.places(scan)), None)

    def serve(self) -> None:
        while True:
            with self.changed:
                while (scan := self.next()) is None:
                    if self.closing or len(self.threads) > self.limit:
                        self.threads.discard(threading.current_thread())
                        self.changed.notify_all()
                        return
                    self.changed.wait()
                future, work, values = self.waiting[scan].popleft()
                self.busy[scan] += 1
            try:
                if future.set_running_or_notify_cancel():
                    try:
                        result = work(*values)
                    except BaseException as error:  # noqa: BLE001 - who asked for the work gets it.
                        future.set_exception(error)
                    else:
                        future.set_result(result)
            finally:
                del future, work, values
                with self.changed:
                    self.busy[scan] -= 1
                    self.changed.notify_all()

    def close(self, seconds: float = 30) -> None:
        """Starts nothing more, and waits for the work that runs, but not for ever: its threads end with the app."""
        with self.changed:
            self.closing = True
            for queue in self.waiting.values():
                while queue:
                    queue.popleft()[0].cancel()
            self.changed.notify_all()
            deadline = time.monotonic() + seconds
            while self.threads and (left := deadline - time.monotonic()) > 0:
                self.changed.wait(left)
