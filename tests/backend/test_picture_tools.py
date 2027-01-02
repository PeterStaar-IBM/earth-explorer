"""Maps and charts in documents: what is measured in a picture, its table in the document, and the agents that do it. The
pictures are drawn here, so that the right positions and numbers are known. The model is made up."""

import asyncio
import json
import math
import unittest
import zipfile
from types import SimpleNamespace
from uuid import uuid4

import httpx
from earth_explorer import archive_editor, document_edits, document_index, models, picture_tools
from earth_explorer.archive_editor import DATA, Edit, NotEdited
from earth_explorer.assets import reference
from earth_explorer.georeference import distance_bearing, moved
from earth_explorer.main import document_picture_places
from earth_explorer.tools import Question, ToolError
from PIL import Image, ImageDraw
import test_turns
from test_turns import reply

ROWS = [["name", "latitude", "note"], ["Well A", "24.5", "deep & <old>"], ["Well B", "-3", ""]]
BLUE, ORANGE = (31, 119, 180), (255, 127, 14)


def rows_text(rows):
    return document_index.rows_text(rows)


def saved(*images, caption="Figure {}. A picture.", text="Words inside"):
    """Writes a document with these pictures, a table and text after them."""
    def convert(path):
        from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData
        from docling_core.types.doc.document import ImageRef

        document = DoclingDocument(name="paper")
        document.add_title("A paper")
        for number, image in enumerate(images, 1):
            about = document.add_text(label=DocItemLabel.CAPTION, text=caption.format(number))
            picture = document.add_picture(image=ImageRef.from_pil(image, dpi=72), caption=about)
            if text:
                document.add_text(label=DocItemLabel.TEXT, text=text, parent=picture)
        document.add_heading("After them", level=1)
        document.add_table(data=TableData(num_rows=2, num_cols=1, table_cells=[
            TableCell(text=each, start_row_offset_idx=row, end_row_offset_idx=row + 1, start_col_offset_idx=0, end_col_offset_idx=1, column_header=not row)
            for row, each in enumerate(("Depth", "5"))]))
        document.add_text(label=DocItemLabel.TEXT, text="The end.")
        document.save_as_doclang_archive(path)
        return {"title": "A paper", "texts": 3, "tables": 1, "original_sha256": uuid4().hex * 2, "original_bytes": 9, "converter": "docling", "pipeline": "standard"}
    return convert


def plot(draw):
    """A chart of 800 x 600: x from 0 to 10 at 80 to 760, and y from 0 to 100 at 540 to 40."""
    image = Image.new("RGB", (800, 600), "white")
    pen = ImageDraw.Draw(image)
    draw(pen)
    pen.line([(80, 40), (80, 540), (760, 540)], "black", 2)
    return image


AREA = [80, 40, 760, 540]
X = {"label": "Year", "numbers": [{"value": 0, "pixel": 80}, {"value": 10, "pixel": 760}]}
Y = {"label": "Depth (m)", "numbers": [{"value": 0, "pixel": 540}, {"value": 100, "pixel": 40}]}


