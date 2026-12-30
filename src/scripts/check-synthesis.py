"""Checks the analyses gather_metrics and summarize with a real model server: made-up papers whose values are known, two
of which report different values for the same (plan of the analysis jobs, §9.3). Run it by hand; it is not part of the
tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-synthesis.py --model "<server>/<model>" --writer "<server>/<model>"

The servers are of your models.yaml. They get only the made-up papers, about 60 requests, which may cost money. The jobs
run in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from earth_explorer import analysis_operations, analysis_outputs, document_index, evidence, gather_metrics, models, paths, summarize
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

PAPERS = 27
THEMES = ("a transformer that reads the whole page at once", "a graph of the lines and cells", "rules for ruled tables, without training")


def paper(number: int) -> dict:
    """What a paper says, by its number. ExampleOCR is in two of three. Papers 1 and 2 disagree about the same dataset."""
    named = number % 3 != 0
    rows = []
    if named:
        dataset = "Pages-A" if number <= 2 else f"Pages-{number}"
        rows = [("ExampleOCR", dataset, f"{60 + number}.{number % 10}", f"{number + 3}"), ("OtherNet", dataset, f"{30 + number}.5", f"{number + 40}")]
    return {"title": f"Study {number} of reading tables", "theme": THEMES[number % 3], "rows": rows, "in_text": number % 2 == 0}


def write_paper(number: int, said: dict):
    def convert(target: Path) -> dict:
        from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData

        document = DoclingDocument(name=f"paper-{number}")

        def text(words: str) -> None:
            document.add_text(label=DocItemLabel.TEXT, text=words)

        document.add_heading(said["title"], level=1)
        text(f"We read tables in scanned pages with {said['theme']}. The approach needs {number * 100} annotated pages.")
        if said["rows"]:
            text("We compare it with ExampleOCR and OtherNet.")
        document.add_heading("1. Data", level=1)
        for _ in range(6):
            text("The pages were printed long ago, and read again by people who did not know them. " * 3)
        document.add_heading("2. Results", level=1)
        if said["rows"] and said["in_text"]:
            for name, dataset, score, seconds in said["rows"]:
                text(f"On {dataset}, {name} reaches an accuracy of {score} % and needs {seconds} ms for a page.")
        elif said["rows"]:
            grid = [["Model", "Dataset", "Accuracy (%)", "Time (ms)"], *([*row] for row in said["rows"])]
            document.add_table(data=TableData(num_rows=len(grid), num_cols=4, table_cells=[
                TableCell(text=words, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                          column_header=r == 0) for r, line in enumerate(grid) for c, words in enumerate(line)]))
        text("Pages with merged cells remain the main source of errors." if number % 2 else "Merged cells are no problem for it.")
        document.add_heading("References", level=1)
        text(f"[1] Smith, A., and Miller, B., {1990 + number}. ExampleOCR has an accuracy of 12.5 %. Example Journal {number}, 4-8.")
        document.save_as_doclang_archive(target)
        return {"title": said["title"], "texts": 12, "tables": 1, "original_sha256": "ab" * 32, "original_bytes": 1}

    return convert


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="Reads, as /model names it: <server>/<model>")
    options.add_argument("--writer", help="Writes the summary. The same as --model when it is not given")
    options.add_argument("--agents", type=int, default=16)
    options.add_argument("--home", help="An empty folder for the data, which stays there, to read the sessions")
    options.add_argument("--show", action="store_true", help="Print the summary")
    chosen = options.parse_args()
    settings = models.models_file()
    for name in {chosen.model, chosen.writer or chosen.model}:
        if not models.resolve(models.parse_document(models.read_document()[1])[0], name):
            print("There is no such model in your models.yaml.")
            return 1
    for each in (gather_metrics, summarize):
        analysis_operations.install(each.OPERATION)
    good = True

    def check(what: str, holds: bool) -> None:
        nonlocal good
        good = good and holds
        print(f"{'ok ' if holds else 'NOT'} {what}")

    if chosen.home and Path(chosen.home).exists() and any(Path(chosen.home).iterdir()):
        print("The folder is not empty.")
        return 1
    with tempfile.TemporaryDirectory() as temporary:
        folder = chosen.home or temporary
        # The models stay those of the user, and all data goes to the temporary folder.
        os.environ["EARTH_EXPLORER_HOME"] = folder
        models.models_file = lambda: settings
        paths.prepare()
        catalogue = Catalogue(paths.catalogue_file())
        assets, speed = AssetStore(catalogue), Speed(4, chosen.agents)
        ids = []
        for number in range(1, PAPERS + 1):
            source = {"type": "web", "key": f"web:https://example.org/{number}", "url": f"https://example.org/{number}"}
            ids.append(assets.add_document(source, "", write_paper(number, paper(number)))[0]["id"])
        collections = CollectionStore(assets)
        collection = collections.create("Papers")["id"]
        collections.add(collection, ids)
        library = Library()
        analysis = AnalysisJobs(assets, library)
        jobs = Jobs(catalogue, [analysis.kind], lambda: speed)
        analysis.jobs = jobs
        jobs.start_runner()
        try:
            numbers = []
            for request in ({"operation": "gather_metrics", "options": {"subject": "ExampleOCR"}},
                            {"operation": "summarize", "options": {"instruction": "How do the papers read tables, and where do they disagree?"},
                             "write_model": chosen.writer or chosen.model}):
                numbers.append(analysis.prepare(jobs, {**request, "scope": {"collection_id": collection}, "model": chosen.model}, "jobs", str(uuid4())))
                jobs.wait(numbers[-1])
            began = time.monotonic()
            for number in numbers:
                jobs.start(number, jobs.read(number)["revision"])
            states = [jobs.wait(number, seconds=400) for number in numbers]
            for place, number in enumerate(numbers):
                # A model sometimes gives no answer that can be used. Then nothing is written, and Retry goes on.
                if states[place] != "done" and (offer := jobs.read(number)["retry"]):
                    for item in jobs.items_page(number, "failed", describe=analysis.describe_items)["items"]:
                        print(f"    failed, and tried again: {item.get('label')}: {item['reason']}")
                    with catalogue.reading() as db:
                        check("nothing was written without a document that failed", analysis_outputs.latest(db, number) is None)
                    jobs.retry(number, offer)
                    states[place] = jobs.wait(number, seconds=300)
            print(f"    {time.monotonic() - began:.0f} s for both jobs with {chosen.agents} agents")
            outputs = []
            for number in numbers:
                job = jobs.read(number)
                with catalogue.reading() as db:
                    outputs.append(analysis_outputs.latest(db, number))
                    calls = dict(tuple(row) for row in db.execute(
                        "SELECT outcome, count(*) FROM analysis_calls WHERE job_no = ? GROUP BY outcome", (number,)))
                print(f"    {job['title']}: requests {calls}, {job['progress']['total']} steps, {outputs[-1] and outputs[-1]['notes']}")
                for item in jobs.items_page(number, "failed", None, None)["items"]:
                    print(f"    failed: {item.get('label')}: {item['reason']}")
            check("both jobs are done, and made one thing each", states == ["done", "done"] and all(each and each["outcome"] == "published" for each in outputs))
            if not all(each and "reference" in each for each in outputs):
                return 1

            table = assets.page(outputs[0]["reference"], 0, 500, None, False)["rows"]
            truth = {(paper(number)["title"], float(row[place])): (row[1], unit) for number in range(1, PAPERS + 1)
                     for row in paper(number)["rows"][:1] for place, unit in ((2, "%"), (3, "ms"))}
            found = {(row[0], row[3]): (row[6], row[5]) for row in table}
            print(f"    {len(truth)} values planted, {len(set(truth) & set(found))} found, {len(set(found) - set(truth))} others: {sorted(set(found) - set(truth), key=str)[:4]}")
            check("every planted value is there, and no other", set(truth) == set(found) and len(table) == len(truth))
            # A model may quote a word more than the name of the dataset.
            found = {key: (truth[key][0] if key in truth and truth[key][0] in (value[0] or "").replace(",", " ").split() else value[0], value[1])
                     for key, value in found.items()}
            print(f"    not so: {[(key, found[key], value) for key, value in truth.items() if key in found and found[key] != value][:4]}")
            check("datasets and units are right", all(found.get(key) == value for key, value in truth.items()))
            conflicts = [row for row in table if row[8] and "Also reported for the same" in row[8]]
            check("the two papers that disagree both stay, and say so", {row[0] for row in conflicts} == {paper(1)["title"], paper(2)["title"]})

            with catalogue.reading() as db:
                statements = analysis_outputs.written(db, numbers[1])["statements"]
                places = [row[0] for row in db.execute(
                    "SELECT DISTINCT evidence_id FROM analysis_statement_sources")]
            opened = [evidence.open_evidence(SimpleNamespace(assets=assets, library=library), place) for place in places]
            check(f"all {len(places)} places that are cited open", bool(places) and all(each["excerpt"] for each in opened))
            kept = [each for each in statements if each["verdict"] == "supported"]
            for each in statements:
                if each["verdict"] != "supported":
                    print(f"    left out: {each['text'][:150]} ({each['reason']})")
            # How many are left out depends on the writer. What stays must be true: its numbers are in the papers that it cites.
            texts = {}
            for each in {one["asset"] for each in kept for one in each["evidence"]}:
                index = document_index.build(assets.document_path(*assets.resolve(each, "unstructured")))
                texts[each] = " ".join([element.text for element in index.elements] + [cell.text for element in index.elements for cell in element.cells or ()])
            false = [each["text"] for each in kept if summarize.invented(each["text"], [texts[one["asset"]] for one in each["evidence"]])]
            print(f"    {len(kept)} of {len(statements)} sentences hold; with a number that their papers don't have: {false}")
            check("no number of the summary is invented", bool(kept) and not false)
            check("every sentence has a source", all(each["evidence"] for each in kept))
            check("at least 20 of 27 papers are cited", outputs[1]["notes"]["used"] >= 20)
            asset, version = assets.resolve(outputs[1]["reference"], "unstructured")
            text = [each.text for each in document_index.build(assets.document_path(asset, version)).elements if each.text]
            words = " ".join(text)
            check("it says where they disagree", "61.1" in words and "62.2" in words or "merged cells" in words.lower())
            if chosen.show:
                print("\n".join(text))
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
