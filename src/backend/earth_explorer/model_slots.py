"""Whose turn it is at a model server, for the chat and the jobs together.

A server on this computer mostly answers one request at a time, so the jobs send it one at a time, or as many as
parallel in models.yaml says. The chat goes first: a job sends nothing more to that server while an answer is being
written, and the chat waits at most for the requests of jobs that are already there. Elsewhere, the chat never waits.

The chat and the jobs run in different event loops, so a place is taken under a lock and a wait ends across threads.
"""

import asyncio
import threading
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


class Slots:
    def __init__(self, agents: int = 16) -> None:
        self.agents = agents
        self.lock = threading.Lock()
        self.places: dict[str, Place] = {}

    def limit(self, endpoint: Endpoint) -> int:
        return min(endpoint.parallel or self.agents, self.agents)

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
        if place.waiting_jobs[0] is not waiter or place.jobs >= limit:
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
                await waiter.called.wait()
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
