"""Asks General, Documents and Maps the same questions with a real model, and counts what each needs (plan of the agents, §9).

    cd src/backend && PYTHONPATH=. uv run --no-sync python ../scripts/check-agent-profiles.py --url http://127.0.0.1:1234/v1 --model granite-4.1-3b

The data is made up and lives in a temporary folder. Only the model server is asked: every other address fails, so nothing is
searched on the web. Each question is its own conversation. A question that an agent has no tools for counts apart.
"""

import argparse
import asyncio
import json
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
parser.add_argument("--url", required=True)
parser.add_argument("--model", required=True)
parser.add_argument("--agents", default="general,documents,geo")
parser.add_argument("--answers", action="store_true", help="Also shows each answer")


@dataclass(frozen=True)
class Task:
    question: str
    # A tool that it needs: an agent without it can't do it.
    needs: str
    right: Callable[[str, list[dict[str, Any]]], bool]


def has(*words: str) -> Callable[[str, list[dict[str, Any]]], bool]:
    return lambda text, _events: any(word in text for word in words)


def event(name: str) -> Callable[[str, list[dict[str, Any]]], bool]:
    return lambda _text, events: any(name in each for each in events)


TASKS = (
    Task("Which documents are in my library? Give their titles.", "list_assets", has("Alpine survey")),
    Task("How deep is well B, according to the document Alpine survey?", "read_document", has("1250", "1,250")),
    Task("Set the year of the document Alpine survey to 2019.", "edit_document_metadata", event("library")),
    Task("How many wells in the table Wells are deeper than 1000 m?", "query_tables", has("2", "two", "Two")),
    Task("Show all wells of the table Wells on the globe.", "show_markers", event("markers")),
    Task("How many kilometers is it from 46.5, 10.1 to 47.5, 10.1 (latitude, longitude)?", "measure_distance", has("111")),
    Task("Open the list of failed jobs.", "show_view", event("navigation")),
)


class OnlyTheModel(httpx.AsyncHTTPTransport):
    """Everything else fails, and is counted."""
    refused = 0

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url, self.bodies = url, []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(self.url.removesuffix("/v1")):
            self.refused += 1
            raise httpx.ConnectError("This check asks only the model.")
        if request.url.path.endswith("/chat/completions"):
            self.bodies.append(json.loads(request.content))
        return await super().handle_async_request(request)


def seed(assets: Any) -> None:
    from docling_core.types.doc import DocItemLabel, DoclingDocument
    from earth_explorer.editing import checked_columns

    def convert(path: Path) -> dict[str, Any]:
        document = DoclingDocument(name="Alpine survey")
        document.add_title("Alpine survey")
        for text in ("Three wells were drilled in the area.", "Well A is 800 m deep, well B is 1250 m deep and well C is 1900 m deep.", "All are dry."):
            document.add_text(label=DocItemLabel.TEXT, text=text)
        document.save_as_doclang_archive(path)
        return {"title": "Alpine survey", "texts": 3, "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

    assets.add_document({"type": "web", "key": "web:https://example.org/s", "url": "https://example.org/s"}, "CC0", convert)
    columns = checked_columns([{"name": name, "kind": kind} for name, kind in (("name", "text"), ("latitude", "number"), ("longitude", "number"), ("depth", "number"))])
    assets.add_table("Wells", columns, [["A", 46.5, 10.1, 800], ["B", 46.6, 10.2, 1250], ["C", 46.7, 10.3, 1900]], {"type": "app"}, "CC0")


async def check(options: argparse.Namespace) -> None:
    from earth_explorer import agents, models, paths
    from earth_explorer.assets import AssetStore
    from earth_explorer.collection_store import CollectionStore
    from earth_explorer.geocoding import Geocoder
    from earth_explorer.jobs import Jobs
    from earth_explorer.place_cache import PlaceCache
    from earth_explorer.speed import Speed
    from earth_explorer.store.database import Catalogue
    from earth_explorer.tools import Toolbox

    paths.prepare()
    paths.models_file().parent.mkdir(parents=True, exist_ok=True)
    paths.models_file().write_text(json.dumps({"models": [{"name": "Checked", "url": options.url, "model": options.model}]}))
    catalogue = Catalogue(paths.catalogue_file())
    assets = AssetStore(catalogue)
    seed(assets)
    transport = OnlyTheModel(options.url)
    print(f"{'agent':10} {'tools':>5} {'bytes':>7} {'done':>5} {'can':>4} {'other':>5} {'requests':>8} {'calls':>5} {'refused':>7} {'tokens in':>9} {'out':>6} {'seconds':>7}")
    async with httpx.AsyncClient(transport=transport) as client:
        box = Toolbox(client, Geocoder(client, PlaceCache(paths.cache_file())), assets)
        box.collections, box.jobs = CollectionStore(assets), Jobs(catalogue, [], lambda: Speed(2, 1))
        await models.list_models(client)
        for agent in options.agents.split(","):
            allowed = box.permissions(agents.BUILT_IN[agent].grant)
            size = len(json.dumps(box.definitions(allowed), ensure_ascii=False, separators=(",", ":")).encode())
            total = dict.fromkeys(("done", "can", "other", "calls", "refused", "in", "out"), 0)
            transport.bodies.clear()
            began = time.monotonic()
            for task in TASKS:
                events, sent = [], time.monotonic()
                async for each in models.chat(client, box, "Checked", [{"role": "user", "content": task.question}], agent=agent):
                    events.append(each)
                text = "".join(each.get("text", "") for each in events)
                results = [each["tool_result"] for each in events if "tool_result" in each]
                usage = [each["trace"].get("usage") or {} for each in events if each.get("trace", {}).get("type") == "model_response"]
                names = [call["function"]["name"] for each in events[-1].get("messages", ()) for call in each.get("tool_calls", ())]
                able, right = allowed.allows(task.needs), events[-1].get("status") == "complete" and task.right(text, events)
                total["can"] += able
                total["done"] += able and right
                total["other"] += right and not able
                total["calls"] += len(results)
                total["refused"] += sum(not each["ok"] for each in results)
                total["in"] += sum(each.get("prompt_tokens") or 0 for each in usage)
                total["out"] += sum(each.get("completion_tokens") or 0 for each in usage)
                if options.answers:
                    mark = "right" if right else "wrong" if able else "no tools"
                    print(f"  {mark:8} {time.monotonic() - sent:4.1f} s  {task.question}\n           {names} {' '.join(text.split())[:200]}")
            print(f"{agent:10} {len(allowed.tools):5} {size:7,} {total['done']:5} {total['can']:4} {total['other']:5} {len(transport.bodies):8} {total['calls']:5} "
                  f"{total['refused']:7} {total['in']:9,} {total['out']:6,} {time.monotonic() - began:7.1f}", flush=True)
    print(f"Requests to other addresses, all refused here: {transport.refused}")
    box.jobs.close()
    catalogue.close()


if __name__ == "__main__":
    chosen = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        os.environ["EARTH_EXPLORER_HOME"] = folder
        asyncio.run(check(chosen))
