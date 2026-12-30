"""Units as documents print them, right after a number or in the header of a table. They are read and compared, never
converted. Symbols keep their capitals, as mW is not MW; what can't be mistaken, such as PPM and ppm, is the same."""

import re
import unicodedata

# The symbols that take prefixes, with those that are used. C and F alone are degrees here.
PREFIXED = {"m": "nμmcdk", "g": "nμmkM", "s": "nμm", "A": "μmk", "Hz": "mkMGT", "N": "mkM", "Pa": "mhkMG", "J": "mkMG", "W": "nμmkMGT", "V": "μmkM",
            "L": "μmcd", "Wh": "kMGT", "B": "kMGT", "eV": "mkMG", "D": "nμm", "cal": "k", "bar": "mk", "mol": "nμmk", "Ω": "mkM", "T": "nμm", "K": "m",
            "S": "μm", "t": "kMG", "yr": ""}
# Other symbols, whatever their capitals.
ANY_CASE = ("ppm", "ppb", "ppt", "psi", "psia", "psig", "bbl", "bpd", "bopd", "stb", "scf", "rpm", "atm", "ft", "yd", "lb", "oz", "min", "hr", "kg", "km", "hz",
            "wt%", "vol%", "mol%", "ha", "db")
# Symbols whose capitals count.
SYMBOLS = {"%": "%", "‰": "‰", "h": "h", "d": "d", "ka": "ka", "Ma": "Ma", "Ga": "Ga", "Myr": "Ma", "kyr": "ka", "Gyr": "Ga", "cP": "cP", "cp": "cP", "md": "mD",
           "Mscf": "Mscf", "MMscf": "MMscf", "Bcf": "Bcf", "Tcf": "Tcf", "Mbbl": "Mbbl", "MMbbl": "MMbbl", "l": "L", "ml": "mL", "C": "°C", "F": "°F", "oC": "°C", "oF": "°F",
           "API": "°API", "mi": "mi", "gal": "gal"}
SAME = {"hr": "h", "hz": "Hz", "db": "dB"}
WORDS = {
    "%": "percent pct", "m": "meter meters metre metres", "ft": "foot feet", "km": "kilometer kilometers kilometre kilometres",
    "cm": "centimeter centimeters centimetre centimetres", "mm": "millimeter millimeters millimetre millimetres",
    "μm": "micrometer micrometers micrometre micrometres micron microns", "inch": "inch inches", "yd": "yard yards", "mi": "mile miles",
    "s": "sec secs second seconds", "min": "mins minute minutes", "h": "hrs hour hours", "d": "day days", "yr": "yrs year years",
    "g": "gram grams", "kg": "kilogram kilograms", "t": "tonne tonnes", "lb": "lbs pound pounds", "K": "kelvin", "°C": "celsius", "°F": "fahrenheit",
    "W": "watt watts", "kW": "kilowatt kilowatts", "MW": "megawatt megawatts", "V": "volt volts", "Pa": "pascal pascals", "MPa": "megapascal megapascals",
    "L": "liter liters litre litres", "bbl": "barrel barrels", "D": "darcy darcies", "mD": "millidarcy millidarcies", "acre": "acre acres"}
BY_WORD = {word: unit for unit, words in WORDS.items() for word in words.split()}
DEGREES = re.compile(r"(?:[°º˚]|deg(?:rees?)?\b\.?)\s?(C(?:elsius)?|F(?:ahrenheit)?|K(?:elvin)?|API)?(?![A-Za-z])", re.IGNORECASE)
TOKEN = re.compile(r"(?:wt|vol|mol)\.?\s?%|[%‰℃℉]|[A-Za-zµμΩΩ]+", re.IGNORECASE)
POWER = re.compile(r"\^?[-−]?[1-4](?!\d|[.,]\d)|⁻?[¹²³⁴]")
# After a number with a space these letters are seldom a unit, such as the D of "3 D". They count when the model names them.
SELDOM = frozenset("ADSHNTJB")
# And right after a number these are more often something else: the K of "10K questions".
SELDOM_ATTACHED = SELDOM | frozenset("KCF")
# A header that is only one of these is more often a name: K, V and W are elements in a table of rocks, and "min" is the lowest.
NAMES = SELDOM | frozenset("CFKLVW") | {"d", "min", "Min", "MIN", "bar"}
# And as the last word of a header, where nothing sets it apart, also these: "Station m", "Phase g", "First day".
LAST_WORDS = re.compile(r"[A-Za-z]|min|bar|API|days?|hours?|years?|seconds?|minutes?", re.IGNORECASE)
# What follows another unit after a space only, without a power: "Pa s", "MW h", "N m", "mD ft".
AFTER_A_SPACE = frozenset(("s", "h", "hr", "m", "ft"))
# Units that have a power in documents. "B2" and "D1" are names.
WITH_POWER = re.compile(r"[nμmcdk]?m|ft|inch|yd|mi|n?s|min|h|d|yr|k?g|L|mL|K|V|A|mol")
# What makes a number larger, and is no unit: "5 million", "50k".
LARGER = re.compile(r"\s*(?:k|K|M|B|G|T|bn|mn|MM)(?![\w/%])|\s*(?:thousand|million|billion|trillion)s?\b")


