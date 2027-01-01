"""How much fits in one request (model_limits.py): what is set and measured, the estimate, and what really goes to a server."""

import asyncio
import json
import unittest
from unittest import mock

import httpx
import test_chat_ends
from test_chat_ends import CLEAR, calls, stream

from earth_explorer import model_limits, models
from earth_explorer.model_limits import IMAGE_TOKENS, Limits, Loaded, Meter, Size, budget, size_of, text_tokens
from earth_explorer.settings import AppError

USAGE = {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 5}}


class BudgetTest(unittest.TestCase):
    def test_the_estimate(self):
        self.assertEqual([text_tokens(text) for text in ("", "abc", "abcd", "塔里木", "1234", "1.5", "a b")], [0, 1, 2, 3, 4, 3, 1])
        image = {"role": "user", "content": [{"type": "text", "text": "abc"}, {"type": "image_url", "image_url": {"url": "data:" + "x" * 90_000}}]}
        self.assertEqual(size_of([image]), Size(5, 1))
        call = {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "function": {"name": "f", "arguments": "{}" * 300}}]}
        self.assertGreater(size_of([call]).text, 200)
        self.assertGreater(size_of([], [{"function": {"description": "x" * 300}}]).text, 100)

    def test_exact_fit_one_over_and_what_can_not_fit(self):
        limits = Limits(configured=10_000)
        # 10,000 with 1,000 free and 1,024 for the answer leaves 7,976.
        self.assertEqual([budget(limits, Size(text)).state for text in (7_976, 7_977, 17_952, 17_954)], ["fits", "tight", "tight", "too_large"])
        # An image counts for a fixed number.
        self.assertEqual(budget(limits, Size(7_976 - IMAGE_TOKENS, 1)).state, "fits")
        self.assertEqual(budget(limits, Size(7_977 - IMAGE_TOKENS, 1)).state, "tight")
        # What a server counted makes both bounds closer.
        self.assertEqual([budget(limits, Size(10_000), each).state for each in (0.7, 1.0)], ["fits", "too_large"])

    def test_what_is_sent_as_the_most_to_write(self):
        def output(limits, *caps, text=1_000, needed=None):
            return budget(limits, Size(text), caps=caps, needed=needed).output

        # Nobody says anything: nothing is sent, as before.
        self.assertIsNone(output(Limits()))
        self.assertEqual(output(Limits(output=500)), 500)
        # An agent can only lower it.
        self.assertEqual([output(Limits(output=500), cap) for cap in (200, 900, None)], [200, 500, 500])
        # What is left of the context bounds it, and it is never zero.
        self.assertEqual(output(Limits(configured=10_000, output=9_000)), 8_000)
        self.assertEqual(output(Limits(configured=1_000, output=9_000), text=900), 125)
        # Only a context that is loaded here gives a number by itself: elsewhere the model may have a lower limit that nobody told us.
        self.assertIsNone(output(Limits(configured=10_000)))
        self.assertEqual(output(Limits(loaded=10_000)), 8_000)
        # A step with a fixed form gets all that it needs, or does not run.
        self.assertEqual(output(Limits(output=9_000), needed=4_000), 4_000)
        short = budget(Limits(output=3_999), Size(10), needed=4_000)
        self.assertEqual((short.state, short.possible), ("no_output", False))
        self.assertIn("needs room to write 4,000 tokens, but M may write at most 3,999", short.problem("“Reading”", "M"))
        self.assertIn("of a context of 5,000", budget(Limits(configured=5_000), Size(9_000), needed=4_000).problem("“Reading”", "M"))

    def test_the_smallest_known_context_counts(self):
        both = Limits(configured=32_000)
        self.assertEqual([both.with_loaded(each).context for each in (Loaded(True, 8_000), Loaded(True, 64_000), Loaded(True), None)],
                         [8_000, 32_000, 32_000, 32_000])

    def test_the_count_of_a_server_corrects_the_estimate_within_bounds(self):
        meter = Meter()
        for usage in (None, {}, {"prompt_tokens": "9"}, {"prompt_tokens": True}, {"prompt_tokens": 0}):
            meter.add("m", Size(1_000), usage)
        meter.add("m", Size(1_000, images=1), {"prompt_tokens": 5_000})
        meter.add("m", Size(20), {"prompt_tokens": 50})
        self.assertIsNone(meter.correction("m"))
        for counted in (700, 800, 750):
            meter.add("m", Size(1_000), {"prompt_tokens": counted})
        self.assertEqual((meter.correction("m"), meter.correction("other")), (0.8, None))
        meter.add("m", Size(1_000), {"prompt_tokens": 90_000})
        self.assertEqual(meter.correction("m"), 3.0)


