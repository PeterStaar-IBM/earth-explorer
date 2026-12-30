"""Checks the analysis repair_headings with a real model server: two made-up documents whose headings all got the same
level, and whose right levels are known (plan of the analysis jobs, §9.3). Run it by hand; it is not part of the tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-headings.py --model "<server>/<model>"

The server is of your models.yaml. It gets only the made-up documents, about 5 requests, which may cost money. The job
runs in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from earth_explorer import analysis_operations, analysis_results, archive_editor, document_edits, models, paths, repair_headings
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

# A paper without any numbers: only the words tell the levels. Study Area can also be a part of the introduction.
PAPER = [
    ("Slow Rivers: How Weirs Change the Sand of the Orme", 1, "Ada Fenn and Ruben Holt, Institute of Rivers"), ("Abstract", 2, "We measured the sand of a river at nine weirs."),
    ("Introduction", 2, "Weirs slow a river down."), ("Study Area", 2, "The Orme is 80 km long."), ("Climate", 3, "It rains 900 mm a year."),
    ("Geology", 3, "The bed is of sandstone."), ("Methods", 2, ""), ("Field Work", 3, "We took 90 samples in May."), ("Laboratory Work", 3, ""),
    ("Sieving", 4, "Each sample was sieved for ten minutes."), ("Weighing", 4, "The scale reads to 0.1 g."), ("Statistics", 3, "We used the median."),
    ("Results", 2, ""), ("Grain Size", 3, "The sand is finer above a weir."), ("Depth of the Bed", 3, "The bed rose by 12 cm."), ("Discussion", 2, "Fine sand stays behind."),
    ("Conclusions", 2, "Weirs keep sand back."), ("Acknowledgements", 2, "We thank the river guards."), ("References", 2, "Fenn, A. (2019). Weirs."),
]
TOPICS = ("Pumps", "Valves", "Filters", "Sensors", "Motors", "Seals", "Tanks", "Pipes", "Alarms", "Cables", "Heaters", "Fans")


def manual() -> list[tuple[str, int, str]]:
    """A long manual: numbered down to 3.2.1, with headings without a number that come again in each chapter."""
    found = [("Handbook of the Kessa Water Works", 1, "Edition 4"), ("Table of Contents", 2, "1 Pumps ..... 3  2 Valves ..... 9"), ("About This Handbook", 2, "It is for operators.")]
    for one, topic in enumerate(TOPICS, 1):
        found += [(f"{one} {topic}", 2, f"This chapter is about {topic.lower()}."), (f"{one}.1 Overview", 3, f"The works have 14 {topic.lower()}."),
                  (f"{one}.2 Maintenance", 3, ""), (f"{one}.2.1 Every Week", 4, "Look for leaks."), ("Tools", 5, "A lamp and a cloth."), ("Steps", 5, "Switch it off first."),
                  (f"{one}.2.2 Every Year", 4, "Take it apart."), ("Tools", 5, "A set of keys."), ("Steps", 5, "Drain it first."), (f"{one}.3 Faults", 3, "Call the engineer.")]
    return [*found, ("Appendix A: Forms", 2, ""), ("A.1 Weekly Form", 3, "Date, name, remarks."), ("A.2 Yearly Form", 3, "Date, name, parts."), ("Appendix B: Addresses", 2, "The office is in Kessa.")]


def convert(name: str, headings: list[tuple[str, int, str]]):
    from docling_core.types.doc import DocItemLabel, DoclingDocument

    def write(target: Path) -> dict:
        document = DoclingDocument(name=name)
        for text, _, below in headings:
            document.add_heading(text, level=1)
            if below:
                document.add_text(label=DocItemLabel.TEXT, text=below)
        document.save_as_doclang_archive(target)
        return {"title": headings[0][0], "texts": len(headings), "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

    return write


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="A model, as /model names it: <server>/<model>")
    options.add_argument("--home", help="An empty folder for the data, which stays there, to read the sessions")
    chosen = options.parse_args()
    settings = models.models_file()
    if not models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model):
        print("There is no such model in your models.yaml.")
        return 1
    if chosen.home and Path(chosen.home).exists() and any(Path(chosen.home).iterdir()):
        print("The folder is not empty.")
        return 1
    analysis_operations.install(repair_headings.OPERATION)
    good = True

    def check(what: str, holds: bool) -> None:
        nonlocal good
        good = good and holds
        print(f"{'ok ' if holds else 'NOT'} {what}")

    with tempfile.TemporaryDirectory() as temporary:
        # The models stay those of the user, and all data goes to the temporary folder.
        os.environ["EARTH_EXPLORER_HOME"] = chosen.home or temporary
        models.models_file = lambda: settings
        paths.prepare()
        catalogue = Catalogue(paths.catalogue_file())
        assets, library = AssetStore(catalogue), Library()
        right = {"paper": PAPER, "manual": manual()}
        made = {name: assets.add_document({"type": "web", "key": f"web:https://example.org/{name}", "url": f"https://example.org/{name}"}, "",
                                          convert(name, headings))[0]["id"] for name, headings in right.items()}
        analysis = AnalysisJobs(assets, library)
        jobs = Jobs(catalogue, [analysis.kind], lambda: Speed(4, 8))
        analysis.jobs = jobs
        jobs.start_runner()

        def file_of(name: str, number: int | None = None) -> Path:
            asset = assets.read(made[name])
            return assets.document_path(asset, asset["versions"][-1] if number is None else asset["versions"][number - 1])

        try:
            began = time.monotonic()
            number = analysis.prepare(jobs, {"operation": "repair_headings", "scope": {"documents": list(made.values())}, "model": chosen.model}, "jobs", str(uuid4()))
            jobs.wait(number)
            jobs.start(number, jobs.read(number)["revision"])
            state = jobs.wait(number, seconds=900)
            with catalogue.reading() as db:
                calls = dict(tuple(row) for row in db.execute("SELECT outcome, count(*) FROM analysis_calls WHERE job_no = ? GROUP BY outcome", (number,)))
                page = analysis_results.page(db, number, None, None)
            print(f"    {time.monotonic() - began:.0f} s, requests {calls}")
            for item in jobs.items_page(number, "failed", None, None)["items"]:
                print(f"    failed: {item['reason']}")
            check("the job is done", state == "done")
            if state != "done":
                return 1
            for name, headings in right.items():
                got = library.contents(file_of(name))
                other = {"Study Area", "Climate", "Geology"} if got[3]["level"] == 3 else set()  # Both are right: see PAPER.
                headings = [(text, level + (text in other), below) for text, level, below in headings]
                wrong = [(text, level, each["level"]) for (text, level, _), each in zip(headings, got) if each["level"] != level]
                for text, level, given in wrong[:12]:
                    print(f"    {name}: “{text}” has level {given}, and not {level}")
                check(f"{name}: {len(headings) - len(wrong)} of {len(headings)} headings have the right level", not wrong)
                texts = [[(each.kind, each.text) for each in library.index(file_of(name, version)).elements] for version in (1, None)]
                check(f"{name}: the words and their order are the same", texts[0] == texts[1])
                check(f"{name}: the new file is as valid as the first", archive_editor.problem(file_of(name)) is None)
            for document in page["documents"]:
                reasons = [change["reason"] for change in document["changes"] if change["reason"]]
                print(f"    {len(document['changes'])} changes, {len(reasons)} with a remark: {reasons[:3]}")
            review = {"action_id": str(uuid4()), "revision": page["revision"], "changes": [
                each["id"] for document in page["documents"] for each in document["changes"] if each["state"] == "saved"]}
            document_edits.decide(assets, library, number, "undo", review)
            check("Undo gives back the levels", all({each["level"] for each in library.contents(file_of(name))} == {2} for name in right))
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
