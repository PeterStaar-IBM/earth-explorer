"""The session logs: their files, their index in the catalogue, and catching up after a crash."""

import base64
import gzip
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from earth_explorer.sessions import SessionStore
from earth_explorer.settings import AppError
from earth_explorer.store.database import Catalogue

HOMES = Path(tempfile.mkdtemp(prefix="earth-explorer-session-test-"))
ID = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"


def entry(kind, time="2026-12-17T05:11:31.000Z", **fields):
    return {"time": time, "type": kind, **fields}


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(dir=HOMES))
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.open()
        self.addCleanup(lambda: self.catalogue.close())

    def open(self):
        self.catalogue = Catalogue(self.home / "db" / "catalogue.sqlite")
        self.store = SessionStore(self.catalogue)
        self.directory = self.home / "sessions"

    def reopen(self):
        """Another run of the backend."""
        self.catalogue.close()
        self.open()

    def listed(self):
        return self.store.list_page()["sessions"]

    def test_each_session_has_its_own_private_file(self):
        with self.assertRaisesRegex(AppError, "not valid"):
            self.store.append(ID, None, "text")
        file = self.store.append(ID, None, entry("user", text="show me\nParis"))
        self.store.append(ID, None, entry("place", name="Paris"))
        self.store.append("other", None, entry("user", text="Rome"))
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()), [file, file.replace(".jsonl", "_2.jsonl")])
        self.assertRegex(file, r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.jsonl$")
        entries = self.store.read(file)
        self.assertEqual([item["type"] for item in entries], ["session", "user", "place"])
        self.assertEqual(entries[0], {"time": "2026-12-17T05:11:31.000Z", "type": "session", "id": ID})
        self.assertEqual(entries[1]["text"], "show me\nParis")
        self.assertEqual((self.directory / file).stat().st_mode & 0o077, 0)

    def test_held_entries_wait_for_the_first_real_one(self):
        self.store.hold(ID, None, entry("system", time="2026-12-19T08:00:00.000Z"))
        self.assertEqual(self.listed(), [])
        self.assertEqual(list(self.directory.iterdir()), [])
        file = self.store.append(ID, None, entry("user", time="2026-12-19T08:00:05.000Z", text="hi"))
        self.store.hold(ID, None, entry("warm_up"))
        self.assertEqual([item["type"] for item in self.store.read(file)], ["session", "system", "user", "warm_up"])
        # The file has the time of the first entry, also a held one.
        self.assertEqual(self.store.read(file)[0]["time"], "2026-12-19T08:00:00.000Z")

    def test_large_data_has_its_own_file(self):
        file = self.store.append(ID, None, entry("markers"), data={"sets": [1, 2]})
        name = self.store.read(file)[-1]["data"]
        self.assertEqual(self.store.data(file, name), {"sets": [1, 2]})
        compressed = base64.b64encode(gzip.compress(b'{"raw":true}')).decode()
        self.store.append(ID, None, entry("api_response"), data_gzip=compressed)
        self.assertEqual(self.store.data(file, self.store.read(file)[-1]["data"]), {"raw": True})
        shown = '{\n  "sets": [\n    1,\n    2\n  ]\n}'
        self.assertEqual(self.store.show(file, name), {"text": shown, "length": len(shown)})
        with self.assertRaisesRegex(AppError, "not valid"):
            self.store.data(file, "../1.json.gz")
        with self.assertRaisesRegex(AppError, "could not be read"):
            self.store.data(file, "9.json.gz")
        with self.assertRaisesRegex(AppError, "too long"):
            self.store.append(ID, None, entry("answer", text="x" * 1_000_001))
        # A saved session continues, without writing over its data.
        self.reopen()
        self.store.append(ID, file, entry("markers"), data={"sets": [3]})
        entries = self.store.read(file)
        self.assertEqual([len([item for item in entries if item["type"] == "session"]), entries[-1]["data"]], [1, "3.json.gz"])
        self.assertEqual(self.store.data(file, name), {"sets": [1, 2]})

    def test_a_request_sent_again_is_written_once(self):
        file = self.store.append(ID, None, entry("user", text="hi"), request="r1")
        self.assertEqual(self.store.append(ID, None, entry("user", text="hi"), request="r1"), file)
        self.assertEqual(len(self.store.read(file)), 2)

    def test_reading_is_limited_to_session_files(self):
        with self.assertRaisesRegex(AppError, "not valid"):
            self.store.read("../config/models.yaml")
        with self.assertRaisesRegex(AppError, "no longer exists"):
            self.store.read("gone.jsonl")
        with self.assertRaisesRegex(AppError, "no longer exists"):
            self.store.append("new", "gone.jsonl", entry("user", text="hi"))

    def test_the_index_has_the_summary_and_the_assets(self):
        # A command that only opens a view doesn't name the session.
        file = self.store.append(ID, None, entry("user", text="/model"))
        self.assertIsNone(self.listed()[0]["summary"])
        self.store.append(ID, None, entry("user", text="/go   Rome"))
        self.assertEqual(self.listed()[0]["summary"], "/go Rome")
        self.store.append(ID, None, entry("user", text="show me\nParis"))
        self.store.append(ID, None, entry("user", text="and Rome?"))
        self.store.append(ID, None, entry("asset", action="created", id="a1", version=1, time="2026-12-17T05:12:00.000Z"))
        self.store.append(ID, None, entry("asset", action="shown", id="a1", version=1))
        self.store.append(ID, None, entry("asset", action="updated", id="a1", version=2))
        self.store.append(ID, None, entry("finished", model="Test", status="complete", time="2026-12-17T05:13:00.000Z"))
        [session] = self.listed()
        self.assertEqual(session, {
            "file": file, "id": ID, "started": "2026-12-17T05:11:31.000Z", "updated": "2026-12-17T05:13:00.000Z",
            "summary": "show me Paris", "assets": {"a1": [1, 2]},
        })
        overview = self.store.attach({"directory": "x", "assets": [{"id": "a1"}, {"id": "a2"}]})
        self.assertEqual(overview["assets"][0]["sessions"], [{**{k: v for k, v in session.items() if k != "assets"}, "versions": [1, 2]}])
        self.assertEqual(overview["assets"][1]["sessions"], [])
        with self.catalogue.reading() as db:
            row = db.execute("SELECT model, entries, indexed_bytes FROM sessions").fetchone()
            events = db.execute("SELECT seq, action FROM session_asset_events ORDER BY seq").fetchall()
        self.assertEqual(tuple(row), ("Test", 9, (self.directory / file).stat().st_size))
        self.assertEqual([tuple(event) for event in events], [(5, "created"), (6, "shown"), (7, "updated")])

    def test_commands_that_only_open_a_view_are_not_in_the_summary(self):
        self.store.append(ID, None, entry("user", text="/library"))
        self.store.append(ID, None, entry("user", text=f"/library add {Path.home()}/papers/1996 --only pdf"))
        self.store.append(ID, None, entry("user", text="/library jobs"))
        self.store.append(ID, None, entry("user", text="/JOBS list"))
        self.store.append(ID, None, entry("user", text="/jobs show 3"))
        self.assertEqual(self.listed()[0]["summary"], "/library add ~/papers/1996 --only pdf, /jobs show 3")

    def test_the_index_is_made_again_with_the_new_summaries(self):
        """Migration 0009 empties the index; the next start reads the logs again."""
        self.store.append(ID, None, entry("user", text="/library"))
        self.store.append(ID, None, entry("user", text="/library add /data/1996"))
        self.store.append(ID, None, entry("asset", action="created", id="a1", version=1))
        migration = Path(__file__).parents[2] / "src/backend/earth_explorer/store/migrations/0009_session_titles.sql"
        statements = [line for line in migration.read_text().splitlines() if line.startswith("DELETE")]

        def empty(db):
            for statement in statements:
                db.execute(statement)

        self.catalogue.write(empty)
        self.assertEqual(self.listed(), [])
        self.reopen()
        [session] = self.listed()
        self.assertEqual((session["summary"], session["assets"]), ("/library add /data/1996", {"a1": [1]}))

    def test_a_long_summary_is_cut(self):
        self.store.append(ID, None, entry("user", text="a" * 300))
        self.assertEqual(self.listed()[0]["summary"], "a" * 139 + "…")

    def test_sessions_are_listed_latest_first(self):
        self.store.append("first", None, entry("user", time="2026-12-17T05:00:00.000Z", text="early"))
        self.store.append("second", None, entry("user", time="2026-12-18T05:00:00.000Z", text="late"))
        self.assertEqual([session["summary"] for session in self.listed()], ["late", "early"])

    def test_an_old_log_and_a_crash_are_caught_up_at_start(self):
        # From before sessions had an ID, and cut off by a crash.
        old = self.directory / "2026-12-17_06-00-00.jsonl"
        old.write_text('{"time":"2026-12-17T05:00:00.000Z","type":"user","text":"/go Rome"}\nnot json\n{"time":"2026')
        (self.directory / "notes.txt").write_text("Not a session")
        (self.directory / "empty.jsonl").write_text("")
        file = self.store.append(ID, None, entry("user", text="show me Paris", time="2026-12-18T05:00:00.000Z"))
        # Written while the backend was not running, such as by an older app.
        with (self.directory / file).open("a") as log:
            log.write(json.dumps(entry("asset", action="shown", id="a1", version=3)) + "\n")
        with mock.patch("sys.stderr"):
            self.reopen()
        self.assertEqual([(session["summary"], session["id"]) for session in self.listed()],
                         [("show me Paris", ID), ("/go Rome", None)])
        self.assertEqual(self.listed()[0]["assets"], {"a1": [3]})
        self.assertEqual(self.store.read(old.name)[1], {"type": "unreadable", "text": "not json"})
        # The cut-off line is kept aside, and the log ends before it.
        self.assertEqual((self.directory / f"{old.name}.damaged-1").read_text(), '{"time":"2026')
        self.assertTrue(old.read_text().endswith("not json\n"))
        # The old log continues, under its file name.
        self.store.append(old.name, old.name, entry("user", text="and Paris?"))
        self.assertEqual(len(self.store.read(old.name)), 3)
        # A question is a better summary than a /go command.
        self.assertEqual(self.listed()[1]["summary"], "and Paris?")

    def test_the_index_catches_up_after_a_failed_transaction(self):
        file = self.store.append(ID, None, entry("user", text="hi"))
        # The line is written, but its transaction is lost.
        with mock.patch.object(SessionStore, "index"):
            self.store.append(ID, None, entry("asset", action="created", id="a1", version=1))
        self.store.append(ID, None, entry("asset", action="shown", id="a1", version=2))
        self.assertEqual(self.listed()[0]["assets"], {"a1": [1, 2]})
        with self.catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT entries FROM sessions").fetchone()[0], len(self.store.read(file)))

    def test_two_sessions_at_the_same_time(self):
        start = threading.Barrier(2)

        def talk(identifier):
            start.wait()
            for number in range(20):
                self.store.append(identifier, None, entry("answer", text=f"{identifier} {number}"))

        threads = [threading.Thread(target=talk, args=(name,)) for name in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for session in self.listed():
            texts = [item["text"] for item in self.store.read(session["file"])[1:]]
            self.assertEqual(texts, [f"{session['id']} {number}" for number in range(20)])


if __name__ == "__main__":
    unittest.main()
