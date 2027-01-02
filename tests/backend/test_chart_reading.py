"""The numbers of charts from their images. The charts are drawn here, so that the right numbers are known."""

import math
import random
import unittest

import numpy as np
from earth_explorer import chart_reading
from earth_explorer.chart_reading import Box, Chart, Unreadable
from PIL import Image, ImageDraw

BLUE, ORANGE, GREEN, GREY = (31, 119, 180), (255, 127, 14), (44, 160, 44), (210, 210, 210)
# The plot area in an image of 800 x 600: x from 0 to 10, and y from 0 to 100.
PLOT = Box(80, 40, 760, 540)


def px(x, y):
    return 80 + 68 * x, 540 - 5 * y


def drawn(draw_on, scale=3):
    """With soft edges, as charts have them."""
    image = Image.new("RGB", (800 * scale, 600 * scale), "white")
    pen = ImageDraw.Draw(image)
    at = lambda *places: [(x * scale, y * scale) for x, y in places]  # noqa: E731
    for y in range(0, 101, 20):
        pen.line(at(px(0, y), px(10, y)), GREY, scale)
    draw_on(pen, at, scale)
    pen.line(at(px(0, 100), px(0, 0), px(10, 0)), "black", 2 * scale)
    return np.asarray(image.resize((800, 600), Image.LANCZOS))


X = chart_reading.axis("x", [(80, 0), (420, 5), (760, 10)], False, 800)
Y = chart_reading.axis("y", [(540, 0), (40, 100)], False, 600)


