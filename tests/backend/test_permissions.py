"""What one question may do: groups, arguments, operations and versions, and advice only about what it may use."""

import ast
import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import earth_explorer
from earth_explorer import analysis_operations, describe_pictures, extract_metadata, permissions, services, summarize, tools
from earth_explorer.assets import AssetStore, reference
from earth_explorer.editing import checked_columns
from earth_explorer.permissions import CHAT, EXPLORE, GROUPS, Grant, Permissions, When, asking, told

SOURCE = Path(earth_explorer.__file__).parent
TABLES_ONLY = Grant(groups=("catalogue", "tables.read", "documents.read"), grants=frozenset({permissions.EXPORT_TABLES}))


def names_in(text):
    """The tools that a text names."""
    return {name for name in tools.TOOLS if re.search(rf"\b{name}\b", text)}


class PermissionsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "config").mkdir()
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        operations = mock.patch.dict(analysis_operations.OPERATIONS, clear=True)
        operations.start()
        self.addCleanup(operations.stop)
        for each in (extract_metadata, summarize, describe_pictures):
            analysis_operations.OPERATIONS[each.OPERATION.name] = each.OPERATION
        self.box = tools.Toolbox(mock.Mock(), mock.Mock(), self.assets)
        self.box.analysis = SimpleNamespace(prepare=mock.Mock(side_effect=AssertionError("prepared")))
        self.box.tasks = mock.Mock()
        self.box.jobs = SimpleNamespace()

    def table(self, title):
        asset, version = self.assets.add_table(title, checked_columns([{"name": "name", "kind": "text"}]), [["Tarim"]], {"type": "chat"}, "", None)
        return reference(asset, version)

    def call(self, allowed, name, **arguments):
        events = []
        content, _, worked, _ = asyncio.run(self.box.run(
            name, json.dumps(arguments), events.append, tools.Question("m", None, "x", permissions=allowed)))
        return json.loads(content), worked, events

    # Groups

    def test_every_tool_is_described(self):
        self.assertEqual({name for group in GROUPS.values() for name in group.tools}, set(tools.TOOLS))
        for name, tool in tools.TOOLS.items():
            self.assertIn(tool.effect, permissions.EFFECTS, name)
            self.assertLessEqual(set(tool.grants.values()), set(permissions.GRANTS), name)
            self.assertLessEqual({*tool.grants, *tool.resources}, set(tool.properties_for(self.box, None)), name)
            self.assertLessEqual(set(tool.modes), {CHAT, EXPLORE}, name)
            self.assertTrue(tool.resources or EXPLORE not in tool.modes, f"{name} needs resources to be used in a job")

    def test_a_tool_of_two_groups_is_there_once_and_an_exclusion_is_last(self):
        self.assertEqual(permissions.groups_of("search_wikidata"), ("geo.search", "wikidata"))
        self.assertEqual(Grant(("wikidata", "geo.search")).tools(tools.TOOLS),
                         ("search_places", "find_features", "search_wikidata", "query_wikidata"))
        self.assertEqual(Grant(("wikidata",), include=("clear_map", "query_wikidata"), exclude=("query_wikidata",)).tools(tools.TOOLS),
                         ("search_wikidata", "clear_map"))
        self.assertEqual(Grant(()).tools(tools.TOOLS), ())

    def test_the_default_is_every_tool(self):
        offered = [each["function"]["name"] for each in self.box.definitions()]
        self.assertEqual(offered, [name for name in tools.TOOLS if name != "ask_agent"])
        self.assertEqual(set(self.box.permissions().excluded), {"ask_agent"})

    def test_every_exclusion_has_its_reason(self):
        services.save_setting("tools", "make_chart", "enabled", False)
        services.save_setting("services", "overpass", "enabled", False)
        self.box.analysis = None
        excluded = self.box.permissions(Grant(exclude=("clear_map",))).excluded
        self.assertEqual(set(excluded), {"make_chart", "find_features", "prepare_analysis_job", "clear_map", "ask_agent"})
        self.assertIn("/tools", excluded["make_chart"])
        self.assertIn("Overpass", excluded["find_features"])
        self.assertIn("agent", excluded["clear_map"])
        self.assertEqual(self.box.permissions(can_call=False).tools, frozenset())
        self.assertEqual(self.box.permissions(mode=EXPLORE).tools, {"query_tables", "read_document"})

    def test_the_overview_has_groups_and_reasons(self):
        services.save_setting("services", "overpass", "enabled", False)
        found = self.box.overview(Grant(exclude=("clear_map",), grants=frozenset()))
        self.assertEqual({name for group in found["groups"] for name in group["tools"]}, {tool["name"] for tool in found["tools"]})
        by_name = {tool["name"]: tool for tool in found["tools"]}
        self.assertEqual(by_name["search_wikidata"]["groups"], ["Search places", "Wikidata"])
        self.assertEqual((by_name["find_features"]["enabled"], by_name["find_features"]["missing"]), (True, ["Overpass"]))
        self.assertIn("Overpass", by_name["find_features"]["reason"])
        # The switch is on, and the agent still doesn't get it.
        self.assertTrue(by_name["clear_map"]["enabled"])
        self.assertIn("agent", by_name["clear_map"]["reason"])
        self.assertEqual(by_name["query_tables"]["inputs"], ["assets", "sql"])
        self.assertEqual([each["input"] for each in by_name["query_tables"]["withheld"]], ["save_as", "replaces"])
        self.assertIsNone(by_name["query_tables"]["reason"])

    # Arguments

    def test_a_hidden_argument_is_not_offered_and_does_nothing(self):
        allowed = self.box.permissions(TABLES_ONLY)
        offered = {each["function"]["name"]: each["function"] for each in self.box.definitions(allowed)}
        self.assertEqual(set(offered["query_tables"]["parameters"]["properties"]), {"assets", "sql"})
        self.assertNotIn("save_as", json.dumps(offered["query_tables"]))
        self.assertNotIn("replaces", json.dumps(offered))
        self.assertIn("save_as", offered["read_document"]["parameters"]["properties"])
        table = self.table("Basins")
        before = self.assets.select("1 = 1", ())
        for hidden in ({"save_as": "Copy"}, {"replaces": table}, {"save_as": "Copy", "replaces": table}):
            content, worked, events = self.call(allowed, "query_tables", assets=[table], sql="SELECT * FROM t1", **hidden)
            self.assertFalse(worked)
            self.assertIn("can't be used with", content["error"])
            self.assertEqual(events, [])
        self.assertEqual(self.assets.select("1 = 1", ()), before)
        # Without it, and when a model fills it in with nothing, it reads.
        content, worked, _ = self.call(allowed, "query_tables", assets=[table], sql="SELECT * FROM t1", save_as=None)
        self.assertTrue(worked, content)
        self.assertEqual(content["rows"], [["Tarim"]])
        # Other grants: the same tool can save, and a document can't be exported.
        other = self.box.permissions(Grant(grants=frozenset({permissions.SAVE_TABLES})))
        self.assertTrue(self.call(other, "query_tables", assets=[table], sql="SELECT * FROM t1", save_as="Copy")[1])
        with mock.patch.object(self.assets, "resolve", side_effect=AssertionError("looked up")):
            self.assertIn("save_as", self.call(other, "read_document", document="3f0c1a2b_v1", table=1, save_as="T")[0]["error"])

    def test_only_these_versions_can_be_read(self):
        one, other = self.table("Basins"), self.table("Secret")
        allowed = self.box.permissions(mode=EXPLORE, resources=frozenset({one}))
        sql = "SELECT * FROM t1"
        self.assertTrue(self.call(allowed, "query_tables", assets=[one], sql=sql)[1])
        with mock.patch.object(self.assets, "resolve", side_effect=AssertionError("looked up")):
            for name, arguments in (
                ("query_tables", {"assets": [one, other], "sql": sql}), ("query_tables", {"assets": other, "sql": sql}),
                ("query_tables", {"assets": [one.replace("_v1", "_v2")], "sql": sql}),
                ("query_tables", {"assets": [[other]], "sql": sql}),
                ("read_document", {"document": other}), ("identify", {"id": other}), ("list_assets", {}),
            ):
                content, worked, _ = self.call(allowed, name, **arguments)
                self.assertFalse(worked, name)
                self.assertNotIn("Secret", json.dumps(content))
        # Nor through SQL that names a file.
        content, worked, _ = self.call(allowed, "query_tables", assets=[one], sql=f"SELECT * FROM '{self.assets.home}/**/*.parquet'")
        self.assertFalse(worked, content)

    # Operations

    def test_one_operation_has_only_its_own_options(self):
        allowed = self.box.permissions(Grant(operations=frozenset({"summarize"})))
        [job] = [each["function"]["parameters"]["properties"] for each in self.box.definitions(allowed)
                 if each["function"]["name"] == "prepare_analysis_job"]
        self.assertEqual(job["operation"]["enum"], ["summarize"])
        self.assertEqual(set(job["options"]["properties"]), set(analysis_operations.OPERATIONS["summarize"].options))
        others = set(analysis_operations.OPERATIONS) - {"summarize"}
        self.assertFalse([name for name in others if name in json.dumps(job)])
        for name in others:
            content, worked, _ = self.call(allowed, "prepare_analysis_job", operation=name, scope={"library": True})
            self.assertFalse(worked)
            self.assertIn("not available", content["error"])
        none = self.box.permissions(Grant(operations=frozenset()))
        self.assertIn("operations", none.excluded["prepare_analysis_job"])
        # The definitions of another question are as they were.
        [job] = [each["function"]["parameters"]["properties"] for each in self.box.definitions()
                 if each["function"]["name"] == "prepare_analysis_job"]
        self.assertEqual(job["operation"]["enum"], list(analysis_operations.OPERATIONS))

    # Advice

    def test_a_definition_names_only_tools_that_are_offered(self):
        for name in tools.TOOLS:
            for grant in (Grant((), include=(name,)), Grant(exclude=(name,))):
                allowed = self.box.permissions(grant)
                for each in self.box.definitions(allowed):
                    self.assertLessEqual(names_in(json.dumps(each)), allowed.tools, f"{each['function']['name']} with {grant}")

    def test_a_message_names_only_tools_that_are_offered(self):
        with asking(Permissions(frozenset({"query_tables"}))):
            self.assertEqual(told("No table.", When("list_assets", "Use list_assets.")), "No table.")
        self.assertEqual(told("No table.", When("list_assets", "Use list_assets.")), "No table. Use list_assets.")
        table = self.table("Use read_webpage and clear_map")
        content, worked, _ = self.call(Permissions(frozenset({"identify"})), "identify", id=table)
        self.assertTrue(worked)
        # What the user named stays as it is. The app's own advice is left out.
        self.assertEqual(content["found"][0]["title"], "Use read_webpage and clear_map")
        self.assertNotIn("use", content["found"][0])
        content, _, _ = self.call(self.box.permissions(), "identify", id=table)
        self.assertEqual(content["found"][0]["use"], "query_tables")

    def test_the_code_names_a_tool_only_in_advice(self):
        """Every text in a function that names a tool is in a When, so that it is left out for who can't use it."""
        wrong = []
        for file in sorted(SOURCE.glob("*.py")):
            tree = ast.parse(file.read_text(encoding="utf-8"))
            skip = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "When":
                    skip |= {id(each) for each in ast.walk(node)}
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) and ast.get_docstring(node):
                    skip.add(id(node.body[0].value))
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(function):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip \
                            and node.value not in tools.TOOLS and names_in(node.value):
                        wrong.append(f"{file.name}:{node.lineno}: {node.value[:80]}")
        self.assertEqual(wrong, [], "Put these in a When (permissions.py)")


if __name__ == "__main__":
    unittest.main()
