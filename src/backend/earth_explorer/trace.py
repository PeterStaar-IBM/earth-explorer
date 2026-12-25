"""Reports what happens behind the scenes, such as requests to services, for the session log."""

import asyncio
import base64
import gzip
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from itertools import count
from time import monotonic
from typing import Any

import httpx

# Longer responses are sent compressed, and get their own file.
MAX_INLINE_LENGTH = 10_000

Listener = Callable[[dict[str, Any]], None]
current_listener: ContextVar[Listener | None] = ContextVar("current_listener", default=None)
request_numbers = count(1)


@contextmanager
def listening(listener: Listener) -> Iterator[None]:
    """Sends everything that is reported within this block to the listener."""
    token = current_listener.set(listener)
    try:
        yield
    finally:
        current_listener.reset(token)


def trace_entry(kind: str, **details: Any) -> dict[str, Any]:
    time = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"time": time, "type": kind, **details}


def report(kind: str, **details: Any) -> None:
    listener = current_listener.get()
    if listener:
        listener(trace_entry(kind, **details))


async def fetch(client: httpx.AsyncClient, service: str, method: str, url: str, **options: Any) -> httpx.Response:
    """Sends a request to a service, and reports it with the response exactly as it arrived."""
    number = next(request_numbers)
    report(
        "api_request", request=number, service=service, method=method, url=url,
        parameters=options.get("params") or options.get("data") or {},
    )
    started = monotonic()
    try:
        response = await client.request(method, url, **options)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        report(
            "api_response", request=number, service=service, seconds=round(monotonic() - started, 1),
            error=f"{type(error).__name__}: {error}",
        )
        raise
    if current_listener.get():
        entry = trace_entry(
            "api_response", request=number, service=service, status=response.status_code,
            seconds=round(monotonic() - started, 1), bytes=len(response.content),
        )
        if len(response.content) <= MAX_INLINE_LENGTH:
            entry["body"] = response.text
        else:
            packed = await asyncio.to_thread(gzip.compress, response.content, 6)
            entry["gzip"] = base64.b64encode(packed).decode()
        current_listener.get()(entry)
    return response
