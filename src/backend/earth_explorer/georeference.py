"""Where the pixels of a map or a cross-section are on Earth, from what is printed on it: places with a known position,
the numbers at its edges, a scale bar and a north arrow (.plans/planned/process-geological-maps.md, §3 and §5.1).

A model reads these off the image. Everything else is calculated here, so that an answer never has coordinates that a
model made up, and so that what is missing or doesn't fit together is an error and no position.

Pixels are counted from the top left corner of the image, x to the right and y down. Distances are on a sphere: what
that leaves out, at most 0.5%, is less than what can be read off a printed map.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from earth_explorer.settings import AppError

RADIUS_KM = 6371.0088
KM = {"m": 0.001, "km": 1.0, "mi": 1.609344, "ft": 0.0003048, "nmi": 1.852}
# How well a model reads a position: a part of the longest side of the image.
READING = 0.004
# Above these, in parts of the diagonal of the image, the observations contradict each other.
MOST_TYPICAL, MOST_SINGLE = 0.03, 0.06
# How much a scale bar may differ from the rest, and how many degrees north may.
MOST_SCALE, MOST_TURN = 0.2, 15


class Unplaced(AppError):
    """What was read doesn't say where the image is, or contradicts itself."""


@dataclass(frozen=True)
class Point:
    """A place on the image whose position on Earth is known."""
    x: float
    y: float
    lat: float
    lon: float
    name: str = ""


@dataclass(frozen=True)
class Tick:
    """A longitude or a latitude that is printed at an edge, or on a line of the grid."""
    x: float
    y: float
    axis: str
    value: float


@dataclass(frozen=True)
class Bar:
    x1: float
    y1: float
    x2: float
    y2: float
    km: float

    @property
    def length(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)


@dataclass(frozen=True)
class Arrow:
    """From the tail of the north arrow to its tip."""
    x1: float
    y1: float
    x2: float
    y2: float
    assumed: bool = False


@dataclass(frozen=True)
class Observations:
    width: float
    height: float
    points: tuple[Point, ...] = ()
    ticks: tuple[Tick, ...] = ()
    bar: Bar | None = None
    north: Arrow | None = None


def wrapped(degrees: float) -> float:
    return (degrees + 180) % 360 - 180


def distance_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """The shortest way from one position to another: km, and the direction at its start, clockwise from north."""
    a, b, turn = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    part = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(turn / 2) ** 2
    bearing = math.degrees(math.atan2(math.sin(turn) * math.cos(b), math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(turn)))
    return 2 * RADIUS_KM * math.asin(min(1, math.sqrt(part))), bearing % 360


def moved(lat: float, lon: float, km: float, bearing: float) -> tuple[float, float]:
    a, turn, way = math.radians(lat), math.radians(bearing), km / RADIUS_KM
    b = math.asin(max(-1, min(1, math.sin(a) * math.cos(way) + math.cos(a) * math.sin(way) * math.cos(turn))))
    east = math.atan2(math.sin(turn) * math.sin(way) * math.cos(a), math.cos(way) - math.sin(a) * math.sin(b))
    return math.degrees(b), wrapped(lon + math.degrees(east))


# The planes that a map can be drawn in, each around a middle. km to the east and to the north.

@dataclass(frozen=True)
class Plane:
    name: str
    lat: float
    lon: float

    @property
    def grid(self) -> bool:
        """Whether a longitude is a straight line up, and a latitude one across."""
        return self.name != "local"

    def to(self, lat: float, lon: float) -> tuple[float, float]:
        if self.name == "local":
            km, bearing = distance_bearing(self.lat, self.lon, lat, lon)
            return km * math.sin(math.radians(bearing)), km * math.cos(math.radians(bearing))
        across = RADIUS_KM * math.cos(math.radians(self.lat))
        east = across * math.radians(wrapped(lon - self.lon))
        return east, across * (stretched(lat) - stretched(self.lat)) if self.name == "mercator" else RADIUS_KM * math.radians(lat - self.lat)

    def back(self, east: float, north: float) -> tuple[float, float]:
        if self.name == "local":
            return moved(self.lat, self.lon, math.hypot(east, north), math.degrees(math.atan2(east, north)))
        across = RADIUS_KM * math.cos(math.radians(self.lat))
        lat = math.degrees(math.atan(math.sinh(north / across + stretched(self.lat)))) if self.name == "mercator" \
            else self.lat + math.degrees(north / RADIUS_KM)
        turn = math.degrees(east / across)
        if abs(lat) > 90 or abs(turn) > 360:
            raise Unplaced("A part of the image would be beyond the poles, so the map was not read right. Check the numbers at its edges.")
        return lat, wrapped(self.lon + turn)


