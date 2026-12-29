"""Checks the analyses classify and extract with a real model server: made-up papers whose labels and results are known,
from the request to the table that is saved (plan of the analysis jobs, §9.3). Run it by hand; it is not part of the
tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-collecting.py --model "<server>/<model>"

The server is one of your models.yaml. It gets only the made-up papers, about 70 requests, which may cost money. The
jobs run in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import os
import random
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from earth_explorer import analysis_operations, analysis_tables, classify_documents, extract_rows, models, paths
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

PAPERS = 27
LABELS = [{"name": "model", "means": "Introduces a new model or method"}, {"name": "benchmark", "means": "Introduces a new dataset or benchmark"},
          {"name": "survey", "means": "Reviews the work of others"}]
COLUMNS = [{"name": "Model", "type": "text", "means": "The name of the model that was measured", "required": True},
           {"name": "Dataset", "type": "text", "means": "What it was measured on"},
           {"name": "Accuracy", "type": "number", "unit": "%", "means": "Its accuracy"},
           {"name": "Parameters", "type": "integer", "means": "How many parameters the model has"}]
OPENING = {"model": "We introduce {name}, a new model that reads tables in scanned pages. It is trained from the start.",
           "benchmark": "We introduce {name}, a dataset of annotated pages, with a metric to compare models on it.",
           "survey": "We review forty earlier papers about reading tables, and compare what they found. We add no model and no data.",
           "unclear": "The weather was mild in the week of the harvest, and the baker was open."}


def paper(number: int) -> dict:
    """What a paper says, by its number: always the same. A paper of every three has its results in the text."""
    dice = random.Random(number)
    label = ["model", "benchmark", "survey", "model", "benchmark", "unclear"][number % 6]
    rows = []
    for place in range(0 if label in ("survey", "unclear") else dice.randint(2, 12)):
        accuracy = round(dice.uniform(40, 99), 1)
        shape = dice.choice(["plain"] * 6 + ["limit", "range", "missing"])
        rows.append({"Model": f"Net-{number}{chr(65 + place)}", "Dataset": f"Pages-{dice.choice('XYZ')}{number}",
                     "Accuracy": accuracy if shape == "plain" else None, "Parameters": dice.randint(1, 900) * 1000,
                     "printed": {"plain": f"{accuracy}", "limit": f"<{accuracy}", "range": f"{accuracy}–{accuracy + 1:.1f}", "missing": "–"}[shape]})
    return {"title": f"Study {number} of made-up pages", "label": label, "rows": rows, "in_text": number % 3 == 0}


def write_paper(number: int, said: dict):
    def convert(target: Path) -> dict:
        from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData

        document = DoclingDocument(name=f"paper-{number}")

        def text(words: str) -> None:
            document.add_text(label=DocItemLabel.TEXT, text=words)

        document.add_heading(said["title"], level=1)
        text(OPENING[said["label"]].format(name=f"Net-{number}A" if said["label"] == "model" else f"Pages-X{number}"))
        for part in range(1, 6):
            document.add_heading(f"{part}. Section", level=1)
            for _ in range(8):
                text(f"The pages were printed in year {part}, and read again by {part + 2} people who did not know them. " * 4)
            if part == 3 and said["rows"]:
                if said["in_text"]:
                    for row in said["rows"]:
                        score = "its accuracy was not measured" if row["printed"] == "–" else f"it reaches an accuracy of {row['printed']} %"
                        text(f"On {row['Dataset']}, {row['Model']} was tried: {score}, with {row['Parameters']:,} parameters.")
                else:
                    names = ["Model", "Dataset", "Accuracy (%)", "Parameters"]
                    grid = [names, *([row["Model"], row["Dataset"], row["printed"], f"{row['Parameters']:,}"] for row in said["rows"])]
                    document.add_table(data=TableData(num_rows=len(grid), num_cols=4, table_cells=[
                        TableCell(text=words, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                                  column_header=r == 0) for r, line in enumerate(grid) for c, words in enumerate(line)]))
        document.add_heading("References", level=1)
        for work in range(1, 12):
            text(f"[{work}] Smith, A., and Miller, B., {1990 + work}. Net-Cited{work} has an accuracy of {50 + work}.5 %. Example Journal {work}, 4-8.")
        document.save_as_doclang_archive(target)
        return {"title": said["title"], "texts": 50, "tables": 1, "original_sha256": "ab" * 32, "original_bytes": 1}

    return convert


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="As /model names it: <server>/<model>")
    options.add_argument("--agents", type=int, default=16)
    chosen = options.parse_args()
    settings = models.models_file()
    if not models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model):
        print("There is no such model in your models.yaml.")
        return 1
    for each in (classify_documents, extract_rows):
        analysis_operations.install(each.OPERATION)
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
        assets, speed = AssetStore(catalogue), Speed(4, chosen.agents)
        said = {}
        for number in range(1, PAPERS + 1):
            source = {"type": "web", "key": f"web:https://example.org/{number}", "url": f"https://example.org/{number}"}
            said[assets.add_document(source, "", write_paper(number, paper(number)))[0]["id"]] = paper(number)
        collections = CollectionStore(assets)
        collection = collections.create("Papers")["id"]
        collections.add(collection, list(said))
        analysis = AnalysisJobs(assets, Library())
        jobs = Jobs(catalogue, [analysis.kind], lambda: speed)
        analysis.jobs = jobs
        jobs.start_runner()
        try:
            numbers = []
            for operation, choices in (("classify", {"labels": LABELS}), ("extract", {
                    "columns": COLUMNS, "instruction": "One row for each result of a model."})):
                numbers.append(analysis.prepare(jobs, {"operation": operation, "scope": {"collection_id": collection}, "options": choices,
                                                       "model": chosen.model}, "jobs", str(uuid4())))
                jobs.wait(numbers[-1])
            began = time.monotonic()
            for number in numbers:
                jobs.start(number, jobs.read(number)["revision"])
            states = [jobs.wait(number, seconds=300) for number in numbers]
            print(f"    {time.monotonic() - began:.0f} s for both jobs with {chosen.agents} agents")
            tables = []
            for number in numbers:
                job = jobs.read(number)
                with catalogue.reading() as db:
                    calls = dict(tuple(row) for row in db.execute(
                        "SELECT outcome, count(*) FROM analysis_calls WHERE job_no = ? GROUP BY outcome", (number,)))
                print(f"    {job['title']}: requests {calls}, results {job['progress']['results']['states']}")
                for item in jobs.items_page(number, "failed", None, None)["items"]:
                    print(f"    failed: {item['label']}: {item['reason']}")
                click = {"action_id": str(uuid4()), "revision": job["progress"]["results"]["revision"]}
                table = analysis_tables.save(assets, number, click)
                check("the same click makes one table", analysis_tables.save(assets, number, click)["id"] == table["id"])
                tables.append(assets.page(table["table"], 0, 500, None, False)["rows"])
            check("every paper was read, by both", states == ["done", "done"])
            titles = {truth["title"]: truth for truth in said.values()}
            labels = {row[0]: row[1] for row in tables[0]}
            wrong = [(title, labels.get(title), truth["label"]) for title, truth in titles.items() if labels.get(title) != truth["label"]]
            print(f"    labels that differ: {wrong}")
            check("at least 25 of 27 labels are right", len(wrong) <= 2)
            truth = {row["Model"]: row for each in said.values() for row in each["rows"]}
            found = {row[1]: row for row in tables[1]}
            right = sum(1 for name, row in truth.items() if name in found
                        and found[name][2:5] == [row["Dataset"], row["Accuracy"], row["Parameters"]])
            false = [(name, row[2:5]) for name, row in found.items() if name in truth
                     and any(value is not None and value != truth[name][key] for value, key in zip(row[2:5], ("Dataset", "Accuracy", "Parameters")))]
            print(f"    {right} of {len(truth)} rows right in every value, {len(set(truth) - set(found))} missing, "
                  f"{len(set(found) - set(truth))} that no paper has, {len(tables[1]) - len(found)} twice; wrong: {false[:5]}")
            check("at least 98% of the rows are right in every value", right >= 0.98 * len(truth))
            check("no value is wrong, also limits and ranges", not false)
            check("no row is from a cited work or twice", not set(found) - set(truth) and len(tables[1]) == len(found))
            printed = [name for name, row in truth.items() if row["printed"][0] == "<" or "–" in row["printed"][1:]]
            check("limits and ranges are in the notes", all(name in found and found[name][5] and "printed as" in found[name][5] for name in printed))
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
