"""The tools that measure pictures of documents: where a map or a cross-section is on Earth (georeference.py), and the
numbers of a chart (chart_reading.py). What they find can become the data of the picture, in a new version of the
document, and a saved table.

A model looks at the picture and says what is where, in pixels of the image that it got. The positions and numbers are
calculated here. The answer has the picture with all that was used drawn over it, so that the model can check itself.
"""

import asyncio
import math
from collections.abc import Callable, Sequence
from functools import cached_property
from typing import Any
from uuid import NAMESPACE_OID, uuid4, uuid5

from earth_explorer import archive_editor, document_edits, document_index
from earth_explorer.archive_editor import DATA, Edit, NotEdited
from earth_explorer.assets import reference
from earth_explorer.chart_reading import HEX, Axis, Box, Chart, Series, Unreadable
from earth_explorer.chart_reading import axis as axis_of
from earth_explorer.chart_reading import bars, dots, line, slices, straight
from earth_explorer.documents import DocumentError, picture_data
from earth_explorer.editing import checked_rows
from earth_explorer.georeference import KM, Arrow, Bar, Level, Observations, Point, Section, Tick, cut, solve
from earth_explorer.permissions import When, told

MOST_FEATURES, MOST_VERTICES = 100, 900
MOST_SHOWN_ROWS = 60
# Of a job or a document at once: more would be slow to draw.
MOST_SHOWN_MAPS = 100
MOST_SERIES, MOST_CATEGORIES = 30, 200
SHAPES = ("point", "line", "polygon")
# The rows of a map that are not its features: the places that it was placed with, and its edge.
KNOWN, FRAME = "known place", "map edge"
CHARTS = ("line", "scatter", "bar", "pie")


def problem(text: str) -> Exception:
    from earth_explorer.tools import ToolError

    return ToolError(text)


# What a model gives

def number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise problem(f"{name} must be a number.")
    return float(value)


def objects(value: Any, name: str, most: int) -> list[dict[str, Any]]:
    value = [] if value is None else value
    if not isinstance(value, list) or not all(isinstance(each, dict) for each in value) or len(value) > most:
        raise problem(f"{name} must be a list of at most {most} objects.")
    return value


def text_of(value: Any, name: str, most: int = 200) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else str(value) if type(value) in (int, float) else ""
    if not text or len(text) > most:
        raise problem(f"{name} must be text of at most {most} characters.")
    return text


class Picture:
    """The picture that a call is about, and its pixels: as the model counts them, and as they are in the file."""

    def __init__(self, box: Any, arguments: dict[str, Any]) -> None:
        found = box.assets.resolve(arguments.get("document"), "unstructured")
        if not found:
            raise problem(told("There is no document with this document_id.", When("list_assets", "Use list_assets to see them.")))
        self.asset, self.version = found
        self.path = box.assets.document_path(*found)
        self.number = arguments.get("picture")
        if type(self.number) is not int:
            raise problem("picture must be the number of a picture, such as 2, from a [Picture 2] line of the text.")
        try:
            self.about = box.library.picture(self.path, self.number)
            image = box.library.image(self.path, self.number)
        except DocumentError as error:
            raise problem(str(error)) from error
        # A clear background is white, as people see it.
        if image.mode in ("RGBA", "LA", "P"):
            from PIL import Image

            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
        self.image = image.convert("RGB")
        size = arguments.get("image_size") or [self.about["width"], self.about["height"]]
        if not isinstance(size, list) or len(size) != 2 or min(number(each, "image_size") for each in size) < 1:
            raise problem("image_size must be [width, height].")
        self.size = [float(each) for each in size]
        self.scale = self.image.width / self.size[0], self.image.height / self.size[1]

    @cached_property
    def lines(self) -> tuple[list[float], list[float]]:
        """The grid lines, axes and frames of a chart: their x and their y, in pixels of the file."""
        import numpy as np

        return straight(np.asarray(self.image))

    def at(self, value: Any, name: str) -> tuple[float, float]:
        """A pixel [x, y] of the model, as a pixel of the file."""
        if not isinstance(value, list) or len(value) != 2:
            raise problem(f"{name} must be a pixel [x, y].")
        x, y = (number(each, name) for each in value)
        if not (-1 <= x <= self.size[0] + 1 and -1 <= y <= self.size[1] + 1):
            raise problem(f"{name} [{x:g}, {y:g}] is outside of the image, which is {self.size[0]:g} x {self.size[1]:g} pixels.")
        return x * self.scale[0], y * self.scale[1]

    def box(self, value: Any, name: str) -> Box:
        if not isinstance(value, list) or len(value) != 4:
            raise problem(f"{name} must be [left, top, right, bottom] in pixels.")
        left, top = self.at(value[:2], name)
        right, bottom = self.at(value[2:], name)
        if left >= right or top >= bottom:
            raise problem(f"{name} must be [left, top, right, bottom] in pixels, with left before right and top above bottom.")
        return Box(left, top, right, bottom)

    def drawn(self, shapes: Sequence[tuple[str, Sequence[tuple[float, float]], str, str]]) -> str:
        """The picture with these over it: what kind, its pixels, its name and its color. As a data URL."""
        from PIL import Image, ImageDraw

        most = 1_600 / max(self.image.size)
        image = self.image if most >= 1 else self.image.resize([max(1, round(side * most)) for side in self.image.size], Image.LANCZOS)
        most = min(most, 1)
        image, size = image.copy(), max(1, round(max(image.size) / 500))
        pen = ImageDraw.Draw(image)
        for kind, pixels, name, color in shapes:
            places = [(x * most, y * most) for x, y in pixels]
            if kind in ("line", "polygon") and len(places) > 1:
                whole = [*places, places[0]] if kind == "polygon" else places
                pen.line(whole, "white", 3 * size)
                pen.line(whole, color, size)
            for x, y in places if kind in ("point", "dots") or len(places) < 30 else ():
                pen.ellipse((x - 2 * size - 1, y - 2 * size - 1, x + 2 * size + 1, y + 2 * size + 1), color, "white")
            if name and places:
                pen.text((places[0][0] + 4 * size, places[0][1] + 2 * size), name[:40], color, font_size=max(10, 6 * size + 6), stroke_width=2, stroke_fill="white")
        return picture_data(image)["image"]