def stretched(lat: float) -> float:
    return math.asinh(math.tan(math.radians(max(-89, min(89, lat)))))


# How an image can lie in a plane: what a pixel (u to the right, v up) adds to the east and to the north, for each of
# the parameters. turned: only moved, turned and scaled. edges: with a scale of its own in both directions, and
# north up. sheared: any straight lines stay straight.

def east_row(shape: str, u: float, v: float, one: float = 1) -> list[float]:
    return {"turned": [u, -v, one, 0], "edges": [u, one, 0, 0], "sheared": [u, v, one, 0, 0, 0]}[shape]


def north_row(shape: str, u: float, v: float, one: float = 1) -> list[float]:
    return {"turned": [v, u, 0, one], "edges": [0, 0, v, one], "sheared": [0, 0, 0, u, v, one]}[shape]


@dataclass
class Fit:
    plane: Plane
    shape: str
    values: np.ndarray
    spread: np.ndarray
    middle: tuple[float, float]
    km_per_pixel: float
    # How far each observation is from where the fit has it, in pixels, and how many more there are than needed.
    residuals: list[tuple[str, float]]
    spare: int
    typical: float
    reading: float
    notes: list[str] = field(default_factory=list)

    def place(self, x: float, y: float) -> tuple[float, float]:
        """The latitude and longitude of a pixel."""
        u, v = x - self.middle[0], self.middle[1] - y
        return self.plane.back(float(np.dot(east_row(self.shape, u, v), self.values)), float(np.dot(north_row(self.shape, u, v), self.values)))

    def off_by(self, x: float, y: float) -> float:
        """About how many km this can be off, when every pixel was read as well as is usual, or as badly as the
        observations say. It grows away from them. What a wrong place or another projection adds is not in it."""
        u, v = x - self.middle[0], self.middle[1] - y
        rows = np.array([east_row(self.shape, u, v), north_row(self.shape, u, v)])
        read = max(self.reading, self.typical) * self.km_per_pixel
        return float(read * math.sqrt(np.trace(rows @ self.spread @ rows.T) + 2))

    @property
    def checked(self) -> bool:
        return self.spare > 0


