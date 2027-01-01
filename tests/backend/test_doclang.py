"""The native engine of DocLang in the app (doclang_io.py): that it is there, and which versions of DocLang are read."""

import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from earth_explorer import doclang_io, document_index
from earth_explorer.documents import Library
from earth_explorer.settings import AppError

BODY = ('<heading>Rocks</heading><text>Sand <bold>and</bold> clay.</text><table><ched/>Well<ched/>Depth<nl/><fcel/>W1<fcel/>10<nl/></table>'
        '<list><ldiv/>one<ldiv/>two</list>')


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def archive(self, name, markup, **files):
        path = self.folder / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("document.xml", markup)
            for each, content in files.items():
                archive.writestr(each, content)
        return path


class EngineTest(unittest.TestCase):
    def test_an_environment_without_the_engine_says_what_to_do(self):
        doclang_io.check_engine()
        with tempfile.TemporaryDirectory() as folder:
            # As the doclang 0.12.0 on PyPI: the package is there, without the engine.
            for found in (None, types.SimpleNamespace(submodule_search_locations=[folder])):
                with mock.patch("importlib.util.find_spec", return_value=found), self.assertRaisesRegex(AppError, "npm run setup"):
                    doclang_io.check_engine()


class VersionTest(Folder):
    def test_every_version_that_is_read_gives_the_same(self):
        found = []
        for version in document_index.DOCLANG_VERSIONS:
            path = self.archive(f"{version}.dclx", f'<doclang version="{version}">{BODY}</doclang>')
            index = document_index.build(path)
            self.assertEqual(index.doclang, version)
            found.append(([(each.path, each.digest, each.item) for each in index.elements], Library().text(path)))
        self.assertEqual(len(found), 4)
        self.assertTrue(all(each == found[0] for each in found), found)
        self.assertIn("Sand and clay.", found[0][1])

    def test_other_versions_are_named_and_not_read(self):
        for version in ("0.8", "0.11.0", "0.13", "1.0", "x", ""):
            path = self.archive("other.dclx", f'<doclang version="{version}">{BODY}</doclang>')
            with self.subTest(version=version), self.assertRaisesRegex(document_index.Unreadable, rf"\({version or 'unknown'}\) can't be read. Earth Explorer reads 0.9 to 0.12"):
                document_index.build(path)


if __name__ == "__main__":
    unittest.main()