# Saving what was found

def plain(value: Any) -> str:
    """A value as the document has it."""
    return "" if value is None else f"{value:.10g}" if isinstance(value, (int, float)) else " ".join(str(value).split())


def saving(box: Any, picture: Picture, arguments: dict[str, Any], question: Any = None) -> tuple[dict[str, Any], dict[str, Any], str | None] | None:
    """The version that gets the data, and the data that its picture has now. None: nothing is to be saved in the
    document. Checked before anything is measured."""
    if arguments.get("save_in_document") is not True or question and question.hold:
        return None
    asset = picture.asset
    latest = asset["versions"][-1]
    index = box.library.index(box.assets.document_path(asset, latest))
    element = archive_editor.element_of(index, DATA, picture.number)
    if element is None:
        raise problem(f"Picture {picture.number} is not in the latest version of this document.")
    if element.data and arguments.get("replace") is not True:
        raise problem(told("This picture has data already.", When("read_document", "See it with read_document and picture."),
                           "To put this in its place, use replace: when the user asks for it, or to correct what you saved yourself."))
    return asset, latest, element.data


def save(box: Any, picture: Picture, target: tuple[dict[str, Any], dict[str, Any], str | None], header: list[str], rows: list[list[Any]],
         made_by: str, effect: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Makes the next version of the document, with these rows in the picture."""
    asset, latest, before = target
    after = document_index.rows_text([[plain(each) for each in row] for row in (header, *rows)])
    try:
        done = document_edits.publish(box.assets, box.library, asset["id"], latest["number"], [Edit(DATA, picture.number, before, after)], made_by, None, effect)
    except NotEdited as error:
        raise problem(f"The data could not be saved in the document. {error}") from error
    if done.refused:
        raise problem(f"The data could not be saved in the document. {done.refused[0][1]}")
    asset = box.assets.read(asset["id"])
    return asset, next(each for each in asset["versions"] if each["number"] == (done.number or latest["number"]))


async def keep(box: Any, picture: Picture, arguments: dict[str, Any], target: Any, columns: list[tuple[str, str]], rows: list[list[Any]],
               made_by: str, notify: Callable[[dict[str, Any]], None], question: Any, call_id: str | None) -> dict[str, Any]:
    """Saves the rows where the call says: in the document, as a table, or nowhere."""
    from earth_explorer.tools import describe_table_for_model, report_dataset, text_argument

    found: dict[str, Any] = {}
    if question and question.hold:
        if arguments.get("save_in_document") is True:
            question.hold(columns, rows)
            found["saved"] = "Kept. The app saves it in the document when the other pictures are done. Another one with save_in_document takes its place."
        return found
    title = text_argument(arguments, "save_as") if arguments.get("save_as") else None
    if target:
        # The same call makes no second version.
        effect = str(uuid5(NAMESPACE_OID, f"{question.request_id}:{call_id}:{made_by}")) if question and call_id else str(uuid4())
        asset, version = await asyncio.to_thread(save, box, picture, target, [name for name, _ in columns], rows, made_by, effect)
        report_dataset("updated", asset, version)
        notify({"library": {"changed": 1}})
        found["document_id"] = reference(asset, version)
        found["saved"] = f"In picture {picture.number}, in version {version['number']} of the document. The earlier versions stay as they are."
    if title:
        asset, version = picture.asset, picture.version
        named = [{"name": name, "kind": kind} for name, kind in columns]
        recipe = {"type": "extracted", "inputs": [{"id": asset["id"], "version": version["number"], "title": asset["title"]}]}
        saved, saved_version = await asyncio.to_thread(box.assets.add_table, title, named, checked_rows(named, rows), recipe,
                                                       f"From {asset['origin'].get('url') or asset['title']}")
        report_dataset("created", saved, saved_version)
        found["table"] = describe_table_for_model(saved, saved_version)
    return found


def listed(columns: list[tuple[str, str]], rows: list[list[Any]]) -> dict[str, Any]:
    return {"columns": [name for name, _ in columns], "rows": rows[:MOST_SHOWN_ROWS], "total_rows": len(rows)}


def check_sight(question: Any) -> None:
    if question and not question.sees:
        raise problem("This model can't see images, so it can't measure one. Nothing was done. Tell the user to choose a model with Vision, for the chat "
                      "or for this agent in /agents.")


# Maps and sections

def known_places(picture: Picture, arguments: dict[str, Any]) -> tuple[Point, ...]:
    found = []
    for each in objects(arguments.get("places"), "places", 50):
        name = text_of(each.get("name"), "The name of a place")
        lat, lon = number(each.get("latitude"), f"The latitude of {name}"), number(each.get("longitude"), f"The longitude of {name}")
        if abs(lat) > 90 or abs(lon) > 180:
            raise problem(f"The position of {name} is not on Earth: latitude is from -90 to 90, and longitude from -180 to 180.")
        found.append(Point(*picture.at(each.get("pixel"), f"The pixel of {name}"), lat, lon, name))
    return tuple(found)


def edge_numbers(picture: Picture, arguments: dict[str, Any]) -> tuple[Tick, ...]:
    found = []
    for each in objects(arguments.get("edge_numbers"), "edge_numbers", 100):
        axis, value = each.get("axis"), number(each.get("degrees"), "degrees")
        if axis not in ("longitude", "latitude") or abs(value) > (180 if axis == "longitude" else 90):
            raise problem("Each of edge_numbers has an axis, longitude or latitude, and its degrees as a number, below 0 for west and south.")
        found.append(Tick(*picture.at(each.get("pixel"), f"The pixel of {axis} {value:g}"), axis, value))
    return tuple(found)


def scale_bar(picture: Picture, arguments: dict[str, Any]) -> Bar | None:
    each = arguments.get("scale_bar")
    if each is None:
        return None
    if not isinstance(each, dict) or each.get("unit") not in KM or number(each.get("length"), "The length of the scale bar") <= 0:
        raise problem(f"scale_bar needs the pixels from and to, its length, and its unit: {', '.join(KM)}.")
    bar = Bar(*picture.at(each.get("from"), "The start of the scale bar"), *picture.at(each.get("to"), "The end of the scale bar"), each["length"] * KM[each["unit"]])
    if bar.length < 5:
        raise problem("The two ends of the scale bar are at the same place.")
    return bar


def north_of(picture: Picture, arguments: dict[str, Any]) -> Arrow | None:
    each = arguments.get("north")
    if each is not None:
        if not isinstance(each, dict):
            raise problem("north needs the pixels of the tail and the tip of the arrow.")
        arrow = Arrow(*picture.at(each.get("tail"), "The tail of the north arrow"), *picture.at(each.get("tip"), "The tip of the north arrow"))
        if math.hypot(arrow.x2 - arrow.x1, arrow.y2 - arrow.y1) < 5:
            raise problem("The tail and the tip of the north arrow are at the same place.")
        return arrow
    return Arrow(0, 100, 0, 0, True) if arguments.get("north_up") is True else None


def features_of(picture: Picture, arguments: dict[str, Any]) -> list[tuple[str, str, list[tuple[float, float]]]]:
    found, total = [], 0
    for each in objects(arguments.get("features"), "features", MOST_FEATURES):
        name, shape, pixels = text_of(each.get("name"), "The name of a feature"), each.get("type"), each.get("pixels")
        least = {"point": 1, "line": 2, "polygon": 3}.get(shape)
        if least is None:
            raise problem(f"The type of {name} must be {', '.join(SHAPES)}.")
        # Some models give a point without the outer list.
        if shape == "point" and isinstance(pixels, list) and len(pixels) == 2 and not isinstance(pixels[0], list):
            pixels = [pixels]
        if not isinstance(pixels, list) or len(pixels) < least or shape == "point" and len(pixels) > 1:
            raise problem(f"{name} is a {shape}, so its pixels are {'one [x, y]' if shape == 'point' else f'a list of {least} or more [x, y]'}.")
        places = [picture.at(pixel, f"A pixel of {name}") for pixel in pixels]
        if shape == "polygon" and len(places) > 3 and places[0] == places[-1]:
            places.pop()
        found.append((name, shape, places))
        total += len(places)
    if total > MOST_VERTICES:
        raise problem(f"These features have {total:,} pixels, and at most {MOST_VERTICES} can be placed at once. Use fewer for the same shape.")
    return found


# A known place that is farther off than this part of the width was probably read wrong, or is another place.
WORTH_A_LOOK = 0.02
MAP_COLUMNS = [("name", "text"), ("type", "text"), ("point", "number"), ("latitude", "number"), ("longitude", "number"), ("uncertainty_km", "number")]
PIXEL_COLUMNS = [("x_pixel", "number"), ("y_pixel", "number")]


def degrees(value: float, off_km: float) -> float:
    """Without digits that the uncertainty makes meaningless: one more than it has."""
    return round(value, max(1, min(6, 1 - math.floor(math.log10(max(off_km, 1e-4) / 111)))))


def placed_on_map(picture: Picture, arguments: dict[str, Any], features: list[Any]) -> tuple[list[list[Any]], dict[str, Any]]:
    points = known_places(picture, arguments)
    fit = solve(Observations(picture.image.width, picture.image.height, points, edge_numbers(picture, arguments),
                             scale_bar(picture, arguments), north_of(picture, arguments)))
    rows = []
    edge = [(FRAME, FRAME, corners(picture.box(arguments["map_area"], "map_area")))] if arguments.get("map_area") is not None else []
    for name, shape, pixels in (*features, *edge):
        for index, (x, y) in enumerate(pixels, 1):
            (lat, lon), off = fit.place(x, y), fit.off_by(x, y)
            rows.append([name, shape, index, degrees(lat, off), degrees(lon, off), float(f"{off:.2g}"), round(x, 1), round(y, 1)])
    rows += [[each.name, KNOWN, 1, each.lat, each.lon, None, round(each.x, 1), round(each.y, 1)] for each in points]
    (worst, off), *_ = fit.residuals or [("", 0.0)]
    look = [f"{worst} is {off / picture.scale[0]:.0f} pixels from where the rest puts it. Look at its pixels in the image again, and whether it is "
            "the same place as the one that was looked up, before you save this."] if fit.checked and off > WORTH_A_LOOK * picture.image.width else []
    how = {"turned": "moved, turned and scaled", "edges": "by the numbers at its edges", "sheared": "moved, turned, and scaled differently in its two directions"}[fit.shape]
    about = {
        "status": "checked" if fit.checked else "approximate",
        "fit": how, "km_per_pixel": float(f"{fit.km_per_pixel * picture.scale[0]:.3g}"),
        "off_by_pixels": {name: round(value / picture.scale[0], 1) for name, value in fit.residuals[:10]} if fit.checked else None,
        "notes": [*([] if fit.checked else ["Nothing was left to check this with. Another known place or edge number would show whether it is right."]), *look, *fit.notes],
    }
    return rows, {name: value for name, value in about.items() if value}


def corners(box: Box) -> list[tuple[float, float]]:
    return [(box.left, box.top), (box.right, box.top), (box.right, box.bottom), (box.left, box.bottom)]


def placed_on_section(picture: Picture, arguments: dict[str, Any], features: list[Any]) -> tuple[list[list[Any]], dict[str, Any], str | None]:
    points = known_places(picture, arguments)
    levels = [Level(picture.at([0, each.get("pixel")], "The pixel of a number of the vertical axis")[1], number(each.get("value"), "The value of a number of the vertical axis"))
              for each in objects(arguments.get("vertical_numbers"), "vertical_numbers", 50)]
    bearing = None if arguments.get("bearing") is None else number(arguments["bearing"], "bearing")
    section = cut(picture.image.width, picture.image.height, points, scale_bar(picture, arguments), bearing, levels)
    vertical = text_of(arguments.get("vertical_name") or "depth", "vertical_name", 60) if levels else None
    ends = section.ties[0][0], section.ties[-1][0]
    if arguments.get("map_area") is not None:
        area = picture.box(arguments["map_area"], "map_area")
        ends = area.left, area.right
    elif len(points) == 1:
        ends = 0, picture.image.width
    line_at = sorted({*ends, *(tie[0] for tie in section.ties if ends[0] < tie[0] < ends[1])})

    def row(name: str, shape: str, index: int, x: float, y: float | None) -> list[Any]:
        (lat, lon), off = section.place(x), section.off_by(x)
        level = None if y is None else section.level(y)
        return [name, shape, index, degrees(lat, off), degrees(lon, off), float(f"{off:.2g}"), float(f"{section.along(x):.4g}"),
                *([None if level is None else float(f"{level:.4g}")] if vertical else []), round(x, 1), None if y is None else round(y, 1)]

    rows = [row("section line", "line", index, x, None) for index, x in enumerate(line_at, 1)]
    for name, shape, pixels in features:
        rows += [row(name, f"{shape} in the section", index, x, y) for index, (x, y) in enumerate(pixels, 1)]
    for each in points:
        found = row(each.name, KNOWN, 1, each.x, each.y)
        found[3:6] = each.lat, each.lon, None
        rows.append(found)
    return rows, {"status": "approximate", "length_km": float(f"{section.km[-1]:.4g}"), "notes": section.notes}, vertical


def shapes_of(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """What the data of a map has to draw on the globe. A section is its line and its points: the ground above them."""
    where = {name: index for index, name in enumerate(header)}
    if not {"latitude", "longitude"} <= set(where):
        return []
    found: list[dict[str, Any]] = []
    before = None
    for row in rows:
        try:
            place = [float(row[where["longitude"]]), float(row[where["latitude"]])]
        except (TypeError, ValueError):
            continue
        if not (abs(place[0]) <= 180 and abs(place[1]) <= 90):
            continue
        name = str(row[where["name"]]) if "name" in where else ""
        said = str(row[where["type"]]) if "type" in where else "point"
        shape = {FRAME: "polygon", "point in the section": "point", KNOWN: None}.get(said, said)
        if shape not in SHAPES:
            continue
        # The points of one shape follow each other, and count from 1.
        first = shape == "point" or "point" not in where or str(row[where["point"]]) in ("1", "1.0")
        if first or before != (name, said):
            found.append({"name": name, "type": shape, "edge": said == FRAME, "positions": []})
        found[-1]["positions"].append(place)
        before = name, said
    return [each for each in found if len(each["positions"]) >= {"point": 1, "line": 2, "polygon": 3}[each["type"]]]


def show(picture: Picture, header: Sequence[str], rows: Sequence[Sequence[Any]], arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None]) -> int:
    shapes = shapes_of(header, rows)
    if not shapes:
        raise problem("There is nothing to show on the globe: the data of this picture has no features with a latitude and a longitude.")
    notify({"shapes": {"label": f"Picture {picture.number} of {picture.asset['title']}"[:200], "document": reference(picture.asset, picture.version),
                       "picture": picture.number, "features": shapes, "keep": arguments.get("keep_existing") is True}})
    return len(shapes)


async def locate_map(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None], question: Any, call_id: str | None) -> tuple[dict[str, Any], str]:
    check_sight(question)
    kind = arguments.get("kind") or "map"
    if kind not in ("map", "section"):
        raise problem("kind must be map or section.")
    picture = await asyncio.to_thread(Picture, box, arguments)
    target = await asyncio.to_thread(saving, box, picture, arguments, question)
    features = features_of(picture, arguments)
    vertical = None
    if kind == "map":
        rows, about = placed_on_map(picture, arguments, features)
    else:
        rows, about, vertical = placed_on_section(picture, arguments, features)
    columns = [*MAP_COLUMNS, *([("distance_km", "number"), *([(vertical, "number")] if vertical else [])] if kind == "section" else []), *PIXEL_COLUMNS]
    if len({name for name, _ in columns}) < len(columns):
        raise problem("vertical_name is the name of another column. Use one such as depth (m).")
    drawn = [(shape, pixels, name, "#d6006c") for name, shape, pixels in features]
    drawn += [("point", [(each.x, each.y)], each.name, "#0057d9") for each in known_places(picture, arguments)]
    drawn += [("point", [(each.x, each.y)], f"{each.value:g}", "#0057d9") for each in edge_numbers(picture, arguments)]
    if bar := scale_bar(picture, arguments):
        drawn.append(("line", [(bar.x1, bar.y1), (bar.x2, bar.y2)], f"{bar.km:g} km", "#0057d9"))
    image = await asyncio.to_thread(picture.drawn, drawn)
    kept = await keep(box, picture, arguments, target, columns, rows, "locate_map", notify, question, call_id)
    shown = show(picture, [name for name, _ in columns], rows, arguments, notify) if arguments.get("show") is True else 0
    return {
        "document_id": reference(picture.asset, picture.version), "picture": picture.number, **about, **listed(columns, rows), **kept,
        **({"shown_on_the_globe": shown} if shown else {}), "check": "The image shows what was used: blue for what is known, and red for the features. If something is "
        "beside its place, correct its pixels and call this again.", "image": image,
    }, f"Picture {picture.number} placed{' and saved in the document' if target else ''}, {about['status']}"


def placed_by(box: Any, job: Any) -> list[tuple[str, int]]:
    """The pictures whose places a job saved: the document, as it is now, and the number."""
    from earth_explorer.tools import found_job

    number = found_job(box, job)
    with box.assets.catalogue.reading() as db:
        rows = db.execute("SELECT DISTINCT c.asset_id, a.current_number, c.field FROM analysis_changes c JOIN assets a USING (asset_id) WHERE c.job_no = ? "
                          "AND c.field LIKE 'data:%' AND c.state IN ('saved', 'accepted', 'unchanged') AND a.state = 'live' ORDER BY c.ordinal", (number,)).fetchall()
    return [(f"{row['asset_id'][:8]}_v{row['current_number']}", int(row["field"].partition(":")[2])) for row in rows]


async def show_all_places(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None]) -> tuple[dict[str, Any], str]:
    """The maps of a job, or of a document, together on the globe."""
    if arguments.get("job"):
        wanted = await asyncio.to_thread(placed_by, box, arguments["job"])
    else:
        found = box.assets.resolve(arguments.get("document"), "unstructured")
        if not found:
            raise problem(told("Give a document_id, or a job.", When("list_assets", "list_assets shows the documents.")))
        data = await asyncio.to_thread(box.library.data, box.assets.document_path(*found))
        wanted = [(reference(*found), number) for number in sorted(data)]
    shown, keep = [], arguments.get("keep_existing") is True
    for document, number in wanted[:MOST_SHOWN_MAPS]:
        picture = await asyncio.to_thread(Picture, box, {"document": document, "picture": number})
        data = picture.about.get("data")
        if not data or not shapes_of(data[0], data[1:]):
            continue  # The numbers of a chart, or undone since.
        count = show(picture, data[0], data[1:], {"keep_existing": keep or bool(shown)}, notify)
        shown.append({"document_id": document, "picture": number, "features": count})
    if not shown:
        raise problem("There is nothing to show on the globe: no picture of it has data with places.")
    more = {"note": f"Only the first {MOST_SHOWN_MAPS} of {len(wanted)} were looked at."} if len(wanted) > MOST_SHOWN_MAPS else {}
    return {"shown_on_the_globe": shown, **more}, f"{len(shown)} {'map' if len(shown) == 1 else 'maps'} on the globe"


async def show_picture_places(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None]) -> tuple[dict[str, Any], str]:
    if arguments.get("picture") is None or arguments.get("job"):
        return await show_all_places(box, arguments, notify)
    picture = await asyncio.to_thread(Picture, box, arguments)
    data = picture.about.get("data")
    if not data:
        raise problem(told("This picture has no data with places yet.", When("locate_map", "Place it first with locate_map, and save_in_document.")))
    count = show(picture, data[0], data[1:], arguments, notify)
    return {"shown_on_the_globe": count, "document_id": reference(picture.asset, picture.version), "picture": picture.number}, \
        f"{count} {'feature' if count == 1 else 'features'} of picture {picture.number} on the globe"


# Charts

# How far a number of an axis can be from its line, as a part of the image, and still be meant to be on it.
SNAP = 0.012
# Farther, and it may still belong to it: the model has to look.
BESIDE = 0.05


def chart_axis(picture: Picture, value: Any, name: str, across: bool, notes: list[str]) -> tuple[Axis, str]:
    """An axis and its name. across: its numbers are at different x, and not at different y."""
    if not isinstance(value, dict):
        raise problem(f"{name} needs numbers: two or more that are printed at the axis, each with its pixel.")
    ticks = []
    # A model sees only roughly where a number is, but its grid line or the end of its axis is there exactly.
    lines, size, scale = (picture.lines[0], picture.image.width, picture.scale[0]) if across else (picture.lines[1], picture.image.height, picture.scale[1])
    beside = []
    for each in objects(value.get("numbers"), f"The numbers of {name}", 60):
        pixel = number(each.get("pixel"), f"The pixel of a number of {name}")
        where = picture.at([pixel, 0] if across else [0, pixel], f"The pixel of a number of {name}")
        place = where[0 if across else 1]
        nearest = min(lines, key=lambda other: abs(other - place), default=place)
        if abs(nearest - place) <= SNAP * size:
            place = nearest
        elif abs(nearest - place) <= BESIDE * size:
            beside.append(f"{each.get('value'):g} at {place / scale:.0f} (the line: {nearest / scale:.0f})")
        ticks.append((place, number(each.get("value"), f"The value of a number of {name}")))
    label = text_of(value["label"], f"The label of {name}", 90) if value.get("label") else ""
    there = f"The chart has straight lines at {'x' if across else 'y'} = {', '.join(f'{each / scale:.0f}' for each in lines[:30])}." if lines else ""
    if beside:
        notes.append(f"Numbers of {name} are beside a straight line of the chart: {'; '.join(beside)}. When a number belongs to that line, such as a grid line or the end of "
                     "the axis, give the pixel of the line: else all values are off.")
    try:
        return axis_of(name.split("_")[0] if name != "right_axis" else "right", ticks, value.get("log") is True, size), label
    except Unreadable as error:
        raise Unreadable(f"{error} {there}".strip()) from error


def named_columns(names: Sequence[str]) -> list[str]:
    """Each once: a table can't have two columns with one name."""
    found: list[str] = []
    for name in names:
        other, count = name, 1
        while other.casefold() in {each.casefold() for each in found}:
            count += 1
            other = f"{name} ({count})"
        found.append(other)
    return found


def printed(each: dict[str, Any], name: str, count: int | None) -> list[float | None] | None:
    values = each.get("values")
    if values is None:
        return None
    if not isinstance(values, list) or not values or count is not None and len(values) != count:
        raise problem(f"The values of {name} must be {f'{count} numbers, one for each category' if count is not None else 'numbers'}. Use null where there is none.")
    return [None if value is None else number(value, f"A value of {name}") for value in values]


def chart_of(picture: Picture, arguments: dict[str, Any], kind: str) -> Chart:
    """The image as a chart. Lying bars are read as standing ones, with x and y swapped."""
    import numpy as np

    area = picture.box(arguments["plot_area"], "plot_area") if arguments.get("plot_area") is not None else None
    without = [picture.box(each, "Each of leave_out") for each in arguments.get("leave_out") or []] if isinstance(arguments.get("leave_out") or [], list) else []
    pixels = np.asarray(picture.image)
    if kind == "pie":
        return Chart(pixels, None, without)
    if area is None:
        raise problem("plot_area is needed: [left, top, right, bottom] of the area inside the axes.")
    if kind == "bar" and arguments.get("horizontal") is True:
        turn = lambda box: Box(box.top, box.left, box.bottom, box.right)  # noqa: E731
        return Chart(pixels.transpose(1, 0, 2), turn(area), [turn(each) for each in without])
    return Chart(pixels, area, without)


def measured(picture: Picture, chart: Chart, arguments: dict[str, Any], kind: str) -> tuple[list[tuple[str, str]], list[list[Any]], list[Series], list[str]]:
    """The columns and rows of a chart, its series with their pixels, and what there is to know."""
    import numpy as np

    given = objects(arguments.get("series"), "series", MOST_SERIES)
    if not given:
        raise problem("Give the series of the chart: the lines, the groups of dots or bars, or the slices, each with its name and its color.")
    names = named_columns([text_of(each.get("name"), "The name of a series", 80) for each in given])
    lying = kind == "bar" and arguments.get("horizontal") is True
    if kind == "pie":
        return pie(picture, chart, arguments, given, names)
    notes: list[str] = []

    def color_of(each: dict[str, Any], name: str) -> Any:
        if each.get("points") is not None or not each.get("color") and each.get("at") is None:
            return None
        at = picture.at(each["at"], f"The pixel of {name}") if each.get("at") is not None else None
        return chart.color(name, each.get("color") if isinstance(each.get("color"), str) else None, at[::-1] if lying and at else at)

    colors = [color_of(each, name) for each, name in zip(given, names)]
    for index, color in enumerate(colors):
        for other in range(index):
            if color is not None and colors[other] is not None and np.linalg.norm(color - colors[other]) < 20:
                raise problem(f"{names[other]} and {names[index]} have the same color in the image, so they can't be told apart by it. Give a pixel on each with at, "
                              "or the points of both.")
    masks = [None if color is None else chart.mask(color, [other for other in colors if other is not None and other is not color]) for color in colors]

    if kind == "bar":
        return bar_chart(picture, arguments, given, names, masks, lying, notes)
    x, x_label = chart_axis(picture, arguments.get("x_axis"), "x_axis", True, notes)
    left, y_label = chart_axis(picture, arguments.get("y_axis"), "y_axis", False, notes)
    right, right_label = chart_axis(picture, arguments["right_axis"], "right_axis", False, notes) if arguments.get("right_axis") is not None else (None, "")
    at = arguments.get("at_x")
    if at is not None:
        if not isinstance(at, list) or not 1 <= len(at) <= 200:
            raise problem("at_x must be a list of 1 to 200 values of x.")
        at = [number(each, "A value of at_x") for each in at]
        if x.log and min(at) <= 0:
            raise problem("The x axis is logarithmic, so the values of at_x are above 0.")
    elif kind == "line":
        # The same places for all lines, so that they are one table.
        at = [x.rounded(chart.box.left + (chart.box.right - chart.box.left) * part / 40) for part in range(41)]
    found, labels = [], []
    for each, name, mask in zip(given, names, masks):
        if each.get("axis") == "right" and right is None:
            raise problem(f"{name} is on the right axis: give right_axis with its numbers.")
        y, label = (right, right_label) if each.get("axis") == "right" else (left, y_label)
        labels.append(label)
        if mask is not None:
            found.append(line(chart, name, mask, x, y, at) if kind == "line" else dots(name, mask, x, y))
            continue
        picked = each.get("points")
        if not isinstance(picked, list) or not 1 <= len(picked) <= 500:
            raise problem(f"Give the color of {name}, a pixel on it with at, or its points: 1 to 500 pixels [x, y].")
        places = [picture.at(pixel, f"A point of {name}") for pixel in picked]
        found.append(Series(name, [(x.rounded(a), y.rounded(b)) for a, b in places], list(places), "picked"))
    notes += [f"{each.name}: {note}" for each in found for note in each.notes]
    if kind == "line" and all(each.how == "traced" for each in found):
        rows = [[value, *(each.values[index][1] for each in found)] for index, value in enumerate(at)]
        rows = [row for row in rows if any(value is not None for value in row[1:])]
        if not rows:
            raise problem("None of these lines has a value there. Check plot_area, at_x and the numbers of the x axis.")
        return columns_of(x_label or "x", "number", names, labels), rows, found, notes
    rows = [[each.name, *pair, each.how] for each in found for pair in each.values if pair[1] is not None]
    if len(rows) > 1_000:
        raise problem(f"This chart has {len(rows):,} points, and at most 1,000 can be read at once. Take fewer series.")
    y_name = labels[0] if len(set(labels)) == 1 and labels[0] else "y"
    titles = named_columns(["series", x_label or "x", y_name, "how"])
    return list(zip(titles, ("text", "number", "number", "text"))), rows, found, notes


def columns_of(first: str, kind: str, names: Sequence[str], labels: Sequence[str]) -> list[tuple[str, str]]:
    """The first column, and one for each series with what its axis says, such as its unit."""
    titles = named_columns([first, *(f"{name}, {label}"[:100] if label and label.casefold() != name.casefold() else name for name, label in zip(names, labels))])
    return [(title, "number" if index else kind) for index, title in enumerate(titles)]


def bar_chart(picture: Picture, arguments: dict[str, Any], given: list[dict[str, Any]], names: list[str], masks: list[Any], lying: bool,
              notes: list[str]) -> tuple[list[tuple[str, str]], list[list[Any]], list[Series], list[str]]:
    categories = objects(arguments.get("categories"), "categories", MOST_CATEGORIES)
    if not categories:
        raise problem("A bar chart needs categories: each with its name, and the pixel of the middle of its bars.")
    titles = [text_of(each.get("name"), "The name of a category") for each in categories]
    middles = []
    for each, title in zip(categories, titles):
        pixel = number(each.get("pixel"), f"The pixel of {title}")
        middles.append(picture.at([0, pixel], f"The pixel of {title}")[1] if lying else picture.at([pixel, 0], f"The pixel of {title}")[0])
    texts = [printed(each, name, len(categories)) for each, name in zip(given, names)]
    value_axis, label = (None, "")
    which = "x_axis" if lying else "y_axis"
    if arguments.get(which) is not None:
        value_axis, label = chart_axis(picture, arguments[which], which, lying, notes)
    elif any(text is None for text in texts):
        raise problem(f"{which} is needed, with the numbers of the values. Only bars that all have their number printed can do without.")
    found = []
    for name, mask, text in zip(names, masks, texts):
        seen = bars(name, mask, middles, value_axis, arguments.get("stacked") is True) if value_axis and mask is not None else None
        if text is not None:
            if seen:
                # The printed numbers count. The bars show whether they were read right.
                size = abs(value_axis.value(0) - value_axis.value(picture.image.width if lying else picture.image.height))
                notes += [f"{title}, {name}: {value:g} is printed, but its bar is {measured:g} high." for title, value, (_, measured) in zip(titles, text, seen.values)
                          if value is not None and measured is not None and abs(value - measured) > 0.04 * size]
            found.append(Series(name, [(None, value) for value in text], seen.pixels if seen else [], "printed"))
        elif seen:
            found.append(seen)
        else:
            raise problem(f"Give the color of {name}, a pixel on one of its bars with at, or its values when they are printed.")
    for each in found:
        each.pixels = [None if pixel is None else pixel[::-1] if lying else pixel for pixel in each.pixels]
        empty = [title for title, (_, value) in zip(titles, each.values) if value is None]
        if empty:
            notes.append(f"{each.name} has no bar at {', '.join(empty[:10])}: it is 0, or was not found.")
    rows = [[title, *(each.values[index][1] for each in found)] for index, title in enumerate(titles)]
    return columns_of("category", "text", names, [label] * len(names)), rows, found, notes


def pie(picture: Picture, chart: Chart, arguments: dict[str, Any], given: list[dict[str, Any]], names: list[str]) -> tuple[list[tuple[str, str]], list[list[Any]], list[Series], list[str]]:
    texts, notes = [printed(each, name, 1) for each, name in zip(given, names)], []
    shares: list[float] | None = None
    places: list[Any] = [picture.at(each["at"], f"The pixel of {name}") if each.get("at") is not None else None for each, name in zip(given, names)]
    about = arguments.get("pie")
    if about is not None:
        if not isinstance(about, dict):
            raise problem("pie needs the pixel of its center, and its radius in pixels.")
        middle, radius = picture.at(about.get("center"), "The center of the pie"), number(about.get("radius"), "The radius of the pie") * picture.scale[0]
        colors = []
        for each, name, place in zip(given, names, places):
            color = each.get("color") if isinstance(each.get("color"), str) else None
            colors.append((name, chart.color(name, color, place)))
        shares = slices(chart, colors, middle, radius)
    elif any(text is None for text in texts):
        raise problem("pie is needed, with its center and radius. Only slices that all have their percentage printed can do without.")
    values = [text[0] if text and text[0] is not None else None for text in texts]
    if all(value is not None for value in values):
        whole = sum(values)
        if not 97 <= whole <= 103:
            notes.append(f"The printed percentages are {whole:g}% together.")
        if shares:
            notes += [f"{name}: {value:g}% is printed, but its slice is {share:g}% of the pie." for name, value, share in zip(names, values, shares) if abs(value - share) > 3]
    final = [value if value is not None else share for value, share in zip(values, shares or [None] * len(names))]
    total = None if arguments.get("total") is None else number(arguments["total"], "total")
    columns = [("slice", "text"), ("percent", "number"), *([("value", "number")] if total is not None else []), ("how", "text")]
    rows = [[name, share, *([float(f"{share * total / 100:.4g}")] if total is not None else []), "printed" if value is not None else "traced"]
            for name, share, value in zip(names, final, values)]
    found = [Series(name, [(None, share)], [place], "printed" if value is not None else "traced") for name, share, place, value in zip(names, final, places, values)]
    return columns, rows, found, notes


async def read_chart(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None], question: Any, call_id: str | None) -> tuple[dict[str, Any], str]:
    check_sight(question)
    kind = arguments.get("type")
    if kind not in CHARTS:
        raise problem(f"type must be one of {', '.join(CHARTS)}. Other charts can't be measured.")
    for each in objects(arguments.get("series"), "series", MOST_SERIES):
        if isinstance(each.get("color"), str) and not HEX.fullmatch(each["color"].strip()):
            raise problem("A color is written such as #1f77b4.")
    picture = await asyncio.to_thread(Picture, box, arguments)
    target = await asyncio.to_thread(saving, box, picture, arguments, question)
    chart = await asyncio.to_thread(chart_of, picture, arguments, kind)
    columns, rows, found, notes = await asyncio.to_thread(measured, picture, chart, arguments, kind)
    colors = await asyncio.to_thread(chart.palette)
    palette = ("#d6006c", "#0057d9", "#008a3e", "#b35c00", "#6a1fb5", "#007c8a")
    drawn = [("line" if kind == "line" else "dots", [pixel for pixel in each.pixels if pixel], f"{each.name}: {each.values[0][1]:g}%" if kind == "pie" else each.name, palette[index % len(palette)])
             for index, each in enumerate(found) if any(each.pixels)]
    image = await asyncio.to_thread(picture.drawn, drawn)
    kept = await keep(box, picture, arguments, target, columns, rows, "read_chart", notify, question, call_id)
    lines = {"straight_lines": {name: [round(each / scale) for each in places[:30]] for name, places, scale in zip(("x", "y"), picture.lines, picture.scale)}} \
        if kind != "pie" and any(picture.lines) else {}
    how = {"traced": "measured by the color", "picked": "from the points that you gave", "printed": "as printed in the image"}
    return {
        "document_id": reference(picture.asset, picture.version), "picture": picture.number, "type": kind,
        "how": {each.name: how[each.how] for each in found}, **({"colors_in_the_chart": colors} if colors else {}), **lines, **({"notes": notes[:20]} if notes else {}), **listed(columns, rows), **kept,
        "check": "The image shows what was measured over the chart. If it is not on the lines, dots or bars, correct the plot area, the colors (colors_in_the_chart has those that are there) or the numbers of the axes, and call this again.",
        "image": image,
    }, f"Picture {picture.number}: {len(rows):,} rows from {len(found)} {'series' if kind != 'pie' else 'slices'}{', saved in the document' if target else ''}"
