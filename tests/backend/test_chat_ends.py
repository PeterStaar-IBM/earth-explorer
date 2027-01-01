"""What may run and be saved of an answer: only tools that the model was offered, and nothing of a reply that broke off."""

import asyncio
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
from earth_explorer import models, services, tools
from earth_explorer.permissions import Permissions

CLEAR = {"name": "clear_map", "arguments": "{}"}


def stream(*deltas, reason=None, done=True, extra=()):
    """A streamed reply: its parts, why it ended, and whether the end is marked."""
    chunks = [{"choices": [{"delta": delta}]} for delta in deltas]
    if reason:
        chunks.append({"choices": [{"delta": {}, "finish_reason": reason}]})
    text = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in [*chunks, *extra])
    return httpx.Response(200, text=text + ("data: [DONE]\n\n" if done else ""), headers={"Content-Type": "text/event-stream"})


def whole(message, reason=None):
    """A reply that is not streamed."""
    return httpx.Response(200, json={"choices": [{"message": message, **({"finish_reason": reason} if reason else {})}]})


def calls(*functions):
    return {"tool_calls": [{"index": index, "id": f"call_{index}", "function": function} for index, function in enumerate(functions)]}


class ChatEndsTest(unittest.TestCase):
    URL = "http://models.test/v1"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "config").mkdir()
        (Path(folder.name) / "config" / "models.yaml").write_text(
            f'models:\n  - {{ name: Test, url: "{self.URL}", model: m }}\n')
        self.saved = mock.Mock(return_value=[{"document": "3f0c1a2b_v1"}])
        for patch in (mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": folder.name}), mock.patch.object(models, "save_edits", self.saved)):
            patch.start()
            self.addCleanup(patch.stop)
        self.abilities("tools")
        self.addCleanup(models.known_abilities.pop, (self.URL, "m"), None)
        self.box = tools.Toolbox(mock.Mock(), mock.Mock(), mock.Mock())

    def abilities(self, *modes):
        models.known_abilities[self.URL, "m"] = {"chat": True, "modes": list(modes), "thinking": None}

    def ask(self, *replies):
        """One question, with these replies of the model. Returns the events."""
        left = list(replies)
        self.requests = []

        def answer(request):
            self.requests.append(json.loads(request.content))
            return left.pop(0)

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                return [event async for event in models.chat(client, self.box, "Test", [{"role": "user", "content": "go"}])]

        return asyncio.run(run())

    def edit(self):
        """A change of metadata that waits for the end of the answer."""
        async def rehearse(_box, _arguments, _notify, question, _call_id):
            question.edits.append({"document": "3f0c1a2b_v1"})
            return {}, "Changes 1 document when the answer ends"

        changed = mock.patch.dict(tools.TOOLS, {"edit_document_metadata": replace(tools.TOOLS["edit_document_metadata"], run=rehearse)})
        changed.start()
        self.addCleanup(changed.stop)
        return stream(calls({"name": "edit_document_metadata", "arguments": "{}"}), reason="tool_calls")

    @staticmethod
    def text(events):
        return "".join(event.get("text", "") for event in events)

    # Only what was offered

    def test_a_model_without_tools_can_not_use_one(self):
        self.abilities()
        with mock.patch.object(self.box, "describe", side_effect=AssertionError("looked up")):
            events = self.ask(stream(calls(CLEAR), reason="tool_calls"), stream({"content": "Sorry."}, reason="stop"))
        self.assertNotIn("tools", self.requests[0])
        self.assertFalse(any("clear" in event for event in events))
        [result] = [event["tool_result"] for event in events if "tool_result" in event]
        self.assertFalse(result["ok"])
        self.assertIn("not available", result["content"])
        # The same call of a model that was offered it does clear the map.
        self.abilities("tools")
        events = self.ask(stream(calls(CLEAR), reason="tool_calls"), stream({"content": "Cleared."}, reason="stop"))
        self.assertTrue(any("clear" in event for event in events))

    def test_a_job_that_was_not_offered_does_not_discard_the_edits(self):
        question = tools.Question("Test", None, "x", permissions=Permissions(frozenset({"edit_document_metadata"})))
        question.asked_for(["prepare_analysis_job"])
        self.assertFalse(question.background)

    def test_a_tool_that_is_switched_off_during_the_answer_stops_and_a_new_one_waits(self):
        services.save_setting("tools", "list_jobs", "enabled", False)
        self.box.jobs = SimpleNamespace(list_page=mock.Mock(side_effect=AssertionError("read")))
        original = tools.Toolbox.run

        async def switched(box, *arguments):
            found = await original(box, *arguments)
            box.set_enabled("clear_map", False)
            box.set_enabled("list_jobs", True)
            return found

        with mock.patch.object(tools.Toolbox, "run", switched):
            events = self.ask(stream(calls(CLEAR, CLEAR, {"name": "list_jobs", "arguments": "{}"}), reason="tool_calls"),
                              stream({"content": "Done."}, reason="stop"))
        self.assertEqual([event["tool_result"]["ok"] for event in events if "tool_result" in event], [True, False, False])
        self.assertEqual(sum("clear" in event for event in events), 1)

    # Replies that break off

    def test_a_call_of_an_incomplete_reply_never_runs(self):
        cases = {
            "closed": (stream(calls(CLEAR), done=False), "disconnected"),
            "length": (stream(calls(CLEAR), reason="length"), "length"),
            "filtered": (stream(calls(CLEAR), reason="content_filter"), "content_filter"),
            "whole, length": (whole(calls(CLEAR), "length"), "length"),
            "half of the arguments": (stream(calls({"name": "clear_map", "arguments": '{"a": '})), "unreadable"),
            "half, whole": (whole(calls({"name": "clear_map", "arguments": '{"a": '})), "unreadable"),
            "unknown": (stream(calls(CLEAR), reason="abort"), "abort"),
            "no call": (stream({"content": "I will look."}, reason="tool_calls"), "no_calls"),
            "only usage": (stream(calls(CLEAR), done=False, extra=[{"choices": [], "usage": {"prompt_tokens": 3}}]), "disconnected"),
        }
        for name, (reply, reason) in cases.items():
            with self.subTest(name):
                events = self.ask(reply)
                self.assertFalse(any("clear" in event or "tool" in event for event in events))
                self.assertEqual((events[-1]["status"], events[-1]["reason"]), ("incomplete", reason))
                self.assertIn("This answer is not complete", self.text(events))
                self.assertEqual(sum("messages" in event for event in events), 1)

    def test_edits_are_only_saved_by_a_complete_answer(self):
        half = {"content": "I changed"}
        for reply in (stream(half, done=False), stream(half, reason="length"), stream(half, reason="content_filter"),
                      whole(half, "length"), stream({"refusal": "I can't."}, reason="stop")):
            with self.subTest(reply.text):
                events = self.ask(self.edit(), reply)
                self.saved.assert_not_called()
                self.assertIn("were not saved", self.text(events))
                self.assertIn("Anything else that earlier steps did stays", self.text(events))
                self.assertEqual(events[-1]["status"], "incomplete")
        events = self.ask(self.edit(), stream({"content": "I changed it."}, reason="stop"))
        self.saved.assert_called_once()
        self.assertEqual((events[-1]["status"], self.text(events)), ("complete", "I changed it."))

    def test_good_ends(self):
        for name, reply in {
            "stop": stream({"content": "Hi."}, reason="stop"), "stop, not marked": stream({"content": "Hi."}, reason="stop", done=False),
            "marked only": stream({"content": "Hi."}), "whole": whole({"content": "Hi."}), "whole, stop": whole({"content": "Hi."}, "stop"),
            "usage after the end": stream({"content": "Hi."}, reason="stop", extra=[{"choices": [], "usage": {"prompt_tokens": 3}}]),
        }.items():
            with self.subTest(name):
                events = self.ask(reply)
                self.assertEqual((events[-1]["status"], self.text(events)), ("complete", "Hi."))
        # Ollama ends a tool call with stop, and some servers with no reason.
        for reply in (stream(calls(CLEAR), reason="stop"), stream(calls(CLEAR)), whole(calls(CLEAR), "tool_calls")):
            self.assertTrue(any("clear" in event for event in self.ask(reply, stream({"content": "Hi."}, reason="stop"))))

    def test_a_refusal_is_shown(self):
        events = self.ask(stream({"refusal": "I can't "}, {"refusal": "help."}, reason="stop"))
        self.assertTrue(self.text(events).startswith("I can't help.\n\nThis answer is not complete: the model refused"))

    def test_one_call_that_can_not_be_read_keeps_its_whole_step_from_running(self):
        events = self.ask(stream(calls(CLEAR, {"name": "clear_map", "arguments": "[1]"}), reason="tool_calls"),
                          stream(calls(CLEAR), reason="tool_calls"), stream({"content": "Cleared."}, reason="stop"))
        # The model hears it, and can send them again.
        self.assertEqual([event["tool_result"]["ok"] for event in events if "tool_result" in event], [False, False, True])
        self.assertEqual(sum("clear" in event for event in events), 1)
        self.assertEqual(events[-1]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
