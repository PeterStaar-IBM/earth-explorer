"""Checks the analysis extract_metadata with a real model server: 27 made-up papers whose metadata and references are
known, from the request to what is saved (plan of the analysis jobs, §9.3). Run it by hand; it is not part of the tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-extraction.py --model "<server>/<model>"

The server is one of your models.yaml. It gets only the made-up papers, about 65 requests, which may cost money. The
job runs in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import os
import random
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

from earth_explorer import analysis_operations, analysis_results, document_metadata, extract_metadata, models, paths
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.collection_store import CollectionStore
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

PAPERS = 27
FIRST = "Anna Bo Clara Dmitri Élodie Farid Greta Hugo Inés Jörg".split()
LAST = "Müller Smith Okafor Ivanova Dubois Rahman Lindqvist Moreau García Weiß Tanaka Novák".split()
ROCKS = "Carbonate Sandstone Evaporite Shale Dolomite Chalk Marl".split()
PLACES = "Example Basin,Sample Arch,Placeholder Platform,Fixture Trough".split(",")


def paper(number: int) -> dict:
    """What a paper says, by its number: always the same."""
    dice = random.Random(number)
    names = [{"last_name": last, "first_name": dice.choice(FIRST)} for last in dice.sample(LAST, dice.randint(1, 5))]
    places = [f"Department of {dice.choice(ROCKS)} Studies, University {letter}, {dice.randint(1000, 9999)} Exampleville" for letter in "AB"]
    for place, name in enumerate(names):
        name["affiliations"] = [places[place % 2]]
    count = [12, 40, 90, 25][number % 4]
    works = [f"{dice.choice(LAST)}, {dice.choice('ABCDEFG')}., and {dice.choice(LAST)}, {dice.choice('HJKLM')}., {dice.randint(1950, 2020)}. "
             f"{dice.choice(ROCKS)} facies {work} of the {dice.choice(PLACES)}. Journal of Made-up Geology {dice.randint(1, 60)}, "
             f"{work * 10}-{work * 10 + 9}." for work in range(1, count + 1)]
    if number % 9 == 4:  # One entry names hundreds of authors: longer than what a window shows.
        works[count // 2] = f"{', '.join(f'{dice.choice(FIRST)} {dice.choice(LAST)}' for _ in range(700))}. A model of many, {dice.randint(2020, 2024)}."
    return {
        "title": f"{dice.choice(ROCKS)} reservoirs of the {dice.choice(PLACES)}: study {number}", "authors": names,
        "year": dice.randint(1990, 2024), "journal": "Journal of Made-up Geology", "volume": str(dice.randint(2, 60)),
        "doi": f"10.99999/made.up.{number:03}",
        "summary": f"We studied {dice.randint(5, 90)} cores of the area. Porosity follows the {dice.choice(ROCKS).lower()} facies, and "
                   "permeability does not. All of this is made up.",
        "keywords": dice.sample([rock.lower() for rock in ROCKS], 3), "references": works,
    }


def write_paper(number: int, said: dict):
    """The paper as a converter would give it: the list of references in four shapes."""
    def convert(target: Path) -> dict:
        from docling_core.types.doc import DocItemLabel, DoclingDocument

        document = DoclingDocument(name=f"paper-{number}")

        def text(words: str, label: DocItemLabel = DocItemLabel.TEXT) -> None:
            document.add_text(label=label, text=words)

        text(f"{said['journal']}, v. {said['volume']} ({said['year']}), p. {number}-{number + 9}. doi: {said['doi']}")
        document.add_heading(said["title"], level=1)
        places = list(dict.fromkeys(name["affiliations"][0] for name in said["authors"]))
        text(", ".join(f"{name['first_name']} {name['last_name']} {places.index(name['affiliations'][0]) + 1}" for name in said["authors"]))
        for place, words in enumerate(places, 1):
            text(f"{place} {words}")
        text(f"Abstract: {said['summary']}")
        text(f"Keywords: {', '.join(said['keywords'])}")
        for part in range(1, 5):
            document.add_heading(f"{part}. Section", level=1)
            for _ in range(4):
                text(f"The facies were described before ({LAST[part]} and {LAST[part + 1]}, 19{60 + part}). " * 4)
        works, shape = said["references"], number % 3
        if shape != 2:  # One in three has no heading.
            document.add_heading("References", level=1)
        if shape == 1:  # Several entries in one element, and one that goes on in the next.
            for start in range(0, len(works) - 1, 6):
                text(" ".join(works[start:min(start + 6, len(works) - 1)]))
            words = works[-1].split()
            text(" ".join(words[:8]))
            text(" ".join(words[8:]))
        else:
            for work in works:
                text(work)
        document.save_as_doclang_archive(target)
        return {"title": said["title"], "texts": 30, "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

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
    analysis_operations.install(extract_metadata.OPERATION)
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
        old = ["Kept, K., 1990. A list that the user made."]
        having = list(said)[:4]
        for asset_id in having:
            document_metadata.change(catalogue, asset_id, {"references": old}, set_by="user")
        collections = CollectionStore(assets)
        collection = collections.create("Papers")
        collections.add(collection["id"], list(said))
        analysis = AnalysisJobs(assets, Library())
        jobs = Jobs(catalogue, [analysis.kind], lambda: speed)
        analysis.jobs = jobs
        jobs.start_runner()
        try:
            number = analysis.prepare(jobs, {"operation": extract_metadata.NAME, "scope": {"collection_id": collection["id"]},
                                             "model": chosen.model}, "jobs", str(uuid4()))
            jobs.wait(number)
            began = time.monotonic()
            jobs.start(number, jobs.read(number)["revision"])
            state = jobs.wait(number, seconds=900)
            took = time.monotonic() - began
            job = jobs.read(number)
            with catalogue.reading() as db:
                calls = dict(tuple(row) for row in db.execute("SELECT outcome, count(*) FROM analysis_calls GROUP BY outcome"))
                tokens = tuple(db.execute("SELECT sum(input_tokens), sum(output_tokens) FROM analysis_calls").fetchone())
                stored = document_metadata.read(db, list(said))
                found = {(row["asset_id"], row["field"]): dict(row) for row in db.execute("SELECT * FROM analysis_changes")}
                printed: dict[str, list[str]] = {}
                for row in db.execute("SELECT asset_id, json_extract(value, '$') AS value FROM analysis_findings "
                                      "WHERE field = 'references' ORDER BY asset_id, position"):
                    printed.setdefault(row["asset_id"], []).append(row["value"])
            print(f"    {took:.0f} s with {chosen.agents} agents, requests {calls}, tokens in and out {tokens}")
            print(f"    results {job['progress']['results']['states']}")
            for item in jobs.items_page(number, "failed", None, None)["items"]:
                print(f"    failed: {item['reason']}")
            check("every paper was read", state == "done")
            check("the four lists that were there are as they were", all(stored[each]["references"] == old for each in having))
            wrong, right, missing = Counter(), Counter(), Counter()
            for asset_id, truth in said.items():
                for field in ("authors", "year", "journal", "volume", "doi", "summary", "keywords"):
                    value = stored.get(asset_id, {}).get(field)
                    same = analysis_results.compared(field, value) == analysis_results.compared(field, truth[field])
                    (missing if value is None else right if same else wrong)[field] += 1
                got = printed.get(asset_id, [])
                (right if got == truth["references"] else wrong if got else missing)["references"] += 1
            print(f"    right {dict(right)}\n    wrong {dict(wrong)}\n    not saved {dict(missing)}")
            for (asset_id, field), change in found.items():
                if field == "references" and change["state"] != "saved" and asset_id not in having:
                    print(f"    a list waits: {change['reason']}")
            entries = sum(len(truth["references"]) for truth in said.values())
            exact = sum(sum((Counter(printed.get(asset_id, [])) & Counter(truth["references"])).values()) for asset_id, truth in said.items())
            print(f"    {exact} of {entries} references exactly as printed, {sum(map(len, printed.values())) - exact} others")
            check("no wrong value was saved", not (set(wrong) - {"references"}))
            check("at least 95% of the fields were saved", sum(missing.values()) - missing["references"] <= 0.05 * 7 * PAPERS)
            check("at least 99% of the references are exactly as printed", exact >= 0.99 * entries)
            silent = [asset_id for asset_id, truth in said.items() if asset_id not in having
                      and found[asset_id, "references"]["state"] == "saved" and printed[asset_id] != truth["references"]]
            check("no list was saved with a mistake", not silent)
            check("nothing waits for a review", "pending" not in job["progress"]["results"]["states"])
            texts = [each.read_text() for each in (paths.sessions_dir() / "jobs").rglob("*.jsonl")]
            print(f"    {len(texts)} sessions, {sum(map(len, texts)) // 1000:,} kB")
            server = models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model)[0]
            secrets = [server.address[0], *(value.removeprefix("Bearer ") for value in server.headers.values())]
            check("every paper has a session, without the key and the address", len(texts) == PAPERS
                  and not any(secret in text for secret in secrets for text in texts))
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
