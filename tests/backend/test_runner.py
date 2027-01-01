"""The runner with many items at the same time: agents and threads, model servers and the chat, Stop, Resume and quitting
(jobs.py, local_pool.py, model_slots.py, speed.py), and which model a task uses (models.py)."""

import asyncio
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx

from earth_explorer import job_names, models, paths, speed, workers
from earth_explorer.jobs import ItemFailed, Jobs, Kind, add_item
from earth_explorer.local_pool import LocalPool
from earth_explorer.model_slots import Endpoint, Slots
from earth_explorer.settings import AppError
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

REMOTE = Endpoint("models.example.org:443", "Gateway")
LOCAL = Endpoint("localhost:11434", "Ollama", True, 1)


def until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("It did not happen in time.")
        time.sleep(0.01)


class Work:
    """A kind of job with a number of items, which wait until they are released."""

    def __init__(self, name, lane, endpoint=REMOTE, held=True, **options):
        self.name, self.endpoint, self.held = name, endpoint, held
        self.lock = threading.Lock()
        self.active = self.most = self.done = 0
        self.released = threading.Event()
        self.ready = lambda ordinal: True
        self.what = lambda ordinal: None
        model = lane == "model"
        self.kind = Kind(
            name, name, ("thing", "things"), self.plan, None if model else self.run, lane=f"'{lane}'",
            run_async=self.run_async if model else None, endpoint=lambda db, job, ordinal: self.endpoint,
            ready=lambda db, job, ordinal: self.ready(ordinal), stop=lambda item: self.released.set() if not model else None,
            **options)
        self.count = 0

    def plan(self, jobs, job_no):
        jobs.catalogue.write(lambda db: [add_item(db, job_no, ordinal) for ordinal in range(1, self.count + 1)])

    def change(self, by):
        with self.lock:
            self.active += by
            self.most = max(self.most, self.active)

    def run(self, jobs, item):
        self.change(1)
        try:
            if self.held:
                self.released.wait(20)
            if item.stopped.is_set():
                raise ItemFailed("Stopped.", "stopped")
        finally:
            self.change(-1)

    async def run_async(self, jobs, item):
        async with jobs.slots.job(self.endpoint):
            self.change(1)
            try:
                if found := self.what(item.ordinal):
                    await found(jobs)
                while self.held and not self.released.is_set():
                    await asyncio.sleep(0.01)
            finally:
                self.change(-1)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.catalogue = Catalogue(Path(folder.name) / "catalogue.sqlite")
        self.addCleanup(self.catalogue.close)
        self.speed = Speed(4, 50)

    def open(self, *works):
        self.jobs = Jobs(self.catalogue, [work.kind for work in works], lambda: self.speed)
        self.jobs.start_runner()
        self.addCleanup(self.jobs.close)
        for work in works:
            self.addCleanup(work.released.set)

    def begin(self, work, count):
        work.count = count
        job_no = self.jobs.create(work.name, "Things")
        self.assertEqual(self.jobs.wait(job_no), "waiting_for_start", self.jobs.read(job_no)["message"])
        self.jobs.start(job_no, 1)
        return job_no

    def test_fifty_agents_work_on_four_threads_beside_400_conversions(self):
        conversions, agents = Work("convert", "worker"), Work("ask", "model")
        self.open(conversions, agents)
        self.begin(conversions, 400)
        job_no = self.begin(agents, 60)
        until(lambda: agents.active == 50)
        self.assertEqual(conversions.active, 1)
        activity = self.jobs.activity()
        self.assertEqual((activity["agents"], activity["conversions"]), ({"active": 50, "limit": 50}, 1))
        self.assertEqual(activity["servers"], [{"name": "Gateway", "active": 50, "limit": 50}])
        until(lambda: any(row == {"job": job_no, "reason": "All 50 concurrent model tasks are busy."} for row in self.jobs.activity()["waiting"]))
        # The agents share one thread, and the threads of /settings are free for other work.
        own = [thread.name for thread in threading.enumerate() if thread.name.startswith("job-")]
        self.assertLessEqual(len(own), 4 + 5 + 2 + 2, own)
        agents.released.set()
        self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertEqual(agents.most, 50)

    def test_items_that_cannot_run_do_not_hide_later_ones(self):
        work = Work("mixed", "worker", held=False)
        work.kind.lane = "(CASE WHEN i.ordinal > 450 THEN 'default' ELSE 'worker' END)"
        self.open(work)
        work.ready = lambda ordinal: ordinal > 450
        job_no = self.begin(work, 460)
        until(lambda: self.jobs.read(job_no)["counts"].get("done") == 10)
        self.assertEqual(self.jobs.read(job_no)["counts"]["waiting"], 450)

    def test_a_long_conversion_with_two_threads_blocks_nothing_else(self):
        self.speed = Speed(2, 4)
        conversions, agents, more = Work("convert", "worker"), Work("ask", "model", held=False), Work("other", "default")
        self.open(conversions, agents, more)
        self.begin(conversions, 2)
        # The one thread for other work is taken too: a new overview still comes, and the agents still finish.
        self.begin(more, 3)
        until(lambda: conversions.active == 1 and more.active == 1)
        self.assertEqual(self.jobs.wait(self.begin(agents, 6)), "done")
        self.assertEqual(more.most, 1)

    def test_limits_change_while_jobs_run(self):
        agents = Work("ask", "model")
        self.speed = Speed(2, 10)
        self.open(agents)
        job_no = self.begin(agents, 100)
        until(lambda: agents.active == 10)
        self.speed = Speed(3, 30)
        until(lambda: agents.active == 30)
        self.assertEqual(self.jobs.pool.limit, 3)
        # Fewer: what runs goes on, and nothing starts until there are fewer than the limit.
        self.speed = Speed(2, 5)
        until(lambda: self.jobs.activity()["agents"]["limit"] == 5)
        time.sleep(0.2)
        self.assertEqual(agents.active, 30)
        agents.most = 0
        agents.held = False
        self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertLessEqual(self.jobs.pool.limit, 2)

    def test_a_server_gets_no_more_than_it_takes_from_two_jobs(self):
        one, two = Work("one", "model", LOCAL), Work("two", "model", LOCAL)
        far = Work("far", "model")
        self.open(one, two, far)
        jobs = [self.begin(work, 5) for work in (one, two, far)]
        until(lambda: far.active == 5)
        self.assertEqual(one.active + two.active, 1)
        until(lambda: "Ollama takes 1 at a time." in [row["reason"] for row in self.jobs.activity()["waiting"]])
        # In turn: neither job waits for the other one to end.
        one.held = two.held = far.held = False
        for job_no in jobs:
            self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertEqual((one.most, two.most), (1, 1))

    def test_stop_cancels_requests_and_an_immediate_resume_finishes_all(self):
        agents = Work("ask", "model")
        self.open(agents)
        job_no = self.begin(agents, 80)
        until(lambda: agents.active == 50)
        started = time.monotonic()
        self.jobs.stop(job_no)
        agents.held = False
        self.assertEqual(self.jobs.resume(job_no), 80)
        # Resume waits for all 50 to end, which takes a while on a slow machine.
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(self.jobs.wait(job_no), "done")
        self.assertEqual(self.jobs.read(job_no)["counts"], {"done": 80})

    def test_a_job_stopped_while_items_are_given_out_starts_none(self):
        agents = Work("ask", "model")
        self.open(agents)
        self.speed = Speed(4, 1)
        until(lambda: self.jobs.speed.agents == 1)
        job_no = self.begin(agents, 5)
        until(lambda: agents.active == 1)
        found = (job_no, 2, "model", None)
        self.jobs.stop(job_no)
        self.assertIsNone(self.jobs.catalogue.write(lambda db: self.jobs.claim(db, *found)))
        until(lambda: not self.jobs.running)
        self.assertEqual(self.jobs.read(job_no)["counts"], {"stopped": 5})

    def test_quitting_leaves_what_ran_for_the_next_start(self):
        for lane in ("model", "default", "worker"):
            with self.subTest(lane):
                work = Work(f"quit_{lane}", lane)
                self.open(work)
                job_no = self.begin(work, 2)
                until(lambda: work.active)
                started = time.monotonic()
                self.jobs.close()
                self.assertLess(time.monotonic() - started, 5)
                self.assertEqual(self.jobs.read(job_no)["state"], "running")
                work.released.clear()
                work.held = False
                self.open(work)
                self.assertEqual(self.jobs.wait(job_no), "done")
                self.assertEqual(self.jobs.read(job_no)["counts"], {"done": 2})
                # Quitting is not a failed try.
                self.assertEqual({item["attempts"] for item in self.jobs.items_page(job_no)["items"]}, {1})
                self.jobs.close()

    def test_an_item_that_takes_too_long_fails_and_the_others_go_on(self):
        agents = Work("ask", "model", held=False, deadline=0.2)

        async def hangs(jobs):
            await asyncio.sleep(30)

        async def blocks(jobs):
            await jobs.local(time.sleep, 1)

        async def own_timeout(jobs):
            raise TimeoutError("of the request")

        agents.what = {1: hangs, 2: blocks, 3: own_timeout}.get
        self.open(agents)
        job_no = self.begin(agents, 5)
        self.assertEqual(self.jobs.wait(job_no), "done_with_errors")
        items = self.jobs.items_page(job_no)["items"]
        self.assertEqual([item["state"] for item in items], ["failed"] * 3 + ["done"] * 2)
        self.assertEqual([item["code"] for item in items[:3]], ["deadline", "deadline", "error"])

    def test_local_work_of_agents_stays_within_the_threads(self):
        self.speed = Speed(3, 20)
        agents, busy = Work("ask", "model", held=False), {"now": 0, "most": 0}
        lock = threading.Lock()

        def reads():
            with lock:
                busy["now"] += 1
                busy["most"] = max(busy["most"], busy["now"])
            time.sleep(0.02)
            with lock:
                busy["now"] -= 1

        agents.what = lambda ordinal: lambda jobs: jobs.local(reads)
        self.open(agents)
        self.assertEqual(self.jobs.wait(self.begin(agents, 30)), "done")
        # One of the three is kept for scans.
        self.assertEqual(busy["most"], 2)

    def test_a_kind_with_a_lane_that_does_not_exist_fails_at_once(self):
        for work in (Work("typo", "modle"), Work("half", "model")):
            if work.name == "half":
                work.kind.run_async = None
            self.open(work)
            work.count = 1
            job_no = self.jobs.create(work.name, "Things")
            self.assertEqual(self.jobs.wait(job_no), "failed")
            self.assertIn("lane that can't run", self.jobs.read(job_no)["message"])
            self.jobs.close()

    def test_a_fault_in_a_kind_does_not_end_the_runner(self):
        broken, fine = Work("broken", "default"), Work("fine", "default", held=False)
        self.open(broken, fine)
        faults = iter([ValueError("oops")] * 2)

        def ready(ordinal):
            if fault := next(faults, None):
                raise fault
            return True

        broken.ready, broken.held = ready, False
        with mock.patch("sys.stderr"):
            self.assertEqual(self.jobs.wait(self.begin(broken, 1)), "done")
        self.assertEqual(self.jobs.wait(self.begin(fine, 1)), "done")