def symbol(token: str) -> tuple[str, int] | None:
    """The unit that a token stands for, with the power that is in it. None when it is not known."""
    token = token.replace("µ", "μ").replace("\u2126", "Ω").replace("℃", "°C").replace("℉", "°F")
    if token in ("°C", "°F"):
        return token, 1
    if token == "cc":
        return "cm", 3
    if token in SYMBOLS:
        return SYMBOLS[token], 1
    folded = re.sub(r"[.\s]", "", token.casefold())
    if folded in BY_WORD:
        return BY_WORD[folded], 1
    if folded in ANY_CASE:
        return SAME.get(folded, folded), 1
    if token in PREFIXED:
        return token, 1
    base = token[1:]
    prefix = "k" if token[:1] == "K" else token[:1]
    base = "L" if base == "l" else base
    if base in PREFIXED and prefix in PREFIXED[base]:
        return prefix + base, 1
    return None


def read(text: str) -> tuple[int, dict[str, int]] | None:
    """The unit at the start of a text, such as "mg/L in": where it ends, and its symbols with their powers."""
    found: dict[str, int] = {}
    end, sign = 0, 1
    while True:
        if degrees := DEGREES.match(text, end):
            if not degrees[1]:
                return None  # An angle, or nothing that is known.
            kind = degrees[1][0].upper()
            unit, last = ("K" if kind == "K" else "°API" if kind == "A" else f"°{kind}", 1), degrees.end()
        else:
            token = TOKEN.match(text, end)
            unit, last = symbol(token[0]) if token else None, token.end() if token else end
        if not unit:
            return None
        power = POWER.match(text, last)
        if power:
            if not WITH_POWER.fullmatch(unit[0]) or unit[0] == "A" and "-" not in power[0].replace("−", "-").replace("⁻", "-"):
                return None
            last = power.end()
        size = int(unicodedata.normalize("NFKC", power[0]).replace("−", "-").lstrip("^")) if power else 1
        if re.match(r"[^\W_]", text[last:]):
            return None
        found[unit[0]] = found.get(unit[0], 0) + sign * size * unit[1]
        end = last
        if over := re.match(r"(?:\s*/\s*|\s+per\s+)(?=[^\W\d_°])", text[end:], re.IGNORECASE):
            end, sign = end + over.end(), -1
        elif times := re.match(r"\s*[·⋅*]\s*(?=[A-Za-zµμΩ])|\.\s*(?=[A-Za-zµμ]+(?:\^?[-−][1-4]|⁻[¹²³⁴]))", text[end:]):
            end, sign = end + times.end(), 1
        elif (space := re.match(r"\s+", text[end:])) and (following := TOKEN.match(text, end + space.end())) and symbol(following[0]) \
                and (following[0] in AFTER_A_SPACE or re.match(rf"(?:{POWER.pattern})(?!\w)", text[following.end():])) \
                and read(text[end + space.end():]):
            # A product may also use a space, as in "Pa s" and "g cm-3".
            end, sign = end + space.end(), 1
        else:
            return end, found


def canonical(unit: str) -> dict[str, int] | None:
    """A whole unit as its symbols with their powers, so that m/s and m s⁻¹ are the same. None when it is not known."""
    text = " ".join(unit.split()).strip("()[]")
    found = read(text)
    return found[1] if found and found[0] == len(text) else None


def same_unit(one: str, other: str) -> bool:
    known = canonical(one), canonical(other)
    if known != (None, None):
        return known[0] == known[1]
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", one)).casefold() == re.sub(r"\s", "", unicodedata.normalize("NFKC", other)).casefold()


def unit_after(text: str) -> str | None:
    """The unit after a number, allowing for whitespace introduced during conversion."""
    space = re.match(r"\s*", text)[0]
    found = read(text[len(space):])
    if not found:
        # Keep an unfamiliar compound visible. An unrecognized denominator cannot be safely dropped.
        compound = re.match(r"(%|[A-Za-zµμΩ]+)(?:\s*[/·⋅]\s*|\*|\s+per\s+)[A-Za-zµμΩ]+", text[len(space):], re.IGNORECASE)
        if compound and symbol(compound[1]):
            return compound[0]
        return None
    unit = text[len(space):len(space) + found[0]]
    return None if unit in (SELDOM if space else SELDOM_ATTACHED) else unit


def units_in_header(text: str) -> list[str]:
    """A header may be just a unit, or have it after a name, a comma, a slash or in brackets."""
    text = " ".join(text.split())
    bare = text.strip("()[] ")
    if bare and bare not in NAMES and not re.fullmatch(r"[A-Z]\d", bare) and canonical(bare):
        return [bare]
    given = [match[1] for match in re.finditer(r"[(\[]([^()\[\]]{1,20})[)\]]", text)
             if (text[:match.start()] + text[match.end():]).strip() and not (match[1] == "s" and text[:match.start()][-1:].isalpha())]
    if last := re.search(r",\s*([^,()\[\]]{1,12})$", text):
        given.append(last[1])
    elif not given and (last := re.search(r"(?<!\d)(\s/\s*|\bin\s+|\s+)([^,()\[\]\s]+)$", text)) and (last[1].strip() or not LAST_WORDS.fullmatch(last[2])):
        given.append(last[2])
    return [unit.strip() for unit in given if unit.strip() not in SELDOM and canonical(unit)]
