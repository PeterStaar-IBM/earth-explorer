"""The numbers of a chart, measured from its image: a line, the dots of a scatter plot, bars, or the slices of a pie.

A model says what is where: the numbers at the axes with their pixels, and the color of each series. The pixels of that
color are then measured here, as a model reads a position only roughly. Where a color doesn't tell a series apart, such
as in a black and white chart, the points that the model picked are used instead, and the result says so.

Pixels are counted from the top left corner of the image, x to the right and y down.
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from earth_explorer.settings import AppError

# How far a color can be from that of its series, in RGB: the edges of a line are mixed with what is behind it.
NEAR = 60
# How far the color can be that a model names: it sees colors only roughly.
NAMED = 110
MOST_POINTS = 1_000
SAMPLES = 40
HEX = re.compile(r"#?([0-9a-fA-F]{6})")


class Unreadable(AppError):
    """What was read doesn't give numbers, or contradicts itself."""


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Axis:
    """What a pixel of an axis stands for."""
    slope: float
    start: float
    log: bool

    def value(self, pixel: float) -> float:
        found = self.start + self.slope * pixel
        return 10 ** found if self.log else found

    def pixel(self, value: float) -> float:
        return ((math.log10(value) if self.log else value) - self.start) / self.slope

    def rounded(self, pixel: float, less: float = 0) -> float:
        """The value, without digits that a pixel can't show. less: what is taken off it."""
        value = self.value(pixel) - less
        step = abs(self.value(pixel + 0.5) - self.value(pixel - 0.5))
        return round(value, max(0, 1 - math.floor(math.log10(step)))) if step else value


@dataclass
class Series:
    name: str
    # Each with its x and its y as numbers. A bar or a slice has only the second one.
    values: list[tuple[float | None, float | None]] = field(default_factory=list)
    # Where they are in the image, to draw them over it.
    pixels: list[tuple[float, float] | None] = field(default_factory=list)
    # traced, picked or printed: from the color, by the model, or as a number in the image.
    how: str = "traced"
    notes: list[str] = field(default_factory=list)


def axis(name: str, ticks: Sequence[tuple[float, float]], log: bool, size: float) -> Axis:
    """From the numbers that are printed at an axis, each with its pixel."""
    if len({value for _, value in ticks}) < 2 or len({pixel for pixel, _ in ticks}) < 2:
        raise Unreadable(f"The {name} axis needs two or more different numbers with their pixels.")
    if log and min(value for _, value in ticks) <= 0:
        raise Unreadable(f"The {name} axis has a number that is not above 0, so its scale is not logarithmic.")

    def fit(as_log: bool) -> tuple[Axis, float]:
        pixels = np.array([pixel for pixel, _ in ticks], float)
        slope, start = np.polyfit(pixels, [math.log10(value) if as_log else value for _, value in ticks], 1)
        found = Axis(float(slope), float(start), as_log)
        return found, max(abs(found.pixel(value) - pixel) for pixel, value in ticks) if slope else math.inf

    found, off = fit(log)
    if off > max(4, 0.015 * size):
        other = len(ticks) > 2 and (log or min(value for _, value in ticks) > 0) and fit(not log)[1] < off / 4
        raise Unreadable(f"The numbers of the {name} axis don't fit one {'logarithmic' if log else 'linear'} scale: one is {off:.0f} pixels off. "
                         + (f"They fit a {'linear' if log else 'logarithmic'} one." if other else "Check their pixels."))
    return found


def straight(image: np.ndarray) -> tuple[list[float], list[float]]:
    """Where the grid lines, the axes and the frame of a chart are: the x of those that stand, and the y of those that lie."""
    away = np.linalg.norm(image.astype(np.int32) - common(image.reshape(-1, 3).astype(np.int32)), axis=2) > 24

    def found(there: np.ndarray) -> list[float]:
        # The longest part of each row that is not background.
        longest = np.zeros(len(there), int)
        now = np.zeros(len(there), int)
        for column in there.T:
            now = np.where(column, now + 1, 0)
            longest = np.maximum(longest, now)
        # A thick one is an area with a color, or a bar.
        most = max(4, 0.01 * len(there))
        return [(start + end + 1) / 2 for start, end in runs(longest > 0.35 * there.shape[1]) if end - start < most]

    return found(away.T), found(away)


