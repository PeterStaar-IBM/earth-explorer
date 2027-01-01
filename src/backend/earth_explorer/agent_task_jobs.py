"""Tasks that an agent does by itself in the background (agent_tasks.py says which there are).

prepare makes a job of one item from a request; the same request finds the same job again. The scan works on this
computer alone. The overview says who does it, with which sources and limits, and Start compares all of that with what
is there now.

Then the model and its tools take turns. Each request, each tool and each lookup is written down before it starts
(agent_task_events), and what came back after it, so the conversation is made from these entries: a task that was stopped goes on
where it was, and nothing that succeeded is done again. The limits count the entries, so Resume and Retry have what is
left and never more. A request that nobody knows the end of stays counted.

The task never gets the chat, the screen or a tool that shows or changes something. It makes one table, once.
"""

import asyncio
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

import httpx

from earth_explorer import agent_task_inputs, agent_task_tools, agent_tasks, agents, models, paths, services
from earth_explorer.agent_task_tools import COLUMNS, Desk, Lookups
from earth_explorer.agent_tasks import STAGE, TASKS
from earth_explorer.analysis_calls import Answer, Caller, Halt, Routes, Step, StepFailed
from earth_explorer.analysis_operations import FULL_ID, Stage, digest
from earth_explorer.editing import MAX_EDIT_ROWS
from earth_explorer.job_sessions import JobSession, file_of
from earth_explorer.jobs import Item, ItemFailed, Jobs, Kind, add_item
from earth_explorer.model_limits import budget, size_of
from earth_explorer.permissions import Permissions
from earth_explorer.settings import AppError
from earth_explorer.store.database import now
from earth_explorer.tools import ToolError

KIND = "agent_task"
# Waits for a busy server and for its turn come on top of the seconds of the task.
DEADLINE = 4 * 3600.0
# After so many answers in a row that can't be used, a run ends.
MOST_INVALID = 3
# So many searches in a row whose service did not answer stop the job.
MOST_DOWN = 2
# Of one answer.
MOST_TOOLS_AT_ONCE = 8
LONGEST_MESSAGE = 20_000
# A request that was under way when the app stopped counts for at most so long.
LONGEST_UNKNOWN = 300


@dataclass
class Left:
    """What a task may still use."""
    calls: int
    tools: int
    lookups: int
    tokens: int
    seconds: float


def left_of(db: sqlite3.Connection, job_no: int, limits: Mapping[str, int]) -> Left:
    """A server that turned a request away did nothing for it, so that one doesn't count. finish is no work of its own."""
    used = {row["kind"]: row for row in db.execute(
        "SELECT kind, count(*) AS count, sum(seconds) AS seconds, sum(CASE WHEN input_tokens IS NULL OR output_tokens IS NULL THEN reserved "
        "ELSE input_tokens + output_tokens END) AS tokens FROM agent_task_events WHERE job_no = ? AND outcome IS NOT 'limited' "
        "AND outcome IS NOT 'refused' AND name != 'finish' GROUP BY kind", (job_no,))}

    def count(kind: str) -> int:
        return used[kind]["count"] if kind in used else 0

    # The lookups are a part of their tool.
    seconds = sum(used[kind]["seconds"] or 0 for kind in ("model", "tool") if kind in used)
    return Left(limits["calls"] - count("model"), limits["tools"] - count("tool"), limits["lookups"] - count("lookup"),
                limits["tokens"] - (used["model"]["tokens"] or 0 if "model" in used else 0), limits["seconds"] - seconds)


def nothing_left(left: Left) -> str | None:
    """Why no more requests can follow. Without tools or lookups, a task can still finish with what it has."""
    return "All approved requests were sent." if left.calls <= 0 else "All approved tokens were used." if left.tokens <= 0 else \
        "The approved time is over." if left.seconds <= 0 else None


