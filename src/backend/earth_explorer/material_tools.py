"""The tools of the materials expert: checking a molecule that was read from a picture (chemistry.py), and the catalogue of
the materials, their properties, compositions and formulations of a document (materials.py).

A model says what something means, and where it is written. Each place, each quote and each number is looked up in the
document here, and what is not there is refused: a catalogue must not say more than its document."""

import asyncio
import json
import re
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_OID, uuid4, uuid5

from doclang import canonical_path

from earth_explorer import chemistry, document_edits, material_databases, materials
from earth_explorer.archive_editor import NotEdited
from earth_explorer.assets import reference
from earth_explorer.chemistry import NoMolecule
from earth_explorer.doclang_io import read_dclx
from earth_explorer.document_index import DocumentIndex
from earth_explorer.documents import picture_data
from earth_explorer.editing import checked_rows
from earth_explorer.materials import (
    AMOUNT, CLASS, CLASSES, CONDITION, FORMULATION, HAS_COMPONENT, HAS_INGREDIENT, HAS_PROPERTY, HAS_STEP, IN_CLASS, KINDS, MEASUREMENT, OF, PRODUCES, SMILES, STEP,
    SYNONYM, UNDER, Catalogue, NotFound, Places, Spot, says, tidy,
)
from earth_explorer.permissions import When, told
from earth_explorer.picture_tools import Picture, check_sight, number, objects, problem, text_of
from earth_explorer.settings import AppError

MOST_ITEMS = 200
MOST_LISTED = 60
QUALIFIERS = {"about": "≈", "at_least": "≥", "at_most": "≤", "above": ">", "below": "<"}
UNITS = {"%": 100, "wt%": 100, "at%": 100, "mol%": 100, "vol%": 100}
WIDE = 700


# Molecules

# Which SMILES were drawn next to which picture since the app started: the asset, the number and the SMILES. Only these are saved
# for a picture, as a model can say that it compared them when it didn't.
MOST_COMPARED = 5_000
COMPARED: OrderedDict[tuple[str, int, str], bool] = OrderedDict()


async def check_molecule(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None], question: Any, call_id: str | None) -> tuple[dict[str, Any], str]:
    found = await asyncio.to_thread(chemistry.molecule, material_databases.smiles_of(arguments))
    about = found.about()
    advice = (When("search_pubchem", "Look it up in PubChem with its inchikey or smiles: when it is there under the name that the document gives, it was read right.")
              if found.inchikey else "It has open places, so it is a family of molecules (Markush), and no single one that a database has.")
    if arguments.get("document") is None and arguments.get("picture") is None:
        return {**about, "note": told(advice)}, f"{found.formula} is a possible molecule"
    check_sight(question)
    picture = await asyncio.to_thread(Picture, box, arguments)
    area = picture.box(arguments["area"], "area") if arguments.get("area") is not None else None

    def beside() -> str:
        """The picture on the left, and the SMILES as a drawing on the right."""
        from PIL import Image, ImageDraw

        original = picture.image.crop((round(area.left), round(area.top), round(area.right), round(area.bottom))) if area else picture.image
        scale = min(WIDE / original.width, 1.4 * WIDE / original.height, 3)
        original = original.resize((max(1, round(original.width * scale)), max(1, round(original.height * scale))), Image.LANCZOS)
        height = max(original.height, WIDE)
        whole = Image.new("RGB", (2 * WIDE + 30, height + 40), "white")
        whole.paste(original, (0, 40))
        whole.paste(chemistry.drawing(found, WIDE, height), (WIDE + 30, 40))
        pen = ImageDraw.Draw(whole)
        pen.text((10, 6), "In the document", "#0057d9", font_size=24)
        pen.text((WIDE + 40, 6), "Your SMILES", "#d6006c", font_size=24)
        pen.line((WIDE + 15, 0, WIDE + 15, height + 40), "#999999", 2)
        return picture_data(whole)["image"]

    image = await asyncio.to_thread(beside)
    COMPARED[picture.asset["id"], picture.number, found.smiles] = True
    while len(COMPARED) > MOST_COMPARED:
        COMPARED.popitem(last=False)
    return {
        "document_id": reference(picture.asset, picture.version), "picture": picture.number, **about,
        "check": told("The image shows the picture at the left, and your SMILES drawn at the right. Compare them part by part: each ring and its size, each double bond, "
                      "each N, O, S and halogen, each group at the edge, and the charges. The drawing can be turned or mirrored. Correct the SMILES and check again until both say the same.", advice),
        "image": image,
    }, f"Picture {picture.number}: {found.formula}"


