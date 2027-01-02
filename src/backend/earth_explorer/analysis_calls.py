"""The requests of the analysis jobs to models, within what was approved (plan of the analysis jobs, §5.1–5.2).

Before each request: the job still runs, the document is still wanted, the model is still the one that the overview
named, and there is a request left of the approved ones. It is written down before it is sent, so that no restart
forgets it. Afterwards: a server that is busy is asked again later, with fewer requests at the same time; one that is
gone, or that doesn't take the key, stops the job with the reason instead of failing every document.

What a document or a model says is only data: an answer counts when the check of its step takes it.
"""

import asyncio
import json
import re
import sqlite3
import time
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from earth_explorer import models
from earth_explorer.analysis_operations import Stage, digest
from earth_explorer.job_sessions import JobSession, without_images, without_key
from earth_explorer.jobs import ItemFailed, Jobs
from earth_explorer.model_limits import Limits, budget, meter, size_of
from earth_explorer.model_slots import Endpoint
from earth_explorer.settings import AppError
from earth_explorer.store.database import now

# After so many failures in a row for the same reason, a job stops.
SAME_FAILURES = 5
# The wait before a step is asked for again: three times as long after each failure.
RETRY_SECONDS = 5.0
# A server may turn a step away so often, and ask to wait so long, before the job stops.
MOST_REFUSALS = 10
LONGEST_WAIT = 900.0
CONNECT_SECONDS = 15.0
MAX_ANSWER_BYTES = 4 * 1024 * 1024
# Of the images of one request, as they are sent.
MAX_IMAGE_CHARACTERS = 6_000_000
# Of an answer that could not be used, when it is asked for again.
SHOWN_ANSWER = 4_000
# Of the requests of an agent: those after its last answer. The others say nothing of how the server is now.
SINCE = (" AND call_no > (SELECT coalesce(max(call_no), 0) FROM analysis_calls WHERE job_no = ?1 AND ordinal = ?2 AND position = ?3 "
         "AND run_revision = ?4 AND outcome IN ('answered', 'invalid'))")


class Unusable(Exception):
    """An answer that a step can't use. The reason goes back to the model once, so it says what to change."""


class StepFailed(Exception):
    """One step that failed for good, with the reason for people. Its document goes on with its other steps."""

    def __init__(self, reason: str, code: str) -> None:
        super().__init__(reason)
        self.reason, self.code = reason, code


class Halt(Exception):
    """Nothing more can be sent: the job stops with this reason."""


@dataclass(frozen=True)
class Route:
    """The model for a part of an operation, as the overview showed it."""
    role: str
    name: str
    level: str | None
    # Why this model: request, task, default or chat.
    reason: str
    # Whether it runs on this computer, and else where: the host of its server.
    here: bool
    server: str
    host: str
    # Of the address, the model and where it runs: never the key.
    fingerprint: str


def route_of(role: str, chosen: models.TaskModel) -> Route:
    here = models.runs_here(chosen.server, chosen.model)
    return Route(role, chosen.name, chosen.level, chosen.reason, here, chosen.server.name, chosen.server.address[0],
                 digest([chosen.server.url, chosen.model, here]))


class Routes:
    """The models as models.yaml has them now, read again only when the file changed."""

    def __init__(self) -> None:
        self.read: tuple[Any, list[models.Server], dict[str, Any]] | None = None

    def servers(self) -> list[models.Server]:
        try:
            about = models.models_file().stat()
            stamp = (about.st_mtime_ns, about.st_size, about.st_ino)
        except OSError:
            stamp = None
        if self.read is None or self.read[0] != stamp:
            document = models.read_document()[1]
            self.read = (stamp, models.parse_document(document)[0], document)
        return self.read[1]

    def limits(self, server: models.Server, model: str, name: str) -> Limits:
        self.servers()
        return models.limits_of(self.read[2], server, model, name)

    def find(self, route: Route) -> tuple[models.Server, str]:
        """The server and the model of a route. Raises AppError when it is not the one that was approved."""
        found = models.resolve(self.servers(), route.name)
        if not found:
            raise AppError(f"The model {route.name} is no longer in /model.")
        if route_of(route.role, models.TaskModel(*found, route.name, None, "")).fingerprint != route.fingerprint:
            raise AppError(f"The model {route.name} has another address than the overview showed.")
        return found