class ChartReadingTest(unittest.TestCase):
    def refused(self, text, run):
        with self.assertRaises(Unreadable) as error:
            run()
        self.assertIn(text, str(error.exception))

    def test_axes(self):
        log = chart_reading.axis("y", [(500, 1), (300, 100), (100, 10_000)], True, 600)
        self.assertAlmostEqual(log.value(400), 10)
        self.assertAlmostEqual(X.value(148), 1)
        # No more digits than the pixels have.
        self.assertEqual(X.rounded(200.123), 1.767)
        self.refused("They fit a logarithmic one", lambda: chart_reading.axis("y", [(500, 1), (300, 100), (100, 10_000)], False, 600))
        self.refused("Check their pixels", lambda: chart_reading.axis("y", [(500, 1), (300, 2), (290, 3)], False, 600))
        self.refused("two or more", lambda: chart_reading.axis("x", [(5, 1)], False, 600))
        self.refused("not above 0", lambda: chart_reading.axis("x", [(5, 0), (9, 1)], True, 600))

    def test_lines_that_cross(self):
        one, other = (lambda x: 50 + 40 * math.sin(x)), (lambda x: 90 - 8 * x)
        steps = [index / 20 for index in range(201)]
        image = drawn(lambda pen, at, scale: (pen.line(at(*[px(x, other(x)) for x in steps]), ORANGE, 3 * scale),
                                              pen.line(at(*[px(x, one(x)) for x in steps]), BLUE, 3 * scale)))
        chart = Chart(image, PLOT)
        # The color as a model names it, and by a pixel that is a little beside the line.
        blue, orange = chart.color("one", "#2070c0"), chart.color("other", at=(px(3, other(3))[0], px(3, other(3))[1] + 4))
        self.assertLess(np.linalg.norm(blue - BLUE), 20)
        self.assertLess(np.linalg.norm(orange - ORANGE), 20)
        for name, color, rest, real, allowed in (("one", blue, orange, one, 1.5), ("other", orange, blue, other, 1.5)):
            found = chart_reading.line(chart, name, chart.mask(color, [rest]), X, Y)
            self.assertEqual(len(found.values), chart_reading.SAMPLES)
            off = [abs(real(x) - y) for x, y in found.values if y is not None]
            self.assertGreater(len(off), 37)
            self.assertLess(max(off), allowed)
        asked = chart_reading.line(chart, "one", chart.mask(blue, [orange]), X, Y, [1, 2, 3, 20])
        self.assertEqual([x for x, _ in asked.values], [1, 2, 3, 20])
        self.assertLess(max(abs(one(x) - y) for x, y in asked.values[:3]), 1)
        self.assertIsNone(asked.values[3][1])

    def test_a_dashed_line_and_a_gap(self):
        def draw_on(pen, at, scale):
            for index in range(50):
                if not 20 <= index < 30:
                    pen.line(at(px(index / 5, 2 * index), px(index / 5 + 0.12, 2 * index + 1.2)), GREEN, 3 * scale)
        chart = Chart(drawn(draw_on), PLOT)
        found = chart_reading.line(chart, "dashed", chart.mask(chart.color("dashed", "#2ca02c")), X, Y, [1, 3, 5, 7, 9])
        self.assertIsNone(found.values[2][1])
        for x, y in found.values[:2] + found.values[3:]:
            self.assertAlmostEqual(y, 10 * x, delta=1)
        self.assertIn("gaps", found.notes[0])

    def test_dots(self):
        chance = random.Random(2)
        real = {"a": [(0.5 + index * 0.45, chance.uniform(5, 95)) for index in range(20)], "b": [(0.7 + index * 0.45, chance.uniform(5, 95)) for index in range(20)]}

        def draw_on(pen, at, scale):
            for name, color in (("a", BLUE), ("b", ORANGE)):
                for x, y in real[name]:
                    (cx, cy), = at(px(x, y))
                    pen.ellipse((cx - 5 * scale, cy - 5 * scale, cx + 5 * scale, cy + 5 * scale), color)
            # A legend with a dot of the same color.
            (cx, cy), = at((700, 60))
            pen.ellipse((cx - 5 * scale, cy - 5 * scale, cx + 5 * scale, cy + 5 * scale), BLUE)
        chart = Chart(drawn(draw_on), PLOT, [Box(680, 45, 755, 80)])
        for name, color in (("a", BLUE), ("b", ORANGE)):
            found = chart_reading.dots(name, chart.mask(chart.color(name, "#%02x%02x%02x" % color)), X, Y)
            self.assertEqual(len(found.values), 20)
            for (x, y), (wanted_x, wanted_y) in zip(found.values, sorted(real[name])):
                self.assertLess(abs(x - wanted_x), 0.03)
                self.assertLess(abs(y - wanted_y), 0.4)

    def test_bars(self):
        values = {"a": [30, 75, 12, 50], "b": [60, 20, 0, 88]}

        def draw_on(pen, at, scale):
            for index in range(4):
                for shift, name, color in ((-0.8, "a", BLUE), (0, "b", ORANGE)):
                    if values[name][index]:
                        x = 1 + 2.5 * index + shift
                        pen.rectangle([each for place in at(px(x, values[name][index]), px(x + 0.8, 0)) for each in place], color)
        image = drawn(draw_on)
        chart, middles = Chart(image, PLOT), [px(1 + 2.5 * index, 0)[0] for index in range(4)]
        for name, color in (("a", BLUE), ("b", ORANGE)):
            found = chart_reading.bars(name, chart.mask(chart.color(name, "#%02x%02x%02x" % color)), middles, Y)
            for (_, value), wanted in zip(found.values, values[name]):
                self.assertTrue(value is None if wanted == 0 else abs(value - wanted) < 0.6, (name, value, wanted))

    def test_stacked_and_negative_bars(self):
        def stack(pen, at, scale):
            for low, high, color in ((0, 30, BLUE), (30, 70, ORANGE)):
                pen.rectangle([each for place in at(px(4, high), px(5, low)) for each in place], color)
        chart = Chart(drawn(stack), PLOT)
        for color, wanted in ((BLUE, 30), (ORANGE, 40)):
            found = chart_reading.bars("x", chart.mask(chart.color("x", "#%02x%02x%02x" % color)), [px(4.5, 0)[0]], Y, True)
            self.assertLess(abs(found.values[0][1] - wanted), 1)
        # From -50 to 50, so that 0 is at half the height.
        half = chart_reading.axis("y", [(540, -50), (40, 50)], False, 600)
        chart = Chart(drawn(lambda pen, at, scale: [pen.rectangle([each for place in at(px(x, top), px(x + 1, bottom)) for each in place], BLUE)
                                                    for x, top, bottom in ((2, 80, 50), (5, 50, 15))]), PLOT)
        found = chart_reading.bars("x", chart.mask(chart.color("x", "#1f77b4")), [px(2.5, 0)[0], px(5.5, 0)[0]], half)
        self.assertLess(max(abs(value - wanted) for (_, value), wanted in zip(found.values, (30, -35))), 0.6)

    def test_a_histogram_whose_bars_touch(self):
        heights = [5, 22, 61, 90, 48, 17]
        chart = Chart(drawn(lambda pen, at, scale: [pen.rectangle([each for place in at(px(2 + index, height), px(3 + index, 0)) for each in place], GREEN)
                                                    for index, height in enumerate(heights)]), PLOT)
        found = chart_reading.bars("x", chart.mask(chart.color("x", "#2ca02c")), [px(2.5 + index, 0)[0] for index in range(6)], Y)
        self.assertLess(max(abs(value - wanted) for (_, value), wanted in zip(found.values, heights)), 0.6)

    def test_a_pie_and_a_ring(self):
        shares = [45, 30, 17, 8]
        colors = [BLUE, ORANGE, GREEN, (148, 103, 189)]
        for hole in (0, 110):
            image = Image.new("RGB", (600, 600), "white")
            pen, angle = ImageDraw.Draw(image), -90
            for share, color in zip(shares, colors):
                pen.pieslice((80, 80, 520, 520), angle, angle + 3.6 * share, color, "white")
                angle += 3.6 * share
            # A number on a slice.
            pen.text((400, 250), "45%", "white")
            if hole:
                pen.ellipse((300 - hole, 300 - hole, 300 + hole, 300 + hole), "white")
            chart = Chart(np.asarray(image))
            named = [(str(share), np.array(color)) for share, color in zip(shares, colors)]
            found = chart_reading.slices(chart, named, (303, 298), 218)
            self.assertLess(max(abs(a - b) for a, b in zip(found, shares)), 1.2, found)
            self.refused("none of these colors", lambda: chart_reading.slices(chart, named[1:], (300, 300), 220))

    def test_what_is_not_there(self):
        chart = Chart(drawn(lambda *_: None), PLOT)
        self.refused("nothing with the color", lambda: chart.color("red", "#ff0000"))
        self.refused("only background", lambda: chart.color("red", at=(200, 90)))
        self.refused("outside", lambda: chart.color("red", at=(2000, 90)))
        self.refused("Give the color", lambda: chart.color("red", "reddish"))
        self.refused("too small", lambda: Chart(drawn(lambda *_: None), Box(900, 1, 950, 50)))

    def test_a_grid_line_is_not_a_series(self):
        def draw(pen, at, scale):
            pen.line(at(*(px(x / 10, 50 + 30 * math.sin(x / 15)) for x in range(101))), BLUE, 2 * scale)
            pen.line(at(*(px(x / 10, 20 + 0.5 * x) for x in range(101))), ORANGE, 2 * scale)
        chart = Chart(drawn(draw), PLOT)
        # The colors that are there, without the gray of the grid and the black of the axes.
        there = [tuple(int(each[index:index + 2], 16) for index in (1, 3, 5)) for each in chart.palette()]
        self.assertEqual(len(there), 2)
        for color in (BLUE, ORANGE):
            self.assertTrue(any(math.dist(color, each) < 40 for each in there), there)
        level = chart_reading.line(chart, "Grid", chart.mask(np.array(GREY)), X, Y)
        self.assertIn("probably a grid line", " ".join(level.notes))
        self.assertFalse(chart_reading.line(chart, "Blue", chart.mask(chart.color("Blue", "#3080c0")), X, Y).notes)
        # The grid, the axes, and nothing of the series.
        across, down = chart_reading.straight(drawn(draw))
        self.assertEqual(([round(each) for each in across], [round(each) for each in down]), ([80], [40, 140, 240, 340, 440, 540]))
        # A green that isn't there is not the gray that is nearest to it.
        self.refused("The colors there are #", lambda: chart.color("Green", "#30a050"))


if __name__ == "__main__":
    unittest.main()
