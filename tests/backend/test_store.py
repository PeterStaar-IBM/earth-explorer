"""The catalogue of assets: every kind of origin, crashes at each step, trash and restore, and migrations.

Run from src/backend: uv run python -m unittest discover -s ../../tests/backend
"""

import gzip
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from collections import defaultdict
from pathlib import Path
from unittest import mock

from earth_explorer import assets as assets_module
from earth_explorer.assets import AssetStore, described, reference, search_key
from earth_explorer.editing import checked_columns, schema, writer
from earth_explorer.settings import AppError
from earth_explorer.store import database
from earth_explorer.tables import describe_table

# The homes of the tests stay, in the system's temporary folder.
HOMES = Path(tempfile.mkdtemp(prefix="earth-explorer-store-test-"))

NIGERIA = {
    "kind": "shape", "display_name": "Nigeria", "osm_type": "relation", "osm_id": 192787, "wikidata": "Q1033",
    "bbox": ["4.07", "13.89", "2.67", "14.68"], "is_country": True, "lat": 9.6, "lon": 7.9,
    "geometry": {"type": "Polygon", "coordinates": [[[2.67, 4.07], [14.68, 4.07], [14.68, 13.89], [2.67, 4.07]]]},
}
DELTA = {
    "kind": "shape", "display_name": "Delta, Nigeria", "osm_type": "relation", "osm_id": 3720743, "wikidata": None,
    "bbox": None, "is_country": False, "lat": 5.5, "lon": 6.0,
    "geometry": {"type": "Polygon", "coordinates": [[[5.0, 5.0], [6.9, 5.0], [6.9, 6.5], [5.0, 5.0]]]},
}
WELLS = checked_columns([{"name": "name", "kind": "text"}, {"name": "latitude", "kind": "number"}, {"name": "longitude", "kind": "number"}])
ROWS = [["Rig 3", 5.7, 6.1], [None, 5.5, 6.2]]
OVERPASS = {"service": "https://overpass.example/api", "tags": {"man_made": "petroleum_well"}, "areas": [3600192787, 3603720743], "format": 1}


class Crash(BaseException):
    """Stops the code where a crash of the process would: no handler of the app runs."""