class Chart:
    """The image of a chart. box: where the lines, dots or bars are, inside the axes. without: parts to leave out, such
    as a legend."""

    def __init__(self, image: np.ndarray, box: Box | None = None, without: Sequence[Box] = ()) -> None:
        self.image = image.astype(np.int32)
        height, width = image.shape[:2]
        box = box or Box(0, 0, width, height)
        self.box = Box(max(0, box.left), max(0, box.top), min(width, box.right), min(height, box.bottom))
        if self.box.right - self.box.left < 8 or self.box.bottom - self.box.top < 8:
            raise Unreadable("The plot area is too small, or outside of the image.")
        self.inside = np.zeros((height, width), bool)
        # Not the lines of the axes.
        self.inside[math.ceil(self.box.top) + 1:math.floor(self.box.bottom) - 1, math.ceil(self.box.left) + 1:math.floor(self.box.right) - 1] = True
        for each in without:
            self.inside[max(0, math.floor(each.top)):max(0, math.ceil(each.bottom)), max(0, math.floor(each.left)):max(0, math.ceil(each.right))] = False
        if not self.inside.any():
            raise Unreadable("Nothing is left of the plot area without these parts.")
        self.background = common(self.image[self.inside])

    def color(self, name: str, said: str | None = None, at: tuple[float, float] | None = None) -> np.ndarray:
        """The color of a series: the one of a pixel, or the one in the chart that is nearest to what a model named."""
        height, width = self.inside.shape
        if at:
            reach = max(3, round(0.006 * max(height, width)))
            x, y = round(at[0]), round(at[1])
            if not (0 <= x < width and 0 <= y < height):
                raise Unreadable(f"The pixel of {name} is outside of the image.")
            near = self.image[max(0, y - reach):y + reach + 1, max(0, x - reach):x + reach + 1].reshape(-1, 3)
            near = near[np.linalg.norm(near - self.background, axis=1) > NEAR]
            if not len(near):
                raise Unreadable(f"There is only background at the pixel of {name}. Give a pixel on it, or its color.")
            return common(near)
        match = HEX.fullmatch(said.strip()) if said else None
        if not match:
            raise Unreadable(f"Give the color of {name}, such as #1f77b4, or a pixel on it.")
        wanted = np.array([int(match[1][index:index + 2], 16) for index in (0, 2, 4)])
        there = self.image[self.inside]
        near = there[(np.linalg.norm(there - wanted, axis=1) < NAMED) & (np.linalg.norm(there - self.background, axis=1) > NEAR)]
        if np.ptp(wanted) > 60:
            # A real color is never the gray of a grid line or the edge of an axis, and green is never blue.
            tint, tints = wanted - wanted.mean(), near - near.mean(axis=1, keepdims=True)
            near = near[(np.ptp(near, axis=1) > 30) & (tints @ tint > 0.6 * np.linalg.norm(tints, axis=1) * np.linalg.norm(tint))]
        if len(near) < 5:
            there = self.palette()
            raise Unreadable(f"There is nothing with the color of {name} in the plot area. "
                             + (f"The colors there are {', '.join(there)}, and maybe black or gray." if there else "Give a pixel on it instead."))
        # The color of most of these that is near enough, and not one between two others.
        return common(near, wanted)

    def palette(self) -> list[str]:
        """The colors in the plot area, without black, gray and the background, those with the most pixels first."""
        there = self.image[self.inside]
        there = there[(np.ptp(there, axis=1) > 50) & (np.linalg.norm(there - self.background, axis=1) > NEAR)]
        least, found = max(12, 0.0004 * self.inside.sum()), []

        def edge(pixels: np.ndarray, color: np.ndarray) -> np.ndarray:
            """What is between this color and the background is its edge, and no color of its own."""
            way = self.background - color
            part = np.clip(((pixels - color) @ way) / max(1.0, float(way @ way)), 0, 1)
            return np.linalg.norm(pixels - (color + part[:, None] * way), axis=1) < 45

        while len(there) >= least and len(found) < 10:
            color = common(there)
            own = edge(there, color)
            if own.sum() >= least:
                found.append(color)
            there = there[~own]
        # The edge of a thin line can have more pixels than the line, and then it came first.
        return ["#" + "".join(f"{int(each):02x}" for each in color) for color in found
                if not any(other is not color and edge(color[None], other)[0] for other in found)]

    def mask(self, color: np.ndarray, others: Sequence[np.ndarray] = ()) -> np.ndarray:
        """The pixels of a series: near its color, and not nearer to that of another one or the background."""
        away = np.linalg.norm(self.image - color, axis=2)
        found = self.inside & (away < NEAR)
        for other in (*others, self.background):
            if np.linalg.norm(other - color) > 1:
                found &= away <= np.linalg.norm(self.image - other, axis=2)
        return found