def fitted(seen: Observations, plane: Plane, shape: str) -> Fit | None:
    """The best fit of one kind, or None when the observations don't decide it."""
    middle = seen.width / 2, seen.height / 2
    at = lambda each: (each.x - middle[0], middle[1] - each.y)  # noqa: E731
    fixed: list[tuple[list[float], float, str]] = []
    for number, each in enumerate(seen.points, 1):
        east, north = plane.to(each.lat, each.lon)
        name = each.name or f"point {number}"
        fixed += [(east_row(shape, *at(each)), east, name), (north_row(shape, *at(each)), north, name)]
    if shape == "turned" and seen.north:
        length = math.hypot(seen.north.x2 - seen.north.x1, seen.north.y2 - seen.north.y1)
        u, v = (seen.north.x2 - seen.north.x1) / length, (seen.north.y1 - seen.north.y2) / length
        if seen.bar:
            # An arrow that was assumed is as good as one along the whole image.
            arm = max(seen.width, seen.height) if seen.north.assumed else length
            fixed.append(([arm * value for value in east_row(shape, u, v, 0)], 0, "north"))
            fixed.append(([seen.bar.length * value for value in north_row(shape, u, v, 0)], seen.bar.km, "scale"))
        else:
            fixed.append(([length * value for value in east_row(shape, u, v, 0)], 0, "north"))
    # In a local plane, where a longitude is on a line depends on the latitude there: it is found step by step.
    where = {index: (plane.lat, plane.lon) for index in range(len(seen.ticks))}
    values = spread = matrix = wanted = None
    names: list[str] = []
    for _ in range(1 if plane.grid or not seen.ticks else 12):
        rows = list(fixed)
        for index, tick in enumerate(seen.ticks):
            lat, lon = where[index]
            name = f"{tick.axis} {tick.value:g}"
            if tick.axis == "longitude":
                rows.append((east_row(shape, *at(tick)), plane.to(lat, tick.value)[0], name))
            else:
                rows.append((north_row(shape, *at(tick)), plane.to(tick.value, lon)[1], name))
        matrix, wanted, names = np.array([row for row, _, _ in rows], float), np.array([value for _, value, _ in rows], float), [name for _, _, name in rows]
        count = matrix.shape[1] if rows else 99
        if len(rows) < count:
            return None
        sizes = np.linalg.norm(matrix, axis=0)
        if not sizes.all() or np.linalg.matrix_rank(matrix / sizes, tol=1e-3) < count:
            return None
        values = np.linalg.lstsq(matrix / sizes, wanted, rcond=None)[0] / sizes
        for index, tick in enumerate(seen.ticks):
            where[index] = plane.back(float(np.dot(east_row(shape, *at(tick)), values)), float(np.dot(north_row(shape, *at(tick)), values)))
    spread = np.linalg.inv(matrix.T @ matrix)
    right, up = [np.array([np.dot(east_row(shape, *way, 0), values), np.dot(north_row(shape, *way, 0), values)]) for way in ((1, 0), (0, 1))]
    area = float(right[0] * up[1] - right[1] * up[0])
    if area <= 0:
        raise Unplaced("The map would be a mirror image. Two places, or the numbers of an edge, are mixed up, or a west or south value has no minus.")
    size = math.sqrt(area)
    off = (matrix @ values - wanted) / size
    spare = len(wanted) - matrix.shape[1]
    found: dict[str, float] = {}
    for name, value in zip(names, off):
        found[name] = math.hypot(found.get(name, 0), float(value))
    return Fit(plane, shape, values, spread, middle, size, sorted(found.items(), key=lambda each: -each[1]), spare,
               math.sqrt(float(off @ off) / spare) if spare else 0, READING * max(seen.width, seen.height))


def missing(seen: Observations) -> str:
    """What to read next, when it is not enough."""
    axes = {axis: len({tick.value for tick in seen.ticks if tick.axis == axis}) for axis in ("longitude", "latitude")}
    if len(seen.points) == 1:
        need = [text for there, text in ((seen.bar, "the scale bar"), (seen.north, "the direction of north (the arrow, or north_up)")) if not there]
        return f"One place is known. Also give {' and '.join(need)}, or a second place that is far from the first."
    if seen.ticks and not seen.points:
        need = [axis for axis, count in axes.items() if count < 2]
        if need:
            return f"Give two or more different numbers of the {' and of the '.join(need)}, or one place with its position."
    if seen.bar and not seen.points:
        return "A scale and a direction don't say where the map is. Give one place on it with its position."
    return "Give two places that are far from each other, or two numbers on each edge, or one place with the scale bar and north."


def solve(seen: Observations) -> Fit:
    """The simplest fit that the observations support. Raises Unplaced with what is missing, or what contradicts."""
    points = list(seen.points)
    for index, each in enumerate(points):
        for other in points[:index]:
            if math.hypot(each.x - other.x, each.y - other.y) < 2 * READING * max(seen.width, seen.height):
                raise Unplaced(f"{each.name or 'A place'} and {other.name or 'another one'} are at the same spot of the image. Use places that are far from each other.")
    if not points and not seen.ticks:
        raise Unplaced(missing(seen))
    best = chosen(seen)
    if best is None:
        raise Unplaced(missing(seen))
    diagonal = math.hypot(seen.width, seen.height)
    if best.typical > MOST_TYPICAL * diagonal or best.residuals[0][1] > MOST_SINGLE * diagonal:
        raise Unplaced(contradiction(seen, best))
    compare(seen, best)
    return best


def origin(seen: Observations) -> tuple[float, float]:
    """A middle for the planes: of what is known."""
    lats = [each.lat for each in seen.points] + [tick.value for tick in seen.ticks if tick.axis == "latitude"]
    lons = [each.lon for each in seen.points] + [tick.value for tick in seen.ticks if tick.axis == "longitude"]
    first = lons[0] if lons else 0
    return (sum(lats) / len(lats) if lats else 0), wrapped(first + sum(wrapped(lon - first) for lon in lons) / len(lons) if lons else 0)


