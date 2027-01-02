"""Jobs that ask models about documents, one document an item (plan of the analysis jobs, §3 and §5).

prepare makes a job from a request: it writes down the exact versions, and the same request finds the same job again.
The scan reads each document on this computer and makes its steps, without asking any model. The overview then says
what is read, by which model and where that runs, and the most requests that it may send. Start compares all of it with
what is there now, and approves that many requests, for these versions and models only.

Each step keeps its answer, so Stop, a restart and Resume go on with what is left, and never ask for more than was
approved. Retry asks again for what failed: it is a new run, with its own number of requests, which its button names.
"""

import asyncio
import json
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from earth_explorer import agents, analysis_outputs, analysis_plan, analysis_progress, analysis_results, analysis_steps, document_index, models
from earth_explorer import analysis_operations as operations
from earth_explorer.analysis_calls import Caller, Halt, Route, Routes, Step, StepFailed, route_of
from earth_explorer.analysis_operations import FINISH, FULL_ID, RESULTS, Operation, Skip, Unit, digest
from earth_explorer.analysis_progress import Piece
from earth_explorer.document_index import DocumentIndex, Unreadable
from earth_explorer.job_sessions import JobSession, file_of
from earth_explorer.jobs import OPEN_ITEMS, Item, ItemFailed, Jobs, Kind, add_item, change_job
from earth_explorer.model_limits import Limits
from earth_explorer.permissions import When, told
from earth_explorer.settings import AppError
from earth_explorer.store.database import now
from earth_explorer.store.sources import origin_number

KIND = "document_analysis"
REFERENCE = re.compile(r"([0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?)(?:_v([1-9]\d{0,8}))?")
# How many documents that are read now a view names.
SHOWN_NOW = 3
# And how many of the steps of each.
STEPS_NOW = 2
# How long a server on this computer gets to say how a model is loaded.
LOADED_SECONDS = 10.0
# How many steps the time of a step is taken from, and from how many earlier jobs.
SAMPLES = 30
EARLIER_JOBS = 5
MOST_NAMED = 20
# The most time for one document: it can have hundreds of pictures, and only one agent when all others are busy.
DOCUMENT_SECONDS = 4 * 3600.0


def plural(count: int, name: str) -> str:
    return f"{count:,} {name}{'' if count == 1 else 's'}"


@dataclass
class Active:
    """A document that is worked on now, and its steps that run, by their position: more than one when they don't need
    each other."""
    title: str
    steps: dict[int, "ActiveStep"] = field(default_factory=dict)


@dataclass
class ActiveStep:
    stage: str
    label: str
    step: Step | None = None


def doing_now(steps: list[ActiveStep], titles: dict[str, str]) -> dict[str, Any]:
    """What a document does now, for the views: "picture 3, picture 4 and 6 more"."""
    first = steps[0] if steps else ActiveStep("", "")
    more = len(steps) - STEPS_NOW
    label = ", ".join(each.label for each in steps[:STEPS_NOW]) + (f" and {more:,} more" if more > 0 else "")
    return {"stage": first.stage, "title": titles.get(first.stage), "label": label}


@dataclass
class Context:
    """What a step of an operation gets: its document, the request, and a way to ask its model."""
    jobs: Jobs
    caller: Caller
    item: Item
    operation: Operation
    request: dict[str, Any]
    # asset_id, number, title, sha256 and baseline. A step without a document has only a title.
    source: dict[str, Any]
    path: Path | None
    index: DocumentIndex | None
    # The model of each part, the run, and whether the conversion read the whole document (document_index.coverage).
    routes: dict[str, Route]
    run_revision: int
    complete: bool
    assets: Any
    library: Any
    # read for a document, or combine or write (Operation.steps).
    part: str = "read"
    step: Step | None = None
    # The results of the steps of this item before this one.
    results: list[Any] = field(default_factory=list)
    # The tools of the app, for a step that is an agent (picture_agents.py).
    box: Any = None

    async def ask(self, messages: list[dict[str, Any]], read: Any) -> Any:
        """Asks the model of this step: messages as in chat completions, and read, which checks the answer and returns
        what is kept of it, or raises Unusable."""
        if self.step is None:
            raise ValueError("This stage asks no model.")
        return await self.caller.ask(self.jobs, self.step, messages, read)

    def image(self, picture: dict[str, Any], name: str) -> dict[str, Any]:
        """An image for a message, from documents.picture_data. name: what the session says in its place."""
        self.step.images[picture["image"]] = f"{name}, {picture['width']} x {picture['height']} pixels"
        return {"type": "image_url", "image_url": {"url": picture["image"]}}

    async def local(self, work: Any, *values: Any) -> Any:
        """Work on this computer that takes a while, such as cutting an image."""
        return await self.jobs.local(work, *values)


@dataclass
class Work:
    """An item as the catalogue has it."""
    operation: Operation
    request: dict[str, Any]
    routes: dict[str, Route]
    source: dict[str, Any]
    path: Path | None
    run_revision: int
    complete: bool
    part: str
    # The UUID of the job, whose folder has the sessions of its documents.
    job_id: str
    units: list[sqlite3.Row] = field(default_factory=list)


