"""Opens DocLang archives (DCLX) with the limits and the errors of the app. Everything else is asked of DocLang itself: see
https://github.com/doclang-project/doclang/blob/5c3b247f2a127e8cb65c5e421ac0534a87d6041e/docs/api/native-py-api.md

A document of DocLang is for one operation, in one thread. It reads the markup at once, and keeps the parts that were asked for.
"""

from pathlib import Path

from doclang import ArchiveLimits, DoclangXDocument

from earth_explorer.settings import AppError

MARKUP = "document.xml"
MAX_MARKUP_BYTES = 128 * 1024 ** 2
MAX_IMAGE_BYTES = 100_000_000

LIMITS = ArchiveLimits()
LIMITS.max_entries = 20_000
LIMITS.max_archive_bytes = LIMITS.max_total_bytes = 2_000_000_000
# As large as a file that the library takes (library_add.MAX_FILE_BYTES): it can be the original.
LIMITS.max_entry_bytes = 500 * 1024 ** 2
# Deflate can't pack tighter than this, so the sizes count. A white page packs to a 1,000th.
LIMITS.max_compression_ratio = 1_100


class Unreadable(AppError):
    """A document that can't be read, or a place that is not in it."""


def read_dclx(path: Path) -> DoclangXDocument:
    """Reads and checks an archive. Raises Unreadable, with a reason for people."""
    dclx = DoclangXDocument()
    if not dclx.read(str(path), LIMITS):
        raise Unreadable(f"This DocLang archive (DCLX) could not be read: {dclx.last_error()[:200]}.")
    if dclx.part_info(MARKUP)["size"] > MAX_MARKUP_BYTES:
        raise Unreadable(f"{MARKUP} in this document is too large.")
    return dclx


def part_bytes(dclx: DoclangXDocument, name: str, limit: int) -> bytes:
    """A part of at most this many bytes. Only a part of the archive: an address is never fetched."""
    try:
        part = dclx.part_info(name)
        if not part:
            raise Unreadable(f"This document has no {name[:100]}.")
        if part["size"] > limit:
            raise Unreadable(f"{name[:100]} in this document is too large.")
        return dclx.get_part_bytes(name)
    except (ValueError, RuntimeError) as error:
        raise Unreadable(f"{name[:100]} in this document can't be read.") from error
