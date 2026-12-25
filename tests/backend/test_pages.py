"""Lists in pages: every item once, in order; a link to an item further down; and the time with many items."""

import os
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from earth_explorer.assets import AssetStore, reference
from earth_explorer.editing import checked_columns, writer
from earth_explorer.sessions import SessionStore
from earth_explorer.settings import AppError
from earth_explorer.store import pages

HOMES = Path(tempfile.mkdtemp(prefix="earth-explorer-page-test-"))
START = datetime(2026, 1, 1, tzinfo=UTC)
# The plan asks for less than 100 ms on a Mac; the test allows more, for slower computers.
MAX_SECONDS = 0.5


def stamp(seconds):
    return (START + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class PageTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(dir=HOMES))
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = AssetStore()
        self.addCleanup(self.store.close)

    def fake_assets(self, count, kind="table"):
        """Assets in the catalogue only, without files: enough for lists. Some have the same time."""
        def change(db):
            assets, versions, facts, columns = [], [], [], []
            for number in range(count):
                identifier = f"{number:08x}-0000-4000-8000-{number:012x}"
                created = stamp(number // 2)
                assets.append((identifier, kind, f"Asset {number}", created, created, "", "app", None, 1, 1, "live"))
                versions.append((identifier, 1, created, None, f"assets/{identifier}/v1", 100, "live"))
                facts.append((identifier, 1, 3, f"Asset {number}", None, None, None))
                columns.append((identifier, 1, 0, "name", "VARCHAR", None, "text", 3))
            db.executemany("INSERT INTO assets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", assets)
            db.executemany("INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)", versions)
            if kind == "table":
                db.executemany("INSERT INTO table_versions VALUES (?, ?, ?, ?, ?, ?, ?)", facts)
                db.executemany("INSERT INTO table_columns VALUES (?, ?, ?, ?, ?, ?, ?, ?)", columns)

        self.store.catalogue.write(change)

    def every_page(self, limit=None):
        cursor, seen, first = None, [], None
        while True:
            found = self.store.list_page("structured", cursor, limit)
            first = first or found
            seen += [asset["id"] for asset in found["assets"]]
            if not found["has_more"]:
                return first, seen
            cursor = found["next_cursor"]

    def test_every_item_once_latest_first(self):
        self.fake_assets(1_000)
        first, seen = self.every_page()
        self.assertEqual(len(first["assets"]), 50)
        self.assertEqual((first["total"], first["bytes"]), (1_000, 100_000))
        self.assertEqual(len(seen), 1_000)
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertEqual(self.every_page(limit=100)[1], seen)

    def test_a_link_to_item_51_opens_without_the_list(self):
        self.fake_assets(60)
        first = self.store.list_page()
        item = self.store.list_page(cursor=first["next_cursor"], limit=1)["assets"][0]
        found = self.store.by_reference(f"{item['id'][:8]}_v1")
        self.assertEqual((found["asset"]["id"], found["version"]["reference"]), (item["id"], f"{item['id'][:8]}_v1"))
        with self.assertRaisesRegex(AppError, "no longer here"):
            self.store.by_reference(f"{item['id'][:8]}_v2")
        with self.assertRaisesRegex(AppError, "document is no longer here"):
            self.store.by_reference(f"{item['id'][:8]}_v1", "unstructured")

    def test_a_change_while_paging_is_reported(self):
        self.fake_assets(60)
        first = self.store.list_page()
        self.assertFalse(first["changed"])
        columns = checked_columns([{"name": "name", "kind": "text"}])
        new, version = self.store.add_table("New", columns, [["a"]], {"type": "app"})
        second = self.store.list_page(cursor=first["next_cursor"])
        # The new table is above what was shown, so the next page is still right; the view offers to refresh.
        self.assertTrue(second["changed"])
        self.assertEqual(len(first["assets"]) + len(second["assets"]), 60)
        self.assertEqual(self.store.list_page()["assets"][0]["id"], new["id"])
        self.assertEqual(self.store.list_page()["assets"][0]["versions"][0]["reference"], reference(new, version))

    def test_wrong_cursors_and_sizes(self):
        with self.assertRaisesRegex(AppError, "out of date"):
            self.store.list_page(cursor="nonsense")
        sessions = pages.encode("sessions", ["x", "y"], "0:None")
        with self.assertRaisesRegex(AppError, "out of date"):
            self.store.list_page(cursor=sessions)
        # Cursors in the right form, with a wrong last item (Astra R5): never as far as SQL.
        sessions_store = SessionStore(self.store.catalogue)
        lists = (
            ("assets:structured", lambda cursor: self.store.list_page("structured", cursor)),
            ("assets:unstructured", lambda cursor: self.store.list_page("unstructured", cursor)),
            ("sessions", lambda cursor: sessions_store.list_page(cursor)),
        )
        for name, listed in lists:
            for last in ([], ["2026-01-01T00:00:00.000Z"], ["a", "b", "c"], [1, "b"], ["a", None], [["a"], "b"],
                         ["", "b"], ["a" * 501, "b"]):
                with self.subTest(name=name, last=last), self.assertRaisesRegex(AppError, "out of date"):
                    listed(pages.encode(name, last, "0:None"))
        for limit in (0, 101, "50", True):
            with self.assertRaisesRegex(AppError, "1 to 100"):
                self.store.list_page(limit=limit)

    def test_the_page_query_uses_the_index(self):
        with self.store.catalogue.reading() as db:
            plan = " ".join(row[-1] for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM assets WHERE state = 'live' AND current_number IS NOT NULL "
                "AND kind = ? AND (updated, asset_id) < (?, ?) ORDER BY updated DESC, asset_id DESC LIMIT 51",
                ("table", "x", "y")))
        self.assertIn("assets_by_update", plan)
        self.assertNotIn("TEMP B-TREE", plan)

    def test_a_page_is_fast_with_20000_assets(self):
        self.fake_assets(20_000)
        for cursor in (None, pages.encode("assets:structured", [stamp(5_000), "f" * 36], "x")):
            started = time.perf_counter()
            found = self.store.list_page(cursor=cursor)
            self.assertLess(time.perf_counter() - started, MAX_SECONDS)
            self.assertEqual(len(found["assets"]), 50)
        started = time.perf_counter()
        self.store.by_reference("00004e1f_v1")
        self.assertLess(time.perf_counter() - started, MAX_SECONDS)

    def test_sessions_in_pages(self):
        sessions = SessionStore(self.store.catalogue)
        for number in range(120):
            sessions.append(f"s{number}", None, {"type": "user", "text": f"question {number}", "time": stamp(number * 3600)})
        first = sessions.list_page()
        self.assertEqual((len(first["sessions"]), first["total"], first["sessions"][0]["summary"]), (50, 120, "question 119"))
        cursor, seen = first["next_cursor"], [session["summary"] for session in first["sessions"]]
        while cursor:
            found = sessions.list_page(cursor)
            seen += [session["summary"] for session in found["sessions"]]
            cursor = found["next_cursor"]
        self.assertEqual(seen, [f"question {number}" for number in range(119, -1, -1)])


if __name__ == "__main__":
    unittest.main()
