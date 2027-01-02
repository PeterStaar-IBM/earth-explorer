"""The analysis that describes the pictures of documents (plan of the analysis jobs, §6.2): a request for each picture,
with its image, its caption and a little of the text around it. The descriptions become one new version of the document.

A picture without an image in the file, or with one that can't be read, is not described, and is named by its number.
A model that is not known to see images shows first that it does: it reads a number from an image that the app made.
Else it could describe a picture that it never saw, from the caption alone.
"""

import re
from collections.abc import Callable, Mapping
from io import BytesIO
from pathlib import Path
from typing import Any

from earth_explorer import evidence, extract_metadata, models
from earth_explorer.analysis_calls import Halt, StepFailed, Unusable, json_of
from earth_explorer.analysis_operations import Operation, Option, Skip, Stage, Unit
from earth_explorer.analysis_results import Found
from earth_explorer.doclang_io import MAX_IMAGE_BYTES, part_bytes, read_dclx
from earth_explorer.document_edits import Proposed, save
from earth_explorer.document_index import DocumentIndex, Element, Image, Unreadable, read_images
from earth_explorer.documents import DocumentError, picture_data

NAME = "describe_pictures"
CHECK = "check"
WHICH_NUMBER = "Which number is in this image? Answer with the number only."
# Smaller ones are lines, bullets and icons. One that is named by its number is described anyway.
SMALLEST = 32
SHORTEST, LONGEST = 15, 1_600
# Of the text around an element, the captions, and the words that the converter read in a picture.
AROUND, CAPTION, INSIDE, MOST_MENTIONS = 500, 1_000, 800, 3
# What a request can't do for one picture or table doesn't keep the others from being saved.
ONLY_THIS = ("refused", "invalid", "too_large")
UNSEEN = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")

PROMPT = f"""You describe a picture of a document for people who can't see it, and for search. {extract_metadata.DATA}
That is also true of words in the picture.

Say first what it is, such as a photo, a map, a line chart or a diagram, and what it shows. Then say what matters in
it: for a chart its axes with their units, its series and the trend; for a diagram its parts and how they are
connected; for a map its area and its legend. Give a number only when it is printed in the picture: never read one off
a curve or a bar. Say only what you see. The caption and the text around it help you to understand the picture; don't
repeat them, and don't add what only they say. Write 1 to 5 plain sentences in the language of the document, without
"The image shows".

Answer with JSON only: {{"description": "..."}}
When you can't see or recognise it: {{"description": null, "why": "in a few words"}}"""

WRITE = Option(
    "choice", "Save", "fill_missing", ("fill_missing", "overwrite", "review"),
    ("where there is no description", "overwrite the descriptions that are there", "only after your review"),
    hint="overwrite only when the user asks to overwrite or replace the descriptions that are there. "
         "review only when the user asks to check the results before they are saved")
FOCUS = Option("text", "What to look at", hint="what the user wants to know of each one, if they said so")


# What a model gets beside the picture or the table