@dataclass
class Step:
    """What is asked for now: one step of a document, in one attempt."""
    job_no: int
    ordinal: int
    position: int
    generation: int
    run_revision: int
    stage: Stage
    route: Route
    # How long it waited for its turn, and when its request was sent.
    waited: float = 0.0
    sent: float | None = None
    # Where every request and answer of the document is written down.
    session: JobSession | None = None
    # The images of its requests, by their data, with what the session says in their place.
    images: dict[str, str] = field(default_factory=dict)
    # The tools that the model may call, as in chat completions. Only for an agent (agent_task_jobs.py, picture_agents.py).
    tools: list[dict[str, Any]] | None = None
    # The tokens that its next request can take in all, as estimated before it is sent.
    tokens: int = 0


@dataclass
class Answer:
    text: str
    call_no: int
    seconds: float
    input_tokens: int | None
    output_tokens: int | None
    cut_off: bool
    # The tools that it calls, as the server sent them.
    tool_calls: list[Any] = field(default_factory=list)


def characters(messages: list[dict[str, Any]]) -> int:
    """The text of the messages, without their images."""
    return sum(len(message["content"]) if isinstance(message["content"], str) else
               sum(len(part.get("text", "")) for part in message["content"]) for message in messages)


def images_of(messages: list[dict[str, Any]]) -> list[str]:
    return [part["image_url"]["url"] for message in messages if not isinstance(message["content"], str)
            for part in message["content"] if part.get("type") == "image_url"]


def json_of(text: str) -> Any:
    """The JSON of an answer, also between ``` or after a sentence."""
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL)
    body = (fenced[1] if fenced else text).strip()
    starts = [place for place in (body.find("{"), body.find("[")) if place >= 0]
    if not starts:
        raise Unusable("Answer with JSON only.")
    try:
        return json.JSONDecoder().raw_decode(body[min(starts):])[0]
    except (ValueError, RecursionError) as error:
        raise Unusable("The JSON is not valid. Answer with valid JSON only.") from error


