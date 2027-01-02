"""The materials of a document, in the annotations of its DCLX file: where each is mentioned, what it is, what was measured
of it, what it is made of, and how it is made. DocLang reads and writes them (annotations/instances.csv, entities.csv,
relations.csv and properties.csv); document.xml stays as it is, byte for byte.

An instance is a place in the document: the path of an element, and the characters in its text, as DocLang's index reads
it. An entity is what it stands for, and a relation links two of them. DocLang has no columns for more, so everything that
is known is an entity of its own:

    material --has_identifier--> identifier   (subtype smiles, inchikey, pubchem_cid, formula, synonym, …)
    material --in_class--------> material_class   (organic, inorganic, hybrid)
    material --has_property----> measurement  (subtype: the property, name: the value) --under--> condition
    material --has_component---> amount       (name: 18 wt%) --of--> material
    formulation --produces--> material,  --has_ingredient--> amount --of--> material,  --has_step--> step --under--> condition

The SMILES of a drawn molecule is also a property (smiles) of its picture. Hashes are the first 8 bytes of a SHA-256, and those
of entities and instances never mean each other. Relations link entities.
"""

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from doclang import DoclangXDocument, canonical_path

from earth_explorer import chemistry
from earth_explorer.document_index import DocumentIndex, quote_pattern
from earth_explorer.doclang_io import read_dclx
from earth_explorer.settings import AppError

MATERIAL, CLASS, IDENTIFIER, MEASUREMENT, CONDITION = "material", "material_class", "identifier", "measurement", "condition"
AMOUNT, FORMULATION, STEP = "amount", "formulation", "step"
# The types of our entities and instances. Others in the file are of somebody else, and stay.
OURS = (MATERIAL, CLASS, IDENTIFIER, MEASUREMENT, CONDITION, AMOUNT, FORMULATION, STEP)
HAS_IDENTIFIER, IN_CLASS, HAS_PROPERTY, UNDER = "has_identifier", "in_class", "has_property", "under"
HAS_COMPONENT, OF, PRODUCES, HAS_INGREDIENT, HAS_STEP = "has_component", "of", "produces", "has_ingredient", "has_step"
OUR_RELATIONS = (HAS_IDENTIFIER, IN_CLASS, HAS_PROPERTY, UNDER, HAS_COMPONENT, OF, PRODUCES, HAS_INGREDIENT, HAS_STEP)
SMILES = "smiles"
SYNONYM = "synonym"
KINDS = ("element", "compound", "polymer", "alloy", "mineral", "ceramic", "glass", "composite", "mixture", "solution", "markush", "other")
CLASSES = ("organic", "inorganic", "hybrid")
MOST_ROWS = 50_000
# A name that is an ordinary word too when it is this short, such as In, As or He: only where the model says.
LEAST_SEARCHED = 3
# What a name has when its capitals count, such as CO2, PbTe or PEDOT:PSS.
WRITTEN_SO = re.compile(r"\d|.[A-Z]")
NUMBER = re.compile(r"(?<![\w.])([-+−–]?\s?\d+(?:[ \u2009,]\d{3})+(?:\.\d+)?|[-+−–]?\s?\d+(?:\.\d+)?|[-+−–]?\s?\.\d+)(?:\s?[×x·*]\s?10\s?\^?\s?([-+−–]?\s?\d+)|[eE]([-+−–]?\d+))?")


class NotFound(AppError):
    """A place, a text or a material that is not there."""


def tidy(text: str) -> str:
    """A name in one way of writing: TiO₂ is TiO2. Capitals count, as Co is not CO."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def hashed(*parts: Any) -> int:
    return int.from_bytes(hashlib.sha256(json.dumps(["earth-explorer", *parts], ensure_ascii=False).encode()).digest()[:8]) or 1


def entity_hash(kind: str, *key: Any) -> int:
    return hashed("entity", kind, *key)


@dataclass(frozen=True)
class Spot:
    """A part of the text that DocLang reads at a path. A picture is a spot without text."""
    path: str
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Reading:
    """A text of the document, as DocLang's index has it: a paragraph, a heading, a caption, a list item or a cell."""
    path: str
    text: str
    page: int
    # The element or the cell that it is in, or itself.
    owner: str
    furniture: bool