# What a call gives

class Given:
    """One call of save_materials, put into a catalogue. What can't be found in the document is refused, and the rest goes on."""

    def __init__(self, asset_id: str, catalogue: Catalogue, places: Places, arguments: dict[str, Any]) -> None:
        self.asset_id, self.catalogue, self.places, self.arguments = asset_id, catalogue, places, arguments
        self.refused: list[str] = []
        self.notes: list[str] = []
        self.saved = {"materials": 0, "mentions": 0, "values": 0, "components": 0, "formulations": 0, "pictures": 0}

    def each(self, name: str, take: Callable[[dict[str, Any]], None]) -> None:
        for item in objects(self.arguments.get(name), name, MOST_ITEMS):
            try:
                take(item)
            except AppError as error:  # Also those of a wrong argument: the other items are right.
                self.refuse(item.get("name") or item.get("property") or name, error)

    def refuse(self, what: Any, error: Exception) -> None:
        self.refused.append(f"{str(what)[:80]}: {error}")

    def all(self) -> None:
        for name in self.arguments.get("remove") or []:
            try:
                self.remove(name)
            except NotFound as error:
                self.refuse(name, error)
        # First all of them, as one can be made of another that comes later.
        wanted = objects(self.arguments.get("materials"), "materials", MOST_ITEMS)
        self.unknown()
        self.each("materials", self.material)
        for item in wanted:
            self.composition(item)
        # Models often give the values of a material in it.
        self.arguments = {**self.arguments, "values": [
            *objects(self.arguments.get("values"), "values", MOST_ITEMS),
            *({"material": item.get("name"), **value} for item in wanted for value in objects(item.get("values"), "the values of a material", MOST_ITEMS))]}
        self.each("values", self.value)
        self.each("formulations", self.formulation)
        self.catalogue.without_parts()

    def unknown(self) -> None:
        """Says what is not used, so that a model doesn't think that it was saved."""
        from earth_explorer.tools import TOOLS

        for name, about in TOOLS["save_materials"].properties.items():
            known = about.get("items", {}).get("properties") if name in ("materials", "values", "formulations") else None
            if known and (others := {key for item in objects(self.arguments.get(name), name, 1_000) for key in item} - set(known)):
                self.notes.append(f"Not used, as {name} have no {', '.join(sorted(others))[:200]}.")

    def other(self, name: str) -> int:
        """A material that something is made of: one that is known, an element, or a new one that the document names."""
        if found := self.catalogue.named(name) or self.catalogue.element(name):
            self.mentioned(found)
            return found
        if not self.places.everywhere([name]):
            raise NotFound(f"{name[:80]} is not in materials, and the document doesn't have this name.")
        self.notes.append(f"{name} was added as a material of kind other. Give it in materials to say what it is.")
        found = self.catalogue.material(name, "other")
        self.saved["materials"] += 1
        self.mentioned(found)
        return found

    def mentioned(self, key: int) -> None:
        self.saved["mentions"] += sum(self.catalogue.instance(key, spot) for spot in self.places.everywhere(self.catalogue.names(key)))

    def remove(self, name: Any) -> None:
        name = tidy(str(name))
        found = self.catalogue.named(name) or next((key for key in self.catalogue.of(FORMULATION) if self.catalogue.name(key) == name), None)
        if not found:
            raise NotFound("It is not in this catalogue.")
        self.catalogue.remove(found)

    def sure(self, item: dict[str, Any]) -> float:
        value = item.get("confidence")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1 else 1.0

    def spot(self, item: dict[str, Any], what: str, names: Sequence[str] = ()) -> Spot:
        if not item.get("place") or not item.get("text"):
            raise NotFound(f"{what} needs the place and the exact text that says so.")
        return self.places.find(item["place"], item["text"], names)

    def material(self, item: dict[str, Any]) -> None:
        name, kind = text_of(item.get("name"), "The name of a material", 200), item.get("kind")
        if kind not in KINDS:
            raise NotFound(f"kind must be one of {', '.join(KINDS)}.")
        sure, identifiers = self.sure(item), item.get("identifiers") if isinstance(item.get("identifiers"), dict) else {}
        spots, drawn = [], []
        for each in objects(item.get("mentions"), "mentions", MOST_ITEMS):
            try:
                spots.append(self.spot(each, "A mention"))
            except AppError as error:
                self.refuse(name, error)
        for each in objects(item.get("structures"), "structures", 20):
            element = self.places.index.numbered("picture", each["picture"]) if type(each.get("picture")) is int else None
            if element is None:
                raise NotFound(f"There is no picture {each.get('picture')} in this document.")
            molecule = chemistry.molecule(material_databases.smiles_of(each))
            if (self.asset_id, each["picture"], molecule.smiles) not in COMPARED:
                raise NotFound(told(f"This structure was not compared with picture {each['picture']}.",
                                    When("check_molecule", "Give it to check_molecule with document and picture, look at the drawing, and then save it.")))
            if molecule.open and kind == "compound":
                kind = "markush"
            drawn.append((canonical_path(element.path), molecule))
        synonyms = [text_of(each, "A synonym", 200) for each in item.get("synonyms") or [] if isinstance(each, str) and each.strip()]
        names = list(dict.fromkeys(tidy(each) for each in (name, *synonyms, *(spot.text for spot in spots))))
        known_as = self.identifiers(name, identifiers, drawn)
        formula = known_as.get("formula")
        everywhere = self.places.everywhere([*names, *([formula] if isinstance(formula, str) else [])])
        known = self.catalogue.named(name)
        if not spots and not everywhere and not any(path for path, _ in drawn) and not known:
            raise NotFound("It is not in the text of this document. Give a mention, with the place and the exact text, or the picture with its structure.")
        key = (self.catalogue.element(name) if kind == "element" else None) or self.catalogue.material(name, kind)
        self.saved["materials"] += not known
        for each in names[1:]:
            if each != self.catalogue.name(key):
                self.catalogue.identify(key, SYNONYM, each)
        if item.get("class") in CLASSES:
            self.catalogue.relate(IN_CLASS, key, self.catalogue.entity(CLASS, "", item["class"]))
        for path, molecule in drawn:
            self.catalogue.identify(key, SMILES, molecule.smiles)
            if molecule.inchikey:
                self.catalogue.identify(key, "inchikey", molecule.inchikey)
            if path:
                self.saved["pictures"] += self.catalogue.instance(key, Spot(path, 0, 0, ""), sure)
                self.catalogue.drawn(path, molecule.smiles, sure)
        for field, value in known_as.items():
            self.catalogue.identify(key, field, value)
        self.saved["mentions"] += sum(self.catalogue.instance(key, spot, sure) for spot in [*spots, *everywhere])

    def identifiers(self, name: str, given: dict[str, Any], drawn: list[tuple[str | None, chemistry.Molecule]]) -> dict[str, str]:
        """Those that hold: what is in the document, was read from a picture and checked, or was looked up. A model that writes
        one from memory is often nearly right, which is wrong. The molecule of a SMILES that holds goes into drawn."""
        found: dict[str, str] = {}
        refuse = lambda field, why: self.refused.append(f"{name[:80]}, {field} {str(given[field])[:60]}: {why}")  # noqa: E731
        cid = tidy(str(given.get("pubchem_cid") or ""))
        compound = material_databases.looked_up("compound", cid) if cid else None
        keys = {molecule.inchikey for _, molecule in drawn if molecule.inchikey}
        if cid and not compound:
            refuse("pubchem_cid", told("It was not looked up.", When("search_pubchem", "Look it up with search_pubchem first.")))
        elif compound and keys and compound.get("inchikey") and compound["inchikey"][:14] not in {key[:14] for key in keys}:
            refuse("pubchem_cid", f"It is {compound.get('name')}, {compound.get('formula')}, which is another molecule than the one in the picture. One of the two is wrong.")
        elif compound:
            found["pubchem_cid"] = cid
            if keys and compound.get("inchikey") not in keys:
                self.notes.append(f"CID {cid} has the same skeleton as the picture of {name[:80]}, and another stereo, charge or isotope.")
        if compound and found and not drawn and compound.get("smiles"):
            # What the CID stands for.
            drawn.append((None, chemistry.molecule(compound["smiles"])))
        if given.get("smiles"):
            molecule = chemistry.molecule(given["smiles"])
            if molecule.smiles in {each.smiles for _, each in drawn} or self.written(given["smiles"]) or molecule.inchikey and (
                    found and compound and compound.get("inchikey") == molecule.inchikey or material_databases.compound_with(molecule.inchikey)):
                drawn.append((None, molecule))
            else:
                refuse("smiles", told("It is not in the document, and was not looked up. For a drawn molecule, give it in structures with its picture.",
                                      When("search_pubchem", "For one that is only named, look it up with search_pubchem.")))
        if given.get("formula"):
            formula, said = tidy(str(given["formula"])), {molecule.formula for _, molecule in drawn} | ({str(compound.get("formula"))} if compound and found else set())
            try:
                same = any(chemistry.parts(formula) == chemistry.parts(each) for each in said if "R" not in each and not set(each) & set("+-"))
            except NoMolecule:
                same = False  # Such as La2-xSrxCuO4, which the document has to have.
            if same or self.written(formula):
                found["formula"] = formula
            else:
                refuse("formula", "It is not in the document, and doesn't come from a molecule that was looked up or read from a picture.")
        if given.get("crystal_id"):
            if material_databases.looked_up("crystal", given["crystal_id"]) or self.written(given["crystal_id"]):
                found["crystal_id"] = tidy(str(given["crystal_id"]))[:200]
            else:
                refuse("crystal_id", told("It was not looked up.", When("search_crystals", "Look it up with search_crystals first.")))
        for field in ("cas", "grade"):
            if given.get(field):
                if self.written(given[field]):
                    found[field] = tidy(str(given[field]))[:200]
                else:
                    refuse(field, "It is not in the document.")
        return found

    def written(self, said: Any) -> bool:
        """Whether the document has it somewhere, as it is written here."""
        pattern = materials.name_pattern(tidy(str(said)))
        return bool(pattern) and any(pattern.search(reading.text) for reading in self.places.readings)

    def amount(self, item: dict[str, Any], spot: Spot | None, what: str) -> str:
        """An amount or a value as text, such as ≥ 3–5 wt%. Its numbers must be at its place."""
        unit = tidy(str(item.get("unit") or ""))
        if item.get("balance") is True:
            return "balance"
        if item.get("value") is None:
            said = tidy(str(item.get("value_text") or ""))
            if not said:
                raise NotFound(f"{what} needs its value: a number, or value_text when it is none.")
            return said[:200]
        values = [number(item["value"], what), *([number(item["to"], what)] if item.get("to") is not None else [])]
        for value in values:
            if spot is None or not says(spot.text, value):
                raise NotFound(f"{value:g} is not in “{spot.text[:80] if spot else ''}”. Give the number as the document has it, in its own unit, and the text that has it.")
        sign = QUALIFIERS.get(item.get("qualifier"), "")
        return " ".join(filter(None, (sign, "–".join(f"{value:.10g}" for value in values), unit)))

    def part(self, relation: str, owner: int, item: dict[str, Any], instead: Spot | None) -> None:
        """A component of a material, or an ingredient of a formulation, with how much there is of it."""
        name = text_of(item.get("material"), "The material of a component", 200)
        spot = self.spot(item, name, [name, self.catalogue.name(owner)]) if item.get("text") else instead
        key = self.other(name)
        if key == owner:
            raise NotFound(f"{name} can't be made of itself.")
        unknown = item.get("value") is None and item.get("balance") is not True and not item.get("value_text")
        text = "not given" if unknown else self.amount(item, spot, name)
        role = tidy(str(item.get("role") or ""))[:80]
        amount = self.catalogue.entity(AMOUNT, role, text, relation, str(owner), str(key), text, role)
        self.catalogue.relate(relation, owner, amount)
        self.catalogue.relate(OF, amount, key)
        if spot:
            self.catalogue.instance(amount, spot, self.sure(item))

    def composition(self, item: dict[str, Any]) -> None:
        components = objects(item.get("components"), "components", 60)
        owner = self.catalogue.named(str(item.get("name") or ""))
        if not components or not owner:
            return
        whole: dict[str, float] = {}
        for each in components:
            try:
                instead = self.spot(item["composition_from"], "composition_from") if isinstance(item.get("composition_from"), dict) else None
                self.part(HAS_COMPONENT, owner, each, instead)
                self.saved["components"] += 1
                if isinstance(each.get("value"), (int, float)):
                    unit = str(each.get("unit") or "")
                    whole[unit] = whole.get(unit, 0) + (each["value"] + (each["to"] if isinstance(each.get("to"), (int, float)) else each["value"])) / 2
            except AppError as error:
                self.refuse(f"{item.get('name')}, {each.get('material')}", error)
        for unit, total in whole.items():
            rest = any(each.get("balance") is True for each in components)
            if unit in UNITS and (total > 101 or total < 95 and not rest):
                self.notes.append(f"The components of {item.get('name')} make {total:.4g} {unit}"
                                  + (". Check the numbers." if total > 101 else ", without one that is the balance. Say so, or add what is missing if the document has it."))
            elif unit in UNITS and rest:
                self.notes.append(f"The balance of {item.get('name')} is about {100 - total:.4g} {unit}.")

    def conditions(self, owner: int, item: dict[str, Any]) -> None:
        for each in item.get("conditions") or []:
            if isinstance(each, str) and each.strip():
                self.catalogue.relate(UNDER, owner, self.catalogue.entity(CONDITION, "", tidy(each)[:200]))

    def value(self, item: dict[str, Any]) -> None:
        name, of = text_of(item.get("property"), "The property", 120), text_of(item.get("material"), "The material of a value", 200)
        key = self.other(of)
        spot = self.spot(item, f"The {name} of {of}", self.catalogue.names(key))
        text = self.amount(item, spot, f"The {name} of {of}")
        under = sorted(tidy(each) for each in item.get("conditions") or [] if isinstance(each, str))
        known = len(self.catalogue.entities)
        value = self.catalogue.entity(MEASUREMENT, tidy(name), text, str(key), tidy(name), text, under)
        self.saved["values"] += len(self.catalogue.entities) > known
        self.catalogue.relate(HAS_PROPERTY, key, value, self.sure(item))
        self.conditions(value, item)
        self.catalogue.instance(value, spot, self.sure(item))

    def formulation(self, item: dict[str, Any]) -> None:
        name = text_of(item.get("name"), "The name of a formulation", 200)
        spot = self.spot(item, name)
        known = len(self.catalogue.entities)
        key = self.catalogue.entity(FORMULATION, "", tidy(name))
        self.saved["formulations"] += len(self.catalogue.entities) > known
        self.catalogue.instance(key, spot, self.sure(item))
        if item.get("produces"):
            self.catalogue.relate(PRODUCES, key, self.other(text_of(item["produces"], "produces", 200)))
        for each in objects(item.get("ingredients"), "ingredients", 60):
            try:
                self.part(HAS_INGREDIENT, key, each, spot)
            except AppError as error:
                self.refuse(f"{name}, {each.get('material')}", error)
        for order, each in enumerate(objects(item.get("steps"), "steps", 60), 1):
            try:
                there, said = self.spot(each, f"Step {order}"), text_of(each.get("step"), "A step", 300)
                step = self.catalogue.entity(STEP, "", f"{order}. {said}", str(key), order, said)
                self.catalogue.relate(HAS_STEP, key, step)
                self.conditions(step, each)
                self.catalogue.instance(step, there, self.sure(each))
            except AppError as error:
                self.refuse(name, error)