class TaskCaller(Caller):
    """The requests of a task, which are written down in agent_task_events."""

    def __init__(self, routes: Routes) -> None:
        super().__init__(routes, agent_task_inputs.check_input)

    def reserve(self, db: sqlite3.Connection, step: Step, repair: bool, made: list[int]) -> None:
        self.check_send(db, step)
        profile = json.loads(db.execute("SELECT profile FROM agent_tasks WHERE job_no = ?", (step.job_no,)).fetchone()[0])
        left = left_of(db, step.job_no, profile["limits"])
        if reason := nothing_left(left):
            raise StepFailed(reason, "nothing_left")
        if step.tokens > left.tokens:
            raise StepFailed(f"The next request can take {step.tokens:,} tokens, and {left.tokens:,} of the approved ones are left.", "nothing_left")
        if (tried := self.tried(db, step)) >= step.stage.tries:
            raise StepFailed(f"It was asked for {tried} times, without an answer.", "tries")
        made.append(db.execute(
            "INSERT INTO agent_task_events (job_no, run, generation, position, kind, name, started, reserved) VALUES (?, ?, ?, ?, 'model', ?, ?, ?) "
            "RETURNING event_no", (step.job_no, step.run_revision, step.generation, step.position, step.route.name, now(), step.tokens)).fetchone()[0])

    @staticmethod
    def settle(db: sqlite3.Connection, call_no: int, outcome: str, code: str | None = None, status: int | None = None,
               answer: Answer | None = None, result: Any = None) -> None:
        db.execute(
            "UPDATE agent_task_events SET ended = ?, outcome = ?, code = ?, status = ?, seconds = coalesce(?, (julianday(?) - julianday(started)) * 86400), "
            "input_tokens = ?, output_tokens = ?, result = ? WHERE event_no = ?",
            (now(), outcome, code, status, answer and answer.seconds, now(), answer and answer.input_tokens, answer and answer.output_tokens,
             None if result is None else json.dumps(result, ensure_ascii=False), call_no))

    @staticmethod
    def give_back(db: sqlite3.Connection, call_no: int) -> None:
        db.execute("DELETE FROM agent_task_events WHERE event_no = ?", (call_no,))

    @staticmethod
    def recover(db: sqlite3.Connection) -> None:
        """At start: what was under way may have been done. It stays counted, with its time."""
        db.execute("UPDATE agent_task_events SET ended = ?, outcome = 'uncertain', code = 'app_stopped', "
                   "seconds = min(?, max(0, (julianday(?) - julianday(started)) * 86400)) WHERE ended IS NULL", (now(), LONGEST_UNKNOWN, now()))

    def tried(self, db: sqlite3.Connection, step: Step) -> int:
        return db.execute("SELECT count(*) FROM agent_task_events WHERE job_no = ? AND position = ? AND run = ? AND kind = 'model' AND outcome IS NOT 'limited'",
                          (step.job_no, step.position, step.run_revision)).fetchone()[0]

    def refused(self, db: sqlite3.Connection, step: Step) -> int:
        return db.execute("SELECT count(*) FROM agent_task_events WHERE job_no = ? AND position = ? AND run = ? AND kind = 'model' AND outcome = 'limited'",
                          (step.job_no, step.position, step.run_revision)).fetchone()[0]


@dataclass
class Talk:
    """The conversation so far, from what was written down."""
    messages: list[dict[str, Any]]
    # The next request.
    position: int
    # Tools that the last answer calls and that have no answer yet: the step, which one, and the call.
    waiting: list[tuple[int, int, dict[str, Any]]]
    # What finish said, once it was right.
    final: dict[str, Any] | None
    searches: list[dict[str, Any]]
    # Answers in a row that could not be used, in this run.
    invalid: int