def search_details(**changes):
    return {
        "what": "Oil wells", "source": "OpenStreetMap", "found": 2, "by_area": [{"name": "Nigeria", "found": 1}, {"name": "Delta", "found": 1}],
        "extra": {}, "circle": None, **changes,
    }


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(dir=HOMES))
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = AssetStore()
        self.addCleanup(lambda: self.store.close())

    def reopen(self):
        """A new run of the app on the same home."""
        self.store.close()
        self.store = AssetStore()

    def search(self, request=OVERPASS, areas=(NIGERIA, DELTA), details=None, rows=ROWS):
        key = search_key(request)
        return self.store.add(
            "Oil wells in 2 areas", {"type": "search", "key": key, "request": request, "query": "[out:json];nwr[man_made];out;"},
            "ODbL", writer(WELLS, rows), areas=list(areas), details=details or search_details(),
        )

    def expected(self, asset, version, details, origin, title, license_text="ODbL", columns_schema=()):
        """What the store in asset.json gave before: the details as they were given, and the columns of the file."""
        path = self.store.table_path(asset, version)
        rows, columns = describe_table(path)
        described(columns, list(columns_schema))
        return {
            "id": asset["id"], "kind": "structured", "title": title, "created": asset["created"], "origin": origin,
            "license": license_text, "last_version": version["number"],
            "versions": [{
                "number": version["number"], "created": version["created"], "rows": rows,
                "bytes": sum(file.stat().st_size for file in path.parent.iterdir()), "columns": columns, **details,
            }],
            "collections": [],
        }

    def check_round_trip(self, asset):
        """The answer is the same after another run of the app, and in the list."""
        self.reopen()
        self.assertEqual(self.store.read(asset["id"]), asset)
        listed = next(item for item in self.store.list_page(asset["kind"])["assets"] if item["id"] == asset["id"])
        self.assertEqual([version.pop("reference") for version in listed["versions"]],
                         [reference(asset, version) for version in asset["versions"]])
        self.assertEqual(listed, asset)

    # Every kind of origin

    def test_search_by_areas(self):
        asset, version = self.search()
        origin = {"type": "search", "key": search_key(OVERPASS), "query": "[out:json];nwr[man_made];out;"}
        self.assertEqual(asset, self.expected(asset, version, search_details(), origin, "Oil wells in 2 areas"))
        self.assertEqual(self.store.load(asset, version)[1], [NIGERIA, DELTA])
        self.check_round_trip(asset)
        # The facts of each area can be searched in SQL; the shape is in the file, at its index.
        with self.store.catalogue.reading() as db:
            found = db.execute("SELECT name, south, west, north, east, found, geojson_file, geojson_index FROM areas "
                               "WHERE osm_type = 'relation' AND osm_id = 192787").fetchone()
            tags = db.execute("SELECT key, value FROM search_tags").fetchall()
        self.assertEqual(tuple(found), ("Nigeria", 4.07, 2.67, 13.89, 14.68, 1, "areas.json.gz", 0))
        self.assertEqual([tuple(tag) for tag in tags], [("man_made", "petroleum_well")])

    def test_search_around_a_point(self):
        request = {**OVERPASS, "around": [5.5, 6.0, 25]}
        del request["areas"]
        circle = {"lat": 5.5, "lon": 6.0, "radius_km": 25, "label": "25 km around Warri"}
        details = search_details(by_area=[], circle=circle, what="Oil wells within 25 km of Warri")
        asset, version = self.search(request, (), details)
        origin = {"type": "search", "key": search_key(request), "query": "[out:json];nwr[man_made];out;"}
        self.assertEqual(asset, self.expected(asset, version, details, origin, "Oil wells in 2 areas"))
        self.check_round_trip(asset)

    def test_wikidata_kind(self):
        request = {"service": "https://query.wikidata.org/sparql", "kind": "oil field", "area": ["relation", 192787], "format": 1}
        kinds = [{"id": "Q1501", "label": "oil field", "description": "area with oil"}, {"id": "Q2", "label": "field", "description": ""}]
        details = search_details(source="Wikidata", by_area=[{"name": "Nigeria", "found": 2}],
                                 extra={"kind_used": kinds[0], "other_kinds": kinds[1:]})
        asset, version = self.search(request, (NIGERIA,), details)
        origin = {"type": "search", "key": search_key(request), "query": "[out:json];nwr[man_made];out;"}
        self.assertEqual(asset, self.expected(asset, version, details, origin, "Oil wells in 2 areas"))
        self.check_round_trip(asset)

    def test_sparql_with_years(self):
        request = {"source": "Wikidata SPARQL", "query": "SELECT ?age WHERE {}"}
        details = search_details(source="Wikidata", by_area=[], what="Ages", extra={"years": "start: the year, as a number."})
        asset, version = self.search(request, (), details)
        origin = {"type": "search", "key": search_key(request), "query": "[out:json];nwr[man_made];out;"}
        self.assertEqual(asset, self.expected(asset, version, details, origin, "Oil wells in 2 areas"))
        self.check_round_trip(asset)

    def made(self, kind, title="Mine", **recipe):
        columns = checked_columns([{"name": "site", "kind": "text"}, {"name": "type", "kind": "choice", "options": ["rig", "well"]}])
        asset, version = self.store.add_table(title, columns, [["Rig 3", "rig"]], {"type": kind, **recipe}, "CC0")
        details = {"what": title, "source": None, "by_area": [], "extra": {}, "recipe": {"type": kind, **recipe}}
        self.assertEqual(asset, self.expected(asset, version, details, {"type": kind}, title, "CC0", schema(columns)))
        self.assertEqual(version["columns"][1]["options"], ["rig", "well"])
        self.check_round_trip(asset)
        return asset

    def test_made_in_the_app_and_in_a_chat(self):
        self.made("app")
        self.made("chat")

    def test_derived_and_extracted(self):
        source, _ = self.search()
        inputs = [{"id": source["id"], "version": 1, "title": source["title"]}]
        self.made("derived", "Deep wells", sql="SELECT * FROM t1", inputs=inputs)
        self.made("extracted", "Periods", table=2, inputs=inputs)

    def test_edited_and_copy(self):
        made = self.store.create_table("Visits", [{"name": "site", "kind": "text"}, {"name": "type", "kind": "choice", "options": "rig|well"}])
        edited = self.store.save_edit(made["reference"], [{"name": "site"}, {"name": "type", "kind": "choice", "options": ["rig", "well"]}], [["Rig 3", "rig"]])
        asset, version = self.store.resolve(edited["reference"])
        self.assertEqual(version["recipe"], {"type": "edited", "from_version": 1})
        self.assertEqual([item["number"] for item in asset["versions"]], [1, 2])
        self.assertEqual(asset["origin"], {"type": "app"})
        self.check_round_trip(asset)
        copied, copy_version = self.store.resolve(self.store.copy(edited["reference"])["reference"])
        self.assertEqual(copy_version["recipe"], {"type": "copy", "inputs": [{"id": asset["id"], "version": 2, "title": "Visits"}]})
        self.assertEqual(copied["title"], "Visits (copy)")
        self.check_round_trip(copied)

    def test_web_page(self):
        origin = {"type": "web", "key": "web:https://example.org/a", "url": "https://example.org/a"}

        def convert(final):
            def write(target):
                target.write_bytes(b"dclx")
                return {"title": "A page", "texts": 3, "tables": 1, "url": final, "format": "html",
                        "original_sha256": "ab" * 32, "original_bytes": 120, "docling": "2.159.2",
                        "docling_core": "2.110.0", "pipeline": "simple", "reported": "app"}
            return write

        asset, version = self.store.add_document(origin, "", convert("https://example.org/b"))
        self.assertEqual(asset, {
            "id": asset["id"], "kind": "unstructured", "title": "A page", "created": version["created"],
            "origin": {**origin, "final_url": "https://example.org/b"}, "license": "", "last_version": 1,
            "versions": [{"number": 1, "created": version["created"], "bytes": 4, "title": "A page", "texts": 3,
                          "tables": 1, "format": "html", "url": "https://example.org/b", "original_bytes": 120,
                          "conversion": {"converter": "docling", "docling": "2.159.2", "docling_core": "2.110.0",
                                         "status": "success", "pipeline": "simple", "reported": "app"}}],
            "collections": [], "metadata": {}, "title_set": False,
        })
        self.check_round_trip(asset)
        again, version = self.store.add_document(origin, "", convert("https://example.org/a"))
        self.assertEqual((again["id"], version["number"], version["url"]), (asset["id"], 2, "https://example.org/a"))
        self.assertEqual(self.store.resolve(reference(asset, version), "unstructured")[1], version)
        self.assertIsNone(self.store.resolve(reference(asset, version)))

    def test_same_search_is_a_new_version(self):
        first, _ = self.search()
        reordered = dict(reversed(list(OVERPASS.items())))
        second, version = self.search(reordered, rows=ROWS[:1])
        self.assertEqual((second["id"], version["number"], version["rows"]), (first["id"], 2, 1))
        self.assertEqual(self.store.find(search_key(OVERPASS))["id"], first["id"])

    def test_no_asset_json(self):
        self.search()
        self.made("app")
        self.assertEqual(sorted(path.name for path in self.home.rglob("*.json")), [])
        self.assertEqual(sorted(path.name for path in (self.home / "staging").iterdir()), [])

    def test_private_files(self):
        asset, version = self.search()
        for path in [self.home / "db" / "catalogue.sqlite", self.home / "db" / "catalogue.sqlite-wal",
                     *self.store.table_path(asset, version).parent.iterdir()]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600, path)
        for path in [self.home / "assets" / asset["id"], self.store.table_path(asset, version).parent]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o700, path)

    # Two saves at the same time

    def test_two_saves_of_the_same_search(self):
        start = threading.Barrier(2)
        results = []

        def save():
            start.wait()
            results.append(self.search())

        threads = [threading.Thread(target=save) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len({asset["id"] for asset, _ in results}), 1)
        self.assertEqual(sorted(version["number"] for _, version in results), [1, 2])
        self.assertEqual(len(self.store.all()), 1)

    # A crash at each step

    def operations(self):
        with self.store.catalogue.reading() as db:
            return [tuple(row) for row in db.execute("SELECT action, state FROM storage_operations ORDER BY created")]

    def trash_names(self):
        return sorted(path.name for path in (self.home / "trash").glob("*/*"))

    def test_crash_before_the_rows(self):
        with mock.patch.object(assets_module, "fingerprint", side_effect=Crash), self.assertRaises(Crash):
            self.search()
        self.reopen()
        self.assertEqual(self.store.all(), [])
        self.assertEqual(self.operations(), [("publish", "abandoned")])
        self.assertEqual(len(self.trash_names()), 1)
        self.assertTrue(self.trash_names()[0].startswith("unfinished_"))
        asset, version = self.search()
        self.assertEqual(version["number"], 1)

    def test_crash_before_the_rename(self):
        with mock.patch.object(AssetStore, "place", side_effect=Crash), self.assertRaises(Crash):
            self.search()
        self.assertEqual(self.store.all(), [])
        self.reopen()
        [asset] = self.store.all()
        self.assertEqual(asset["versions"][0]["rows"], 2)
        self.assertEqual(self.operations(), [("publish", "committed")])
        self.assertEqual(list((self.home / "staging").iterdir()), [])

    def test_crash_after_the_rename(self):
        first, _ = self.search()
        with mock.patch.object(AssetStore, "publish", side_effect=Crash), self.assertRaises(Crash):
            self.search(rows=ROWS[:1])
        self.assertEqual([version["number"] for version in self.store.read(first["id"])["versions"]], [1])
        self.reopen()
        asset = self.store.read(first["id"])
        self.assertEqual([(version["number"], version["rows"]) for version in asset["versions"]], [(1, 2), (2, 1)])

    def test_changed_files_go_to_the_trash(self):
        with mock.patch.object(AssetStore, "publish", side_effect=Crash), self.assertRaises(Crash):
            self.search()
        [folder] = (self.home / "assets").glob("*/v1")
        (folder / "data.parquet").write_bytes(b"changed")
        self.reopen()
        self.assertEqual(self.store.all(), [])
        self.assertEqual(self.operations(), [("publish", "quarantined")])
        self.assertTrue(self.trash_names()[0].startswith("damaged_"))
        with self.store.catalogue.reading() as db:
            self.assertEqual(tuple(db.execute("SELECT a.state, v.state FROM assets a JOIN versions v USING (asset_id)").fetchone()),
                             ("trash", "quarantined"))
        # The same search makes a new asset.
        self.assertEqual(self.search()[1]["number"], 1)

    def test_crash_during_a_move_to_the_trash(self):
        asset, _ = self.search()
        self.search(rows=ROWS[:1])
        with mock.patch.object(assets_module, "commit_move", side_effect=Crash), self.assertRaises(Crash):
            self.store.move_to_trash(asset["id"], 1)
        self.reopen()
        self.assertEqual([version["number"] for version in self.store.read(asset["id"])["versions"]], [2])
        self.assertEqual(self.operations()[-1], ("trash", "committed"))

    # Trash and restore

    def test_trash_and_restore(self):
        asset, _ = self.search()
        self.search(rows=ROWS[:1])
        self.store.move_to_trash(asset["id"], 1)
        self.assertEqual([version["number"] for version in self.store.read(asset["id"])["versions"]], [2])
        self.store.move_to_trash(asset["id"], 2)
        self.assertIsNone(self.store.read(asset["id"]))
        self.assertIsNone(self.store.find(search_key(OVERPASS)))
        # Only the version folders move: the asset folder stays, empty.
        self.assertEqual(list((self.home / "assets" / asset["id"]).iterdir()), [])
        with self.assertRaisesRegex(AppError, "no longer exists"):
            self.store.move_to_trash(asset["id"], 2)
        moves = self.store.in_trash()
        self.assertEqual([(move["number"], move["whole_asset"]) for move in moves], [(2, 1), (1, 0)])
        for move in moves:
            self.assertTrue((self.home / move["to_folder"]).is_dir())
        restored = self.store.restore(moves[0]["move_id"])
        self.assertEqual([version["number"] for version in restored["versions"]], [2])
        restored = self.store.restore(moves[1]["move_id"])
        self.assertEqual([version["number"] for version in restored["versions"]], [1, 2])
        self.assertEqual(self.store.in_trash(), [])
        self.check_round_trip(restored)
        # The next version gets the next number.
        self.assertEqual(self.search()[1]["number"], 3)

    def test_restore_refused_when_the_same_search_is_saved_again(self):
        asset, _ = self.search()
        self.store.move_to_trash(asset["id"], 1)
        self.search()
        with self.assertRaisesRegex(AppError, "same origin"):
            self.store.restore(self.store.in_trash()[0]["move_id"])

    # Moves that fail part of the way (Astra R1), restores in any order (R2), titles (R4)

    def digests(self, asset_id):
        with self.store.catalogue.reading() as db:
            return [tuple(row) for row in db.execute(
                "SELECT number, name, sha256 FROM files WHERE asset_id = ? ORDER BY number, name", (asset_id,))]

    def check_files(self, asset_id):
        """Each live version is in its folder, with the files that the catalogue knows."""
        with self.store.catalogue.reading() as db:
            rows = db.execute("SELECT number, folder FROM versions WHERE asset_id = ? AND state = 'live'", (asset_id,)).fetchall()
            for number, folder in rows:
                for name, sha256 in db.execute(
                        "SELECT name, sha256 FROM files WHERE asset_id = ? AND number = ?", (asset_id, number)):
                    self.assertEqual(hashlib.sha256((self.home / folder / name).read_bytes()).hexdigest(), sha256)

    def two_versions(self):
        asset, _ = self.search()
        self.search(rows=ROWS[:1])
        return asset["id"]

    def test_a_failed_sync_after_the_rename_finishes_the_move(self):
        identifier = self.two_versions()
        with mock.patch.object(assets_module, "sync", side_effect=OSError("injected")):
            self.store.move_to_trash(identifier, 2)
        for _ in range(2):
            self.reopen()
            self.assertEqual([version["number"] for version in self.store.read(identifier)["versions"]], [1])
            [move] = self.store.in_trash()
            self.assertTrue((self.home / move["to_folder"]).is_dir())
        with mock.patch.object(assets_module, "sync", side_effect=OSError("injected")):
            self.store.restore(move["move_id"])
        for _ in range(2):
            self.reopen()
            self.assertEqual([version["number"] for version in self.store.read(identifier)["versions"]], [1, 2])
            self.assertEqual(self.store.in_trash(), [])
            self.check_files(identifier)

    def test_a_failed_rename_changes_nothing(self):
        identifier = self.two_versions()
        with mock.patch.object(Path, "rename", side_effect=OSError("injected")), \
                self.assertRaisesRegex(AppError, "could not be moved"):
            self.store.move_to_trash(identifier, 2)
        for _ in range(2):
            self.reopen()
            self.assertEqual([version["number"] for version in self.store.read(identifier)["versions"]], [1, 2])
            self.assertEqual(self.store.in_trash(), [])
            self.assertEqual(self.operations()[-1], ("trash", "abandoned"))
            self.check_files(identifier)

    def test_an_error_after_a_rename_that_worked_finishes_the_move(self):
        identifier = self.two_versions()
        rename = Path.rename

        def rename_then_fail(source, target):
            rename(source, target)
            raise OSError("injected after the rename")

        for action in ("trash", "restore"):
            with mock.patch.object(Path, "rename", rename_then_fail):
                if action == "trash":
                    self.store.move_to_trash(identifier, 2)
                else:
                    self.store.restore(self.store.in_trash()[0]["move_id"])
            for _ in range(2):
                self.reopen()
                numbers = [version["number"] for version in self.store.read(identifier)["versions"]]
                self.assertEqual(numbers, [1] if action == "trash" else [1, 2])
                self.assertEqual(len(self.store.in_trash()), 1 if action == "trash" else 0)
                self.assertEqual(self.operations()[-1], (action, "committed"))
        self.check_files(identifier)

    def test_restore_in_any_order(self):
        for first, restart in ((2, False), (1, False), (2, True)):
            with self.subTest(first=first, restart=restart):
                identifier = self.store.create_table("Visits", [{"name": "site", "kind": "text"}])["reference"]
                edited = self.store.save_edit(identifier, [{"name": "site"}], [["x"]])["reference"]
                asset, _ = self.store.resolve(edited)
                before = self.digests(asset["id"])
                self.store.move_to_trash(asset["id"], 2)
                self.store.move_to_trash(asset["id"], 1)
                self.assertIsNone(self.store.read(asset["id"]))
                moves = {move["number"]: move for move in self.store.in_trash() if move["asset_id"] == asset["id"]}
                self.assertEqual((moves[1]["whole_asset"], moves[2]["whole_asset"]), (1, 0))
                self.store.restore(moves[first]["move_id"])
                if restart:
                    self.reopen()
                self.store.restore(moves[3 - first]["move_id"])
                restored = self.store.read(asset["id"])
                self.assertEqual([version["number"] for version in restored["versions"]], [1, 2])
                self.assertEqual(self.digests(asset["id"]), before)
                self.check_files(asset["id"])
                self.check_round_trip(restored)

    def test_restore_a_whole_folder_from_before_the_fix(self):
        """Until the fix, the last version moved to the trash with its asset folder."""
        identifier = self.two_versions()
        self.store.move_to_trash(identifier, 2)
        folder = self.store.trash_folder(identifier)
        self.store.move("trash", identifier, 1, f"assets/{identifier}", str(folder.relative_to(self.home)))
        moves = {move["number"]: move for move in self.store.in_trash()}
        self.assertEqual(moves[1]["whole_asset"], 1)
        self.store.restore(moves[2]["move_id"])
        self.store.restore(moves[1]["move_id"])
        self.assertEqual([version["number"] for version in self.store.read(identifier)["versions"]], [1, 2])
        self.check_files(identifier)
        # A version that is there already is never overwritten.
        self.store.move_to_trash(identifier, 1)
        [move] = self.store.in_trash()
        (self.home / f"assets/{identifier}/v1").mkdir()
        with self.assertRaisesRegex(AppError, "exists already"):
            self.store.restore(move["move_id"])

    # Conversions outside the store lock (Astra S1)

    def web_origin(self, name):
        return {"type": "web", "key": f"web:https://example.org/{name}", "url": f"https://example.org/{name}"}

    def converter(self, title, started=None, release=None):
        def write(target):
            if started:
                started.set()
                self.assertTrue(release.wait(10))
            target.write_bytes(title.encode())
            return {"title": title, "texts": 1, "tables": 0, "url": "https://example.org/", "format": "html",
                    "original_sha256": "ab" * 32, "original_bytes": 1}
        return write

    def test_a_conversion_does_not_hold_the_store_lock(self):
        started, release = threading.Event(), threading.Event()
        results = []
        slow = threading.Thread(target=lambda: results.append(
            self.store.add_document(self.web_origin("slow"), "", self.converter("slow", started, release))))
        slow.start()
        try:
            self.assertTrue(started.wait(10))
            # While Docling works, a table and another document are saved at once.
            saved = []
            others = threading.Thread(target=lambda: saved.extend([
                self.search(), self.store.add_document(self.web_origin("fast"), "", self.converter("fast"))]))
            others.start()
            others.join(5)
            self.assertFalse(others.is_alive(), "a save waited for a conversion")
            self.assertEqual(len(saved), 2)
        finally:
            release.set()
            slow.join(10)
        [(document, version)] = results
        self.assertEqual((document["title"], version["number"]), ("slow", 1))
        self.assertEqual(list(self.store.staging.iterdir()), [])

    def test_the_same_document_converted_twice_at_once_gives_two_versions(self):
        started, release = threading.Event(), threading.Event()
        results = []
        first = threading.Thread(target=lambda: results.append(
            self.store.add_document(self.web_origin("page"), "", self.converter("one", started, release))))
        first.start()
        self.assertTrue(started.wait(10))
        results.append(self.store.add_document(self.web_origin("page"), "", self.converter("two")))
        release.set()
        first.join(10)
        self.assertEqual(sorted(version["number"] for _, version in results), [1, 2])
        self.assertEqual(len({asset["id"] for asset, _ in results}), 1)

    def test_a_job_item_is_saved_once(self):
        """A job item saved again, such as after a crash, gives its first version (Astra R3, for jobs)."""
        def save():
            folder = self.store.stage_document()
            details = self.converter("one")(folder / "document.dclx")
            return self.store.publish_document(self.web_origin("job"), "", folder, details, job_item="item-1")

        first, version = save()
        again, same = save()
        self.assertEqual((again["id"], same["number"]), (first["id"], version["number"]))
        self.assertEqual(len(self.store.read(first["id"])["versions"]), 1)
        self.assertTrue(any(name.startswith("again_convert_") for name in self.trash_names()))
        self.assertEqual(list(self.store.staging.iterdir()), [])
        # Also after a restart, and when the version is in the trash now.
        self.reopen()
        self.store.move_to_trash(first["id"], 1)
        _, trashed = save()
        self.assertEqual((trashed["number"], trashed["state"]), (1, "trash"))
        # Another item is a new version.
        folder = self.store.stage_document()
        details = self.converter("two")(folder / "document.dclx")
        _, other = self.store.publish_document(self.web_origin("job"), "", folder, details, job_item="item-2")
        self.assertEqual(other["number"], 1)

    def test_a_failed_conversion_leaves_nothing_but_the_trash(self):
        def fail(target):
            target.write_bytes(b"half")
            raise AppError("Docling could not convert this page.")

        with self.assertRaisesRegex(AppError, "could not convert"):
            self.store.add_document(self.web_origin("bad"), "", fail)
        self.assertEqual(list(self.store.staging.iterdir()), [])
        self.assertEqual(self.operations(), [])
        [kept] = self.trash_names()
        self.assertTrue(kept.startswith("failed_convert_"), kept)

    def test_a_conversion_folder_left_by_a_crash_goes_to_the_trash(self):
        folder = self.store.stage_document()
        (folder / "document.dclx").write_bytes(b"half")
        self.reopen()
        self.assertEqual(list(self.store.staging.iterdir()), [])
        [kept] = self.trash_names()
        self.assertTrue(kept.startswith("unfinished_convert_"), kept)

    def test_the_title_of_a_document_follows_its_current_version(self):
        origin = {"type": "web", "key": "web:https://example.org/t", "url": "https://example.org/t"}

        def convert(title):
            def write(target):
                target.write_bytes(title.encode())
                return {"title": title, "texts": 1, "tables": 0, "url": origin["url"], "format": "html",
                        "original_sha256": "ab" * 32, "original_bytes": 1}
            return write

        document, _ = self.store.add_document(origin, "", convert("one"))
        self.store.add_document(origin, "", convert("two"))
        title = lambda: self.store.list_page("unstructured")["assets"][0]["title"]
        self.store.move_to_trash(document["id"], 2)
        self.assertEqual(title(), "one")
        self.store.restore(self.store.in_trash()[0]["move_id"])
        self.assertEqual(title(), "two")
        self.store.add_document(origin, "", convert("three"))
        self.assertEqual(title(), "three")
        # A table keeps its own title.
        asset, _ = self.search()
        self.search(rows=ROWS[:1])
        self.store.move_to_trash(asset["id"], 2)
        self.assertEqual(self.store.read(asset["id"])["title"], "Oil wells in 2 areas")

    def test_a_failed_commit_does_not_block_the_next_write(self):
        catalogue = self.store.catalogue
        connection = catalogue.connection

        class FailingCommit:
            armed = True

            def execute(self, sql, *args):
                if sql == "COMMIT" and FailingCommit.armed:
                    FailingCommit.armed = False
                    raise sqlite3.OperationalError("injected")
                return connection.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(connection, name)

        catalogue.connection = FailingCommit()
        try:
            with self.assertRaisesRegex(sqlite3.OperationalError, "injected"):
                self.search()
            asset, version = self.search()
        finally:
            catalogue.connection = connection
        self.assertEqual(version["number"], 1)
        self.reopen()
        self.assertEqual([found["id"] for found in self.store.all()], [asset["id"]])

    # Migrations

    def migrations_table(self, sql):
        connection = sqlite3.connect(self.home / "db" / "catalogue.sqlite")
        with connection:
            connection.execute(sql)
        connection.close()

    def test_a_newer_catalogue_is_refused(self):
        self.store.close()
        self.migrations_table("INSERT INTO schema_migrations VALUES (99, 'later', 'x', '2027-01-01T00:00:00.000Z')")
        with self.assertRaisesRegex(AppError, "needs a newer Earth Explorer"):
            AssetStore()

    def test_a_changed_migration_is_refused(self):
        self.store.close()
        self.migrations_table("UPDATE schema_migrations SET checksum = 'x' WHERE number = 1")
        with self.assertRaisesRegex(AppError, "changed after it was applied"):
            AssetStore()

    def test_backup_before_a_migration(self):
        self.search()
        self.store.close()
        known = database.migrations()
        later = [*known, (len(known) + 1, "later", "CREATE TABLE later (a INTEGER) STRICT;", "c" * 64)]
        with mock.patch.object(database, "migrations", return_value=later):
            self.store = AssetStore()
        [backup] = (self.home / "backups").iterdir()
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        copy = sqlite3.connect(backup)
        self.assertEqual(copy.execute("SELECT count(*) FROM assets").fetchone()[0], 1)
        self.assertEqual(copy.execute("SELECT max(number) FROM schema_migrations").fetchone()[0], len(known))
        copy.close()


    def test_the_assets_table_is_made_again_with_its_data(self):
        """Migration 4 makes assets again for new origin types: on a catalogue of migration 3 with assets, versions
        and the trash, written as that version of the app wrote them."""
        self.store.close()
        self.home = Path(tempfile.mkdtemp(dir=HOMES))
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        stamp = "2026-12-24T10:00:00.000Z"
        first = [migration for migration in database.migrations() if migration[0] <= 3]
        with mock.patch.object(database, "migrations", return_value=first):
            catalogue = database.Catalogue(self.home / "db" / "catalogue.sqlite")

        def old_rows(db):
            for asset_id, kind, origin, state, current in (
                    ("a" * 8 + "-table", "table", "search", "live", 1), ("b" * 8 + "-page", "document", "web", "live", 2),
                    ("c" * 8 + "-gone", "document", "web", "trash", None)):
                db.execute("INSERT INTO assets VALUES (?, ?, 'T', ?, ?, '', ?, ?, 2, ?, ?)",
                           (asset_id, kind, stamp, stamp, origin, f"key:{asset_id}", current, state))
                for number in (1, 2):
                    db.execute("INSERT INTO versions (asset_id, number, created, title, folder, bytes, state) "
                               "VALUES (?, ?, ?, NULL, ?, 1, ?)", (asset_id, number, stamp, f"assets/{asset_id}/v{number}",
                                                                   "live" if state == "live" else "trash"))
            return [tuple(row) for row in db.execute("SELECT * FROM assets ORDER BY asset_id")]

        before = catalogue.write(old_rows)
        catalogue.close()
        catalogue = database.Catalogue(self.home / "db" / "catalogue.sqlite")
        self.addCleanup(catalogue.close)
        with catalogue.reading() as db:
            after = [tuple(row) for row in db.execute("SELECT * FROM assets ORDER BY asset_id")]
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            indexes = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE tbl_name = 'assets' AND type = 'index'")}
        self.assertEqual(after, before)
        self.assertLessEqual({"assets_short_id", "assets_origin", "assets_by_update"}, indexes)
        # The new origin types, and the foreign key of versions to the new table.
        catalogue.write(lambda db: db.execute("UPDATE assets SET origin_type = 'file' WHERE kind = 'document'"))
        with self.assertRaises(sqlite3.IntegrityError):
            catalogue.write(lambda db: db.execute(
                "INSERT INTO versions (asset_id, number, created, folder, bytes, state) "
                "VALUES ('nothing', 1, 'x', 'x', 0, 'live')"))
        self.store = AssetStore()

    def test_tables_can_come_from_an_analysis(self):
        """Migration 22 makes assets, recipes and analysis_changes again: a table with its recipe stays as it was."""
        self.store.close()
        self.home = Path(tempfile.mkdtemp(dir=HOMES))
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        first = [migration for migration in database.migrations() if migration[0] <= 21]
        # Migration 24 brings the edits of documents, which every asset is read with.
        read = assets_module.grouped
        with mock.patch.object(database, "migrations", return_value=first), mock.patch.object(
                assets_module, "grouped", lambda db, table, *more: defaultdict(list) if table == "document_edits" else read(db, table, *more)):
            old = AssetStore()
            made = old.create_table("Mine", [{"name": "a", "type": "choice", "options": ["x", "y"]}])["reference"]
            changed = old.save_edit(made, [{"name": "a", "type": "choice", "options": ["x", "y"]}], [["x"]])["reference"]
            before = old.resolve(changed)
            old.close()
        self.store = AssetStore()
        self.assertEqual(self.store.resolve(changed), before)
        with self.store.catalogue.reading() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        self.assertLessEqual({"assets_short_id", "assets_origin", "assets_by_update", "analysis_changes_by_state", "analysis_changes_by_value"}, indexes)
        self.store.catalogue.write(lambda db: (db.execute("UPDATE assets SET origin_type = 'analysis'"), db.execute("UPDATE recipes SET type = 'analysis'")))

    def test_old_conversions_get_their_pipeline_where_it_is_certain(self):
        """Migration 12 records how versions were made. For the conversions from before, it fills the pipeline only
        from the route and the format; Docling Serve's default pipeline is unknown, and so are all models."""
        self.store.close()
        self.home = Path(tempfile.mkdtemp(dir=HOMES))
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        stamp = "2026-12-26T10:00:00.000Z"
        first = [migration for migration in database.migrations() if migration[0] <= 11]
        with mock.patch.object(database, "migrations", return_value=first):
            catalogue = database.Catalogue(self.home / "db" / "catalogue.sqlite")
        made = {"pdf-app": ("app_models", "pdf"), "img-app": ("app_models", "image"), "pdf-web": ("docling", "pdf"),
                "html-web": ("docling", "html"), "docx-app": ("app", "docx"), "json-app": ("app", "json_docling"),
                "dclx-kept": ("import", "dclx"), "pdf-serve": ("service", "pdf"), "docx-serve": ("service", "docx")}

        def old_rows(db):
            for asset_id, (converter, format_name) in made.items():
                db.execute("INSERT INTO assets (asset_id, kind, title, created, updated, license, origin_type, origin_key, "
                           "last_number, current_number, state) VALUES (?, 'document', 'T', ?, ?, '', 'file', ?, 1, 1, "
                           "'live')", (asset_id, stamp, stamp, f"file:{asset_id}"))
                db.execute("INSERT INTO versions (asset_id, number, created, folder, bytes, state) "
                           "VALUES (?, 1, ?, ?, 1, 'live')", (asset_id, stamp, f"assets/{asset_id}/v1"))
                db.execute("INSERT INTO document_versions (asset_id, number, format, texts, tables) VALUES (?, 1, ?, 1, 0)",
                           (asset_id, format_name))
                db.execute("INSERT INTO conversions (asset_id, number, converter, status) VALUES (?, 1, ?, 'success')",
                           (asset_id, converter))

        catalogue.write(old_rows)
        catalogue.close()
        catalogue = database.Catalogue(self.home / "db" / "catalogue.sqlite")
        self.addCleanup(catalogue.close)
        with catalogue.reading() as db:
            found = {row[0]: tuple(row)[1:] for row in db.execute(
                "SELECT asset_id, pipeline, reported, model, model_repo, model_revision, engine FROM conversions")}
        unknown = (None,) * 4
        self.assertEqual(found, {
            "pdf-app": ("standard", "app", *unknown), "img-app": ("standard", "app", *unknown),
            "pdf-web": ("standard", "app", *unknown), "html-web": ("simple", "app", *unknown),
            "docx-app": ("simple", "app", *unknown), "json-app": ("import", "app", *unknown),
            "dclx-kept": ("import", "app", *unknown), "pdf-serve": (None, None, *unknown),
            "docx-serve": (None, None, *unknown),
        })
        self.store = AssetStore()

    def test_a_rebuild_that_breaks_a_reference_is_rolled_back(self):
        self.search()
        self.store.close()
        known = database.migrations()
        broken = database.FOREIGN_KEYS_OFF + "DELETE FROM assets;"
        later = [*known, (len(known) + 1, "broken", broken, "d" * 64)]
        with mock.patch.object(database, "migrations", return_value=later), \
                self.assertRaisesRegex(AppError, "rows refer to rows that are not there"):
            AssetStore()
        self.store = AssetStore()
        self.assertEqual(len(self.store.all()), 1)

if __name__ == "__main__":
    unittest.main()