class PictureToolsTest(unittest.TestCase):
    table, answer, ask = (getattr(test_turns.TurnsTest, name) for name in ("table", "answer", "ask"))

    def setUp(self):
        test_turns.TurnsTest.setUp(self)
        self.events = []

    def paper(self, *images, **options):
        name = uuid4().hex
        origin = {"type": "web", "key": f"web:https://x.org/{name}", "url": f"https://x.org/{name}"}
        return reference(*self.assets.add_document(origin, "CC-BY", saved(*images, **options)))

    def run_tool(self, name, question=None, call_id=None, **arguments):
        found, summary = asyncio.run(getattr(picture_tools, name)(self.box, arguments, self.events.append, *([question, call_id] if name != "show_picture_places" else [])))
        return found

    def refused(self, text, name, **arguments):
        with self.assertRaises(Exception) as error:
            self.run_tool(name, **arguments)
        self.assertIn(text, str(error.exception))

    def path(self, document):
        return self.assets.document_path(*self.assets.resolve(document, "unstructured"))

    # The data of a picture in the file

    def test_the_table_is_added_to_the_picture_and_nothing_else_changes(self):
        document = self.paper(Image.new("RGB", (60, 40), "red"), Image.new("RGB", (60, 40), "blue"))
        asset, version = self.assets.resolve(document, "unstructured")
        other = [["x"], ["1"]]
        done = document_edits.publish(self.assets, self.box.library, asset["id"], 1, [Edit(DATA, 2, None, rows_text(ROWS)), Edit("picture", 1, None, "All red.")], "test", None, str(uuid4()))
        self.assertEqual((done.number, len(done.done), done.refused), (2, 2, []))
        path = self.path(f"{asset['id'][:8]}_v2")
        self.assertEqual(self.box.library.data(path), {2: ROWS})
        self.assertEqual(self.box.library.data(self.path(document)), {})
        self.assertEqual(self.box.library.picture(path, 2)["data"], ROWS)
        text = self.box.library.text(path)
        self.assertIn("[Data of picture 2, measured in the image: 2 rows with name, latitude, note]", text)
        # It is no table of the document, and its words are not in the text.
        self.assertEqual((len(self.box.library.tables(path)), self.box.library.table(path, 1)), (1, [["Depth"], ["5"]]))
        self.assertNotIn("Well A", text)
        self.assertFalse(archive_editor.problems(path))
        # Another one takes its place, and the version before keeps its own.
        done = document_edits.publish(self.assets, self.box.library, asset["id"], 2, [Edit(DATA, 2, rows_text(ROWS), rows_text(other)), Edit(DATA, 1, None, rows_text(other))],
                                      "test", None, str(uuid4()))
        self.assertEqual(self.box.library.data(self.path(f"{asset['id'][:8]}_v3")), {1: other, 2: other})
        self.assertEqual(self.box.library.data(path), {2: ROWS})
        done = document_edits.publish(self.assets, self.box.library, asset["id"], 2, [Edit(DATA, 2, rows_text(ROWS), rows_text([["y"], ["2"]]))], "test", None, str(uuid4()))
        self.assertIn("Somebody else changed this data", done.refused[0][1])
        # The label of the picture can change beside it, and stays when the data changes.
        for number, edit in ((3, Edit("class", 2, None, "geographical_map")), (4, Edit(DATA, 2, rows_text(other), rows_text(ROWS)))):
            document_edits.publish(self.assets, self.box.library, asset["id"], number, [edit], "test", None, str(uuid4()))
        last = self.path(f"{asset['id'][:8]}_v5")
        self.assertEqual((self.box.library.data(last)[2], self.box.library.pictures(last)[1]["labels"]), (ROWS, ["geographical_map"]))
        with self.assets.catalogue.reading() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT after FROM document_edit_changes WHERE kind = 'data' AND item_number = 1")], [rows_text(other)])

    def test_data_that_is_no_table(self):
        document = self.paper(Image.new("RGB", (60, 40), "red"))
        source = self.path(document)
        for wrong in (None, "x", "[]", rows_text([["only a header"]]), rows_text([["a", "b"], ["1"]]), rows_text([["a"], ["two\nlines"]]), '[["a"], [1]]',
                      rows_text([["a"], ["\x00"]]), rows_text([["a"], ["x" * 501]])):
            with self.subTest(wrong=wrong), self.assertRaises(NotEdited):
                archive_editor.edit(source, source.with_name(f"{uuid4()}.dclx"), document_index.build(source), [Edit(DATA, 1, None, wrong)])

    def test_a_file_that_lost_or_changed_something_is_refused(self):
        document = self.paper(Image.new("RGB", (60, 40), "red"))
        source, index = self.path(document), document_index.build(self.path(document))
        target = source.with_name(f"{uuid4()}.dclx")
        wanted = {archive_editor.element_of(index, DATA, 1).path: Edit(DATA, 1, None, rows_text(ROWS))}
        archive_editor.write(source, target, wanted)
        archive_editor.check(source, target, index, wanted)
        for old, new in (("The end.", "The END."), ("Words inside", "Words"), ("24.5", "24.6")):
            broken = source.with_name(f"{uuid4()}.dclx")
            with zipfile.ZipFile(target) as good, zipfile.ZipFile(broken, "w") as bad:
                for member in good.infolist():
                    content = good.read(member)
                    bad.writestr(member, content.replace(old.encode(), new.encode()) if member.filename == "document.xml" else content)
            with self.subTest(old=old), self.assertRaises(NotEdited):
                archive_editor.check(source, broken, index, wanted)

    # Maps

    def sheet(self, width=2000, height=1500):
        """A map larger than what a model gets, 0.1 km for each pixel, with a place in its middle at 24.7, 46.7."""
        def pixel(lat, lon):
            km, bearing = distance_bearing(24.7, 46.7, lat, lon)
            return [(width / 2 + 10 * km * math.sin(math.radians(bearing))) * 0.8, (height / 2 - 10 * km * math.cos(math.radians(bearing))) * 0.8]
        return self.paper(Image.new("RGB", (width, height), "white")), pixel

    def test_a_map_is_placed_saved_and_shown(self):
        document, pixel = self.sheet()
        corners = [(25, 46.2), (25, 46.5), (24.8, 46.5), (24.8, 46.2)]
        wanted = {
            "document": document, "picture": 1, "map_area": [0, 0, 1600, 1200],
            "places": [{"name": "Riyadh", "pixel": pixel(24.7, 46.7), "latitude": 24.7, "longitude": 46.7}],
            # 50 km are 500 pixels of the file, and 400 of the image that the model got.
            "scale_bar": {"from": [100, 1100], "to": [500, 1100], "length": 50, "unit": "km"}, "north": {"tail": [50, 200], "tip": [50, 20]},
            "features": [{"name": "Area 1", "type": "polygon", "pixels": [pixel(*each) for each in corners]}, {"name": "Well A", "type": "point", "pixels": pixel(24.4, 47.1)},
                         {"name": "Profile", "type": "line", "pixels": [pixel(24.3, 46.3), pixel(24.9, 47)]}],
        }
        found = self.run_tool("locate_map", **wanted)
        self.assertEqual((found["status"], found["km_per_pixel"], found["total_rows"]), ("approximate", 0.125, 12))
        self.assertTrue(found["image"].startswith("data:image/"))
        self.assertNotIn("saved", found)
        self.assertEqual((self.events, len(self.assets.resolve(document, "unstructured")[0]["versions"])), ([], 1))
        for row, (lat, lon) in zip(found["rows"], [*corners, (24.4, 47.1), (24.3, 46.3), (24.9, 47)]):
            self.assertLess(distance_bearing(row[3], row[4], lat, lon)[0], 0.3)
            self.assertGreater(row[5], 0)

        question = Question("Local", None, "the question")
        found = self.run_tool("locate_map", question, "c1", **wanted, save_in_document=True, save_as="Places of the map", show=True)
        latest = found["document_id"]
        self.assertTrue(latest.endswith("_v2"))
        data = self.box.library.data(self.path(latest))[1]
        self.assertEqual(data[0], ["name", "type", "point", "latitude", "longitude", "uncertainty_km", "x_pixel", "y_pixel"])
        self.assertEqual([row[:3] for row in data[1:] if row[2] == "1"],
                         [["Area 1", "polygon", "1"], ["Well A", "point", "1"], ["Profile", "line", "1"], ["map edge", "map edge", "1"], ["Riyadh", "known place", "1"]])
        # The pixels of the file, and not of the smaller image.
        self.assertEqual(data[-1][-2:], ["1000", "750"])
        self.assertEqual(found["table"]["rows"], 12)
        self.assertEqual(self.assets.resolve(latest, "unstructured")[1]["edited"]["by"], "locate_map")
        [changed] = [event for event in self.events if "library" in event]
        [shapes] = [event["shapes"] for event in self.events if "shapes" in event]
        self.assertEqual([(each["name"], each["type"], len(each["positions"]), each["edge"]) for each in shapes["features"]],
                         [("Area 1", "polygon", 4, False), ("Well A", "point", 1, False), ("Profile", "line", 2, False), ("map edge", "polygon", 4, True)])
        self.assertLess(distance_bearing(*shapes["features"][1]["positions"][0][::-1], 24.4, 47.1)[0], 0.3)

        # The same call again makes no other version, and another one only with replace.
        target = (self.assets.read(self.assets.resolve(latest, "unstructured")[0]["id"]), self.assets.resolve(document, "unstructured")[1], None)
        self.refused("has data already", "locate_map", **wanted, save_in_document=True)
        self.assertEqual(target[0]["versions"][-1]["number"], 2)
        self.run_tool("locate_map", **{**wanted, "features": wanted["features"][:1]}, save_in_document=True, replace=True)
        self.assertEqual(len(self.box.library.data(self.path(latest.replace("_v2", "_v3")))[1]), 10)

        # From the data alone, for the chat and for the button in the Library.
        self.events.clear()
        self.assertEqual(self.run_tool("show_picture_places", document=latest, picture=1)["shown_on_the_globe"], 4)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(toolbox=self.box)))
        shown = asyncio.run(document_picture_places(request, {"reference": latest, "number": 1}))["result"]["shapes"]
        self.assertEqual(shown, self.events[0]["shapes"])
        self.assertEqual([len(each["positions"]) for each in shown["features"]], [4, 1, 2, 4])
        self.refused("no data with places", "show_picture_places", document=document, picture=1)

    def test_a_map_by_its_edges_in_other_pixels(self):
        # A model that counts from 0 to 1000 in both directions.
        document = self.paper(Image.new("RGB", (800, 400), "white"))
        ticks = [{"axis": "longitude", "degrees": 10 + part, "pixel": [100 * part, 1000]} for part in (0, 5, 10)] + \
            [{"axis": "latitude", "degrees": 5 - part, "pixel": [0, 200 * part]} for part in (0, 3, 5)]
        found = self.run_tool("locate_map", document=document, picture=1, image_size=[1000, 1000], edge_numbers=ticks,
                              features=[{"name": "x", "type": "point", "pixels": [[250, 300]]}])
        self.assertEqual(found["status"], "checked")
        self.assertAlmostEqual(found["rows"][0][3], 3.5, 1)
        self.assertAlmostEqual(found["rows"][0][4], 12.5, 1)
        self.assertEqual(found["rows"][0][-2:], [200, 120])

    def test_what_can_not_be_placed(self):
        document, pixel = self.sheet()
        place = {"name": "Riyadh", "pixel": pixel(24.7, 46.7), "latitude": 24.7, "longitude": 46.7}
        common = {"document": document, "picture": 1}
        for text, more in (
                ("Also give the scale bar", {"places": [place]}), ("outside of the image", {"places": [{**place, "pixel": [1700, 5]}]}),
                ("not on Earth", {"places": [{**place, "latitude": 124}]}), ("must be a number", {"places": [{**place, "latitude": "24"}]}),
                ("must be point, line, polygon", {"features": [{"name": "x", "type": "circle", "pixels": [[1, 1]]}]}),
                ("a list of 3 or more", {"features": [{"name": "x", "type": "polygon", "pixels": [[1, 1], [2, 2]]}]}),
                ("below 0 for west", {"edge_numbers": [{"axis": "x", "degrees": 1, "pixel": [1, 1]}]}),
                ("its unit", {"scale_bar": {"from": [1, 1], "to": [90, 1], "length": 5, "unit": "miles"}}),
                ("There is no picture 9", {"picture": 9}), ("no document", {"document": "3f0c1a2b_v1"}), ("two places", {})):
            with self.subTest(text=text):
                self.refused(text, "locate_map", **{**common, **more})
        self.assertEqual((self.events, len(self.assets.resolve(document, "unstructured")[0]["versions"])), ([], 1))

    def test_a_known_place_that_is_off_is_named(self):
        document, pixel = self.sheet()
        places = [{"name": name, "pixel": pixel(lat, lon), "latitude": lat, "longitude": lon}
                  for name, lat, lon in (("Riyadh", 24.7, 46.7), ("Khurais", 25.0, 47.1), ("Dilam", 24.4, 46.3))]
        def notes():
            return " ".join(self.run_tool("locate_map", document=document, picture=1, places=places,
                                          features=[{"name": "x", "type": "point", "pixels": [[200, 120]]}]).get("notes", []))
        self.assertNotIn("Look at its pixels", notes())
        places[1]["pixel"] = [places[1]["pixel"][0], places[1]["pixel"][1] + 150]
        self.assertIn("Look at its pixels", notes())

    def test_a_section(self):
        document = self.paper(Image.new("RGB", (1000, 400), "white"))
        ends = [{"name": name, "pixel": [x, 20], "latitude": lat, "longitude": lon} for name, x, lat, lon in (("SW", 100, 24, 46), ("NE", 900, 25, 47))]
        found = self.run_tool("locate_map", document=document, picture=1, kind="section", places=ends, vertical_name="depth (km)", show=True, save_in_document=True,
                              vertical_numbers=[{"value": 0, "pixel": 50}, {"value": 6, "pixel": 350}],
                              features=[{"name": "MT 5", "type": "point", "pixels": [[500, 200]]}, {"name": "Top of salt", "type": "line", "pixels": [[200, 100], [800, 150]]}])
        self.assertEqual(found["columns"], ["name", "type", "point", "latitude", "longitude", "uncertainty_km", "distance_km", "depth (km)", "x_pixel", "y_pixel"])
        station = next(row for row in found["rows"] if row[0] == "MT 5")
        half = distance_bearing(24, 46, 25, 47)
        self.assertLess(distance_bearing(station[3], station[4], *moved(24, 46, half[0] / 2, half[1]))[0], 0.5)
        self.assertEqual((round(station[6] - half[0] / 2), station[7]), (0, 3))
        # On the globe is the line on the surface, with the points above it.
        [shapes] = [event["shapes"]["features"] for event in self.events if "shapes" in event]
        self.assertEqual([(each["name"], each["type"]) for each in shapes], [("section line", "line"), ("MT 5", "point")])
        self.events.clear()
        self.run_tool("show_picture_places", document=found["document_id"], picture=1)
        self.assertEqual([len(each["positions"]) for each in self.events[0]["shapes"]["features"]], [2, 1])

    # Charts

    def test_lines(self):
        def draw(pen):
            pen.line([(80, 540), (760, 40)], BLUE, 3)
            pen.line([(80, 140), (760, 340)], ORANGE, 3)
        document = self.paper(plot(draw))
        common = {"document": document, "picture": 1, "type": "line", "plot_area": AREA, "x_axis": X, "y_axis": Y}
        series = [{"name": "Lake", "at": [420, 290]}, {"name": "Sea", "color": "#ff8010"}]
        found = self.run_tool("read_chart", **common, series=series, at_x=[1, 5, 9], save_in_document=True, save_as="Depths")
        self.assertEqual(found["columns"], ["Year", "Lake, Depth (m)", "Sea, Depth (m)"])
        for row, wanted in zip(found["rows"], ((1, 10, 76), (5, 50, 60), (9, 90, 44))):
            self.assertLess(max(abs(a - b) for a, b in zip(row, wanted)), 1, row)
        self.assertEqual(self.box.library.data(self.path(found["document_id"]))[1][0], found["columns"])
        self.assertEqual((found["table"]["rows"], found["how"]["Sea"]), (3, "measured by the color"))
        self.assertEqual(self.run_tool("read_chart", **common, series=series)["total_rows"], 41)
        # A number close to its line is put on it, and one that is farther is named.
        for off, note in ((5, False), (20, True)):
            near = {**Y, "numbers": [Y["numbers"][1], {"value": 0, "pixel": 540 - off}]}
            found = self.run_tool("read_chart", **{**common, "y_axis": near}, series=series, at_x=[5])
            self.assertEqual("beside a straight line" in " ".join(found.get("notes", [])), note)
            self.assertEqual(abs(found["rows"][0][1] - 50) < 1, not note)
        # In black and white, from the points that the model gives.
        picked = self.run_tool("read_chart", **common, series=[{"name": "Lake", "points": [[80, 540], [420, 290]]}])
        self.assertEqual([[row[0], *(round(value) for value in row[1:3]), row[3]] for row in picked["rows"]], [["Lake", 0, 0, "picked"], ["Lake", 5, 50, "picked"]])
        self.refused("have the same color", "read_chart", **common, series=[series[0], {"name": "Other", "at": [250, 415]}])
        self.refused("Give the series", "read_chart", **common, series=[])
        self.refused("plot_area is needed", "read_chart", **{**common, "plot_area": None}, series=series)
        self.refused("such as #1f77b4", "read_chart", **common, series=[{"name": "x", "color": "blue"}])
        self.refused("give right_axis", "read_chart", **common, series=[{**series[0], "axis": "right"}])
        right = self.run_tool("read_chart", **common, series=[series[0], {**series[1], "axis": "right"}], at_x=[5],
                              right_axis={"label": "Age", "numbers": [{"value": 0, "pixel": 540}, {"value": 1000, "pixel": 40}]})
        self.assertEqual(right["columns"][2], "Sea, Age")
        self.assertLess(abs(right["rows"][0][2] - 600), 8)

    def test_dots(self):
        places = [(150, 100), (300, 300), (600, 450)]
        document = self.paper(plot(lambda pen: [pen.ellipse((x - 5, y - 5, x + 5, y + 5), BLUE) for x, y in places]))
        found = self.run_tool("read_chart", document=document, picture=1, type="scatter", plot_area=AREA, x_axis=X, y_axis=Y, series=[{"name": "Cores", "at": [300, 300]}])
        self.assertEqual(found["columns"], ["series", "Year", "Depth (m)", "how"])
        for row, (x, y) in zip(found["rows"], places):
            self.assertLess(abs(row[1] - (x - 80) / 68) + abs(row[2] - (540 - y) / 5), 0.3)

    def test_bars_that_stand_lie_and_have_numbers(self):
        document = self.paper(plot(lambda pen: [pen.rectangle((x, top, x + 80, 540), BLUE) for x, top in ((120, 290), (320, 140))]),
                              plot(lambda pen: [pen.rectangle((80, y, right, y + 80), ORANGE) for y, right in ((100, 420), (300, 692))]))
        standing = {"document": document, "picture": 1, "type": "bar", "plot_area": AREA, "y_axis": Y,
                    "categories": [{"name": "Sand", "pixel": 160}, {"name": "Clay", "pixel": 360}, {"name": "Silt", "pixel": 560}]}
        found = self.run_tool("read_chart", **standing, series=[{"name": "Share", "at": [160, 400]}])
        self.assertEqual(found["columns"], ["category", "Share, Depth (m)"])
        self.assertEqual([(name, None if value is None else round(value)) for name, value in found["rows"]], [("Sand", 50), ("Clay", 80), ("Silt", None)])
        self.assertIn("no bar at Silt", found["notes"][0])
        # Printed numbers count more, and the bars show that one was read wrong.
        found = self.run_tool("read_chart", **standing, series=[{"name": "Share", "at": [160, 400], "values": [50.3, 8, None]}])
        self.assertEqual([row[1] for row in found["rows"]], [50.3, 8, None])
        self.assertIn("Clay, Share: 8 is printed", found["notes"][0])
        self.refused("3 numbers, one for each category", "read_chart", **standing, series=[{"name": "Share", "values": [1]}])
        found = self.run_tool("read_chart", document=document, picture=2, type="bar", horizontal=True, plot_area=AREA, x_axis=X,
                              categories=[{"name": "Sand", "pixel": 140}, {"name": "Clay", "pixel": 340}], series=[{"name": "Age", "at": [200, 140]}])
        self.assertLess(max(abs(row[1] - wanted) for row, wanted in zip(found["rows"], (5, 9))), 0.1)
        stacked = self.run_tool("read_chart", document=document, picture=2, type="bar", horizontal=True, stacked=True, plot_area=AREA, x_axis=X,
                                categories=[{"name": "Sand", "pixel": 140}, {"name": "Clay", "pixel": 340}], series=[{"name": "Age", "at": [200, 140]}])
        self.assertLess(max(abs(row[1] - wanted) for row, wanted in zip(stacked["rows"], (5, 9))), 0.1)

    def test_a_pie(self):
        image = Image.new("RGB", (400, 400), "white")
        pen = ImageDraw.Draw(image)
        pen.pieslice((50, 50, 350, 350), 0, 270, BLUE)
        pen.pieslice((50, 50, 350, 350), 270, 360, ORANGE)
        common = {"document": self.paper(image), "picture": 1, "type": "pie", "pie": {"center": [200, 200], "radius": 150}}
        found = self.run_tool("read_chart", **common, total=200, series=[{"name": "Oil", "at": [200, 300]}, {"name": "Gas", "at": [270, 130]}])
        self.assertEqual(found["columns"], ["slice", "percent", "value", "how"])
        self.assertLess(abs(found["rows"][0][1] - 75) + abs(found["rows"][1][2] - 50), 2)
        found = self.run_tool("read_chart", **common, series=[{"name": "Oil", "at": [200, 300], "values": [75.2]}, {"name": "Gas", "at": [270, 130], "values": [34.8]}])
        self.assertEqual([row[1:] for row in found["rows"]], [[75.2, "printed"], [34.8, "printed"]])
        self.assertEqual(len(found["notes"]), 2)

    # The agents

    def test_a_model_without_sight_measures_nothing(self):
        document = self.paper(Image.new("RGB", (60, 40), "red"))
        question = Question("Local", None, "q", sees=False)
        for name in ("locate_map", "read_chart"):
            with self.assertRaisesRegex(ToolError, "can't see images"):
                self.run_tool(name, question, "c1", document=document, picture=1)

    def test_general_and_documents_ask_the_mappers(self):
        models.known_abilities["https://gateway.test/v1", "m"]["modes"] = ["tools", "vision"]
        for agent in ("general", "documents"):
            document, pixel = self.sheet()
            placing = {"document": document, "picture": 1, "save_in_document": True, "show": True,
                       "places": [{"name": name, "pixel": pixel(lat, lon), "latitude": lat, "longitude": lon} for name, lat, lon in (("A", 25, 46.2), ("B", 24.4, 47.2))],
                       "features": [{"name": "Well", "type": "point", "pixels": [pixel(24.7, 46.7)]}]}
            self.requests.clear()
            events, turn = self.ask(reply("", ("ask_agent", {"agent": "geographic-mapper", "question": f"Place picture 1 of {document}"})),
                                    reply("", ("locate_map", placing)), reply("Placed, within 1 km."), reply("The map is near Riyadh."), agent=agent)
            asks, helps, sees, after = self.requests
            offered = lambda request: {tool["function"]["name"] for tool in request["tools"]}  # noqa: E731
            self.assertFalse({"locate_map", "read_chart"} & offered(asks))
            self.assertIn("locate_map", offered(helps))
            self.assertIn("You are the geographic mapper.", helps["messages"][0]["content"])
            # It sees the check image, and the agent that asked gets the new version of the document.
            self.assertEqual(sees["messages"][-1]["content"][-1]["type"], "image_url")
            self.assertEqual([each["asset"] for each in turn["references"]], [f"{document[:-1]}2"])
            self.assertEqual(len([event for event in events if "shapes" in event]), 1)
            self.assertEqual(len([event for event in events if "library" in event]), 1)
            self.assertIn(1, self.box.library.data(self.path(f"{document[:-1]}2")))
            # The log of the chat has no image.
            self.assertNotIn("data:image", json.dumps(turn))


if __name__ == "__main__":
    unittest.main()