class PoolTest(unittest.TestCase):
    def test_threads_come_and_go_with_the_limit(self):
        pool, hold = LocalPool(5), threading.Event()
        self.addCleanup(pool.close)
        self.addCleanup(hold.set)
        futures = [pool.submit(hold.wait, 10) for _ in range(4)]
        until(lambda: pool.active() == 4)
        self.assertEqual((pool.free(), pool.free(scan=True)), (0, 1))
        scan = pool.submit(lambda: "scanned", scan=True)
        self.assertEqual(scan.result(5), "scanned")
        pool.resize(2)
        late = pool.submit(lambda: "late")
        time.sleep(0.1)
        self.assertFalse(late.done())
        hold.set()
        self.assertEqual(late.result(5), "late")
        self.assertTrue(all(future.result(5) for future in futures))
        until(lambda: len(pool.threads) <= 2)
        pool.resize(4)
        self.assertEqual(pool.submit(lambda: 1).result(5), 1)
        pool.close()
        self.assertFalse(pool.threads)
        with self.assertRaises(RuntimeError):
            pool.submit(print)


class SlotsTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_chat_goes_before_the_jobs_at_a_server_on_this_computer(self):
        slots, order, go = Slots(), [], asyncio.Event()

        async def one(kind, name):
            async with getattr(slots, kind)(LOCAL):
                order.append(name)
                if name == "job 1":
                    await go.wait()
                await asyncio.sleep(0.01)
                self.assertEqual(sum(slots.counts(LOCAL.key)), 1)

        tasks = []
        for kind, name in (("job", "job 1"), ("job", "job 2"), ("job", "job 3"), ("chat", "question")):
            tasks.append(asyncio.create_task(one(kind, name)))
            await asyncio.sleep(0.01)
        self.assertEqual(order, ["job 1"])
        self.assertTrue(slots.chat_must_wait(LOCAL))
        # One that gives up leaves its place in the queue.
        tasks[1].cancel()
        go.set()
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 5)
        self.assertEqual(order, ["job 1", "question", "job 3"])
        self.assertEqual(slots.counts(LOCAL.key), (0, 0))

    async def test_elsewhere_the_chat_never_waits(self):
        slots = Slots(agents=1)
        async with slots.job(REMOTE):
            self.assertFalse(slots.chat_must_wait(REMOTE))
            async with asyncio.timeout(1):
                async with slots.chat(REMOTE):
                    pass
            waiting = asyncio.create_task(slots.enter(REMOTE, chat=False))
            await asyncio.sleep(0.05)
            self.assertFalse(waiting.done())
            # A higher limit lets it in at once.
            slots.set_agents(2)
            await asyncio.wait_for(waiting, 1)

    async def test_a_turn_passes_between_event_loops(self):
        slots, inside, done = Slots(), threading.Event(), threading.Event()

        async def job():
            async with slots.job(LOCAL):
                inside.set()
                while not done.is_set():
                    await asyncio.sleep(0.01)

        thread = threading.Thread(target=lambda: asyncio.run(job()))
        thread.start()
        await asyncio.to_thread(inside.wait, 5)
        asking = asyncio.create_task(slots.enter(LOCAL, chat=True))
        await asyncio.sleep(0.05)
        self.assertFalse(asking.done())
        done.set()
        await asyncio.wait_for(asking, 5)
        await asyncio.to_thread(thread.join)


class SettingsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {
            "EARTH_EXPLORER_HOME": str(Path(folder.name) / "home"), "EARTH_EXPLORER_OLLAMA_URL": "",
            "EARTH_EXPLORER_LM_STUDIO_URL": ""})
        environment.start()
        self.addCleanup(environment.stop)
        paths.prepare()

    def write(self, text):
        paths.models_file().write_text(text)

    def test_speed_is_checked_and_the_file_keeps_its_comments(self):
        self.assertEqual(speed.read(), speed.default())
        speed.settings_file().write_text("# Mine\nagents: 40\n")
        follow = speed.SpeedFile()
        self.assertEqual(follow().agents, 40)
        self.assertEqual(speed.save({"threads": 3}), Speed(3, 40))
        self.assertEqual(follow(), Speed(3, 40))
        self.assertIn("# Mine", speed.settings_file().read_text())
        saved = speed.settings_file().read_text()
        for wrong in ({"threads": 1}, {"agents": 0}, {"agents": True}, {"agents": "5"}, {"agents": 2.5}, {"speed": 1}, {}, None):
            with self.assertRaises(AppError, msg=wrong):
                speed.save(wrong)
        self.assertEqual(speed.settings_file().read_text(), saved)
        self.assertEqual(speed.save({"agents": None}).agents, speed.AGENTS)
        self.assertEqual(follow(), Speed(3, speed.AGENTS))
        # A mistake by hand is reported, and the runner keeps what it had.
        speed.settings_file().write_text("agents: many\nthreads: 7\n")
        with self.assertRaisesRegex(AppError, "agents must be a whole number from 1 to 1000"):
            speed.read()
        self.assertEqual(follow(), Speed(3, speed.AGENTS))

    def test_docling_gets_the_threads_unless_the_environment_says_otherwise(self):
        speed.save({"threads": 5})
        with mock.patch.dict(os.environ):
            os.environ.pop("OMP_NUM_THREADS", None)
            self.assertEqual(workers.worker_environment()["OMP_NUM_THREADS"], "5")
            os.environ["OMP_NUM_THREADS"] = "2"
            self.assertEqual(workers.worker_environment()["OMP_NUM_THREADS"], "2")

    def test_a_server_on_this_computer_gets_one_request_at_a_time(self):
        def endpoint(url, model="m", **values):
            return models.endpoint_of(models.parse_server({"name": "S", "url": url, **values}, "It"), model)

        here = endpoint("http://127.0.0.1:11434/v1")
        self.assertEqual((here.local, here.parallel), (True, 1))
        self.assertEqual(here.key, endpoint("http://localhost:11434/v1").key)
        self.assertEqual(endpoint("http://localhost:11434/v1", parallel=4).parallel, 4)
        # Ollama's cloud models run elsewhere, and take no place of those here.
        cloud = endpoint("http://127.0.0.1:11434/v1", "big:cloud")
        self.assertEqual((cloud.local, cloud.parallel), (False, None))
        self.assertNotEqual(cloud.key, here.key)
        self.assertEqual(endpoint("https://models.example.org/v1").parallel, None)
        for wrong in (0, True, "2", 1001):
            with self.assertRaisesRegex(AppError, "for parallel"):
                endpoint("https://models.example.org/v1", parallel=wrong)

    def test_the_model_of_a_task(self):
        roles = {**models.TASKS, "sum": models.Task("Summarize", "", ("read", "write")), "tag": models.Task("Tag", "")}
        with mock.patch.object(models, "TASKS", roles):
            self.write("# Mine\ndefault: A/chat\nmodels:\n  - {name: A, url: 'https://a.example.org/v1'}\n"
                       "  - {name: B, url: 'https://b.example.org/v1'}\nthinking:\n  B/big: high\n")

            def found(task, role=None, chat=None):
                chosen = models.resolve_task(models.read_document()[1], task, role, chat)
                return chosen.name, chosen.level, chosen.reason

            self.assertEqual(found("tag"), ("A/chat", None, "chat"))
            self.assertEqual(found("tag", chat="B/other"), ("B/other", None, "chat"))
            models.set_task("default", None, "B/big")
            self.assertEqual(found("tag", chat="B/other"), ("B/big", "high", "default"))
            models.set_task("tag", None, "chat")
            self.assertEqual(found("tag"), ("A/chat", None, "chat"))
            # A role has its own model, and the other one keeps that of the task.
            models.set_task("sum", None, "A/small")
            models.set_task("sum", "write", "B/big")
            self.assertEqual((found("sum", "read")[0], found("sum", "write")[0]), ("A/small", "B/big"))
            # A renamed server takes its tasks along; a removed one is reported, and never replaced.
            models.save_server("B", {"name": "Gate way", "url": "https://b.example.org/v1", "model": "", "parallel": 8})
            self.assertEqual(found("sum", "write"), ("Gate way/big", "high", "task"))
            models.remove_server("Gate way")
            with self.assertRaisesRegex(AppError, "Gate way/big, the model for Summarize, is no longer available"):
                found("sum", "write")
            listed = asyncio.run(self.listed())
            self.assertEqual([row["title"] for row in listed["tasks"] if row["missing"]], ["All tasks", "Summarize: write"])
            models.set_task("sum", "write", None)
            models.set_task("sum", "read", None)
            models.set_task("default", None, None)
            self.assertIn("# Mine", paths.models_file().read_text())
            self.assertEqual(dict(models.read_document()[1]["tasks"]), {"tag": "chat"})
            for wrong in (("nope", None, "A/x"), ("tag", "read", "A/x"), ("tag", None, "C/x"), ("tag", None, 5)):
                with self.assertRaises(AppError, msg=wrong):
                    models.set_task(*wrong)

    async def listed(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(503))) as client:
            return await models.list_models(client)

    def test_mistakes_in_tasks_are_reported(self):
        for tasks, problem in (("[a]", "needs a model for each task"), ("{name_jobs: 5}", "needs the name of a model"),
                               ("{name_jobs: {model: A/x, thinking: lots}}", "unknown thinking level"),
                               ("{name_jobs: {model: A/x, speed: 1}}", "needs the name of a model")):
            self.write(f"tasks: {tasks}\n")
            with self.assertRaisesRegex(AppError, problem):
                models.resolve_task(models.read_document()[1], "name_jobs")
        self.write("tasks: {name_job: A/x}\n")
        self.assertEqual([row["title"] for row in asyncio.run(self.listed())["tasks"] if row["missing"]], ["name_job"])

    def test_names_of_jobs_use_their_own_model_and_wait_for_the_chat(self):
        self.write("default: Far/big\nmodels:\n  - {name: Far, url: 'https://far.example.org/v1'}\n"
                   "  - {name: Here, url: 'http://127.0.0.1:9/v1'}\ntasks:\n  name_jobs: Here/small\n")
        asked = []

        async def answer(server, body):
            asked.append((server.name, body["model"], job_names.slots.counts("localhost:9")))
            return "Rocks"

        found = {"roots": ["papers"], "files": ["a.pdf"], "count": 1, "formats": {"pdf": 1}}
        with mock.patch.object(job_names, "answer_of", answer):
            self.assertEqual(job_names.name_for(found), "Rocks")
            self.assertEqual(asked, [("Here", "small", (1, 0))])
            # Without its own model it is the chat's, which is elsewhere: no file name goes there.
            models.set_task("name_jobs", None, None)
            self.assertEqual(job_names.name_for(found), "1 PDF from papers")
        self.assertEqual(len(asked), 1)


if __name__ == "__main__":
    unittest.main()
