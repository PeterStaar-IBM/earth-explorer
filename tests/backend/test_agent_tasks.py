"""Tasks that an agent does by itself in the background (agent_tasks.py, agent_task_tools.py, agent_task_jobs.py): what is approved,
the limits, what it can't reach, Stop and a restart, and the one table that it makes. The model and the services are made up, and
every request that goes out is in Outside.sent."""

import asyncio
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs
from uuid import uuid4

import httpx

from earth_explorer import agent_task_jobs, agent_task_tools, agent_tasks, agents, analysis_calls, job_sessions, models, paths, services, tools
from earth_explorer.assets import AssetStore, reference
from earth_explorer.editing import checked_columns
from earth_explorer.geocoding import Pace
from earth_explorer.jobs import Jobs
from earth_explorer.permissions import Grant
from earth_explorer.settings import AppError
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue
from earth_explorer.tables import read_rows

REGIONS = {"Iceland": 299133, "Italy": 365331}
# By region: OpenStreetMap's ID, the name and the position.
PLANTS = {"Iceland": [(1, "Hellisheiði", 64.037, -21.401), (2, "Krafla", 65.703, -16.774)], "Italy": [(3, "Larderello", 43.236, 10.877)]}


def call(name, **arguments):
    return {"id": f"c{uuid4().hex[:6]}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def find(region, **tags):
    return call("find_features", region=region, tags=tags or {"power": "plant", "plant:source": "geothermal"})


FINISH = call("finish", parts=[{"region": "Iceland", "table": "r1"}, {"region": "Italy", "table": "r2"}], note="Volunteers map these.")
WELL = [[find("Iceland"), find("Italy")], [FINISH]]


class Outside:
    """Everything that a task can send something to. said: the answers of the model, in order: a list of calls, a text or a response."""

    def __init__(self):
        self.lock, self.sent, self.said, self.plants = threading.Lock(), [], [], {name: list(each) for name, each in PLANTS.items()}
        # By host: what to do before it answers.
        self.before = {}

    def to(self, host):
        return [each for each in self.sent if host in each[0]]

    @property
    def asked(self):
        return [body for _, body in self.to("models.example.org")]

    async def __call__(self, request):
        host, text = request.url.host, request.content.decode()
        body = json.loads(text) if host == "models.example.org" else dict(request.url.params) or parse_qs(text)
        with self.lock:
            self.sent.append((str(request.url), body))
        if act := self.before.get(host):
            await act()
        if host == "models.example.org":
            said = self.said.pop(0) if self.said else "I don't know."
            if isinstance(said, httpx.Response):
                return said
            message = {"content": said} if isinstance(said, str) else {"content": None, "tool_calls": said}
            return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "stop"}], "usage": {"prompt_tokens": 900, "completion_tokens": 100}})
        if host == "nominatim.openstreetmap.org":
            name = body["q"]
            square = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
            return httpx.Response(200, json=[{"lat": "1", "lon": "1", "display_name": name, "osm_type": "relation", "osm_id": REGIONS[name], "class": "boundary",
                                             "type": "administrative", "addresstype": "country", "geojson": square, "importance": 0.9}] if name in REGIONS else [])
        area = int(re.search(r"area\((\d+)\)", body["data"][0])[1])
        there = self.plants[next(name for name, number in REGIONS.items() if number + 3_600_000_000 == area)]
        count = {"type": "count", "tags": {"total": str(len(there))}}
        return httpx.Response(200, json={"elements": [{"type": "area", "id": area}, count, count, *(
            {"type": "node", "id": number, "lat": lat, "lon": lon, "tags": {"name": name, "power": "plant"}} for number, name, lat, lon in there)]})


def until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("It did not happen in time.")
        time.sleep(0.01)


class TaskTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": folder.name}), mock.patch.dict(models.TASKS),
                      mock.patch.object(analysis_calls, "RETRY_SECONDS", 0.05), mock.patch.object(tools, "RETRY_DELAYS", (0, 0))):
            patch.start()
            self.addCleanup(patch.stop)
        paths.models_file().parent.mkdir(parents=True, exist_ok=True)
        self.models()
        self.catalogue = Catalogue(paths.catalogue_file())
        self.addCleanup(self.catalogue.close)
        self.assets = AssetStore(self.catalogue)
        self.outside = Outside()
        self.open()

    def models(self, **more):
        paths.models_file().write_text(json.dumps({"default": "Gateway", "models": [
            {"name": "Gateway", "url": "https://models.example.org/v1", "model": "small", "api_key": "sk-secret-key", **more},
            {"name": "Other", "url": "https://models.example.org/v1", "model": "big"}]}))

    def open(self):
        self.box = tools.Toolbox(mock.Mock(), mock.Mock(), self.assets)
        self.tasks = agent_task_jobs.install(self.assets, self.box, pace=Pace(0), headers={"User-Agent": "EarthExplorer/test"})
        self.jobs = Jobs(self.catalogue, [self.tasks.kind], lambda: Speed(4, 8))
        self.tasks.jobs = self.box.jobs = self.jobs
        self.box.tasks = self.tasks
        self.jobs.client = httpx.AsyncClient(transport=httpx.MockTransport(self.outside))
        self.jobs.start_runner()
        self.addCleanup(self.jobs.close)

    def restart(self):
        self.jobs.close()
        self.open()

    def table(self, rows=(("Hellisheidi", 64.036, -21.402, "IS"), ("Old plant", 64.9, -19.0, "IS"), ("Larderello", 43.9, 10.9, "IT")), title="My plants"):
        columns = checked_columns([{"name": "name", "kind": "text"}, {"name": "latitude", "kind": "number"}, {"name": "longitude", "kind": "number"},
                                   {"name": "country", "kind": "text"}])
        return reference(*self.assets.add_table(title, columns, [list(row) for row in rows], {"type": "app"}, "CC0"))

    def prepare(self, request_id=None, origin="jobs", caller=None, **more):
        return self.tasks.prepare(self.jobs, {"subject": "geothermal plants", "regions": ["Iceland", "Italy"], **more}, origin, request_id or str(uuid4()),
                                  caller=caller)

    def ready(self, **more):
        number = self.prepare(**more)
        self.assertEqual(self.jobs.wait(number), "waiting_for_start", self.jobs.read(number)["message"])
        return number

    def start(self, number):
        self.jobs.start(number, self.jobs.read(number)["revision"])

    def begin(self, said, **more):
        self.outside.said = [*said]
        number = self.ready(**more)
        self.start(number)
        return number

    def done(self, said, state="done", **more):
        number = self.begin(said, **more)
        self.assertEqual(self.jobs.wait(number), state, self.reason(number))
        return number

    def reason(self, number):
        return self.jobs.items_page(number)["items"][0]["reason"]

    def rows(self, query, *values):
        with self.catalogue.reading() as db:
            return [tuple(row) for row in db.execute(query, values)]

    def made(self, number):
        return self.jobs.read(number)["overview"]["made"]

    def read_table(self, wanted):
        asset, version = self.assets.resolve(wanted)
        names = [each["name"] for each in version["columns"]]
        return [dict(zip(names, row)) for row in read_rows(self.assets.table_path(asset, version), names, 0, 100, None, False)]

    def heard(self, request=-1):
        """What the tools said in a request to the model, as it got them."""
        return [json.loads(each["content"]) for each in self.outside.asked[request]["messages"] if each["role"] == "tool"]


