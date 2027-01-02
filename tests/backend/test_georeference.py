"""Where the pixels of a map are on Earth. The maps are made here, so that the right answer is known."""

import math
import random
import unittest

from earth_explorer.georeference import (
    Arrow, Bar, Level, Observations, Plane, Point, Tick, Unplaced, cut, distance_bearing, moved, solve,
)


class Sheet:
    """A map of 1000 x 800 pixels around a place, turned by some degrees, in a plane."""

    def __init__(self, lat, lon, km_per_pixel=0.5, turn=0, plane="local", noise=0):
        self.plane, self.size, self.turn = Plane(plane, lat, lon), km_per_pixel, math.radians(turn)
        self.random, self.noise = random.Random(4), noise

    def pixel(self, lat, lon):
        east, north = (value / self.size for value in self.plane.to(lat, lon))
        x, y = east * math.cos(self.turn) - north * math.sin(self.turn), east * math.sin(self.turn) + north * math.cos(self.turn)
        return 500 + x + self.random.gauss(0, self.noise), 400 - y + self.random.gauss(0, self.noise)

    def point(self, name, lat, lon):
        return Point(*self.pixel(lat, lon), lat, lon, name)

    def observed(self, **more):
        return Observations(1000, 800, **more)


class GeoreferenceTest(unittest.TestCase):
    def near(self, fit, sheet, places, km):
        for lat, lon in places:
            found = fit.place(*sheet.pixel(lat, lon))
            self.assertLess(distance_bearing(lat, lon, *found)[0], km, (lat, lon, found))

    def refused(self, text, seen):
        with self.assertRaises(Unplaced) as error:
            solve(seen)
        self.assertIn(text, str(error.exception))

    def test_distances(self):
        self.assertAlmostEqual(distance_bearing(0, 0, 0, 1)[0], 111.195, 2)
        self.assertAlmostEqual(distance_bearing(0, 0, 0, 1)[1], 90)
        for lat, lon, km, bearing in ((24, 46, 300, 77), (-33, 179.9, 50, 90), (64, -20, 1000, 200)):
            there = moved(lat, lon, km, bearing)
            self.assertAlmostEqual(distance_bearing(lat, lon, *there)[0], km, 6)
            self.assertAlmostEqual(distance_bearing(lat, lon, *there)[1], bearing, 6)

    def test_two_places_also_turned_south_and_over_the_date_line(self):
        for lat, lon, turn in ((24.7, 46.7, 0), (-33, 151, 90), (64, -20, -35), (-17, 179.5, 10), (0, 0, 180)):
            sheet = Sheet(lat, lon, turn=turn)
            places = [(lat + 0.8, lon - 1.2), (lat - 0.9, lon + 1), (lat, lon)]
            fit = solve(sheet.observed(points=(sheet.point("A", *places[0]), sheet.point("B", *places[1]))))
            self.near(fit, sheet, [*places, (lat + 1, lon + 1)], 0.6)
            self.assertFalse(fit.checked)
            self.assertAlmostEqual(fit.km_per_pixel, 0.5, 2)

    def test_one_place_with_the_scale_and_north(self):
        # As on the map of the plan: Riyadh, a bar of 100 km, and an arrow. Also with north to the left.
        for turn in (0, 90):
            sheet = Sheet(24.7, 46.7, turn=turn)
            arrow = Arrow(100, 100, 100 - 50 * math.sin(math.radians(turn)), 100 - 50 * math.cos(math.radians(turn)))
            seen = {"points": (sheet.point("Riyadh", 24.5, 46.2),), "bar": Bar(20, 700, 220, 700, 100), "north": arrow}
            fit = solve(sheet.observed(**seen))
            self.near(fit, sheet, [(24.5, 46.2), (25.5, 47.5), (24, 46)], 1)
            # The farther from Riyadh, the less certain: a short arrow is not exact.
            self.assertLess(fit.off_by(*sheet.pixel(24.5, 46.2)), fit.off_by(*sheet.pixel(25.5, 48)))
            self.refused("Also give the scale bar", sheet.observed(**{**seen, "bar": None}))
            self.refused("Also give the direction of north", sheet.observed(**{**seen, "north": None}))
            self.refused("Give one place on it", sheet.observed(**{**seen, "points": ()}))

    def test_the_numbers_at_the_edges(self):
        for plane, turn in (("plain", 0), ("mercator", 0)):
            sheet = Sheet(40, -100, km_per_pixel=5, plane=plane, turn=turn)
            ticks = [Tick(sheet.pixel(30, lon)[0], 790, "longitude", lon) for lon in (-120, -110, -100, -90, -80)]
            ticks += [Tick(10, sheet.pixel(lat, -100)[1], "latitude", lat) for lat in (30, 35, 40, 45, 50)]
            fit = solve(sheet.observed(ticks=tuple(ticks)))
            self.assertEqual((fit.plane.name, fit.shape, fit.checked), (plane, "edges", True))
            self.near(fit, sheet, [(33, -95), (48, -118)], 0.5)
        # Two at each edge are enough, and one is not.
        sheet = Sheet(10, 10, plane="plain")
        ticks = [Tick(*sheet.pixel(9, lon), "longitude", lon) for lon in (9, 11)] + [Tick(*sheet.pixel(lat, 9), "latitude", lat) for lat in (9, 11)]
        self.near(solve(sheet.observed(ticks=tuple(ticks))), sheet, [(10.5, 10.5)], 0.1)
        self.refused("numbers of the latitude", sheet.observed(ticks=tuple(ticks[:3])))

    def test_edges_and_places_together(self):
        sheet = Sheet(46, 8, turn=12)
        ticks = (Tick(*sheet.pixel(45.3, 7), "longitude", 7), Tick(*sheet.pixel(45.3, 9), "longitude", 9), Tick(*sheet.pixel(46.5, 7), "latitude", 46.5))
        fit = solve(sheet.observed(ticks=ticks, points=(sheet.point("Bern", 46.95, 7.45),)))
        self.near(fit, sheet, [(46, 8), (45.5, 9.2), (47, 7)], 0.5)

    def test_places_that_were_read_badly(self):
        sheet = Sheet(20, -100, noise=3)
        places = [(20.9, -101.5), (19, -98.5), (19.2, -101.6), (21, -99), (20, -100)]
        fit = solve(sheet.observed(points=tuple(sheet.point(str(index), *each) for index, each in enumerate(places))))
        self.assertEqual((fit.shape, fit.checked), ("turned", True))
        exact = Sheet(20, -100)
        self.near(fit, exact, [(20.5, -99.5), (19.5, -101)], 3)
        self.assertGreater(fit.off_by(500, 400), 1)
        # One that is wrong is named.
        wrong = [sheet.point(str(index), *each) for index, each in enumerate(places)]
        wrong[2] = Point(wrong[2].x, wrong[2].y, 25, -101.6, "Ghawar")
        self.refused("Without Ghawar they agree", sheet.observed(points=tuple(wrong)))

    def test_contradictions(self):
        sheet = Sheet(24, 46)
        points = (sheet.point("A", 24.8, 45), sheet.point("B", 23.2, 47))
        self.refused("The scale bar says 50 km", sheet.observed(points=points, bar=Bar(0, 0, 200, 0, 50)))
        self.refused("north arrow points 90°", sheet.observed(points=points, north=Arrow(100, 100, 150, 100)))
        self.assertEqual(len(solve(sheet.observed(points=points, bar=Bar(0, 0, 200, 0, 100), north=Arrow(100, 100, 100, 50))).notes), 2)
        self.refused("same spot", sheet.observed(points=(points[0], Point(points[0].x + 1, points[0].y, 20, 40, "C"))))
        self.refused("two places", sheet.observed())
        # East and west mixed up.
        ticks = (Tick(100, 790, "longitude", 11), Tick(900, 790, "longitude", 9), Tick(5, 100, "latitude", 11), Tick(5, 700, "latitude", 9))
        self.refused("mirror image", sheet.observed(ticks=ticks))

    def test_a_section(self):
        ends = Point(100, 0, 24, 46, "SW"), Point(900, 0, 25, 47, "NE")
        section = cut(1000, 400, ends, levels=(Level(50, 0), Level(350, 6)))
        whole = distance_bearing(24, 46, 25, 47)[0]
        self.assertEqual([round(value, 9) for value in section.place(100)], [24, 46])
        self.assertAlmostEqual(section.along(500), whole / 2)
        self.assertAlmostEqual(section.level(200), 3)
        self.assertLess(distance_bearing(25, 47, *section.place(900))[0], 1e-6)
        self.assertLess(section.along(50), 0)
        # It follows a bend, and a section drawn from north to south goes that way.
        bent = cut(1000, 400, (*ends, Point(500, 0, 25, 46, "bend")))
        self.assertLess(distance_bearing(25, 46, *bent.place(500))[0], 1e-6)
        one = cut(1000, 400, ends[:1], Bar(0, 390, 100, 390, 10), 90)
        self.assertAlmostEqual(distance_bearing(24, 46, *one.place(600))[0], 50, 3)
        self.assertGreater(one.place(600)[1], 46)
        for text, arguments in (("needs two places", (1000, 400, ends[:1])), ("By the scale bar", (1000, 400, ends, Bar(0, 0, 100, 0, 50))),
                                ("two different numbers", (1000, 400, ends, None, None, (Level(50, 0),)))):
            with self.assertRaises(Unplaced) as error:
                cut(*arguments)
            self.assertIn(text, str(error.exception))


if __name__ == "__main__":
    unittest.main()
