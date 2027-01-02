"""Pictures of documents for models that can see images: the [Picture N] lines of the text, read_document with
picture, and the image message in the chat, which the conversation that the app keeps replaces with text."""

import asyncio
import json
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import shutil
from types import SimpleNamespace

import httpx
from earth_explorer import models, paths
from earth_explorer.assets import AssetStore, reference
from earth_explorer.documents import DocumentError, Library
from earth_explorer.main import document_picture
from earth_explorer.permissions import Permissions
from earth_explorer.settings import AppError

IMAGE = "data:image/png;base64,iVBORw0KGgo="


def paper(path: Path) -> Path:
    """A DCLX with a captioned map, a picture without a caption, and a large photo."""
    from docling_core.types.doc import DocItemLabel, DoclingDocument, ImageRef
    from PIL import Image

    document = DoclingDocument(name="paper")
    document.add_title("Survey of the Tarim Basin")
    document.add_text(label=DocItemLabel.TEXT, text="The survey area is shown in Figure 1.")
    caption = document.add_text(label=DocItemLabel.CAPTION, text="Figure 1: Location map of the survey.")
    document.add_picture(image=ImageRef.from_pil(Image.new("RGB", (300, 200), "red"), dpi=72), caption=caption)
    document.add_picture(image=ImageRef.from_pil(Image.new("RGB", (40, 40), "blue"), dpi=72))
    noise = random.Random(1).randbytes(2400 * 1200 * 3)
    document.add_picture(image=ImageRef.from_pil(Image.frombytes("RGB", (2400, 1200), noise), dpi=72))
    document.add_text(label=DocItemLabel.TEXT, text="The end.")
    target = path / "paper.dclx"
    document.save_as_doclang_archive(target)
    return target


class PictureTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_the_text_names_each_picture_and_a_picture_can_be_read(self):
        library = Library()
        path = paper(self.root)
        text = library.text(path)
        self.assertEqual([line for line in text.splitlines() if line.startswith("[Picture")],
                         ["[Picture 1: Figure 1: Location map of the survey.]", "[Picture 2]", "[Picture 3]"])
        # The caption is in the picture line only.
        self.assertEqual(text.count("Location map"), 1)
        first = library.picture(path, 1)
        self.assertEqual((first["caption"], first["width"], first["height"]), ("Figure 1: Location map of the survey.", 300, 200))
        self.assertTrue(first["image"].startswith("data:image/png;base64,"))
        # A large photo gets smaller, and a JPEG.
        large = library.picture(path, 3)
        self.assertEqual((large["width"], large["height"]), (1600, 800))
        self.assertTrue(large["image"].startswith("data:image/jpeg;base64,"))
        with self.assertRaisesRegex(DocumentError, "There is no picture 4. This document has 3 pictures."):
            library.picture(path, 4)

    def test_the_chat_reads_a_picture_from_the_library(self):
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.root / "home")})
        environment.start()
        self.addCleanup(environment.stop)
        paths.prepare()
        assets = AssetStore()
        self.addCleanup(assets.close)
        made = paper(self.root)

        def convert(target):
            shutil.copy(made, target)
            return {"title": "Survey", "texts": 3, "tables": 0, "format": "pdf", "original_sha256": "ab" * 32,
                    "original_bytes": 1}

        origin = {"type": "web", "key": "web:https://example.org/survey", "url": "https://example.org/survey"}
        asset, version = assets.add_document(origin, "", convert)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(assets=assets, toolbox=SimpleNamespace(library=Library()))))
        ask = lambda number: asyncio.run(document_picture(request, {"reference": reference(asset, version), "number": number}))
        found = ask(1)["result"]
        self.assertEqual((found["caption"], found["width"]), ("Figure 1: Location map of the survey.", 300))
        self.assertTrue(found["image"].startswith("data:image/png;base64,"))
        with self.assertRaisesRegex(AppError, "Give the number of a picture"):
            ask("1")
        with self.assertRaisesRegex(DocumentError, "There is no picture 9"):
            ask(9)


