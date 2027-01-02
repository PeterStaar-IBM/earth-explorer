"""The built-in agents, what agents.yaml can change of them, and agents of the user."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from earth_explorer import agents, analysis_operations, extract_metadata, models, summarize, tools
from earth_explorer.permissions import SAVE_TABLES, rendered
from earth_explorer.settings import AppError, read_yaml

ROOT = Path(__file__).resolve().parents[2]


class AgentsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "config").mkdir()
        self.file = Path(folder.name) / "config" / "agents.yaml"
        for patch in (mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": folder.name}),
                      mock.patch.dict(analysis_operations.OPERATIONS, {each.NAME: each.OPERATION for each in (extract_metadata, summarize)})):
            patch.start()
            self.addCleanup(patch.stop)

    def read(self, text):
        self.file.write_text(text)
        return agents.read()

    def test_without_a_file_the_built_in_agents_are_there(self):
        found = agents.read()
        self.assertEqual((found.default, list(found.agents)), ("general", ["general", "documents", "geo", *agents.SPECIALISTS]))
        self.assertEqual(found.find(None).id, "general")
        self.assertEqual(found.agents["general"].grant.tools(tools.TOOLS), tuple(name for name in tools.TOOLS if name not in ("locate_map", "read_chart", "check_molecule", "save_materials")))
        self.assertEqual([agent.grant.agents for agent in found.agents.values()], [agents.SPECIALISTS, agents.SPECIALISTS, (), (), (), ()])
        for empty in ("", "# Nothing yet\n", "agents:\n", "agents:\n  geo:\n"):
            self.assertEqual(self.read(empty), found)

    def test_documents_has_tables_and_proposals_and_no_maps_or_web(self):
        documents = set(agents.BUILT_IN["documents"].grant.tools(tools.TOOLS))
        self.assertLessEqual({"read_document", "query_tables", "edit_document_metadata", "propose_collection_change",
                              "propose_job_action", "prepare_analysis_job"}, documents)
        self.assertFalse(documents & {"search_web", "read_webpage", "query_wikidata", "search_wikidata", "find_features",
                                      "search_places", "show_markers", "clear_map", "create_table", "edit_table", "make_chart"})
        geo = set(agents.BUILT_IN["geo"].grant.tools(tools.TOOLS))
        self.assertLessEqual({"find_features", "query_wikidata", "show_markers", "create_table", "make_chart"}, geo)
        self.assertFalse(geo & {"read_document", "search_web", "edit_document_metadata", "prepare_analysis_job"})

    def test_only_what_is_given_changes(self):
        found = self.read("default: geo\nagents:\n  documents:\n    model: Gateway\n    thinking: off\n    max_steps: 5\n")
        changed, base = found.agents["documents"], agents.BUILT_IN["documents"]
        self.assertEqual(found.default, "geo")
        self.assertEqual((changed.model, changed.thinking, changed.max_steps), ("Gateway", "off", 5))
        self.assertEqual((changed.grant, changed.prompt, changed.instructions), (base.grant, base.prompt, ""))
        self.assertEqual(changed.changed, {"model", "thinking", "max_steps"})
        self.assertEqual(found.agents["geo"], agents.BUILT_IN["geo"])

    def test_an_empty_list_takes_everything_away_and_an_exclusion_is_last(self):
        self.assertEqual(self.read("agents: {geo: {tool_groups: []}}").agents["geo"].grant.tools(tools.TOOLS), ())
        mixed = self.read("agents: {geo: {tool_groups: [wikidata], tools: [clear_map], exclude_tools: [query_wikidata]}}")
        self.assertEqual(mixed.agents["geo"].grant.tools(tools.TOOLS), ("search_wikidata", "clear_map"))
        star = self.read('agents: {general: {tool_groups: ["*"], exclude_tools: [search_web]}}').agents["general"]
        self.assertEqual(set(tools.TOOLS) - set(star.grant.tools(tools.TOOLS)), {"search_web"})
        some = self.read("agents: {documents: {operations: [summarize], grants: [tables.save]}}").agents["documents"]
        self.assertEqual((some.grant.operations, some.grant.grants), ({"summarize"}, {SAVE_TABLES}))

    def test_a_mistake_names_the_field_and_the_choices(self):
        for text, expected in {
            "standard: geo": "standard is not a setting",
            "default: maps": "default must be one of general, documents, geo",
            "agents: [geo]": "agents must have the settings",
            "agents: {maps: {}}": "no agent maps. The agents are general, documents, geo",
            "agents: {geo: fast}": "agents.geo must have settings",
            "agents: {geo: {prompt: x}}": "agents.geo.prompt is not a setting. Use title, about, instructions",
            "agents: {geo: {tool_groups: [maps]}}": "agents.geo.tool_groups: there is no maps. Choose from \\*, catalogue",
            "agents: {geo: {tool_groups: globe}}": "agents.geo.tool_groups must be a list",
            "agents: {geo: {tools: [fly]}}": "agents.geo.tools: there is no fly",
            "agents: {geo: {tools: [clear_map], exclude_tools: [clear_map]}}": "clear_map is in tools and in exclude_tools",
            "agents: {geo: {grants: [documents.export]}}": "documents.export needs the tool read_document",
            "agents: {documents: {operations: [dream]}}": "operations: there is no dream. Choose from .*summarize",
            "agents: {geo: {max_steps: 0}}": "max_steps must be a whole number from 1",
            "agents: {geo: {max_steps: true}}": "max_steps must be a whole number",
            "agents: {geo: {thinking: hard}}": "thinking must be one of off",
            "agents: {geo: {model: 3}}": "model must be the name of a model",
            f"agents: {{geo: {{instructions: '{'x' * 4001}'}}}}": "at most 4,000 characters",
        }.items():
            with self.subTest(text[:60]), self.assertRaisesRegex(AppError, expected):
                self.read(text)
        with self.assertRaisesRegex(AppError, "There is no agent Atlas"):
            agents.Agents().find("Atlas")

    def test_the_example_is_valid(self):
        found = agents.parse(read_yaml(ROOT / "docs" / "config" / "agents.example.yaml")[1])
        self.assertIn("search_web", found.agents["geo"].grant.tools(tools.TOOLS))

    def test_a_prompt_names_only_what_the_agent_has(self):
        box = tools.Toolbox(mock.Mock(), mock.Mock(), mock.Mock())
        box.analysis = mock.Mock()
        box.tasks = mock.Mock()
        for agent in agents.BUILT_IN.values():
            for grant in (agent.grant, tools.Grant(())):
                allowed = box.permissions(grant)
                text = rendered(agent.lines(), allowed, "\n")
                named = {name for name in tools.TOOLS if name in text}
                self.assertLessEqual(named, allowed.tools, agent.id)
                self.assertNotRegex(text, r"(?m)^(- )?\[[a-z_.]+[\],]")

    # Saving

    def revision(self):
        return agents.read_all()[2]

    def test_a_change_keeps_comments_and_other_agents_and_a_reset_takes_it_away(self):
        self.file.write_text("# Mine\ndefault: geo\nagents:\n  geo:\n    max_steps: 5  # few\n")
        agents.change("documents", {"instructions": "Cite pages.", "thinking": "low", "model": None}, self.revision())
        text = self.file.read_text()
        for kept in ("# Mine", "default: geo", "max_steps: 5  # few", "Cite pages."):
            self.assertIn(kept, text)
        self.assertEqual(agents.read().agents["documents"].changed, {"instructions", "thinking"})
        agents.change("documents", {"thinking": None}, self.revision())
        self.assertEqual(agents.read().agents["documents"].changed, {"instructions"})
        agents.change("documents", None, self.revision())
        self.assertEqual(agents.read().agents["documents"], agents.BUILT_IN["documents"])
        self.assertEqual(agents.read().agents["geo"].max_steps, 5)
        agents.set_default("general")
        self.assertEqual(agents.read().default, "general")
        self.assertIn("# few", self.file.read_text())

    def test_a_wrong_or_late_change_saves_nothing(self):
        seen = self.revision()
        with self.assertRaisesRegex(AppError, "agents.geo.max_steps"):
            agents.change("geo", {"max_steps": 0}, seen)
        self.assertFalse(self.file.exists())
        # Only looked at.
        self.assertEqual(agents.change("geo", {"tool_groups": []}, None, write=False).grant.groups, ())
        self.assertFalse(self.file.exists())
        agents.change("geo", {"max_steps": 7}, seen)
        before = self.file.read_text()
        with self.assertRaisesRegex(AppError, "changed since you opened"):
            agents.change("geo", {"max_steps": 9}, seen)
        with self.assertRaisesRegex(AppError, "no such agent"):
            agents.change("maps", {}, self.revision())
        with self.assertRaisesRegex(AppError, "no such agent"):
            agents.set_default("maps")
        self.assertEqual(self.file.read_text(), before)

    # Agents of the user

    def test_an_own_agent_starts_from_a_built_in_one(self):
        found = self.read("default: atlas\nagents:\n  atlas: {title: My maps, based_on: geo, max_steps: 5, tools: [search_web]}\n  plain: {title: Plain}\n")
        mine, geo = found.agents["atlas"], agents.BUILT_IN["geo"]
        self.assertEqual((found.default, list(found.agents)), ("atlas", ["general", "documents", "geo", *agents.SPECIALISTS, "atlas", "plain"]))
        self.assertEqual((mine.title, mine.about, mine.prompt, mine.based_on, mine.max_steps), ("My maps", "", geo.prompt, "geo", 5))
        self.assertEqual(mine.changed, {"max_steps", "tools"})
        self.assertEqual(set(mine.grant.tools(tools.TOOLS)) - set(geo.grant.tools(tools.TOOLS)), {"search_web"})
        self.assertEqual(found.agents["plain"].grant, agents.BUILT_IN["general"].grant)
        self.assertEqual(found.agents["geo"], geo)

    def test_a_mistake_in_an_own_agent_is_named(self):
        for text, expected in {
            "agents: {maps: {based_on: geo}}": "no agent maps. .* needs a title",
            "agents: {My Maps: {title: Mine}}": "the ID of an agent has small letters",
            "agents: {maps: {title: '12'}}": "agents.maps.title must be a name",
            "agents: {maps: {title: '  '}}": "agents.maps.title must be a name",
            f"agents: {{maps: {{title: {'x' * 41}}}}}": "at most 40 characters",
            "agents: {atlas: {title: Mine, based_on: other}, other: {title: Other}}": "based_on must be one of general, documents, geo",
            "agents: {maps: {title: GEO}}": "already an agent Maps, with the ID geo",
            "agents: {atlas: {title: Mine}, other: {title: atlas}}": "already an agent Mine",
            "agents: {atlas: {title: Mine, prompt: x}}": "atlas.prompt is not a setting. Use based_on, title, about",
            "agents: {geo: {based_on: general}}": "geo.based_on is not a setting",
            "agents: {geo: {title: '3'}}": "geo.title must be a name",
            "agents: {geo: {title: Documents}}": "geo: there is already an agent Documents",
            "agents: {geo: {title: Atlas}, atlas: {title: Mine}}": "atlas: there is already an agent Atlas, with the ID geo",
        }.items():
            with self.subTest(text[:60]), self.assertRaisesRegex(AppError, expected):
                self.read(text)

    def test_a_built_in_agent_can_have_another_name(self):
        changed = agents.change("geo", {"title": " Map  guide ", "about": "Finds places."}, self.revision())
        self.assertEqual((changed.id, changed.title, changed.about, changed.changed), ("geo", "Map guide", "Finds places.", {"title", "about"}))
        self.assertEqual((agents.title_of("geo"), agents.title_of("general")), ("Map guide", "General"))
        with self.assertRaisesRegex(AppError, "already an agent Map guide"):
            agents.add({"title": "map guide"}, self.revision())
        # The ID is still of this agent: sessions have it.
        with self.assertRaisesRegex(AppError, "already an agent Map guide, with the ID geo"):
            agents.add({"title": "Geo"}, self.revision())
        agents.change("geo", {"title": None}, self.revision())
        self.assertEqual(agents.read().agents["geo"].changed, {"about"})
        self.assertEqual(agents.change("geo", None, self.revision()), agents.BUILT_IN["geo"])
        self.file.write_text("agents: 3")
        self.assertEqual(agents.title_of("geo"), "Maps")

    def test_the_agents_that_it_may_ask(self):
        found = self.read("agents:\n  documents: {may_ask: [geo, wells]}\n  general: {may_ask: [geo]}\n  wells: {title: Wells, may_ask: [general]}\n")
        self.assertEqual([found.agents[name].grant.agents for name in ("general", "documents", "geo", "wells")], [("geo",), ("geo", "wells"), (), ("general",)])
        self.assertIn("ask_agent", found.agents["documents"].grant.tools(tools.TOOLS))
        self.assertNotIn("ask_agent", found.agents["geo"].grant.tools(tools.TOOLS))
        for text, expected in {
            "agents: {geo: {may_ask: [geo]}}": "can't ask itself",
            "agents: {geo: {may_ask: [atlas]}}": "geo.may_ask: there is no atlas. Choose from general, documents",
            "agents: {geo: {may_ask: general}}": "geo.may_ask must be a list",
        }.items():
            with self.subTest(text), self.assertRaisesRegex(AppError, expected):
                self.read(text)
        # An agent that is removed can't be asked any more.
        self.read("agents:\n  documents: {may_ask: [geo, wells]}\n  wells: {title: Wells}\n")
        agents.remove("wells", self.revision())
        self.assertEqual(agents.read().agents["documents"].grant.agents, ("geo",))

    def test_a_description_can_have_lines(self):
        changed = agents.change("geo", {"about": " For places.\nNot for documents. "}, self.revision())
        self.assertEqual(changed.about, "For places.\nNot for documents.")
        self.assertEqual(agents.read().agents["geo"].about, changed.about)
        with self.assertRaisesRegex(AppError, "about must be text of at most 1,000 characters"):
            agents.change("geo", {"about": "x" * 1001}, self.revision())

    def test_an_own_agent_is_added_changed_reset_and_removed(self):
        self.file.write_text("# Mine\nagents:\n  geo:\n    max_steps: 5  # few\n")
        before = self.file.read_text()
        self.assertEqual(agents.add({"title": "Looked at"}, None, write=False).id, "looked-at")
        for settings, revision, expected in (({"title": "Late"}, "old", "changed since you opened"), ({"title": " "}, self.revision(), "a name"),
                                             ({"title": "geo"}, self.revision(), "already an agent Maps"), (None, self.revision(), "Give the settings"),
                                             ({"title": "Steps", "max_steps": 0}, self.revision(), "max_steps")):
            with self.subTest(settings), self.assertRaisesRegex(AppError, expected):
                agents.add(settings, revision)
        self.assertEqual(self.file.read_text(), before)
        ids = [agents.add({"title": title, "based_on": "geo", "about": None}, self.revision()).id
               for title in ("Vulkane & Öfen", "Vulkane - Öfen", "火山", "3 wells")]
        self.assertEqual(ids, ["vulkane-ofen", "vulkane-ofen-2", "agent", "agent-3-wells"])
        # Another name keeps the ID, so that sessions still find it.
        agents.change("agent", {"title": "Volcanoes", "max_steps": 3}, self.revision())
        self.assertEqual((agents.read().agents["agent"].title, agents.read().agents["agent"].max_steps), ("Volcanoes", 3))
        reset = agents.change("agent", None, self.revision())
        self.assertEqual((reset.title, reset.based_on, reset.max_steps, reset.changed), ("Volcanoes", "geo", None, frozenset()))
        agents.set_default("agent")
        with self.assertRaisesRegex(AppError, "changed since"):
            agents.remove("agent", "old")
        for name in ids:
            agents.remove(name, self.revision())
        self.assertEqual((agents.read().default, list(agents.read().agents)), ("general", list(agents.BUILT_IN)))
        self.assertIn("max_steps: 5  # few", self.file.read_text())
        for name in ("geo", "agent", None):
            with self.assertRaisesRegex(AppError, "Only an agent of your own"):
                agents.remove(name, self.revision())

    def test_an_own_agent_answers_with_its_instructions(self):
        (self.file.parent / "models.yaml").write_text("models:\n  - { name: Gateway, url: 'https://gateway.test/v1', model: m }\n")
        box = tools.Toolbox(mock.Mock(), mock.Mock(), mock.Mock())
        with self.assertRaisesRegex(AppError, "There is no model Gone"):
            models.add_agent(box, {"title": "Wells", "model": "Gone"}, self.revision(), "Gateway", True)
        added = models.add_agent(box, {"title": "Wells", "about": "For wells", "based_on": "geo", "instructions": "Name the operator."}, self.revision(), "Gateway", True)
        self.assertEqual((added["id"], added["based_on"], added["changed"], added["problems"]), ("wells", "geo", ["instructions"], []))
        self.assertEqual((added["settings"]["title"], added["settings"]["about"], added["built_in"]["instructions"]), ("Wells", "For wells", ""))
        answerer = models.find_answerer(box, "wells", "Gateway")
        prompt = models.system_prompt(answerer.agent, answerer.allowed, box)
        self.assertIn("You are the guide for places and maps.", prompt)
        self.assertIn("Name the operator.", prompt)
        self.assertIsNone(models.agents_overview(box, "Gateway")["agents"][0]["based_on"])

    def test_the_overview_says_what_each_agent_can_do_now(self):
        (self.file.parent / "models.yaml").write_text("models:\n  - { name: Gateway, url: 'https://gateway.test/v1', model: m }\n")
        box = tools.Toolbox(mock.Mock(), mock.Mock(), mock.Mock())
        box.analysis = mock.Mock()
        box.tasks = mock.Mock()
        found = models.agents_overview(box, "Gateway")
        general, documents, *_ = found["agents"]
        self.assertEqual((found["default"], general["now"]["model"], general["problems"]), ("general", "Gateway", []))
        self.assertEqual([tool["name"] for tool in general["tools"] if tool["reason"]], ["locate_map", "read_chart", "check_molecule", "save_materials"])
        reasons = {tool["name"]: tool["reason"] for tool in documents["tools"]}
        self.assertIsNone(reasons["read_document"])
        self.assertIn("agent", reasons["show_markers"])
        self.assertEqual({tool["name"] for tool in documents["tools"] if tool["granted"]}, set(agents.BUILT_IN["documents"].grant.tools(tools.TOOLS)) - {"ask_agent"})
        # The card shows each tool in a group, and each choice with the tools that it is for.
        self.assertEqual({name for group in found["groups"] for name in group["tools"]}, set(tools.TOOLS) - {"ask_agent"})
        self.assertTrue(all(each["tools"] for each in found["grants"] + found["operations"]))
        [query] = [tool for tool in documents["tools"] if tool["name"] == "query_tables"]
        self.assertEqual(query["withheld"], ["replaces", "save_as"])
        # Without a chat model the settings are still there.
        self.assertIn("Choose a chat model", models.agents_overview(box, None)["agents"][0]["problems"][0])
        with self.assertRaisesRegex(AppError, "There is no model Gone"):
            models.change_agent(box, "geo", {"model": "Gone"}, found["revision"], "Gateway", True)
        changed = models.change_agent(box, "geo", {"model": "Gateway", "max_steps": 3}, None, None, False)
        self.assertEqual((changed["now"], changed["built_in"]["model"]), ({"model": "Gateway", "thinking": None, "max_steps": 3, "max_tokens": None}, "chat"))
        self.assertFalse(self.file.exists())


if __name__ == "__main__":
    unittest.main()
