"""Looks up molecules in PubChem, and crystals in the databases that speak OPTIMADE: the Open Materials Database, the
Materials Project and OQMD. They get the name, the formula or the SMILES that is looked for, and nothing else."""

import asyncio
import math
from collections import OrderedDict
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

from earth_explorer import chemistry, services
from earth_explorer.permissions import When, told
from earth_explorer.trace import fetch

# The Open Materials Database can need 15 seconds.
TIMEOUT = 60.0
TRIES = (2, 6)
MOST_FOUND = 10
PUBCHEM_FIELDS = "Title,IUPACName,MolecularFormula,MolecularWeight,SMILES,InChIKey,Charge"

# What the databases gave since the app started, the last of it: compounds by CID, and the ids of crystals. An identifier that
# a model writes from memory is often wrong, so only these are saved (material_tools.py).
MOST_KEPT = 5_000
LOOKED_UP: OrderedDict[str, dict[str, Any]] = OrderedDict()


def remember(kind: str, entry: str, about: dict[str, Any]) -> None:
    LOOKED_UP[f"{kind}:{entry}"] = about
    LOOKED_UP.move_to_end(f"{kind}:{entry}")
    while len(LOOKED_UP) > MOST_KEPT:
        LOOKED_UP.popitem(last=False)


def looked_up(kind: str, entry: Any) -> dict[str, Any] | None:
    return LOOKED_UP.get(f"{kind}:{entry}")


def smiles_of(given: dict[str, Any]) -> Any:
    """The SMILES that a model gives: itself, or by the CID of a compound that was looked up, as a long one is not copied
    without mistakes. open_place makes a place for R in it."""
    smiles = given.get("smiles")
    if given.get("pubchem_cid"):
        compound = looked_up("compound", str(given["pubchem_cid"]).strip())
        if not compound or not compound.get("smiles"):
            raise problem(told(f"CID {str(given['pubchem_cid'])[:20]} was not looked up.", When("search_pubchem", "Look it up with search_pubchem first.")))
        smiles = compound["smiles"]
    place = given.get("open_place")
    if isinstance(place, dict) and (place.get("on") or place.get("instead_of")):
        smiles = chemistry.opened(smiles, place.get("on"), place.get("instead_of"))
    return smiles


def compound_with(inchikey: str) -> dict[str, Any] | None:
    """A compound of PubChem that was looked up and has this InChIKey."""
    return next((about for key, about in list(LOOKED_UP.items()) if key.startswith("compound:") and about.get("inchikey") == inchikey), None)


class Crystals:
    """A database with OPTIMADE: its service, where a person can see an entry, and its own values with their units."""

    def __init__(self, service: str, page: str, own: dict[str, tuple[str, str]]) -> None:
        self.service, self.page, self.own = service, page, own


DATABASES = {
    "open_materials_database": Crystals("open_materials_database", "", {}),
    "materials_project": Crystals("materials_project", "https://next-gen.materialsproject.org/materials/{id}", {"_mp_stability": ("stability", "")}),
    "oqmd": Crystals("oqmd", "https://oqmd.org/materials/entry/{entry}", {
        "_oqmd_band_gap": ("band_gap", "eV"), "_oqmd_delta_e": ("formation_energy", "eV/atom"), "_oqmd_stability": ("energy_above_hull", "eV/atom"),
        "_oqmd_spacegroup": ("space_group", ""), "_oqmd_entry_id": ("entry", "")}),
}


def problem(text: str) -> Exception:
    from earth_explorer.tools import ToolError

    return ToolError(text)


