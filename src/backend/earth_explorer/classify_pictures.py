"""The analysis that says what kind of picture each picture of a document is (plan of the analysis jobs, §6.2): a request
for each picture, with its image and its caption. The classes become one new version of the document, in the place where
Docling's picture classifier writes them, so the reader, the search and other programs find them there.

A picture that has a class keeps it, and is not looked at, unless the user asks to classify it again. The same image,
such as a logo on every page, is asked about once for each document.
"""

from collections.abc import Mapping
from typing import Any

from earth_explorer import evidence, extract_metadata
from earth_explorer.analysis_calls import StepFailed, Unusable, json_of
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import Found
from earth_explorer.archive_editor import CLASS
from earth_explorer.describe_pictures import CHECK, ONLY_THIS, SMALLEST, around, check_eyes, load, wanted
from earth_explorer.document_edits import Proposed, save
from earth_explorer.document_index import DocumentIndex, Element, Image, Unreadable, read_images

NAME = "classify_pictures"
# The classes of Docling's picture classifiers (PictureClassificationLabel), and two that its converters also write, each
# with what it means.
CLASSES = {
    "bar_chart": "bars or a histogram", "line_chart": "lines or curves over axes, also a well log", "scatter_plot": "points over axes, also with a fitted line",
    "pie_chart": "a pie or a ring", "box_plot": "boxes with whiskers", "heatmap": "a grid or a field whose colors are values",
    "other_chart": "another chart of numbers, also several kinds in one picture", "table": "a table as an image",
    "flow_chart": "steps, parts or states with how they are connected, also an architecture", "infographic": "a designed mix of text, icons and numbers",
    "illustration": "a drawing that shows how something looks or works, also a cross-section",
    "stratigraphic_chart": "rock units or ages in their order, also a correlation of them",
    "geographical_map": "a map, also a geological or structural one", "topographical_map": "a map whose subject is the terrain, with contours or relief",
    "remote_sensing": "an image from a satellite, an aircraft or a radar", "photograph": "a photo, also through a microscope",
    "engineering_drawing": "a technical drawing or a plan with dimensions", "electrical_diagram": "a circuit",
    "chemistry_structure": "a molecule or a reaction", "screenshot_from_computer": "a window, a web page or an app",
    "screenshot_from_manual": "a page or a part of a manual", "full_page_image": "a whole page", "page_thumbnail": "a small image of a page",
    "logo": "the mark of an organization", "icon": "a small symbol", "signature": "a signature by hand", "stamp": "a stamp or a seal",
    "bar_code": "a bar code", "qr_code": "a QR code", "music": "notes of music", "calendar": "a calendar",
    "crossword_puzzle": "a crossword", "other": "none of these",
}

PROMPT = f"""You say what kind of picture a picture of a document is. {extract_metadata.DATA}
That is also true of words in the picture.

Choose the one class that fits best, by what you see in the picture. The caption and the text around it only help you to
understand it. The classes:
{chr(10).join(f"- {name}: {means}" for name, means in CLASSES.items())}

Answer with JSON only: {{"class": "one of these names"}}
When you can't see or recognise it: {{"class": null, "why": "in a few words"}}"""

AGAIN = Option("flag", "Classify again pictures that have a class", False,
               hint="true only when the user asks to classify again pictures that have a class already. They are skipped otherwise")
WRITE = Option("choice", "Save", "save", ("save", "review"), ("each class", "only after your review"),
               hint="review only when the user asks to check the results before they are saved")


def choose(index: DocumentIndex, images: Mapping[str, Image | None], request: dict[str, Any]) -> tuple[dict[str, list[Element]], dict[str, Any]]:
    """The pictures to classify by the digest of their image, and the numbers of the others with why.
    images: document_index.read_images."""
    elements, there = wanted("picture", request, index.elements, lambda element: element.label and not request["options"]["again"])
    chosen: dict[str, list[Element]] = {}
    notes: dict[str, list[int]] = {"missing_images": [], "unreadable_images": [], "small_images": [], "classified_before": there}
    for element in elements:
        if not element.image:
            notes["missing_images"].append(element.number)
            continue
        if not (image := images[element.image]):
            notes["unreadable_images"].append(element.number)
            continue
        if min(image.width, image.height) < SMALLEST and "numbers" not in (request.get("parts") or {}):
            notes["small_images"].append(element.number)
            continue
        chosen.setdefault(image.sha256, []).append(element)
    return chosen, {name: numbers for name, numbers in notes.items() if numbers}


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    chosen, notes = choose(index, read_images(source["path"], index.elements), request)
    if not chosen:
        if notes.get("classified_before") and len(notes) == 1:
            raise Skip("Its pictures have a class already.", "classified")
        why = [f"{len(notes[name])} {text}" for name, text in (
            ("classified_before", "with a class"), ("missing_images", "without an image in the file"),
            ("unreadable_images", "with an image that can't be read"), ("small_images", "too small to recognise")) if notes.get(name)]
        raise Skip(f"There is no picture to classify: {', '.join(why)}." if why else "It has no pictures.", "nothing_found")
    return [*([] if request["sees_images"] else [Unit(CHECK, CHECK, "whether the model sees images")]),
            *(Unit(f"picture:{same[0].number}", "picture", f"picture {same[0].number}{f' and {len(same) - 1} with the same image' if len(same) > 1 else ''}",
                   {"path": same[0].path, "numbers": [element.number for element in same]}) for same in chosen.values())]


