"""Checks the analyses classify_pictures and classify_types with a real model server: made-up pictures and documents whose
kind is known, and how much faster one document is with several agents (plan of the analysis jobs, §9.3). Run it by hand;
it is not part of the tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-classes.py --model "<server>/<vision model>"

The server is of your models.yaml. It gets only the made-up pictures and texts, about 25 requests, which may cost money.
The jobs run in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from earth_explorer import analysis_operations, archive_editor, classify_pictures, classify_types, document_metadata, models, paths
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.document_types import PLACES
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

# What each picture is. A second class that is right too comes after it. The logo is there twice.
PICTURES = (("bars", {"bar_chart"}), ("logo", {"logo", "icon"}), ("flow", {"flow_chart"}), ("curve", {"line_chart"}), ("points", {"scatter_plot"}),
            ("map", {"geographical_map", "topographical_map"}), ("logo", {"logo", "icon"}), ("window", {"screenshot_from_computer"}))

# Made-up documents: their paragraphs, and the types that are right.
DOCUMENTS = {
    "Slow Rivers": (["Journal of River Science 12 (2021) 44-61", "Ada Fenn and Ruben Holt, Institute of Rivers, Kessa", "Abstract. We measured the sand of a river at nine weirs.",
                     "1 Introduction. Weirs slow a river down.", "2 Methods. We took 90 samples.", "3 Results. The sand is finer above a weir.", "References. Holt, R. (2015). Beds."],
                    {"research.literature.journal_article"}),
    "Sand and Weirs": (["Dissertation submitted for the degree of Doctor of Philosophy", "University of Kessa, Faculty of Earth Sciences, 2022", "Ada Fenn",
                        "Supervisor: Prof. R. Holt", "Declaration. This thesis is my own work.", "Chapter 1. Introduction"], {"research.literature.thesis"}),
    "Invoice 2044": (["Kessa Pumps Ltd.", "Invoice number 2044, date 3 May 2023", "Bill to: Water Works of Lorn", "2 pumps at 410.00 each: 820.00", "VAT 20%: 164.00",
                      "Total due: 984.00. Please pay within 30 days."], {"financial.billing.commercial_invoice"}),
    "Changing a Filter": (["Standard Operating Procedure SOP-17, revision 4", "Purpose. This procedure says how operators change a filter.", "1. Switch the pump off.",
                           "2. Close valve A.", "3. Take the filter out and note the time in the log.", "Approved by: Head of Operations"], {"technical.procedures.sop"}),
    "Kessa-1": (["Final Well Report, well Kessa-1", "Operator: Lorn Energy. Spud date 4 March 2019. Total depth 2,310 m.", "Drilling history. The 12 1/4 inch section was drilled to 1,240 m.",
                 "Logging. Gamma ray and density logs were run.", "Testing. Drill stem test 1 flowed water."], {"technical.geoscience.well_report"}),
    "Meeting of 4 June": (["Minutes of the board meeting of the Kessa Garden Club", "Present: A. Fenn, R. Holt, J. Marr", "1. The minutes of the last meeting were approved.",
                           "2. The club buys a new shed. Action: J. Marr.", "The meeting ended at 21:10."], {"communications.admin.minutes"}),
    "Grandmother's Soup": (["Ingredients: two onions, four carrots, a spoon of butter.", "Cut the onions and fry them in the butter.", "Add the carrots and a litre of water, and cook for forty minutes."],
                           None),
}


def drawing(kind: str):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 600), "white")
    draw, font, small = ImageDraw.Draw(image), ImageFont.load_default(34), ImageFont.load_default(24)
    if kind in ("bars", "curve", "points"):
        draw.line((120, 60, 120, 500, 840, 500), fill="black", width=3)
        for place in range(6):
            draw.text((80, 500 - place * 80), str(place * 10), fill="black", font=small, anchor="mm")
            draw.text((180 + place * 120, 530), "ABCDEF"[place] if kind == "bars" else str(place * 5), fill="black", font=small, anchor="mm")
        if kind == "bars":
            for place, value in enumerate((210, 380, 120, 300, 90, 250)):
                draw.rectangle((150 + place * 115, 500 - value, 220 + place * 115, 500), fill="steelblue")
        elif kind == "curve":
            draw.line([(120 + x, 300 - 150 * math.sin(x / 90)) for x in range(0, 700, 4)], fill="crimson", width=4)
            draw.line([(120 + x, 420 - x * 0.35) for x in range(0, 700, 4)], fill="navy", width=4)
        else:
            for place in range(70):
                x, y = 140 + (place * 97) % 680, (place * 53) % 90
                draw.ellipse((x - 6, 440 - x * 0.4 + y - 6, x + 6, 440 - x * 0.4 + y + 6), fill="darkgreen")
    elif kind == "flow":
        for place, name in enumerate(("Crusher", "Furnace", "Condenser")):
            left = 40 + place * 290
            draw.rectangle((left, 240, left + 230, 340), outline="black", width=4)
            draw.text((left + 115, 290), name, fill="black", font=font, anchor="mm")
            if place < 2:
                draw.line((left + 230, 290, left + 290, 290), fill="black", width=4)
                draw.polygon(((left + 290, 290), (left + 272, 280), (left + 272, 300)), fill="black")
    elif kind == "logo":
        draw.ellipse((300, 60, 600, 360), fill="orange")
        draw.polygon(((450, 100), (360, 310), (540, 310)), fill="white")
        draw.text((450, 450), "KESSA PUMPS", fill="orange", font=ImageFont.load_default(80), anchor="mm")
    elif kind == "map":
        draw.rectangle((20, 20, 880, 580), fill="lightblue", outline="black", width=3)
        draw.polygon(((120, 120), (420, 70), (760, 160), (800, 420), (520, 520), (200, 470)), fill="palegoldenrod", outline="black")
        draw.line((250, 100, 330, 260, 300, 400, 380, 500), fill="blue", width=5)
        for x, y, town in ((330, 200, "Ardale"), (600, 250, "Brenwick"), (520, 420, "Corvo")):
            draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill="red")
            draw.text((x + 14, y - 14), town, fill="black", font=small)
        draw.text((90, 540), "SEA OF LORN", fill="navy", font=small)
        draw.line((640, 555, 800, 555), fill="black", width=5)
        draw.text((720, 535), "50 km", fill="black", font=small, anchor="mm")
        draw.text((840, 70), "N", fill="black", font=font, anchor="mm")
        draw.polygon(((840, 90), (828, 125), (852, 125)), fill="black")
    elif kind == "window":
        draw.rectangle((40, 40, 860, 560), fill="#f4f4f4", outline="gray", width=3)
        draw.rectangle((40, 40, 860, 90), fill="#d0d0d0")
        for place, color in enumerate(("red", "gold", "green")):
            draw.ellipse((60 + place * 34, 54, 82 + place * 34, 76), fill=color)
        draw.text((450, 65), "Settings", fill="black", font=small, anchor="mm")
        for place, name in enumerate(("File", "Edit", "View", "Help")):
            draw.text((60 + place * 90, 105), name, fill="black", font=small)
        for place, name in enumerate(("User name", "Password")):
            draw.text((100, 200 + place * 90), name, fill="black", font=small)
            draw.rectangle((300, 190 + place * 90, 760, 235 + place * 90), fill="white", outline="gray", width=2)
        for left, name, color in ((480, "Cancel", "#dddddd"), (640, "OK", "#4a90e2")):
            draw.rectangle((left, 440, left + 130, 490), fill=color)
            draw.text((left + 65, 465), name, fill="black", font=small, anchor="mm")
    return image


def convert(title: str, texts: list[str], pictures: tuple = ()):
    from docling_core.types.doc import DocItemLabel, DoclingDocument
    from docling_core.types.doc.document import ImageRef

    def write(target: Path) -> dict:
        document = DoclingDocument(name=title)
        document.add_title(title)
        for text in texts:
            document.add_text(label=DocItemLabel.TEXT, text=text)
        for kind, _ in pictures:
            document.add_picture(image=ImageRef.from_pil(drawing(kind), dpi=72))
        document.save_as_doclang_archive(target)
        return {"title": title, "texts": len(texts), "tables": 0, "original_sha256": "ab" * 32, "original_bytes": 1}

    return write


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="A model that sees images, as /model names it: <server>/<model>")
    options.add_argument("--home", help="An empty folder for the data, which stays there, to read the sessions")
    chosen = options.parse_args()
    settings = models.models_file()
    if not models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model):
        print("There is no such model in your models.yaml.")
        return 1
    if chosen.home and Path(chosen.home).exists() and any(Path(chosen.home).iterdir()):
        print("The folder is not empty.")
        return 1
    for each in (classify_pictures, classify_types):
        analysis_operations.install(each.OPERATION)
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
        assets, library, speed = AssetStore(catalogue), Library(), [Speed(4, 8)]

        def add(name: str, write) -> str:
            url = f"https://example.org/{uuid4()}"
            return assets.add_document({"type": "web", "key": f"web:{url}", "url": url}, "", write)[0]["id"]

        reports = [add("report", convert("Made-up report", ["It has pictures whose kind is known."], PICTURES)) for _ in range(2)]
        others = {name: add(name, convert(name, texts)) for name, (texts, _) in DOCUMENTS.items()}
        analysis = AnalysisJobs(assets, library)
        jobs = Jobs(catalogue, [analysis.kind], lambda: speed[0])
        analysis.jobs = jobs
        jobs.start_runner()

        def do(operation: str, documents: list[str]) -> tuple[int, float]:
            number = analysis.prepare(jobs, {"operation": operation, "scope": {"documents": documents}, "model": chosen.model}, "jobs", str(uuid4()))
            jobs.wait(number)
            began = time.monotonic()
            jobs.start(number, jobs.read(number)["revision"])
            state = jobs.wait(number, seconds=600)
            took = time.monotonic() - began
            with catalogue.reading() as db:
                calls = dict(tuple(row) for row in db.execute("SELECT outcome, count(*) FROM analysis_calls WHERE job_no = ? GROUP BY outcome", (number,)))
            print(f"    {jobs.read(number)['title']}, {speed[0].agents} agents: {took:.1f} s, requests {calls}")
            for item in jobs.items_page(number, "failed", None, None)["items"]:
                print(f"    failed: {item['reason']}")
            check("the job is done", state == "done")
            return number, took

        def newest(asset_id: str) -> Path:
            asset = assets.read(asset_id)
            return assets.document_path(asset, asset["versions"][-1])

        try:
            _, together = do("classify_pictures", reports[:1])
            speed[0] = Speed(4, 1)
            _, alone = do("classify_pictures", reports[1:])
            speed[0] = Speed(4, 8)
            check(f"one document is done sooner with several agents: {together:.1f} s and {alone:.1f} s", together < alone)
            for report in reports:
                labels = [element.label for element in library.index(newest(report)).elements if element.kind == "picture"]
                for number, ((kind, right), label) in enumerate(zip(PICTURES, labels), 1):
                    if label not in right:
                        print(f"    picture {number} ({kind}) is called {label}")
                count = sum(label in right for (_, right), label in zip(PICTURES, labels))
                check(f"{count} of {len(PICTURES)} pictures have the right class", count == len(PICTURES))
                check("in one new version, as valid as the first", len(assets.read(report)["versions"]) == 2 and archive_editor.problem(newest(report)) is None)
            do("classify_types", list(others.values()))
            with catalogue.reading() as db:
                found = {asset_id: each.get("document_type") for asset_id, each in document_metadata.read(db, list(others.values())).items()}
            for name, (_, right) in DOCUMENTS.items():
                got = found.get(others[name])
                if right is None:
                    print(f"    {name}, which no type is made for: {got}")
                else:
                    check(f"{name}: {got}", got in {PLACES[each].path for each in right})
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
