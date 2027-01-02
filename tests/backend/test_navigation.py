"""Where show_view can go (navigation.py): what it checks, who may go where, and what the app gets."""

import unittest
from unittest import mock

import test_screen_context
from test_screen_context import ready

from earth_explorer import agents, navigation, screen_context, tools
from earth_explorer.assets import reference
from earth_explorer.editing import checked_columns
from earth_explorer.permissions import Grant, Permissions
from earth_explorer.settings import AppError


def allowing(*names):
    return Permissions(tools=frozenset({"show_view", *names}))


class NavigationTest(unittest.TestCase):
    document = test_screen_context.ScreenContextTest.document

    def setUp(self):
        test_screen_context.ScreenContextTest.setUp(self)
        self.box.jobs.find = lambda wanted: 7 if str(wanted) in ("7", "#7", "c0ffee00") else 99

    def go(self, allowed=None, **arguments):
        return navigation.destination(self.box, arguments, allowed)

    def table(self):
        asset, version = self.assets.add_table("Wells", checked_columns([{"name": "name", "kind": "text"}]), [["A"]], {"type": "chat"}, "", None)
        return reference(asset, version)

    def test_every_destination_is_one_that_the_screen_can_report(self):
        """What is opened for the chat can be told to the chat with the next question."""
        asset, version = self.document("atlas", tables=2)
        document, table = reference(asset, version), self.table()
        self.pictures[self.assets.document_path(asset, version)] = [{"picture": 3}]
        collection = self.collections.create("Basins", "", [])["id"]
        for arguments, name in (
            ({"view": "collections"}, "Collections"), ({"view": "collections", "collection_id": collection}, "Collection “Basins”"),
            ({"view": "jobs"}, "Jobs"), ({"view": "jobs", "state": "running"}, "Jobs: running"), ({"view": "jobs", "job": 7}, "Job #7"),
            ({"view": "library"}, "Library"), ({"view": "library", "document": document}, "“Atlas”"),
            ({"view": "library", "document": document, "picture": 3}, "Picture 3 of “Atlas”"),
            ({"view": "library", "document": document, "table": 2}, "Table 2 of “Atlas”"),
            ({"view": "assets"}, "Assets"), ({"view": "assets", "asset": table}, "Table “Wells”"), ({"view": "globe"}, "Globe"),
        ):
            with self.subTest(name):
                where, said = self.go(**arguments)
                self.assertEqual((where, said), (arguments, name))
                fields = {key: value for key, value in where.items() if key not in ("view", "picture", "table")}
                if part := [kind for kind in ("picture", "table") if kind in where]:
                    fields["part"] = {"kind": part[0], "number": where[part[0]]}
                mode = {"collection_id": "detail", "job": "detail", "document": "document", "asset": "table"}.get(
                    next((key for key in fields if key != "state"), ""), "map" if where["view"] == "globe" else "list")
                self.assertEqual(screen_context.resolve(self.box, ready(where["view"], mode, **fields)).outcome, "resolved")
        # A job can be named in the ways that the user names it.
        self.assertEqual(self.go(view="jobs", job="c0ffee00")[0], {"view": "jobs", "job": 7})
        # What is not there or empty is no argument.
        self.assertEqual(self.go(view="jobs", state="", job=None)[0], {"view": "jobs"})

    def test_anything_else_is_refused(self):
        asset, version = self.document("atlas", tables=1)
        document, table = reference(asset, version), self.table()
        for arguments, problem in (
            ({}, "view must be"), ({"view": "diagnostics"}, "view must be"), ({"view": ["jobs"]}, "view must be"),
            ({"view": "jobs", "url": "https://example.org"}, "url is not for the view jobs"),
            ({"view": "jobs", "command": "/jobs start 7"}, "command is not for"), ({"view": "globe", "job": 7}, "nothing else"),
            ({"view": "jobs", "state": "going"}, "state must be"), ({"view": "jobs", "state": ["running"]}, "state must be"),
            ({"view": "jobs", "job": 8}, "no job"), ({"view": "jobs", "job": 7, "state": "running"}, "not both"),
            ({"view": "collections", "collection_id": "Basins"}, "full UUID"),
            ({"view": "library", "document": asset["id"]}, "with its version"), ({"view": "library", "document": table}, "no such document"),
            ({"view": "library", "document": f"{document[:-1]}9"}, "no such document"), ({"view": "assets", "asset": document}, "no such table"),
            ({"view": "library", "picture": 1}, "Give document"), ({"view": "library", "document": document, "picture": 1}, "no picture 1"),
            ({"view": "library", "document": document, "table": 2}, "no table 2"), ({"view": "library", "document": document, "table": True}, "no table"),
            ({"view": "library", "document": document, "table": 1, "picture": 1}, "at most one"),
        ):
            with self.subTest(arguments), self.assertRaisesRegex(AppError, problem):
                self.go(**arguments)

    def test_an_agent_goes_only_where_it_works(self):
        box = tools.Toolbox(mock.Mock(), mock.Mock(), self.assets)
        views = {}
        for name, agent in agents.BUILT_IN.items():
            allowed = box.permissions(agent.grant)
            if name in agents.SPECIALISTS:
                # They work on a picture, and open nothing.
                self.assertNotIn("show_view", allowed.tools)
                continue
            [about] = [each["function"]["parameters"] for each in box.definitions(allowed) if each["function"]["name"] == "show_view"]
            views[name] = about["properties"]["view"]["enum"]
            arguments = {argument for view in views[name] for argument in navigation.VIEWS[view][1]}
            self.assertEqual(set(about["properties"]), {"view", *arguments})
        self.assertEqual(views, {
            "general": ["collections", "jobs", "library", "assets", "globe"], "documents": ["collections", "jobs", "library", "assets"],
            "geo": ["jobs", "assets", "globe"]})
        with self.assertRaisesRegex(AppError, "one of jobs"):
            self.go(allowing("list_jobs"), view="library")
        self.assertEqual(navigation.views_for(allowing()), ["globe"])
        self.assertNotIn("show_view", box.permissions(Grant(), mode="explore").tools)


if __name__ == "__main__":
    unittest.main()