def common(pixels: np.ndarray, wanted: np.ndarray | None = None) -> np.ndarray:
    """The color that most of these have. wanted: nearer ones count more."""
    found, where, counts = np.unique(pixels // 12, axis=0, return_inverse=True, return_counts=True)
    score = counts.astype(float)
    if wanted is not None:
        score = counts / (1 + (np.linalg.norm(found * 12 + 6 - wanted, axis=1) / 40) ** 2)
    return np.median(pixels[where.reshape(-1) == int(np.argmax(score))], axis=0)


def runs(there: np.ndarray, gap: int = 1) -> list[tuple[int, int]]:
    """Where a row of yes and no says yes: the first and the last of each part. gap: that much no is no break."""
    places = np.flatnonzero(there)
    if not len(places):
        return []
    breaks = np.flatnonzero(np.diff(places) > gap)
    return list(zip((int(each) for each in places[np.r_[0, breaks + 1]]), (int(each) for each in places[np.r_[breaks, len(places) - 1]])))


def line(chart: Chart, name: str, mask: np.ndarray, x: Axis, y: Axis, at: Sequence[float] | None = None) -> Series:
    """The height of a line at each of these values of x, or at evenly spaced ones."""
    left, right = math.ceil(chart.box.left), math.floor(chart.box.right)
    heights: dict[int, float] = {}
    last = None
    for column in range(left, right):
        parts = runs(mask[:, column])
        if not parts:
            continue
        if last is None:
            start, end = max(parts, key=lambda part: part[1] - part[0])
        else:
            # Where it goes on, and not a dot or a word of the same color elsewhere.
            start, end = min(parts, key=lambda part: max(part[0] - last, last - part[1], 0) - 0.01 * (part[1] - part[0]))
        last = (start + end) / 2
        heights[column] = last + 0.5
    if len(heights) < 0.05 * (right - left):
        raise Unreadable(f"{name} was not found as a line in the plot area. Check its color and the plot area.")
    columns = np.array(sorted(heights))
    known = np.array([heights[column] for column in columns])
    first, final = columns[0], columns[-1]
    asked = at is not None
    places = [x.pixel(value) for value in at] if asked else np.linspace(first + 0.5, final + 0.5, SAMPLES).tolist()
    found = Series(name)
    # The gaps of a dashed line are bridged, and others are not.
    # Next to the axes, the ends of a line are not seen.
    reach = max(2, 0.006 * (right - left))
    widest = max(3, 0.04 * (right - left))
    for index, place in enumerate(places):
        after = int(np.searchsorted(columns, place - 0.5))
        around = [columns[each] for each in (after - 1, after) if 0 <= each < len(columns)]
        ends = first - reach <= place - 0.5 <= final + reach
        value = float(at[index]) if asked else x.rounded(place)
        if not ends or len(around) == 2 and around[1] - around[0] > widest:
            found.values.append((value, None))
            found.pixels.append(None)
            continue
        height = float(np.interp(place - 0.5, columns, known))
        found.values.append((value, y.rounded(height)))
        found.pixels.append((float(place), height))
    if len(columns) < 0.9 * (final - first + 1):
        found.notes.append("The line has gaps: it is dashed, or others go over it.")
    # Rows with this color over most of the width, which a curve doesn't have. With several, the trace jumps between them.
    level = np.flatnonzero(mask[:, left:right].mean(axis=1) > 0.6)
    if len(level) and np.mean(np.abs(known[:, None] - 0.5 - level).min(axis=1) < 1.5) > 0.85:
        found.notes.append("It is level over most of the width, so this is probably a grid line or an axis, and not the series. Check its color.")
    return found


def dots(name: str, mask: np.ndarray, x: Axis, y: Axis) -> Series:
    """The middle of each dot of a color."""
    from scipy import ndimage

    parts, count = ndimage.label(mask, np.ones((3, 3)))
    if not count:
        raise Unreadable(f"{name} was not found in the plot area. Check its color and the plot area.")
    sizes = ndimage.sum_labels(mask, parts, range(1, count + 1))
    real = np.flatnonzero(sizes >= 4) + 1
    if not len(real):
        raise Unreadable(f"The dots of {name} are too small to tell from noise.")
    usual = float(np.median(sizes[real - 1]))
    kept = [int(each) for each in real if sizes[each - 1] >= 0.3 * usual]
    if len(kept) > MOST_POINTS:
        raise Unreadable(f"{name} has {len(kept):,} dots, and at most {MOST_POINTS:,} can be read.")
    found = Series(name)
    for row, column in sorted(ndimage.center_of_mass(mask, parts, kept), key=lambda each: each[1]):
        found.values.append((x.rounded(column + 0.5), y.rounded(row + 0.5)))
        found.pixels.append((column + 0.5, row + 0.5))
    large = sum(sizes[each - 1] > 1.7 * usual for each in kept)
    if large:
        found.notes.append(f"{large} {'spot is' if large == 1 else 'spots are'} larger than one dot: dots that overlap were counted as one.")
    return found


def bars(name: str, mask: np.ndarray, middles: Sequence[float], y: Axis, stacked: bool = False) -> Series:
    """The value of the bar at each of these places, or none. They stand up: turn the image for bars that lie."""
    found = Series(name)
    space = min((abs(b - a) for a, b in zip(middles, middles[1:])), default=float(mask.shape[1]))
    counts = mask.sum(axis=0)
    parts = [(start, end) for start, end in runs(counts >= 2) if end - start >= 2]
    try:
        zero = y.pixel(0) if not y.log else None
    except ZeroDivisionError:
        zero = None
    for middle in middles:
        near = [part for part in parts if max(part[0] - middle, middle - part[1], 0) <= 0.48 * space]
        # Of bars that touch, such as in a histogram, only what is around the middle.
        near = [(max(start, math.ceil(middle - 0.5 * space)), min(end, math.floor(middle + 0.5 * space))) for start, end in near]
        near = [(start, end) for start, end in near if end - start >= 2]
        if not near:
            found.values.append((None, None))
            found.pixels.append(None)
            continue
        start, end = max(near, key=lambda part: counts[part[0]:part[1] + 1].sum())
        inner = mask[:, start + (end - start) // 5:end + 1 - (end - start) // 5]
        rows = np.flatnonzero(inner.mean(axis=1) > 0.5)
        if not len(rows):
            found.values.append((None, None))
            found.pixels.append(None)
            continue
        top, bottom = float(rows[0]), float(rows[-1] + 1)
        x = (start + end + 1) / 2
        if stacked:
            low, high = sorted((top, bottom), key=y.value)
            found.values.append((None, y.rounded(high, y.value(low))))
            found.pixels.append((x, top))
        else:
            edge = bottom if zero is not None and abs(bottom - zero) > abs(top - zero) else top
            found.values.append((None, y.rounded(edge)))
            found.pixels.append((x, edge))
    if all(pixel is None for pixel in found.pixels):
        raise Unreadable(f"No bars of {name} were found at these places. Check its color, the plot area, and the pixels of the categories.")
    return found


def slices(chart: Chart, colors: Sequence[tuple[str, np.ndarray]], middle: tuple[float, float], radius: float) -> list[float]:
    """The part of a pie that each color has, in percent: of all its pixels that have one of these colors. Also of a
    ring."""
    rows, columns = np.indices(chart.inside.shape)
    away = np.hypot(columns + 0.5 - middle[0], rows + 0.5 - middle[1])
    pie = (away < 0.97 * radius) & (away > 0.15 * radius)
    if pie.sum() < 200:
        raise Unreadable("The pie is too small, or outside of the image. Check its center and radius.")
    there, distance = chart.image[pie], away[pie]
    off = np.stack([np.linalg.norm(there - color, axis=1) for _, color in colors])
    nearest, near = off.argmin(axis=0), off.min(axis=0) < NEAR
    # Words and lines on a slice, which are not there at each distance, count less when each direction counts once.
    angles = np.arctan2(rows[pie] + 0.5 - middle[1], columns[pie] + 0.5 - middle[0])
    places = ((angles + math.pi) / (2 * math.pi) * 720).astype(int) % 720
    votes = np.zeros((len(colors), 720))
    np.add.at(votes, (nearest[near], places[near]), np.maximum(distance[near], 1) ** -1)
    seen = votes.sum(axis=0) > 0
    if seen.mean() < 0.8:
        raise Unreadable("A large part of the pie has none of these colors. Give all its slices, and a pixel on each.")
    winners = votes.argmax(axis=0)[seen]
    return [round(100 * float((winners == index).mean()), 1) for index in range(len(colors))]
