"""Checks what a model says about molecules and formulas, with RDKit: whether a SMILES is a molecule, what it is made of,
and how it looks, so that a model can compare it with the picture that it was read from."""

import math
import re
from dataclasses import dataclass
from functools import reduce
from typing import Any

from earth_explorer.settings import AppError

MOST_SMILES = 2_000
MOST_ATOMS = 999
ELEMENTS = (
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn "
    "Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf "
    "Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og").split()
KNOWN = frozenset(ELEMENTS)
SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
# A part of a formula: an element or an opening or closing bracket, each with how often it is there.
PART = re.compile(r"([A-Z][a-z]?)(\d+(?:\.\d+)?)?|([(\[{])|([)\]}])(\d+(?:\.\d+)?)?")


class NoMolecule(AppError):
    """A SMILES or a formula that is not one."""


@dataclass(frozen=True)
class Molecule:
    smiles: str
    formula: str
    # In g/mol. None when a part of it is open.
    weight: float | None
    inchikey: str | None
    atoms: int
    rings: int
    # The places where something else can be: R1 or *.
    open: tuple[str, ...]
    stereo: int
    unclear_stereo: int
    # RDKit's own molecule, to draw it.
    drawn: Any

    def about(self) -> dict[str, Any]:
        return {
            "smiles": self.smiles, "formula": self.formula, **({"weight": round(self.weight, 2)} if self.weight else {}),
            **({"inchikey": self.inchikey} if self.inchikey else {}), "atoms_without_hydrogen": self.atoms, "rings": self.rings,
            **({"open_places": list(self.open)} if self.open else {}),
            **({"stereo_centers": self.stereo} if self.stereo else {}), **({"stereo_centers_not_given": self.unclear_stereo} if self.unclear_stereo else {}),
        }


def unclosed(text: str) -> str:
    """What is wrong with a SMILES that can't be read, as far as its brackets and rings say."""
    text = text.split(" ")[0]
    outside = re.sub(r"\[[^\[\]]*\]", "", text)
    rings: dict[str, int] = {}
    for two, one in re.findall(r"%\(?(\d+)\)?|(\d)", outside):
        rings[two or one] = rings.get(two or one, 0) + 1
    found = []
    if "[" in outside or "]" in outside:
        found.append("A [ or ] has no partner.")
    if outside.count("(") != outside.count(")"):
        found.append(f"It has {outside.count('(')} ( and {outside.count(')')} ).")
    if odd := [ring for ring, times in rings.items() if times % 2]:
        found.append(f"Ring {', '.join(odd)} is opened and not closed.")
    return " ".join(found) or "An atom or a bond in it is not known."


def opened(smiles: str, on: str | None = None, instead_of: str | None = None) -> str:
    """A molecule with an open place (*), as the backbone of a Markush structure: on the only atom of an element, such as
    the Co of cobalamin, or where a group is now, such as C#N."""
    from rdkit import Chem, rdBase

    with rdBase.BlockLogs():
        found = molecule(smiles).drawn
        if on:
            atoms = [atom for atom in found.GetAtoms() if atom.GetSymbol() == on]
            if len(atoms) != 1:
                raise NoMolecule(f"This molecule has {len(atoms)} atoms of {on[:10]}, so an open place on it is not clear.")
            changed = Chem.RWMol(found)
            changed.AddBond(atoms[0].GetIdx(), changed.AddAtom(Chem.Atom(0)), Chem.BondType.SINGLE)
        else:
            group = Chem.MolFromSmarts(instead_of or "")
            places = found.GetSubstructMatches(group) if group is not None and group.GetNumAtoms() else ()
            if len(places) != 1:
                raise NoMolecule(f"The group {str(instead_of)[:40]} is {len(places)} times in this molecule. Give one that is there once.")
            inside = set(places[0])
            bonds = [(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx(), bond.GetBondType()) for bond in found.GetBonds()
                     if (bond.GetBeginAtomIdx() in inside) != (bond.GetEndAtomIdx() in inside)]
            changed = Chem.RWMol(found)
            for one, other, kind in bonds:
                place = changed.AddAtom(Chem.Atom(0))
                changed.AddBond(other if one in inside else one, place, kind)
            for index in sorted(inside, reverse=True):
                changed.RemoveAtom(index)
        return molecule(Chem.MolToSmiles(changed)).smiles