def opening(profile: Mapping[str, Any], request: Mapping[str, Any], approved: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What a task begins with: its instructions, and exactly what was asked for. Nothing of the chat."""
    asked = [f"Find: {request['subject']}", f"Regions: {'; '.join(request['regions'])}"]
    if approved:
        asked.append(f"Saved table: “{approved['title']}”, {approved['rows']:,} rows, called {agent_task_tools.SAVED}. Its columns: "
                     f"{', '.join(each['name'] for each in approved['columns'])[:3000]}")
    return [{"role": "system", "content": profile["instructions"]}, {"role": "user", "content": "\n".join(asked)}]


def talk_of(db: sqlite3.Connection, job_no: int, start: list[dict[str, Any]], run: int) -> Talk:
    rows = db.execute("SELECT * FROM agent_task_events WHERE job_no = ? AND kind IN ('model', 'tool') AND result IS NOT NULL ORDER BY position, event_no",
                      (job_no,)).fetchall()
    answers = {(row["position"], row["place"]): json.loads(row["result"]) for row in rows if row["kind"] == "tool"}
    talk = Talk(list(start), 1, [], None, [], 0)
    for row in rows:
        if row["kind"] != "model":
            continue
        said, talk.position = json.loads(row["result"]), row["position"] + 1
        talk.messages.append(said["message"])
        if "problem" in said:
            talk.messages.append({"role": "user", "content": said["problem"]})
            talk.invalid = talk.invalid + 1 if row["run"] == run else 0
            continue
        talk.invalid = 0
        for place, call in enumerate(said["message"]["tool_calls"]):
            answer = answers.get((row["position"], place))
            if answer is None:
                talk.waiting.append((row["position"], place, call))
                continue
            talk.messages.append({"role": "tool", "tool_call_id": call["id"], "content": answer["content"]})
            talk.searches += [answer["search"]] if "search" in answer else []
            talk.final = answer.get("final") or talk.final
    return talk


def message_of(answer: Answer, position: int) -> dict[str, Any]:
    """The answer as it goes back into the conversation: only what a next request needs of it."""
    calls = []
    for place, call in enumerate(answer.tool_calls[:MOST_TOOLS_AT_ONCE]):
        function = call.get("function") if isinstance(call, dict) else None
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            given = function.get("arguments")
            calls.append({"id": str(call.get("id") or f"call_{position}_{place}")[:200], "type": "function", "function": {
                "name": function["name"][:100], "arguments": (given if isinstance(given, str) else json.dumps(given or {}))[:LONGEST_MESSAGE]}})
    return {"role": "assistant", "content": answer.text[:LONGEST_MESSAGE], **({"tool_calls": calls} if calls else {})}


@dataclass
class Work:
    """A task as the catalogue has it."""
    job_id: str
    request: dict[str, Any]
    profile: dict[str, Any]
    approved: dict[str, Any] | None
    run: int
    title: str


class AgentTaskJobs:
    def __init__(self, assets: Any, box: Any, cache: Any, pace: Any, headers: Mapping[str, str] | None = None) -> None:
        self.assets, self.box, self.cache, self.pace = assets, box, cache, pace
        self.catalogue = assets.catalogue
        # The services want to know which program asks.
        self.headers = dict(headers or {})
        self.routes = Routes()
        self.caller = TaskCaller(self.routes)
        self.jobs: Any = None
        self.kind = Kind(
            KIND, "Investigate", ("task", "tasks"), self.plan, None, lane="'model'", run_async=self.run, deadline=DEADLINE, endpoint=self.endpoint,
            overview=self.overview, dry_run=lambda db, job_no: json.loads(self.row(db, job_no)["request"])["dry_run"], describe_items=self.describe_items,
            starting=self.starting, resuming=self.resuming, retry_offer=self.retry_offer, look_again=self.look_again, recover=self.caller.recover,
            restore_result=self.restored, look_first=True)

    @staticmethod
    def row(db: sqlite3.Connection, job_no: int) -> sqlite3.Row:
        return db.execute("SELECT * FROM agent_tasks WHERE job_no = ?", (job_no,)).fetchone()

    # What was asked for

    def prepare(self, jobs: Jobs, request: Any, origin: str, request_id: Any, session: str | None = None, call_id: str | None = None,
                chat: str | None = None, caller: Permissions | None = None, requester: Mapping[str, str] | None = None) -> int:
        """A job that waits for Start, or the one that this request made before. request_id, caller and requester come from the app:
        the question in the chat, what it may do, and its agent. Nothing goes out."""
        if not isinstance(request_id, str) or not FULL_ID.fullmatch(request_id):
            raise AppError("This request has no ID from the app.")
        clean = agent_tasks.checked(request)
        pinned = None
        with self.catalogue.reading() as db:
            if clean["table"]:
                asset_id, number, named = agent_task_inputs.find_table(db, clean["table"])
                clean["table"], pinned = asset_id + (f"_v{number}" if named else ""), (asset_id, number)
            intent = digest({name: value for name, value in clean.items() if name != "agent"})
            # Before anything is chosen: what was decided for this request stays, whatever the default is now.
            if found := self.made_before(db, origin, request_id, intent, clean["agent"]):
                return found
        executor, chosen, default = agent_tasks.choose(clean, self.box, caller, origin)
        clean |= {"chat": chat, "requester": dict(requester) if requester else None}
        with self.catalogue.reading() as db:
            approved = self.pinned(db, pinned)
        profile = agent_tasks.profile_of(clean, executor)

        def setup(db: sqlite3.Connection, job_no: int) -> None:
            # Two that came at the same time: the other one may have got the default before it changed.
            if self.made_before(db, origin, request_id, intent, clean["agent"]):
                raise sqlite3.IntegrityError("made before")
            db.execute("INSERT INTO agent_tasks (job_no, origin, request_id, intent, call_id, task, task_revision, request, executor, chosen, was_default, "
                       "profile, input) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                           job_no, origin, request_id, intent, call_id, clean["task"], TASKS[clean["task"]].revision, json.dumps(clean, ensure_ascii=False),
                           executor.agent, chosen, int(default), json.dumps(profile, ensure_ascii=False),
                           json.dumps(approved, ensure_ascii=False) if approved else None))

        try:
            return jobs.create(KIND, f"{TASKS[clean['task']].title} · {agent_tasks.title_of(clean)}", session, setup)
        except sqlite3.IntegrityError:
            with self.catalogue.reading() as db:
                found = self.made_before(db, origin, request_id, intent, clean["agent"])
            if not found:
                raise
            return found

    @staticmethod
    def made_before(db: sqlite3.Connection, origin: str, request_id: str, intent: str, agent: str | None) -> int | None:
        """The job of the same request. Without an agent, it is the one that had the default agent then."""
        row = db.execute(f"SELECT job_no FROM agent_tasks WHERE origin = ? AND request_id = ? AND intent = ? AND {'executor = ?' if agent else 'was_default = ?'}",
                         (origin, request_id, intent, agent or 1)).fetchone()
        return row[0] if row else None

    @staticmethod
    def pinned(db: sqlite3.Connection, wanted: tuple[str, int] | None) -> dict[str, Any] | None:
        if not wanted:
            return None
        found = agent_task_inputs.input_of(db, *wanted)
        if not agent_tasks.positions_in(found["columns"]):
            raise AppError(f"“{found['title']}” has no positions: it needs columns such as latitude and longitude. No job was made.")
        return found

    def look_again(self, db: sqlite3.Connection, job_no: int) -> None:
        """Before Start: the agent with its settings, and the table, as they are now. The agent itself stays."""
        row = self.row(db, job_no)
        request, before = json.loads(row["request"]), json.loads(row["input"]) if row["input"] else None
        task = TASKS.get(row["task"])
        executor = task.executor(row["executor"]) if task else None
        if not executor:
            raise AppError("This version of Earth Explorer doesn't have this task.")
        if reason := agent_tasks.why_not(executor, request, self.box, None):
            raise AppError(f"{agents.BUILT_IN[executor.agent].title} can't do this now. {reason}")
        named = "_v" in (request["table"] or "")
        number = before["number"] if before and named else None
        if before and not named:
            number = agent_task_inputs.find_table(db, before["asset_id"])[1]
        approved = self.pinned(db, (before["asset_id"], number) if before else None)
        db.execute("UPDATE agent_tasks SET task_revision = ?, profile = ?, input = ? WHERE job_no = ?",
                   (task.revision, json.dumps(agent_tasks.profile_of(request, executor), ensure_ascii=False),
                    json.dumps(approved, ensure_ascii=False) if approved else None, job_no))

    # The scan, Start and Retry

    def plan(self, jobs: Jobs, job_no: int) -> None:
        with self.catalogue.reading() as db:
            row = self.row(db, job_no)
        approved = json.loads(row["input"]) if row["input"] else None
        if approved:
            path = self.assets.home / approved["file"]
            if not path.exists() or agent_task_tools.digest_of(path) != approved["sha256"]:
                raise AppError(f"The file of “{approved['title']}” is not the one that was saved.")

        def change(db: sqlite3.Connection) -> None:
            if jobs.job_row(db, job_no)["state"] == "scanning":
                add_item(db, job_no, 1)

        self.catalogue.write(change)

    def stage(self, profile: Mapping[str, Any], seconds: float | None = None) -> Stage:
        return replace(STAGE, output_tokens=profile["limits"]["output"], timeout=min(STAGE.timeout, seconds) if seconds else STAGE.timeout)

    def blocked(self, row: sqlite3.Row) -> str | None:
        """Why not even the first request fits in the model, for people."""
        profile, request = json.loads(row["profile"]), json.loads(row["request"])
        approved = json.loads(row["input"]) if row["input"] else None
        size = size_of(opening(profile, request, approved), agent_task_tools.definitions(profile["tools"], request))
        route = agent_tasks.route_in(profile)
        found = budget(agent_tasks.limits_of(profile, self.routes), size, needed=profile["limits"]["output"])
        return None if found.possible else found.problem("The task", route.name)

    def check_profile(self, row: sqlite3.Row) -> None:
        """What was approved is still what the settings say. Raises AppError with what to do."""
        profile = json.loads(row["profile"])
        try:
            agent_tasks.still_allowed(profile, self.box, self.routes)
            executor = TASKS[row["task"]].executor(row["executor"])
            same = agent_tasks.same(profile, agent_tasks.profile_of(json.loads(row["request"]), executor))
        except AppError as error:
            raise AppError(f"{error} Look at it again before Start.") from error
        if not same:
            raise AppError(f"The settings of {profile['title']} changed since the overview was made. Look at it again before Start.")

    def starting(self, job_no: int) -> Any:
        with self.catalogue.reading() as db:
            row = self.row(db, job_no)
        self.check_profile(row)
        if reason := self.blocked(row):
            raise AppError(reason)

        def check(db: sqlite3.Connection) -> None:
            try:
                agent_task_inputs.check_input(db, job_no)
                approved = json.loads(row["input"]) if row["input"] else None
                latest = agent_task_inputs.find_table(db, approved["asset_id"])[1] if approved else None
            except ItemFailed as failure:
                raise AppError(failure.reason) from failure
            if approved and "_v" not in json.loads(row["request"])["table"] and latest != approved["number"]:
                raise AppError(f"“{approved['title']}” has a new version since the overview was made. Look at it again before Start.")

        return check

    def retry_offer(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
        """What a click on Retry may still use. It is only what was left, never more."""
        if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] != "failed":
            return None
        row = self.row(db, job_no)
        left = left_of(db, job_no, json.loads(row["profile"])["limits"])
        # A result that was checked needs no more requests, only its table.
        talk = talk_of(db, job_no, [], row["run"])
        if talk.final is None and nothing_left(left):
            return None
        return {"task": True, "calls": 0 if talk.final else left.calls, "run_revision": row["run"]}

    def resuming(self, job_no: int, states: tuple[str, ...], approval: Any) -> Any:
        with self.catalogue.reading() as db:
            row = self.row(db, job_no)
        agent_tasks.still_allowed(json.loads(row["profile"]), self.box, self.routes)

        def check(db: sqlite3.Connection) -> None:
            self.caller.forget(job_no)
            if states == ("stopped",):
                return
            offer = self.retry_offer(db, job_no)
            if not offer:
                raise AppError(f"Job #{job_no} has nothing left to retry with. Ask for a new one.")
            if not isinstance(approval, dict) or any(approval.get(name) != offer[name] for name in ("calls", "run_revision")):
                raise AppError(f"Retry goes on with what is left: up to {offer['calls']} requests. Look at the job, and click Retry there.")
            db.execute("UPDATE agent_tasks SET run = run + 1 WHERE job_no = ?", (job_no,))

        return check

    # Running

    def endpoint(self, db: sqlite3.Connection, job_no: int, _ordinal: int) -> Any:
        try:
            return models.endpoint_of(*self.routes.find(agent_tasks.route_in(json.loads(self.row(db, job_no)["profile"]))))
        except AppError:
            return None  # The item says what is wrong.

    def open_work(self, item: Item) -> Work:
        with self.catalogue.reading() as db:
            row = self.row(db, item.job_no)
            job = db.execute("SELECT job_id, title FROM jobs WHERE job_no = ?", (item.job_no,)).fetchone()
        return Work(job["job_id"], json.loads(row["request"]), json.loads(row["profile"]), json.loads(row["input"]) if row["input"] else None,
                    row["run"], job["title"])

    def open_session(self, item: Item, work: Work) -> JobSession:
        session = JobSession(work.job_id, item.operation_id, {
            "number": item.job_no, "ordinal": item.ordinal, "title": work.title, "operation": work.profile["task"],
            "operation_revision": work.profile["revision"], "options": {name: work.request[name] for name in ("subject", "regions", "table", "no_lookups")},
            **self.asked_by(work.request, work.profile), "models": {"task": work.profile["route"]["name"]}})
        session.write("attempt", attempt=item.generation, run=work.run)
        return session

    @staticmethod
    def asked_by(request: Mapping[str, Any], profile: Mapping[str, Any]) -> dict[str, str]:
        by = request.get("requester")
        return {"requester": by["title"] if by else "the chat" if request.get("chat") else "you, in Jobs", "specialization": profile["title"]}

    def folder_of(self, work: Work, item: Item) -> Path:
        """Where the tables of the task are: next to its session, and in no list of the app."""
        return file_of(work.job_id, item.operation_id).with_suffix("")

    async def run(self, jobs: Jobs, item: Item) -> None:
        session, end = None, {"state": "stopped"}
        try:
            work = await jobs.record(self.open_work, item)
            session = await jobs.record(self.open_session, item, work)
            await self.work_on(jobs, item, work, session)
            end = {"state": "done"}
        except Halt as halt:
            end = {"state": "failed", "reason": str(halt)}
            await jobs.record(jobs.halt, item.job_no, str(halt))
            raise ItemFailed(str(halt), "halted") from halt
        except StepFailed as failure:
            end = {"state": "failed", "reason": failure.reason}
            raise ItemFailed(failure.reason, failure.code) from failure
        except ItemFailed as failure:
            if failure.code != "stopped":
                end = {"state": "failed" if failure.after is None else "again", "reason": failure.reason}
            raise
        except AppError as error:
            end = {"state": "failed", "reason": str(error)}
            raise ItemFailed(str(error), "not_done") from error
        finally:
            if session:
                await jobs.record(lambda: session.write("finished", **end))

    def check_allowed(self, work: Work) -> None:
        try:
            agent_tasks.still_allowed(work.profile, self.box, self.routes)
        except AppError as error:
            raise Halt(f"{error} Nothing more was done. Resume goes on when it is back.") from error

    async def work_on(self, jobs: Jobs, item: Item, work: Work, session: JobSession) -> None:
        # down: how many searches in a row ended because their service did not answer, and which service.
        place: dict[str, Any] = {"position": 1, "service": None, "down": 0}
        lookups = Lookups(jobs.client, work.profile["services"], self.headers, partial(self.look_up, jobs, item, work, session, place))
        desk = Desk(self.folder_of(work, item), work.request, work.approved, self.assets.home, lookups, self.cache, self.pace)
        start = opening(work.profile, work.request, work.approved)
        tools = agent_task_tools.definitions(work.profile["tools"], work.request)

        def look(db: sqlite3.Connection) -> tuple[Talk, Left]:
            return talk_of(db, item.job_no, start, work.run), left_of(db, item.job_no, work.profile["limits"])

        while True:
            await jobs.record(self.check_allowed, work)
            talk, left = await jobs.record(jobs.catalogue.write, look)
            desk.found = {each["name"]: each for each in talk.searches}
            if talk.final:
                break
            if left.seconds <= 0:
                raise StepFailed("The approved time is over.", "nothing_left")
            if talk.waiting:
                position, which, call = talk.waiting[0]
                place["position"] = position
                await self.use(jobs, item, work, session, desk, position, which, call, left, place)
                continue
            if talk.invalid >= MOST_INVALID:
                raise StepFailed(f"The model gave no answer that can be used, {talk.invalid} times in a row.", "invalid")
            await jobs.record(lambda talk=talk: session.write("step", position=talk.position, stage="step", label="what to do next"))
            step = Step(item.job_no, item.ordinal, talk.position, item.generation, work.run, self.stage(work.profile, left.seconds),
                        agent_tasks.route_in(work.profile), session=session, tools=tools)
            await self.ask(jobs, step, talk.messages)
        await jobs.local(self.publish, jobs, item, work, desk, talk.final)
        await jobs.record(self.note_published, item, session)

    async def ask(self, jobs: Jobs, step: Step, messages: list[dict[str, Any]]) -> None:
        """One request, with its answer written down for the next one, also when it can't be used."""
        answer = await self.caller.send(jobs, step, messages, False)
        message = message_of(answer, step.position)
        problem = "The answer was too long and was cut off. Answer shorter." if answer.cut_off else \
            None if message.get("tool_calls") else "Use one of the tools. Call finish when each region is covered."
        if problem:
            message.pop("tool_calls", None)
            message["content"] = message["content"] or "(empty)"
        result = {"message": message, **({"problem": problem} if problem else {})}
        await jobs.record(jobs.catalogue.write, lambda db: self.caller.settle(
            db, answer.call_no, "invalid" if problem else "answered", "invalid" if problem else None, answer=answer, result=result))
        await self.caller.note(jobs, step, "check", call=answer.call_no, usable=not problem, **({"reason": problem} if problem else {}))

    def begin(self, db: sqlite3.Connection, item: Item, run: int, position: int, place: int, kind: str, name: str, identity: Any) -> int:
        """Writes down what starts now, when this attempt may still do it."""
        self.caller.check_send(db, Step(item.job_no, item.ordinal, position, item.generation, run, STAGE, None))
        return db.execute(
            "INSERT INTO agent_task_events (job_no, run, generation, position, place, kind, name, identity, started) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "RETURNING event_no", (item.job_no, run, item.generation, position, place, kind, name[:100], digest(identity), now())).fetchone()[0]

    async def use(self, jobs: Jobs, item: Item, work: Work, session: JobSession, desk: Desk, position: int, place: int, call: dict[str, Any],
                  left: Left, lookups: dict[str, Any]) -> None:
        """One tool that the model called. What it says goes back to the model, also when it did nothing."""
        name, given = call["function"]["name"], call["function"]["arguments"]
        write, settle = jobs.catalogue.write, self.caller.settle
        number = await jobs.record(write, lambda db: self.begin(db, item, work.run, position, place, "tool", name, given))
        settled = False

        async def end(outcome: str, content: dict[str, Any], **more: Any) -> None:
            nonlocal settled
            settled = True
            # So that it ends in time by itself, with what it has.
            content = {**content, "requests_left": left.calls}
            result = {"content": json.dumps(content, ensure_ascii=False)[:LONGEST_MESSAGE], **more}
            await jobs.record(write, lambda db: settle(db, number, outcome, result=result))
            await jobs.record(lambda: session.write("tool", position=position, name=name, arguments=given, worked=outcome == "answered", result=content))

        try:
            if name not in work.profile["tools"]:
                await end("refused", {"error": f"There is no tool {name[:80]}. Nothing was done. The tools are {', '.join(work.profile['tools'])}."})
                return
            try:
                arguments = json.loads(given)
            except (ValueError, RecursionError):
                arguments = None
            if not isinstance(arguments, dict):
                await end("refused", {"error": "The arguments must be a JSON object."})
                return
            if name != "finish" and left.tools <= 0:
                await end("refused", {"error": "No tools are left for this task. Call finish with what you have."})
                return
            try:
                async with asyncio.timeout(left.seconds):
                    if name == "finish":
                        content, final = await jobs.local(desk.finish, arguments)
                        await end("answered", content, final=final)
                    elif name == "query_tables":
                        await end("answered", await jobs.local(desk.query, arguments))
                    else:
                        lookups["service"] = None
                        content, search = await desk.find_features(arguments, jobs.local)
                        lookups["down"] = 0
                        await end("answered", content, search=search)
            except TimeoutError:
                raise StepFailed("The approved time is over.", "nothing_left") from None
            except ToolError as error:
                # finish can be called again with another answer. It takes no tool of the limit, as it only looks.
                await end("refused" if name == "finish" else "failed", {"error": str(error)})
                if name == "find_features" and lookups["service"]:
                    lookups["down"] += 1
                    if lookups["down"] >= MOST_DOWN:
                        # The model can't help that, and would use up what was approved.
                        raise Halt(f"{lookups['service']} did not answer {MOST_DOWN} searches in a row. What is left of the limits is kept: "
                                   "Resume goes on, also later.") from error
        finally:
            if not settled:
                await jobs.record(write, lambda db: settle(db, number, "uncertain", "stopped"))

    async def look_up(self, jobs: Jobs, item: Item, work: Work, session: JobSession, place: dict[str, Any], service: str, identity: dict[str, Any],
                      send: Callable[..., Any]) -> httpx.Response:
        """One request to a service, if it is still allowed and one is left."""
        await jobs.record(self.check_allowed, work)
        name, position = services.SERVICES[service].name, place["position"]

        def begin(db: sqlite3.Connection) -> int:
            if left_of(db, item.job_no, work.profile["limits"]).lookups <= 0:
                raise ToolError("No lookups are left for this task. Call finish with what you have.")
            return self.begin(db, item, work.run, position, 0, "lookup", name, identity)

        number = await jobs.record(jobs.catalogue.write, begin)
        outcome: tuple[Any, ...] = ("uncertain", "stopped")
        try:
            response = await send()
            limited = response.status_code in services.BUSY_STATUSES
            # It was busy, but it was asked: each try counts here, as the overview says.
            outcome = ("answered" if response.is_success else "failed", "busy" if limited else None, response.status_code)
            return response
        except httpx.ConnectError:
            outcome = ("failed", "unreachable")
            raise
        except httpx.TimeoutException:
            outcome = ("uncertain", "timeout")
            raise
        finally:
            place["service"] = None if outcome[0] == "answered" else name
            await jobs.record(jobs.catalogue.write, lambda db: self.caller.settle(db, number, *outcome))
            await jobs.record(lambda: session.write("lookup", position=position, service=name, asked=identity["asked"], outcome=outcome[0],
                                                    status=(*outcome, None, None)[2]))

    # The table

    def publish(self, jobs: Jobs, item: Item, work: Work, desk: Desk, final: dict[str, Any]) -> None:
        """Makes the table, once: an attempt after one that already saved it finds that one."""
        saved = self.assets.saved_by(item.operation_id)
        if not saved:
            rows, notes, licenses = desk.compose(final)
            if len(rows) > MAX_EDIT_ROWS:
                raise AppError(f"These are {len(rows):,} places. A table of a task has at most {MAX_EDIT_ROWS:,}: ask for smaller regions, or for something rarer.")
            with jobs.side_effect(item):
                # Before the table, so that a table without its receipt finds its notes at the next start.
                self.catalogue.write(lambda db: db.execute("UPDATE agent_tasks SET notes = ?, outcome = ? WHERE job_no = ?", (
                    json.dumps(notes, ensure_ascii=False), None if rows else "no_results", item.job_no)))
                if not rows:
                    return
                inputs = [{"id": work.approved["asset_id"], "version": work.approved["number"], "title": work.approved["title"]}] if work.approved else []
                saved = self.assets.add_table(
                    (work.request["title"] or agent_tasks.title_of(work.request))[:200], COLUMNS, rows, {"type": "analysis", "inputs": inputs},
                    "; ".join(licenses), job_item=item.operation_id, check=lambda db: agent_task_inputs.check_input(db, item.job_no))
        asset, version = saved
        self.catalogue.write(lambda db: self.receipt(db, item.job_no, asset["id"], version["number"]))

    @staticmethod
    def receipt(db: sqlite3.Connection, job_no: int, asset_id: str, number: int) -> None:
        db.execute("UPDATE agent_tasks SET outcome = 'published', asset_id = ?, number = ? WHERE job_no = ?", (asset_id, number, job_no))

    def restored(self, db: sqlite3.Connection, row: sqlite3.Row) -> bool:
        """At start: a task whose table was saved is done, also when the app stopped before it said so."""
        saved = db.execute("SELECT asset_id, number FROM storage_operations WHERE job_item = ? AND state = 'committed'", (row["operation_id"],)).fetchone()
        if saved:
            self.receipt(db, row["job_no"], saved["asset_id"], saved["number"])
        return bool(saved) or self.row(db, row["job_no"])["outcome"] == "no_results"

    def note_published(self, item: Item, session: JobSession) -> None:
        with self.catalogue.reading() as db:
            made = self.made(db, self.row(db, item.job_no))
        session.write("made", **made)

    # What the views show

    @staticmethod
    def made(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        """What a task made, for the views: the table, and how many places each region has."""
        if not row["outcome"]:
            return {}
        notes = json.loads(row["notes"] or "{}")
        asset = row["asset_id"] and db.execute("SELECT title, state FROM assets WHERE asset_id = ?", (row["asset_id"],)).fetchone()
        return {"outcome": row["outcome"], "regions": notes.get("regions", []), "note": notes.get("note") or None,
                **({"table": f"{row['asset_id'][:8]}_v{row['number']}", "title": asset["title"], "available": asset["state"] == "live",
                    "id": row["asset_id"], "version": row["number"]} if asset else {})}

    def stale(self, db: sqlite3.Connection, row: sqlite3.Row) -> tuple[str | None, str | None]:
        """Whether Start would still take it, only while it waits."""
        if not self.jobs or self.jobs.job_row(db, row["job_no"])["state"] != "waiting_for_start":
            return None, None
        try:
            self.check_profile(row)
            return None, self.blocked(row)
        except AppError as error:
            return str(error), None

    def overview(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any]:
        row = self.row(db, job_no)
        request, profile, task = json.loads(row["request"]), json.loads(row["profile"]), TASKS.get(row["task"])
        approved, route, limits = json.loads(row["input"]) if row["input"] else None, agent_tasks.route_in(profile), profile["limits"]
        about, (stale, blocked) = self.asked_by(request, profile), self.stale(db, row)
        executor = task.executor(row["executor"]) if task else None
        others = [each for each in task.executors if each.agent != row["executor"] and agent_tasks.fits(each, request)] if task else []
        sent = " and ".join(f"{services.SERVICES[each].name} ({agent_tasks.host_of(url)})" for each, url in profile["services"].items())
        why = {"agent": "the model of this agent", "task": "chosen for this task", "default": "chosen for all tasks", "chat": "the model of the chat"}
        lines = [
            f"Asked for by {about['requester']}. Done by the agent {profile['title']}: {agent_tasks.WHY_CHOSEN[row['chosen']]}."
            + (f" {executor.about}" if executor else ""),
            f"Finds {request['subject']} in {len(request['regions'])} regions: {', '.join(request['regions'])}.",
            f"Reads “{approved['title']}”, version {approved['number']}, with {approved['rows']:,} rows." if approved else "Reads no saved table.",
            f"Looks things up at {sent}: the regions and the kind of place are sent there, and nothing else." if sent else
            "Looks nothing up: it only has the saved table.",
            f"Model: {route.name}, {why[route.reason]}. " + (
                "It runs on this computer, and nothing leaves it." if route.here else
                f"It runs at {route.host}: what was asked for, and what the agent reads of the table and the searches, are sent there."),
            f"At most {limits['calls']} requests to the model, with every repeat, {limits['tools']} tools, "
            + (f"{limits['lookups']} lookups with every try, " if limits["lookups"] else "")
            + f"{limits['tokens']:,} tokens and {round(limits['seconds'] / 60)} minutes. Resume and Retry have what is left of this.",
            "Makes one new table: the region, name, position, link and source of each place. It changes nothing else, and your view stays where it is.",
        ]
        if others:
            lines.insert(1, " ".join(f"{agents.BUILT_IN[each.agent].title} would do it in another way. {each.about}" for each in others))
        return {
            "lines": lines, **about, "stale": stale, "blocked": blocked, "operation": row["task"], "title": task.title if task else row["task"],
            "agent": {"id": row["executor"], "title": profile["title"], "chosen": row["chosen"]}, "limits": limits,
            "models": [{"role": "task", "name": route.name, "reason": route.reason, "here": route.here, "host": route.host}],
            "used": self.used(db, job_no, limits), "made": self.made(db, row) or None,
        }

    @staticmethod
    def used(db: sqlite3.Connection, job_no: int, limits: Mapping[str, int]) -> dict[str, int]:
        left = asdict(left_of(db, job_no, limits))
        return {name: round(limits[name] - value) for name, value in left.items()}

    def describe_items(self, db: sqlite3.Connection, job_no: int, ordinals: list[int]) -> dict[int, dict[str, Any]]:
        row, item = self.row(db, job_no), db.execute(
            "SELECT i.operation_id, j.job_id FROM job_items i JOIN jobs j USING (job_no) WHERE i.job_no = ?", (job_no,)).fetchone()
        profile = json.loads(row["profile"])
        used = self.used(db, job_no, profile["limits"])
        return {ordinal: {
            "label": agent_tasks.title_of(json.loads(row["request"])), "name": profile["title"],
            "detail": f"{profile['title']} · {used['calls']} of {profile['limits']['calls']} requests · {used['lookups']} lookups",
            **({"session": item["operation_id"]} if file_of(item["job_id"], item["operation_id"]).exists() else {})} for ordinal in ordinals}


def install(assets: Any, box: Any, cache_file: Path | None = None, pace: Any = None, headers: Mapping[str, str] | None = None) -> AgentTaskJobs:
    """Offers the tasks, with the saved places and the pace that the chat has too."""
    from earth_explorer.place_cache import PlaceCache

    agent_tasks.install()
    return AgentTaskJobs(assets, box, PlaceCache(cache_file or paths.cache_file()), pace, headers)