def counted(catalogue: Catalogue) -> str:
    kinds = {name: len(catalogue.of(kind)) for name, kind in (("materials", materials.MATERIAL), ("values", MEASUREMENT), ("formulations", FORMULATION))}
    return json.dumps({**kinds, "instances": len(catalogue.instances)})


def found_document(box: Any, arguments: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    found = box.assets.resolve(arguments.get("document"), "unstructured")
    if not found:
        raise problem(told("There is no document with this document_id.", When("list_assets", "Use list_assets to see them.")))
    return found


async def save_materials(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None], question: Any, call_id: str | None) -> tuple[dict[str, Any], str]:
    from earth_explorer.tools import report_dataset

    asset, version = await asyncio.to_thread(found_document, box, arguments)
    latest = asset["versions"][-1]
    if latest["number"] != version["number"]:
        with box.assets.catalogue.reading() as db:
            same = document_edits.origin_of(db, asset["id"], version["number"]) == document_edits.origin_of(db, asset["id"], latest["number"])
        if not same:
            raise problem(f"This document was converted again since. Read its version {latest['number']}, {reference(asset, latest)}, as its places are others.")
    if not any(arguments.get(name) for name in ("materials", "values", "formulations", "remove")):
        raise problem("Give materials, values, formulations, or the names to remove.")
    given: list[Given] = []

    def change(path: Path, index: DocumentIndex) -> tuple[dict[str, list[dict[str, Any]]], str | None, str] | None:
        dclx = read_dclx(path)
        before, catalogue = Catalogue(dclx), Catalogue(dclx)
        each = Given(asset["id"], catalogue, Places(dclx, index), arguments)
        given[:] = [each]
        each.all()
        rows = catalogue.rows()
        return None if materials.same_rows(before.rows(), rows) else (rows, counted(before) if materials.has_any(before) else None, counted(catalogue))

    effect = str(uuid5(NAMESPACE_OID, f"{question.request_id}:{call_id}:materials")) if question and call_id else str(uuid4())
    try:
        made = await asyncio.to_thread(document_edits.annotate, box.assets, box.library, asset["id"], change, "save_materials", effect)
    except NotEdited as error:
        raise problem(f"The materials could not be saved in the document. {error}") from error
    done = given[0] if given else None
    asset = await asyncio.to_thread(box.assets.read, asset["id"])
    version = next(each for each in asset["versions"] if each["number"] == made) if made else asset["versions"][-1]
    if made:
        report_dataset("updated", asset, version)
        notify({"library": {"changed": 1}})
    new = {name: count for name, count in (done.saved if done else {}).items() if count}
    refused = done.refused if done else []
    return {
        "document_id": reference(asset, version), "saved": f"In version {made} of the document. The earlier versions stay as they are." if made else "Nothing changed.",
        "new": new, **({"refused": refused[:40], "refused_count": len(refused)} if refused else {}), **({"notes": done.notes[:20]} if done and done.notes else {}),
        "total": json.loads(counted(done.catalogue)) if done else None,
        **({"note": "What was refused is not saved. Correct it with the exact words of the document, or leave it out: don't tell the user that it is there."} if refused else {}),
    }, (f"{', '.join(f'{count:,} {name}' for name, count in new.items()) or 'The catalogue'} saved in version {made}" if made else "Nothing changed") + (f", {len(refused)} refused" if refused else "")