class FakeToolbox:
    """A read_document that gives a picture."""

    def permissions(self, *_grant, **_options):
        return Permissions(frozenset({"read_document"}))

    def refusal(self, *_call):
        return None

    def definitions(self, _allowed):
        return [{"type": "function", "function": {"name": "read_document", "parameters": {"type": "object"}}}]

    def describe(self, _name, _arguments):
        return "Read document", "picture 1 of Survey of the Tarim Basin"

    async def run(self, _name, _arguments, _notify, _question, _call_id):
        return json.dumps({"picture": 1, "caption": "Figure 1: Location map."}), "Picture 1", True, IMAGE


class ChatTest(unittest.TestCase):
    URL = "http://models.test/v1"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        (home / "config").mkdir()
        self.models_file = home / "config" / "models.yaml"
        self.write_models("")
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(models.known_abilities.pop, (self.URL, "m"), None)
        self.addCleanup(models.known_sight.pop, (self.URL, "m"), None)
        # How the server answers an image when nobody says whether the model sees it: as one that takes none.
        self.look = lambda body: httpx.Response(400, json={"error": "no images"})
        self.tests = []

    def write_models(self, settings):
        self.models_file.write_text(f'models:\n  - {{ name: Test, url: "{self.URL}", model: m{settings} }}\n')

    def ask(self, modes):
        """One question: the model asks for a picture, then answers. Returns the requests, the kept messages and
        the session log entries of the requests. modes None: the server does not say what the model can do."""
        if modes is None:
            models.known_abilities.pop((self.URL, "m"), None)
        else:
            models.known_abilities[self.URL, "m"] = {"chat": True, "modes": modes, "thinking": None}
        requests = []

        def answer(request):
            body = json.loads(request.content)
            if not body["stream"]:
                self.tests.append(body)
                return self.look(body)
            requests.append(body)
            delta = ({"tool_calls": [{"index": 0, "id": "call_1", "function": {
                "name": "read_document", "arguments": '{"document": "3f0c1a2b_v1", "picture": 1}'}}]}
                if len(requests) == 1 else {"content": "A map of the survey area."})
            return httpx.Response(200, text=f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\ndata: [DONE]\n\n",
                                  headers={"Content-Type": "text/event-stream"})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                return [event async for event in models.chat(
                    client, FakeToolbox(), "Test", [{"role": "user", "content": "what does figure 1 show?"}])]

        events = asyncio.run(run())
        traced = [event["trace"]["body"] for event in events if event.get("trace", {}).get("type") == "model_request"]
        self.results = [event["tool_result"] for event in events if "tool_result" in event]
        return requests, events[-1]["messages"], traced

    def test_a_model_that_sees_images_gets_the_picture(self):
        requests, kept, traced = self.ask(["tools", "vision"])
        sent = requests[1]["messages"]
        self.assertEqual(json.loads(sent[-2]["content"])["note"], "The image follows in the next message.")
        self.assertEqual(sent[-1], {"role": "user", "content": [
            {"type": "text", "text": "The image of picture 1 of Survey of the Tarim Basin:"},
            {"type": "image_url", "image_url": {"url": IMAGE}},
        ]})
        # The conversation that the app keeps, and the session log, have no image.
        self.assertEqual(kept[2], {"role": "user", "content": "The app showed picture 1 of Survey of the Tarim Basin. "
                                                              "Use the tool again to see it again."})
        self.assertTrue(all(isinstance(message["content"], str) for message in kept))
        # The chat shows the picture that the model saw.
        self.assertTrue(self.results[0]["shown"])
        self.assertEqual(traced[1]["messages"][-1]["content"][1]["image_url"]["url"],
                         f"{IMAGE[:30]}… ({len(IMAGE):,} characters)")

    def test_a_model_that_does_not_see_images_gets_a_note(self):
        requests, kept, _ = self.ask(["tools"])
        sent = requests[1]["messages"]
        self.assertEqual(sent[-1]["role"], "tool")
        self.assertEqual(json.loads(sent[-1]["content"])["note"],
                         "This model can't see images, so only the caption and the size are given.")
        self.assertNotIn(IMAGE, json.dumps(kept))
        self.assertNotIn("shown", self.results[0])

    def test_vision_in_models_yaml_for_a_server_that_does_not_say(self):
        # An OpenAI-compatible server lists no modes: without the setting, no image is sent.
        requests, _, _ = self.ask(None)
        self.assertEqual(requests[1]["messages"][-1]["role"], "tool")
        for setting in (", vision: true", ", vision: [m]"):
            self.write_models(setting)
            requests, _, _ = self.ask(None)
            self.assertEqual(requests[1]["messages"][-1]["content"][1]["type"], "image_url")
        self.write_models(", vision: [other]")
        requests, _, _ = self.ask(None)
        self.assertEqual(requests[1]["messages"][-1]["role"], "tool")

    def test_a_model_that_nobody_knows_reads_a_number_first(self):
        says = lambda text: httpx.Response(200, json={"choices": [{"message": {"content": text}}]})  # noqa: E731
        with mock.patch("earth_explorer.describe_pictures.test_image", lambda digits: {"image": f"data:image/png;base64,{digits}"}):
            self.look = lambda body: says(f"It is {body['messages'][0]['content'][1]['image_url']['url'][-4:]}.")
            for _ in range(2):  # Once is enough.
                requests, _, _ = self.ask(None)
                self.assertEqual(requests[1]["messages"][-1]["content"][1]["type"], "image_url")
            self.assertEqual(len(self.tests), 1)
            # Nothing of the user is in it.
            self.assertNotIn("figure", json.dumps(self.tests))
            models.known_sight.clear()
            self.look = lambda body: says("I see a cat.")
            requests, _, _ = self.ask(None)
            self.assertIn("can't see images", requests[1]["messages"][-1]["content"])
            # A server that is gone says nothing of the model: it is asked again.
            models.known_sight.clear()
            self.look = lambda body: httpx.Response(429)
            self.ask(None)
            self.assertEqual(models.known_sight, {})

    def test_the_models_panel_shows_vision_from_the_setting(self):
        def answer(request):
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"object": "list", "data": [{"id": "m"}, {"id": "n"}]})
            return httpx.Response(404, json={})

        async def describe(vision):
            server = models.Server("Gateway", self.URL, None, vision=vision)
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                return await models.describe(client, server, {"models": [{"name": server.name}]})

        listed = asyncio.run(describe(("m",)))["models"]
        self.assertEqual([(item["id"], item["known"], item["modes"]) for item in listed],
                         [("m", False, ["Vision"]), ("n", False, [])])

    def test_the_vision_setting(self):
        where = "Server 1"
        parse = lambda vision: models.parse_server({"name": "A", "url": self.URL, "vision": vision}, where)
        self.assertTrue(parse(True).sees_images("any"))
        self.assertFalse(parse(False).sees_images("any"))
        self.assertEqual([parse(["m"]).sees_images(name) for name in ("m", "n")], [True, False])
        for wrong in ("yes", [], [""], 1):
            with self.assertRaisesRegex(models.ModelError, "true, false or a list of model names for vision"):
                parse(wrong)
        # The Models panel has no vision field, and keeps the setting when it changes a server.
        with self.assertRaisesRegex(models.ModelError, "not valid"):
            models.save_server("Test", {"name": "Test", "url": self.URL, "vision": True})
        self.write_models(", vision: true")
        models.save_server("Test", {"name": "Renamed", "url": self.URL, "model": "m"})
        self.assertIn("vision: true", self.models_file.read_text())
        self.assertTrue(models.parse_document(models.read_document()[1])[0][0].sees_images("m"))


if __name__ == "__main__":
    unittest.main()