class AnalysisJobs:
    def __init__(self, assets: Any, library: Any) -> None:
        self.assets, self.library = assets, library
        self.catalogue = assets.catalogue
        self.routes = Routes()
        self.caller = Caller(self.routes, analysis_steps.check)
        # The jobs (jobs.py), set by the backend when it starts, as they need the kind first.
        self.jobs: Any = None
        # The tools of the app (tools.Toolbox), set by the backend when it starts.
        self.box: Any = None
        self.active: dict[tuple[int, int], Active] = {}
        # The progress of jobs that have ended, which doesn't change: by job, when it ended and its run.
        self.settled: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.kind = Kind(
            KIND, "Analyse documents", ("document", "documents"), self.plan, None, lane="'model'", run_async=self.run, deadline=DOCUMENT_SECONDS,
            endpoint=self.endpoint, overview=self.overview, dry_run=lambda db, job_no: self.request(db, job_no)["dry_run"],
            describe_items=self.describe_items, progress=self.progress, starting=self.starting, resuming=self.resuming,
            retry_offer=self.retry_offer, look_again=self.look_again, recover=self.caller.recover, look_first=True,
            ready=analysis_steps.ready, settle=analysis_steps.settle, restore_result=analysis_results.restored)

    # What was asked for

    @staticmethod
    def row(db: sqlite3.Connection, job_no: int) -> sqlite3.Row:
        return db.execute("SELECT * FROM analysis_requests WHERE job_no = ?", (job_no,)).fetchone()

    def request(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any]:
        return json.loads(self.row(db, job_no)["request"])

    @staticmethod
    def routes_in(row: sqlite3.Row) -> dict[str, Route]:
        return {role: Route(**route) for role, route in json.loads(row["routes"]).items()}

    @staticmethod
    def operation_of(row: sqlite3.Row) -> Operation:
        """The operation of a job, when it is still the one that its overview was made for."""
        operation = operations.OPERATIONS.get(row["operation"])
        if not operation or (operation.revision, document_index.REVISION) != (row["operation_revision"], row["index_revision"]):
            raise AppError("This job was made by another version of Earth Explorer. Ask for it again.")
        return operation

    def choose_routes(self, operation: Operation, request: dict[str, Any]) -> dict[str, Route]:
        """The model of each part: named in the request, the own one of the agent that does it, chosen in /model, or the one of the chat."""
        document = models.read_document()[1]
        agent = agents.read().find(operation.specialization) if operation.by_agent else None
        servers, routes = models.parse_document(document)[0], {}
        several = len(operation.roles) > 1
        for role in operation.roles:
            name, why = request["models"].get(role), "request"
            if not name and agent and agent.model != agents.CHAT_MODEL:
                name, why = agent.model, "agent"
            if name:
                found = models.resolve(servers, name)
                if not found:
                    raise AppError(f"There is no model {name}. /model shows them.")
                chosen = models.TaskModel(*found, name, models.saved_levels(document).get(name), why)
            else:
                chosen = models.resolve_task(document, operation.name, role if several else None, request.get("chat"))
                if not chosen:
                    raise AppError(f"Choose a model for {operation.title} in /model first.")
            if role in operation.seeing_roles and models.sees_images(chosen.server, chosen.model) is False:
                raise AppError(f"{chosen.name} doesn't see images, which {operation.title} needs. Choose a model that does in /model, or name one.")
            routes[role] = route_of(role, replace(chosen, level=agent.thinking) if agent and agent.thinking else chosen)
        return routes

    def prepare(self, jobs: Jobs, request: Any, origin: str, request_id: Any, session: str | None = None,
                call_id: str | None = None, chat: str | None = None, on_screen: Mapping[str, Any] | None = None,
                requester: Mapping[str, str] | None = None) -> int:
        """A job that scans and then waits for Start, or the one that this request made before. request_id comes from
        the app, never from a model: the question in the chat, or one use of the form. on_screen: what the user had open
        then; when the job is for something else, its overview says so. requester: the agent that asked, which is only told."""
        if not isinstance(request_id, str) or not FULL_ID.fullmatch(request_id):
            raise AppError("This request has no ID from the app.")
        clean = operations.checked(request)
        with self.catalogue.reading() as db:
            repeated = self.resolve_documents(db, clean)
            self.resolve_results(db, jobs, clean)
            intent = digest(clean)
            if found := self.made_before(db, origin, request_id, intent):
                return found
        operation = operations.OPERATIONS[clean["operation"]]
        clean |= {"chat": chat, "repeated": repeated, "requester": dict(requester) if requester else None}
        routes = self.choose_routes(operation, clean)
        with self.catalogue.reading() as db:
            title = f"{operation.title} · {self.scope_name(db, clean['scope'])}"
            clean["elsewhere"] = self.other_than_screen(db, clean["scope"], on_screen or {})

        def setup(db: sqlite3.Connection, job_no: int) -> None:
            db.execute(
                "INSERT INTO analysis_requests (job_no, origin, request_id, intent, call_id, operation, operation_revision, index_revision, "
                "request, routes, basis) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_no, origin, request_id, intent, call_id, operation.name, operation.revision, document_index.REVISION,
                 json.dumps(clean, ensure_ascii=False), *self.saved_routes(operation, routes)))
            self.freeze(db, job_no, operation, clean)

        try:
            return jobs.create(KIND, title, session, setup)
        except sqlite3.IntegrityError:
            # The same request came twice at the same time: the other one made the job.
            with self.catalogue.reading() as db:
                found = self.made_before(db, origin, request_id, intent)
            if not found:
                raise
            return found

    @classmethod
    def other_than_screen(cls, db: sqlite3.Connection, scope: dict[str, Any], on_screen: Mapping[str, Any]) -> str | None:
        """What to say when a job is not for what the user had open: another collection, the whole library, or documents
        that are not in it."""
        collection = on_screen.get("collection_id")
        named = [document[:36] for document in scope.get("documents", [])]
        if not (collection or on_screen.get("document")):
            return None
        if collection:
            row = db.execute("SELECT name FROM collections WHERE collection_id = ? AND state = 'live'", (collection,)).fetchone()
            if not row or scope.get("collection_id") == collection:
                return None
            outside = db.execute("SELECT count(*) FROM json_each(?) WHERE value NOT IN (SELECT asset_id FROM collection_members "
                                 "WHERE collection_id = ?)", (json.dumps(named), collection)).fetchone()[0]
            if named and not outside:
                return None
            shown, of = f"the collection “{row['name']}”", f"{outside} of its documents are not in it" if len(named) > 1 else "it is not in it"
        else:
            row = db.execute("SELECT asset_id, title, current_number FROM assets WHERE substr(asset_id, 1, 8) = ?", (on_screen["document"][:8],)).fetchone()
            if not row:
                return None
            if named == [row["asset_id"]]:
                version = scope["documents"][0].partition("_v")[2] or str(row["current_number"])
                if on_screen["document"].endswith(f"_v{version}"):
                    return None
            shown, of = f"the document “{row['title']}”", ""
        what = cls.scope_name(db, scope)
        what = f"the collection “{what}”" if "collection_id" in scope else f"“{what}”" if len(named) == 1 else what
        return f"Not what is on screen: this job is for {what}, and you had {shown} open{f' ({of})' if named and of else ''}."

    def elsewhere(self, job_no: int) -> str | None:
        """The line of its overview that says so."""
        with self.catalogue.reading() as db:
            return json.loads(self.row(db, job_no)["request"]).get("elsewhere")

    @staticmethod
    def asked_by(request: dict[str, Any], operation: Operation) -> dict[str, str]:
        """Who asked and whose kind of work it is, for people. Nothing else follows from it."""
        by = request.get("requester")
        return {"requester": by["title"] if by else "the chat" if request.get("chat") else "you, in Jobs",
                "specialization": agents.title_of(operation.specialization)}

    @staticmethod
    def made_before(db: sqlite3.Connection, origin: str, request_id: str, intent: str) -> int | None:
        row = db.execute("SELECT job_no FROM analysis_requests WHERE origin = ? AND request_id = ? AND intent = ?",
                         (origin, request_id, intent)).fetchone()
        return row[0] if row else None

    @staticmethod
    def saved_routes(operation: Operation, routes: dict[str, Route]) -> tuple[str, str]:
        basis = [operation.name, operation.revision, sorted((role, route.fingerprint, route.level) for role, route in routes.items())]
        return json.dumps({role: asdict(route) for role, route in routes.items()}, ensure_ascii=False), digest(basis)

    @staticmethod
    def resolve_documents(db: sqlite3.Connection, request: dict[str, Any]) -> int:
        """Puts whole IDs in the place of short ones, so that equal requests are equal. A document keeps its version
        only when one was named. Returns how many were named twice."""
        if "documents" not in request["scope"]:
            return 0
        found: dict[str, int | None] = {}
        wrong, repeated = [], 0
        for wanted in request["scope"]["documents"]:
            match = REFERENCE.fullmatch(wanted.strip().lower())
            row = match and db.execute(
                f"SELECT asset_id, kind, origin_type FROM assets WHERE {'asset_id' if len(match[1]) > 8 else 'substr(asset_id, 1, 8)'} = ?",
                (match[1],)).fetchone()
            if not row or row["kind"] != "document" or row["origin_type"] == "collection":
                wrong.append(f"{wanted[:60]} ({'not in the library' if not row else 'a table' if row['kind'] == 'table' else 'the description of a collection'})")
                continue
            number = int(match[2]) if match[2] else None
            if row["asset_id"] in found:
                if found[row["asset_id"]] != number:
                    raise AppError(f"{wanted[:60]} is named with two versions. Name one of them.")
                repeated += 1
            found.setdefault(row["asset_id"], number)
        if wrong:
            raise AppError(f"These are no documents to read: {', '.join(wrong[:MOST_NAMED])}"
                           + (f" and {len(wrong) - MOST_NAMED} more" if len(wrong) > MOST_NAMED else "") + ". No job was made.")
        request["scope"] = {"documents": [asset_id + (f"_v{number}" if number else "") for asset_id, number in found.items()]}
        return repeated

    @staticmethod
    def resolve_results(db: sqlite3.Connection, jobs: Jobs, request: dict[str, Any]) -> None:
        """Puts the number of the job and the revision of its results in the scope: what comes later is not used."""
        if RESULTS not in request["scope"]:
            return
        wanted = request["scope"][RESULTS]
        number = jobs.find(wanted["job"])
        job = jobs.job_row(db, number)
        row = db.execute("SELECT operation FROM analysis_requests WHERE job_no = ?", (number,)).fetchone()
        if not row or not getattr(operations.OPERATIONS.get(row["operation"]), "table", None):
            raise AppError(f"Job #{number} has no labels or rows to go on with.")
        if job["state"] in ("scanning", "waiting_for_start", "running"):
            raise AppError(f"Job #{number} has not ended yet.")
        revision = analysis_results.revision_now(db, number)
        if wanted.get("revision") not in (None, revision):
            raise AppError(f"The results of job #{number} changed. They have revision {revision} now.")
        request["scope"] = {RESULTS: {"job": number, "revision": revision}}

    @staticmethod
    def scope_name(db: sqlite3.Connection, scope: dict[str, Any]) -> str:
        if RESULTS in scope:
            return f"the results of job #{scope[RESULTS]['job']}"
        if "library" in scope:
            return "the whole library"
        if "collection_id" in scope:
            row = db.execute("SELECT name FROM collections WHERE collection_id = ? AND state = 'live'",
                             (scope["collection_id"],)).fetchone()
            if not row:
                raise AppError(told("There is no collection with this ID.", When("list_collections", "list_collections shows them.")))
            return row["name"]
        if len(scope["documents"]) > 1:
            return f"{len(scope['documents'])} documents"
        return db.execute("SELECT title FROM assets WHERE asset_id = ?", (scope["documents"][0][:36],)).fetchone()[0]

    @staticmethod
    def sources(db: sqlite3.Connection, operation: Operation, scope: dict[str, Any]) -> list[dict[str, Any]]:
        """The versions that a scope means now, in an order that doesn't depend on the views. Raises AppError when a
        named document or version is gone."""
        columns = "a.asset_id, a.kind, a.origin_type, a.title, a.state, a.current_number"
        if RESULTS in scope:
            number, revision = scope[RESULTS]["job"], scope[RESULTS]["revision"]
            if analysis_results.revision_now(db, number) != revision:
                raise AppError(f"The results of job #{number} changed. Ask for a new job.")
            rows = [(row, row["read"]) for row in db.execute(
                f"SELECT {columns}, s.number AS read FROM analysis_sources s JOIN assets a USING (asset_id) WHERE s.job_no = ? AND EXISTS "
                "(SELECT 1 FROM analysis_changes c JOIN document_analysis_items i USING (job_no, ordinal) JOIN job_items j USING (job_no, ordinal) WHERE c.job_no = s.job_no "
                "AND i.position = s.position AND c.state = 'found' AND j.state = 'done') ORDER BY s.position", (number,))]
            if not rows:
                raise AppError(f"Nothing was found in job #{number}.")
        elif "documents" in scope:
            rows = []
            for wanted in scope["documents"]:
                asset_id, number = wanted[:36], int(wanted[38:]) if len(wanted) > 36 else None
                row = db.execute(f"SELECT {columns} FROM assets a WHERE asset_id = ?", (asset_id,)).fetchone()
                rows.append((row, number or row["current_number"]))
        else:
            where, values = ("JOIN collection_members m ON m.asset_id = a.asset_id JOIN collections c USING (collection_id) "
                             "WHERE c.collection_id = ? AND c.state = 'live' AND", (scope["collection_id"],)) \
                if "collection_id" in scope else ("WHERE a.kind = 'document' AND", ())
            rows = [(row, row["current_number"]) for row in db.execute(
                f"SELECT {columns} FROM assets a {where} a.state = 'live' AND a.current_number IS NOT NULL "
                "ORDER BY a.title COLLATE NOCASE, a.asset_id", values)
                if "library" not in scope or row["origin_type"] != "collection"]
        found, gone = [], []
        for row, number in rows:
            excluded = "It is a table of its own. The tables in documents are read with their document." \
                if row["kind"] == "table" else "It is the description of a collection." if row["origin_type"] == "collection" else \
                "It was written by a job, from other documents. Name it to read it." \
                if row["origin_type"] == "analysis" and "documents" not in scope else None
            file = db.execute("SELECT f.sha256 FROM files f JOIN versions v USING (asset_id, number) WHERE f.asset_id = ? "
                              "AND f.number = ? AND f.role = 'document' AND v.state = 'live'", (row["asset_id"], number)).fetchone()
            if not excluded and (not file or row["state"] != "live"):
                gone.append(row["title"])
                continue
            found.append({"asset_id": row["asset_id"], "number": number, "title": row["title"], "sha256": file and file["sha256"],
                          "baseline": AnalysisJobs.baseline(db, operation, row["asset_id"]), "excluded": excluded})
        if gone:
            raise AppError(f"In the trash, or without this version: {', '.join(gone[:MOST_NAMED])}. No job was made.")
        return found

    @staticmethod
    def baseline(db: sqlite3.Connection, operation: Operation, asset_id: str) -> dict[str, Any]:
        """The metadata that the operation may change, as it is now, and the latest change of each field."""
        found = {}
        for name in operation.fields:
            value = db.execute("SELECT value FROM document_metadata WHERE asset_id = ? AND field = ?", (asset_id, name)).fetchone()
            change = db.execute("SELECT max(change_no) FROM metadata_changes WHERE asset_id = ? AND field = ?",
                                (asset_id, name)).fetchone()[0]
            found[name] = {"value": json.loads(value[0]) if value else None, "change": change}
        return found

    def freeze(self, db: sqlite3.Connection, job_no: int, operation: Operation, request: dict[str, Any]) -> None:
        """In the transaction that makes the job: the versions that it reads, whatever changes later."""
        self.scope_name(db, request["scope"])
        found = self.sources(db, operation, request["scope"])
        if len(found) > operations.MOST_DOCUMENTS:
            raise AppError(f"These are {len(found):,} documents. A job reads at most {operations.MOST_DOCUMENTS:,}: "
                           "choose a collection, or fewer documents.")
        db.executemany("INSERT INTO analysis_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (job_no, position, each["asset_id"], each["number"], each["title"], each["sha256"],
             json.dumps(each["baseline"], ensure_ascii=False), each["excluded"]) for position, each in enumerate(found, 1)])

    def look_again(self, db: sqlite3.Connection, job_no: int) -> None:
        """Before Start: the documents, the models and the operation as they are now, for a new overview."""
        row = self.row(db, job_no)
        operation, request = operations.OPERATIONS.get(row["operation"]), json.loads(row["request"])
        if not operation:
            raise AppError("This version of Earth Explorer doesn't have this analysis.")
        routes = self.saved_routes(operation, self.choose_routes(operation, request))
        db.execute("UPDATE analysis_requests SET operation_revision = ?, index_revision = ?, routes = ?, basis = ?, plan = NULL WHERE job_no = ?",
                   (operation.revision, document_index.REVISION, *routes, job_no))
        db.execute("DELETE FROM analysis_sources WHERE job_no = ?", (job_no,))
        self.freeze(db, job_no, operation, request)

    # The scan

    def path_of(self, asset_id: str, number: int) -> Path:
        with self.catalogue.reading() as db:
            row = db.execute("SELECT v.folder, f.name FROM versions v JOIN files f USING (asset_id, number) WHERE v.asset_id = ? "
                             "AND v.number = ? AND v.state = 'live' AND f.role = 'document'", (asset_id, number)).fetchone()
        if not row:
            raise Unreadable("It is in the trash.")
        return self.assets.home / row["folder"] / row["name"]

    def index_of(self, path: Path, sha256: str) -> DocumentIndex:
        """The index of the file that the job was made for. The file is checked again each time, not the index alone."""
        if document_index.file_digest(path) != sha256:
            raise Unreadable("Its file is not the one that was saved in the library.")
        index = self.library.index(path)
        if index.sha256 != sha256:
            raise Unreadable("Its file is not the one that was saved in the library.")
        return index

    def plan(self, jobs: Jobs, job_no: int) -> None:
        with self.catalogue.reading() as db:
            row = self.row(db, job_no)
            operation, request = self.operation_of(row), json.loads(row["request"])
            found = [dict(each) for each in db.execute(
                "SELECT s.*, (SELECT status FROM conversions c WHERE c.asset_id = s.asset_id AND "
                f"c.number = {origin_number('s.asset_id', 's.number')}) AS conversion "
                "FROM analysis_sources s WHERE job_no = ? ORDER BY position", (job_no,))]
            for source in found:  # The fields that the user typed, which no job changes.
                source["typed"] = [name for name in operation.fields if analysis_results.typed(db, source["asset_id"], name)]
            for source in found if RESULTS in request["scope"] else ():
                source["texts"] = [text for _, text, _, _ in analysis_results.result_texts(db, request["scope"][RESULTS]["job"], source["asset_id"])]
        seeing = [self.routes.find(route) for role, route in self.routes_in(row).items() if role in operation.seeing_roles]
        request["sees_images"] = all(models.sees_images(*found) for found in seeing)
        sizes = analysis_plan.Sizes(operation, self.limits_now(self.routes_in(row), loaded=True))
        readers: list[tuple[int, list[Unit]]] = []
        for ordinal, source in enumerate(found, 1):
            units, reason, code, coverage = [], source["excluded"], "excluded", None
            if not reason:
                try:
                    path = self.path_of(source["asset_id"], source["number"])
                    index = self.index_of(path, source["sha256"])
                    self.check_numbers(index, request["parts"])
                    coverage = document_index.coverage(index, source["conversion"])
                    units = self.units_that_fit(sizes, index, request, {**source, "baseline": json.loads(source["baseline"]), "path": path},
                                                coverage["complete"])
                    if not units:
                        raise Skip("There is nothing in it to read.")
                except Skip as skip:
                    reason, code = skip.reason, skip.code
                except Unreadable as error:
                    reason, code = str(error), "unreadable"
            if units:
                readers.append((ordinal, units))
            if len(units) > 1:
                units = [*units, Unit(FINISH.name, FINISH.name, FINISH.title)]

            def change(db: sqlite3.Connection, ordinal: int = ordinal, source: dict[str, Any] = source, units: list[Unit] = units,
                       reason: str | None = reason, code: str = code, coverage: Any = coverage) -> bool:
                if jobs.job_row(db, job_no)["state"] != "scanning":
                    return False
                add_item(db, job_no, ordinal, "planned" if units else "skipped", None if units else reason, None if units else code)
                db.execute("INSERT INTO document_analysis_items (job_no, ordinal, position, coverage) VALUES (?, ?, ?, ?)",
                           (job_no, ordinal, source["position"], json.dumps(coverage) if coverage else None))
                self.add_units(db, job_no, ordinal, units)
                change_job(db, job_no, message=f"Scanning… {plural(ordinal, 'document')} of {len(found):,}"
                           if ordinal < len(found) else None)
                return True

            if not self.catalogue.write(change):
                return
        if operation.steps and readers:
            steps = operation.steps(readers, len(found) + 1, request)
            self.catalogue.write(lambda db: self.add_steps(db, jobs, job_no, len(found) + 1, steps))
            for step in steps:
                for unit in step.units:
                    sizes.add(unit, None, later=True)
        smaller = {name: each["window"] for name, each in sizes.stages.items() if each["window"]}
        # Steps with smaller windows take less time: they are not compared with the usual ones.
        basis = digest([row["basis"], smaller]) if smaller else row["basis"]
        self.catalogue.write(lambda db: db.execute("UPDATE analysis_requests SET plan = ?, basis = ? WHERE job_no = ?",
                                                   (json.dumps(sizes.saved(), ensure_ascii=False), basis, job_no)))

    @staticmethod
    def units_that_fit(sizes: analysis_plan.Sizes, index: DocumentIndex, request: dict[str, Any], source: dict[str, Any], complete: bool) -> list[Unit]:
        """The steps of a document, with the largest windows with which each request fits. Nothing is sent: each step makes its
        request, and that is measured."""
        operation, units, measured = sizes.operation, [], []
        for window in operation.windows or (None,):
            asked = {**request, "window": window} if window else request
            try:
                found = operation.units(index, asked, source)
            except Skip:
                if units:
                    break  # Too many small windows: the larger ones stay, and the overview says what doesn't fit.
                raise
            units = [operation.smaller(unit, window) for unit in found] if window else found
            measured = []
            for number, group in enumerate(operation.groups([unit.stage for unit in units])):
                for unit in (units[place] for place in group):
                    stage = operation.stage(unit.stage)
                    if stage.role:
                        size, looks_back = analysis_plan.request_size(operation, unit, index=index, request=request, source=source,
                                                                      path=source["path"], complete=complete)
                        less = window if stage.least_output and window and window < operation.windows[0] else None
                        measured.append((unit, size, looks_back and number > 0, less))
            if all(sizes.fits(unit, size) for unit, size, _, _ in measured):
                break
        for each in measured:
            sizes.add(*each)
        return units

    def limits_now(self, routes: dict[str, Route], loaded: bool = False) -> dict[str, Limits]:
        """What fits in the model of each part. loaded: asks a server on this computer how it has the model in memory, which
        loads nothing. Not on the loop of the jobs."""
        found = {}
        for role, route in routes.items():
            server, model = self.routes.find(route)
            if loaded and self.jobs and self.jobs.client and self.jobs.loop.is_running():
                asked = asyncio.run_coroutine_threadsafe(models.read_loaded(self.jobs.client, server, model), self.jobs.loop)
                try:
                    asked.result(LOADED_SECONDS)
                except TimeoutError:
                    asked.cancel()
            found[role] = self.routes.limits(server, model, route.name)
        return found

    @staticmethod
    def add_units(db: sqlite3.Connection, job_no: int, ordinal: int, units: Any) -> None:
        db.executemany(
            "INSERT INTO analysis_units (job_no, ordinal, position, stage, key, label, selector, state, updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', ?)",
            [(job_no, ordinal, position, unit.stage, unit.key, unit.label, json.dumps(unit.selector, ensure_ascii=False), now())
             for position, unit in enumerate(units, 1)])

    def add_steps(self, db: sqlite3.Connection, jobs: Jobs, job_no: int, first: int, steps: list[Any]) -> None:
        """The steps that need others, after all documents."""
        if jobs.job_row(db, job_no)["state"] != "scanning":
            return
        for ordinal, step in enumerate(steps, first):
            if not step.inputs or max(step.inputs) >= ordinal or len(set(step.inputs)) != len(step.inputs):
                raise ValueError(f"The step {step.label} needs what doesn't come before it.")
            add_item(db, job_no, ordinal)
            db.execute("INSERT INTO document_analysis_items (job_no, ordinal, part, label) VALUES (?, ?, ?, ?)",
                       (job_no, ordinal, step.part, step.label))
            db.executemany("INSERT INTO analysis_step_inputs VALUES (?, ?, ?)", [(job_no, ordinal, each) for each in step.inputs])
            self.add_units(db, job_no, ordinal, [*step.units, *([Unit(FINISH.name, FINISH.name, FINISH.title)] if len(step.units) > 1 else [])])

    @staticmethod
    def check_numbers(index: DocumentIndex, parts: dict[str, Any] | None) -> None:
        if parts and "numbers" in parts:
            there = {element.number for element in index.elements if element.kind == parts["kind"] and element.number}
            if missing := [number for number in parts["numbers"] if number not in there]:
                raise AppError(f"This document has no {parts['kind']} {', '.join(str(number) for number in missing[:MOST_NAMED])}. "
                               f"It has {len(there)}.")

    # Start, Resume and Retry

    def still_there(self, job_no: int) -> tuple[sqlite3.Row, Operation]:
        """The operation and the models are the ones of the overview. Read outside any transaction."""
        with self.catalogue.reading() as db:
            row = self.row(db, job_no)
        operation = self.operation_of(row)
        for route in self.routes_in(row).values():
            self.routes.find(route)
        return row, operation

    def check_models(self, row: sqlite3.Row, operation: Operation, loaded: bool = False) -> None:
        """Before Start: the models that would be used now, and what fits in them, are the ones of the overview."""
        routes = self.routes_in(row)
        chosen = self.choose_routes(operation, json.loads(row["request"]))
        if {role: (route.name, route.fingerprint, route.level) for role, route in chosen.items()} != \
                {role: (route.name, route.fingerprint, route.level) for role, route in routes.items()}:
            raise AppError("Another model was chosen since the overview was made.")
        limits, names = self.limits_now(routes, loaded), {role: route.name for role, route in routes.items()}
        plan = self.plan_in(row)
        if changed := analysis_plan.what_changed(operation, plan, limits, names):
            raise AppError(changed)

    @staticmethod
    def plan_in(row: sqlite3.Row) -> dict[str, Any] | None:
        return json.loads(row["plan"]) if row["plan"] else None

    def blocked(self, row: sqlite3.Row, operation: Operation, limits: Mapping[str, Limits] | None = None) -> str | None:
        """Why this job can't do its work with its models as they are now, or None."""
        routes = self.routes_in(row)
        return analysis_plan.what_blocks(operation, self.plan_in(row), limits or self.limits_now(routes),
                                         {role: route.name for role, route in routes.items()})

    @staticmethod
    def most_calls(db: sqlite3.Connection, operation: Operation, job_no: int, where: str = "1") -> int:
        """The most requests for the steps that are not settled, one run."""
        return sum(operation.stage(stage).most_calls * count for stage, count in db.execute(
            "SELECT u.stage, count(*) FROM analysis_units u JOIN job_items i USING (job_no, ordinal) "
            f"WHERE u.job_no = ? AND u.state IN ('waiting', 'failed') AND {where} GROUP BY u.stage", (job_no,)))

    def starting(self, job_no: int) -> Any:
        try:
            row, operation = self.still_there(job_no)
        except AppError as error:
            raise AppError(f"{error} Look at the overview again before Start.") from error
        request = json.loads(row["request"])
        try:
            self.check_models(row, operation, loaded=True)
        except AppError as error:
            raise AppError(f"{error} Look at it again before Start.") from error
        if reason := self.blocked(row, operation):
            raise AppError(reason)

        def check(db: sqlite3.Connection) -> None:
            def compared(source: Any) -> tuple[Any, ...]:
                return source["asset_id"], source["number"], source["sha256"], source["excluded"]

            before = db.execute("SELECT * FROM analysis_sources WHERE job_no = ? ORDER BY position", (job_no,)).fetchall()
            try:
                self.scope_name(db, request["scope"])
                after = self.sources(db, operation, request["scope"])
            except AppError as error:
                raise AppError("The documents changed since the overview was made. Look at it again before Start.") from error
            # Another title sorts them in another order, and changes nothing.
            if sorted(map(compared, before), key=str) != sorted(map(compared, after), key=str):
                raise AppError("The documents changed since the overview was made. Look at it again before Start.")
            baselines = {each["asset_id"]: each["baseline"] for each in after}
            if any(json.loads(each["baseline"]) != baselines[each["asset_id"]] for each in before):
                raise AppError("The metadata of a document changed since the overview was made. Look at it again before Start.")
            self.approve(db, job_no, 1, self.most_calls(db, operation, job_no),
                         db.execute("SELECT count(*) FROM job_items JOIN document_analysis_items USING (job_no, ordinal) "
                                    "WHERE job_no = ? AND state = 'planned' AND part = 'read'", (job_no,)).fetchone()[0])

        return check

    @staticmethod
    def approve(db: sqlite3.Connection, job_no: int, run_revision: int, calls: int, documents: int) -> None:
        db.execute("INSERT INTO analysis_runs (job_no, run_revision, documents, max_calls, approved) VALUES (?, ?, ?, ?, ?)",
                   (job_no, run_revision, documents, calls, now()))

    @staticmethod
    def run_of(db: sqlite3.Connection, job_no: int) -> sqlite3.Row | None:
        return db.execute("SELECT * FROM analysis_runs WHERE job_no = ? ORDER BY run_revision DESC LIMIT 1", (job_no,)).fetchone()

    def retry_offer(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
        """What a click on Retry approves: the documents that failed, and the most requests for them."""
        state = db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0]
        if state not in ("done_with_errors", "failed"):
            return None
        failed = dict(db.execute("SELECT ordinal, part FROM job_items JOIN document_analysis_items USING (job_no, ordinal) "
                                 "WHERE job_no = ? AND state = 'failed'", (job_no,)).fetchall())
        documents = len(failed)
        run = self.run_of(db, job_no)
        try:
            operation = self.operation_of(self.row(db, job_no))
        except AppError:
            return None
        if not documents or not run:
            return None
        # The steps that need them run after them, also those that ran before.
        later = [ordinal for ordinal in analysis_steps.after(db, job_no, list(failed)) if ordinal not in failed]
        calls = self.most_calls(db, operation, job_no, "i.state = 'failed'") + sum(
            operation.stage(stage).most_calls * count for stage, count in db.execute(
                "SELECT stage, count(*) FROM analysis_units WHERE job_no = ? AND ordinal IN (SELECT value FROM json_each(?)) GROUP BY stage",
                (job_no, json.dumps(later))))
        steps = sum(part != "read" for part in failed.values())
        return {"documents": documents - steps, **({"steps": steps} if steps else {}), "calls": calls, "run_revision": run["run_revision"]}

    def gap_offer(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
        """What a click on "Write without them" approves: the documents that could not be read, and the most requests for
        the steps that were blocked."""
        if db.execute("SELECT state FROM jobs WHERE job_no = ?", (job_no,)).fetchone()[0] not in ("done_with_errors", "failed"):
            return None
        failed, run = analysis_steps.failed_documents(db, job_no), self.run_of(db, job_no)
        try:
            operation = self.operation_of(self.row(db, job_no))
        except AppError:
            return None
        if not failed or not run:
            return None
        return {"documents": len(failed), "calls": self.most_calls(db, operation, job_no, "i.state = 'needs_review'"),
                "run_revision": run["run_revision"]}

    def write_without(self, job_no: int, approval: Any) -> int:
        """Goes on without the documents that could not be read, as the user decided."""
        return self.jobs.resume(job_no, ("needs_review",), approval)

    def resuming(self, job_no: int, states: tuple[str, ...], approval: Any) -> Any:
        row, operation = self.still_there(job_no)
        if reason := self.blocked(row, operation, self.limits_now(self.routes_in(row), loaded=True)):
            raise AppError(reason)

        def check(db: sqlite3.Connection) -> None:
            self.caller.forget(job_no)
            if states == ("stopped",):
                return
            without = "needs_review" in states
            offer = self.gap_offer(db, job_no) if without else self.retry_offer(db, job_no)
            if not offer:
                raise AppError(f"Job #{job_no} has nothing to retry now.")
            if not isinstance(approval, dict) or {name: approval.get(name) for name in ("calls", "run_revision")} != \
                    {name: offer[name] for name in ("calls", "run_revision")}:
                raise AppError(f"{'Writing without them' if without else 'Retry'} sends up to {plural(offer['calls'], 'request')}"
                               + ("" if without else f" for {plural(offer['documents'] + offer.get('steps', 0), 'document')}")
                               + f". Look at the job, and click {'the button' if without else 'Retry'} there.")
            self.approve(db, job_no, offer["run_revision"] + 1, offer["calls"], offer["documents"])
            if without:
                analysis_steps.accept(db, job_no, offer["run_revision"] + 1)
                return
            analysis_steps.unblock(db, job_no)
            db.execute(
                "UPDATE analysis_units SET state = 'waiting', code = NULL, reason = NULL, updated = ? WHERE job_no = ? "
                "AND state = 'failed' AND ordinal IN (SELECT ordinal FROM job_items WHERE job_no = ? AND state = 'failed')",
                (now(), job_no, job_no))

        return check

    # Running

    def endpoint(self, db: sqlite3.Connection, job_no: int, ordinal: int) -> Any:
        """The server of the next step of a document."""
        try:
            row = self.row(db, job_no)
            operation, routes = self.operation_of(row), self.routes_in(row)
            stage = db.execute("SELECT stage FROM analysis_units WHERE job_no = ? AND ordinal = ? AND state = 'waiting' "
                               "ORDER BY position LIMIT 1", (job_no, ordinal)).fetchone()
            role = operation.stage(stage[0]).role if stage else None
            return models.endpoint_of(*self.routes.find(routes[role])) if role else None
        except AppError:
            return None  # The item says what is wrong.

    def open_item(self, item: Item) -> Work:
        with self.catalogue.reading() as db:
            row = self.row(db, item.job_no)
            analysis_steps.check(db, item.job_no, item.ordinal)
            about = db.execute("SELECT part, label, coverage FROM document_analysis_items WHERE job_no = ? AND ordinal = ?",
                               (item.job_no, item.ordinal)).fetchone()
            source = {"title": about["label"]} if about["part"] != "read" else dict(db.execute(
                "SELECT s.* FROM analysis_sources s JOIN document_analysis_items i USING (job_no, position) "
                "WHERE i.job_no = ? AND i.ordinal = ?", (item.job_no, item.ordinal)).fetchone())
            units = db.execute("SELECT * FROM analysis_units WHERE job_no = ? AND ordinal = ? ORDER BY position",
                               (item.job_no, item.ordinal)).fetchall()
            run = self.run_of(db, item.job_no)["run_revision"]
            job_id = db.execute("SELECT job_id FROM jobs WHERE job_no = ?", (item.job_no,)).fetchone()[0]
        path = None
        if about["part"] == "read":
            source["baseline"], path = json.loads(source["baseline"]), self.path_of(source["asset_id"], source["number"])
        return Work(self.operation_of(row), json.loads(row["request"]), self.routes_in(row), source, path, run,
                    bool(json.loads(about["coverage"] or "{}").get("complete")), about["part"], job_id, units)

    @staticmethod
    def open_session(item: Item, work: Work) -> JobSession:
        """The session of a document: one file, also for the attempts after Resume and Retry."""
        source = work.source
        session = JobSession(work.job_id, item.operation_id, {
            "number": item.job_no, "ordinal": item.ordinal, **({"document": f"{source['asset_id']}_v{source['number']}"} if work.path else {}), "title": source["title"],
            "operation": work.operation.name, "operation_revision": work.operation.revision, "options": work.request["options"],
            **AnalysisJobs.asked_by(work.request, work.operation), "models": {role: route.name for role, route in work.routes.items()}})
        session.write("attempt", attempt=item.generation, run=work.run_revision)
        return session

    def save(self, item: Item, run: int, position: int, state: str, result: Any = None, seconds: float | None = None,
             code: str | None = None, reason: str | None = None) -> None:
        """What came out of a step, if this attempt is still the one that counts."""
        def change(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT state, generation FROM job_items WHERE job_no = ? AND ordinal = ?",
                             (item.job_no, item.ordinal)).fetchone()
            if tuple(row) != ("running", item.generation):
                raise ItemFailed("Stopped.", "stopped")
            db.execute(
                "UPDATE analysis_units SET state = ?, run_revision = ?, generation = ?, result = coalesce(?, result), "
                "seconds = coalesce(?, seconds), code = ?, reason = ?, updated = ? WHERE job_no = ? AND ordinal = ? AND position = ?",
                (state, run, item.generation, None if result is None else json.dumps(result, ensure_ascii=False), seconds, code,
                 reason, now(), item.job_no, item.ordinal, position))

        self.catalogue.write(change)

    def exclude(self, item: Item, reason: str) -> None:
        self.catalogue.write(lambda db: db.execute(
            "UPDATE analysis_units SET state = 'excluded', reason = ?, updated = ? WHERE job_no = ? AND ordinal = ? "
            "AND state IN ('waiting', 'answered', 'failed')", (reason, now(), item.job_no, item.ordinal)))

    async def run(self, jobs: Jobs, item: Item) -> None:
        """One document: its steps, several at the same time where they don't need each other, and then its result."""
        key = (item.job_no, item.ordinal)
        sessions: list[JobSession] = []
        end: dict[str, Any] = {"state": "stopped"}
        try:
            await self.do_steps(jobs, item, key, sessions)
            end = {"state": "done"}
        except Halt as halt:
            end = {"state": "failed", "reason": str(halt)}
            await jobs.record(jobs.halt, item.job_no, str(halt))
            raise ItemFailed(str(halt), "halted") from halt
        except ItemFailed as failure:
            if isinstance(failure, analysis_steps.SourcesGone):
                await jobs.record(self.catalogue.write, lambda db, failure=failure: analysis_steps.withdraw(db, item, failure))
            if failure.code != "stopped":
                end = {"state": "failed" if failure.after is None else "again", "reason": failure.reason}
            if failure.skipped:
                await jobs.record(self.exclude, item, failure.reason)
            raise
        except AppError as error:
            end = {"state": "failed", "reason": str(error)}
            raise ItemFailed(str(error), "unreadable") from error
        finally:
            self.active.pop(key, None)
            for session in sessions:
                await jobs.record(lambda session=session: session.write("finished", **end))

    async def do_steps(self, jobs: Jobs, item: Item, key: tuple[int, int], sessions: list[JobSession]) -> None:
        work = await jobs.record(self.open_item, item)
        session = await jobs.record(self.open_session, item, work)
        sessions.append(session)
        now_doing = self.active[key] = Active(work.source["title"])
        index = await jobs.local(self.index_of, work.path, work.source["sha256"]) if work.path else None
        context = Context(jobs, self.caller, item, work.operation, work.request, work.source, work.path, index,
                          work.routes, work.run_revision, work.complete, self.assets, self.library, work.part, box=self.box)
        steps = [unit for unit in work.units if unit["stage"] != FINISH.name]
        last = next((unit for unit in work.units if unit["stage"] == FINISH.name), None)
        # By position, as steps that run at the same time end in any order.
        results: dict[int, Any] = {unit["position"]: json.loads(unit["result"]) for unit in steps if unit["state"] in ("answered", "done")}
        # A step that failed for good in this run stays so. Only Retry asks for it again.
        failures: dict[int, StepFailed] = {unit["position"]: StepFailed(unit["reason"], unit["code"]) for unit in steps
                                           if unit["state"] == "failed" and unit["run_revision"] == work.run_revision}

        def in_order(found: dict[int, Any]) -> list[Any]:
            return [found[position] for position in sorted(found)]

        async def do_step(unit: sqlite3.Row) -> None:
            position, selector = unit["position"], json.loads(unit["selector"])
            stage = work.operation.stage_of(unit["stage"], selector)
            step = Step(item.job_no, item.ordinal, position, item.generation, work.run_revision, stage,
                        work.routes[stage.role], session=session) if stage.role else None
            await jobs.record(lambda: session.write("step", position=position, stage=unit["stage"], label=unit["label"]))
            now_doing.steps[position] = ActiveStep(stage.name, unit["label"], step)
            began = time.monotonic()
            try:
                result = await work.operation.run(
                    replace(context, step=step, results=in_order({place: each for place, each in results.items() if place < position})),
                    Unit(unit["key"], unit["stage"], unit["label"], selector))
            except StepFailed as failure:
                failures[position] = failure
                await jobs.record(lambda: session.write("step_result", position=position, state="failed", reason=failure.reason))
                await jobs.record(self.save, item, work.run_revision, position, "failed", None, None, failure.code, failure.reason)
                return
            finally:
                now_doing.steps.pop(position, None)
            seconds = time.monotonic() - began - (step.waited if step else 0)
            results[position] = result
            await jobs.record(lambda: session.write("step_result", position=position, state="done", result=result))
            # A document of one step is done when its result is saved too.
            await jobs.record(self.save, item, work.run_revision, position, "done" if last else "answered", result, seconds)

        def part(unit: sqlite3.Row) -> Callable[[], Awaitable[None]]:
            return lambda: do_step(unit)

        for group in work.operation.groups([unit["stage"] for unit in steps]):
            if failures and work.part != "read":
                break  # The next one needs it.
            todo = [steps[place] for place in group if steps[place]["position"] not in results and steps[place]["position"] not in failures]
            if len(todo) == 1:
                await do_step(todo[0])
            elif todo:
                await jobs.together(item, [part(unit) for unit in todo])
        if failures:
            first = in_order(failures)[0]
            reason = first.reason if len(steps) == 1 else f"{len(failures)} of {len(steps)} steps failed. The first: {first.reason}"
            if last:
                await jobs.record(self.save, item, work.run_revision, last["position"], "failed", None, None, "blocked",
                                  "Other steps of this document failed.")
            raise ItemFailed(reason, first.code)
        settled = last or steps[0]
        now_doing.steps[settled["position"]] = ActiveStep(FINISH.name, FINISH.title)
        began = time.monotonic()

        def finish() -> None:
            with jobs.side_effect(item):
                work.operation.finish(context, in_order(results))

        try:
            await jobs.local(finish)
        except AppError as error:
            if last:
                await jobs.record(self.save, item, work.run_revision, last["position"], "failed", None, None, "not_saved", str(error))
            raise ItemFailed(str(error), "not_saved") from error
        await jobs.record(self.save, item, work.run_revision, settled["position"], "done", None,
                          time.monotonic() - began if last else None)

    # What the views show

    def times(self, db: sqlite3.Connection, job_no: int, basis: str, operation: Operation) -> dict[str, tuple[float, str]]:
        """How long a step of each stage takes: in this job, else in earlier ones like it, else as the operation says."""
        found = {}
        for stage in (*operation.stages, FINISH):
            sample = [row[0] for row in db.execute(
                "SELECT seconds FROM analysis_units WHERE job_no = ? AND stage = ? AND state = 'done' AND seconds IS NOT NULL "
                "ORDER BY updated DESC LIMIT ?", (job_no, stage.name, SAMPLES))]
            kind = "measured"
            if not sample:
                kind = "estimated"
                sample = [row[0] for row in db.execute(
                    "SELECT seconds FROM analysis_units WHERE stage = ? AND state = 'done' AND seconds IS NOT NULL AND job_no IN "
                    "(SELECT job_no FROM analysis_requests WHERE basis = ? AND job_no != ? ORDER BY job_no DESC LIMIT ?) "
                    "ORDER BY updated DESC LIMIT ?", (stage.name, basis, job_no, EARLIER_JOBS, SAMPLES))]
            typical = analysis_progress.typical(sample)
            if typical is None:
                typical = stage.seconds
            if typical is not None:
                found[stage.name] = (typical, kind)
        return found

    def at_once(self, job_no: int, routes: dict[str, Route]) -> tuple[int, Any]:
        """How many agents can work on a job now, beside other jobs, and the server that it waits for."""
        limit, waits_for = self.jobs.speed.agents, None
        for route in routes.values():
            try:
                endpoint = models.endpoint_of(*self.routes.find(route))
            except AppError:
                continue
            limit = min(limit, self.jobs.slots.limit(endpoint))
            if self.jobs.slots.pause(endpoint):
                waits_for = endpoint
        others = sum(1 + running.helpers for (number, _), running in list(self.jobs.running.items()) if running.lane == "model" and number != job_no)
        return min(limit, max(1, self.jobs.speed.agents - others)), waits_for

    def pieces(self, db: sqlite3.Connection, job_no: int, times: dict[str, tuple[float, str]], pause: float,
               stage: str | None = None) -> list[Piece]:
        """What is left: a piece for the steps of a document that follow each other, and one for each step that can run
        beside others. stage: only the steps of one."""
        operation = self.operation_of(self.row(db, job_no))
        left: dict[int, list[tuple[str, int]]] = {}
        waits: dict[int, float] = {}
        for row in db.execute(f"""
                SELECT u.ordinal, u.stage, count(*) AS count,
                       CASE WHEN i.state = 'retry_wait' THEN (julianday(i.retry_at) - julianday(?)) * 86400 ELSE 0 END AS wait
                FROM analysis_units u JOIN job_items i USING (job_no, ordinal)
                WHERE u.job_no = ? AND u.state = 'waiting' AND i.state IN ('planned', {", ".join("?" for _ in OPEN_ITEMS)})
                GROUP BY u.ordinal, u.stage ORDER BY u.ordinal, min(u.position)""", (now(), job_no, *OPEN_ITEMS)):
            if stage in (None, row["stage"]):
                left.setdefault(row["ordinal"], []).append((row["stage"], row["count"]))
                waits[row["ordinal"]] = max(0.0, row["wait"])
        found: list[Piece] = []
        needs: dict[int, list[int]] = {}
        if stage is None:
            for ordinal, needed in db.execute("SELECT ordinal, input FROM analysis_step_inputs WHERE job_no = ?", (job_no,)):
                if needed in left:
                    needs.setdefault(ordinal, []).append(needed)
        # A job with very many steps is not played through step by step: then a document is one piece.
        apart = sum(count for counts in left.values() for _, count in counts) <= analysis_progress.MOST_PLAYED
        ends: dict[int, int] = {}
        for ordinal, counts in left.items():
            active = self.active.get((job_no, ordinal))
            doing = list(active.steps.values()) if active else []
            wait = 0.0 if active else max(waits[ordinal], pause)
            after = tuple(ends[needed] for needed in needs.get(ordinal, ()) if needed in ends)

            def ran(names: set[str]) -> list[float]:
                """How long the steps of these stages that run have run, at most their own time."""
                return [min(time.monotonic() - each.step.sent, times[each.stage][0] * (1 - analysis_progress.FLOOR)) if each.step and each.step.sent else 0.0
                        for each in doing if each.stage in names and each.stage in times]

            if any(name not in times for name, _ in counts):
                found.append(Piece(None, "documents", after))
                ends[ordinal] = len(found) - 1
                continue
            for group in operation.groups([name for name, _ in counts]) if apart else [range(len(counts))]:
                these = [counts[place] for place in group]
                running = ran({name for name, _ in these})
                together = apart and operation.stage(these[0][0]).together
                single = [times[name][0] for name, count in these for _ in range(count)] if together else [sum(times[name][0] * count for name, count in these)]
                first = len(found)
                found += [Piece(seconds, "documents", after, running=running[place] if place < len(running) else None, wait=wait)
                          for place, seconds in enumerate(single)]
                after = tuple(range(first, len(found)))
            if len(after) > 1:  # What needs the document needs all of its last steps.
                found.append(Piece(0.0, "documents", after))
            ends[ordinal] = len(found) - 1
        return found

    def progress(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any] | None:
        """How far a job is, the same for every view: settled steps of all steps, and the time that is left (§5.3)."""
        job = db.execute("SELECT state, ended FROM jobs WHERE job_no = ?", (job_no,)).fetchone()
        run = self.run_of(db, job_no)
        if job["state"] == "scanning":
            return None
        revision = run["run_revision"] if run else 0
        results = analysis_results.counts(db, job_no)
        kept = (job_no, job["ended"], revision, results and (results["revision"], *(str(each) for each in results["tables"])),
                str(analysis_outputs.latest(db, job_no)))
        settled = job["ended"] is not None and not any(number == job_no for number, _ in list(self.jobs.running))
        if settled and kept in self.settled:
            return self.settled[kept]
        row = self.row(db, job_no)
        operation = operations.OPERATIONS.get(row["operation"])
        counts: dict[str, dict[str, int]] = {}
        for stage, state, count in db.execute("""
                SELECT u.stage, CASE WHEN u.state IN ('waiting', 'answered') AND i.state = 'failed' THEN 'failed' ELSE u.state END AS now, count(*)
                FROM analysis_units u JOIN job_items i USING (job_no, ordinal) WHERE u.job_no = ? GROUP BY u.stage, now""", (job_no,)):
            counts.setdefault(stage, {})[state] = count
        items = {(state, bool(planned)): count for state, planned, count in db.execute("""
            SELECT i.state, EXISTS (SELECT 1 FROM analysis_units u WHERE u.job_no = i.job_no AND u.ordinal = i.ordinal) AS planned,
                   count(*) FROM job_items i JOIN document_analysis_items d USING (job_no, ordinal)
            WHERE i.job_no = ? AND d.part = 'read' GROUP BY i.state, planned""", (job_no,))}
        blocked = db.execute("SELECT count(*) FROM job_items WHERE job_no = ? AND state = 'needs_review' AND error_code = ?",
                             (job_no, analysis_steps.BLOCKED)).fetchone()[0]
        made = analysis_outputs.latest(db, job_no)
        documents = {state: count for (state, planned), count in items.items() if planned}

        def finished(each: dict[str, int]) -> int:
            return sum(each.get(state, 0) for state in ("done", "failed", "excluded"))

        total = sum(sum(each.values()) for each in counts.values())
        done = sum(finished(each) for each in counts.values())
        if job["state"] == "running":
            # The last step ends with the job: a job that runs is never at 100%.
            done = min(done, total - 1)
        stages = []
        for stage in (*operation.stages, FINISH) if operation else ():
            if stage.name in counts:
                each = counts[stage.name]
                stages.append({"stage": stage.name, "title": stage.title, "unit": list(stage.unit), "done": finished(each),
                               "total": sum(each.values()), "failed": each.get("failed", 0), "seconds_left": None})
        shown = {
            "unit": "steps", "run_revision": revision, "done": done, "total": total,
            "documents": {"done": sum(documents.get(state, 0) for state in ("done", "failed", "needs_review", "skipped")),
                          "total": sum(documents.values()),
                          "skipped": sum(count for (_, planned), count in items.items() if not planned)},
            "stages": stages, "current": [], "active": 0, "limit": None,
            "failed": sum(each.get("failed", 0) for each in counts.values()), "blocked": blocked,
            "pending_review": results["documents_to_review"] if results else 0, "results": results,
            # Whether a click can make a table of what was found: only when the job made none, such as after Stop.
            "can_save": bool(operation and operation.table and results and results["states"].get("found")
                             and not made and not blocked and not results["tables"]),
            # For a job that makes one document or table: what it made, and whether it can go on without what failed.
            "makes": bool(operation and operation.steps and analysis_steps.has_steps(db, job_no)), "output": made, "gap": self.gap_offer(db, job_no) if blocked else None,
            "calls": {"sent": run["calls"], "most": run["max_calls"]} if run else None,
            "seconds_left": None, "eta_basis": None, "wait_reason": None,
        }
        if job["state"] == "running" and operation:
            self.add_now(db, job_no, row, operation, shown)
        if settled:
            self.settled[kept] = shown
            while len(self.settled) > 500:
                self.settled.pop(next(iter(self.settled)), None)
        return shown

    def add_now(self, db: sqlite3.Connection, job_no: int, row: sqlite3.Row, operation: Operation, shown: dict[str, Any]) -> None:
        """What a job that runs does now, how long it still takes, and why it waits."""
        active = [(ordinal, each) for (number, ordinal), each in sorted(self.active.items()) if number == job_no]
        limit, waits_for = self.at_once(job_no, self.routes_in(row))
        pause = self.jobs.slots.pause(waits_for) if waits_for else 0.0
        titles = {stage.name: stage.title for stage in (*operation.stages, FINISH)}
        shown |= {
            "active": len(active), "limit": limit,
            "current": [{"name": each.title, **doing_now([step for _, step in sorted(each.steps.items())], titles), "ordinal": ordinal} for ordinal, each in active[:SHOWN_NOW]],
        }
        if pause:
            shown["wait_reason"] = f"{waits_for.name} asked to wait {round(pause) or 1} s."
        elif not active:
            shown["wait_reason"] = self.jobs.waiting.get(job_no)
        if shown["wait_reason"] and not pause:
            return  # Nobody knows for how long.
        times = self.times(db, job_no, row["basis"], operation)
        places = {"documents": max(limit, 1)}
        left = analysis_progress.seconds_left(self.pieces(db, job_no, times, pause), places)
        if left is not None:
            open_stages = [each["stage"] for each in shown["stages"] if each["done"] < each["total"]]
            shown["seconds_left"] = max(1, round(left))
            # A time that the operation gives itself, such as for saving, doesn't make the whole a guess.
            guessed = any(times[name][1] == "estimated" and operation.stage(name).seconds is None for name in open_stages)
            shown["eta_basis"] = "estimated" if guessed else "measured"
            return
        for each in shown["stages"]:
            # Not for a step that is over at once, such as saving: that says nothing about the rest.
            if each["stage"] in times and each["done"] < each["total"] and operation.stage(each["stage"]).seconds is None:
                part = analysis_progress.seconds_left(self.pieces(db, job_no, times, pause, each["stage"]), places)
                each["seconds_left"] = max(1, round(part)) if part else None

    def overview(self, db: sqlite3.Connection, job_no: int) -> dict[str, Any]:
        """What Start approves, in lines for people and as values."""
        row = self.row(db, job_no)
        request, routes, operation = json.loads(row["request"]), self.routes_in(row), operations.OPERATIONS.get(row["operation"])
        if not operation:
            return {"lines": ["This version of Earth Explorer doesn't have this analysis any more."]}
        planned, combining = (db.execute("SELECT count(DISTINCT ordinal) FROM analysis_units JOIN document_analysis_items USING (job_no, ordinal) "
                                         "WHERE job_no = ? AND part = ?", (job_no, part)).fetchone()[0] for part in ("read", "combine"))
        scope = request["scope"]
        where = "of the whole library" if "library" in scope else "that you named" if "documents" in scope else \
            f"with results in job #{scope[RESULTS]['job']}" if RESULTS in scope else "of the collection"
        about, plan = self.asked_by(request, operation), self.plan_in(row)
        names = {role: route.name for role, route in routes.items()}
        # Only while it waits: whether Start would still take it, as far as this is known without asking a server.
        stale = blocked = None
        if self.jobs and self.jobs.job_row(db, job_no)["state"] == "waiting_for_start":
            try:
                self.operation_of(row)
                self.check_models(row, operation)
                blocked = self.blocked(row, operation)
            except AppError as error:
                stale = f"{error} Look again for a new overview."
        lines = [*filter(None, [request.get("elsewhere")]), f"Asked for by {about['requester']}. Specialization: {about['specialization']}.", f"{plural(planned, 'document')} {where}, as {'it is' if planned == 1 else 'they are'} now. "
                 "What is added later is not read."]
        if operation.steps and planned:
            lines[-1] += f" {plural(combining, 'step')} to combine what they say, and then one to write." if combining else ""
        lines += [f"{option.title}: {option.said(value)}"
                  for name, option in operation.options.items() if (value := request["options"].get(name)) is not None]
        if request["parts"]:
            numbers = request["parts"].get("numbers")
            lines.append(f"Only {request['parts']['kind']} {', '.join(map(str, numbers))}" if numbers else f"Every {request['parts']['kind']}")
        why = {"request": "asked for", "agent": "the model of this agent", "task": "chosen for this task", "default": "chosen for all tasks", "chat": "the model of the chat"}
        for role, route in routes.items():
            part = f"Model to {role}" if len(routes) > 1 else "Model"
            lines.append(f"{part}: {route.name}, {why[route.reason]}. " + (
                "It runs on this computer, and nothing leaves it." if route.here else
                f"It runs at {route.host}: what the job reads of the documents is sent there."))
        steps = dict(db.execute("SELECT stage, count(*) FROM analysis_units WHERE job_no = ? GROUP BY stage", (job_no,)))
        asking = [stage for stage in operation.stages if stage.role and steps.get(stage.name)]
        least = sum(steps[stage.name] for stage in asking)
        most = sum(steps[stage.name] * stage.most_calls for stage in asking)
        if asking:
            lines.append(f"{f'At least {plural(least, 'request')}' if operation.by_agent else f'{plural(least, 'request')} when all goes well'}, and at most {most:,}. Each sends at most "
                         f"{max(stage.input_characters for stage in asking):,} characters{' and an image' if any(stage.images for stage in asking) else ''}, and gets at most "
                         f"{max(stage.output_tokens for stage in asking):,} tokens.")
        lines += analysis_plan.lines(operation, plan, names)
        if planned:
            baselines = []
            for asset_id, text in db.execute(
                    "SELECT s.asset_id, s.baseline FROM analysis_sources s JOIN document_analysis_items i USING (job_no, position) "
                    "WHERE s.job_no = ? AND i.coverage IS NOT NULL", (job_no,)).fetchall():
                baseline = json.loads(text)
                if request["options"].get("write") == "overwrite":
                    # Start is refused when a value changed since, so what is there now is what was there then.
                    for name, each in baseline.items():
                        each["typed"] = each["value"] is not None and analysis_results.typed(db, asset_id, name)
                baselines.append(baseline)
            lines += operation.remarks(request, baselines)
            lines.append(f"{operation.writes_for(request) if operation.writes_for else operation.writes} "
                         + ("Documents that can't be read are left out, and Retry adds them." if operation.gaps else
                            "When a document can't be read, nothing is written until you decide." if operation.steps else
                            "A document of which a step fails is left as it is."))
        if request.get("repeated"):
            lines.append(f"{plural(request['repeated'], 'document')} named twice, read once.")
        skipped = db.execute("SELECT count(*) FROM job_items i WHERE job_no = ? AND NOT EXISTS (SELECT 1 FROM analysis_units u "
                             "WHERE u.job_no = i.job_no AND u.ordinal = i.ordinal)", (job_no,)).fetchone()[0]
        said = 0
        for code, text in operation.skips.items():
            count = db.execute("SELECT count(*) FROM job_items WHERE job_no = ? AND state = 'skipped' AND error_code = ?", (job_no, code)).fetchone()[0]
            if count:
                said += count
                lines.append(f"{plural(count, 'document')} not read: {text}")
        if skipped > said:
            lines.append(f"{skipped - said:,} not read: the list says why.")
        seconds = None
        if planned and not self.run_of(db, job_no):
            times = self.times(db, job_no, row["basis"], operation)
            seconds = analysis_progress.seconds_left(self.pieces(db, job_no, times, 0.0), {"documents": self.at_once(job_no, routes)[0]})
            lines.append(f"About {duration(seconds)}, as earlier jobs like it." if seconds else "How long it takes shows once it runs.")
        return {
            "lines": lines, **about, "stale": stale, "blocked": blocked, "operation": operation.name, "title": operation.title, "scope": scope, "options": request["options"], "parts": request["parts"],
            "models": [{"role": role, "name": route.name, "reason": route.reason, "here": route.here, "host": route.host}
                       for role, route in routes.items()],
            "limits": plan["limits"] if analysis_plan.usable(plan) else None,
            "calls": {"least": least, "most": most}, "skipped": skipped, "seconds": round(seconds) if seconds else None,
        }

    def describe_items(self, db: sqlite3.Connection, job_no: int, ordinals: list[int]) -> dict[int, dict[str, Any]]:
        found: dict[int, dict[str, Any]] = {}
        for row in db.execute("""
                SELECT i.ordinal, i.label, i.part, j.job_id, o.operation_id,
                       (SELECT count(*) FROM analysis_step_inputs s WHERE s.job_no = i.job_no AND s.ordinal = i.ordinal) AS inputs,
                       EXISTS (SELECT 1 FROM analysis_statements s WHERE s.operation_id = o.operation_id) AS written
                FROM document_analysis_items i JOIN jobs j USING (job_no) JOIN job_items o ON o.job_no = i.job_no AND o.ordinal = i.ordinal
                WHERE i.job_no = ? AND i.part != 'read' AND i.ordinal IN (SELECT value FROM json_each(?))""", (job_no, json.dumps(ordinals))):
            found[row["ordinal"]] = {
                "label": row["label"], "name": row["label"], "part": row["part"], "detail": f"from {row['inputs']:,} {'result' if row['inputs'] == 1 else 'results'}",
                **({"written": row["operation_id"]} if row["written"] else {}),
                **({"session": row["operation_id"]} if file_of(row["job_id"], row["operation_id"]).exists() else {}),
            }
        results: dict[int, dict[str, int]] = {}
        for ordinal, state, count in db.execute(
                "SELECT ordinal, state, count(*) FROM analysis_changes WHERE job_no = ? AND ordinal IN "
                "(SELECT value FROM json_each(?)) GROUP BY ordinal, state", (job_no, json.dumps(ordinals))):
            results.setdefault(ordinal, {})[state] = count
        labels = {ordinal: json.loads(after) for ordinal, after in db.execute(
            "SELECT ordinal, after FROM analysis_changes WHERE job_no = ? AND field = ? AND state = 'found' AND ordinal IN "
            "(SELECT value FROM json_each(?))", (job_no, analysis_results.LABELS, json.dumps(ordinals)))}
        for row in db.execute("""
                SELECT i.ordinal, j.job_id, o.operation_id, s.asset_id, s.number, s.title, s.excluded IS NOT NULL AS excluded,
                       (SELECT count(*) FROM analysis_units u WHERE u.job_no = i.job_no AND u.ordinal = i.ordinal) AS steps,
                       (SELECT count(*) FROM analysis_units u WHERE u.job_no = i.job_no AND u.ordinal = i.ordinal
                        AND u.state IN ('done', 'failed', 'excluded')) AS settled
                FROM document_analysis_items i JOIN analysis_sources s USING (job_no, position)
                JOIN jobs j USING (job_no) JOIN job_items o ON o.job_no = i.job_no AND o.ordinal = i.ordinal
                WHERE i.job_no = ? AND i.ordinal IN (SELECT value FROM json_each(?))""", (job_no, json.dumps(ordinals))):
            steps = f"{row['settled']:,} of {plural(row['steps'], 'step')}" if row["settled"] else plural(row["steps"], "step")
            found[row["ordinal"]] = {
                "label": row["title"], "name": row["title"], "asset_id": row["asset_id"], "version": row["number"],
                **({} if row["excluded"] else {"asset": f"{row['asset_id'][:8]}_v{row['number']}"}),
                "detail": f"read version {row['number']}" + (f" · {steps}" if row["steps"] else ""),
                # How many results it has in each state, for a line that says what became of it.
                **({"results": {state: results[row["ordinal"]][state] for state in analysis_results.STATES if state in results[row["ordinal"]]}}
                   if row["ordinal"] in results else {}),
                **({"labels": labels[row["ordinal"]]} if row["ordinal"] in labels else {}),
                **({"session": row["operation_id"]} if file_of(row["job_id"], row["operation_id"]).exists() else {}),
            }
        return found


def duration(seconds: float) -> str:
    return f"{max(1, round(seconds))} s" if seconds < 90 else f"{round(seconds / 60)} min" if seconds < 5400 else f"{seconds / 3600:.1f} h"