# Reading the catalogue

TABLE = [("material", "text"), ("kind", "text"), ("class", "text"), ("formula", "text"), ("smiles", "text"), ("pubchem_cid", "text"), ("what", "text"), ("name", "text"),
         ("value", "text"), ("number", "number"), ("to", "number"), ("unit", "text"), ("conditions", "text"), ("page", "number"), ("place", "text"), ("text", "text")]
VALUE = re.compile(r"(?:[≈≥≤><] )?(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)(?:–(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?))?(?: (.+))?")


def split(text: str) -> tuple[float | None, float | None, str | None]:
    """The numbers and the unit of a value, such as ≥ 3–5 wt%."""
    match = VALUE.fullmatch(text)
    return (float(match[1]), float(match[2]) if match[2] else None, match[3]) if match else (None, None, None)


def table_rows(found: dict[str, Any]) -> list[list[Any]]:
    """One row for each value and component of each material, and one for a material without any."""
    rows = []
    for each in found["materials"]:
        known = each.get("identifiers", {})
        about = [each["name"], each["kind"], each.get("class"), *("; ".join(known.get(name, [])) or None for name in ("formula", "smiles", "pubchem_cid"))]
        lines = [("property", value["property"], value["value"], value.get("conditions"), value) for value in each["values"]] + \
                [("component", part["material"], part["amount"], part.get("role"), part) for part in each["components"]]
        for what, name, value, conditions, place in lines or [("mention", None, None, None, each["first"] or {})]:
            rows.append([*about, what, name, value, *(split(value) if value else (None, None, None)), conditions, place.get("page"), place.get("place"), place.get("text")])
    return rows