class LoadedTest(unittest.TestCase):
    def test_ollama(self):
        running = {"models": [{"name": "small:latest", "context_length": 8192}, {"name": "old"}]}
        self.assertEqual(models.loaded_in_ollama(running, "small"), Loaded(True, 8192))
        self.assertIsNone(models.loaded_in_ollama(running, "old").context)
        self.assertIn("does not say", models.loaded_in_ollama(running, "old").note)
        for payload in (None, [], {"models": None}, {"models": ["small"]}, {"models": []}):
            self.assertEqual(models.loaded_in_ollama(payload, "small"), Loaded())

    def test_lm_studio(self):
        def read(*contexts):
            found = [{"id": f"m:{n}", "config": {"context_length": each}} for n, each in enumerate(contexts)]
            return models.loaded_in_studio({"models": [{"key": "other"}, {"key": "m", "max_context_length": 131072, "loaded_instances": found}]}, "m")

        self.assertEqual(read(), Loaded())
        self.assertEqual(read(24_000), Loaded(True, 24_000))
        self.assertEqual(read(8_000, 8_000), Loaded(True, 8_000))
        # Nobody says which one answers, so none is guessed.
        self.assertEqual((read(8_000, 24_000).context, "more than once" in read(8_000, 24_000).note), (None, True))
        self.assertIn("does not say", read(None).note)
        self.assertEqual(models.loaded_in_studio(None, "m"), Loaded())

    def test_what_was_known_goes_when_a_model_is_unloaded_or_its_server_is_gone(self):
        server = models.Server("Ollama", "http://127.0.0.1:1/v1", None)
        models.ollama_servers.add(server.url)
        self.addCleanup(models.ollama_servers.discard, server.url)
        self.addCleanup(models.loaded_models.pop, (server.url, "m"), None)

        def read(payload):
            with mock.patch.object(models, "fetch_json", mock.AsyncMock(return_value=payload)):
                asyncio.run(models.read_loaded(None, server, "m"))
            return models.limits_of({}, server, "m", "Ollama/m").context

        loaded = {"models": [{"name": "m", "context_length": 4096}]}
        self.assertEqual([read(loaded), read({"models": []}), read(loaded), read(None)], [4096, None, 4096, None])


