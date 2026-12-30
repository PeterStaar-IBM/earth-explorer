"""Checks the analyses describe_pictures and describe_tables with a real model server: made-up pictures and tables whose
content is known, a picture without its image and one that is broken (plan of the analysis jobs, §9.3). Run it by hand;
it is not part of the tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-descriptions.py --model "<server>/<vision model>"

The server is of your models.yaml. It gets only the made-up pictures and tables, about 20 requests, which may cost money.
The jobs run in a data home of its own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from uuid import uuid4

from earth_explorer import analysis_operations, analysis_results, archive_editor, describe_pictures, describe_tables, document_edits, models, paths
from earth_explorer.analysis_jobs import AnalysisJobs
from earth_explorer.assets import AssetStore
from earth_explorer.documents import Library
from earth_explorer.jobs import Jobs
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue


def drawing(kind: str):
    """A made-up picture. Its content is in SEEN, and never in its caption."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 600), "white")
    draw, font, small = ImageDraw.Draw(image), ImageFont.load_default(34), ImageFont.load_default(26)
    if kind == "bars":
        draw.text((450, 40), "Rainfall by town", fill="black", font=font, anchor="mm")
        draw.line((120, 80, 120, 500, 840, 500), fill="black", width=3)
        draw.text((20, 60), "mm", fill="black", font=small)
        for place, (town, value) in enumerate((("Ardale", 210), ("Brenwick", 380), ("Corvo", 120))):
            left = 180 + place * 220
            draw.rectangle((left, 500 - value, left + 120, 500), fill="steelblue")
            draw.text((left + 60, 480 - value), str(value), fill="black", font=small, anchor="mm")
            draw.text((left + 60, 530), town, fill="black", font=small, anchor="mm")
    elif kind == "flow":
        for place, name in enumerate(("Crusher", "Furnace", "Condenser")):
            left = 40 + place * 290
            draw.rectangle((left, 240, left + 230, 340), outline="black", width=4)
            draw.text((left + 115, 290), name, fill="black", font=font, anchor="mm")
            if place < 2:
                draw.line((left + 230, 290, left + 290, 290), fill="black", width=4)
                draw.polygon(((left + 290, 290), (left + 272, 280), (left + 272, 300)), fill="black")
    elif kind == "shapes":
        draw.ellipse((90, 170, 350, 430), fill="red")
        draw.polygon(((650, 150), (520, 430), (780, 430)), fill="green")
    return image


# The words that a right description has: one of each group. The captions don't have them.
SEEN = {
    "bars": (("bar",), ("Ardale",), ("Brenwick",), ("Corvo",), ("380",)),
    "flow": (("Crusher",), ("Furnace",), ("Condenser",)),
    "shapes": (("red",), ("circle", "disc", "disk"), ("green",), ("triangle",)),
}
SMALL = [["Well", "Depth (m)", "Porosity (%)"], ["Kessa-1", "1,240", "12.5 ± 0.3"], ["Kessa-2", "2,310", "<5"], ["Lorn-7", "880", "31.4 ± 1.1"]]
# Long enough to be read in parts. The highest value is in the last one.
LONG = [["Station", "Remark", "Wind (m/s)"], *([f"ST-{number:03}", "The mast was checked, and its cups were cleaned and oiled. " * 3, f"{3 + number % 7}.{number % 10}"]
                                                for number in range(1, 180)), ["ST-999", "On the ridge.", "48.6"]]