def of_document(box: Any, path: Path) -> dict[str, Any] | None:
    """The catalogue of a document, or None when it has none."""
    dclx = read_dclx(path)
    catalogue = Catalogue(dclx)
    return materials.listed(catalogue, Places(dclx, box.library.index(path))) if materials.has_any(catalogue) else None


async def read_materials(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None]) -> tuple[dict[str, Any], str]:
    from earth_explorer.tools import describe_table_for_model, report_dataset, text_argument

    asset, version = await asyncio.to_thread(found_document, box, arguments)
    found = await asyncio.to_thread(of_document, box, box.assets.document_path(asset, version))
    if not found:
        latest = asset["versions"][-1]
        newer = f"Its newest version is {reference(asset, latest)}." if latest["number"] != version["number"] else ""
        return {"document_id": reference(asset, version), "materials": [], "note": told(
            f"This version has no catalogue of materials. {newer}".strip(), When("save_materials", "Read the document, and make one with save_materials."))}, "No materials yet"
    wanted, rows = tidy(str(arguments.get("name") or "")).casefold(), table_rows(found)
    chosen = [each for each in found["materials"] if not wanted or wanted in each["name"].casefold()
              or any(wanted in value.casefold() for values in each.get("identifiers", {}).values() for value in values)]
    made = [each for each in found["formulations"] if not wanted or wanted in each["name"].casefold() or any(wanted in name.casefold() for name in each["produces"])]
    start = arguments.get("start") if type(arguments.get("start")) is int and arguments["start"] > 0 else 0
    answer = {"document_id": reference(asset, version), "found": len(chosen), "materials": chosen[start:start + MOST_LISTED], "formulations": made[:MOST_LISTED]}
    if len(chosen) > start + MOST_LISTED:
        answer["note"] = f"These are {start + 1} to {start + MOST_LISTED}. For more, use start {start + MOST_LISTED}."
    if arguments.get("save_as"):
        named = [{"name": name, "kind": kind} for name, kind in TABLE]
        recipe = {"type": "extracted", "inputs": [{"id": asset["id"], "version": version["number"], "title": asset["title"]}]}
        saved, saved_version = await asyncio.to_thread(box.assets.add_table, text_argument(arguments, "save_as"), named, checked_rows(named, rows), recipe,
                                                       f"From {asset['origin'].get('url') or asset['title']}")
        report_dataset("created", saved, saved_version)
        answer["table"] = describe_table_for_model(saved, saved_version)
    return answer, f"{len(chosen):,} {'material' if len(chosen) == 1 else 'materials'} and {len(made):,} {'formulation' if len(made) == 1 else 'formulations'}"
