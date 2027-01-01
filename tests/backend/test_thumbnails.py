"""The small picture of the first page that the Library shows for each document."""

import asyncio
import os
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from earth_explorer import paths
from earth_explorer.assets import AssetStore, reference
from earth_explorer.documents import DocumentError, page_thumbnail
from earth_explorer.main import document_thumbnail


def picture(size, colour):
    output = BytesIO()
    Image.new("RGB", size, colour).save(output, "PNG")
    return output.getvalue()


def dclx(path, pages):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("document.xml", '<doclang version="0.11"/>')
        for name, data in pages.items():
            archive.writestr(name, data)


class ThumbnailTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.folder / "home")})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_first_page_becomes_a_small_webp(self):
        path = self.folder / "paper.dclx"
        # Page 10 comes after page 2: the number counts, not the name.
        dclx(path, {"pages/10.png": picture((850, 1100), "blue"), "pages/2.png": picture((850, 1100), "red"),
                    "assets/image_1.png": picture((50, 50), "green")})
        dclx(self.folder / "first.dclx", {"pages/1.jpeg": picture((1275, 1650), "white")})
        with Image.open(BytesIO(page_thumbnail(path))) as image:
            self.assertEqual((image.format, image.size), ("WEBP", (96, 124)))
            self.assertGreater(image.getpixel((40, 60))[0], 200)
        self.assertLess(len(page_thumbnail(self.folder / "first.dclx")), 5000)

    def test_a_document_without_page_images_has_none(self):
        path = self.folder / "page.dclx"
        dclx(path, {"assets/image_1.png": picture((50, 50), "green")})
        self.assertIsNone(page_thumbnail(path))

    def test_a_damaged_file_is_an_error(self):
        (self.folder / "broken.dclx").write_bytes(b"not a zip")
        dclx(self.folder / "bad-page.dclx", {"pages/1.png": b"not a picture"})
        for name in ("broken.dclx", "bad-page.dclx"):
            with self.assertRaisesRegex(DocumentError, "could not be read"):
                page_thumbnail(self.folder / name)

    def test_the_route_keeps_each_picture(self):
        paths.prepare()
        assets = AssetStore()
        self.addCleanup(assets.close)

        def write(pages):
            def convert(target):
                dclx(target, pages)
                return {"title": "Paper", "texts": 1, "tables": 0, "format": "pdf", "original_sha256": "ab" * 32,
                        "original_bytes": 1}
            return convert

        origin = {"type": "web", "key": "web:https://example.org/paper", "url": "https://example.org/paper"}
        paper, version = assets.add_document(origin, "", write({"pages/1.png": picture((850, 1100), "red")}))
        page, page_version = assets.add_document(
            {**origin, "key": "web:https://example.org/page", "url": "https://example.org/page"}, "", write({}))
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(assets=assets)))
        ask = lambda asset, number: asyncio.run(document_thumbnail(request, {"reference": reference(asset, number)}))["result"]["image"]
        image = ask(paper, version)
        self.assertTrue(image.startswith("data:image/webp;base64,"))
        kept = paths.thumbnails_dir() / f"{paper['id']}_v1.webp"
        self.assertEqual(oct(kept.stat().st_mode & 0o777), oct(0o600))
        # The kept picture answers the next time, without the DCLX.
        assets.document_path(paper, version).rename(self.folder / "moved.dclx")
        self.assertEqual(ask(paper, version), image)
        # No page images: an empty file says so, and the answer is None.
        self.assertIsNone(ask(page, page_version))
        self.assertEqual((paths.thumbnails_dir() / f"{page['id']}_v1.webp").read_bytes(), b"")
        self.assertEqual(sorted(file.suffix for file in paths.thumbnails_dir().iterdir()), [".webp", ".webp"])


if __name__ == "__main__":
    unittest.main()