async def ask(box: Any, service: str, method: str, path: str, notify: Callable[[dict[str, Any]], None], **options: Any) -> dict[str, Any] | None:
    """The reply of a database, or None when it knows nothing of this."""
    name, url = services.SERVICES[service].name, f"{services.service_url(service).rstrip('/')}{path}"
    for delay in (*TRIES, None):
        try:
            response = await fetch(box.client, name, method, url, timeout=TIMEOUT, **options)
        except httpx.TimeoutException as error:
            raise problem(f"{name} took too long. Try again later, or ask another database.") from error
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise problem(f"{name} is not reachable.") from error
        if response.status_code not in services.BUSY_STATUSES or delay is None:
            break
        notify({"status": f"{name} is busy. Trying again in {delay} seconds…"})
        await asyncio.sleep(delay)
    if response.status_code == 404:
        return None
    if response.status_code in services.BUSY_STATUSES:
        raise problem(f"{name} is too busy right now. Try again in a few minutes.")
    if not response.is_success:
        raise problem(f"{name} could not answer this (error {response.status_code}).")
    try:
        found = response.json()
    except (ValueError, RecursionError) as error:
        raise problem(f"{name} sent an unexpected reply.") from error
    return found if isinstance(found, dict) else {}


async def search_pubchem(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None]) -> tuple[dict[str, Any], str]:
    given = [name for name in ("name", "smiles", "inchikey", "formula", "cid") if arguments.get(name)]
    if len(given) != 1:
        raise problem("Give one of name, smiles, inchikey, formula or cid.")
    by, value = given[0], str(arguments[given[0]]).strip()
    if not value or len(value) > chemistry.MOST_SMILES:
        raise problem("This is too long, or empty.")
    asked, options = f"/compound/{by}/{quote(value, safe='')}", {}
    if by == "smiles":
        # A SMILES can have / and #, so it goes in the body.
        asked, options = "/compound/smiles", {"data": {"smiles": chemistry.molecule(value).smiles}}
    elif by == "formula":
        chemistry.parts(value)
        # The compounds of a formula have to be asked for first, and then what they are.
        known = await ask(box, "pubchem", "GET", f"/compound/fastformula/{quote(value, safe='')}/cids/JSON", notify, params={"MaxRecords": MOST_FOUND})
        cids = [str(each) for each in ((known or {}).get("IdentifierList") or {}).get("CID") or [] if isinstance(each, int) and each][:MOST_FOUND]
        asked = f"/compound/cid/{','.join(cids)}" if cids else None
    elif by == "cid" and not value.isdecimal():
        raise problem("cid must be a number.")
    reply = asked and await ask(box, "pubchem", "POST" if by == "smiles" else "GET", f"{asked}/property/{PUBCHEM_FIELDS}/JSON", notify, **options)
    rows = ((reply or {}).get("PropertyTable") or {}).get("Properties")
    # CID 0 is PubChem's answer for a molecule that it can read and doesn't have.
    rows = [row for row in rows if isinstance(row, dict) and row.get("CID")][:MOST_FOUND] if isinstance(rows, list) else []
    found = [{name: row[field] for name, field in (
        ("cid", "CID"), ("name", "Title"), ("iupac_name", "IUPACName"), ("formula", "MolecularFormula"), ("weight", "MolecularWeight"), ("smiles", "SMILES"),
        ("inchikey", "InChIKey")) if row.get(field)} | {"link": f"https://pubchem.ncbi.nlm.nih.gov/compound/{row['CID']}"} for row in rows]
    for each in found:
        remember("compound", str(each["cid"]), each)
    if not found:
        return {"found": 0, "note": "PubChem has nothing for this. It has single molecules and salts, and no alloys, glasses or trade names."}, f"Nothing in PubChem for {value[:80]}"
    return {"found": len(found), "compounds": found,
            "note": "A name can stand for several compounds, and a formula for very many. Compare the formula with the document."}, \
        f"{len(found)} {'compound' if len(found) == 1 else 'compounds'} in PubChem for {value[:80]}"


def cell(vectors: Any) -> dict[str, float] | None:
    """The lengths and angles of a unit cell, in Å and degrees."""
    try:
        a, b, c = ([float(each) for each in vector] for vector in vectors)
        sizes = [math.hypot(*each) for each in (a, b, c)]
        angles = [math.degrees(math.acos(max(-1, min(1, sum(x * y for x, y in zip(one, other)) / (math.hypot(*one) * math.hypot(*other))))))
                  for one, other in ((b, c), (a, c), (a, b))]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return dict(zip(("a", "b", "c", "alpha", "beta", "gamma"), (*(round(each, 4) for each in sizes), *(round(each, 2) for each in angles))))