def asked_wait(response: httpx.Response) -> float | None:
    """Retry-After: seconds or a date."""
    value = response.headers.get("retry-after", "").strip()
    if re.fullmatch(r"\d{1,9}(\.\d+)?", value):
        return float(value)
    with suppress(TypeError, ValueError):
        return max(0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
    return None


class Caller:
    def __init__(self, routes: Routes, wanted: Callable[[sqlite3.Connection, int, int], None]) -> None:
        self.routes = routes
        # Raises ItemFailed when the document of an item is no longer to be read.
        self.wanted = wanted
        # The last failures in a row, by job and server: their code, and how many.
        self.trouble: dict[tuple[int, str], tuple[str, int]] = {}

    def forget(self, job_no: int) -> None:
        for key in [key for key in self.trouble if key[0] == job_no]:
            del self.trouble[key]

    # The book of requests

    def check_send(self, db: sqlite3.Connection, step: Step) -> None:
        """This attempt still runs and has permission to use all its inputs."""
        row = db.execute("SELECT j.state AS job, i.state AS item, i.generation FROM jobs j JOIN job_items i USING (job_no) "
                         "WHERE i.job_no = ? AND i.ordinal = ?", (step.job_no, step.ordinal)).fetchone()
        if not row or tuple(row) != ("running", "running", step.generation):
            raise ItemFailed("Stopped.", "stopped")
        self.wanted(db, step.job_no, step.ordinal)

    def reserve(self, db: sqlite3.Connection, step: Step, repair: bool, made: list[int]) -> None:
        """Takes one of the approved requests, if this attempt may still send one."""
        self.check_send(db, step)
        sent = db.execute(
            "SELECT count(*) FROM analysis_calls WHERE job_no = ? AND ordinal = ? AND position = ? AND run_revision = ? "
            "AND repair = ? AND outcome IS NOT 'limited'",
            (step.job_no, step.ordinal, step.position, step.run_revision, repair)).fetchone()[0]
        if sent >= (step.stage.repairs if repair else step.stage.turns or step.stage.tries):
            raise StepFailed(f"It was asked for {sent} {'time' if sent == 1 else 'times'}, without an answer to use.", "tries")
        if not db.execute("UPDATE analysis_runs SET calls = calls + 1 WHERE job_no = ? AND run_revision = ? "
                          "AND calls < max_calls", (step.job_no, step.run_revision)).rowcount:
            raise StepFailed("All approved requests were sent.", "no_calls_left")
        made.append(db.execute(
            "INSERT INTO analysis_calls (job_no, ordinal, position, run_revision, generation, role, repair, started) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING call_no",
            (step.job_no, step.ordinal, step.position, step.run_revision, step.generation, step.route.role, repair,
             now())).fetchone()[0])

    @staticmethod
    def settle(db: sqlite3.Connection, call_no: int, outcome: str, code: str | None = None, status: int | None = None,
               answer: Answer | None = None) -> None:
        row = db.execute(
            "UPDATE analysis_calls SET ended = ?, outcome = ?, code = ?, status = ?, seconds = ?, input_tokens = ?, "
            "output_tokens = ? WHERE call_no = ? RETURNING job_no, run_revision",
            (now(), outcome, code, status, answer and answer.seconds, answer and answer.input_tokens,
             answer and answer.output_tokens, call_no)).fetchone()
        if outcome == "limited":
            db.execute("UPDATE analysis_runs SET calls = calls - 1 WHERE job_no = ? AND run_revision = ?", tuple(row))

    @staticmethod
    def give_back(db: sqlite3.Connection, call_no: int) -> None:
        """A request that was written down and never sent."""
        row = db.execute("DELETE FROM analysis_calls WHERE call_no = ? RETURNING job_no, run_revision", (call_no,)).fetchone()
        db.execute("UPDATE analysis_runs SET calls = calls - 1 WHERE job_no = ? AND run_revision = ?", tuple(row))

    @staticmethod
    def recover(db: sqlite3.Connection) -> None:
        """At start: a request without an end may have been answered. It stays counted."""
        db.execute("UPDATE analysis_calls SET ended = ?, outcome = 'uncertain', code = 'app_stopped' WHERE ended IS NULL",
                   (now(),))

    def tried(self, db: sqlite3.Connection, step: Step) -> int:
        """How often this run asked for a step, without corrections. For an agent: since its last answer."""
        return db.execute(
            "SELECT count(*) FROM analysis_calls WHERE job_no = ?1 AND ordinal = ?2 AND position = ?3 AND run_revision = ?4 "
            f"AND repair = 0 AND outcome IS NOT 'limited'{SINCE if step.stage.turns else ''}",
            (step.job_no, step.ordinal, step.position, step.run_revision)).fetchone()[0]

    @staticmethod
    def used(db: sqlite3.Connection, step: Step) -> int:
        """How many requests of its conversation an agent has used in this run."""
        return db.execute(
            "SELECT count(*) FROM analysis_calls WHERE job_no = ? AND ordinal = ? AND position = ? AND run_revision = ? "
            "AND outcome IS NOT 'limited'", (step.job_no, step.ordinal, step.position, step.run_revision)).fetchone()[0]

    def refused(self, db: sqlite3.Connection, step: Step) -> int:
        """How often its server asked to wait."""
        return db.execute(
            "SELECT count(*) FROM analysis_calls WHERE job_no = ?1 AND ordinal = ?2 AND position = ?3 AND run_revision = ?4 "
            f"AND outcome = 'limited'{SINCE if step.stage.turns else ''}", (step.job_no, step.ordinal, step.position, step.run_revision)).fetchone()[0]

    # Asking

    @staticmethod
    async def note(jobs: Jobs, step: Step, kind: str, **entry: Any) -> None:
        if step.session:
            # Steps that run at the same time write between each other: the position says which one it is.
            await jobs.record(lambda: step.session.write(kind, position=step.position, **entry))

    async def ask(self, jobs: Jobs, step: Step, messages: list[dict[str, Any]], read: Callable[[str], Any]) -> Any:
        """What read makes of the answer. read raises Unusable for one that can't be used, which is asked for again."""
        if characters(messages) > step.stage.input_characters:
            raise StepFailed("It is longer than one request may be.", "too_large")
        images = images_of(messages)
        if len(images) > step.stage.images or sum(map(len, images)) > MAX_IMAGE_CHARACTERS:
            raise StepFailed("Its images are larger than one request may be.", "too_large")
        asked, repair = messages, False
        while True:
            answer = await self.send(jobs, step, asked, repair)
            try:
                if answer.cut_off:
                    raise Unusable("The answer was too long and was cut off. Answer shorter.")
                value = read(answer.text)
            except Unusable as error:
                await jobs.record(jobs.catalogue.write, lambda db: self.settle(
                    db, answer.call_no, "invalid", "cut_off" if answer.cut_off else "invalid", answer=answer))
                await self.note(jobs, step, "check", call=answer.call_no, usable=False, reason=str(error))
                if repair or not step.stage.repairs:
                    raise StepFailed("The model gave no answer that can be used.", "invalid") from error
                repair = True
                asked = [*messages, {"role": "assistant", "content": answer.text[:SHOWN_ANSWER] or "(empty)"},
                         {"role": "user", "content": f"This answer can't be used. {error}"[:1000]}]
                continue
            await jobs.record(jobs.catalogue.write, lambda db: self.settle(db, answer.call_no, "answered", answer=answer))
            await self.note(jobs, step, "check", call=answer.call_no, usable=True)
            return value

    async def converse(self, jobs: Jobs, step: Step, messages: list[dict[str, Any]]) -> Answer:
        """The next answer in the conversation of an agent, which settled then ends. A server that is busy or fails is asked again here, after a
        while: else the document would begin again, and with it the agents of its other pictures."""
        if characters(messages) > step.stage.input_characters or sum(map(len, images_of(messages))) > MAX_IMAGE_CHARACTERS:
            raise StepFailed("Its conversation is longer than one request may be.", "too_large")
        while True:
            try:
                return await self.send(jobs, step, messages, False)
            except ItemFailed as failure:
                if failure.after is None:
                    raise
                await asyncio.sleep(failure.after)

    async def settled(self, jobs: Jobs, step: Step, answer: Answer, problem: str | None) -> None:
        await jobs.record(jobs.catalogue.write, lambda db: self.settle(
            db, answer.call_no, "invalid" if problem else "answered", "invalid" if problem else None, answer=answer))
        await self.note(jobs, step, "check", call=answer.call_no, usable=not problem, **({"reason": problem} if problem else {}))

    async def send(self, jobs: Jobs, step: Step, messages: list[dict[str, Any]], repair: bool) -> Answer:
        def find() -> tuple[models.Server, str, Endpoint, dict[str, str]]:
            server, model = self.routes.find(step.route)
            return server, model, models.endpoint_of(server, model), server.headers

        began = time.monotonic()
        try:
            endpoint = (await jobs.record(find))[2]
            async with jobs.slots.job(endpoint):
                # Its turn can come much later: the settings are read again.
                server, model, _, headers = await jobs.record(find)
                step.waited += time.monotonic() - began
                return await self.post(jobs, step, server, model, endpoint, headers, messages, repair)
        except AppError as error:
            raise Halt(f"{error} Nothing more was sent. Set it back in /model and resume, or ask for a new job.") from error

    async def post(self, jobs: Jobs, step: Step, server: models.Server, model: str, endpoint: Endpoint,
                   headers: dict[str, str], messages: list[dict[str, Any]], repair: bool) -> Answer:
        # How the model is loaded can have changed since the last request.
        await models.read_loaded(jobs.client, server, model)
        limits, size = self.routes.limits(server, model, step.route.name), size_of(messages, step.tools)
        # A repair has the last answer too, so it can be too long where the first request was not.
        plan = budget(limits, size, meter.correction((server, model)), needed=step.stage.output_tokens)
        if plan.state == "no_output":
            # No step of this kind can run, so the other documents would fail too.
            raise Halt(f"{plan.problem(f'“{step.stage.title}”', step.route.name)} Nothing more was sent. Resume goes on after that.")
        if not plan.possible:
            raise StepFailed(plan.problem(f"“{step.stage.title}”" + (" with a correction" if repair else ""), step.route.name), "too_large")
        step.tokens = plan.input + step.stage.output_tokens
        body: dict[str, Any] = {"model": model, "messages": messages, "stream": False, limits.field: plan.output}
        if step.tools:
            body["tools"] = step.tools
        if step.route.level and models.EFFORTS[step.route.level]:
            body["reasoning_effort"] = models.EFFORTS[step.route.level]
        made: list[int] = []
        settled, content = False, b""

        async def settle(*about: Any, **more: Any) -> None:
            nonlocal settled
            settled = True
            await jobs.record(jobs.catalogue.write, lambda db: self.settle(db, made[0], *about, **more))
            await self.note(jobs, step, "no_answer", call=made[0], outcome=about[0], code=about[1], status=(*about, None)[2],
                            **({"body": without_key(content.decode("utf-8", "replace"), headers)} if content else {}))

        payload = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        request_headers = {**headers, "Content-Type": "application/json", "Content-Length": str(len(payload))}
        sent = False
        reason = "stopped"

        async def dispatch() -> AsyncIterator[bytes]:
            # The connection and session log can take time. Serialize this last decision with withdrawals
            # when the transport asks for the body. No network I/O takes place in the catalogue transaction.
            nonlocal sent
            await jobs.record(jobs.catalogue.write, lambda db: self.check_send(db, step))
            sent = True
            yield payload

        try:
            await jobs.record(jobs.catalogue.write, lambda db: self.reserve(db, step, repair, made))
            await self.note(jobs, step, "request", call=made[0], repair=repair, server=server.name, body=without_images(body, step.images))
            step.sent = time.monotonic()
            try:
                async with asyncio.timeout(step.stage.timeout):
                    status, content, wait = await self.exchange(jobs, server, request_headers, dispatch())
            except TimeoutError:
                await settle("uncertain", "timeout")
                raise await self.failed(jobs, step, endpoint, "timeout", f"{server.name} took too long to answer.") from None
            except httpx.ConnectError:
                await settle("failed", "unreachable")
                raise await self.failed(jobs, step, endpoint, "unreachable", f"{server.name} could not be reached.") from None
            except httpx.HTTPError:
                await settle("uncertain", "connection")
                raise await self.failed(jobs, step, endpoint, "unreachable", f"The connection to {server.name} broke.") from None
            seconds = time.monotonic() - step.sent
            if status == 429 or (status == 503 and wait is not None):
                await settle("limited", "rate_limited", status)
                raise await self.turned_away(jobs, step, endpoint, wait)
            if not 200 <= status < 300:
                await settle("failed", "server_error" if status >= 500 or status == 408 else "refused", status)
                raise await self.failed(jobs, step, endpoint, *self.reason_of(status, server, step.route))
            self.trouble.pop((step.job_no, endpoint.key), None)
            jobs.slots.went_well(endpoint)
            try:
                payload = json.loads(content)
                choice, usage = payload["choices"][0], payload.get("usage") or {}
                said = choice["message"].get("content") or ""
                text = models.split_thinking(said)[1].strip()
                tokens = [value if type(value := usage.get(name)) is int else None
                          for name in ("prompt_tokens", "completion_tokens")]
                meter.add((server, model), size, tokens[0])
                called = choice["message"].get("tool_calls") or []
                answer = Answer(text, made[0], seconds, *tokens, choice.get("finish_reason") == "length",
                                called if isinstance(called, list) else [])
            except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
                await settle("invalid", "invalid", status)
                raise await self.failed(jobs, step, endpoint, "invalid", f"{server.name} sent something that is no answer.") from None
            # Settled by ask, once the answer was looked at.
            settled = True
            thought = choice["message"].get("reasoning_content") or choice["message"].get("reasoning")
            await self.note(jobs, step, "answer", call=made[0], text=said, **({"thinking": thought} if thought else {}),
                            **({"tool_calls": answer.tool_calls} if answer.tool_calls else {}),
                            finish_reason=choice.get("finish_reason"), seconds=round(seconds, 2), input_tokens=tokens[0], output_tokens=tokens[1])
            return answer
        except ItemFailed as failure:
            reason = failure.code
            raise
        finally:
            step.sent = None
            if made and not settled:
                # Stopped: a request that was on its way may still be answered, and paid for.
                await jobs.record(jobs.catalogue.write, lambda db: self.settle(db, made[0], "uncertain", "stopped")
                                  if sent else self.give_back(db, made[0]))
                await self.note(jobs, step, "no_answer", call=made[0], outcome="uncertain" if sent else "not_sent", code=reason, status=None)

    @staticmethod
    async def exchange(jobs: Jobs, server: models.Server, headers: dict[str, str],
                       body: AsyncIterator[bytes]) -> tuple[int, bytes, float | None]:
        """Sends one request: the status, the answer and Retry-After. An answer that is too large breaks off."""
        content = bytearray()
        async with jobs.client.stream("POST", f"{server.url}/chat/completions", headers=headers, content=body,
                                      follow_redirects=False, timeout=httpx.Timeout(None, connect=CONNECT_SECONDS)) as response:
            async for part in response.aiter_bytes():
                content += part
                if len(content) > MAX_ANSWER_BYTES:
                    raise httpx.ReadError("The answer is too large.")
            return response.status_code, bytes(content), asked_wait(response)

    @staticmethod
    def reason_of(status: int, server: models.Server, route: Route) -> tuple[str, str]:
        if status in (401, 403):
            return "key_rejected", f"{server.name} doesn't accept the key."
        if status == 402:
            return "no_credit", f"{server.name} says that it must be paid first."
        if status == 404:
            return "no_model", f"{server.name} doesn't have {route.name}."
        if 300 <= status < 400:
            return "moved", f"{server.name} sends to another address, which the overview didn't show."
        if status >= 500 or status == 408:
            return "server_error", f"{server.name} had an error ({status})."
        return "refused", f"{server.name} refused the request ({status})."

    # What follows from a failure

    async def failed(self, jobs: Jobs, step: Step, endpoint: Endpoint, code: str, reason: str) -> Exception:
        """What to raise: the job stops, the step fails for good, or it is asked for again after a while."""
        if code in ("key_rejected", "no_credit", "no_model", "moved"):
            return Halt(f"{reason} Nothing more was sent. Look at it in /model, then resume.")
        key = (step.job_no, endpoint.key)
        last, count = self.trouble.get(key, (code, 0))
        self.trouble[key] = (code, count + 1 if last == code else 1)
        if self.trouble[key][1] >= SAME_FAILURES:
            return Halt(f"{reason} This happened {SAME_FAILURES} times in a row, so nothing more was sent. Resume tries again.")
        count = await jobs.record(jobs.catalogue.write, lambda db: self.tried(db, step))
        if code == "refused" or count >= step.stage.tries:
            return StepFailed(reason, code)
        return ItemFailed(reason, code, after=RETRY_SECONDS * 3 ** max(0, count - 1))

    async def turned_away(self, jobs: Jobs, step: Step, endpoint: Endpoint, wait: float | None) -> Exception:
        count = await jobs.record(jobs.catalogue.write, lambda db: self.refused(db, step))
        seconds = max(1.0, wait if wait is not None else RETRY_SECONDS * 2 ** min(count - 1, 5))
        if seconds > LONGEST_WAIT or count > MOST_REFUSALS:
            return Halt(f"{endpoint.name} takes no more requests now" + (
                f", and asks to wait {round(seconds / 60)} min." if seconds > LONGEST_WAIT else ".") + " Resume later.")
        jobs.slots.slow_down(endpoint, seconds)
        return ItemFailed(f"{endpoint.name} asked to wait.", "rate_limited", after=seconds)
