"""The one place where the app opens DocLang archives (DCLX): with DocLang's native engine, the limits of the app, and the
app's own errors.

DocLang checks the archive, and says which of its parts is the original, a page or the image of a picture. It reads the
markup for that, and no image or original. The bytes of a part come from Python's zipfile, which streams them, and reads
large images ten times faster.

An archive is for one operation, in one thread. DocLang is imported when a file is opened, and not when the backend starts.
"""

import importlib.util
import zipfile
from functools import cached_property
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
from typing import IO, Any, Self

from earth_explorer.settings import AppError

MARKUP = "document.xml"
# The most parts of an archive that is read, and the size of all of them, packed or not.
MAX_PARTS = 20_000
MAX_BYTES = 2_000_000_000
# Deflate can't pack tighter than this, so the limit above is the one that counts. A white page packs to a 1,000th.
MAX_RATIO = 1_100
MAX_MARKUP_BYTES = 128 * 1024 ** 2
MAX_IMAGE_BYTES = 100_000_000
MISSING = "DocLang's native engine is not installed. Close Earth Explorer and run npm run setup."
# What a damaged zip raises while it is read: zipfile has no single error for it.
DAMAGED = (OSError, EOFError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zipfile.zlib.error)


class Unreadable(AppError):
    """A document that can't be read, or a place that is not in it."""


def check_engine() -> None:
    """Says at the start of the backend, and not at the first document, that the engine is missing: the doclang 0.12.0 on
    PyPI doesn't have it, and neither has an environment from before. It looks for the file, which is faster than the import."""
    found = importlib.util.find_spec("doclang")
    if not found or not any(
            (Path(folder) / f"_native{suffix}").is_file() for folder in found.submodule_search_locations or () for suffix in EXTENSION_SUFFIXES):
        raise AppError(MISSING)


def native_path(path: str) -> str:
    """A path of document_index.py, such as /d:doclang/d:picture[3], as DocLang writes it: /doclang[1]/picture[3]."""
    from doclang import canonical_path

    return canonical_path(path)


def limits() -> Any:
    from doclang import ArchiveLimits

    found = ArchiveLimits()
    found.max_archive_bytes = found.max_entry_bytes = found.max_total_bytes = MAX_BYTES
    found.max_entries, found.max_compression_ratio = MAX_PARTS, MAX_RATIO
    return found


class Archive:
    """An open DCLX file: with Archive(path) as archive. Raises Unreadable, with a reason for people."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.zip = zipfile.ZipFile(path)
        except DAMAGED as error:
            raise Unreadable("This is not a DocLang archive (DCLX): it is not a valid zip file.") from error
        parts = self.zip.infolist()
        markup = [part.file_size for part in parts if part.filename == MARKUP]
        wrong = None
        if len(parts) > MAX_PARTS or sum(part.file_size for part in parts) > MAX_BYTES:
            wrong = "This DocLang archive is too large to read."
        elif not markup:
            wrong = f"This DocLang archive has no {MARKUP}."
        elif len({part.filename for part in parts}) != len(parts):
            wrong = "This DocLang archive has two files with the same name."
        # Before anything unpacks it. DocLang and zipfile refuse a part that is larger than the zip says.
        elif markup[0] > MAX_MARKUP_BYTES:
            wrong = f"{MARKUP} in this document is too large."
        if wrong:
            self.zip.close()
            raise Unreadable(wrong)

    @cached_property
    def document(self) -> Any:
        """The archive in DocLang, read when something asks for it: with much markup that takes longer than an image."""
        from doclang import DoclangXDocument

        found = DoclangXDocument()
        # DocLang knows an archive by the end of its name. One with another name is read into memory.
        named = self.path.suffix.lower() == ".dclx"
        if not (found.read(str(self.path), limits()) if named else found.read_bytes(self.path.read_bytes(), limits())):
            raise Unreadable(f"This document could not be read: {found.last_error()[:200]}.")
        return found

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: Any) -> None:
        self.zip.close()

    def open(self, name: str) -> IO[bytes]:
        """A part as a stream. Only the exact name of a part: an address is never fetched."""
        try:
            return self.zip.open(name)
        except (KeyError, *DAMAGED) as error:
            raise Unreadable(f"This document has no {name[:100]} that can be read.") from error

    def read(self, name: str, limit: int) -> bytes:
        """A part of at most this many bytes, which are counted while they are read."""
        try:
            with self.open(name) as part:
                content = part.read(limit + 1)
        except DAMAGED as error:
            raise Unreadable(f"{name[:100]} in this document is damaged.") from error
        if len(content) > limit:
            raise Unreadable(f"{name[:100]} in this document is too large.")
        return content

    def original(self) -> Any:
        """What the archive says about its original, by its relationship and not by its name: part_path, mimetype, name, size.
        Or None."""
        try:
            return self.document.source_info()
        except (ValueError, RuntimeError) as error:
            raise Unreadable("This document names an original that is not in it.") from error
