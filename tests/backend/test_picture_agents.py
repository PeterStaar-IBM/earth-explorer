"""The jobs in which every picture gets an agent of its own (picture_agents.py): which pictures, the tools, one new version
for each document, pictures without a place, a server that fails, Stop and Resume, and the limits. The model is made up."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import httpx

from earth_explorer import agents, analysis_operations, document_edits, picture_agents, picture_tools, tools
from earth_explorer.archive_editor import Edit
from earth_explorer.geocoding import Geocoder, Pace
from earth_explorer.tools import Found, Toolbox
import test_descriptions
from test_analysis_jobs import until
from test_descriptions import picture_of

PLACED = {"places": [{"name": "A", "pixel": [5, 5], "latitude": 24.0, "longitude": 46.0}, {"name": "B", "pixel": [60, 40], "latitude": 23.0, "longitude": 47.5}],
          "features": [{"name": "Well 1", "type": "point", "pixels": [[30, 20]]}]}


def calls(*wanted):
    """An answer that calls these tools, each (name, arguments)."""
    return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {"content": "", "tool_calls": [
        {"id": f"c{number}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}} for number, (name, arguments) in enumerate(wanted)]}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 3}})


def said(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {}})


class PictureAgentsTest(test_descriptions.DescriptionTest):
    def setUp(self):
        super().setUp()
        for each in picture_agents.OPERATIONS:
            analysis_operations.install(each)
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
        self.box = self.analysis.box = Toolbox(client, Geocoder(client, mock.Mock(get=lambda _key: None), Pace(0)), self.assets)
        self.box.jobs = self.jobs
        patch = mock.patch.dict(picture_agents.APP, {"box": self.box})
        patch.start()
        self.addCleanup(patch.stop)
        picture_agents.SEARCHES.found.clear()
        self.answer = self.place

    def place(self, messages):
        """Measures, saves, and then says so: three requests."""
        done = sum(message["role"] == "assistant" for message in messages)
        return said("Placed with A and B.") if done == 2 else calls(("locate_map", {"document": "wrong", "picture": 99, **PLACED, **({"save_in_document": True} if done else {})}))

    def maps(self, name="maps", *classes):
        """A document with pictures of these classes."""
        paper = self.paper(name, pictures=len(classes))
        if edits := [Edit("class", number, None, each) for number, each in enumerate(classes, 1) if each]:
            self.edit(paper, 1, *edits)
        return paper

    def data(self, asset_id):
        return self.library().data(self.path(asset_id))

    def reason(self, documents, **options):
        number = self.prepare({"documents": documents}, operation="locate_maps", options=options)
        self.jobs.wait(number, seconds=20)
        return self.jobs.items_page(number, None, None, None)["items"][0]["reason"]

    def test_each_map_gets_an_agent_and_the_document_one_version(self):
        self.server.slow = 0.05
        papers = [self.maps("one", "geographical_map", "logo", "stratigraphic_chart", None), self.maps("two", "topographical_map")]
        number = self.do("locate_maps", papers)
        # Three maps, each with three requests; the logo and the one without a class have no agent.
        self.assertEqual(len(self.asked), 9)
        self.assertGreater(self.server.most, 1)
        self.assertEqual([self.numbers(paper) for paper in papers], [[1, 2, 3]] * 2)
        self.assertEqual([sorted(self.data(paper)) for paper in papers], [[1, 3], [1]])
        self.assertIn("Well 1", [row[0] for row in self.data(papers[0])[1]])
        self.assertEqual(self.assets.read(papers[0])["versions"][-1]["edited"]["by"], "locate_maps")
        changes = self.changes(number)
        self.assertEqual((changes["data:3"]["state"], changes["data:3"]["reason"]), ("saved", "Placed with A and B."))
        self.assertEqual(self.page(number)["documents"][0]["notes"], {"no_class": [4], "saved_version": 3})
        # What an agent gets: its prompt, its picture, and only tools that look something up or measure.
        first = self.asked[0]
        self.assertIn("You are the geographic mapper", first[0]["content"])
        self.assertEqual(picture_of(first[1]["content"])[1], (64, 48))
        offered = {tool["function"]["name"]: tool["function"]["parameters"]["properties"] for tool in self.server.requests[0][1]["tools"]}
        self.assertEqual(set(offered), {"read_document", "locate_map", "search_places", "find_features", "search_wikidata", "query_wikidata", "measure_distance"})
        self.assertFalse({"show", "save_as", "replace"} & set(offered["locate_map"]))
        # Nothing else came into the library.
        self.assertEqual(self.rows("SELECT count(*) FROM assets WHERE kind = 'table'"), [(0,)])
        self.assertEqual(self.reason(papers[:1]), "Its pictures of this kind have data already.")

        # All of them on the globe, and no longer those that were undone.
        def shown(**arguments):
            events = []
            asyncio.run(picture_tools.show_picture_places(self.box, arguments, events.append))
            return [(event["shapes"]["document"][:8], event["shapes"]["picture"], event["shapes"]["keep"]) for event in events]

        one, two = (paper[:8] for paper in papers)
        self.assertEqual(shown(job=str(number)), [(one, 1, False), (one, 3, True), (two, 1, True)])
        whole = self.page(number)
        review = {"action_id": str(uuid4()), "revision": whole["revision"],
                  "changes": [each["id"] for each in whole["documents"][0]["changes"] if each["field"] == "data:3"]}
        document_edits.decide(self.assets, self.library(), number, "undo", review)
        self.assertEqual(sorted(self.data(papers[0])), [1])
        self.assertEqual(shown(job=str(number)), [(one, 1, False), (two, 1, True)])
        self.assertEqual(shown(document=f"{one}_v4"), [(one, 1, False)])

    def test_a_picture_without_a_place_and_documents_without_classes(self):
        self.answer = lambda messages: said("It is a column of rock units, without a location.") if picture_of(messages[1]["content"])[0][0] == 2 else self.place(messages)
        paper = self.maps("mixed", "geographical_map", "stratigraphic_chart")
        changes = self.changes(self.do("locate_maps", [paper]))
        self.assertEqual({field: change["state"] for field, change in changes.items()}, {"data:1": "saved", "data:2": "none_found"})
        self.assertIn("column of rock units", changes["data:2"]["reason"])
        self.assertIn("Classify its pictures first", self.reason([self.maps("new", None, "logo")]))
        # One that is named needs no class.
        self.do("locate_maps", [self.maps("named", None)], parts={"kind": "picture", "numbers": [1]})

    def test_only_some_kinds_and_nothing_saved_before_the_review(self):
        paper = self.maps("kinds", "geographical_map", "stratigraphic_chart")
        number = self.do("locate_maps", [paper], kinds=["stratigraphic_chart"], write="review", focus="Only the wells")
        self.assertEqual((list(self.changes(number)), self.data(paper)), (["data:2"], {}))
        self.assertIn("What the user wants to know: Only the wells", self.asked[0][1]["content"][0]["text"])
        self.decide(number, "accept", "data:2")
        self.assertEqual(list(self.data(paper)), [2])

    def test_a_server_that_fails_in_between_does_not_begin_the_conversation_again(self):
        failed = []

        def answer(messages):
            if len(messages) > 3 and len(failed) < 2:
                failed.append(len(messages))
                return httpx.Response(503, json={"error": "later"})
            return self.place(messages)

        self.answer = answer
        paper = self.maps("busy", "geographical_map")
        self.do("locate_maps", [paper])
        self.assertEqual((len(self.asked), sum(len(messages) == 2 for messages in self.asked), list(self.data(paper))), (5, 1, [1]))

    def test_stop_and_resume_go_on_in_the_conversation(self):
        self.server.hold_from = 2
        self.server.open.clear()
        paper = self.maps("stopped", "geographical_map")
        number = self.begin({"documents": [paper]}, operation="locate_maps", options={})
        until(lambda: len(self.server.requests) == 2)
        self.jobs.stop(number)
        until(lambda: self.jobs.read(number)["state"] == "stopped")
        self.server.open.set()
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number, seconds=20), "done")
        self.assertEqual((sum(len(messages) == 2 for messages in self.asked), list(self.data(paper))), (1, [1]))
        # The image of the tool is not written down: the agent can ask for it again.
        self.assertIn(picture_agents.WAS_SHOWN, [message["content"] for message in self.asked[-2]])

    def test_an_agent_that_never_ends_keeps_what_it_saved(self):
        self.answer = lambda messages: calls(("locate_map", {**PLACED, "save_in_document": True}))
        paper = self.maps("endless", "geographical_map")
        changes = self.changes(self.do("locate_maps", [paper]))
        self.assertEqual((len(self.asked), changes["data:1"]["state"]), (picture_agents.MOST_TURNS, "saved"))
        self.assertIn("not done after", changes["data:1"]["reason"])
        # A request has the picture, and only the last image of a tool.
        self.assertEqual(max(sum(not isinstance(message["content"], str) for message in messages) for messages in self.asked), 2)

    def test_a_search_gives_rows_and_saves_no_table(self):
        found = Found("Oil fields", "Wikidata", "q", [], [], 2, [{"name": "Birbah", "latitude": 18.0, "longitude": 55.3, "url": "u"}, {"name": None, "latitude": 1, "longitude": 2, "url": "u"}], {})
        searched = mock.AsyncMock(return_value=found)

        async def search(box, _arguments, notify):
            return await box.search_once({"kind": "oil field"}, False, notify, searched)

        self.answer = lambda messages: calls(("search_wikidata", {"kind": "oil field", "area": "Oman"})) if len(messages) == 2 else \
            said("Nothing fits.") if messages[-1]["role"] == "tool" else None
        with mock.patch.dict(tools.TOOLS, {"search_wikidata": replace(tools.TOOLS["search_wikidata"], run=search)}):
            self.do("locate_maps", [self.maps("fields", "geographical_map", "geographical_map")])
        answer = json.loads(next(messages for messages in self.asked if len(messages) > 2)[-1]["content"])
        self.assertEqual((answer["columns"], answer["rows"], answer["requests_left"]), (["name", "latitude", "longitude"], [["Birbah", 18.0, 55.3]], picture_agents.MOST_TURNS - 1))
        self.assertEqual(self.rows("SELECT count(*) FROM assets WHERE kind = 'table'"), [(0,)])

    def test_the_overview_and_the_settings_of_the_agent(self):
        paper = self.maps("overview", "geographical_map")
        number = self.prepare({"documents": [paper]}, operation="locate_maps", options={})
        self.jobs.wait(number, seconds=20)
        about = self.jobs.read(number)["overview"]
        text = "\n".join(about["lines"])
        self.assertIn("the Geographic mapper, with at most 24 requests", text)
        self.assertIn("At least 1 request, and at most 24.", text)
        self.assertIn("The agents can look things up at Nominatim, ", text)
        self.assertEqual((about["calls"], about["specialization"]), ({"least": 1, "most": 24}, "Geographic mapper"))
        own = agents.read()
        changed = {**own.agents, "geographic-mapper": replace(own.find("geographic-mapper"), model="Here")}
        with mock.patch.object(agents, "read", lambda: SimpleNamespace(find=lambda name: changed[name], agents=changed)):
            routes = self.analysis.choose_routes(analysis_operations.OPERATIONS["locate_maps"], {"models": {}, "chat": "Gateway"})
            self.assertEqual((routes["read"].name, routes["read"].reason), ("Here", "agent"))

    def test_a_tool_that_was_switched_off_stops_the_job(self):
        paper = self.maps("off", "geographical_map")
        number = self.prepare({"documents": [paper]}, operation="locate_maps", options={})
        self.jobs.wait(number, seconds=20)
        Toolbox.set_enabled("locate_map", False)
        self.jobs.start(number, self.jobs.read(number)["revision"])
        self.jobs.wait(number, seconds=20)
        self.assertEqual(len(self.asked), 0)
        self.assertIn("off in /tools", self.jobs.read(number)["message"])

    def test_charts(self):
        def answer(messages):
            return said("Done.") if len(messages) > 3 else calls(("read_chart", {"type": "pie", "series": [{"name": "A", "values": [60]}, {"name": "B", "values": [40]}], "save_in_document": True}))

        self.answer = answer
        paper = self.maps("charts", "pie_chart", "geographical_map")
        self.do("read_charts", [paper])
        self.assertEqual(self.data(paper), {1: [["slice", "percent", "how"], ["A", "60", "printed"], ["B", "40", "printed"]]})

    def test_as_many_agents_work_at_once_as_speed_allows(self):
        self.server.slow = 0.1
        self.do("locate_maps", [self.maps("many", *["geographical_map"] * 12)])
        self.assertEqual((len(self.asked), self.server.most), (36, self.speed.agents))