class Places:
    """The texts of a document by their path, and the handles that a model gets for them, such as e12 or e40:r3c2."""

    def __init__(self, dclx: DoclangXDocument, index: DocumentIndex) -> None:
        self.index = index
        self.readings: list[Reading] = []
        for each in dclx.document_index().iter_elements():
            if each.text.strip() and each.kind in ("component", "cell", "list_item", "property") and each.tag not in ("marker", "description", "summary", "label"):
                # A cell or a list item has blocks of its own sometimes.
                owner = each.container_xpath if each.container_virtual else each.xpath
                self.readings.append(Reading(each.xpath, each.text, each.page, owner, each.furniture))
        self.handles: dict[str, str] = {}
        for element in index.elements:
            self.handles.setdefault(canonical_path(element.path), element.handle)
            for cell in element.cells:
                self.handles[canonical_path(cell.path)] = f"{element.handle}:r{cell.row}c{cell.column}"
        self.by_path: dict[str, Reading] = {}
        for reading in self.readings:
            self.by_path.setdefault(reading.path, reading)
        self.cells = {canonical_path(cell.path): (element, cell) for element in index.elements for cell in element.cells}
        self.pages = {canonical_path(element.path): element.page for element in index.elements}

    def handle(self, path: str) -> str | None:
        """Of an element, or of the nearest one that it is in."""
        reading = self.by_path.get(path)
        for each in (path, reading.owner if reading else None):
            if each in self.handles:
                return self.handles[each]
        while "/" in path.strip("/"):
            path = path.rpartition("/")[0]
            if path in self.handles:
                return self.handles[path]
        return None

    def page(self, path: str) -> int | None:
        return self.by_path[path].page if path in self.by_path else self.pages.get(path)

    def at(self, handle: Any) -> list[Reading]:
        """The texts of a place: for a table all its cells, for a picture or a table its caption too, and for a heading all that
        is below it, as a model often knows only the heading."""
        element, cell = self.index.at(handle)
        if element.kind == "heading":
            paths = {canonical_path(each.path) for each in self.index.elements if each is element or element.order in each.section}
            return [each for each in self.readings if each.path in paths or each.owner in paths or any(each.path.startswith(f"{path}/") for path in paths)]
        path = canonical_path((cell or element).path)
        exact = [each for each in self.readings if path in (each.path, each.owner)]
        return exact or ([] if cell else [each for each in self.readings if each.path.startswith(f"{path}/")])

    def find(self, handle: Any, quote: Any, names: Iterable[str] = ()) -> Spot:
        """The place of these exact words in an element. names: what it is about, to choose the right row of a table when
        several cells say the same. Raises NotFound or PlaceNotFound."""
        # 3.0 is not in 3.03, 20 not in 120, and 2 not in SnO2.
        words = quote_pattern(quote).pattern
        said = " ".join(str(quote).split())
        pattern = re.compile((r"(?<![^\W_])(?<!\d[.,])" if said[0].isdigit() else "") + words + (r"(?!\d)(?![.,]\d)" if said[-1].isdigit() else ""))

        def among(readings: Iterable[Reading]) -> list[tuple[Reading, re.Match[str]]]:
            return [(reading, match) for reading in readings if (match := pattern.search(reading.text))]

        found = among(self.at(handle))
        if not found:
            elsewhere = list(dict.fromkeys(there for reading, _ in among(self.readings) if (there := self.handle(reading.path))))[:4]
            raise NotFound(f"“{said[:80]}” is not at {handle}." + (f" It is at {', '.join(elsewhere)}." if elsewhere else " Give the words exactly as they are there."))
        cells = [each for each in found if each[0].owner in self.cells or each[0].path in self.cells]
        if len(cells) > 1 and len(cells) == len(found):
            found = [each for each in cells if self.about(each[0], names)]
            if len(found) != 1:
                raise NotFound(f"“{said[:80]}” is in {len(cells)} cells of the table. Give the place of the right one: {', '.join(str(self.handle(each.path)) for each, _ in cells[:6])}.")
        reading, match = found[0]
        start = match.start()
        # The sign before a number belongs to it, as in −5.3, but not the dash of 3.0–5.3.
        if said[0].isdigit() and start and reading.text[start - 1] in "-−–" and not reading.text[:start - 1].rstrip()[-1:].isalnum():
            start -= 1
        return Spot(reading.path, start, match.end(), reading.text[start:match.end()])

    def about(self, reading: Reading, names: Iterable[str]) -> bool:
        """Whether the row or the column of a cell names one of these."""
        table, cell = self.cells.get(reading.path) or self.cells[reading.owner]
        patterns = [pattern for name in names if (pattern := name_pattern(name) or quote_pattern(name))]
        return any(pattern.search(each.text) for each in table.cells if each is not cell and (each.row == cell.row or each.column == cell.column) for pattern in patterns)

    def everywhere(self, names: Iterable[str]) -> list[Spot]:
        """Where these names are as whole words, in the whole document without the headers and footers of its pages."""
        patterns = [pattern for name in names if (pattern := name_pattern(name))]
        return [Spot(reading.path, match.start(), match.end(), match[0])
                for reading in self.readings if not reading.furniture for pattern in patterns for match in pattern.finditer(reading.text)]