def chosen(seen: Observations) -> Fit | None:
    """The scale bar and north are only part of the fit when the rest is not enough. Else they check it (compare)."""
    return best_of(replace(seen, bar=None, north=None)) or best_of(seen)


def best_of(seen: Observations) -> Fit | None:
    lat, lon = origin(seen)
    lat = max(-80, min(80, lat))
    edges = all(len({tick.value for tick in seen.ticks if tick.axis == axis}) > 1 for axis in ("longitude", "latitude"))
    # The likeliest first. A later one must fit much better, which only observations to spare can show.
    kinds = [("local", "turned"), ("mercator", "turned"), ("plain", "edges"), ("mercator", "edges"), ("local", "sheared"), ("plain", "sheared")]
    if edges:
        kinds = [("plain", "edges"), ("mercator", "edges"), ("local", "turned"), ("local", "sheared"), ("plain", "sheared")]
    best, mirrored = None, None
    for plane, shape in kinds:
        try:
            fit = fitted(seen, Plane(plane, lat, lon), shape)
        except Unplaced as error:
            mirrored = mirrored or error
            continue
        if fit is None or not fit.checked and best is not None:
            continue
        if best is None or best.typical > max(2 * fit.typical, fit.reading):
            best = fit
    if best is None and mirrored:
        raise mirrored
    return best


def contradiction(seen: Observations, fit: Fit) -> str:
    """Names the one observation without which the others agree, if there is one."""
    text = f"What was read doesn't fit together: {fit.residuals[0][0]} is {fit.residuals[0][1]:.0f} pixels away from where the others put it."
    parts = [("points", index, each.name or f"point {index + 1}") for index, each in enumerate(seen.points)] + \
        [("ticks", index, f"{each.axis} {each.value:g}") for index, each in enumerate(seen.ticks)]
    found = []
    for kind, index, name in parts:
        kept = {"points": seen.points, "ticks": seen.ticks}
        kept[kind] = kept[kind][:index] + kept[kind][index + 1:]
        try:
            other = chosen(Observations(seen.width, seen.height, kept["points"], kept["ticks"], seen.bar, seen.north))
        except Unplaced:
            continue
        if other and other.checked and other.typical < fit.typical / 3:
            found.append((other.typical, name))
    if found:
        return f"{text} Without {min(found)[1]} they agree: check its pixel and its position."
    return f"{text} Check the pixels and positions. A map of a large part of the world can have a projection that doesn't fit: then use only places near the features."


def compare(seen: Observations, fit: Fit) -> None:
    """The scale bar and north against the fit, when it was made without them."""
    used = {name for name, _ in fit.residuals}
    if seen.bar and "scale" not in used:
        # Along the bar, but in the middle of the map: a bar is often drawn outside of it.
        x, y = fit.middle
        dx, dy = (seen.bar.x2 - seen.bar.x1) / 2, (seen.bar.y2 - seen.bar.y1) / 2
        km, _ = distance_bearing(*fit.place(x - dx, y - dy), *fit.place(x + dx, y + dy))
        if abs(km / seen.bar.km - 1) > MOST_SCALE:
            raise Unplaced(f"The scale bar says {seen.bar.km:g} km, and the places say {km:.4g} km for the same length. Check both ends of the bar, its unit, and the places.")
        fit.notes.append(f"The scale bar of {seen.bar.km:g} km is {km:.4g} km long by the other observations.")
    if seen.north and "north" not in used and not seen.north.assumed:
        x, y = fit.middle
        _, bearing = distance_bearing(*fit.place(x, y), *fit.place(x + (seen.north.x2 - seen.north.x1) / 10, y + (seen.north.y2 - seen.north.y1) / 10))
        turn = wrapped(bearing)
        if abs(turn) > MOST_TURN:
            raise Unplaced(f"The north arrow points {abs(turn):.0f}° away from north as the places have it. Check the tail and the tip of the arrow, and the places.")
        fit.notes.append(f"The north arrow is {abs(turn):.1f}° off by the other observations.")
    if seen.north and seen.north.assumed and "north" in used:
        fit.notes.append("That north is up is assumed: the map has no arrow.")


# Cross-sections: a cut through the ground along a line on the surface.

@dataclass(frozen=True)
class Level:
    """A number on the vertical axis of a section."""
    y: float
    value: float


