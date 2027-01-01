"""The native engine of DocLang in the app (doclang_io.py): that it is there, which versions of DocLang
are read, the limits of an archive, its original and its images."""

import hashlib
import tempfile
import types
import unittest
import warnings
import zipfile
from io import BytesIO
from pathlib import Path
from unittest import mock

from PIL import Image as Picture

from earth_explorer import archive_editor, doclang_io, document_index
from earth_explorer.converter import ConversionError, extract_original, file_name_of, original_in
from earth_explorer.doclang_io import Archive, Unreadable
from earth_explorer.documents import Library, source_headings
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


class OriginalTest(Folder):
    """The original is the part that the relationship names, whatever it is called and whatever else is in the archive."""

    def saved(self, source=b"%PDF original", mimetype="application/pdf", name="paper.pdf", change=lambda document: None):
        from doclang import DoclangXDocument

        document = DoclangXDocument(f'<doclang version="0.11">{BODY}</doclang>', source=source, source_mimetype=mimetype, source_name=name)
        change(document)
        path = self.folder / f"{len(list(self.folder.iterdir()))}.dclx"
        document.write_updated(str(path))
        return path

    def extracted(self, path):
        folder = self.folder / f"out{len(list(self.folder.iterdir()))}"
        folder.mkdir()
        found = extract_original(path, folder)
        self.assertEqual(found.parent, folder)
        return found.name, found.read_bytes()

    def test_other_files_in_the_archive_are_not_the_original(self):
        def more(document):
            # DocLang's own tables, in a folder that the app didn't know, and two loose files.
            for name in ("properties", "entities", "instances", "relations"):
                getattr(document, f"set_{name}")([])
            for name in ("notes.txt", "source.html"):
                document.set_part_text(name, "x", "text/plain")

        path = self.saved(change=more)
        self.assertEqual(original_in(path), (hashlib.sha256(b"%PDF original").hexdigest(), 13))
        self.assertEqual(self.extracted(path), ("paper.pdf", b"%PDF original"))
        self.assertEqual(source_headings(path), [])

    def test_an_original_can_be_another_part_of_the_document(self):
        def bind(document):
            document.set_part_bytes("assets/scan.png", b"image", "image/png")
            document.bind_source("assets/scan.png")

        path = self.saved(None, None, None, bind)
        self.assertEqual((original_in(path)[1], self.extracted(path)), (5, ("scan.png", b"image")))

    def test_names_stay_in_the_folder(self):
        self.assertEqual(self.extracted(self.saved(name="Bericht über Öl.pdf"))[0], "Bericht über Öl.pdf")
        # DocLang writes no such names, but an archive can come from anywhere.
        for name, part, kind, expected in (
                ("../../evil.pdf", "source.pdf", "application/pdf", "evil.pdf"), ("C:\\x\\a.b.pdf", "source.pdf", "application/pdf", "a.b.pdf"),
                ("..", "source.pdf", "application/pdf", "source.pdf"), ("a:b?\n.pdf", "source.pdf", "application/pdf", "a_b__.pdf"),
                (None, "originals/x.docx", "", "x.docx"), ("report", "source.pdf", "application/pdf", "report.pdf"),
                ("report", "original", "application/pdf", "report.pdf"), ("x" * 300 + ".pdf", "source.pdf", "application/pdf", "x" * 150 + ".pdf")):
            with self.subTest(name=name):
                self.assertEqual(file_name_of({"name": name, "part_path": part, "mimetype": kind}), expected)

    def test_an_empty_original_and_none(self):
        self.assertEqual(original_in(self.saved(b""))[1], 0)
        # A file beside the document that no relationship names is not taken for the original.
        loose = self.archive("loose.dclx", f'<doclang version="0.11">{BODY}</doclang>', **{"source.pdf": b"x"})
        for call in (original_in, lambda path: extract_original(path, self.folder)):
            with self.assertRaisesRegex(ConversionError, "no original"):
                call(loose)

    def test_an_edited_document_still_has_its_original(self):
        path, edited = self.saved(b"<html><body><h1>Rocks</h1></body></html>", "text/html", "page.html"), self.folder / "edited.dclx"
        archive_editor.edit(path, edited, document_index.build(path), [archive_editor.Edit("heading", 1, 1, 2)])
        self.assertEqual(original_in(edited), original_in(path))
        self.assertEqual(self.extracted(edited)[0], "page.html")
        self.assertEqual(source_headings(edited), ["Rocks"])


