"""A model sets the title and metadata of documents, never their content (document_metadata.py)."""

import asyncio
import hashlib
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from earth_explorer import document_metadata, tools
from earth_explorer.assets import AssetStore, reference, refresh_asset
from earth_explorer.editing import checked_columns
from earth_explorer.settings import AppError


SMITH, JONES = {"last_name": "Smith", "first_name": "A."}, {"last_name": "Jones", "first_name": "B."}


class DocumentMetadataTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(Path(folder.name) / "home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.assets = AssetStore()
        self.addCleanup(self.assets.close)
        self.box = SimpleNamespace(assets=self.assets, collections=None, jobs=None)

    def document(self, name, title="Field Evaluation Report"):
        def write(target):
            target.write_bytes(name.encode())
            return {"title": title, "texts": 1, "tables": 0, "format": "html", "original_sha256": "ab" * 32,
                    "original_bytes": 1}
        return self.assets.add_document({"type": "web", "key": f"web:https://example.org/{name}",
                                         "url": f"https://example.org/{name}"}, "", write)

    def edit(self, *edits):
        return asyncio.run(tools.edit_document_metadata(self.box, {"documents": list(edits)}, lambda _: None))

    def files(self):
        return {path: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (self.assets.home / "assets").rglob("*") if path.is_file()}

    def test_the_model_sets_the_title_and_metadata_and_never_the_content(self):
        asset, version = self.document("lekhwair")
        before = self.files()
        content, summary = self.edit({"document": reference(asset, version), "set": {
            "title": "Lekhwair Field, Mender-Lekhwair Arch, Oman", "year": "2006", "entry_type": "Article",
            "journal": "GeoArabia", "authors": ["A. Smith", "Jones, B."]}})
        self.assertEqual(summary, "Changed 1 document")
        self.assertEqual(content["documents"][0]["title"], "Lekhwair Field, Mender-Lekhwair Arch, Oman")
        read = self.assets.read(asset["id"])
        self.assertEqual((read["title"], read["title_set"]), ("Lekhwair Field, Mender-Lekhwair Arch, Oman", True))
        self.assertEqual(read["metadata"], {"entry_type": "article", "authors": [SMITH, JONES],
                                            "year": 2006, "journal": "GeoArabia"})
        # The content is as the converter made it: the same files, and the version keeps the title it read.
        self.assertEqual(self.files(), before)
        self.assertEqual(read["versions"][-1]["title"], "Field Evaluation Report")
        # list_assets shows the metadata to the model.
        listed, _ = asyncio.run(tools.list_assets(self.box, {"kind": "documents"}, lambda _: None))
        self.assertEqual(listed["documents"][0]["metadata"]["year"], 2006)
        # The same again changes nothing; removing the title gives back the one in the file.
        self.assertEqual(self.edit({"document": asset["id"], "set": {"year": 2006}})[1], "Nothing changed")
        self.edit({"document": asset["id"][:8], "remove": ["title", "authors"]})
        read = self.assets.read(asset["id"])
        self.assertEqual((read["title"], read["title_set"], "authors" in read["metadata"]),
                         ("Field Evaluation Report", False, False))
        history = document_metadata.history(self.assets.catalogue, asset["id"])
        self.assertEqual([(item["field"], item["old"], item["new"]) for item in history[:2]],
                         [("authors", [SMITH, JONES], None),
                          ("title", "Lekhwair Field, Mender-Lekhwair Arch, Oman", None)])
        self.assertEqual(len(history), 7)

    def test_a_new_version_keeps_the_title_that_was_given(self):
        asset, _ = self.document("birba")
        self.edit({"document": asset["id"], "set": {"title": "Birba Field, South Oman Salt Basin"}})
        self.assets.catalogue.write(lambda db: refresh_asset(db, asset["id"]))
        self.assertEqual(self.assets.read(asset["id"])["title"], "Birba Field, South Oman Salt Basin")

    def test_what_is_refused(self):
        asset, version = self.document("bare")
        table = self.assets.add_table("Basins", checked_columns([{"name": "basin", "kind": "text"}]), [["Tarim"]],
                                      {"type": "app"}, "CC0")[0]
        for wrong in ({"document": asset["id"], "set": {"content": "new text"}},
                      {"document": asset["id"], "set": {"year": 99}},
                      {"document": asset["id"], "set": {"entry_type": "letter"}},
                      {"document": asset["id"], "set": {"basins": ["Tarim"]}},
                      {"document": asset["id"], "set": {"title": " "}},
                      {"document": asset["id"], "set": {"title": "x" * 301}},
                      {"document": asset["id"], "set": {"authors": [f"author {n}" for n in range(501)]}},
                      {"document": asset["id"], "set": {"authors": [{"last_name": "Smith", "orcid": "12345"}]}},
                      {"document": asset["id"], "set": {"authors": [{"first_name": "Anna"}]}},
                      {"document": asset["id"], "set": {"authors": [{"last_name": "Smith", "email": "a@b.c"}]}},
                      {"document": asset["id"], "set": {"year": 2000}, "remove": ["year"]},
                      {"document": asset["id"], "remove": ["text"]},
                      {"document": asset["id"]},
                      {"document": table["id"], "set": {"year": 2000}},
                      {"document": "ffffffff", "set": {"year": 2000}}):
            with self.assertRaises(tools.ToolError, msg=wrong):
                self.edit(wrong)
        # One document that fails doesn't stop the others.
        content, summary = self.edit({"document": "ffffffff", "set": {"year": 2000}},
                                     {"document": reference(asset, version), "set": {"year": 2000}})
        self.assertEqual(summary, "Changed 1 document, 1 failed")
        self.assertIn("error", content["documents"][0])
        with self.assertRaises(tools.ToolError):
            self.edit(*[{"document": asset["id"], "set": {"year": 2000}}] * 51)
        with self.assertRaises(AppError):
            document_metadata.checked("year", True)

    def test_the_library_form_has_the_same_fields(self):
        script = (Path(__file__).parents[2] / "src/frontend/renderer/panels/library-panel.js").read_text()
        block = script[script.index("const METADATA_FIELDS = ["):script.index("];", script.index("const METADATA_FIELDS = ["))]
        self.assertEqual(re.findall(r'\["(\w+)", "', block), list(document_metadata.FIELDS))
        types = script[script.index("const ENTRY_TYPES = ["):script.index("];", script.index("const ENTRY_TYPES = ["))]
        self.assertEqual(tuple(re.findall(r'"(\w+)"', types)), document_metadata.ENTRY_TYPES)

    def test_authors_that_were_names_read_as_authors(self):
        asset, _ = self.document("names")
        self.assets.catalogue.write(lambda db: db.execute(
            "INSERT INTO document_metadata VALUES (?, 'authors', '[\"A. Smith\", \"Jones, B.\"]', 'model', '2026-12-27')",
            (asset["id"],)))
        self.assertEqual(self.assets.read(asset["id"])["metadata"]["authors"], [SMITH, JONES])

    def test_a_field_that_is_no_longer_offered_stays_but_is_not_shown(self):
        # Fields such as basins came before the BibTeX ones: what was set stays in the catalogue, unseen.
        asset, _ = self.document("birba")
        self.assets.catalogue.write(lambda db: db.execute(
            "INSERT INTO document_metadata VALUES (?, 'basins', '[\"Fahud Salt Basin\"]', 'model', '2026-12-27')",
            (asset["id"],)))
        document_metadata.change(self.assets.catalogue, asset["id"], {"year": 2006}, [], set_by="user")
        self.assertEqual(self.assets.read(asset["id"])["metadata"], {"year": 2006})
        with self.assets.catalogue.reading() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM document_metadata WHERE field = 'basins'").fetchone()[0], 1)

    def test_affiliations_and_a_long_list_of_references(self):
        asset, version = self.document("references")
        cited = [f"Author {n}, A., {1950 + n % 70}. A paper about carbonates; part {n}. GeoArabia {n}, 1-20." for n in range(300)]
        authors = [{"last_name": "Müller", "first_name": "Anna", "orcid": "https://orcid.org/0000-0002-1825-0097",
                    "affiliations": ["ETH Zurich, 8092 Zurich, Switzerland.", "University Hospital Zurich."],
                    "equal_contribution": True, "corresponding": False},
                   {"last_name": "Jones", "affiliations": ["University Hospital Zurich.", " University Hospital Zurich. "]}]
        self.edit({"document": reference(asset, version), "set": {"authors": authors, "references": cited}})
        stored = self.assets.read(asset["id"])["metadata"]["authors"]
        # Each author keeps their own affiliations: the list of all of them comes from the authors.
        self.assertEqual(stored, [
            {"last_name": "Müller", "first_name": "Anna", "orcid": "0000-0002-1825-0097",
             "affiliations": ["ETH Zurich, 8092 Zurich, Switzerland.", "University Hospital Zurich."], "equal_contribution": True},
            {"last_name": "Jones", "affiliations": ["University Hospital Zurich."]}])
        self.assertEqual(document_metadata.affiliations(stored),
                         ["ETH Zurich, 8092 Zurich, Switzerland.", "University Hospital Zurich."])
        self.assertEqual(document_metadata.author_names(stored), ["Anna Müller", "Jones"])
        self.assertEqual(self.assets.read(asset["id"])["metadata"]["references"], cited)
        # A list shows the model how many there are, not each one.
        listed, _ = asyncio.run(tools.list_assets(self.box, {"kind": "documents"}, lambda _: None))
        self.assertEqual(listed["documents"][0]["metadata"]["references"], "300 references")
        with self.assertRaises(tools.ToolError):
            self.edit({"document": asset["id"], "set": {"references": ["x" * 20_001]}})

    def test_the_user_edits_too(self):
        asset, _ = self.document("dalia")
        changed = document_metadata.change(self.assets.catalogue, asset["id"], {"title": "Dalia Field"}, [], set_by="user")
        self.assertEqual(changed["changes"], [{"field": "title", "old": None, "new": "Dalia Field"}])
        self.assertEqual(document_metadata.history(self.assets.catalogue, asset["id"])[0]["set_by"], "user")


if __name__ == "__main__":
    unittest.main()