def name_pattern(name: str) -> re.Pattern[str] | None:
    """Finds a name. None for one that is too short to look for by itself."""
    if len(name) < LEAST_SEARCHED and not any(each.isdigit() for each in name):
        return None
    # A PDF can have a space before a number that was written lower: TiO 2.
    inner = re.sub(r"(?<=[A-Za-z)\]])(?=\d)", r"\\s?", quote_pattern(name).pattern) if WRITTEN_SO.search(name) else quote_pattern(name).pattern
    return re.compile(rf"(?<![^\W_]){inner}(?![^\W_])", 0 if WRITTEN_SO.search(name) or name.isupper() else re.IGNORECASE)


def numbers(text: str) -> list[float]:
    """The numbers in a text, such as 1,200, −5.3 or 1.5 × 10^−3."""
    def plain(part: str) -> str:
        return re.sub(r"[ \u2009,]", "", part).replace("−", "-").replace("–", "-")

    found = []
    for match in NUMBER.finditer(text):
        whole, power = float(plain(match[1])), int(plain(match[2] or match[3] or "0"))
        before = text[:match.start()].rstrip()[-1:]
        # In “3.0 – 3.2” the dash is no sign. In “Ag – 3.2” it can be either.
        either = whole < 0 and before.isalpha() and match.start() > 0
        for value in (abs(whole),) if whole < 0 and before.isdigit() else (whole, abs(whole)) if either else (whole,):
            found += [value * 10.0 ** power] if abs(power) < 300 else []
    # 10−3, where the 3 was written higher.
    found += [10.0 ** int(plain(match[1])) for match in re.finditer(r"(?<![\w.])10\s?\^?\s?([-−–]\s?\d{1,2}|(?<=\^)\d{1,2})(?![\d.])", text)]
    return found


def says(text: str, value: float) -> bool:
    """Whether a number is in a text. Only the way of writing may differ."""
    return any(abs(each - value) <= 1e-9 * max(1, abs(value)) for each in numbers(text))