class LimitTest(Folder):
    def refused(self, path, why):
        with self.assertRaisesRegex(Unreadable, why), Archive(path) as archive:
            self.assertIsNotNone(archive.document)

    def test_an_archive_outside_the_limits_is_not_unpacked(self):
        markup = f'<doclang version="0.11">{BODY}</doclang>'
        path = self.archive("a.dclx", markup, **{"assets/a.png": b"0" * 1000})
        Archive(path).zip.close()
        for name, value, why in (("MAX_PARTS", 1, "too large"), ("MAX_BYTES", 1000, "too large"), ("MAX_MARKUP_BYTES", len(markup) - 1, "document.xml .* too large")):
            with self.subTest(name), mock.patch.object(doclang_io, name, value):
                self.refused(path, why)
        for name, value in (("MAX_PARTS", 2), ("MAX_BYTES", 1000 + len(markup)), ("MAX_MARKUP_BYTES", len(markup))):
            with self.subTest(name), mock.patch.object(doclang_io, name, value):
                Archive(path).zip.close()
        # A white page packs very tightly, and is no attack.
        with Archive(self.archive("white.dclx", markup, **{"pages/1.bmp": b"\xff" * 30_000_000})) as archive:
            self.assertEqual(archive.document.page_images(), [])
        with Archive(path) as archive:
            self.assertEqual(len(archive.read("assets/a.png", 1000)), 1000)
            for name, limit, why in (("assets/a.png", 999, "too large"), ("https://x.org/a.png", 9, "no https"), ("../a.dclx", 9, "no ../a")):
                with self.assertRaisesRegex(Unreadable, why):
                    archive.read(name, limit)

    def test_what_is_no_archive(self):
        broken = self.folder / "b.dclx"
        broken.write_bytes(b"no zip")
        self.refused(broken, "not a valid zip")
        self.refused(self.archive("c.dclx", "<doclang>"), "could not be read")
        self.refused(self.archive("d.dclx", "<other/>"), "could not be read")
        with warnings.catch_warnings(action="ignore"), zipfile.ZipFile(self.archive("e.dclx", f'<doclang version="0.11">{BODY}</doclang>', a=b"1"), "a") as archive:
            archive.writestr("a", b"2")
        self.refused(self.folder / "e.dclx", "two files with the same name")

    def test_an_archive_with_another_name(self):
        path = self.archive("upload.part", f'<doclang version="0.11">{BODY}</doclang>')
        with Archive(path) as archive:
            self.assertEqual(archive.document.version().minor, 11)


class ImageTest(Folder):
    def test_each_image_is_read_once_and_a_broken_one_is_named(self):
        output = BytesIO()
        Picture.new("RGB", (40, 20), "red").save(output, "PNG")
        names = ("assets/a.png", "assets/a.png", "assets/b.png", "assets/broken.png", "assets/gone.png", "https://x.org/a.png")
        path = self.archive("a.dclx", f'<doclang version="0.11">{"".join(f"<picture><src uri={chr(34)}{name}{chr(34)}/></picture>" for name in names)}<picture/></doclang>',
                            **{"assets/a.png": output.getvalue(), "assets/b.png": output.getvalue(), "assets/broken.png": b"no image"})
        index = document_index.build(path)
        with mock.patch.object(Archive, "read", autospec=True, side_effect=Archive.read) as read:
            images = document_index.read_images(path, index.elements)
        self.assertEqual(read.call_count, 3)
        one = document_index.Image(hashlib.sha256(output.getvalue()).hexdigest(), 40, 20)
        self.assertEqual(images, {"assets/a.png": one, "assets/b.png": one, "assets/broken.png": None})
        self.assertEqual(document_index.read_image(path, index.elements[0]), one)
        with self.assertRaises(Unreadable):
            document_index.read_image(path, index.elements[3])


if __name__ == "__main__":
    unittest.main()
