"""Who does a background task when two agents can (agent_tasks.py): what each does on the same table, who may choose, what is kept of a
choice, and the whole way from a question in the chat to the table. The harness is the one of test_agent_tasks.py."""

import asyncio
import json
import threading
from unittest import mock
from uuid import uuid4

import httpx

from earth_explorer import agent_tasks, agents, models, services, tools
from earth_explorer.permissions import Grant
from earth_explorer.settings import AppError
import test_agent_tasks as harness
from test_agent_tasks import WELL, call

OF_TABLE = [{"region": "Iceland", "table": "saved", "where": "country = 'IS'"}, {"region": "Italy", "table": "saved", "where": "country = 'IT'"}]
LOOK = [call("query_tables", tables=["saved"], sql="SELECT * FROM saved LIMIT 5")]
GENERAL = [LOOK, [call("finish", parts=OF_TABLE, note="By the column country.")]]
GEO = [WELL[0], [call("finish", parts=[*OF_TABLE, {"region": "Iceland", "table": "r1"}, {"region": "Italy", "table": "r2"}])]]


class ChoiceTest(harness.TaskTest):
    def choice(self, number):
        agent = self.jobs.read(number)["overview"]["agent"]
        return agent["id"], agent["chosen"]

    def refused(self, pattern, **request):
        with self.assertRaisesRegex(AppError, pattern):
            self.prepare(**request)

    def test_both_do_it_on_the_same_table_and_each_in_its_own_way(self):
        table, found = self.table(), {}
        for agent, said in (("general", GENERAL), ("geo", GEO)):
            self.outside.sent.clear()
            number = self.done(said, table=table, agent=agent)
            self.assertEqual(self.choice(number), (agent, "jobs"))
            first = self.outside.asked[0]
            found[agent] = {"instructions": first["messages"][0]["content"], "tools": [each["function"]["name"] for each in first["tools"]],
                            "asked": first["messages"][1]["content"], "hosts": {httpx.URL(url).host for url, _ in self.outside.sent},
                            "rows": self.read_table(self.made(number)["table"]), "lines": "\n".join(self.jobs.read(number)["overview"]["lines"])}
        general, geo = found["general"], found["geo"]
        # The same question, with other instructions, tools and sources.
        self.assertEqual(general["asked"], geo["asked"])
        self.assertNotEqual(general["instructions"], geo["instructions"])
        self.assertEqual((general["tools"], geo["tools"]), (["query_tables", "finish"], ["find_features", "query_tables", "finish"]))
        self.assertEqual(general["hosts"], {"models.example.org"})
        self.assertEqual(geo["hosts"], {"models.example.org", "nominatim.openstreetmap.org", "overpass-api.de"})
        self.assertEqual([(row["name"], row["confirmed_by"]) for row in general["rows"]], [("Hellisheidi", None), ("Old plant", None), ("Larderello", None)])
        self.assertEqual([row["name"] for row in geo["rows"]], ["Hellisheidi", "Old plant", "Krafla", "Larderello", "Larderello"])
        self.assertTrue(geo["rows"][0]["confirmed_by"])
        self.assertEqual(list(general["rows"][0]), list(geo["rows"][0]))
        self.assertIn("Looks nothing up", general["lines"])
        self.assertNotIn("lookups with every try", general["lines"])
        self.assertIn("Geo would do it in another way", general["lines"])

    def test_general_has_no_way_out(self):
        number = self.done([WELL[0], *GENERAL], table=self.table(), agent="general")
        self.assertIn("There is no tool find_features", self.heard(1)[0]["error"])
        self.assertEqual({httpx.URL(url).host for url, _ in self.outside.sent}, {"models.example.org"})
        self.assertEqual(self.made(number)["outcome"], "published")
        # What it is told of its tools has nothing of searches either.
        self.assertNotIn("r1", json.dumps(self.outside.asked[0]["tools"]))

    def test_a_service_that_is_off_takes_away_only_who_needs_it(self):
        table = self.table()
        offered = lambda: self.box.definitions(self.box.permissions())
        properties = lambda: next(each["function"]["parameters"]["properties"] for each in offered() if each["function"]["name"] == "prepare_agent_task")
        self.assertEqual(properties()["agent"]["enum"], ["general", "geo"])
        services.save_setting("services", "overpass", "enabled", False)
        self.assertNotIn("agent", properties())
        number = self.ready(table=table)
        self.assertEqual(self.choice(number), ("general", "only"))
        self.assertNotIn("nominatim", json.dumps(json.loads(self.rows("SELECT profile FROM agent_tasks")[0][0])["services"]))
        self.refused("Geo can't do this now. Overpass is off", table=table, agent="geo")
        self.refused("No agent can do this now. General: It needs a saved table. Geo: Overpass is off")
        services.save_setting("services", "overpass", "enabled", None)
        services.save_setting("tools", "query_tables", "enabled", False)
        self.refused("No agent can do this now", table=table)

    def test_a_request_decides_who_can_do_it(self):
        table = self.table()
        for request, wanted in (({}, ("geo", "only")), ({"agent": "geo"}, ("geo", "only")), ({"table": table}, ("general", "default")),
                                ({"table": table, "agent": "general"}, ("general", "jobs")), ({"table": table, "agent": "geo"}, ("geo", "jobs")),
                                ({"table": table, "no_lookups": True}, ("general", "only"))):
            with self.subTest(request=request):
                self.assertEqual(self.choice(self.ready(**request)), wanted)
        self.refused("needs a saved table", agent="general")
        self.refused("looks things up elsewhere", table=table, no_lookups=True, agent="geo")
        self.refused("No agent can do this now", no_lookups=True)
        for forged in ({"agent": "Maps"}, {"agent": "documents"}, {"agent": ["geo"]}, {"agent": "geo", "instructions": "x"}, {"agent": "geo", "profile": {}},
                       {"agent": "geo", "tools": ["search_web"]}, {"agent": "general", "services": ["web_search"]}, {"model": "Other"}):
            with self.subTest(forged=forged), self.assertRaises(AppError):
                self.prepare(table=table, **forged)

    def test_who_asks_can_not_get_more_than_it_has(self):
        table = self.table()
        reader = self.box.permissions(Grant(("tables.read", "geo.background")))
        self.assertEqual(self.choice(self.prepare(table=table, caller=reader)), ("general", "only"))
        self.refused("may not use find_features", table=table, agent="geo", caller=reader)
        about = next(each["function"] for each in self.box.definitions(reader) if each["function"]["name"] == "prepare_agent_task")
        self.assertNotIn("agent", about["parameters"]["properties"])

    def test_the_same_choice_is_one_job_and_another_one_is_its_own(self):
        table, request_id = self.table(), str(uuid4())
        first = self.prepare(request_id=request_id, table=table)
        self.assertEqual(self.prepare(request_id=request_id, table=table, agent="general"), first)
        other = self.prepare(request_id=request_id, table=table, agent="geo")
        self.assertNotEqual(other, first)
        self.assertEqual(self.prepare(request_id=request_id, table=table, agent="geo"), other)
        self.assertEqual(self.prepare(request_id=request_id, table=table), first)
        # Named first, and then left out: the same too.
        again = str(uuid4())
        self.assertEqual(self.prepare(request_id=again, table=table, agent="general"), self.prepare(request_id=again, table=table))

    def test_many_at_once_make_one_job_for_each_choice(self):
        table, request_id, found = self.table(), str(uuid4()), []
        threads = [threading.Thread(target=lambda agent=agent: found.append((agent, self.prepare(request_id=request_id, table=table, agent=agent))))
                   for agent in (None, "general", "geo") * 4]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(found), 12)
        by_agent = {agent: {number for each, number in found if each == agent} for agent in (None, "general", "geo")}
        self.assertEqual((by_agent[None], len(by_agent["geo"]), self.rows("SELECT count(*) FROM jobs")), (by_agent["general"], 1, [(2,)]))

    def test_a_decision_stays_when_the_default_changes(self):
        table, request_id = self.table(), str(uuid4())
        first = self.prepare(request_id=request_id, table=table)
        task = agent_tasks.COMPARE_REGIONS
        turned = agent_tasks.Task(task.name, task.title, task.about, task.revision, task.executors[::-1])
        for change in (mock.patch.dict(agent_tasks.TASKS, {task.name: turned}), mock.patch.dict(agents.BUILT_IN)):
            with change:
                self.restart()
                self.assertEqual(self.prepare(request_id=request_id, table=table), first)
        with mock.patch.dict(agent_tasks.TASKS, {task.name: turned}):
            self.assertEqual(self.choice(self.prepare(table=table)), ("geo", "default"))
            # It is what was approved that runs.
            self.outside.said = [*GENERAL]
            self.assertEqual(self.jobs.wait(first), "waiting_for_start")
            self.start(first)
            self.assertEqual(self.jobs.wait(first), "done", self.reason(first))
        self.assertEqual((self.choice(first), self.outside.to("overpass")), (("general", "default"), []))

    def test_an_overview_is_only_stale_by_what_its_own_agent_uses(self):
        number = self.ready(table=self.table())
        services.save_setting("services", "overpass", "enabled", False)
        agents.change("geo", {"instructions": "Metric."}, agents.read_all()[2])
        self.assertIsNone(self.jobs.read(number)["overview"]["stale"])
        agents.change("general", {"instructions": "Brief."}, agents.read_all()[2])
        with self.assertRaisesRegex(AppError, "settings of General changed"):
            self.start(number)

    def test_retry_keeps_the_choice(self):
        number = self.done([httpx.Response(500)] * 3, "failed", table=self.table(), agent="geo")
        self.restart()
        self.outside.said = [*GEO]
        self.jobs.retry(number, self.jobs.read(number)["retry"])
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        self.assertEqual((self.choice(number), self.made(number)["regions"][0]["confirmed"]), (("geo", "jobs"), 1))

    def test_the_form_gets_the_same_choices(self):
        services.save_setting("services", "overpass", "enabled", False)
        [task] = agent_tasks.described(self.box)
        self.assertEqual([(each["id"], each["needs_table"], each["looks_up"], each["problem"]) for each in task["agents"]], [
            ("general", True, [], None), ("geo", False, ["Nominatim", "Overpass"], "Overpass is off in /services.")])


