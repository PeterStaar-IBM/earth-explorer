"""The session of each document in an analysis job: one file by its UUID, with every request and answer
(job_sessions.py)."""

import json
import unittest
from unittest import mock
from uuid import UUID

import httpx

from earth_explorer import job_sessions, paths
from earth_explorer.settings import AppError
from test_analysis_jobs import AnalysisTest, until


class SessionTest(AnalysisTest):
    def sessions(self, number):
        """The entries of each document that has a session, by its title."""
        with self.catalogue.reading() as db:
            ids = [row[0] for row in db.execute("SELECT operation_id FROM job_items WHERE job_no = ? ORDER BY ordinal", (number,))]
            shown = self.analysis.describe_items(db, number, list(range(1, len(ids) + 1)))
            found = {}
            for ordinal, each in enumerate(ids, 1):
                if "session" in shown[ordinal]:
                    self.assertEqual(shown[ordinal]["session"], each)
                    session = job_sessions.read(db, each)
                    found[session["title"]] = session
        return found

    def types(self, session):
        return [entry["type"] for entry in session["entries"]]

    def test_every_request_and_answer_is_in_the_file_of_its_document(self):
        papers = self.collection(self.add("One", "First words.", "Second words."), self.add("Two", "Other words."))
        self.server.next = ["<think>Hm.</think>{\"length\": 7}"]
        number = self.begin({"collection_id": papers})
        self.assertEqual(self.jobs.wait(number), "done")
        found = self.sessions(number)
        self.assertEqual(set(found), {"One", "Two"})
        one, job = found["One"], self.jobs.read(number)
        self.assertEqual(self.types(one), ["session", "attempt", *["step", "request", "answer", "check", "step_result"] * 2, "finished"])
        first = one["entries"][0]
        self.assertEqual((first["id"], first["job"], first["title"], first["operation"]), (one["id"], job["id"], "One", "measure"))
        self.assertEqual(str(UUID(one["id"])), one["id"])
        self.assertEqual(one["file"], f"sessions/jobs/{job['id']}/{one['id']}.jsonl")
        path = paths.home() / one["file"]
        self.assertEqual((path.stat().st_mode & 0o777, path.parent.stat().st_mode & 0o777), (0o600, 0o700))
        # What was sent, word for word, and what came back, with its thinking.
        asked = [entry["body"] for entry in one["entries"] if entry["type"] == "request"]
        sent = [body for _, body in self.server.requests if "Other" not in body["messages"][0]["content"]]
        self.assertEqual(asked, sent)
        texts = [entry["text"] for session in found.values() for entry in session["entries"] if entry["type"] == "answer"]
        self.assertIn("<think>Hm.</think>{\"length\": 7}", texts)
        self.assertEqual((one["entries"][-1]["state"], one["entries"][4]["input_tokens"]), ("done", 11))
        everything = "".join(each.read_text() for each in (paths.sessions_dir() / "jobs").rglob("*.jsonl"))
        self.assertNotIn("sk-secret", everything)
        self.assertNotIn("models.example.org", everything)

    def test_answers_that_were_refused_and_errors_are_there_too(self):
        paper = self.add("One", "First words.")
        self.server.next = [httpx.Response(500, text="Broken, with key sk-secret inside"), "no JSON", '{"length": 3}']
        number = self.begin({"documents": [paper]})
        self.assertEqual(self.jobs.wait(number), "done")
        session = self.sessions(number)["One"]
        self.assertEqual(self.types(session), [
            "session", "attempt", "step", "request", "no_answer", "finished",
            "attempt", "step", "request", "answer", "check", "request", "answer", "check", "step_result", "finished"])
        entries = session["entries"]
        self.assertEqual((entries[4]["status"], entries[4]["code"], entries[4]["body"]), (500, "server_error", "Broken, with key [key] inside"))
        self.assertEqual(entries[5]["state"], "again")
        self.assertEqual((entries[9]["text"], entries[10]["usable"], entries[10]["reason"]), ("no JSON", False, "Answer with JSON only."))
        self.assertTrue(entries[11]["repair"])
        self.assertEqual([message["role"] for message in entries[11]["body"]["messages"]], ["user", "assistant", "user"])

    def test_stop_and_resume_go_on_in_the_same_file(self):
        paper = self.add("One", "First words.")
        self.server.open.clear()
        number = self.begin({"documents": [paper]})
        until(lambda: self.server.active)
        self.jobs.stop(number)
        until(lambda: not self.jobs.running)
        before = self.sessions(number)["One"]
        self.assertEqual(self.types(before)[-2:], ["no_answer", "finished"])
        self.assertEqual((before["entries"][-2]["code"], before["entries"][-1]["state"]), ("stopped", "stopped"))
        # The app stopped in the middle of a line: only this line is lost.
        with (paths.home() / before["file"]).open("a") as file:
            file.write('{"type": "answ')
        self.server.open.set()
        self.jobs.resume(number)
        self.assertEqual(self.jobs.wait(number), "done")
        after = self.sessions(number)["One"]
        self.assertEqual((after["id"], after["entries"][:len(before["entries"])]), (before["id"], before["entries"]))
        self.assertEqual(self.types(after)[len(before["entries"]):][:2], ["unreadable", "attempt"])
        self.assertEqual(after["entries"][-1]["state"], "done")

    def test_a_session_that_can_not_be_written_does_not_stop_the_job(self):
        paper = self.add("One", "First words.")
        paths.sessions_dir().mkdir(parents=True, exist_ok=True)
        (paths.sessions_dir() / "jobs").write_text("in the way")
        number = self.begin({"documents": [paper]})
        self.assertEqual(self.jobs.wait(number), "done")
        self.assertEqual(self.sessions(number), {})

    def test_a_client_that_can_not_be_made_fails_the_document_and_the_job_ends(self):
        paper = self.add("One", "First words.")
        self.jobs.client = None
        with mock.patch.object(httpx, "AsyncClient", side_effect=OSError("no certificates")):
            number = self.begin({"documents": [paper]})
            self.assertEqual(self.jobs.wait(number, seconds=5), "failed")

    def test_only_the_id_of_a_session_opens_one(self):
        with self.catalogue.reading() as db:
            for wanted in ("../../config/models.yaml", "", "x" * 36, "00000000-0000-4000-8000-000000000000"):
                with self.subTest(wanted), self.assertRaisesRegex(AppError, "no session"):
                    job_sessions.read(db, wanted)

    def test_a_key_is_taken_out(self):
        text = job_sessions.without_key("abc-123456 and sk-live_12345678901", {"Authorization": "Bearer abc-123456"})
        self.assertEqual(text, "[key] and [key]")
        self.assertEqual(json.loads(json.dumps(text)), text)


if __name__ == "__main__":
    unittest.main()
