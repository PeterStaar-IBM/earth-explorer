"""The formats of the documents that the library reads, and how the format of a file is found.

The names are Docling's (InputFormat), so that the app and Docling agree. The plan of the library (§3) groups them
by what can convert them. Docling loads only when a format is found, not when the backend starts.
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

# What reads a format.
DOCLANG = "doclang"    # Already DocLang or Docling: kept, or saved as DCLX, without a converter
TEXT = "text"          # Docling in the app, without PyTorch
PAGES = "pages"        # PDF and images: Docling with its models, or Docling Serve
LEGACY = "legacy"      # Old Office: Docling with LibreOffice, or Docling Serve
SERVICE = "service"    # Only Docling Serve, when the server has what it needs

GROUPS = {
    DOCLANG: ("dclx", "xml_doclang", "json_docling"),
    TEXT: (
        "docx", "pptx", "xlsx", "odt", "ods", "odp", "html", "mhtml", "md", "asciidoc", "csv", "latex", "email",
        "epub", "xml_jats", "xml_uspto", "mediawiki", "vtt", "calendar",
    ),
    PAGES: ("pdf", "image"),
    LEGACY: ("doc", "ppt", "xls", "rtf"),
    # iWork: Docling reads it, but no sample can be made for a test here, so only the service gets it.
    SERVICE: ("xml_xbrl", "audio", "video", "iwork_pages", "iwork_keynote", "iwork_numbers"),
}
GROUP_OF = {name: group for group, names in GROUPS.items() for name in names}

# Names that you can type in --only and --skip, besides Docling's names and extensions.
ALIASES = {
    "markdown": ("md",), "jats": ("xml_jats",), "uspto": ("xml_uspto",), "xbrl": ("xml_xbrl",),
    "dclg": ("xml_doclang",), "docling": ("json_docling",), "doclang": GROUPS[DOCLANG], "pages": ("iwork_pages",),
    "keynote": ("iwork_keynote",), "numbers": ("iwork_numbers",), "iwork": ("iwork_pages", "iwork_keynote", "iwork_numbers"),
    "office": ("docx", "pptx", "xlsx"), "opendocument": ("odt", "ods", "odp"), "web": ("html", "mhtml"),
    "tex": ("latex",), "eml": ("email",), "msg": ("email",), "ics": ("calendar",),
}

# The first bytes that are read to tell formats apart.
SNIFF_BYTES = 64 * 1024


@dataclass(frozen=True)
class Found:
    """The format of a file, or why it has none."""

    format: str | None
    reason: str = ""


@cache
def extensions() -> dict[str, tuple[str, ...]]:
    """Each extension, lower case and without the dot, with the formats that Docling gives it."""
    from docling.datamodel.base_models import FormatToExtensions

    found: dict[str, list[str]] = {}
    for docling_format, names in FormatToExtensions.items():
        if docling_format.value in GROUP_OF:
            for name in names:
                found.setdefault(name.lower(), []).append(docling_format.value)
    return {name: tuple(formats) for name, formats in found.items()}


def suffix_of(path: Path) -> str:
    """The extension that decides, also a double one such as .dclg.xml."""
    name = path.name.lower()
    for double in ("dclg.xml", "wiki.gz", "wikitext.gz", "xml.gz"):
        if name.endswith(f".{double}"):
            return double
    return path.suffix[1:].lower()


def detect(path: Path) -> Found:
    """The format of a file: by its extension, and by its first bytes when the extension has more than one format."""
    suffix = suffix_of(path)
    if suffix and suffix not in extensions():
        return Found(None, f".{suffix}")
    if not suffix:
        return detect_without_extension(path)
    if suffix == "dclx":
        return Found("dclx")
    from docling.datamodel.document import _DocumentConversionInput

    try:
        # Docling's own check, so that a format means what it means to Docling. tests/backend/test_formats.py
        # pins its results, as it is not a public function.
        guessed = _DocumentConversionInput(path_or_stream_iterator=[])._guess_format(path)
    except Exception:  # A file that can't be read, or that Docling's check doesn't understand.
        return Found(None, f".{suffix}")
    name = guessed.value if guessed is not None else None
    if name not in GROUP_OF:
        return Found(None, f".{suffix}")
    if name == "json_docling" and not is_docling_json(path):
        return Found(None, ".json (not a Docling document)")
    return Found(name)


# Types that say nothing of the format: the name or the first bytes decide.
GENERIC_TYPES = {"", "application/octet-stream", "binary/octet-stream", "application/download",
                 "application/x-download", "application/force-download", "text/plain"}


def download_suffix(content_type: str, name: str) -> tuple[str | None, str | None]:
    """The extension to save a download with, so that detect() reads it as the site meant: from its content type,
    else from its name. Returns (suffix, None), or (None, why) when the type and the name disagree."""
    from docling.datamodel.base_models import FormatToExtensions, MimeTypeToFormat

    named = suffix_of(Path(name))
    by_name = set(extensions().get(named, ()))
    by_type = [] if content_type in GENERIC_TYPES else [
        found.value for found in MimeTypeToFormat.get(content_type, []) if found.value in GROUP_OF]
    if not by_type:
        return named or None, None
    if by_name & set(by_type):
        return named, None
    if by_name:
        return None, f"the site says {content_type}, but the name ends in .{named}"
    # The first extension of the type's format, such as .html for text/html.
    for docling_format, names in FormatToExtensions.items():
        if docling_format.value == by_type[0]:
            return names[0], None
    return None, None


def detect_without_extension(path: Path) -> Found:
    """Without an extension, only a format that the first bytes show for sure, such as %PDF-."""
    import filetype
    from docling.datamodel.base_models import MimeTypeToFormat

    try:
        mime = filetype.guess_mime(str(path))
    except OSError:
        mime = None
    formats = [found.value for found in MimeTypeToFormat.get(mime or "", []) if found.value in GROUP_OF]
    return Found(formats[0]) if len(formats) == 1 else Found(None, "no extension")


def is_docling_json(path: Path) -> bool:
    with path.open("rb") as file:
        head = file.read(SNIFF_BYTES)
    return b'"schema_name"' in head and b'"DoclingDocument"' in head


def formats_named(words: list[str]) -> set[str]:
    """The formats of the names in --only or --skip: Docling's names, the aliases, groups and extensions."""
    chosen: set[str] = set()
    unknown = []
    for word in words:
        name = word.strip().lower()
        if name.startswith("."):
            formats = extensions().get(name[1:])
        elif name in GROUP_OF:
            formats = (name,)
        else:
            formats = ALIASES.get(name) or extensions().get(name)
        if formats:
            chosen.update(formats)
        elif name:
            unknown.append(word)
    if unknown:
        from earth_explorer.settings import AppError

        raise AppError(f"Unknown format: {', '.join(unknown)}. Use names such as pdf, docx, markdown or image.")
    return chosen


def describe(name: str) -> dict[str, Any]:
    """A format for the overview: its name to show, and its group."""
    shown = {
        "md": "Markdown", "xml_jats": "JATS", "xml_uspto": "USPTO", "xml_xbrl": "XBRL", "xml_doclang": "DCLG",
        "json_docling": "Docling JSON", "iwork_pages": "Pages", "iwork_keynote": "Keynote", "iwork_numbers": "Numbers",
        "mediawiki": "MediaWiki", "asciidoc": "AsciiDoc", "latex": "LaTeX", "email": "E-mail", "calendar": "iCalendar",
        "image": "Image", "audio": "Audio", "video": "Video",
    }.get(name, name.upper())
    return {"format": name, "name": shown, "group": GROUP_OF.get(name)}
