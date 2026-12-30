"""Checks a whole analysis job with a real model server: the overview, Start, the bar and the time left, Stop and Resume,
a step that fails, and Retry (plan of the analysis jobs, §9.3). Run it by hand; it is not part of the tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-analysis.py --model "<server>/<model>"

The server is one of your models.yaml. It gets only made-up sentences, about 130 requests, which may cost money. The
job runs in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from earth_explorer import analysis_operations, models, paths
from earth_explorer.analysis_calls import Unusable, json_of
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.analysis_operations import Operation, Stage, Unit
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

DOCUMENTS, PARAGRAPHS, AGENTS = 20, 6, 8
TASK = "check_porosity"
# While true, the answers for one document are refused, whatever they say.
refusing = [True]
wrong = []


def steps(index, request, source):
    found = [element for element in index.body() if element.kind == "text"]
    return [Unit(f"paragraph:{number}", "read", f"paragraph {number}", {"path": element.path}) for number, element in enumerate(found, 1)]


async def read_paragraph(context, unit):
    text = context.index.by_path[unit.selector["path"]].text
    expected = int(re.search(r"porosity of (\d+)", text)[1])

    def answer(said):
        found = json_of(said)
        if not isinstance(found, dict) or not isinstance(found.get("porosity"), int | float):
            raise Unusable('Answer with {"porosity": <number>} only.')
        if refusing[0] and context.source["title"] == "Report 03" and unit.key == "paragraph:2":
            raise Unusable("This is not the answer.")
        if found["porosity"] != expected:
            wrong.append(unit.key)
        return found["porosity"]

    return await context.ask([
        {"role": "system", "content": 'Read the porosity in percent. Answer with JSON only: {"porosity": <number>}'},
        {"role": "user", "content": text}], answer)


def write_report(number: int):
    def convert(target: Path) -> dict:
        from docling_core.types.doc import DocItemLabel, DoclingDocument

        document = DoclingDocument(name=f"Report {number:02}")
        document.add_title(f"Report {number:02}")
        for part in range(1, PARAGRAPHS + 1):
            document.add_text(label=DocItemLabel.TEXT, text=f"Sample S-{number}-{part} of the Example Formation, taken at "
                              f"{1000 + 10 * number + part} m, has a porosity of {5 + (number * 7 + part * 3) % 25} percent.")
        document.save_as_doclang_archive(target)
        return {"title": f"Report {number:02}", "texts": PARAGRAPHS, "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

    return convert


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="As /model names it: <server>/<model>")
    chosen = options.parse_args()
    settings = models.models_file()
    if not models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model):
        print("There is no such model in your models.yaml.")
        return 1
    saved: list[tuple[str, list]] = []
    analysis_operations.install(Operation(
        TASK, "Read porosities", "Reads the porosity of each paragraph", 1,
        (Stage("read", "Reading paragraphs", ("paragraph", "paragraphs"), input_characters=2000, output_tokens=2000, timeout=90),),
        steps, read_paragraph, finish=lambda context, results: saved.append((context.source["title"], results))))
    good = True

    def check(what: str, holds: bool) -> None:
        nonlocal good
        good = good and holds
        print(f"{'ok ' if holds else 'NOT'} {what}")

    with tempfile.TemporaryDirectory() as folder:
        # The models stay those of the user, and all data goes to the temporary folder.
        os.environ["EARTH_EXPLORER_HOME"] = folder
        models.models_file = lambda: settings
        paths.prepare()
        catalogue = Catalogue(paths.catalogue_file())
        assets, speed = AssetStore(catalogue), Speed(4, AGENTS)
        collections = CollectionStore(assets)
        ids = [assets.add_document({"type": "web", "key": f"web:https://example.org/{number}", "url": f"https://example.org/{number}"},
                                   "", write_report(number))[0]["id"] for number in range(1, DOCUMENTS + 1)]
        collection = collections.create("Reports")
        collections.add(collection["id"], ids)
        analysis = AnalysisJobs(assets, Library())
        jobs = Jobs(catalogue, [analysis.kind], lambda: speed)
        analysis.jobs = jobs
        jobs.start_runner()

        def calls() -> list[tuple[str, int]]:
            with catalogue.reading() as db:
                return [tuple(row) for row in db.execute("SELECT outcome, count(*) FROM analysis_calls GROUP BY outcome")]

        try:
            request = {"operation": TASK, "scope": {"collection_id": collection["id"]}, "model": chosen.model}
            request_id = str(uuid4())
            number = analysis.prepare(jobs, request, "jobs", request_id)
            check("the same request finds the same job", analysis.prepare(jobs, request, "jobs", request_id) == number)
            jobs.wait(number)
            overview = jobs.read(number)["overview"]
            units = DOCUMENTS * PARAGRAPHS
            check(f"the overview counts {units} requests, and at most {units * 4}", overview["calls"] == {"least": units, "most": units * 4})
            check("nothing was sent before Start", calls() == [])
            check("another model than the one of the chat was chosen for it", overview["models"][0]["reason"] == "request")
            began = time.monotonic()
            jobs.start(number, 1)
            guesses, stopped, seen, paused = [], False, [], 0.0
            while (job := jobs.read(number))["state"] == "running":
                progress = job["progress"]
                seen.append(progress["done"])
                if progress["seconds_left"]:
                    guesses.append((time.monotonic() - began - paused, progress["seconds_left"]))
                if progress["done"] >= progress["total"]:
                    check("the bar is not full while it runs", False)
                if not stopped and progress["done"] >= units // 4:
                    stopped, asked = True, time.monotonic()
                    jobs.stop(number)
                    while jobs.running:
                        time.sleep(0.01)
                    before = sum(count for _, count in calls())
                    time.sleep(1)
                    check(f"after Stop nothing is sent ({before} requests so far)", sum(count for _, count in calls()) == before)
                    jobs.resume(number)
                    paused = time.monotonic() - asked
                time.sleep(0.1)
            took = time.monotonic() - began - paused
            job, progress = jobs.read(number), jobs.read(number)["progress"]
            print(f"    {took:.1f} s for {units} steps with {AGENTS} agents, requests: {dict(calls())}")
            check("the bar moved, and never back", len(set(seen)) > 5 and seen == sorted(seen))
            late = [(at, left) for at, left in guesses if at >= took / 4 and at <= took * 0.9]
            errors = [abs(at + left - took) / took for at, left in late]
            print(f"    time left, from a quarter to nine tenths of the run: the end was off by at most "
                  f"{max(errors, default=1):.0%}, half of the time by less than {sorted(errors)[len(errors) // 2] if errors else 1:.0%}")
            check("the time left was about right half of the time (30%)", bool(errors) and sorted(errors)[len(errors) // 2] < 0.3)
            check("the document with a refused step failed, and the others were saved",
                  job["state"] == "done_with_errors" and len(saved) == DOCUMENTS - 1 and progress["failed"] == 2)
            check("the requests in the book are those that were counted", sum(count for what, count in calls() if what != "limited")
                  == progress["calls"]["sent"] <= progress["calls"]["most"])
            offer = job["retry"]
            check("Retry offers one step of one document, at most 4 requests", (offer["documents"], offer["calls"]) == (1, 4))
            refusing[0] = False
            jobs.retry(number, offer)
            state = jobs.wait(number, seconds=120)
            check("Retry sent one request, and the document was saved",
                  state == "done" and jobs.read(number)["progress"]["calls"]["sent"] == 1 and len(saved) == DOCUMENTS)
            check(f"every answer is right ({len(wrong)} wrong)", not wrong)
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