def around(index: DocumentIndex, element: Element, name: str = r"fig(?:ure|\.)?") -> str:
    """The section, the caption, the text next to an element, and the places that name it, such as Figure 3."""
    captions = " ".join(each.text for each in index.elements if each.kind == "caption" and each.inside == element.order)[:CAPTION]
    texts = [each for each in index.body() if each.kind in ("text", "list_item") and each.text]
    before = next((each for each in reversed(texts) if each.order < element.order), None)
    after = next((each for each in texts if each.order > element.order), None)
    # Without a sentence of the document, a model that sees only names and numbers chooses a language of its own.
    sample = max((each.text[:200] for each in texts), key=len, default="")
    said = [("The language of the document is that of these words from it", sample), ("Section", " > ".join(index.section_of(element))), ("Caption", captions),
            ("Text before it", before and f"{'… ' if len(before.text) > AROUND else ''}{before.text[-AROUND:]}"), ("Text after it", after and after.text[:AROUND])]
    if label := re.match(rf"\s*{name}\s*(\d+\w?)\b", captions, re.IGNORECASE):
        mention = re.compile(rf"\b{name}\s*{label[1]}\b", re.IGNORECASE)
        named = [each.text[max(0, found.start() - AROUND // 2):found.end() + AROUND // 2] for each in texts
                 if each not in (before, after) and (found := mention.search(each.text))]
        said += [("Text that names it", text) for text in named[:MOST_MENTIONS]]
    return "\n".join(f"{title}: {' '.join(text.split())}" for title, text in said if text)


def description_of(answer: Any) -> tuple[str | None, str | None]:
    """The description of an answer, or why there is none."""
    if not isinstance(answer, dict) or "description" not in answer:
        raise Unusable('Answer with {"description": "..."}.')
    text = answer["description"]
    if text is None:
        why = answer.get("why")
        return None, f"The model could not describe it: {' '.join(why.split())[:300]}" if isinstance(why, str) and why.strip() else \
            "The model could not describe it."
    # Some models write characters that nobody sees into words, which then can't be found.
    text = " ".join(UNSEEN.sub("", text).split()) if isinstance(text, str) else ""
    if len(text) < SHORTEST:
        raise Unusable("Write a description of 1 to 5 sentences.")
    if len(text) > LONGEST:
        raise Unusable(f"Write at most {LONGEST:,} characters.")
    return text, None


def wanted(kind: str, request: dict[str, Any], elements: list[Element], stays: Callable[[Element], Any] | None = None) -> tuple[list[Element], list[int]]:
    """The elements of a kind that a job is about, each number once, and those that stay as they are: that have a
    description, unless something else tells."""
    stays = stays or (lambda element: request["options"]["write"] == "fill_missing" and element.description)
    parts, found = request.get("parts") or {}, {}
    for element in elements:
        if element.kind == kind and element.number and element.number not in found and ("numbers" not in parts or element.number in parts["numbers"]):
            found[element.number] = element
    there = sorted(number for number, element in found.items() if stays(element))
    return [found[number] for number in sorted(found) if number not in there], there


def writes(what: str) -> Any:
    def said(request: dict[str, Any]) -> str:
        how = {"review": "Nothing is saved before you accept it.",
               "overwrite": "Each document gets one new version with the descriptions, also in place of those that are there.",
               "fill_missing": "Each document gets one new version with the descriptions. Those that are there stay."}[request["options"]["write"]]
        return f"{how} The {what} and the text stay as they are, and each description can be undone."
    return said


# The steps

def choose(index: DocumentIndex, images: Mapping[str, Image | None], request: dict[str, Any]) -> tuple[list[Element], dict[str, Any]]:
    """The pictures to describe, and the numbers of the others with why. images: document_index.read_images."""
    elements, there = wanted("picture", request, index.elements)
    chosen, notes = [], {"missing_images": [], "unreadable_images": [], "small_images": [], "described_before": there}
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
        chosen.append(element)
    return chosen, {name: numbers for name, numbers in notes.items() if numbers}


def units(index: DocumentIndex, request: dict[str, Any], source: dict[str, Any]) -> list[Unit]:
    chosen, notes = choose(index, read_images(source["path"], index.elements), request)
    if not chosen:
        if notes.get("described_before") and len(notes) == 1:
            raise Skip("Its pictures have descriptions already.", "described")
        why = [f"{len(notes[name])} {text}" for name, text in (
            ("described_before", "with a description"), ("missing_images", "without an image in the file"),
            ("unreadable_images", "with an image that can't be read"), ("small_images", "too small to describe")) if notes.get(name)]
        raise Skip(f"There is no picture to describe: {', '.join(why)}." if why else "It has no pictures.", "nothing_found")
    return [*([] if request["sees_images"] else [Unit(CHECK, CHECK, "whether the model sees images")]),
            *(Unit(f"picture:{element.number}", "picture", f"picture {element.number}", {"path": element.path}) for element in chosen)]


def reads(digits: str, text: str) -> bool:
    """Whether an answer has the number of a test image, also as 4 821 or 4,821."""
    return digits in re.findall(r"\d+", re.sub(r"(?<=\d)[\s,.](?=\d)", "", text))


def test_image(digits: str) -> dict[str, Any]:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (480, 240), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((12, 12, 467, 227), outline="black", width=4)
    draw.text((240, 120), digits, fill="black", font=ImageFont.load_default(120), anchor="mm")
    return picture_data(image)


async def check_eyes(context: Any) -> dict[str, Any]:
    """Asks for a number in an image, once for a job. Stops the job when the model doesn't see it."""
    item = context.item

    def known() -> bool:
        with context.jobs.catalogue.reading() as db:
            return db.execute("SELECT 1 FROM analysis_units WHERE job_no = ? AND stage = ? AND state = 'done' LIMIT 1",
                              (item.job_no, CHECK)).fetchone() is not None

    if await context.local(known):
        return {"stage": CHECK}
    digits = str(1000 + int(item.operation_id.replace("-", "")[:8], 16) % 9000)

    def read(text: str) -> bool:
        if not reads(digits, text):
            raise Unusable("That is not the number in the image. Look at the image again, and answer with its number only.")
        return True

    try:
        await context.ask([{"role": "user", "content": [
            {"type": "text", "text": WHICH_NUMBER},
            context.image(await context.local(test_image, digits), "a made image with a number")]}], read)
    except StepFailed as failure:
        raise Halt(f"{context.step.route.name} doesn't see images: it could not read a number from one. No picture was looked at. "
                   f"Choose another model for {context.operation.title} in /model, and ask for a new job.") from failure
    await context.local(models.remember_sight, *context.caller.routes.find(context.step.route))  # So the chat knows it too.
    return {"stage": CHECK}


def load(path: Path, element: Element) -> dict[str, Any]:
    """The image as it is in the file, for a model: at most 1,600 pixels wide and high."""
    from PIL import Image

    try:
        content = part_bytes(read_dclx(path), element.image, MAX_IMAGE_BYTES)
        with Image.open(BytesIO(content)) as image:
            image.load()
            if image.mode not in ("RGB", "L"):  # On white: the lines of many diagrams are on nothing.
                image = image.convert("RGBA")
                paper = Image.new("RGBA", image.size, "white")
                paper.alpha_composite(image)
                image = paper.convert("RGB")
            return picture_data(image)
    except (Unreadable, OSError, ValueError, Image.DecompressionBombError, SyntaxError, DocumentError) as error:
        raise Unreadable("Its image can't be read.") from error


async def run(context: Any, unit: Unit) -> dict[str, Any]:
    if unit.stage == CHECK:
        return await check_eyes(context)
    element = context.index.by_path[unit.selector["path"]]
    result = {"stage": "picture", "number": element.number, "text": None}
    try:
        image = await context.local(load, context.path, element)
    except Unreadable as error:
        return {**result, "reason": str(error), "unreadable": True}
    inside = " ".join(each.text for each in context.index.elements if each.inside == element.order and each.kind != "caption" and each.text)[:INSIDE]
    about = "\n".join(filter(None, (around(context.index, element), f"Words in the picture, as a program read them: {inside}" if inside else "")))
    focus = context.request["options"]["focus"]
    try:
        text, reason = await context.ask([
            {"role": "system", "content": f"{PROMPT}{f'{chr(10) * 2}What the user wants to know: {focus}' if focus else ''}"},
            {"role": "user", "content": [
                {"type": "text", "text": f"Picture {element.number} of the document “{context.source['title']}”.\n{about}"},
                context.image(image, f"picture {element.number} of {context.source['asset_id'][:8]}_v{context.source['number']}")]},
        ], lambda said: description_of(json_of(said)))
    except StepFailed as failure:
        if failure.code not in ONLY_THIS:
            raise
        text, reason = None, failure.reason
    return {**result, "text": text, "reason": reason}


def finish(context: Any, results: list[dict[str, Any]]) -> None:
    described, unreadable, images = [], [], read_images(context.path, context.index.elements)
    for position, result in enumerate(results, 1):
        if result["stage"] == CHECK:
            continue
        if result.get("unreadable"):
            unreadable.append(result["number"])
        element = context.index.numbered("picture", result["number"])
        found = Found(result["text"], [evidence.picture_evidence(context.index, context.path, element.handle, images=images)], position, "inferred") if result["text"] else None
        described.append(Proposed("picture", result["number"], result["text"], found, result.get("reason")))
    notes = choose(context.index, images, context.request)[1]
    if unreadable:
        notes["unreadable_images"] = sorted([*notes.get("unreadable_images", []), *unreadable])
    save(context, described, notes)


OPERATION = Operation(
    NAME, "Describe pictures",
    "Looks at each picture of each document, and writes a description of it into a new version of the document. It needs a model that sees images", 1,
    (Stage(CHECK, "Checking the model", ("check", "checks"), input_characters=1_000, output_tokens=4_000, timeout=120, images=1),
     Stage("picture", "Looking at pictures", ("picture", "pictures"), input_characters=12_000, output_tokens=6_000, timeout=240, images=1, together="pictures")),
    units, run, finish, options={"write": WRITE, "focus": FOCUS}, writes="Each document gets one new version with the descriptions.",
    writes_for=writes("pictures"), skips={"described": "Their pictures have descriptions already"}, parts="picture",
)