class Catalogue:
    """The annotations of one document, in memory: what is there, and what is added. rows() gives them back to DocLang."""

    def __init__(self, dclx: DoclangXDocument) -> None:
        self.instances, self.relations, self.properties = list(dclx.instances()), list(dclx.relations()), list(dclx.properties())
        self.entities = {row["ehash"]: row for row in dclx.entities()}
        self.links = {(row["name"], row["hash_i"], row["hash_j"]) for row in self.relations}
        self.known = {(row["ehash"], row["xpath"], row["char_i"], row["char_j"]) for row in self.instances}

    # Adding

    def entity(self, kind: str, subtype: str, name: str, *key: Any) -> int:
        """An entity of ours. key: what makes it this one, when its name is not enough, such as the material of a value."""
        found = entity_hash(kind, *(key or (name,)))
        self.entities.setdefault(found, {"type": kind, "subtype": subtype, "name": name, "ehash": found, "count": 0})
        return found

    def material(self, name: str, kind: str | None = None) -> int:
        """The material with this name or synonym, made when it is not there and its kind is given."""
        if there := self.named(name):
            if kind and self.entities[there]["subtype"] == "other":
                self.retype(there, kind)
            return there
        if not kind:
            raise NotFound(f"There is no material {name[:80]} in this document yet: give it in materials too.")
        return self.entity(MATERIAL, kind, tidy(name))

    def element(self, name: str) -> int | None:
        """A chemical element by its symbol or its name: aluminium is Al."""
        symbol = chemistry.element(name)
        if not symbol:
            return None
        found = self.material(symbol, "element")
        for each in chemistry.element_names(symbol):
            self.identify(found, SYNONYM, each)
        return found

    def names(self, ehash: int) -> list[str]:
        return [self.name(ehash), *(self.name(row["hash_j"]) for row in self.relations if row["name"] == HAS_IDENTIFIER and row["hash_i"] == ehash
                                    and self.entities.get(row["hash_j"], {}).get("subtype") in (SYNONYM, "formula"))]

    def retype(self, ehash: int, kind: str) -> None:
        for row in (self.entities[ehash], *(each for each in self.instances if each["ehash"] == ehash)):
            row["subtype"] = kind

    def named(self, name: str) -> int | None:
        name = tidy(name)
        by_name = {row["name"]: key for key, row in self.entities.items() if row["type"] == MATERIAL}
        if name in by_name:
            return by_name[name]
        called = {(self.entities[row["hash_j"]]["name"]): row["hash_i"] for row in self.relations
                  if row["name"] == HAS_IDENTIFIER and self.entities.get(row["hash_j"], {}).get("subtype") == SYNONYM and row["hash_i"] in self.entities}
        if name in called:
            return called[name]
        # Titanium dioxide is titanium dioxide, but CO is not Co.
        if WRITTEN_SO.search(name) or len(name) <= LEAST_SEARCHED:
            return None
        found = {key for known, key in [*by_name.items(), *called.items()] if known.casefold() == name.casefold()}
        return found.pop() if len(found) == 1 else None

    def relate(self, name: str, one: int, other: int, sure: float = 1.0) -> None:
        if (name, one, other) not in self.links:
            self.links.add((name, one, other))
            self.relations.append({"name": name, "conf": sure, "hash_i": one, "hash_j": other})

    def instance(self, ehash: int, spot: Spot, sure: float = 1.0) -> bool:
        """Whether it is a new one."""
        if (ehash, spot.path, spot.start, spot.end) in self.known:
            return False
        self.known.add((ehash, spot.path, spot.start, spot.end))
        entity = self.entities[ehash]
        self.instances.append({
            "type": entity["type"], "subtype": entity["subtype"], "xpath": spot.path, "conf": sure, "ehash": ehash,
            "ihash": hashed("instance", str(ehash), spot.path, spot.start, spot.end), "char_i": spot.start, "char_j": spot.end, "name": entity["name"], "original": spot.text})
        return True

    def identify(self, material: int, kind: str, value: str) -> None:
        self.relate(HAS_IDENTIFIER, material, self.entity(IDENTIFIER, kind, value, kind, value))

    def drawn(self, path: str, smiles: str, sure: float) -> None:
        """The SMILES of a picture. A picture can have several molecules, so each has a row."""
        if not any(row["type"] == SMILES and row["xpath"] == path and row["label"] == smiles for row in self.properties):
            self.properties.append({"type": SMILES, "xpath": path, "label": smiles, "confidence": sure})

    # Removing

    def remove(self, ehash: int) -> None:
        """Takes out a material or a formulation, with what belongs only to it. Raises NotFound while another one is made of it."""
        users = [row["hash_i"] for row in self.relations if row["hash_j"] == ehash and row["name"] in (OF, PRODUCES)]
        own = {ehash} | {row["hash_j"] for row in self.relations if row["hash_i"] == ehash and row["name"] in (HAS_PROPERTY, HAS_COMPONENT, HAS_INGREDIENT, HAS_STEP)}
        if any(each not in own for each in users):
            raise NotFound(f"{self.entities[ehash]['name']} is a part of something else in this document, which has to go first.")
        drawn = {self.entities[row["hash_j"]]["name"] for row in self.relations
                 if row["hash_i"] == ehash and row["name"] == HAS_IDENTIFIER and self.entities.get(row["hash_j"], {}).get("subtype") == SMILES}
        pictures = {row["xpath"] for row in self.instances if row["ehash"] == ehash}
        self.properties = [row for row in self.properties if not (row["type"] == SMILES and row["xpath"] in pictures and row["label"] in drawn)]
        self.entities = {key: row for key, row in self.entities.items() if key not in own}
        self.instances = [row for row in self.instances if row["ehash"] not in own]
        self.relations = [row for row in self.relations if not {row["hash_i"], row["hash_j"]} & own]
        # Identifiers, classes and conditions that nothing has any more.
        linked = {each for row in self.relations for each in (row["hash_i"], row["hash_j"])}
        self.entities = {key: row for key, row in self.entities.items() if key in linked or row["type"] not in (IDENTIFIER, CLASS, CONDITION)}
        self.links = {(row["name"], row["hash_i"], row["hash_j"]) for row in self.relations}
        self.known = {(row["ehash"], row["xpath"], row["char_i"], row["char_j"]) for row in self.instances}

    def without_parts(self) -> None:
        """Steel in stainless steel is no mention of steel, when both are in the catalogue: the longer one counts."""
        places: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.instances:
            if row["type"] == MATERIAL and row["char_j"] > row["char_i"]:
                places[row["xpath"]].append(row)
        gone = {row["ihash"] for rows in places.values() for row in rows if any(
            other["ehash"] != row["ehash"] and other["char_i"] <= row["char_i"] and other["char_j"] >= row["char_j"]
            and other["char_j"] - other["char_i"] > row["char_j"] - row["char_i"] for other in rows)}
        self.instances = [row for row in self.instances if row["type"] != MATERIAL or row["ihash"] not in gone]
        self.known = {(row["ehash"], row["xpath"], row["char_i"], row["char_j"]) for row in self.instances}

    def rows(self) -> dict[str, list[dict[str, Any]]]:
        """All tables, as DocLang takes them, with the count of each of our entities."""
        counts: dict[int, int] = defaultdict(int)
        for row in self.instances:
            counts[row["ehash"]] += 1
        for key, row in self.entities.items():
            if row["type"] in OURS:
                row["count"] = counts[key]
        found = {"instances": self.instances, "entities": list(self.entities.values()), "relations": self.relations, "properties": self.properties}
        if max(map(len, found.values())) > MOST_ROWS:
            raise NotFound(f"A document can have at most {MOST_ROWS:,} annotations of a kind.")
        return found

    # Reading

    @cached_property
    def out(self) -> dict[tuple[str, int], list[int]]:
        found: dict[tuple[str, int], list[int]] = defaultdict(list)
        for row in self.relations:
            if row["hash_j"] in self.entities:
                found[row["name"], row["hash_i"]].append(row["hash_j"])
        return found

    def name(self, ehash: int) -> str:
        return self.entities[ehash]["name"]

    def of(self, kind: str) -> list[int]:
        return [key for key, row in self.entities.items() if row["type"] == kind]