class DelegationTest(harness.TaskTest):
    """From a question in the chat to the table, with a model that is made up. What a real model chooses is in docs/development.md."""

    def setUp(self):
        super().setUp()
        models.known_abilities["https://models.example.org/v1", "small"] = {"chat": True, "modes": ["tools"], "thinking": {"options": [], "default": None}}
        self.addCleanup(models.known_abilities.pop, ("https://models.example.org/v1", "small"), None)
        self.wells = self.table(title="Plants of our survey")

    def ask(self, text, *said, agent=None):
        self.outside.said = [*said, *([] if isinstance(said[-1], str) else ["It waits for Start."])]

        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(self.outside)) as client:
                return [event async for event in models.chat(client, self.box, "Gateway", [{"role": "user", "content": text}], agent=agent)]

        self.outside.sent.clear()
        events = asyncio.run(go())
        return events

    def prepared(self, **chosen):
        return [call("prepare_agent_task", subject="geothermal plants", regions=["Iceland", "Italy"], table=self.wells, **chosen)]

    def offered(self):
        return next(each["function"]["parameters"]["properties"] for each in self.outside.asked[0]["tools"] if each["function"]["name"] == "prepare_agent_task")

    def only_job(self, jobs=1):
        found = self.rows("SELECT job_no FROM jobs ORDER BY job_no")
        self.assertEqual(len(found), jobs)
        self.assertEqual(self.jobs.wait(found[-1][0]), "waiting_for_start")
        return found[-1][0]

    def finish(self, number, said):
        self.outside.sent.clear()
        self.outside.said = [*said]
        self.start(number)
        self.assertEqual(self.jobs.wait(number), "done", self.reason(number))
        return {httpx.URL(url).host for url, _ in self.outside.sent}

    def test_two_questions_lead_to_two_ways_of_working(self):
        maps = {"nominatim.openstreetmap.org", "overpass-api.de"}
        for place, (text, agent, said, hosts) in enumerate((
                ("How many plants does our survey have in Iceland and in Italy? In the background.", "general", GENERAL, set()),
                ("Check our survey of Iceland and Italy against the map, and add what it misses. In the background.", "geo", GEO, maps)), 1):
            with self.subTest(agent=agent):
                self.ask(text, self.prepared(agent=agent))
                # Both were there to choose from, with what each does.
                offered = self.offered()["agent"]
                self.assertEqual(offered["enum"], ["general", "geo"])
                self.assertIn("looks nothing up", offered["description"])
                self.assertIn("checks which of its places are on the map", offered["description"])
                # The chat asked its model twice, and nothing else went out before Start.
                self.assertEqual(({httpx.URL(url).host for url, _ in self.outside.sent}, len(self.outside.sent)), ({"models.example.org"}, 2))
                number = self.only_job(place)
                overview = self.jobs.read(number)["overview"]
                self.assertEqual((overview["agent"]["id"], overview["agent"]["chosen"], overview["requester"]), (agent, "chat", "General"))
                self.restart()
                self.assertEqual(self.finish(number, said), {"models.example.org", *hosts})
                made = self.made(number)
                self.assertEqual([each["places"] for each in made["regions"]], [2, 1] if agent == "general" else [3, 2])
                session = self.jobs.items_page(number, describe=self.tasks.describe_items)["items"][0]
                self.assertTrue(session["detail"].startswith(agents.BUILT_IN[agent].title))

    def test_left_out_it_is_the_default_also_when_that_changed(self):
        self.ask("Compare our plants in Iceland and Italy in the background.", self.prepared())
        self.assertEqual(self.jobs.read(self.only_job())["overview"]["agent"], {"id": "general", "title": "General", "chosen": "default"})
        task = agent_tasks.COMPARE_REGIONS
        with mock.patch.dict(agent_tasks.TASKS, {task.name: agent_tasks.Task(task.name, task.title, task.about, task.revision, task.executors[::-1])}), \
                mock.patch.object(agent_tasks, "COMPARE_REGIONS", agent_tasks.Task(task.name, task.title, task.about, task.revision, task.executors[::-1])):
            self.restart()
            self.ask("Compare our plants in Iceland and Italy in the background.", self.prepared())
            self.assertIn("geo does it then", self.offered()["agent"]["description"])
            self.assertEqual(self.jobs.read(self.only_job(2))["overview"]["agent"], {"id": "geo", "title": "Geo", "chosen": "default"})
        self.assertEqual(self.jobs.read(1)["overview"]["agent"]["chosen"], "default")

    def test_nothing_may_be_looked_up(self):
        # Also when the model names the agent that would: it hears why not, and makes the right job.
        self.ask("Only use our table, look nothing up. In the background.", self.prepared(agent="geo", no_lookups=True), self.prepared(no_lookups=True))
        self.assertIn("looks things up elsewhere", json.loads(self.outside.asked[1]["messages"][-1]["content"])["error"])
        number = self.only_job()
        self.assertEqual(self.jobs.read(number)["overview"]["agent"]["id"], "general")
        self.assertEqual(self.finish(number, GENERAL), {"models.example.org"})

    def test_a_question_back_makes_no_job(self):
        self.ask("Do the plants in the background.", "Which regions, and shall I check them on the map?")
        self.assertEqual(self.rows("SELECT count(*) FROM jobs"), [(0,)])

    def test_a_service_that_is_off_leaves_no_choice(self):
        services.save_setting("services", "overpass", "enabled", False)
        self.ask("Check our survey against the map in the background.", self.prepared(agent="geo"), "Overpass is off, so I can't check it on the map.")
        self.assertNotIn("agent", self.offered())
        self.assertIn("error", json.loads(self.outside.asked[1]["messages"][-1]["content"]))
        self.assertEqual(self.rows("SELECT count(*) FROM jobs"), [(0,)])


if __name__ == "__main__":
    harness.unittest.main()
