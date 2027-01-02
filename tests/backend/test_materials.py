"""The materials of a document: molecules, formulas, the catalogue in the annotations of the DCLX file, and the databases.
The documents are made here, and the databases and the model are made up."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import httpx
from earth_explorer import archive_editor, chemistry, document_edits, material_databases, material_tools, materials, services
from earth_explorer.archive_editor import NotEdited
from earth_explorer.assets import reference
from earth_explorer.chemistry import NoMolecule
from earth_explorer.doclang_io import read_dclx
from earth_explorer.main import document_materials
from earth_explorer.materials import Catalogue
from earth_explorer.tools import Question, ToolError
import test_turns
from test_turns import reply

ASPIRIN = "CC(=O)Oc1ccccc1C(=O)O"
TEXTS = (
    "Rutile TiO2 has a band gap of 3.0 eV at 300 K, and titanium dioxide melts at 1,843 °C.",
    "We compare TiO 2 with ZnO. CO is not Co, and stainless steel is not mild steel.",
    "The alloy Ti-6Al-4V has 6 wt% Al, 4 wt% V and the rest is Ti. Its yield strength is 880–950 MPa.",
    "PANI was made by mixing 2.0 g aniline with 5.7 g ammonium persulfate in 1 M HCl. The mixture was stirred at 0 °C for 6 h, and then filtered.",
)


def saved(path):
    from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData
    from docling_core.types.doc.document import ImageRef

    document = DoclingDocument(name="paper")
    document.add_title("Oxides")
    for text in TEXTS:
        document.add_text(label=DocItemLabel.TEXT, text=text)
    caption = document.add_text(label=DocItemLabel.CAPTION, text="Figure 1. Aspirin.")
    document.add_picture(image=ImageRef.from_pil(chemistry.drawing(chemistry.molecule(ASPIRIN), 400, 300), dpi=72), caption=caption)
    cells = [["Oxide", "Band gap (eV)", "Thickness (nm)"], ["ZnO", "3.37", "85"], ["SnO2", "3.6", "85"]]
    document.add_table(data=TableData(num_rows=3, num_cols=3, table_cells=[
        TableCell(text=text, start_row_offset_idx=row, end_row_offset_idx=row + 1, start_col_offset_idx=column, end_col_offset_idx=column + 1, column_header=not row)
        for row, line in enumerate(cells) for column, text in enumerate(line)]))
    document.save_as_doclang_archive(path)
    return {"title": "Oxides", "texts": 6, "tables": 1, "original_sha256": uuid4().hex * 2, "original_bytes": 9, "converter": "docling", "pipeline": "standard"}


class ChemistryTest(unittest.TestCase):
    def test_a_molecule(self):
        found = chemistry.molecule(ASPIRIN)
        self.assertEqual((found.formula, found.inchikey, found.rings, found.open), ("C9H8O4", "BSYNRYMUTXBXSQ-UHFFFAOYSA-N", 1, ()))
        self.assertEqual(chemistry.molecule("OC(=O)c1ccccc1OC(C)=O").smiles, found.smiles)
        self.assertEqual(chemistry.drawing(found, 200, 150).size, (200, 150))
        self.assertEqual(chemistry.molecule("CC(N)C(=O)O").unclear_stereo, 1)

    def test_an_open_place(self):
        found = chemistry.molecule("*c1ccccc1 |$R1;;;;;;$|")
        self.assertEqual((found.open, found.inchikey, found.weight, found.formula), (("R1",), None, None, "C6H5R"))
        self.assertEqual(chemistry.molecule("[*:2]C").open, ("R2",))
        # A metal in a ring, as in vitamin B12: what gives its electrons has an arrow.
        self.assertEqual(chemistry.molecule("*[Co]<-[NH3]").open, ("R",))

    def test_a_place_is_made_open(self):
        self.assertEqual(chemistry.opened("N#CCCc1ccccc1", instead_of="C#N"), chemistry.molecule("*CCc1ccccc1").smiles)
        self.assertEqual(chemistry.opened("C[Hg]", on="Hg"), chemistry.molecule("C[Hg]*").smiles)
        for wrong in ({"on": "C"}, {"on": "Co"}, {"instead_of": "Br"}, {"instead_of": "("}, {"instead_of": ""}):
            with self.subTest(wrong=wrong), self.assertRaises(NoMolecule):
                chemistry.opened("CC", **wrong)

    def test_what_is_wrong_is_said(self):
        for smiles, said in (("C1CC(C", "1 ( and 0 )"), ("C1CC", "Ring 1"), ("C[NH", "no partner"), ("CQ", "not known")):
            with self.assertRaises(NoMolecule) as error:
                chemistry.molecule(smiles)
            self.assertIn(said, str(error.exception))

    def test_no_molecule(self):
        for wrong in (None, "", "C1CC(", "C(C)(C)(C)(C)C", "hello", "C" * 2_001, "C\nC"):
            with self.subTest(wrong=wrong), self.assertRaises(NoMolecule):
                chemistry.molecule(wrong)

    def test_formulas(self):
        self.assertEqual(chemistry.parts("CuSO4·5H2O"), {"Cu": 1, "S": 1, "O": 9, "H": 10})
        self.assertEqual(chemistry.parts("Al0.3Ga0.7As"), {"Al": 0.3, "Ga": 0.7, "As": 1})
        for formula, known in (("TiO2", "O2Ti"), ("TiO₂", "O2Ti"), ("Ca(OH)2", "CaH2O2"), ("Ti2O4", "O2Ti"), ("Al0.3Ga0.7As", None)):
            self.assertEqual(chemistry.reduced(formula), known)
        for wrong in ("", "Xx2", "Ca(OH", "OH)2", "TiO2-x", None):
            with self.subTest(wrong=wrong), self.assertRaises(NoMolecule):
                chemistry.parts(wrong)

    def test_numbers_in_a_text(self):
        for text, value in (("3.0–3.2 eV", 3.2), ("3.0-3.2 eV", 3.2), ("1,843 °C", 1843), ("10 000 h", 10000), ("−5.3", -5.3), ("1.5 × 10−3 S/cm", 0.0015), ("2e5", 2e5), ("3.0 – 3.2", 3.2), ("of 10−3 S", 0.001)):
            self.assertTrue(materials.says(text, value), text)
        for text, value in (("3.0 eV", 3.1), ("TiO2", 2), ("about 30", 3), ("−5.3 eV", 5.3), ("3.0 – 3.2", -3.2)):
            self.assertFalse(materials.says(text, value), text)


class MaterialsTest(unittest.TestCase):
    answer, ask = test_turns.TurnsTest.answer, test_turns.TurnsTest.ask

    def setUp(self):
        test_turns.TurnsTest.setUp(self)
        patch = mock.patch.dict(material_databases.LOOKED_UP, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        material_databases.remember("compound", "2244", {"name": "Aspirin", "formula": "C9H8O4", "smiles": ASPIRIN, "inchikey": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N"})
        material_databases.remember("crystal", "mp-2657", {"id": "mp-2657"})
        self.events = []
        origin = {"type": "web", "key": "web:https://x.org/oxides", "url": "https://x.org/oxides"}
        self.asset, version = self.assets.add_document(origin, "CC-BY", saved)
        self.document = reference(self.asset, version)
        index = self.box.library.index(self.path(1))
        self.at = {element.text.strip()[:6]: element.handle for element in index.elements if element.text}
        self.table = next(element.handle for element in index.elements if element.kind == "table")

    def path(self, number):
        return self.assets.document_path(*self.assets.resolve(f"{self.asset['id'][:8]}_v{number}", "unstructured"))

    def save(self, question=None, call_id=None, **arguments):
        found, self.summary = asyncio.run(material_tools.save_materials(self.box, {"document": self.document, **arguments}, self.events.append, question, call_id))
        return found

    def compare(self, **arguments):
        return asyncio.run(material_tools.check_molecule(self.box, {"document": self.document, "picture": 1, **arguments}, self.events.append, None, None))[0]

    def latest(self):
        return f"{self.asset['id'][:8]}_v{self.assets.read(self.asset['id'])['versions'][-1]['number']}"

    def read(self, document=None, **arguments):
        return asyncio.run(material_tools.read_materials(self.box, {"document": document or self.latest(), **arguments}, self.events.append))[0]

    def oxides(self):
        return self.save(
            materials=[
                {"name": "TiO2", "kind": "compound", "class": "inorganic", "synonyms": ["titanium dioxide"], "identifiers": {"formula": "TiO2", "crystal_id": "mp-2657"},
                 "mentions": [{"place": self.at["Rutile"], "text": "TiO2"}]},
                {"name": "ZnO", "kind": "compound"}],
            values=[
                {"material": "TiO2", "property": "band gap", "value": 3.0, "unit": "eV", "conditions": ["300 K"], "place": self.at["Rutile"], "text": "band gap of 3.0 eV"},
                {"material": "Titanium dioxide", "property": "melting point", "value": 1843, "unit": "°C", "place": self.at["Rutile"], "text": "1,843 °C"},
                {"material": "ZnO", "property": "band gap", "value": 3.37, "unit": "eV", "place": f"{self.table}:r2c2", "text": "3.37"}])

    def test_materials_with_their_mentions_and_values(self):
        found = self.oxides()
        self.assertNotIn("refused", found)
        self.assertEqual(found["document_id"], f"{self.asset['id'][:8]}_v2")
        listed = {each["name"]: each for each in self.read()["materials"]}
        titania = listed["TiO2"]
        self.assertEqual((titania["kind"], titania["class"], titania["identifiers"]["synonym"], titania["identifiers"]["crystal_id"]), ("compound", "inorganic", ["titanium dioxide"], ["mp-2657"]))
        # TiO2, TiO 2 and titanium dioxide.
        self.assertEqual(titania["mentions"], 3)
        self.assertEqual([(each["property"], each["value"], each.get("conditions")) for each in titania["values"]], [("band gap", "3 eV", "300 K"), ("melting point", "1843 °C", None)])
        # One in the text and one in the table.
        self.assertEqual((listed["ZnO"]["mentions"], listed["ZnO"]["values"][0]["place"]), (2, f"{self.table}:r2c2"))
        self.assertIn({"library": {"changed": 1}}, self.events)
        # It is read with DocLang itself, too: each instance is at its text, and each relation links two entities.
        dclx = read_dclx(self.path(2))
        index, entities = dclx.document_index(), {row["ehash"]: row for row in dclx.entities()}
        for row in dclx.instances():
            reading = next(each for each in index.iter_elements() if each.xpath == row["xpath"] and each.text)
            self.assertEqual(reading.text[row["char_i"]:row["char_j"]], row["original"])
            self.assertIn(row["ehash"], entities)
        self.assertTrue(all({row["hash_i"], row["hash_j"]} <= set(entities) for row in dclx.relations()))
        self.assertEqual(entities[materials.entity_hash("material", "TiO2")]["count"], 3)

    def test_the_document_itself_stays_as_it_is(self):
        self.oxides()
        old, new = read_dclx(self.path(1)), read_dclx(self.path(2))
        self.assertEqual(old.xml_bytes(), new.xml_bytes())
        self.assertFalse(archive_editor.problems(self.path(2)))
        self.assertFalse(old.instances())
        with self.assets.catalogue.reading() as db:
            row = db.execute("SELECT kind, item_number, before, after FROM document_edit_changes").fetchone()
        self.assertEqual((row["kind"], row["item_number"], row["before"], json.loads(row["after"])["materials"]), ("annotations", 1, None, 2))

    def test_what_is_not_in_the_document_is_refused(self):
        found = self.save(
            materials=[{"name": "TiO2", "kind": "compound"}, {"name": "Graphene", "kind": "compound"}, {"name": "ZnO", "kind": "stone"}],
            values=[
                {"material": "TiO2", "property": "band gap", "value": 3.2, "unit": "eV", "place": self.at["Rutile"], "text": "band gap of 3.0 eV"},
                {"material": "TiO2", "property": "band gap", "value": 3.0, "unit": "eV", "place": self.at["Rutile"], "text": "gap is 3.0 eV"},
                {"material": "TiO2", "property": "band gap", "value": 3.0, "unit": "eV", "place": "e999", "text": "3.0 eV"},
                {"material": "GaN", "property": "band gap", "value": 3.0, "unit": "eV", "place": self.at["Rutile"], "text": "3.0 eV"},
                {"material": "ZnO", "property": "band gap", "value": 3.3, "unit": "eV", "place": self.table, "text": "3.3"}])
        self.assertEqual(found["refused_count"], 7)
        self.assertNotIn("values", found["new"])
        # It says where the words are.
        found = self.save(values=[{"material": "TiO2", "property": "band gap", "value": 3.0, "unit": "eV", "place": self.at["The al"], "text": "band gap of 3.0 eV"}])
        self.assertIn(f"is not at {self.at['The al']}. It is at {self.at['Rutile']}.", found["refused"][0])

    def test_a_step_that_is_corrected_later(self):
        place = self.at["PANI w"]
        made = {"name": "Synthesis of PANI", "place": place, "text": "PANI was made"}
        steps = [{"step": "Stir", "place": place, "text": "stirring"}, {"step": "Filter", "place": place, "text": "filtered"}]
        self.assertEqual(self.save(formulations=[{**made, "steps": steps}])["refused_count"], 1)
        steps[0]["text"] = "stirred at 0 °C"
        self.save(formulations=[{**made, "steps": steps}])
        self.assertEqual([each["step"] for each in self.read()["formulations"][0]["steps"]], ["1. Stir", "2. Filter"])

    def test_a_model_that_is_less_exact(self):
        # The heading above, the table instead of its cell, values in the material, and something that is not known.
        found = self.save(materials=[{"name": "ZnO", "kind": "compound", "color": "white", "values": [
            {"property": "band gap", "value": 3.37, "unit": "eV", "place": self.table, "text": "3.37"}, {"property": "thickness", "value": 85, "unit": "nm", "place": self.table, "text": "85"},
            {"property": "index", "value": 2, "place": self.table, "text": "2"}]},
            {"name": "TiO2", "kind": "compound", "values": [{"property": "band gap", "value": 3.0, "unit": "eV", "place": self.at["Oxides"], "text": "3.0 eV"}]}])
        self.assertEqual(found["new"]["values"], 3)
        self.assertIn("color", found["notes"][0])
        listed = {each["name"]: each["values"] for each in self.read()["materials"]}
        # 85 is in two rows, and the one of ZnO counts.
        self.assertEqual([each["place"] for each in listed["ZnO"]], [f"{self.table}:r2c2", f"{self.table}:r2c3"])
        # 2 is in no cell of its own.
        self.assertIn("index", found["refused"][0])
        found = self.save(values=[{"material": "SnO2", "property": "thickness", "value": 85, "unit": "nm", "place": self.table, "text": "85"},
                                  {"material": "TiO2", "property": "thickness", "value": 85, "unit": "nm", "place": self.table, "text": "85"}])
        self.assertEqual((found["new"]["values"], found["refused_count"]), (1, 1))
        self.assertIn("in 2 cells", found["refused"][0])

    def test_the_same_again_changes_nothing_and_more_is_added(self):
        self.oxides()
        self.assertEqual(self.oxides()["saved"], "Nothing changed.")
        self.save(materials=[{"name": "SnO2", "kind": "compound"}])
        self.assertEqual(len(self.assets.read(self.asset["id"])["versions"]), 3)
        self.assertEqual([each["name"] for each in self.read()["materials"]], ["TiO2", "ZnO", "SnO2"])
        self.assertEqual(len(self.read(name="dioxide")["materials"]), 1)

    def test_one_call_is_saved_once(self):
        question = Question("m", None, str(uuid4()))
        for _ in range(2):
            found = self.save(question, "call_1", materials=[{"name": "ZnO", "kind": "compound"}])
            self.assertEqual(found["document_id"], f"{self.asset['id'][:8]}_v2")
        self.assertEqual(len(self.assets.read(self.asset["id"])["versions"]), 2)

    def test_a_version_that_was_converted_again(self):
        # Its places are others, so what was read in the version before doesn't count.
        self.assets.add_document({"type": "web", "key": "web:https://x.org/oxides", "url": "https://x.org/oxides"}, "CC-BY", saved)
        with self.assertRaisesRegex(ToolError, "converted again"):
            self.oxides()

    def test_names_that_look_alike(self):
        self.save(materials=[{"name": name, "kind": "alloy" if "steel" in name else "compound", "mentions": [{"place": self.at["We com"], "text": name}]}
                             for name in ("CO", "Co", "stainless steel", "steel")])
        listed = {each["name"]: each["mentions"] for each in self.read()["materials"]}
        # Steel is not in stainless steel, but it is in mild steel, which nobody gave.
        self.assertEqual(listed, {"CO": 1, "Co": 1, "stainless steel": 1, "steel": 1})

    def test_an_alloy(self):
        place = self.at["The al"]
        found = self.save(materials=[{
            "name": "Ti-6Al-4V", "kind": "alloy", "composition_from": {"place": place, "text": "6 wt% Al, 4 wt% V and the rest is Ti"},
            "components": [{"material": "Al", "value": 6, "unit": "wt%"}, {"material": "V", "value": 4, "unit": "wt%"}, {"material": "Ti", "balance": True}, {"material": "Fe", "value": 0.3, "unit": "wt%"}]}],
            values=[{"material": "Ti-6Al-4V", "property": "yield strength", "value": 880, "to": 950, "unit": "MPa", "place": place, "text": "880–950 MPa"}])
        self.assertEqual(len(found["refused"]), 1)
        self.assertIn("Fe", found["refused"][0])
        alloy = self.read(name="6Al")["materials"][0]
        self.assertEqual([(each["material"], each["amount"]) for each in alloy["components"]], [("Al", "6 wt%"), ("V", "4 wt%"), ("Ti", "balance")])
        self.assertEqual(self.read(name="aluminium")["materials"][0]["name"], "Al")
        self.assertEqual(alloy["values"][0]["value"], "880–950 MPa")

    def test_a_formulation(self):
        place = self.at["PANI w"]
        self.save(
            materials=[{"name": "PANI", "kind": "polymer", "class": "organic"}, {"name": "aniline", "kind": "compound"}, {"name": "ammonium persulfate", "kind": "compound"},
                       {"name": "HCl", "kind": "solution"}],
            formulations=[{
                "name": "Synthesis of PANI", "place": place, "text": "PANI was made by mixing", "produces": "PANI",
                "ingredients": [{"material": "aniline", "value": 2.0, "unit": "g", "role": "monomer", "place": place, "text": "2.0 g aniline"},
                                {"material": "ammonium persulfate", "value": 5.7, "unit": "g", "role": "oxidant", "place": place, "text": "5.7 g"},
                                {"material": "HCl", "value": 1, "unit": "M", "role": "solvent", "place": place, "text": "1 M HCl"}],
                "steps": [{"step": "Stir", "conditions": ["0 °C", "6 h"], "place": place, "text": "stirred at 0 °C for 6 h"}, {"step": "Filter", "place": place, "text": "filtered"}]}])
        made = self.read()["formulations"][0]
        self.assertEqual((made["produces"], [each["amount"] for each in made["ingredients"]], [each["step"] for each in made["steps"]]),
                         (["PANI"], ["2 g", "5.7 g", "1 M"], ["1. Stir", "2. Filter"]))
        self.assertEqual(made["steps"][0]["conditions"], "0 °C, 6 h")
        # A part of something can't go before it.
        self.assertIn("a part of something else", self.save(remove=["aniline"])["refused"][0])
        self.save(remove=["Synthesis of PANI", "aniline"])
        found = self.read()
        self.assertEqual((found["formulations"], [each["name"] for each in found["materials"]]), ([], ["PANI", "ammonium persulfate", "HCl"]))
        catalogue = Catalogue(read_dclx(self.path(3)))
        self.assertFalse({row["type"] for row in catalogue.entities.values()} & {"step", "amount", "condition", "formulation"})

    def test_a_drawn_molecule(self):
        found, _ = asyncio.run(material_tools.check_molecule(self.box, {"document": self.document, "picture": 1, "smiles": ASPIRIN}, self.events.append, None, None))
        self.assertTrue(found["image"].startswith("data:image/"))
        self.assertEqual(found["formula"], "C9H8O4")
        with self.assertRaises(ToolError):
            asyncio.run(material_tools.check_molecule(self.box, {"document": self.document, "picture": 1, "smiles": "C"}, self.events.append, Question("m", None, "x", sees=False), None))
        markush = "*c1ccccc1C(=O)O"
        refused = self.save(materials=[{"name": "Salicylates", "kind": "compound", "structures": [{"picture": 1, "smiles": markush}]}])["refused"]
        self.assertIn("was not compared with picture 1", refused[0])
        self.compare(smiles=markush)
        self.save(materials=[{"name": "Aspirin", "kind": "compound", "class": "organic", "identifiers": {"pubchem_cid": 2244}, "structures": [{"picture": 1, "smiles": "OC(=O)c1ccccc1OC(C)=O"}]},
                             {"name": "Salicylates", "kind": "compound", "structures": [{"picture": 1, "smiles": markush}]}, {"name": "Bad", "kind": "compound", "structures": [{"picture": 9, "smiles": "C"}]}])
        listed = {each["name"]: each for each in self.read()["materials"]}
        aspirin = listed["Aspirin"]
        self.assertEqual((aspirin["identifiers"]["smiles"], aspirin["identifiers"]["inchikey"], aspirin["identifiers"]["pubchem_cid"], aspirin["pictures"], aspirin["mentions"]),
                         ([ASPIRIN], ["BSYNRYMUTXBXSQ-UHFFFAOYSA-N"], ["2244"], [1], 1))
        self.assertEqual((set(listed), listed["Salicylates"]["pictures"], listed["Salicylates"]["kind"]), ({"Aspirin", "Salicylates"}, [1], "markush"))
        rows = read_dclx(self.path(2)).properties()
        self.assertEqual([(row["type"], row["label"]) for row in rows], [("smiles", ASPIRIN), ("smiles", chemistry.molecule(markush).smiles)])
        self.save(remove=["Aspirin"])
        self.assertEqual(len(read_dclx(self.path(3)).properties()), 1)

    def test_a_molecule_by_its_cid(self):
        found, _ = asyncio.run(material_tools.check_molecule(self.box, {"document": self.document, "picture": 1, "pubchem_cid": 2244, "open_place": {"instead_of": "C(=O)[OH]"}}, self.events.append, None, None))
        self.assertEqual(found["open_places"], ["R"])
        with self.assertRaisesRegex(ToolError, "not looked up"):
            asyncio.run(material_tools.check_molecule(self.box, {"pubchem_cid": "5"}, self.events.append, None, None))
        self.save(materials=[{"name": "Aspirin", "kind": "markush", "structures": [{"picture": 1, "pubchem_cid": "2244", "open_place": {"instead_of": "C(=O)[OH]"}}]},
                             {"name": "aniline", "kind": "compound", "identifiers": {"pubchem_cid": "2244"}}])
        listed = {each["name"]: each["identifiers"] for each in self.read()["materials"]}
        self.assertEqual((listed["Aspirin"], listed["aniline"]["smiles"]), ({"smiles": [found["smiles"]]}, [ASPIRIN]))

    def test_identifiers_from_memory(self):
        self.compare(smiles="c1ccccc1")
        found = self.save(materials=[
            {"name": "PANI", "kind": "polymer", "identifiers": {"formula": "C6H7N", "smiles": "Nc1ccccc1", "pubchem_cid": "6115", "crystal_id": "mp-1", "cas": "25233-30-1", "grade": "A"}},
            {"name": "ZnO", "kind": "compound", "identifiers": {"formula": "ZnO", "pubchem_cid": "2244", "smiles": ASPIRIN}},
            {"name": "Benzene", "kind": "compound", "identifiers": {"pubchem_cid": "2244"}, "structures": [{"picture": 1, "smiles": "c1ccccc1"}]}])
        listed = {each["name"]: each.get("identifiers", {}) for each in self.read()["materials"]}
        self.assertEqual((listed["PANI"], found["refused_count"]), ({}, 7))
        # What was looked up holds, also when the model takes the wrong one for a name.
        self.assertEqual((listed["ZnO"]["formula"], listed["ZnO"]["pubchem_cid"]), (["ZnO"], ["2244"]))
        self.assertNotIn("pubchem_cid", listed["Benzene"])
        self.assertIn("another molecule than the one in the picture", found["refused"][-1])

    def test_annotations_of_others_stay(self):
        others = {
            "instances": [{"type": "person", "subtype": "", "xpath": "/doclang[1]/text[1]", "conf": 0.5, "ehash": 7, "ihash": 8, "char_i": 0, "char_j": 6, "name": "Rutile", "original": "Rutile"}],
            "entities": [{"type": "person", "subtype": "", "name": "Rutile", "ehash": 7, "count": 1}], "relations": [{"name": "knows", "conf": 1.0, "hash_i": 7, "hash_j": 7}],
            "properties": [{"type": "language", "xpath": "/doclang[1]", "label": "en", "confidence": 1.0}]}
        number = document_edits.annotate(self.assets, self.box.library, self.asset["id"], lambda path, index: (others, None, "{}"), "test", str(uuid4()))
        self.assertEqual(number, 2)
        self.assertEqual(self.read()["materials"], [])
        self.save(materials=[{"name": "ZnO", "kind": "compound"}])
        self.save(remove=["ZnO"])
        last = read_dclx(self.path(4))
        self.assertEqual({name: list(getattr(last, name)()) for name in others}, others)

    def test_annotations_that_are_not_valid(self):
        target = self.config / "target.dclx"
        rows = {"instances": [], "entities": [], "relations": [], "properties": []}
        wrong = {"type": "x", "subtype": "", "xpath": "/doclang[1]/text[1]", "conf": 1.0, "ehash": 1, "ihash": 2, "char_i": 5, "char_j": 2, "name": "x", "original": "x"}
        with self.assertRaises(NotEdited):
            archive_editor.annotate(self.path(1), target, {**rows, "instances": [wrong]})

    def test_a_table_of_the_catalogue(self):
        self.oxides()
        found = self.read(save_as="Oxides")
        self.assertEqual(found["table"]["rows"], 3)
        self.assertEqual(material_tools.split("≥ 3–5 wt%"), (3.0, 5.0, "wt%"))
        self.assertEqual(material_tools.split("-5.3 eV"), (-5.3, None, "eV"))
        self.assertEqual(material_tools.split("n-type"), (None, None, None))

    def test_the_library_shows_them(self):
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(assets=self.assets, toolbox=self.box)))
        self.assertEqual(asyncio.run(document_materials(request, {"reference": self.document}))["result"], {"materials": [], "formulations": []})
        self.oxides()
        found = asyncio.run(document_materials(request, {"reference": f"{self.asset['id'][:8]}_v2"}))["result"]
        self.assertEqual([each["name"] for each in found["materials"]], ["TiO2", "ZnO"])

    def test_the_agent_saves_them_in_a_chat(self):
        call = {"document": self.document, "materials": [{"name": "ZnO", "kind": "compound"}]}
        self.ask(reply("", ("save_materials", call)), reply("Saved ZnO."), agent="materials-expert")
        self.assertEqual([each["name"] for each in self.read()["materials"]], ["ZnO"])
        offered = {each["function"]["name"] for each in self.requests[0]["tools"]}
        self.assertLessEqual({"check_molecule", "save_materials", "read_materials", "search_pubchem", "search_crystals", "read_document"}, offered)
        self.ask(reply("Hello."), agent="general")
        offered = {each["function"]["name"] for each in self.requests[-1]["tools"]}
        self.assertFalse({"check_molecule", "save_materials"} & offered)
        self.assertIn("read_materials", offered)


class DatabasesTest(unittest.TestCase):
    setUp = test_turns.TurnsTest.setUp

    def look(self, tool, answer, **arguments):
        self.sent = []

        async def respond(request):
            self.sent.append(request)
            return answer(request) if callable(answer) else answer

        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as self.box.client:
                with mock.patch.object(material_databases, "TRIES", (0,)):
                    return await getattr(material_databases, tool)(self.box, arguments, lambda event: None)
        return asyncio.run(go())[0]

    def test_pubchem(self):
        known = httpx.Response(200, json={"PropertyTable": {"Properties": [{"CID": 2244, "Title": "Aspirin", "SMILES": ASPIRIN, "MolecularFormula": "C9H8O4"}]}})
        found = self.look("search_pubchem", known, name="aspirin/acid")
        self.assertEqual((found["compounds"][0]["cid"], found["compounds"][0]["link"]), (2244, "https://pubchem.ncbi.nlm.nih.gov/compound/2244"))
        self.assertIn("/name/aspirin%2Facid/property/", str(self.sent[0].url))
        self.look("search_pubchem", known, smiles=ASPIRIN)
        self.assertEqual((self.sent[0].method, b"smiles=" in self.sent[0].content), ("POST", True))
        found = self.look("search_pubchem", lambda request: httpx.Response(200, json={"IdentifierList": {"CID": [2244, 5]}}) if "fastformula" in str(request.url) else known, formula="C9H8O4")
        self.assertIn("/cid/2244,5/", str(self.sent[1].url).replace("%2C", ","))
        self.assertEqual(found["found"], 1)
        self.assertEqual(self.look("search_pubchem", httpx.Response(404), name="zorkium")["found"], 0)
        # A molecule that it can read and doesn't have.
        self.assertEqual(self.look("search_pubchem", httpx.Response(200, json={"PropertyTable": {"Properties": [{"CID": 0}]}}), smiles="CCCC")["found"], 0)

    def test_crystals(self):
        answer = httpx.Response(200, json={"meta": {"data_returned": 27}, "data": [{"id": "9", "attributes": {
            "chemical_formula_reduced": "O2Ti", "nsites": 6, "lattice_vectors": [[4.6, 0, 0], [0, 4.6, 0], [0, 0, 2.95]], "_oqmd_band_gap": 1.7, "_oqmd_entry_id": 24, "_oqmd_spacegroup": "P42/mnm"}}]})
        found = self.look("search_crystals", answer, formula="TiO2", database="oqmd")
        self.assertEqual(self.sent[0].url.params["filter"], 'chemical_formula_reduced="O2Ti"')
        one = found["crystals"][0]
        self.assertEqual((found["found"], one["cell"]["c"], one["cell"]["gamma"], one["band_gap (eV)"], one["link"]), (27, 2.95, 90.0, 1.7, "https://oqmd.org/materials/entry/24"))
        self.look("search_crystals", answer, elements=["Ti", "O"])
        self.assertEqual((self.sent[0].url.params["filter"], self.sent[0].url.host), ('elements HAS ALL "Ti", "O" AND nelements=2', "openmaterialsdb.se"))

    def test_what_can_not_be_asked(self):
        for name, arguments in (("search_pubchem", {}), ("search_pubchem", {"name": "a", "cid": 1}), ("search_pubchem", {"smiles": "C1("}), ("search_crystals", {}),
                                ("search_crystals", {"formula": "Al0.3Ga0.7As"}), ("search_crystals", {"elements": ['Ti" OR "a']}), ("search_crystals", {"formula": "TiO2", "database": "cod"})):
            with self.subTest(arguments=arguments), self.assertRaises((ToolError, NoMolecule)):
                self.look(name, httpx.Response(200, json={}), **arguments)
            self.assertEqual(self.sent, [])
        with self.assertRaises(ToolError):
            self.look("search_pubchem", httpx.Response(503), name="a")
        self.assertEqual(len(self.sent), 2)
        services.save_setting("services", "open_materials_database", "enabled", False)
        self.look("search_crystals", httpx.Response(200, json={"data": []}), formula="TiO2")
        self.assertEqual(self.sent[0].url.host, "optimade.materialsproject.org")


if __name__ == "__main__":
    unittest.main()