def read(path: Path) -> Catalogue:
    return Catalogue(read_dclx(path))


def has_any(catalogue: Catalogue) -> bool:
    return any(row["type"] in (MATERIAL, FORMULATION) for row in catalogue.entities.values())


def listed(catalogue: Catalogue, places: Places) -> dict[str, Any]:
    """The materials and the formulations of a document, for people and models."""
    at: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in catalogue.instances:
        at[row["ehash"]].append(row)

    def where(row: dict[str, Any]) -> dict[str, Any]:
        return {"place": places.handle(row["xpath"]), "page": places.page(row["xpath"]), "text": row["original"]}

    def first(ehash: int) -> dict[str, Any]:
        return where(at[ehash][0]) if at[ehash] else {}

    def conditions(ehash: int) -> dict[str, str]:
        found = ", ".join(catalogue.name(each) for each in catalogue.out[UNDER, ehash])
        return {"conditions": found} if found else {}

    def amounts(relation: str, owner: int) -> list[dict[str, Any]]:
        found = []
        for each in catalogue.out[relation, owner]:
            material = next(iter(catalogue.out[OF, each]), None)
            role = catalogue.entities[each]["subtype"]
            found.append({"material": catalogue.name(material) if material else None, "amount": catalogue.name(each), **({"role": role} if role else {}), **first(each)})
        return found

    pictures = {canonical_path(element.path): element.number for element in places.index.elements if element.kind == "picture"}
    found = []
    for key in catalogue.of(MATERIAL):
        identifiers: dict[str, Any] = {}
        for each in catalogue.out[HAS_IDENTIFIER, key]:
            identifiers.setdefault(catalogue.entities[each]["subtype"], []).append(catalogue.name(each))
        mentions = [row for row in at[key] if row["xpath"] not in pictures]
        kind = next((catalogue.name(each) for each in catalogue.out[IN_CLASS, key]), None)
        found.append({
            "name": catalogue.name(key), "kind": catalogue.entities[key]["subtype"], **({"class": kind} if kind else {}), **({"identifiers": identifiers} if identifiers else {}),
            "mentions": len(mentions), "pages": sorted({page for row in mentions if (page := places.page(row["xpath"]))}), "first": where(mentions[0]) if mentions else None,
            "pictures": sorted({number for row in at[key] if (number := pictures.get(row["xpath"]))}),
            "values": [{"property": catalogue.entities[each]["subtype"], "value": catalogue.name(each), **conditions(each), **first(each)} for each in catalogue.out[HAS_PROPERTY, key]],
            "components": amounts(HAS_COMPONENT, key),
        })
    made = [{
        "name": catalogue.name(key), "produces": [catalogue.name(each) for each in catalogue.out[PRODUCES, key]], **first(key), "ingredients": amounts(HAS_INGREDIENT, key),
        "steps": [{"step": catalogue.name(each), **conditions(each), **first(each)} for each in sorted(catalogue.out[HAS_STEP, key], key=lambda each: int(catalogue.name(each).partition(".")[0]))],
    } for key in catalogue.of(FORMULATION)]
    return {"materials": found, "formulations": made}


def same_rows(one: dict[str, Sequence[dict[str, Any]]], other: dict[str, Sequence[dict[str, Any]]]) -> bool:
    return all(list(one[name]) == list(other[name]) for name in ("instances", "entities", "relations", "properties"))
