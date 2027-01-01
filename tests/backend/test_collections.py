"""Collections of documents and tables, with a description document each (collection_store.py)."""

import asyncio
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from earth_explorer import tools
from earth_explorer.assets import AssetStore, reference
from earth_explorer.collection_store import CollectionStore
from earth_explorer.editing import checked_columns
from earth_explorer.permissions import Permissions, asking
from earth_explorer.settings import AppError


class CollectionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        self.collections = CollectionStore(self.assets)

    def document(self, name):
        def write(target):
            target.write_bytes(name.encode())
            return {"title": name.title(), "texts": 1, "tables": 0, "format": "html", "original_sha256": "ab" * 32,
                    "original_bytes": 1}
        return self.assets.add_document({"type": "web", "key": f"web:https://example.org/{name}",
                                         "url": f"https://example.org/{name}"}, "", write)

    def table(self, title):
        columns = checked_columns([{"name": "basin", "kind": "text"}])
        return self.assets.add_table(title, columns, [["Tarim"]], {"type": "app"}, "CC0")

    def older_name(self, collection, name):
        """A name that the app refuses now (§11 R2), as older data can have it."""
        self.assets.catalogue.write(lambda db: db.execute(
            "UPDATE collections SET name = ?, name_key = ? WHERE collection_id = ?", (name, name.casefold(), collection["id"])))

    def description_text(self, collection):
        found = self.assets.by_reference(collection["description_document"], "unstructured")
        path = self.assets.document_path(found["asset"], found["version"])
        with zipfile.ZipFile(path) as archive:
            return archive.read("document.xml").decode()

    def test_a_collection_and_its_description(self):
        made = self.collections.create("Tarim Basin", "Papers on the basin.", "basins, Xinjiang, basins")
        self.assertEqual((made["name"], made["description"], made["topics"]),
                         ("Tarim Basin", "Papers on the basin.", ["basins", "Xinjiang"]))
        self.assertEqual((made["documents"], made["tables"], made["description_version"]), (0, 0, 1))
        text = self.description_text(made)
        for part in ("Tarim Basin", "Papers on the basin.", "Xinjiang"):
            self.assertIn(part, text)
        # The description shows only with its collection: not in the library, and not as a member.
        self.assertEqual(self.assets.list_page("unstructured")["assets"], [])
        self.assertEqual(self.assets.list_page("unstructured")["total"], 0)
        with self.assertRaisesRegex(AppError, "description of a collection"):
            self.collections.add("tarim basin", [made["description_document"]])
        with self.assertRaisesRegex(AppError, "already a collection called"):
            self.collections.create("TARIM  basin")
        for wrong in ("", "x" * 101):
            with self.assertRaises(AppError):
                self.collections.create(wrong)

    def test_members(self):
        made = self.collections.create("Tarim Basin")
        page, version = self.document("tarim")
        table, table_version = self.table("Basins")
        other, _ = self.document("junggar")
        self.collections.add("tarim basin", [page["id"][:8], reference(table, table_version)], path="2019/tarim.html")
        self.collections.add(made["id"][:8], [other["id"]])
        shown = self.collections.read("Tarim Basin")
        self.assertEqual((shown["documents"], shown["tables"]), (2, 1))
        members = self.collections.members_page("Tarim Basin")["members"]
        self.assertEqual(sorted(member["asset"]["title"] for member in members), ["Basins", "Junggar", "Tarim"])
        self.assertEqual({member["asset"]["title"]: member["path"] for member in members}["Tarim"], "2019/tarim.html")
        documents = self.collections.members_page("Tarim Basin", kind="unstructured")["members"]
        self.assertEqual(len(documents), 2)
        # The cards of the library and the assets show the collections, and the lists can be filtered by one.
        self.assertEqual(self.assets.read(page["id"])["collections"],
                         [{"id": made["id"], "name": "Tarim Basin", "path": "2019/tarim.html"}])
        self.assertEqual(len(self.assets.list_page("unstructured", collection=made["id"])["assets"]), 2)
        self.assertEqual(self.assets.list_page("structured", collection=made["id"])["total"], 1)
        # The filter of the list: a title, an address, or the name of a collection; % and _ are plain text.
        listed = lambda query: sorted(asset["title"] for asset in self.assets.list_page("unstructured", query=query)["assets"])
        self.assertEqual(listed("JUNG"), ["Junggar"])
        self.assertEqual(listed("example.org/tarim"), ["Tarim"])
        self.assertEqual(listed("tarim basin"), ["Junggar", "Tarim"])
        self.assertEqual(listed("%"), [])
        self.assertEqual(listed("  "), ["Junggar", "Tarim"])
        self.assertEqual(self.assets.list_page("unstructured", query="example.org")["total"], 2)
        self.assertEqual(self.assets.list_page("unstructured", collection=made["id"], query="jung")["total"], 1)
        first = self.assets.list_page("unstructured", limit=1, query="a")
        with self.assertRaises(AppError):
            self.assets.list_page("unstructured", cursor=first["next_cursor"], limit=1, query="r")
        self.assertEqual(len(self.assets.list_page("unstructured", cursor=first["next_cursor"], limit=1, query="a")["assets"]), 1)
        # An item can be in several collections.
        self.collections.create("Basins")
        self.collections.add("Basins", [page["id"]])
        self.assertEqual([found["name"] for found in self.assets.read(page["id"])["collections"]], ["Basins", "Tarim Basin"])
        # Removing takes it out of one collection only, and deletes nothing.
        self.collections.remove("Tarim Basin", [page["id"]])
        self.assertEqual([found["name"] for found in self.assets.read(page["id"])["collections"]], ["Basins"])
        # A member in the trash stays, shown as in the trash.
        self.assets.move_to_trash(other["id"], 1)
        members = self.collections.members_page("Tarim Basin")["members"]
        self.assertEqual({member["asset"]["id"]: member["asset"].get("state") for member in members}[other["id"]], "trash")
        self.assertEqual(self.collections.read("Tarim Basin")["in_trash"], 1)
        for wrong in (["nothing1"], [], "x" * 600):
            with self.assertRaises(AppError):
                self.collections.add("Tarim Basin", wrong)
        with self.assertRaisesRegex(AppError, "no collection called “Nowhere”"):
            self.collections.add("Nowhere", [page["id"]])
        self.assertEqual(self.collections.add("Made by a job", [page["id"]], job=None, create=True)["documents"], 1)

    def test_each_change_is_a_new_version_of_the_description(self):
        made = self.collections.create("Tarim", "First.", ["basins"])
        described = self.collections.describe("tarim", "Second.", ["basins", "oil"])
        self.assertEqual((described["description_version"], described["topics"]), (2, ["basins", "oil"]))
        same = self.collections.describe("tarim", "Second.")
        self.assertEqual(same["description_version"], 2)
        renamed = self.collections.rename("tarim", "Tarim Basin")
        self.assertEqual((renamed["name"], renamed["description"], renamed["description_version"]),
                         ("Tarim Basin", "Second.", 3))
        self.assertIn("Tarim Basin", self.description_text(renamed))
        found = self.assets.by_reference(renamed["description_document"], "unstructured")
        self.assertEqual((found["asset"]["title"], len(found["asset"]["versions"])), ("Tarim Basin", 3))
        self.collections.create("Junggar")
        with self.assertRaisesRegex(AppError, "already a collection called"):
            self.collections.rename("Junggar", "tarim basin")
        self.assertEqual(self.collections.read(made["id"][:8])["name"], "Tarim Basin")

    def test_delete_and_restore(self):
        made = self.collections.create("Tarim", "First.")
        self.collections.describe("Tarim", "Second.")
        page, _ = self.document("tarim")
        self.collections.add("Tarim", [page["id"]])
        deleted = self.collections.delete("Tarim")
        self.assertEqual(deleted["documents"], 1)
        with self.assertRaisesRegex(AppError, "no collection called"):
            self.collections.read("Tarim")
        self.assertEqual(self.assets.read(page["id"])["collections"], [])
        self.assertEqual(len(self.assets.list_page("unstructured")["assets"]), 1)
        # Another collection takes the name; restoring the old one gives it "(restored)".
        self.collections.create("Tarim")
        for move in self.assets.in_trash():
            if move["asset_id"] == deleted["description_document"][:8] or move["asset_id"].startswith(
                    deleted["description_document"][:8]):
                self.assets.restore(move["move_id"])
        restored = self.collections.read(made["id"][:8])
        self.assertEqual((restored["name"], restored["documents"]), ("Tarim (restored)", 1))

    def test_pages_and_topics(self):
        for index in range(5):
            self.collections.create(f"Basin {index}", topics=["basins"] if index % 2 else ["rivers"])
        first = self.collections.list_page(limit=2)
        self.assertEqual([found["name"] for found in first["collections"]], ["Basin 0", "Basin 1"])
        rest = self.collections.list_page(first["next_cursor"], limit=10)
        self.assertEqual([found["name"] for found in rest["collections"]], ["Basin 2", "Basin 3", "Basin 4"])
        self.assertEqual([found["name"] for found in self.collections.list_page(topic="BASINS")["collections"]],
                         ["Basin 1", "Basin 3"])
        self.assertEqual(first["total"], 5)


    def test_what_a_model_can_read_and_propose(self):
        box = SimpleNamespace(assets=self.assets, collections=self.collections)
        ask = lambda tool, arguments: asyncio.run(tool(box, arguments, lambda _: None))  # noqa: E731
        self.collections.create("Tarim Basin", "Papers.", ["basins"])
        for index in range(45):
            page, _ = self.document(f"page{index}")
            if index < 3:
                self.collections.add("Tarim Basin", [page["id"]])
        content, summary = ask(tools.list_collections, {})
        tarim = self.collections.read("Tarim Basin")
        self.assertEqual(content["collections"], [{"collection_id": tarim["id"], "name": "Tarim Basin",
                                                   "description": "Papers.", "topics": ["basins"],
                                                   "documents": 3, "tables": 0}])
        self.assertEqual(summary, "1 collection")
        # list_assets goes past 40 with a cursor (Astra S4), and can show one collection.
        first, summary = ask(tools.list_assets, {})
        self.assertEqual((len(first["documents"]), summary), (40, "0 tables and 40 documents"))
        cursor = first["note"].split("cursor ")[1].rstrip(".")
        rest, _ = ask(tools.list_assets, {"kind": "documents", "cursor": cursor})
        self.assertEqual(len(rest["documents"]), 5)
        self.assertNotIn("tables", rest)
        members, summary = ask(tools.list_assets, {"collection": "tarim basin"})
        self.assertEqual((len(members["documents"]), summary), (3, "0 tables and 3 documents in “Tarim Basin”"))
        self.assertEqual(members["documents"][0]["collections"], ["Tarim Basin"])
        for wrong in ({"cursor": cursor}, {"kind": "maps"}, {"collection": "Nowhere"}):
            with self.assertRaises(tools.ToolError):
                ask(tools.list_assets, wrong)
        # The draft is only a proposal: nothing is written.
        content, _ = ask(tools.propose_collection_description,
                         {"collection": "Tarim Basin", "description": "Three pages on the basin.", "topics": ["oil"]})
        self.assertEqual(content["proposal"]["description"], "Three pages on the basin.")
        self.assertEqual(self.collections.read("Tarim Basin")["description_version"], 1)
        for wrong in ({"collection": "Tarim Basin", "description": ""}, {"collection": "x", "description": "y"}):
            with self.assertRaises(tools.ToolError):
                ask(tools.propose_collection_description, wrong)

    def test_the_model_identifies_an_id_and_proposes_members(self):
        box = SimpleNamespace(assets=self.assets, collections=self.collections, jobs=None)
        ask = lambda tool, arguments: asyncio.run(tool(box, arguments, lambda _: None))  # noqa: E731
        tarim = self.collections.create("Tarim Basin", "Papers.", ["basins"])
        page, version = self.document("page")
        table = self.table("Basins")[0]
        # A collection, a document and a table, by their whole UUID, its start, or a reference.
        for wanted, kind in ((tarim["id"], "collection"), (tarim["id"][:8], "collection"), (page["id"], "document"),
                             (reference(page, version), "document"), (table["id"].upper(), "table")):
            content, summary = ask(tools.identify, {"id": wanted})
            self.assertEqual(([item["kind"] for item in content["found"]], summary), ([kind], kind), wanted)
        self.assertEqual(content["found"][0]["asset_id"], reference(table, table["versions"][-1]))
        # The tool that it names exists, and is one that the model has.
        self.assertEqual(content["found"][0]["use"], "query_tables")
        self.assertIn("query_tables", tools.TOOLS)
        with asking(Permissions(frozenset({"identify"}))):
            content, _ = asyncio.run(tools.identify(box, {"id": table["id"]}, None))
        self.assertEqual((content["found"][0]["title"], "use" in content["found"][0]), ("Basins", False))
        self.collections.create("Oil & Gas", "", [])
        self.assertEqual(self.collections.read("oil &amp; gas")["name"], "Oil & Gas")
        nothing, summary = ask(tools.identify, {"id": "00000000-0000-4000-8000-000000000000"})
        self.assertEqual((nothing["found"], summary), ([], "Nothing has this ID"))
        for wrong in ({}, {"id": "Tarim"}):
            with self.assertRaises(tools.ToolError):
                ask(tools.identify, wrong)
        # A proposal changes nothing: the user clicks Add, in the chat.
        content, summary = ask(tools.propose_collection_change, {"collection": tarim["id"], "ids": [page["id"], table["id"][:8]]})
        self.assertEqual(content["proposal"]["action"], "add")
        self.assertEqual([member["title"] for member in content["proposal"]["members"]], ["Page", "Basins"])
        self.assertEqual(summary, "Add 1 document and 1 table to “Tarim Basin”")
        self.assertEqual(self.collections.read("Tarim Basin")["documents"], 0)
        new, _ = ask(tools.propose_collection_change, {"collection": "Field papers", "ids": [page["id"]], "create": True})
        self.assertEqual((new["proposal"]["create"], new["proposal"]["collection"]), (True, None))
        self.assertEqual(content["proposal"]["collection"], tarim["id"])
        for wrong in ({"collection": "Field papers", "ids": [page["id"]]}, {"collection": "Tarim Basin", "ids": []},
                      {"collection": "Tarim Basin", "ids": ["ffffffff"]}, {"collection": "Tarim Basin", "action": "move"}):
            with self.assertRaises(tools.ToolError):
                ask(tools.propose_collection_change, wrong)


    def test_a_whole_id_is_always_an_id(self):
        # Review §9.1 and §10.2: B is named after A's UUID, C after A's short ID. The app and the tools reach A by its
        # whole ID, the members are A's, and deleting by that ID moves A, never B, to the trash.
        box = SimpleNamespace(assets=self.assets, collections=self.collections, jobs=None)
        ask = lambda tool, arguments: asyncio.run(tool(box, arguments, lambda _: None))  # noqa: E731
        a = self.collections.create("Alpha")
        b = self.collections.create("Bravo")
        c = self.collections.create("Charlie")
        self.older_name(b, a["id"])
        self.older_name(c, a["id"][:8])
        mine, _ = self.document("mine")
        theirs, _ = self.document("theirs")
        self.collections.add(a["id"], [mine["id"]])
        self.collections.add(b["id"], [theirs["id"]])
        self.assertEqual(self.collections.read(a["id"])["name"], "Alpha")
        self.assertEqual(self.collections.read(a["id"].upper())["name"], "Alpha")
        self.assertEqual(self.collections.members_page(a["id"])["collection"]["id"], a["id"])
        # A short ID is what a person types: names still come first, as before.
        self.assertEqual(self.collections.read(a["id"][:8])["id"], c["id"])
        # The tools: collection_id is found exactly; collection with the whole UUID too.
        for arguments in ({"collection_id": a["id"]}, {"collection": a["id"]}):
            content, summary = ask(tools.list_assets, arguments)
            self.assertEqual([item["title"] for item in content["documents"]], ["Mine"], arguments)
            self.assertEqual(content["collection"]["collection_id"], a["id"])
        content, _ = ask(tools.propose_collection_description, {"collection_id": a["id"], "description": "Mine."})
        self.assertEqual((content["proposal"]["collection"], content["proposal"]["name"]), (a["id"], "Alpha"))
        content, _ = ask(tools.propose_collection_change, {"collection_id": a["id"], "ids": [theirs["id"]]})
        self.assertEqual((content["proposal"]["collection"], content["proposal"]["name"]), (a["id"], "Alpha"))
        content, _ = ask(tools.identify, {"id": a["id"]})
        self.assertEqual([item.get("name") for item in content["found"]], ["Alpha"])
        for tool, wrong in ((tools.list_assets, {"collection_id": a["id"], "collection": "Alpha"}),
                            (tools.list_assets, {"collection_id": a["id"][:8]}),
                            (tools.list_assets, {"collection_id": 7}),
                            (tools.propose_collection_description, {"description": "x"}),
                            (tools.propose_collection_change, {"ids": [mine["id"]]}),
                            (tools.propose_collection_change, {"collection_id": a["id"], "ids": [mine["id"]], "create": True})):
            with self.subTest(tool=tool.__name__, arguments=wrong), self.assertRaises(tools.ToolError):
                ask(tool, wrong)
        # Deleted: by its whole ID, A goes, B stays; the ID then fails and never finds B by its name.
        self.collections.delete(a["id"])
        self.assertEqual(self.collections.read(b["id"])["state"], "live")
        self.assertIsNone(self.collections.live(a["id"]))
        with self.assertRaisesRegex(AppError, "no collection with this ID"):
            self.collections.read(a["id"])
        for arguments in ({"collection_id": a["id"]}, {"collection": a["id"]}):
            with self.assertRaises(tools.ToolError):
                ask(tools.list_assets, arguments)
        with self.assertRaises(tools.ToolError):
            ask(tools.propose_collection_change, {"collection_id": a["id"], "ids": [mine["id"]]})


    def test_a_change_answers_with_the_collection_it_changed(self):
        # Codex's review R1: C is named after A's short ID. Every change of A, by its whole ID, answers with A.
        a = self.collections.create("Alpha")
        c = self.collections.create("Charlie")
        self.older_name(c, a["id"][:8])
        page, _ = self.document("page")
        changed = [
            self.collections.add(a["id"], [page["id"]]),
            self.collections.describe(a["id"], description="Papers."),
            self.collections.rename(a["id"], "Alpha two"),
            self.collections.remove(a["id"], [page["id"]]),
        ]
        self.assertEqual([item["id"] for item in changed], [a["id"]] * 4)
        self.assertEqual([item["documents"] for item in changed], [1, 1, 1, 0])
        self.assertEqual((changed[2]["name"], self.collections.live(c["id"])["documents"]), ("Alpha two", 0))
        # A new collection whose ID starts like the name of an older one: the answer is the new one.
        self.older_name(self.collections.create("Delta"), "c0ffee00")
        with mock.patch("earth_explorer.collection_store.uuid4", return_value="c0ffee00-0000-4000-8000-000000000001"):
            made = self.collections.create("Echo")
        self.assertEqual((made["id"], made["name"]), ("c0ffee00-0000-4000-8000-000000000001", "Echo"))

    def test_a_name_cannot_look_like_an_id(self):
        # Codex's review R2: new and renamed collections; an older one keeps its name, and can be edited and renamed.
        a = self.collections.create("Alpha")
        for wrong in ("594f977b", a["id"], a["id"].upper(), " 594F977B "):
            with self.subTest(name=wrong), self.assertRaisesRegex(AppError, "named like an ID"):
                self.collections.create(wrong)
            with self.subTest(name=wrong), self.assertRaisesRegex(AppError, "named like an ID"):
                self.collections.rename(a["id"], wrong)
        self.assertEqual(self.collections.create("594f977b basins")["name"], "594f977b basins")
        older = self.collections.create("Older")
        self.older_name(older, "abcdef01")
        kept = self.collections.describe(older["id"], description="Still here.", name="abcdef01")
        self.assertEqual((kept["name"], kept["description"]), ("abcdef01", "Still here."))
        self.assertEqual(self.collections.rename(older["id"], "Older again")["name"], "Older again")

    def test_more_members_of_a_collection_keep_the_collection(self):
        # Codex's review R4: the note of a page of a collection names it, and following it gives the rest, once each.
        box = SimpleNamespace(assets=self.assets, collections=self.collections, jobs=None)
        ask = lambda tool, arguments: asyncio.run(tool(box, arguments, lambda _: None))  # noqa: E731
        a = self.collections.create("Alpha")
        members = [self.document(f"member{index}")[0] for index in range(42)]
        self.collections.add(a["id"], [member["id"] for member in members])
        for index in range(3):
            self.document(f"other{index}")
        for first_arguments in ({"collection_id": a["id"]}, {"collection": "Alpha"}):
            first, _ = ask(tools.list_assets, first_arguments)
            self.assertIn(f"collection_id {a['id']} and cursor", first["note"])
            cursor = first["note"].split("cursor ")[1].rstrip(".")
            rest, _ = ask(tools.list_assets, {"kind": "documents", "collection_id": a["id"], "cursor": cursor})
            seen = [item["title"] for item in first["documents"] + rest["documents"]]
            self.assertEqual(sorted(seen), sorted(member["title"] for member in members), first_arguments)
            self.assertNotIn("note", rest)


if __name__ == "__main__":
    unittest.main()