class FileTest(test_chat_ends.ChatEndsTest):
    """The settings in models.yaml, and the requests that follow from them."""
    SERVER = "# Mine\nmodels:\n  - name: Test  # a name\n    url: http://models.test/v1\n    model: m\n"

    def write(self, text):
        models.models_file().write_text(text)

    def document(self):
        return models.read_document()[1]

    def limits(self, name):
        servers = models.parse_document(self.document())[0]
        return models.limits_of(self.document(), *models.resolve(servers, name), name)

    def test_a_model_goes_before_its_server(self):
        self.write("models:\n  - { name: Lab, url: 'http://lab.test/v1', contextWindow: 32000, maxTokens: 4000 }\n"
                   "  - { name: Open, url: 'https://api.openai.com/v1' }\n"
                   "limits:\n  Lab/a: { contextWindow: 8000 }\n  Lab/b: { maxTokens: 9000 }\n")
        self.assertEqual([(each.context, each.output) for each in map(self.limits, ("Lab/a", "Lab/b", "Lab/c"))],
                         [(8000, 4000), (32000, 9000), (32000, 4000)])
        self.assertEqual([self.limits(name).field for name in ("Lab/a", "Open/x")], ["max_tokens", "max_completion_tokens"])

    def test_limits_are_saved_renamed_and_removed_with_their_server(self):
        self.write(self.SERVER + "  - { name: Lab, url: 'http://lab.test/v1' }\n")
        models.set_limits("Lab/a", {"contextWindow": 8000, "maxTokens": 500})
        models.set_limits("Lab/a", {"maxTokens": None})
        models.save_server("Test", {"name": "Test", "url": "http://models.test/v1", "model": "m", "contextWindow": 9000, "maxTokensField": "max_completion_tokens"})
        text = models.models_file().read_text()
        for kept in ("# Mine", "# a name", "contextWindow: 9000"):
            self.assertIn(kept, text)
        self.assertEqual((self.limits("Test").context, self.limits("Test").field, self.limits("Lab/a").context), (9000, "max_completion_tokens", 8000))
        models.save_server("Lab", {"name": "Lab 2", "url": "http://lab.test/v1", "model": ""})
        self.assertEqual(self.document()["limits"], {"Lab 2/a": {"contextWindow": 8000}})
        # Taking a limit of a server away.
        models.save_server("Test", {"name": "Test", "url": "http://models.test/v1", "model": "m", "contextWindow": None, "maxTokensField": None})
        self.assertEqual(self.limits("Test"), Limits())
        models.remove_server("Lab 2")
        self.assertNotIn("limits", self.document())

    def test_wrong_limits_are_said_and_not_saved(self):
        for value in ("true", "0", "-1", "1.5", "'8000'", "[1]"):
            for where in (f"    contextWindow: {value}\n", f"limits: {{ Test: {{ maxTokens: {value} }} }}\n"):
                self.write(self.SERVER + where)
                with self.subTest(where), self.assertRaisesRegex(AppError, "whole number above 0"):
                    self.limits("Test")
        self.write(self.SERVER + "    maxTokensField: tokens\n")
        with self.assertRaisesRegex(AppError, "max_tokens or max_completion_tokens"):
            self.limits("Test")
        self.write(self.SERVER)
        for values in ({"contextWindow": True}, {"contextWindow": 0}, {"other": 1}, None):
            with self.assertRaises(AppError):
                models.set_limits("Test", values)
        with self.assertRaisesRegex(AppError, "whole number"):
            models.save_server("Test", {"name": "Test", "url": "http://models.test/v1", "model": "m", "maxTokens": 0})
        with self.assertRaisesRegex(AppError, "no longer available"):
            models.set_limits("Gone", {"contextWindow": 1})
        self.assertEqual(models.models_file().read_text(), self.SERVER)

    # Requests

    def test_the_limit_goes_in_one_field_and_the_context_stays_here(self):
        for field in model_limits.OUTPUT_FIELDS:
            self.write(self.SERVER + f"    contextWindow: 200000\n    maxTokens: 3000\n    maxTokensField: {field}\n")
            self.ask(stream({"content": "Hi."}, reason="stop"))
            [body] = self.requests
            self.assertEqual({name: body.get(name) for name in model_limits.OUTPUT_FIELDS},
                             {name: 3000 if name == field else None for name in model_limits.OUTPUT_FIELDS})
            self.assertNotIn("contextWindow", body)
        self.write(self.SERVER)
        self.ask(stream({"content": "Hi."}, reason="stop"))
        self.assertFalse(set(model_limits.OUTPUT_FIELDS) & set(self.requests[0]))

    def test_the_count_comes_after_the_end_and_corrects_the_next_estimate(self):
        self.write(self.SERVER + "    contextWindow: 200000\n")
        events = self.ask(stream({"content": "Hi."}, reason="stop", extra=[USAGE]))
        self.assertEqual(self.requests[0]["stream_options"], {"include_usage": True})
        self.assertEqual(events[-1]["status"], "complete")
        [request] = [event["trace"] for event in events if event.get("trace", {}).get("type") == "model_request"]
        [response] = [event["trace"] for event in events if event.get("trace", {}).get("type") == "model_response"]
        # What is estimated and what was counted stay apart in the log.
        self.assertEqual((response["usage"], request["budget"]["state"]), (USAGE["usage"], "fits"))
        [again] = [event["trace"] for event in self.ask(stream({"content": "Hi."}, reason="stop")) if event.get("trace", {}).get("type") == "model_request"]
        self.assertLess(again["budget"]["estimated_input"], request["budget"]["estimated_input"])

    def test_a_server_that_does_not_know_the_option_is_asked_once_more_and_then_never_again(self):
        self.write(self.SERVER + "    parallel: 3\n")
        refusal = httpx.Response(400, json={"error": {"message": "Unrecognized request argument supplied: stream_options"}})
        events = self.ask(refusal, stream(calls(CLEAR), reason="tool_calls"), stream({"content": "Done it."}, reason="stop"))
        self.assertEqual(["stream_options" in body for body in self.requests], [True, False, False])
        self.assertEqual((self.text(events), sum("clear" in event for event in events)), ("Done it.", 1))
        self.ask(stream({"content": "Hi."}, reason="stop"))
        self.assertNotIn("stream_options", self.requests[0])
        # A server with other settings is asked again.
        self.write(self.SERVER + "    parallel: 4\n")
        self.ask(stream({"content": "Hi."}, reason="stop"))
        self.assertIn("stream_options", self.requests[0])

    def test_no_other_failure_is_sent_again(self):
        self.write(self.SERVER + "    parallel: 5\n")
        for status, text in ((401, "stream_options"), (429, "stream_options"), (500, "stream_options"), (400, "The context is too long")):
            with self.subTest(status), self.assertRaises(models.ModelError):
                self.ask(httpx.Response(status, json={"error": {"message": text}}))
            self.assertEqual(len(self.requests), 1)
        events = self.ask(stream({"content": "Half"}, done=False))
        self.assertEqual((len(self.requests), events[-1]["status"]), (1, "incomplete"))

    def chat(self, earlier, *replies, question="and now?"):
        left = list(replies)
        self.requests = []

        def answer(request):
            self.requests.append(json.loads(request.content))
            return left.pop(0)

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                return [event async for event in models.chat(client, self.box, "Test", [{"role": "user", "content": question}], earlier=earlier)]

        return asyncio.run(run())

    def turns(self, count, size):
        def turn(number):
            messages = [{"role": "assistant", "content": "", "tool_calls": [{"id": f"c{number}", "type": "function", "function": CLEAR}]},
                        {"role": "tool", "tool_call_id": f"c{number}", "content": json.dumps({"cleared": "x" * size})},
                        {"role": "assistant", "content": f"Answer {number}"}]
            return {"agent": "general", "destination": "models.test:80", "status": "complete", "question": f"Question {number}",
                    "answer": f"Answer {number}", "references": [], "messages": messages}
        return [turn(number) for number in range(count)]

    def whole_pairs(self, messages):
        asked = [call["id"] for message in messages for call in message.get("tool_calls", ())]
        self.assertEqual(asked, [message["tool_call_id"] for message in messages if message["role"] == "tool"])

    def test_the_oldest_questions_go_first_each_with_all_its_steps(self):
        self.write(self.SERVER + "    contextWindow: 32000\n")
        events = self.chat(self.turns(8, 9_000), stream({"content": "Yes."}, reason="stop"))
        sent = self.requests[0]["messages"]
        questions = [message["content"] for message in sent if message["role"] == "user"]
        self.assertTrue(1 < len(questions) < 9, questions)
        self.assertEqual(questions, [f"Question {number}" for number in range(9 - len(questions), 8)] + ["and now?"])
        self.whole_pairs(sent)
        [left_out] = [event["trace"] for event in events if event.get("trace", {}).get("type") == "history"]
        self.assertEqual(left_out["left_out"] + left_out["kept"], 8)
        # The new turn is only this question: nothing of the earlier ones is in it or lost from it.
        self.assertEqual([message["content"] for message in events[-1]["messages"]], ["Yes."])
        # A model whose limit nobody knows gets everything, as before.
        self.write(self.SERVER)
        self.chat(self.turns(8, 9_000), stream({"content": "Yes."}, reason="stop"))
        self.assertEqual(sum(message["role"] == "user" for message in self.requests[0]["messages"]), 9)

    def test_a_long_result_makes_room_before_the_next_step_or_ends_the_answer(self):
        self.write(self.SERVER + "    contextWindow: 32000\n")
        for size, requests, status in ((30_000, 2, "complete"), (190_000, 1, "incomplete")):
            async def long(_box, _arguments, notify, size=size):
                notify({"clear": True})
                return {"text": "y" * size}, "Long"

            tool = models.TOOLS["clear_map"]
            with self.subTest(size), mock.patch.dict(models.TOOLS, {"clear_map": test_chat_ends.replace(tool, run=long)}):
                events = self.chat(self.turns(2, 9_000), stream(calls(CLEAR), reason="tool_calls"), stream({"content": "Yes."}, reason="stop"))
            self.assertEqual((len(self.requests), events[-1]["status"]), (requests, status))
            for body in self.requests:
                self.whole_pairs(body["messages"])
            self.assertEqual(self.requests[-1]["messages"][0]["role"], "system")
        self.assertEqual(events[-1]["reason"], "context")
        self.assertIn("no longer fits in the context", self.text(events))

    def test_a_question_that_can_not_fit_is_not_sent(self):
        self.write(self.SERVER + "    contextWindow: 2000\n")
        with self.assertRaisesRegex(models.ModelError, r"too long for Test: it takes at least [\d,]+ tokens, and 250 for the answer, of a context of 2,000"):
            self.chat([])
        self.assertEqual(self.requests, [])


for name in [name for name in dir(test_chat_ends.ChatEndsTest) if name.startswith("test_")]:
    # Only its setup and its helpers are used here.
    setattr(FileTest, name, None)
del name


if __name__ == "__main__":
    unittest.main()