def convert(target: Path) -> dict:
    from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData
    from docling_core.types.doc.document import ImageRef

    document = DoclingDocument(name="Made-up report")
    document.add_heading("Made-up report", level=1)
    document.add_text(label=DocItemLabel.TEXT, text="This report has pictures and tables whose content is known.")
    for number, kind in enumerate(("bars", "flow", "flow", "shapes", "shapes"), 1):
        caption = document.add_text(label=DocItemLabel.CAPTION, text=f"Figure {number}. A drawing.")
        document.add_picture(image=ImageRef.from_pil(drawing(kind), dpi=72), caption=caption)
    for rows in (SMALL, LONG):
        document.add_table(data=TableData(num_rows=len(rows), num_cols=3, table_cells=[
            TableCell(text=words, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                      column_header=r == 0) for r, line in enumerate(rows) for c, words in enumerate(line)]))
    whole = target.with_name("whole")
    document.save_as_doclang_archive(whole)
    # Picture 3 has no image, and that of picture 5 is broken.
    with zipfile.ZipFile(whole) as old, zipfile.ZipFile(target, "w") as new:
        images = sorted((name for name in old.namelist() if name.startswith("assets/")), key=lambda name: old.read("document.xml").find(name.encode()))
        for member in old.infolist():
            content = old.read(member)
            if member.filename == "document.xml":
                content = content.replace(f'<src uri="{images[2]}"/>'.encode(), b"", 1)
            if member.filename == images[4]:
                content = b"broken"
            if member.filename != images[2]:
                new.writestr(member, content)
    whole.rename(paths.home() / "trash" / f"{uuid4()}.dclx")
    return {"title": "Made-up report", "texts": 2, "tables": 2, "original_sha256": "ab" * 32, "original_bytes": 1}


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="A model that sees images, as /model names it: <server>/<model>")
    options.add_argument("--home", help="An empty folder for the data, which stays there, to read the sessions")
    chosen = options.parse_args()
    settings = models.models_file()
    if not models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model):
        print("There is no such model in your models.yaml.")
        return 1
    for each in (describe_pictures, describe_tables):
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
        # The models stay those of the user, and all data goes to the temporary folder.
        os.environ["EARTH_EXPLORER_HOME"] = chosen.home or temporary
        models.models_file = lambda: settings
        paths.prepare()
        catalogue = Catalogue(paths.catalogue_file())
        assets, library = AssetStore(catalogue), Library()
        source = {"type": "web", "key": "web:https://example.org/report", "url": "https://example.org/report"}
        paper = assets.add_document(source, "", convert)[0]["id"]
        analysis = AnalysisJobs(assets, library)
        jobs = Jobs(catalogue, [analysis.kind], lambda: Speed(4, 8))
        analysis.jobs = jobs
        jobs.start_runner()

        def newest() -> Path:
            asset = assets.read(paper)
            return assets.document_path(asset, asset["versions"][-1])

        def page(number: int) -> dict:
            with catalogue.reading() as db:
                return analysis_results.page(db, number, None, None)

        try:
            began, numbers = time.monotonic(), []
            for operation in ("describe_pictures", "describe_tables"):
                numbers.append(analysis.prepare(jobs, {"operation": operation, "scope": {"documents": [paper]}, "model": chosen.model}, "jobs", str(uuid4())))
                jobs.wait(numbers[-1])
            for number in numbers:
                jobs.start(number, jobs.read(number)["revision"])
            states = [jobs.wait(number, seconds=600) for number in numbers]
            for number in numbers:
                with catalogue.reading() as db:
                    calls = dict(tuple(row) for row in db.execute("SELECT outcome, count(*) FROM analysis_calls WHERE job_no = ? GROUP BY outcome", (number,)))
                print(f"    {jobs.read(number)['title']}: requests {calls}")
                for item in jobs.items_page(number, "failed", None, None)["items"]:
                    print(f"    failed: {item['reason']}")
            print(f"    {time.monotonic() - began:.0f} s for both jobs")
            check("both jobs are done", states == ["done", "done"])
            if states != ["done", "done"]:
                return 1
            said = library.descriptions(newest())
            for (kind, number), text in said.items():
                print(f"    {kind} {number}: {text}")
            for number, kind in ((1, "bars"), (2, "flow"), (4, "shapes")):
                text = said.get(("picture", number), "").casefold()
                check(f"picture {number} is described as it is", all(any(word.casefold() in text for word in words) for words in SEEN[kind]))
            notes = page(numbers[0])["documents"][0]["notes"]
            check("the pictures without an image keep their numbers", (notes.get("missing_images"), notes.get("unreadable_images")) == ([3], [5]))
            text = said.get(("table", 1), "")
            check("table 1 has the highest porosity with its error and its well", "31.4 ± 1.1" in text and "Lorn-7" in text)
            check("no other well than Kessa-2, with <5, has the lowest porosity", "lowest is 12.5" not in text and "lowest porosity is 12.5" not in text)
            check("the descriptions are in English", all(set(each.casefold().split()) & {"the", "a", "and"} for each in said.values()))
            check("table 2, which was read in parts, has the highest wind", "48.6" in said.get(("table", 2), "") and "ST-999" in said.get(("table", 2), ""))
            check("the two jobs made one version each", len(assets.read(paper)["versions"]) == 3)
            check("the new file is as valid as the first", archive_editor.problem(newest()) is None)
            done = page(numbers[0])
            review = {"action_id": str(uuid4()), "revision": done["revision"], "changes": [
                each["id"] for each in done["documents"][0]["changes"] if each["state"] == "saved"]}
            document_edits.decide(assets, library, numbers[0], "undo", review)
            check("Undo takes back the pictures only", {kind for kind, _ in library.descriptions(newest())} == {"table"})
            sessions = "".join(each.read_text() for each in (paths.sessions_dir() / "jobs").rglob("*.jsonl"))
            check("the sessions name the images, without their data", "picture 1 of" in sessions and "base64" not in sessions)
            return 0 if good else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
