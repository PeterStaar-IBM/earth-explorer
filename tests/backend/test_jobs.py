"""Jobs: the overview that waits for Start, the runner, its lanes, and what a restart does (jobs.py)."""

import asyncio
import json
import os
import tempfile
import sqlite3
import threading
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from earth_explorer import jobs as jobs_module
from earth_explorer import tools
from earth_explorer.jobs import ItemFailed, Jobs, Kind, add_item
from earth_explorer.settings import AppError
from earth_explorer.speed import Speed
from earth_explorer.store import database, pages
from earth_explorer.store.database import Catalogue


class FakeWork:
    """A kind of job for the tests: its plan adds the items that a test asks for, and each item does what it says."""

    def __init__(self, name="fake", lane="default"):
        self.name = name
        self.requests = {}
        self.behaviour = {}
        self.ran = []
        self.active = 0
        self.most = 0
        self.lock = threading.Lock()
        self.released = threading.Event()
        self.kind = Kind(
            name, f"Fake work {name}", ("thing", "things"), self.plan, self.run, lane=f"'{lane}'",
            overview=lambda db, job: {"asked": len(self.requests.get(job, ()))}, stop=self.stop,
            dry_run=lambda db, job: self.requests.get(job, {}).get("dry_run", False) if isinstance(
                self.requests.get(job), dict) else False,
        )

    def plan(self, jobs, job_no):
        # A test gives the request right after create(), and the runner may scan before that: wait for it.
        for _ in range(200):
            if job_no in self.requests:
                break
            time.sleep(0.01)
        request = self.requests[job_no]
        if request == "fail":
            raise AppError("The folder is gone.")
        things = request["things"] if isinstance(request, dict) else request

        def change(db):
            for ordinal, thing in enumerate(things, 1):
                add_item(db, job_no, ordinal, "skipped" if thing == "skip" else "planned",
                         "Not supported." if thing == "skip" else None)

        jobs.catalogue.write(change)

    def run(self, jobs, item):
        with self.lock:
            self.active += 1
            self.most = max(self.most, self.active)
        try:
            what = self.behaviour.get((item.job_no, item.ordinal), "ok")
            if callable(what):
                what = what(item)
            self.ran.append((item.job_no, item.ordinal, item.generation))
            if what == "block":
                self.released.wait(10)
                if item.stopped.is_set():
                    raise ItemFailed("Stopped.", "stopped")
            elif what == "slow":
                time.sleep(0.2)
            elif what == "fail":
                raise ItemFailed("Docling could not read this file.", "docling")
            elif what == "crash":
                raise ItemFailed("Docling stopped on this file.", "worker_stopped", worker_stopped=True)
            elif what == "changed":
                raise ItemFailed("The file changed since Start.", "changed", review=True)
            elif what == "bug":
                raise KeyError("oops")
        finally:
            with self.lock:
                self.active -= 1

    def stop(self, item):
        self.released.set()


class JobsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.folder / "home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.catalogue = Catalogue(self.folder / "catalogue.sqlite")
        self.addCleanup(self.catalogue.close)
        self.work = FakeWork()
        self.other = FakeWork("other")
        self.jobs = self.open()

    def open(self, threads=4):
        jobs = Jobs(self.catalogue, [self.work.kind, self.other.kind], lambda: Speed(threads, 16))
        jobs.start_runner()
        self.addCleanup(jobs.close)
        return jobs

    def ask(self, things, work=None, session=None):
        work = work or self.work
        job_no = self.jobs.create(work.name, "Things", session)
        work.requests[job_no] = things
        self.jobs.wake()
        return job_no

    def item_states(self, job_no):
        return [item["state"] for item in self.jobs.items_page(job_no)["items"]]

    def test_nothing_runs_before_start(self):
        job_no = self.ask(["a", "b", "skip"])
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
        time.sleep(0.3)
        self.assertEqual(self.work.ran, [])
        job = self.jobs.read(job_no)
        self.assertEqual((job["counts"], job["total"], job["overview"]), ({"planned": 2, "skipped": 1}, 2, {"asked": 3}))
        self.assertIsNotNone(job["expires"])
        # No way around Start: resume and retry refuse a job that has not started.
        for change in (self.jobs.resume, self.jobs.retry, self.jobs.stop):
            with self.assertRaises(AppError):
                change(job_no)
        self.jobs.start(job_no, job["revision"])
        self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertEqual(self.item_states(job_no), ["done", "done", "skipped"])
        self.assertEqual(sorted(ordinal for _, ordinal, _ in self.work.ran), [1, 2])

    def test_each_job_has_a_uuid_besides_its_number(self):
        first, second = self.ask(["a"]), self.ask(["b"])
        ids = [self.jobs.read(job_no)["id"] for job_no in (first, second)]
        self.assertEqual([str(uuid.UUID(id_)) for id_ in ids], ids)
        self.assertNotEqual(*ids)
        self.assertEqual(self.jobs.list_page(None, None, None, False)["jobs"][0]["id"], ids[1])

    def test_a_job_is_found_by_its_number_or_uuid(self):
        job_no = self.ask(["a"])
        job_id = self.jobs.read(job_no)["id"]
        for reference in (job_no, str(job_no), f"#{job_no}", job_id, job_id[:8], job_id[:8].upper(), job_id[:13]):
            self.assertEqual(self.jobs.find(reference), job_no)
        for reference in ("nothing", "abc", None, "abcdefg", "abcdefgh"):
            with self.assertRaises(AppError):
                self.jobs.find(reference)
        with self.assertRaisesRegex(AppError, "There is no job"):
            self.jobs.find("00000000")

    def test_a_job_gets_a_name_for_people_when_its_scan_ends(self):
        named = threading.Event()
        asked = []

        def namer(found):
            asked.append(found)
            named.set()
            return "Things to do"

        self.work.kind.name_facts = lambda db, job_no: {"job": job_no}
        # Only one runner: the one of setUp has no namer, and could scan the job first.
        self.jobs.close()
        jobs = Jobs(self.catalogue, [self.work.kind, self.other.kind], namer=namer)
        jobs.start_runner()
        self.addCleanup(jobs.close)
        job_no = jobs.create(self.work.name, "Things")
        self.work.requests[job_no] = ["a"]
        jobs.wake()
        self.assertEqual(jobs.wait(job_no), "waiting_for_start")
        self.assertTrue(named.wait(5))
        for _ in range(50):
            if jobs.read(job_no)["name"]:
                break
            time.sleep(0.05)
        self.assertEqual((jobs.read(job_no)["name"], asked), ("Things to do", [{"job": job_no, "dry_run": False}]))

    def test_migration_15_gives_the_jobs_from_before_a_uuid(self):
        sql = (database.MIGRATIONS / "0015_job_ids.sql").read_text()
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE jobs (job_no INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO jobs VALUES (?)", [(n,) for n in range(1, 51)])
            db.executescript(sql)
            ids = [row[0] for row in db.execute("SELECT job_id FROM jobs")]
            self.assertEqual(len(set(ids)), 50)
            for id_ in ids:
                self.assertEqual(uuid.UUID(id_).version, 4)
                self.assertEqual(str(uuid.UUID(id_)), id_)
            # A job saved without a UUID gets one; none loses or changes it.
            db.execute("INSERT INTO jobs (job_no) VALUES (51)")
            [added] = db.execute("SELECT job_id FROM jobs WHERE job_no = 51").fetchone()
            for change in ("NULL", "'other'"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(f"UPDATE jobs SET job_id = {change} WHERE job_no = 51")
        self.assertEqual(uuid.UUID(added).version, 4)
        self.assertNotIn(added, ids)

    def test_every_kind_waits_for_start(self):
        job_no = self.ask(["a"], self.other)
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
        time.sleep(0.3)
        self.assertEqual(self.other.ran, [])

    def test_start_needs_the_revision_that_was_shown(self):
        job_no = self.ask(["a", "b"])
        self.jobs.wait(job_no)
        shown = self.jobs.read(job_no)["revision"]
        revision = self.jobs.change_overview(job_no, lambda db: None)
        self.assertEqual(revision, shown + 1)
        with self.assertRaisesRegex(AppError, "overview changed"):
            self.jobs.start(job_no, shown)
        with self.assertRaisesRegex(AppError, "overview changed"):
            self.jobs.start(job_no, str(revision))
        self.jobs.start(job_no, revision)
        self.assertEqual(self.jobs.wait(job_no), "done")
        with self.assertRaisesRegex(AppError, "doesn't wait for Start"):
            self.jobs.change_overview(job_no, lambda db: None)

    def test_cancel(self):
        job_no = self.ask(["a"])
        self.jobs.wait(job_no)
        self.jobs.cancel(job_no)
        self.assertEqual(self.jobs.read(job_no)["state"], "cancelled")
        self.assertEqual(self.item_states(job_no), ["skipped"])
        with self.assertRaisesRegex(AppError, "can't start"):
            self.jobs.start(job_no, self.jobs.read(job_no)["revision"])

    def test_scans_that_end_without_start(self):
        nothing = self.ask(["skip", "skip"])
        self.assertEqual(self.jobs.wait(nothing), "done")
        self.assertEqual(self.jobs.read(nothing)["message"], "Nothing to do.")
        failed = self.ask("fail")
        self.assertEqual(self.jobs.wait(failed), "failed")
        self.assertEqual(self.jobs.read(failed)["message"], "The folder is gone.")
        dry = self.ask({"things": ["a"], "dry_run": True})
        self.assertEqual(self.jobs.wait(dry), "dry_run")
        with self.assertRaisesRegex(AppError, "can't start"):
            self.jobs.start(dry, 1)
        self.assertEqual(self.work.ran, [])

    def test_failures_retries_and_review(self):
        job_no = self.ask(["a", "b", "c", "d", "e"])
        self.jobs.wait(job_no)
        attempts = iter(["crash", "ok"])
        self.work.behaviour.update({
            (job_no, 1): "fail", (job_no, 2): "crash", (job_no, 3): lambda item: next(attempts),
            (job_no, 4): "changed", (job_no, 5): "bug",
        })
        self.jobs.start(job_no, 1)
        self.assertEqual(self.jobs.wait(job_no), "done_with_errors")
        items = {item["ordinal"]: item for item in self.jobs.items_page(job_no)["items"]}
        self.assertEqual((items[1]["state"], items[1]["reason"]), ("failed", "Docling could not read this file."))
        # A file that stops the worker twice fails; once is tried again.
        self.assertEqual((items[2]["state"], items[2]["attempts"]), ("failed", 2))
        self.assertEqual((items[3]["state"], items[3]["attempts"]), ("done", 2))
        self.assertEqual(items[4]["state"], "needs_review")
        self.assertEqual((items[5]["state"], items[5]["reason"]), ("failed", "KeyError: 'oops'"))
        self.assertEqual(self.jobs.items_page(job_no, "failed")["items"][0]["ordinal"], 1)
        # Retry runs the failed and changed items again.
        self.work.behaviour.clear()
        self.assertEqual(self.jobs.retry(job_no), 4)
        self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertEqual(set(self.item_states(job_no)), {"done"})

    def test_all_failed(self):
        job_no = self.ask(["a"])
        self.jobs.wait(job_no)
        self.work.behaviour[job_no, 1] = "fail"
        self.jobs.start(job_no, 1)
        self.assertEqual(self.jobs.wait(job_no), "failed")

    def test_stop_and_resume(self):
        job_no = self.ask(["a", "b", "c"])
        self.jobs.wait(job_no)
        self.work.behaviour[job_no, 1] = "block"
        self.jobs.close()
        self.jobs = self.open(2)
        self.jobs.start(job_no, 1)
        for _ in range(100):
            if self.work.active:
                break
            time.sleep(0.05)
        self.jobs.stop(job_no)
        self.assertEqual(self.jobs.wait(job_no, ("stopped",)), "stopped")
        for _ in range(100):
            if self.item_states(job_no)[0] == "stopped":
                break
            time.sleep(0.05)
        self.assertEqual(self.item_states(job_no), ["stopped", "stopped", "stopped"])
        self.work.behaviour.clear()
        self.assertEqual(self.jobs.resume(job_no), 3)
        self.assertEqual(self.jobs.wait(job_no), "done")

    def test_lanes_limit_what_runs_at_the_same_time(self):
        worker = FakeWork("converted", lane="worker")
        self.jobs.close()
        self.jobs = Jobs(self.catalogue, [worker.kind, self.work.kind], lambda: Speed(4, 16))
        self.jobs.start_runner()
        self.addCleanup(self.jobs.close)
        one = self.jobs.create("converted", "One")
        worker.requests[one] = ["a", "b", "c", "d"]
        two = self.ask(["a", "b", "c", "d", "e", "f"])
        for job_no in (one, two):
            self.jobs.wait(job_no)
        for ordinal in range(1, 7):
            worker.behaviour[one, ordinal] = "slow"
            self.work.behaviour[two, ordinal] = "slow"
        self.jobs.start(one, 1)
        self.jobs.start(two, 1)
        self.assertEqual(self.jobs.wait(one), "done")
        self.assertEqual(self.jobs.wait(two), "done")
        self.assertEqual(worker.most, 1)
        self.assertEqual(self.work.most, 3)

    def test_a_restart_gives_out_again_what_ran(self):
        job_no = self.ask(["a", "b"])
        self.jobs.wait(job_no)
        self.jobs.close()
        # As after a crash: one item ran, with an old lease and an attempt that never ended.
        def crashed(db):
            db.execute("UPDATE jobs SET state = 'running' WHERE job_no = ?", (job_no,))
            db.execute("UPDATE job_items SET state = 'running', generation = 1, attempts = 1, "
                       "lease_until = '2000-01-01T00:00:00.000Z' WHERE job_no = ? AND ordinal = 1", (job_no,))
            db.execute("UPDATE job_items SET state = 'waiting' WHERE job_no = ? AND ordinal = 2", (job_no,))
            db.execute("INSERT INTO job_attempts (job_no, ordinal, generation, started, worker) "
                       "VALUES (?, 1, 1, '2000', 'app')", (job_no,))

        self.catalogue.write(crashed)
        self.work.ran.clear()
        self.jobs = self.open()
        self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertIn((job_no, 1, 2), self.work.ran)
        with self.catalogue.reading() as db:
            outcomes = [tuple(row) for row in db.execute(
                "SELECT generation, outcome FROM job_attempts WHERE job_no = ? AND ordinal = 1 ORDER BY generation",
                (job_no,))]
        self.assertEqual(outcomes, [(1, "lost"), (2, "done")])

    def test_restart_during_stop_keeps_items_resumable(self):
        number = self.ask(["interrupted", "previously recovered"])
        self.jobs.wait(number)
        self.jobs.close()

        def interrupted(db):
            db.execute("UPDATE jobs SET state = 'stopped' WHERE job_no = ?", (number,))
            db.execute("UPDATE job_items SET state = CASE ordinal WHEN 1 THEN 'running' ELSE 'waiting' END "
                       "WHERE job_no = ?", (number,))

        self.catalogue.write(interrupted)
        self.jobs = self.open()
        self.assertEqual(self.item_states(number), ["stopped", "stopped"])
        self.assertEqual(self.jobs.resume(number), 2)
        self.assertEqual(self.jobs.wait(number), "done")

    def test_an_old_answer_is_not_kept(self):
        job_no = self.ask(["a"])
        self.jobs.wait(job_no)
        self.jobs.start(job_no, 1)
        self.jobs.wait(job_no)
        old = jobs_module.Item(job_no, 1, "x", 0, 1, None)
        self.catalogue.write(lambda db: self.jobs.finish_item(db, old, "failed", ItemFailed("late")))
        self.assertEqual(self.item_states(job_no), ["done"])

    def test_a_scan_that_a_restart_stopped_starts_again(self):
        self.jobs.close()
        job_no = self.jobs.create("fake", "Things")
        self.catalogue.write(lambda db: add_item(db, job_no, 1))
        self.work.requests[job_no] = ["a", "b"]
        self.jobs = self.open()
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
        self.assertEqual(self.item_states(job_no), ["planned", "planned"])

    def test_a_job_that_waits_too_long_is_cancelled(self):
        job_no = self.ask(["a"])
        self.jobs.wait(job_no)
        self.catalogue.write(lambda db: db.execute("UPDATE jobs SET expires = '2000-01-01' WHERE job_no = ?", (job_no,)))
        self.jobs.wake()
        self.assertEqual(self.jobs.wait(job_no, ("cancelled",)), "cancelled")
        self.assertEqual(self.jobs.read(job_no)["message"], "Not started within 24 hours.")

    def test_a_second_scan_of_a_scanned_job_changes_nothing(self):
        # The runner reads the scanning jobs, then checks the ones in progress: a scan that ends in between was given
        # out again, added its items twice, and failed the job (IntegrityError). It must change nothing.
        job_no = self.ask(["a", "b"])
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start")
        self.jobs.scan(job_no)
        job = self.jobs.read(job_no)
        self.assertEqual((job["state"], job["counts"]), ("waiting_for_start", {"planned": 2}))
        # A scan that fails after the job left scanning does not fail it either.
        self.work.requests[job_no] = "fail"
        self.jobs.scan(job_no)
        self.assertEqual(self.jobs.read(job_no)["state"], "waiting_for_start")

    def test_lists_in_pages(self):
        numbers = [self.ask(["a"]) for _ in range(3)] + [self.ask(["a"], self.other)]
        for job_no in numbers:
            self.jobs.wait(job_no)
        first = self.jobs.list_page(limit=2)
        self.assertEqual([job["number"] for job in first["jobs"]], numbers[::-1][:2])
        second = self.jobs.list_page(cursor=first["next_cursor"], limit=2)
        self.assertEqual([job["number"] for job in second["jobs"]], numbers[::-1][2:])
        self.assertFalse(second["has_more"])
        self.assertEqual([job["number"] for job in self.jobs.list_page("other")["jobs"]], numbers[3:])
        with self.assertRaisesRegex(AppError, "out of date"):
            self.jobs.list_page(cursor=pages.encode("sessions", ["a", "b"], "0"))
        with self.assertRaisesRegex(AppError, "out of date"):
            self.jobs.list_page("other", cursor=first["next_cursor"])
        with self.assertRaisesRegex(AppError, "no job #999"):
            self.jobs.read(999)
        # Clear finished jobs hides them in the views; they stay.
        self.jobs.cancel(numbers[0])
        states = [(job["number"], job["state"], job.get("message")) for job in self.jobs.list_page()["jobs"]]
        self.assertEqual(self.jobs.hide_finished(), 1, states)
        self.assertNotIn(numbers[0], [job["number"] for job in self.jobs.list_page()["jobs"]])
        self.assertIn(numbers[0], [job["number"] for job in self.jobs.list_page(hidden=True)["jobs"]])

    def test_a_running_job_is_found_behind_many_newer_ones(self):
        running = self.ask(["a"])
        self.work.behaviour[running, 1] = "block"
        self.jobs.wait(running)
        self.jobs.start(running, self.jobs.read(running)["revision"])
        self.addCleanup(self.work.released.set)
        newer = [self.ask(["a"]) for _ in range(50)]
        for job_no in newer:
            self.jobs.wait(job_no)
            self.jobs.cancel(job_no)
        self.assertNotIn(running, [job["number"] for job in self.jobs.list_page()["jobs"]])
        self.assertEqual([job["number"] for job in self.jobs.list_page(state="running")["jobs"]], [running])
        box = SimpleNamespace(jobs=self.jobs)
        found, _ = asyncio.run(tools.list_jobs(box, {"state": "running"}, lambda _: None))
        self.assertEqual([job["job"] for job in found["jobs"]], [running])
        # With the kind too, in pages, and without what waits for Start.
        self.assertEqual(self.jobs.list_page("other", state="running")["jobs"], [])
        waiting = self.ask(["a"])
        self.jobs.wait(waiting)
        self.assertEqual([job["number"] for job in self.jobs.list_page(state="running")["jobs"]], [running])
        first = self.jobs.list_page(limit=30, state="cancelled")
        second = self.jobs.list_page(cursor=first["next_cursor"], limit=30, state="cancelled")
        self.assertEqual([job["number"] for job in [*first["jobs"], *second["jobs"]]], newer[::-1])
        for other in ({}, {"state": "running"}, {"kind": "other", "state": "cancelled"}):
            with self.assertRaisesRegex(AppError, "out of date"):
                self.jobs.list_page(cursor=first["next_cursor"], **other)
        with self.assertRaisesRegex(AppError, "state of a job is one of"):
            self.jobs.list_page(state="busy")
        # The tool goes on with its cursor.
        listed, _ = asyncio.run(tools.list_jobs(box, {"state": "cancelled"}, lambda _: None))
        cursor = listed["note"].rpartition("cursor ")[2].rstrip(".")
        more, _ = asyncio.run(tools.list_jobs(box, {"state": "cancelled", "cursor": cursor}, lambda _: None))
        self.assertEqual([job["job"] for job in [*listed["jobs"], *more["jobs"]]], newer[::-1][:40])
        # When it ends, it leaves the list.
        self.work.released.set()
        self.jobs.wait(running, ("done",))
        self.assertEqual(self.jobs.list_page(state="running")["jobs"], [])

    def test_items_in_pages(self):
        job_no = self.ask(["a"] * 120)
        self.jobs.wait(job_no)
        first = self.jobs.items_page(job_no)
        self.assertEqual(len(first["items"]), 50)
        rest = self.jobs.items_page(job_no, cursor=first["next_cursor"], limit=100)
        self.assertEqual([item["ordinal"] for item in rest["items"]], list(range(51, 121)))
        self.assertEqual(self.jobs.items_page(job_no, state="done")["items"], [])

    def test_the_model_reads_jobs_and_failed_items(self):
        job_no = self.ask(["a", "b"])
        self.jobs.wait(job_no)
        self.work.behaviour[job_no, 2] = "fail"
        self.jobs.start(job_no, 1)
        self.jobs.wait(job_no)
        box = SimpleNamespace(jobs=self.jobs)
        content, summary = asyncio.run(tools.list_jobs(box, {}, lambda _: None))
        self.assertEqual(summary, "1 job")
        self.assertEqual({key: content["jobs"][0][key] for key in ("job", "state", "items", "done", "failed")},
                         {"job": job_no, "state": "done with errors", "items": 2, "done": 1, "failed": 1})
        content, summary = asyncio.run(tools.list_jobs(box, {"job": job_no}, lambda _: None))
        self.assertEqual(content["failed_items"], [{"name": "item 2", "reason": "Docling could not convert this file."}])
        self.assertEqual(summary, f"Job #{job_no}: done with errors")
        # By its UUID or the start of it, as the user gives it in the chat, with every item and the document it made.
        job_id = self.jobs.read(job_no)["id"]
        for reference in (job_id, job_id[:8], str(job_no), f"#{job_no}"):
            every, _ = asyncio.run(tools.list_jobs(box, {"job": reference, "items": "all"}, lambda _: None))
            self.assertEqual((every["job_id"], [item["state"] for item in every["all_items"]]), (job_id, ["done", "failed"]))
        for wrong in ({"job": "99"}, {"job": "nothing"}, {"job": 1, "items": "some"}, {"kind": 3}):
            with self.assertRaises(tools.ToolError):
                asyncio.run(tools.list_jobs(box, wrong, lambda _: None))
        self.assertNotIn("start", tools.TOOLS["list_jobs"].properties)

    def test_the_model_proposes_job_actions_and_changes_nothing(self):
        box = SimpleNamespace(jobs=self.jobs)
        propose = lambda arguments: asyncio.run(tools.propose_job_action(box, arguments, lambda _: None))  # noqa: E731
        job_no = self.ask(["a", "b"])
        self.jobs.wait(job_no)
        job = self.jobs.read(job_no)
        content, summary = propose({"job": job["id"][:8], "action": "start"})
        self.assertEqual({key: content["job_proposal"][key] for key in ("job", "job_id", "action", "revision")},
                         {"job": job_no, "job_id": job["id"], "action": "start", "revision": job["revision"]})
        self.assertEqual(summary, f"Start job #{job_no} (2 items)")
        self.assertEqual(self.jobs.read(job_no)["state"], "waiting_for_start")
        # Only what the state allows: a job that waits can't be stopped, resumed or retried.
        for action in ("stop", "resume", "retry", "explode"):
            with self.assertRaises(tools.ToolError):
                propose({"job": job["id"], "action": action})
        self.assertEqual(propose({"job": str(job_no), "action": "cancel"})[1], f"Cancel job #{job_no}")
        self.work.behaviour[job_no, 2] = "fail"
        self.jobs.start(job_no, job["revision"])
        self.jobs.wait(job_no)
        self.assertEqual(propose({"job": f"#{job_no}", "action": "retry"})[1], f"Retry job #{job_no} (1 item)")
        for action in ("start", "cancel", "stop"):
            with self.assertRaises(tools.ToolError):
                propose({"job": job_no, "action": action})
        with self.assertRaises(tools.ToolError):
            propose({"job": "ffffffff", "action": "retry"})

    def test_the_model_gets_no_paths(self):
        # Review L5: the title is a last name, and messages and reasons are fixed texts that the app writes.
        def job(number, title, message=None, state="failed", kind="library_add"):
            return {"number": number, "kind": kind, "title": title, "state": state, "total": 1,
                    "counts": {"failed": 1}, "seconds_left": None, "message": message, "started": None}

        jobs = [
            job(1, "/Volumes/Secret Project/field notes", "The scan failed: PermissionError: [Errno 13] Permission "
                "denied: '/Volumes/Secret Project/field notes/a.pdf'"),
            job(2, "~/clients/acme-merger/papers and 2 more", "It is in /Users/someone/clients/acme-merger/x.pdf now.",
                state="running"),
            job(3, "https://example.org/report.pdf?token=sk-test-123", "Scanning… 1,200 files", state="scanning"),
            job(4, "C:\\Users\\someone\\Secret Project\\maps", "Nothing to do.", state="done"),
            job(5, "Tarim Basin and 1 more", None, state="done", kind="library_reconvert"),
        ]
        failed = {"items": [
            {"ordinal": 1, "name": "a.pdf", "reason": "Docling failed on /private/var/acme-merger/a.pdf.", "code": "docling"},
            {"ordinal": 2, "name": "b.pdf", "reason": "OSError: '/Volumes/Secret Project/b.pdf'", "code": "error"},
            {"ordinal": 3, "reason": "New: /Volumes/Secret Project/c.pdf", "code": "something_new"},
        ], "has_more": False}
        box = SimpleNamespace(jobs=SimpleNamespace(
            list_page=lambda *_: {"jobs": jobs, "has_more": False}, read=lambda number: jobs[number - 1], find=int,
            kinds={}, items_page=lambda *_: failed))
        listed, _ = asyncio.run(tools.list_jobs(box, {}, lambda _: None))
        self.assertEqual([(found["title"], found["message"]) for found in listed["jobs"]], [
            ("field notes", "The scan failed. The user can see why in /jobs."),
            ("papers and 2 more", "The user can see it in /jobs."),
            ("report.pdf", "Scanning… 1,200 files"),
            ("maps", "Nothing to do."),
            ("Tarim Basin and 1 more", None),
        ])
        one, _ = asyncio.run(tools.list_jobs(box, {"job": 1}, lambda _: None))
        self.assertEqual(one["failed_items"], [
            {"name": "a.pdf", "reason": "Docling could not convert this file."},
            {"name": "b.pdf", "reason": "The app had an error with this item."},
            {"name": "item 3", "reason": "It failed. The user can see why in /jobs."},
        ])
        for text in ("Secret Project", "acme-merger", "someone", "sk-test-123", "token"):
            self.assertNotIn(text, json.dumps(one) + json.dumps(listed))

    def test_unknown_kind(self):
        with self.assertRaisesRegex(AppError, "Unknown kind of job"):
            self.jobs.create("nope", "x")


if __name__ == "__main__":
    unittest.main()
