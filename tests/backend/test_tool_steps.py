"""An answer has at most tool_steps steps with tools; one that reaches them says so, never an empty "Done."."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx
from earth_explorer import models
from earth_explorer.permissions import Permissions


class Toolbox:
    def permissions(self, *_grant, **_options):
        return Permissions(frozenset({"read_document"}))

    def refusal(self, *_call):
        return None

    def definitions(self, _allowed):
        return [{"type": "function", "function": {"name": "read_document", "parameters": {"type": "object"}}}]

    def describe(self, _name, _arguments):
        return "Read document", "part 1"

    async def run(self, _name, _arguments, _notify, _question, _call_id):
        return json.dumps({"part": 1, "text": "…"}), "Part 1", True, None


class ToolStepsTest(unittest.TestCase):
    URL = "http://models.test/v1"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        (home / "config").mkdir()
        self.models_file = home / "config" / "models.yaml"
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(home)})
        environment.start()
        self.addCleanup(environment.stop)
        models.known_abilities[self.URL, "m"] = {"chat": True, "modes": ["tools"], "thinking": None}
        self.addCleanup(models.known_abilities.pop, (self.URL, "m"), None)

    def ask(self, settings, last_reply):
        """A model that calls a tool at every step, also when asked not to, as some do in Ollama. At the last
        step (tool_choice none) it may write last_reply too."""
        self.models_file.write_text(f'{settings}models:\n  - {{ name: Test, url: "{self.URL}", model: m }}\n')
        requests = []

        def answer(request):
            body = json.loads(request.content)
            requests.append(body)
            deltas = [{"tool_calls": [{"index": 0, "id": f"call_{len(requests)}", "function": {
                "name": "read_document", "arguments": "{}"}}]}]
            if body.get("tool_choice") == "none" and last_reply:
                deltas.insert(0, {"content": last_reply})
            text = "".join(f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n" for delta in deltas)
            return httpx.Response(200, text=f"{text}data: [DONE]\n\n", headers={"Content-Type": "text/event-stream"})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                return [event async for event in models.chat(
                    client, Toolbox(), "Test", [{"role": "user", "content": "read all of it"}])]

        return requests, asyncio.run(run())

    def test_the_answer_says_it_stopped_and_offers_to_go_on(self):
        requests, events = self.ask("tool_steps: 3\n", "")
        self.assertEqual(len(requests), 3)
        self.assertEqual([body.get("tool_choice") for body in requests], [None, None, "none"])
        # Two tools ran; the third call came at the last step, and did not.
        self.assertEqual(sum("tool_result" in event for event in events), 2)
        text = "".join(event.get("text", "") for event in events)
        self.assertEqual(text, models.stopped_note(3))
        self.assertNotIn("Done.", text)
        self.assertIn({"stopped": {"steps": 3}}, events)
        self.assertIn("stopped", [event["trace"]["type"] for event in events if "trace" in event])
        # The kept conversation ends with the note, without the call that did not run.
        last = events[-1]["messages"][-1]
        self.assertEqual(last, {"role": "assistant", "content": models.stopped_note(3)})

    def test_text_at_the_last_step_comes_before_the_note(self):
        _, events = self.ask("tool_steps: 2\n", "I read parts 1 and 2.")
        text = "".join(event.get("text", "") for event in events)
        self.assertEqual(text, f"I read parts 1 and 2.\n\n{models.stopped_note(2)}")

    def test_the_default_is_100_steps(self):
        self.assertEqual(models.TOOL_STEPS, 100)
        requests, events = self.ask("", "")
        self.assertEqual(len(requests), 100)
        self.assertIn({"stopped": {"steps": 100}}, events)

    def test_tool_steps_must_be_a_whole_number_in_range(self):
        for wrong in ("0", "1001", "ten", "2.5"):
            with self.subTest(wrong=wrong), self.assertRaises(models.ModelError):
                self.ask(f"tool_steps: {wrong}\n", "")

    def test_an_answer_before_the_limit_has_no_note(self):
        self.models_file.write_text(f'models:\n  - {{ name: Test, url: "{self.URL}", model: m }}\n')

        def answer(_request):
            delta = {"content": "Hello."}
            return httpx.Response(200, text=f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\ndata: [DONE]\n\n",
                                  headers={"Content-Type": "text/event-stream"})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                return [event async for event in models.chat(client, Toolbox(), "Test", [{"role": "user", "content": "hi"}])]

        events = asyncio.run(run())
        self.assertEqual("".join(event.get("text", "") for event in events), "Hello.")
        self.assertFalse(any("stopped" in event for event in events))


if __name__ == "__main__":
    unittest.main()