@dataclass
class Section:
    """The line on the surface that the horizontal axis of a section follows, and its vertical axis."""
    ties: list[tuple[float, float, float, str]]
    km: list[float]
    reading: float
    slope: float | None = None
    start: float | None = None
    notes: list[str] = field(default_factory=list)

    def along(self, x: float) -> float:
        """km from the first tie, below 0 before it."""
        index = self.part(x)
        x1, x2 = self.ties[index][0], self.ties[index + 1][0]
        return self.km[index] + (x - x1) / (x2 - x1) * (self.km[index + 1] - self.km[index])

    def part(self, x: float) -> int:
        return max(0, min(len(self.ties) - 2, sum(tie[0] <= x for tie in self.ties) - 1))

    def place(self, x: float) -> tuple[float, float]:
        index = self.part(x)
        (_, lat1, lon1, _), (_, lat2, lon2, _) = self.ties[index:index + 2]
        _, bearing = distance_bearing(lat1, lon1, lat2, lon2)
        return moved(lat1, lon1, self.along(x) - self.km[index], bearing)

    def level(self, y: float) -> float | None:
        return None if self.slope is None else self.start + self.slope * y

    def off_by(self, x: float) -> float:
        """About how many km along the line this can be off, by how well pixels can be read."""
        index = self.part(x)
        x1, x2 = self.ties[index][0], self.ties[index + 1][0]
        rate, part = (self.km[index + 1] - self.km[index]) / (x2 - x1), (x - x1) / (x2 - x1)
        return rate * self.reading * math.sqrt(1 + part ** 2 + (1 - part) ** 2)


def cut(width: float, height: float, points: Sequence[Point], bar: Bar | None = None, bearing: float | None = None,
        levels: Sequence[Level] = ()) -> Section:
    """A section from two or more known places on it, or from one, the scale and the direction in which it goes to the
    right."""
    ties = sorted((each.x, each.lat, each.lon, each.name) for each in points)
    reading, notes = READING * max(width, height), []
    if len(ties) == 1 and bar and bearing is not None:
        x, lat, lon, name = ties[0]
        reach = width * bar.km / bar.length
        ties = [(x - width, *moved(lat, lon, reach, bearing + 180), ""), (x, lat, lon, name), (x + width, *moved(lat, lon, reach, bearing), "")]
        notes.append("The line is straight, from one place, the scale and the direction.")
    if len(ties) < 2:
        raise Unplaced("A section needs two places on it with their positions, such as its ends or two wells, or one place with the scale bar and the bearing.")
    km = [0.0]
    for (x1, lat1, lon1, one), (x2, lat2, lon2, other) in zip(ties, ties[1:]):
        length, _ = distance_bearing(lat1, lon1, lat2, lon2)
        if x2 - x1 < 2 * reading or not length:
            raise Unplaced(f"{one or 'A place'} and {other or 'the next one'} are at the same spot. Use places that are far from each other.")
        km.append(km[-1] + length)
    rates = [(b - a) / (two[0] - one[0]) for a, b, one, two in zip(km, km[1:], ties, ties[1:])]
    if max(rates) > 1.3 * min(rates):
        notes.append("The places are not as far apart on Earth as the section draws them: some may be beside its line, or not the right ones.")
    if bar and len(points) > 1:
        said, found = bar.km / bar.length, km[-1] / (ties[-1][0] - ties[0][0])
        if abs(found / said - 1) > MOST_SCALE:
            raise Unplaced(f"By the scale bar the places are {said * (ties[-1][0] - ties[0][0]):.4g} km apart, and by their positions {km[-1]:.4g} km. Check the bar, its unit, and the places.")
        notes.append(f"By the scale bar the places are {said * (ties[-1][0] - ties[0][0]):.4g} km apart, and by their positions {km[-1]:.4g} km.")
    section = Section(ties, km, reading, notes=notes)
    if levels:
        if len({each.value for each in levels}) < 2 or max(each.y for each in levels) - min(each.y for each in levels) < 2 * reading:
            raise Unplaced("The vertical axis needs two different numbers, far from each other.")
        slope, start = np.polyfit([each.y for each in levels], [each.value for each in levels], 1)
        worst = max(abs((each.value - start) / slope - each.y) for each in levels)
        if worst > MOST_TYPICAL * height:
            raise Unplaced(f"The numbers of the vertical axis are not on one scale: one is {worst:.0f} pixels off.")
        section.slope, section.start = float(slope), float(start)
    return section
