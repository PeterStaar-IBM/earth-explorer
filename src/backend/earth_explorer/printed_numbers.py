"""Numbers as documents print them: what 1,234.5 or 1.2 × 10⁻³ says, and what stands around it, such as < or ±. A
number is taken as it is printed: nothing is rounded, converted or guessed."""

import re
from dataclasses import dataclass

SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
NUMBER = re.compile(
    r"(?<![\w.,])(?P<sign>[+\-−–](?=[\d.]))?(?P<digits>\d+(?:[.,'’]\d+|[\u00a0\u2009\u202f ]\d{3}(?!\d))*|\.\d+)"
    r"(?:\s?[×x·*]\s?10\s?(?:\^\s?)?(?P<power>[+\-−]?\d+|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|[eE](?P<e>[+\-−]?\d+))?")
LIMIT = re.compile(r"(?:[<>≤≥]|\b(?:less|more|fewer|greater|lower|higher) than|\bup to|\bat (?:least|most)|\bover|\bunder|\bbelow|\babove)\s*$",
                   re.IGNORECASE)
ABOUT = re.compile(r"(?:[~≈∼≃]|\b(?:about|approximately|approx\.?|around|roughly|nearly|almost|ca\.?|circa))\s*$", re.IGNORECASE)
RANGE = re.compile(r"^\s*(?:%|°\s?[CF]?)?\s*(?:[–—\-−]|to\b|\.\.+)\s*[+\-−]?\.?\d")
RANGE_BEFORE = re.compile(r"\d\s*(?:%|°\s?[CF]?)?\s*(?:[–—\-−]|\bto\b|\.\.+)\s*$")
ERROR = re.compile(r"^\s*(?:±|\+/[-−])\s*\S+")
ERROR_BEFORE = re.compile(r"(?:±|\+/[-−])\s*$")


@dataclass(frozen=True)
class Printed:
    # What it can mean, the likeliest first: 1,234 is a thousand, or in some languages a little more than one.
    readings: tuple[float, ...]
    start: int
    end: int
    # limit (<5), about (≈5) or range (3–5), or None for the number itself.
    kind: str | None


def readings(sign: str | None, digits: str, power: str | None) -> tuple[float, ...]:
    text = re.sub(r"[\u00a0\u2009\u202f '’]", "", digits)
    commas, points = text.count(","), text.count(".")
    if commas and points:
        decimal = max(text.rfind(","), text.rfind("."))
        found = [f"{re.sub(r'[.,]', '', text[:decimal])}.{text[decimal + 1:]}"]
    elif commas:
        thousands = re.fullmatch(r"\d{1,3}(?:,\d{3})+", text) and not text.startswith("0")
        found = [text.replace(",", "")] if thousands else []
        found += [text.replace(",", ".")] if commas == 1 else []
    elif points > 1:
        found = [text.replace(".", "")] if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text) else []
    else:
        found = [text]
        if re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", text):
            found.append(text.replace(".", ""))
    factor = f"e{power.translate(SUPERSCRIPTS).replace('−', '-')}" if power else ""
    minus = "-" if sign and sign in "-−–" else ""
    return tuple(float(f"{minus}{each}{factor}") for each in found)


def numbers(text: str, start: int = 0, end: int | None = None) -> list[Printed]:
    """The numbers of a text between start and end, each whole, with what stands around them in the whole text. The
    uncertainty after ± is no number of its own."""
    end = len(text) if end is None else end
    found = []
    for match in NUMBER.finditer(text):
        if match.start("digits") < start or match.end("digits") > end:
            continue
        before, after = text[:match.start()], text[match.end():]
        if ERROR_BEFORE.search(before) or re.match(r"[^\W\d_]*\d", after) and re.match(r"[^\W\d_]", after):
            continue  # 3D2 is a name.
        values = readings(match["sign"], match["digits"], match["power"] or match["e"])
        if not values:
            continue
        kind = "range" if RANGE.match(after) or RANGE_BEFORE.search(before) else "limit" if LIMIT.search(before) else \
            "about" if ABOUT.search(before) or ERROR.match(after) else None
        found.append(Printed(values, match.start(), match.end(), kind))
    return found
