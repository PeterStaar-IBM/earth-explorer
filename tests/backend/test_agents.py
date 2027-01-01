"""The three agents, and what agents.yaml can change of them."""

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
        self.assertEqual((found.default, list(found.agents)), ("general", ["general", "documents", "geo"]))
        self.assertEqual(found.find(None).id, "general")
        self.assertEqual(found.agents["general"].grant.tools(tools.TOOLS), tuple(tools.TOOLS))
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
            "agents: {geo: {prompt: x}}": "agents.geo.prompt is not a setting. Use instructions",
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
        with self.assertRaisesRegex(AppError, "There is no agent Maps"):
            agents.Agents().find("Maps")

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

    def test_the_overview_says_what_each_agent_can_do_now(self):
        (self.file.parent / "models.yaml").write_text("models:\n  - { name: Gateway, url: 'https://gateway.test/v1', model: m }\n")
        box = tools.Toolbox(mock.Mock(), mock.Mock(), mock.Mock())
        box.analysis = mock.Mock()
        box.tasks = mock.Mock()
        found = models.agents_overview(box, "Gateway")
        general, documents, _ = found["agents"]
        self.assertEqual((found["default"], general["now"]["model"], general["problems"]), ("general", "Gateway", []))
        self.assertTrue(all(tool["reason"] is None for tool in general["tools"]))
        reasons = {tool["name"]: tool["reason"] for tool in documents["tools"]}
        self.assertIsNone(reasons["read_document"])
        self.assertIn("agent", reasons["show_markers"])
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
