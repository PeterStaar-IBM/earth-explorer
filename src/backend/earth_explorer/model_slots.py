"""Whose turn it is at a model server, for the chat and the jobs together.

A server on this computer mostly answers one request at a time, so the jobs send it one at a time, or as many as
parallel in models.yaml says. The chat goes first: a job sends nothing more to that server while an answer is being
written, and the chat waits at most for the requests of jobs that are already there. Elsewhere, the chat never waits.

A server that answers that it gets too many requests is asked by half as many jobs at a time, after the pause that it
asks for. Each round that goes well lets one more in, up to where it was.

The chat and the jobs run in different event loops, so a place is taken under a lock and a wait ends across threads.
"""

import asyncio
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Endpoint:
    """A model server, by its address: two entries in models.yaml with the same address share its places."""
    key: str
    name: str
    # Whether its models run on this computer.
    local: bool = False
    # How many requests of jobs it gets at the same time; None for as many as there are agents.
    parallel: int | None = None


class Waiter:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.called = asyncio.Event()

    def call(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self.called.set)
        except RuntimeError:
            pass  # Its event loop has ended, and so has its wait.


@dataclass
class Place:
    jobs: int = 0
    chats: int = 0
    waiting_jobs: list[Waiter] = field(default_factory=list)
    waiting_chats: list[Waiter] = field(default_factory=list)
    # After a server said that it gets too many requests: how many jobs may ask it, and when the next one may.
    reduced: int | None = None
    went_well: int = 0
    resume_at: float = 0.0


class Slots:
    def __init__(self, agents: int = 16) -> None:
        self.agents = agents
        self.lock = threading.Lock()
        self.places: dict[str, Place] = {}

    def limit(self, endpoint: Endpoint) -> int:
        most, place = min(endpoint.parallel or self.agents, self.agents), self.places.get(endpoint.key)
        return min(most, place.reduced) if place and place.reduced else most

    def slow_down(self, endpoint: Endpoint, seconds: float) -> None:
        """The server gets too many requests: none of jobs for so long, and then half as many at the same time. What it
        says to requests that were already there counts once."""
        with self.lock:
            place, stamp = self.places.setdefault(endpoint.key, Place()), time.monotonic()
            if stamp >= place.resume_at:
                place.reduced, place.went_well = max(1, min(self.limit(endpoint), max(place.jobs, 1)) // 2), 0
            place.resume_at = max(place.resume_at, stamp + seconds)

    def went_well(self, endpoint: Endpoint) -> None:
        """An answer: after as many as may ask at the same time, one more may."""
        with self.lock:
            place = self.places.get(endpoint.key)
            if not place or not place.reduced:
                return
            place.went_well += 1
            if place.went_well >= place.reduced:
                place.reduced, place.went_well = place.reduced + 1, 0
                if place.reduced >= min(endpoint.parallel or self.agents, self.agents):
                    place.reduced = None
                self.call_all(place)

    def pause(self, endpoint: Endpoint) -> float:
        """The seconds until jobs may ask this server again."""
        place = self.places.get(endpoint.key)
        return max(0.0, place.resume_at - time.monotonic()) if place else 0.0

    def set_agents(self, agents: int) -> None:
        with self.lock:
            self.agents = agents
            for place in self.places.values():
                self.call_all(place)

    def counts(self, key: str) -> tuple[int, int]:
        """How many requests of jobs and of chats a server has now."""
        with self.lock:
            place = self.places.get(key)
            return (place.jobs, place.chats) if place else (0, 0)

    def chat_must_wait(self, endpoint: Endpoint) -> bool:
        return endpoint.local and self.counts(endpoint.key)[0] >= self.limit(endpoint)

    @staticmethod
    def call_all(place: Place) -> None:
        for waiter in (*place.waiting_chats, *place.waiting_jobs):
            waiter.call()

    def may_enter(self, endpoint: Endpoint, place: Place, waiter: Waiter, chat: bool) -> bool:
        limit = self.limit(endpoint)
        if chat:
            return not endpoint.local or place.jobs < limit
        if place.waiting_jobs[0] is not waiter or place.jobs >= limit or time.monotonic() < place.resume_at:
            return False
        return not endpoint.local or not (place.chats or place.waiting_chats)

    async def enter(self, endpoint: Endpoint, chat: bool) -> None:
        waiter = Waiter(asyncio.get_running_loop())
        with self.lock:
            place = self.places.setdefault(endpoint.key, Place())
            queue = place.waiting_chats if chat else place.waiting_jobs
            queue.append(waiter)
        try:
            while True:
                with self.lock:
                    waiter.called.clear()
                    if self.may_enter(endpoint, place, waiter, chat):
                        if chat:
                            place.chats += 1
                        else:
                            place.jobs += 1
                        return
                try:
                    async with asyncio.timeout(None if chat else self.pause(endpoint) or None):
                        await waiter.called.wait()
                except TimeoutError:
                    pass  # The pause is over: look again.
        finally:
            with self.lock:
                queue.remove(waiter)
                self.call_all(place)

    def leave(self, endpoint: Endpoint, chat: bool) -> None:
        with self.lock:
            place = self.places[endpoint.key]
            if chat:
                place.chats -= 1
            else:
                place.jobs -= 1
            self.call_all(place)

    @asynccontextmanager
    async def chat(self, endpoint: Endpoint) -> AsyncIterator[None]:
        await self.enter(endpoint, True)
        try:
            yield
        finally:
            self.leave(endpoint, True)

    @asynccontextmanager
    async def job(self, endpoint: Endpoint) -> AsyncIterator[None]:
        """Around one request of a job, not around an item: between two requests, the chat gets its turn."""
        await self.enter(endpoint, False)
        try:
            yield
        finally:
            self.leave(endpoint, False)


# The places of all servers, for the whole app.
slots = Slots()
