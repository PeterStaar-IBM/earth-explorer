"""An agent asks another one while it answers: who may, what the helper can do, and what the chat and the log get of it."""

import json
import unittest
from unittest import mock

import httpx
from earth_explorer import agents, models, tools
from earth_explorer.permissions import HELPER
import test_turns
from test_turns import reply

LINKS = "agents:\n  general: {may_ask: [geo, documents]}\n  documents: {may_ask: [geo]}\n  geo: {may_ask: [general], instructions: Prefer metric units.}\n"


def ask(agent="geo", question="Where is the rig?"):
    return "ask_agent", {"agent": agent, "question": question}


class AskAgentTest(unittest.TestCase):
    table, answer, ask = (getattr(test_turns.TurnsTest, name) for name in ("table", "answer", "ask"))

    def setUp(self):
        test_turns.TurnsTest.setUp(self)
        self.link(LINKS)

    def link(self, text):
        (self.config / "agents.yaml").write_text(text)

    def result(self, events, number=0):
        return [event["tool_result"] for event in events if "tool_result" in event][number]

    def offered(self, number):
        return {tool["function"]["name"] for tool in self.requests[number].get("tools", [])}

    def test_the_answer_goes_to_the_agent_that_asks(self):
        rigs = self.table("Rigs")
        events, turn = self.ask(reply("", ask()), reply("", ("query_tables", {"assets": [rigs], "sql": "SELECT * FROM t1"})),
                                reply("The rig is at 1.5, 2.5."), reply("Maps says: 1.5, 2.5."), agent="documents", text="SECRET of the user")
        asked, helped, _, after = self.requests
        prompt = helped["messages"][0]["content"]
        self.assertIn("You are the guide for places and maps.", prompt)
        self.assertIn("Prefer metric units.", prompt)
        self.assertIn("Now the agent Documents asks you", prompt)
        self.assertNotIn("/agents", prompt)
        # Only the question, and nothing of the conversation.
        self.assertEqual(helped["messages"][1:], [{"role": "user", "content": "Where is the rig?"}])
        self.assertNotIn("SECRET", json.dumps(helped))
        given = json.loads(after["messages"][-1]["content"])
        self.assertEqual((given["agent"], given["answer"]), ("Maps", "The rig is at 1.5, 2.5."))
        self.assertEqual(len(given["used"]), 1)
        self.assertEqual([each["asset"] for each in given["tables_and_documents"]], [rigs])
        # The user reads only what Documents writes.
        self.assertEqual("".join(event.get("text", "") for event in events), "Maps says: 1.5, 2.5.")
        self.assertEqual([event["tool"]["name"] for event in events if "tool" in event], ["ask_agent"])
        self.assertEqual(next(event["tool"]["details"] for event in events if "tool" in event), "Maps: Where is the rig?")
        self.assertEqual(self.result(events)["summary"], "Maps answered, with 1 tool")
        self.assertTrue(any(event.get("status", "").startswith("Maps: Query tables") for event in events))
        # What it worked with is known in the next question too, also after another agent was chosen.
        self.assertEqual((turn["agent"], [each["asset"] for each in turn["references"]]), ("documents", [rigs]))

    def test_the_log_keeps_the_steps_of_a_helper_apart(self):
        events, _ = self.ask(reply("", ask()), reply("", ("list_assets", {})), reply("None."), reply("None."), agent="documents")
        kinds = [event["trace"]["type"] for event in events if "trace" in event]
        self.assertEqual(kinds.count("model_request"), 2)
        self.assertEqual(kinds.count("agent_request"), 2)
        self.assertEqual((kinds.count("agent_tool_call"), kinds.count("agent_tool_result")), (1, 1))
        self.assertTrue(all("body" not in event["trace"] and event["trace"]["agent"] == "geo" for event in events
                            if event.get("trace", {}).get("type", "").startswith("agent_")))

    def test_several_agents_can_ask_the_same_one(self):
        for asker in ("general", "documents"):
            self.requests.clear()
            events, _ = self.ask(reply("", ask()), reply("Here."), reply("Done."), agent=asker)
            self.assertTrue(self.result(events)["ok"], asker)
        # And one can ask several, in one answer.
        events, _ = self.ask(reply("", ask(), ask("documents")), reply("From Maps."), reply("From Documents."), reply("Both."), agent="general")
        self.assertEqual([json.loads(self.result(events, number)["content"])["answer"] for number in (0, 1)], ["From Maps.", "From Documents."])

    def test_only_who_may_ask_is_offered_the_tool_and_only_for_those_agents(self):
        self.link("agents: {documents: {may_ask: [geo]}, general: {may_ask: []}}")
        events, _ = self.ask(reply("", ask("general")), reply("No."), agent="documents")
        [tool] = [each["function"] for each in self.requests[0]["tools"] if each["function"]["name"] == "ask_agent"]
        self.assertEqual(tool["parameters"]["properties"]["agent"]["enum"], ["geo"])
        self.assertIn(agents.BUILT_IN["geo"].about, tool["parameters"]["properties"]["agent"]["description"])
        self.assertIn("Choose the agent from geo", self.result(events)["summary"])
        self.assertEqual(len(self.requests), 2)
        # It doesn't send the user to an agent that it can ask itself.
        self.assertNotIn("/agents geo (", self.requests[0]["messages"][0]["content"])
        self.requests.clear()
        events, _ = self.ask(reply("", ask("documents")), reply("No."), agent="general")
        self.assertNotIn("ask_agent", self.offered(0))
        self.assertFalse(self.result(events)["ok"])
        self.assertEqual(len(self.requests), 2)

    def test_a_helper_asks_nobody_and_leaves_what_is_for_the_user(self):
        events, _ = self.ask(reply("", ask("general")), reply("Yes."), reply("No."), agent="geo")
        everything = self.offered(1)
        for name in ("ask_agent", "show_view", "edit_document_metadata", "propose_job_action", "propose_collection_change",
                     "prepare_analysis_job", "prepare_agent_task"):
            self.assertNotIn(name, everything)
        self.assertLessEqual({"query_tables", "find_features", "show_markers", "create_table"}, everything)
        # Also when its model calls one anyway: General may ask Maps, but not now.
        self.requests.clear()
        events, _ = self.ask(reply("", ask("general")), reply("", ask("geo")), reply("I can't."), reply("No."), agent="geo")
        self.assertEqual(len(self.requests), 4)
        self.assertIn("(failed: The tool ask_agent is not available.)", json.loads(self.result(events)["content"])["used"][0])
        for tool in tools.TOOLS.values():
            self.assertFalse(tool.helps and tool.effect in ("changes", "proposes", "asks"), tool.name)
        self.assertFalse(self.box.permissions(agents.BUILT_IN["documents"].grant, HELPER).allows("edit_document_metadata"))

    def test_each_uses_its_own_model(self):
        self.link("agents: {documents: {model: Other, may_ask: [geo, wells]}, wells: {title: Wells, model: Local}}")
        hosts = []
        original = models.stream_turn

        def noted(client, server, *rest):
            hosts.append(httpx.URL(server.url).host)
            return original(client, server, *rest)

        with mock.patch.object(models, "stream_turn", noted):
            self.ask(reply("", ask(), ask("wells")), reply("A"), reply("B"), reply("C"), agent="documents", model="Gateway")
        # Maps has the model of the chat, not the one of Documents.
        self.assertEqual(hosts, ["other.test", "gateway.test", "127.0.0.1", "other.test"])
        found = {each["id"]: each["server"] for each in models.agents_overview(self.box, "Gateway")["agents"]}
        self.assertEqual((found["geo"]["local"], found["wells"]["local"]), (False, True))

    def test_a_helper_that_fails_is_said_and_the_answer_goes_on(self):
        self.link("agents: {documents: {may_ask: [geo]}, geo: {model: Gone}}")
        events, turn = self.ask(reply("", ask()), reply("I could not ask Maps."), agent="documents")
        self.assertIn("Maps uses the model Gone, which is no longer available", self.result(events)["summary"])
        self.assertEqual(turn["status"], "complete")
        self.link(LINKS)
        broken = httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "The rig is"}, "finish_reason": "length"}]})
        events, _ = self.ask(reply("", ask()), broken, reply("Only a part."), agent="documents")
        given = json.loads(self.result(events)["content"])
        self.assertIn("The rig is", given["answer"])
        self.assertEqual(given["note"], "This answer is not complete.")
        self.assertEqual(self.result(events)["summary"], "Maps could not finish its answer")

    def test_it_ends(self):
        with mock.patch.object(tools, "MOST_ASKED", 1):
            events, _ = self.ask(reply("", ask(), ask()), reply("Once."), reply("Done."), agent="documents")
        self.assertTrue(self.result(events)["ok"])
        self.assertIn("can ask other agents 1 times", self.result(events, 1)["summary"])
        with mock.patch.object(models, "MOST_HELP_STEPS", 1):
            events, _ = self.ask(reply("", ask()), reply("", ("list_assets", {})), reply("Done."), agent="documents")
        self.assertIn("I stopped after 1 step", json.loads(self.result(events)["content"])["answer"])
        self.assertFalse(any("stopped" in event for event in events))
        for question in ("", " ", "x" * 4001, None):
            events, _ = self.ask(reply("", ask(question=question)), reply("No."), agent="documents")
            self.assertIn("question must be text", self.result(events)["summary"])

    def test_the_overview_says_why_nobody_can_be_asked(self):
        found = {each["id"]: each for each in models.agents_overview(self.box, "Gateway")["agents"]}
        self.assertEqual((found["documents"]["settings"]["may_ask"], found["documents"]["cannot_ask"]), (["geo"], None))
        self.box.set_enabled("ask_agent", False)
        found = {each["id"]: each for each in models.agents_overview(self.box, "Gateway")["agents"]}
        self.assertEqual(found["documents"]["cannot_ask"], "It is off in /tools.")


if __name__ == "__main__":
    unittest.main()