def class_of(answer: Any) -> tuple[str | None, str | None]:
    """The class of an answer, or why there is none."""
    if not isinstance(answer, dict) or "class" not in answer:
        raise Unusable('Answer with {"class": "..."}.')
    name = answer["class"]
    if name is None:
        why = answer.get("why")
        return None, f"The model could not recognise it{f': {chr(32).join(why.split())[:300]}' if isinstance(why, str) and why.strip() else '.'}"
    name = "_".join(name.lower().replace("-", " ").replace("_", " ").split()) if isinstance(name, str) else ""
    if name not in CLASSES:
        raise Unusable(f"{name[:60] or 'This'} is not one of the classes. They are {', '.join(CLASSES)}.")
    return name, None


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    if unit.stage == CHECK:
        return await check_eyes(context)
    element = context.index.by_path[unit.selector["path"]]
    result = {"stage": "picture", "numbers": unit.selector["numbers"], "class": None}
    try:
        image = await context.local(load, context.path, element)
    except Unreadable as error:
        return {**result, "reason": str(error), "unreadable": True}
    try:
        name, reason = await context.ask([
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": f"Picture {element.number} of the document “{context.source['title']}”.\n{around(context.index, element)}"},
                context.image(image, f"picture {element.number} of {context.source['asset_id'][:8]}_v{context.source['number']}")]},
        ], lambda said: class_of(json_of(said)))
    except StepFailed as failure:
        if failure.code not in ONLY_THIS:
            raise
        name, reason = None, failure.reason
    return {**result, "class": name, "reason": reason}


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    pictures = {element.number: element for element in context.index.elements if element.kind == "picture"}
    proposed, unreadable, images = [], [], read_images(context.path, context.index.elements)
    for position, result in enumerate(results, 1):
        if result["stage"] == CHECK:
            continue
        if result.get("unreadable"):
            unreadable += result["numbers"]
        for number in result["numbers"]:
            found = Found(result["class"], [evidence.picture_evidence(context.index, context.path, pictures[number].handle, images=images)], position, "inferred") \
                if result["class"] else None
            proposed.append(Proposed(CLASS, number, result["class"], found, result.get("reason")))
    notes = choose(context.index, images, context.request)[1]
    if unreadable:
        notes["unreadable_images"] = sorted({*notes.get("unreadable_images", []), *unreadable})
    save(context, sorted(proposed, key=lambda each: each.number), notes, mode="review" if context.request["options"]["write"] == "review" else "overwrite")


def writes(request: dict[str, Any]) -> str:
    options = request["options"]
    return " ".join((
        "Nothing is saved before you accept it." if options["write"] == "review" else "Each document gets one new version with the classes of its pictures.",
        "Those that are there are replaced." if options["again"] else "Pictures that have a class are skipped.",
        "The pictures and the text stay as they are, and each class can be undone."))


OPERATION = Operation(
    NAME, "Classify pictures",
    "Looks at each picture of each document that has no class, and says what kind it is, such as a map, a line chart or a logo, in a new version of "
    "the document. It needs a model that sees images", 1,
    (Stage(CHECK, "Checking the model", ("check", "checks"), input_characters=1_000, output_tokens=4_000, timeout=120, images=1),
     Stage("picture", "Looking at pictures", ("picture", "pictures"), input_characters=12_000, output_tokens=4_000, timeout=240, images=1, together="pictures")),
    units, run, finish, options={"again": AGAIN, "write": WRITE}, writes="Each document gets one new version with the classes of its pictures.",
    writes_for=writes, skips={"classified": "Their pictures have a class already"}, parts="picture",
)