def crystal(known: Crystals, entry: dict[str, Any]) -> dict[str, Any]:
    about = entry.get("attributes") if isinstance(entry.get("attributes"), dict) else {}
    own = {}
    for field, (name, unit) in known.own.items():
        value = about.get(field)
        if name == "stability" and isinstance(value, dict):
            # One for each kind of calculation.
            own["energy_above_hull (eV/atom)"] = {kind: each.get("energy_above_hull") for kind, each in value.items() if isinstance(each, dict)}
        elif value not in (None, "", {}):
            own[f"{name} ({unit})" if unit else name] = value
    link = known.page.format(id=entry.get("id"), entry=own.pop("entry", "")) if known.page else None
    group = about.get("space_group_symbol_hermann_mauguin") or about.get("space_group_it_number")
    return {
        "id": str(entry.get("id")), "formula": about.get("chemical_formula_descriptive") or about.get("chemical_formula_reduced"),
        "atoms_in_cell": about.get("nsites"), **({"space_group": group} if group else {}), "cell": cell(about.get("lattice_vectors")), **own,
        **({"link": link} if link and not link.endswith("/") else {}),
    }


async def search_crystals(box: Any, arguments: dict[str, Any], notify: Callable[[dict[str, Any]], None]) -> tuple[dict[str, Any], str]:
    on = [name for name, known in DATABASES.items() if services.is_enabled(known.service)]
    wanted = arguments.get("database") or on[0]
    if wanted not in on:
        raise problem(f"database must be one of {', '.join(on)}.")
    known, formula, elements = DATABASES[wanted], arguments.get("formula"), arguments.get("elements")
    if bool(formula) == bool(elements):
        raise problem("Give either formula, such as TiO2, or elements, such as [\"Ti\", \"O\"].")
    if formula:
        exact = chemistry.reduced(formula)
        if not exact:
            raise problem("The numbers of this formula are not whole, as in a mixed crystal or a doped one. Search with elements, or for the pure compound.")
        rule, what = f'chemical_formula_reduced="{exact}"', str(formula)
    else:
        if not isinstance(elements, list) or not 1 <= len(elements) <= 10 or not all(isinstance(each, str) and each in chemistry.KNOWN for each in elements):
            raise problem("elements must be a list of 1 to 10 symbols, such as [\"Ti\", \"O\"].")
        names = list(dict.fromkeys(elements))
        rule, what = f"elements HAS ALL {', '.join(f'\"{each}\"' for each in names)} AND nelements={len(names)}", "-".join(names)
    fields = ("chemical_formula_reduced", "chemical_formula_descriptive", "nsites", "lattice_vectors", *known.own)
    reply = await ask(box, known.service, "GET", "/structures", notify,
                      params={"filter": rule, "page_limit": MOST_FOUND, "response_fields": ",".join(fields)})
    if errors := (reply or {}).get("errors"):
        raise problem(f"{services.SERVICES[known.service].name} could not answer: {str(errors[0].get('detail') if isinstance(errors, list) and isinstance(errors[0], dict) else errors)[:200]}")
    rows = [each for each in (reply or {}).get("data") or [] if isinstance(each, dict)][:MOST_FOUND]
    total = ((reply or {}).get("meta") or {}).get("data_returned")
    crystals = [crystal(known, each) for each in rows]
    for each in crystals:
        remember("crystal", each["id"], each)
    title = services.SERVICES[known.service].name
    others = [name for name in on if name != wanted]
    return {
        "database": title, "found": total if isinstance(total, int) else len(rows), "crystals": crystals,
        "note": told("One compound can have many crystal structures (polymorphs). The values are calculated, and not measured: keep them apart from those of a document.",
                     When("search_crystals", f"Other databases: {', '.join(others)}.") if others else ""),
    }, f"{total if isinstance(total, int) else len(rows):,} crystals of {what[:80]} in {title}"