def molecule(said: Any) -> Molecule:
    """A SMILES, checked. An open place is * or [*:1], and R groups can have names as in CXSMILES: *c1ccccc1 |$R1;;;;;;$|."""
    from rdkit import Chem, rdBase
    from rdkit.Chem import Descriptors, rdMolDescriptors

    text = said.strip() if isinstance(said, str) else ""
    if not text or len(text) > MOST_SMILES or "\n" in text:
        raise NoMolecule(f"Give a SMILES of 1 to {MOST_SMILES:,} characters.")
    with rdBase.BlockLogs():
        found = Chem.MolFromSmiles(text, sanitize=False)
        if found is None:
            raise NoMolecule(f"This is not valid SMILES. {unclosed(text)}")
        if problems := [each.Message() for each in Chem.DetectChemistryProblems(found)]:
            raise NoMolecule(f"This SMILES is no possible molecule: {'; '.join(problems)[:300]}. For a metal, write bonds from a donor as ->, such as N->[Co+].")
        Chem.SanitizeMol(found)
        Chem.AssignStereochemistry(found, cleanIt=True, force=True)
        if not 1 <= found.GetNumAtoms() <= MOST_ATOMS:
            raise NoMolecule(f"This SMILES has no atoms, or more than {MOST_ATOMS}.")
        names = []
        for atom in found.GetAtoms():
            if not atom.GetAtomicNum():
                label = atom.GetProp("atomLabel") if atom.HasProp("atomLabel") else f"R{atom.GetAtomMapNum() or atom.GetIsotope() or ''}"
                names.append(label)
        centers = Chem.FindMolChiralCenters(found, includeUnassigned=True, useLegacyImplementation=False)
        key = "" if names else Chem.MolToInchiKey(found)
        return Molecule(
            Chem.MolToSmiles(found), rdMolDescriptors.CalcMolFormula(found).replace("*", "R"), None if names else Descriptors.MolWt(found), key or None,
            sum(atom.GetAtomicNum() > 1 for atom in found.GetAtoms()), found.GetRingInfo().NumRings(), tuple(names),
            sum(mark != "?" for _, mark in centers), sum(mark == "?" for _, mark in centers), found)


# Other ways to write the names of elements than RDKit has them.
ALSO_CALLED = {"Al": "aluminum", "Cs": "cesium", "S": "sulphur"}


def element_names(symbol: str) -> list[str]:
    from rdkit import Chem

    name = Chem.GetPeriodicTable().GetElementName(ELEMENTS.index(symbol) + 1).lower()
    return [name, *([ALSO_CALLED[symbol]] if symbol in ALSO_CALLED else [])]


def element(name: str) -> str | None:
    """The symbol of an element, from its symbol or its name."""
    return name if name in KNOWN else next((symbol for symbol in ELEMENTS if name.lower() in element_names(symbol)), None)


def drawing(found: Molecule, width: int, height: int) -> Any:
    """The molecule as an image, in black on white."""
    from io import BytesIO

    from PIL import Image
    from rdkit.Chem.Draw import rdMolDraw2D

    canvas = rdMolDraw2D.MolDraw2DCairo(width, height)
    canvas.drawOptions().useBWAtomPalette()
    rdMolDraw2D.PrepareAndDrawMolecule(canvas, found.drawn)
    canvas.FinishDrawing()
    return Image.open(BytesIO(canvas.GetDrawingText())).convert("RGB")


def parts(formula: Any) -> dict[str, float]:
    """How often each element is in a formula, such as TiO2, Ca(OH)2, CuSO4·5H2O or Al0.3Ga0.7As."""
    text = re.sub(r"\s+", "", formula.translate(SUBSCRIPTS)) if isinstance(formula, str) else ""
    total: dict[str, float] = {}
    if not text or len(text) > 300:
        raise NoMolecule("Give a formula, such as TiO2.")
    for piece in re.split(r"[·•⋅*]", text):
        times = re.match(r"\d+(?:\.\d+)?", piece)
        rest = piece[times.end():] if times else piece
        stack: list[dict[str, float]] = [{}]
        at = 0
        while at < len(rest):
            match = PART.match(rest, at)
            if not match or match[1] and match[1] not in KNOWN:
                raise NoMolecule(f"“{text[:60]}” is not a formula with numbers that can be counted, at “{rest[at:at + 10]}”.")
            at = match.end()
            if match[1]:
                stack[-1][match[1]] = stack[-1].get(match[1], 0) + float(match[2] or 1)
            elif match[3]:
                stack.append({})
            elif len(stack) > 1:
                inner = stack.pop()
                for name, count in inner.items():
                    stack[-1][name] = stack[-1].get(name, 0) + count * float(match[5] or 1)
            else:
                raise NoMolecule(f"“{text[:60]}” closes a bracket that it didn't open.")
        if len(stack) > 1 or not stack[0]:
            raise NoMolecule(f"“{text[:60]}” is not a whole formula.")
        for name, count in stack[0].items():
            total[name] = total.get(name, 0) + count * float(times[0] if times else 1)
    return total


def reduced(formula: str) -> str | None:
    """A formula as the crystal databases have it: its elements by the alphabet, with the smallest whole numbers, such as
    O2Ti. None when its numbers are not whole, as in a mixed crystal."""
    found = parts(formula)
    if any(count != int(count) or count < 1 for count in found.values()):
        return None
    least = reduce(math.gcd, (int(count) for count in found.values()))
    return "".join(f"{name}{'' if count == least else int(count) // least}" for name, count in sorted(found.items()))