class ApprovalTest(TaskTest):
    def test_a_request_with_anything_wrong_makes_no_job(self):
        flat = reference(*self.assets.add_table("Names", checked_columns([{"name": "name", "kind": "text"}]), [["A"]], {"type": "app"}))
        for request, reason in (
                ({"regions": ["Iceland"]}, "2 to 4"), ({"regions": ["Iceland", "iceland"]}, "twice"), ({"subject": ""}, "subject"),
                ({"task": "explore"}, "one of compare_regions"), ({"instructions": "Be bold"}, "has no instructions"), ({"model": "Other"}, "has no model"),
                ({"limits": {"calls": 999}}, "has no limits"), ({"table": "ffffffff_v1"}, "no table"), ({"table": flat}, "has no positions"),
                ({"agent": "documents"}, "can't do this task"), ({"no_lookups": True}, "looks things up elsewhere")):
            with self.subTest(request=request), self.assertRaisesRegex(AppError, reason):
                self.prepare(**request)
        with self.assertRaisesRegex(AppError, "no ID from the app"):
            self.prepare(request_id="me")
        with self.assertRaisesRegex(AppError, "may not use find_features"):
            self.prepare(caller=self.box.permissions(Grant(("tables.read",))))
        services.save_setting("services", "overpass", "enabled", False)
        with self.assertRaisesRegex(AppError, "Overpass is off"):
            self.prepare()
        services.save_setting("services", "overpass", "enabled", None)
        services.save_setting("tools", "find_features", "enabled", False)
        with self.assertRaisesRegex(AppError, "off in /tools"):
            self.prepare()
        self.assertEqual((self.rows("SELECT count(*) FROM jobs"), self.outside.sent), ([(0,)], []))

    def test_the_overview_says_what_start_approves_and_nothing_goes_out_before(self):
        table = self.table()
        number = self.ready(table=table, agent="geo")
        job = self.jobs.read(number)
        overview, lines = job["overview"], "\n".join(job["overview"]["lines"])
        self.assertEqual(job["title"], "Compare regions · geothermal plants in Iceland and Italy")
        self.assertEqual(overview["agent"], {"id": "geo", "title": "Maps", "chosen": "jobs"})
        for said in ("the agent Maps: chosen by you", "General would do it in another way", "“My plants”, version 1, with 3 rows", "Nominatim (nominatim.openstreetmap.org)",
                     "Overpass (overpass-api.de)", "It runs at models.example.org", "At most 16 requests", "24 lookups", "250,000 tokens", "30 minutes", "one new table"):
            self.assertIn(said, lines)
        self.assertNotIn("sk-secret", json.dumps(job) + json.dumps(self.rows("SELECT * FROM agent_tasks")))
        self.jobs.look_again(number, job["revision"])
        self.assertEqual(self.jobs.wait(number), "waiting_for_start")
        self.assertEqual(self.jobs.wait(self.prepare(dry_run=True)), "dry_run")
        self.assertEqual((self.outside.sent, self.rows("SELECT count(*) FROM agent_task_events")), ([], [(0,)]))

    def test_the_same_request_is_one_job(self):
        request_id, found = str(uuid4()), []
        threads = [threading.Thread(target=lambda: found.append(self.prepare(request_id=request_id))) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((len(found), len(set(found)), self.rows("SELECT count(*) FROM jobs")), (8, 1, [(1,)]))
        self.assertEqual(self.prepare(request_id=request_id, agent="geo"), found[0])
        self.assertNotEqual(self.prepare(request_id=request_id, title="Another"), found[0])
        self.assertNotEqual(self.prepare(), found[0])

    def test_start_refuses_what_changed_since_the_overview(self):
        table = self.table()

        def refused(number, pattern):
            with self.assertRaisesRegex(AppError, pattern):
                self.start(number)
            self.assertEqual(self.jobs.read(number)["state"], "waiting_for_start")

        number = self.ready(table=table[:8], agent="geo")
        agents.change("geo", {"instructions": "Only large plants."}, agents.read_all()[2])
        refused(number, "settings of Maps changed")
        self.assertIn("settings of Maps changed", self.jobs.read(number)["overview"]["stale"])
        self.jobs.look_again(number, self.jobs.read(number)["revision"])
        self.assertEqual(self.jobs.wait(number), "waiting_for_start")
        self.assertIsNone(self.jobs.read(number)["overview"]["stale"])
        # Of another agent, or of what this one doesn't use: nothing.
        agents.change("documents", {"instructions": "Short."}, agents.read_all()[2])
        services.save_setting("services", "web_search", "enabled", False)
        self.assertIsNone(self.jobs.read(number)["overview"]["stale"])
        self.assets.save_edit(table, [{"name": "name", "kind": "text"}, {"name": "latitude", "kind": "number"}, {"name": "longitude", "kind": "number"}], [["A", 1, 1]])
        refused(number, "new version")
        self.jobs.look_again(number, self.jobs.read(number)["revision"])
        self.jobs.wait(number)
        self.assertIn("version 2, with 1 row", "\n".join(self.jobs.read(number)["overview"]["lines"]))
        services.save_setting("services", "overpass", "url", "https://other.example.org/api/interpreter")
        refused(number, "another address")
        services.save_setting("services", "overpass", "url", None)
        self.models(maxTokens=100)
        self.assertIn("maxTokens", self.jobs.read(number)["overview"]["blocked"])
        refused(number, "maxTokens")
        self.assertEqual(self.outside.sent, [])


class RunTest(TaskTest):
    def test_a_comparison_becomes_one_table_with_its_sources(self):
        table = self.table()
        number = self.done([
            [call("query_tables", tables=["saved"], sql="SELECT country, count(*) FROM t1 GROUP BY 1 ORDER BY 1")], *WELL[:1],
            [call("finish", parts=[{"region": "Iceland", "table": "r1"}, {"region": "Iceland", "table": "saved", "where": "country = 'IS'"},
                                   {"region": "Italy", "table": "r2", "where": "tags->>'power' = 'plant'"}, {"region": "Italy", "table": "saved", "where": "country = 'IT'"}])]], table=table, agent="geo")
        made = self.made(number)
        self.assertEqual([(each["region"], each["places"], each["from_table"], each["from_map"], each["confirmed"]) for each in made["regions"]],
                         [("Iceland", 3, 2, 1, 1), ("Italy", 2, 1, 1, 0)])
        self.assertEqual(made["regions"][1]["counted"], [
            "OpenStreetMap with power=plant and plant:source=geothermal, where tags->>'power' = 'plant'", "“My plants”, where country = 'IT'"])
        self.assertEqual(made["regions"][0]["searches"], [{"tags": {"power": "plant", "plant:source": "geothermal"}, "area": "Iceland", "found": 2, "rows": 2}])
        rows = self.read_table(made["table"])
        # One place is in both: it is there once, with its name from the table. The other Larderello is too far away.
        self.assertEqual([(row["region"], row["name"], row["source"][:13], row["confirmed_by"]) for row in rows], [
            ("Iceland", "Hellisheidi", "“My plants”, ", "https://www.openstreetmap.org/node/1"), ("Iceland", "Old plant", "“My plants”, ", None),
            ("Iceland", "Krafla", "OpenStreetMap", None), ("Italy", "Larderello", "“My plants”, ", None), ("Italy", "Larderello", "OpenStreetMap", None)])
        self.assertEqual((rows[2]["latitude"], rows[2]["longitude"], rows[2]["url"]), (65.703, -16.774, "https://www.openstreetmap.org/node/2"))
        asset, version = self.assets.resolve(made["table"])
        self.assertEqual((asset["title"], asset["license"], version["number"]), ("geothermal plants in Iceland and Italy", f"CC0; {tools.LICENSES['OpenStreetMap']}", 1))
        self.assertEqual(self.rows("SELECT input_asset_id, input_number FROM recipe_inputs WHERE asset_id = ?", asset["id"]), [(self.assets.resolve(table)[0]["id"], 1)])
        # The searches stay with the job: only the result is in the library.
        self.assertEqual(self.rows("SELECT count(*) FROM assets"), [(2,)])
        first = self.outside.asked[0]
        self.assertEqual([each["role"] for each in first["messages"]], ["system", "user"])
        self.assertEqual([each["function"]["name"] for each in first["tools"]], ["find_features", "query_tables", "finish"])
        self.assertEqual(self.heard(1)[0]["rows"], [["IS", 2], ["IT", 1]])
        self.assertEqual({httpx.URL(url).host for url, _ in self.outside.sent}, {"models.example.org", "nominatim.openstreetmap.org", "overpass-api.de"})
        self.assertEqual(self.jobs.read(number)["overview"]["used"], {"calls": 3, "tools": 3, "lookups": 4, "tokens": 3000, "seconds": 0})

    def test_the_session_tells_everything_but_the_key(self):
        number = self.done(WELL)
        item = self.jobs.items_page(number, describe=self.tasks.describe_items)["items"][0]
        self.assertEqual((item["label"], item["detail"]), ("geothermal plants in Iceland and Italy", "Maps · 2 of 16 requests · 4 lookups"))
        with self.catalogue.reading() as db:
            session = job_sessions.read(db, item["session"])
        kinds = [each["type"] for each in session["entries"]]
        self.assertEqual((kinds.count("request"), kinds.count("tool"), kinds.count("lookup"), kinds[-2:]), (2, 3, 4, ["made", "finished"]))
        self.assertEqual(session["entries"][-2]["table"], self.made(number)["table"])
        self.assertNotIn("sk-secret", json.dumps(session))
        self.assertEqual(session["title"], "Compare regions · geothermal plants in Iceland and Italy")

    def test_a_search_says_which_tags_are_there_and_how_much_is_left(self):
        self.outside.plants["Italy"] = []
        number = self.done([WELL[0], [call("query_tables", tables=["r1"], sql="SELECT count(*) FROM r1")],
                            [call("query_tables", tables=["r1", "r2"], sql="SELECT count(*) FROM t1, t2")], [FINISH]])
        iceland, italy, named, numbered = self.heard()
        self.assertEqual(self.heard()[0]["columns"][-1], "tags")
        # The name of a place says nothing about its kind.
        self.assertEqual((iceland["tags_they_have"], iceland["requests_left"]), ({"power=plant": 2}, 15))
        self.assertIn("one broad tag", italy["hint"])
        self.assertEqual((named["rows"], numbered["rows"], numbered["requests_left"]), ([[2]], [[0]], 13))
        self.assertEqual([each["places"] for each in self.made(number)["regions"]], [2, 0])

    def test_nothing_found_makes_no_table(self):
        self.outside.plants = {"Iceland": [], "Italy": []}
        number = self.done(WELL)
        made = self.made(number)
        self.assertEqual((made["outcome"], "table" in made, [each["places"] for each in made["regions"]]), ("no_results", False, [0, 0]))
        self.assertEqual(self.rows("SELECT count(*) FROM assets"), [(0,)])

    def test_it_can_not_reach_what_was_not_approved(self):
        other = self.table(title="Secret wells")
        number = self.done([
            [call("query_tables", tables=[other], sql="SELECT * FROM t1")], [call("show_markers", assets=[other])],
            [call("prepare_agent_task", subject="wells", regions=["Iceland", "Italy"])], [call("find_features", region="France", tags={"power": "plant"})],
            [call("query_tables", tables=["saved"], sql="SELECT 1", save_as="Mine")],
            *WELL[:1], [call("query_tables", tables=["r1"], sql="SELECT * FROM read_csv('/etc/hosts')")], [FINISH]])
        heard = self.heard()
        for said, place in (("There is no table", 0), ("There is no tool show_markers", 1), ("There is no tool prepare_agent_task", 2),
                            ("The regions of this task are", 3), ("has no save_as", 4)):
            self.assertIn(said, heard[place]["error"])
        self.assertIn("error", heard[7])
        self.assertEqual((self.rows("SELECT count(*) FROM jobs"), self.rows("SELECT count(*) FROM assets")), ([(1,)], [(2,)]))
        self.assertEqual(len(self.outside.to("nominatim")), 2)
        self.assertEqual(self.made(number)["outcome"], "published")

    def test_finish_takes_only_rows_that_are_there_and_every_region(self):
        table = self.table()
        number = self.done([
            *WELL[:1],
            [call("finish", parts=[{"region": "Iceland", "table": "r1"}])],
            [call("finish", parts=[{"region": "Iceland", "table": "r2"}, {"region": "Italy", "table": "r2"}])],
            [call("finish", parts=[{"region": "Iceland", "table": "saved"}, {"region": "Italy", "table": "r2"}])],
            [call("finish", parts=[{"region": "Iceland", "table": "saved", "where": "true"}, {"region": "Italy", "table": "saved", "where": "country = 'IT'"}])],
            [call("finish", parts=[{"region": "Iceland", "table": "r1", "where": "nme = 'x'"}, {"region": "Italy", "table": "r2"}])],
            [FINISH], [call("finish", parts=[{"region": name, "table": "saved", "where": f"country = '{country}'"} for name, country in (("Iceland", "IS"), ("Italy", "IT"))])],
            # A condition that tries to add rows only gets numbers, and those of no row don't count.
            [call("finish", parts=[{"region": "Iceland", "table": "r1", "where": "name = 'Krafla') UNION ALL SELECT 999 WHERE (true"}, {"region": "Italy", "table": "r2"},
                                   {"region": "Iceland", "table": "saved", "where": "false"}, {"region": "Italy", "table": "saved", "where": "false"}])],
        ], table=table, agent="geo")
        errors = [each["error"] for each in self.heard() if "error" in each]
        for said, error in zip(("no part for Italy", "is a search in Italy, not in Iceland", "Give a where", "Each place belongs to one region", "can't be used", "saved table is not used for Iceland",
                                "map is not used for Iceland"), errors, strict=True):
            self.assertIn(said, error)
        self.assertEqual([(row["region"], row["name"]) for row in self.read_table(self.made(number)["table"])], [("Iceland", "Krafla"), ("Italy", "Larderello")])

    def test_an_answer_without_a_tool_is_asked_for_again_and_not_for_ever(self):
        number = self.done(["Shall I begin?", *WELL])
        self.assertIn("Use one of the tools", self.outside.asked[1]["messages"][-1]["content"])
        self.assertEqual(self.made(number)["outcome"], "published")
        number = self.done(["What?"] * 9, "failed")
        self.assertIn("3 times in a row", self.reason(number))
        self.assertEqual(self.jobs.read(number)["retry"], {"task": True, "calls": 13, "run_revision": 1})


class LimitTest(TaskTest):
    def limited(self, said, state="failed", **limits):
        with mock.patch.multiple(agent_tasks, **limits):
            return self.done(said, state)

    def test_each_limit_ends_the_work_by_itself(self):
        number = self.limited([[find("Iceland")], [find("Italy")], [FINISH]], MOST_CALLS=2)
        self.assertEqual((self.reason(number), len(self.outside.asked)), ("All approved requests were sent.", 2))
        # There is nothing left, so Retry isn't offered, and it isn't taken either.
        self.assertIsNone(self.jobs.read(number)["retry"])
        with self.assertRaisesRegex(AppError, "nothing left"):
            self.jobs.retry(number, {"calls": 5, "run_revision": 1})
        self.outside.sent.clear()
        number = self.limited(WELL, MOST_TOKENS=5_200)
        self.assertRegex(self.reason(number), r"can take [\d,]+ tokens, and 4,200 of")
        self.assertEqual(len(self.outside.asked), 1)

    def test_without_tools_or_lookups_it_can_still_finish(self):
        number = self.limited([[find("Iceland")], [find("Italy")], [find("Italy")]], MOST_TOOLS=1)
        self.assertIn("No tools are left", self.heard()[1]["error"])
        self.assertEqual(len(self.outside.to("overpass")), 1)
        self.outside.sent.clear()
        number = self.limited([[find("Iceland")], [find("Italy")], [call("finish", parts=[{"region": "Iceland", "table": "r1"}])]], MOST_LOOKUPS=1)
        # The first region was in the cache: its one lookup is the search.
        self.assertEqual((len(self.outside.to("nominatim")), len(self.outside.to("overpass"))), (0, 1))
        self.assertIn("No lookups are left", self.heard()[1]["error"])
        self.assertEqual(self.jobs.read(number)["overview"]["used"]["lookups"], 1)

    def test_the_time_ends_it_also_within_a_search(self):
        async def slow():
            await asyncio.sleep(1)

        self.outside.before["overpass-api.de"] = slow
        number = self.limited(WELL, MOST_SECONDS=0.3)
        self.assertEqual(self.reason(number), "The approved time is over.")
        self.assertEqual(self.rows("SELECT outcome FROM agent_task_events WHERE kind = 'lookup' AND name = 'Overpass'"), [("uncertain",)])

    def test_every_try_at_a_busy_service_counts(self):
        busy = [3]

        async def answer(request):
            if request.url.host == "overpass-api.de" and busy[0]:
                busy[0] -= 1
                self.outside.sent.append((str(request.url), {}))
                return httpx.Response(504)
            return await self.outside(request)

        self.jobs.client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        number = self.done([[find("Iceland")], *WELL[:1], [call("finish", parts=[{"region": "Iceland", "table": "r1"}, {"region": "Italy", "table": "r2"}])]])
        self.assertIn("too busy", self.heard(1)[0]["error"])
        self.assertEqual(self.jobs.read(number)["overview"]["used"]["lookups"], 1 + 3 + 1 + 1 + 1)

    def test_the_settings_of_the_agent_can_only_lower_the_limits(self):
        agents.change("geo", {"max_steps": 500, "max_tokens": 700}, agents.read_all()[2])
        limits = self.jobs.read(self.ready())["overview"]["limits"]
        self.assertEqual((limits["calls"], limits["output"]), (16, 700))
        agents.change("geo", {"max_steps": 3, "model": "Other"}, agents.read_all()[2])
        overview = self.jobs.read(self.ready())["overview"]
        self.assertEqual((overview["limits"]["calls"], overview["models"][0]["name"], overview["models"][0]["reason"]), (3, "Other", "agent"))


class RecoveryTest(TaskTest):
    def hold(self, host):
        """Requests to a host wait until the returned event is set."""
        gate = threading.Event()
        self.addCleanup(gate.set)

        async def wait():
            while not gate.is_set():
                await asyncio.sleep(0.005)

        self.outside.before[host] = wait
        return gate

    def test_a_service_that_is_turned_off_stops_the_task(self):
        async def off():
            services.save_setting("services", "overpass", "enabled", False)

        self.outside.before["nominatim.openstreetmap.org"] = off
        number = self.done(WELL, "stopped")
        self.assertIn("Overpass is off in /services", self.jobs.read(number)["message"])
        self.assertEqual(self.outside.to("overpass"), [])
        with self.assertRaisesRegex(AppError, "Overpass is off"):
            self.jobs.resume(number)
        self.restart()
        with self.assertRaisesRegex(AppError, "Overpass is off"):
            self.jobs.resume(number)
        self.outside.before.clear()
        services.save_setting("services", "overpass", "enabled", None)
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        # The answer of the model was kept: only what came after it was asked.
        self.assertEqual(len(self.outside.asked), 2)

    def test_a_service_that_does_not_answer_stops_the_task_before_everything_is_used(self):
        async def down():
            raise httpx.ConnectError("refused")

        self.outside.before["overpass-api.de"] = down
        number = self.done([[find("Iceland")], [find("Italy")], [find("Italy")]], "stopped")
        self.assertIn("Overpass did not answer 2 searches in a row", self.jobs.read(number)["message"])
        self.assertEqual((len(self.outside.asked), self.rows("SELECT count(*) FROM assets")), (2, [(0,)]))
        self.outside.before.clear()
        # Its searches are the first ones that found something.
        self.outside.said = [*WELL]
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        self.assertEqual((len(self.outside.asked), self.made(number)["outcome"]), (4, "published"))

    def test_a_table_that_is_gone_is_not_read_or_used(self):
        table = self.table()
        gate = self.hold("models.example.org")
        number = self.begin([[call("query_tables", tables=["saved"], sql="SELECT * FROM t1")]], table=table)
        until(lambda: self.outside.asked)
        self.assets.move_to_trash(self.assets.resolve(table)[0]["id"], 1)
        gate.set()
        self.assertEqual(self.jobs.wait(number), "failed")
        self.assertIn("“My plants” can't be read any more", self.reason(number))
        self.assertEqual(len(self.outside.asked), 1)

    def test_stop_and_a_restart_repeat_nothing_that_succeeded(self):
        gate = self.hold("models.example.org")
        gate.set()
        number = self.begin(WELL[:1])
        until(lambda: self.outside.to("overpass"))
        gate.clear()
        until(lambda: len(self.outside.asked) == 2)
        self.jobs.stop(number)
        self.assertEqual(self.jobs.wait(number), "stopped")
        until(lambda: not self.jobs.stopping(number))
        before = self.jobs.read(number)["overview"]["used"]
        # It was sent, and nobody knows what came of it: it counts, with all that it could take.
        self.assertEqual(before["calls"], 2)
        self.assertGreater(before["tokens"], 5_000)
        self.restart()
        self.assertEqual(self.jobs.read(number)["overview"]["used"], before)
        gate.set()
        self.outside.said = [[FINISH]]
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        self.assertEqual((len(self.outside.asked), len(self.outside.to("nominatim")), len(self.outside.to("overpass"))), (3, 2, 2))
        # It went on with the same words.
        self.assertEqual(self.outside.asked[2]["messages"], self.outside.asked[1]["messages"])
        self.assertEqual(self.jobs.read(number)["overview"]["used"]["calls"], 3)

    def test_the_app_ends_during_a_lookup(self):
        gate = self.hold("overpass-api.de")
        number = self.begin(WELL)
        until(lambda: self.outside.to("overpass"))
        self.jobs.close()
        self.assertEqual(self.rows("SELECT kind, outcome FROM agent_task_events WHERE outcome = 'uncertain' ORDER BY kind"), [("lookup", "uncertain"), ("tool", "uncertain")])
        gate.set()
        self.open()
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        self.assertEqual((len(self.outside.asked), len(self.outside.to("nominatim")), len(self.outside.to("overpass"))), (2, 2, 3))

    def test_what_was_under_way_when_the_power_went_stays_counted(self):
        number = self.ready()
        self.jobs.close()
        job = "INSERT INTO agent_task_events (job_no, run, generation, position, kind, name, started, reserved) VALUES (?, 1, 1, 1, 'model', 'Gateway', ?, 7000)"
        self.catalogue.write(lambda db: db.execute(job, (number, "2026-01-01T00:00:00.000Z")))
        self.open()
        self.assertEqual(self.jobs.read(number)["overview"]["used"], {"calls": 1, "tools": 0, "lookups": 0, "tokens": 7000, "seconds": 300})

    def test_a_request_that_was_never_sent_is_given_back(self):
        number = self.ready()
        with mock.patch.object(agent_task_jobs.TaskCaller, "exchange", side_effect=asyncio.CancelledError):
            self.start(number)
            self.jobs.wait(number)
        self.assertEqual((self.outside.sent, self.jobs.read(number)["overview"]["used"]["calls"]), ([], 0))

    def test_a_server_error_is_tried_again_within_the_limits(self):
        number = self.done([httpx.Response(500), httpx.Response(429, headers={"retry-after": "0"}), *WELL])
        # The one that was turned away did nothing, and doesn't count.
        self.assertEqual((len(self.outside.asked), self.jobs.read(number)["overview"]["used"]["calls"]), (4, 3))
        number = self.done([httpx.Response(500)] * 3, "failed")
        offer = self.jobs.read(number)["retry"]
        self.assertEqual(offer, {"task": True, "calls": 13, "run_revision": 1})
        with self.assertRaisesRegex(AppError, "up to 13 requests"):
            self.jobs.retry(number, {"calls": 16, "run_revision": 1})
        self.outside.said = [*WELL]
        self.jobs.retry(number, offer)
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        self.assertEqual(self.jobs.read(number)["overview"]["used"]["calls"], 5)

    def test_a_table_that_could_not_be_saved_needs_no_more_requests(self):
        with mock.patch.object(self.assets, "add_table", side_effect=AppError("The disk is full.")):
            number = self.done(WELL, "failed")
        self.assertEqual((self.reason(number), self.rows("SELECT count(*) FROM assets")), ("The disk is full.", [(0,)]))
        offer = self.jobs.read(number)["retry"]
        self.assertEqual(offer["calls"], 0)
        sent = len(self.outside.sent)
        self.restart()
        self.jobs.retry(number, offer)
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        self.assertEqual((len(self.outside.sent), self.rows("SELECT count(*) FROM assets")), (sent, [(1,)]))

    def test_a_table_without_its_receipt_is_found_again_and_not_made_twice(self):
        for restored in (True, False):
            with self.subTest(at_start=restored):
                number = self.done(WELL)
                made = self.made(number)
                self.jobs.close()

                def crash(db):
                    # As it is when the app stops after the table was saved, and before anything says so.
                    db.execute("UPDATE agent_tasks SET outcome = NULL, asset_id = NULL, number = NULL WHERE job_no = ?", (number,))
                    db.execute("UPDATE job_items SET state = 'running' WHERE job_no = ?", (number,))
                    db.execute("UPDATE jobs SET state = 'running', ended = NULL WHERE job_no = ?", (number,))

                self.catalogue.write(crash)
                sent = len(self.outside.sent)
                before = self.rows("SELECT count(*) FROM versions")
                with mock.patch.object(agent_task_jobs.AgentTaskJobs, "restored", return_value=False) if not restored else mock.patch.object(self, "maxDiff", None):
                    self.open()
                    self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
                self.assertEqual((self.made(number), self.rows("SELECT count(*) FROM versions"), len(self.outside.sent)), (made, before, sent))

    def test_a_file_of_the_job_that_changed_is_not_used(self):
        with mock.patch.object(self.assets, "add_table", side_effect=AppError("The disk is full.")):
            number = self.done(WELL, "failed")
        next((Path(os.environ["EARTH_EXPLORER_HOME"]) / "sessions" / "jobs").rglob("r1.parquet")).write_bytes(b"other")
        self.jobs.retry(number, self.jobs.read(number)["retry"])
        self.assertEqual(self.jobs.wait(number), "failed")
        self.assertIn("gone or changed", self.reason(number))
        self.assertEqual(self.rows("SELECT count(*) FROM assets"), [(0,)])


class ChatTest(TaskTest):
    def test_the_chat_prepares_it_and_nothing_more(self):
        allowed = self.box.permissions()
        question = tools.Question("Gateway", "session-1", str(uuid4()), permissions=allowed, agent={"id": "general", "title": "General"})
        about = next(each["function"] for each in self.box.definitions(allowed) if each["function"]["name"] == "prepare_agent_task")
        self.assertEqual(set(about["parameters"]["properties"]), {"subject", "regions", "table", "title", "no_lookups", "agent"})
        arguments = json.dumps({"subject": "geothermal plants", "regions": ["Iceland", "Italy"]})
        events = []
        first = asyncio.run(self.box.run("prepare_agent_task", arguments, events.append, question, "call_1"))
        content = json.loads(first[0])
        self.assertTrue(first[2], content)
        self.assertEqual(json.loads(asyncio.run(self.box.run("prepare_agent_task", arguments, events.append, question, "call_2"))[0])["prepared_job"], content["prepared_job"])
        number = content["prepared_job"]["job"]
        self.jobs.wait(number)
        job = self.jobs.read(number)
        self.assertEqual((job["session"], job["overview"]["requester"], job["state"], events, self.outside.sent), ("session-1", "General", "waiting_for_start", [], []))
        question.asked_for(["prepare_agent_task"])
        self.assertTrue(question.background)

    def test_an_agent_without_the_tool_is_not_offered_it(self):
        for agent, there in (("general", True), ("geo", True), ("documents", False)):
            self.assertEqual(self.box.permissions(agents.BUILT_IN[agent].grant).allows("prepare_agent_task"), there)


class NearTest(unittest.TestCase):
    def test_each_place_is_confirmed_by_one_other(self):
        def at(lat, lon, url=None):
            return {"lat": lat, "lon": lon, "url": url, "name": None}

        found = agent_task_tools.nearest([at(10, 10), at(10.004, 10), at(None, None), at(50, 50)], [at(10.001, 10, "a"), at(10.005, 10, "b"), at(49, 50, "c"), at(None, None, "d")])
        self.assertEqual([each and each["url"] for each in found], ["a", "b", None, None])


if __name__ == "__main__":
    unittest.main()
