"""Documents: web pages that are read, converted with Docling, and kept as DocLang archives (DCLX).

A DCLX file is a zip with the DocLang markup and the original page. It is the master copy: the text,
the outline and the tables are all read from it.
"""

import asyncio
import base64
import hashlib
import html
import ipaddress
import json
import os
import re
import socket
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from earth_explorer import document_index
from earth_explorer.contents import contents
from earth_explorer.doclang_io import Unreadable, part_bytes, read_dclx
from earth_explorer.document_index import DocumentIndex, Element
from earth_explorer.settings import AppError

MAX_PAGE_BYTES = 15_000_000
# The original page of a document, which can be a file of the user's and not from the web.
MAX_SOURCE_PAGE_BYTES = 100_000_000
MAX_REDIRECTS = 5
FETCH_TIMEOUT_SECONDS = 30.0
# A generic name, so that sites can tell what reads them, without saying who.
USER_AGENT = "EarthExplorer/0.1 (desktop app; reads pages that its user asks for)"
PAGE_TYPES = ("text/html", "application/xhtml+xml")
MAX_OUTLINE = 60
MAX_SECTION = 60_000
MAX_TABLE_PREVIEW_ROWS = 50
PART_CHARACTERS = 6_000
MAX_FOUND_PASSAGES = 6
# Documents that were read recently, to answer the next question without loading them again.
MAX_LOADED = 4
# A picture for a model that can see images: its longest side at most this many pixels, and a JPEG instead of a
# PNG above this many bytes.
MAX_PICTURE_SIDE = 1_600
MAX_PICTURE_PNG_BYTES = 1_500_000
# Footnote marks such as [3] or [note 4], and the edit links of Wikipedia.
FOOTNOTE = re.compile(r"\s*\[\s*(?:(?:note|nb|lower-alpha|upper-alpha)\s+)?[\w.]{1,4}\s*\]|\s*\[\s*edit\s*\]", re.IGNORECASE)


class DocumentError(AppError):
    """A page that can't be read or converted, with a reason that helps to try something else."""


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    # Only for the tests, which serve their pages on this computer.
    if ip.is_loopback and os.getenv("EARTH_EXPLORER_TEST_LOCAL_PAGES") == "1":
        return True
    return ip.is_global and not ip.is_multicast


async def check_public(url: str) -> None:
    """Refuses addresses on this computer and the local network, such as this app's own backend."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise DocumentError("Only web pages with an address that starts with http:// or https:// can be read.")
    if parts.username or parts.password:
        raise DocumentError("Addresses with a user name or password can't be read.")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise DocumentError(f"{parts.hostname} could not be found.") from error
    if not found or not all(is_public(item[4][0]) for item in found):
        raise DocumentError("Pages on this computer or the local network can't be read.")


# read_webpage reads PDFs too (plan §9), but not large ones: those are for /library add.
MAX_PDF_BYTES = 50_000_000
PDF_TYPE = "application/pdf"


async def fetch_page(client: httpx.AsyncClient, url: str, pdf: bool = False) -> tuple[str, bytes, str]:
    """Downloads a web page, or with pdf also a PDF. Returns the final address, the content and its type.

    Each redirect is checked again, so that a public page can't send the request to a local one.
    """
    for _ in range(MAX_REDIRECTS + 1):
        await check_public(url)
        try:
            async with client.stream(
                "GET", url, follow_redirects=False, timeout=FETCH_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"},
            ) as response:
                if response.is_redirect and "location" in response.headers:
                    url = urljoin(url, response.headers["location"])
                    continue
                if not response.is_success:
                    raise DocumentError(f"The site answered with error {response.status_code}.")
                kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                # A PDF by its type, or by its first bytes when the site gives a general type.
                maybe_pdf = pdf and (kind == PDF_TYPE or kind in ("", "application/octet-stream", "binary/octet-stream"))
                if kind not in PAGE_TYPES and not maybe_pdf:
                    raise DocumentError(
                        f"This address is not a web page{' or a PDF' if pdf else ''} but {kind or 'an unknown type'}. "
                        "Ask the user to add it with /library add.")
                limit = MAX_PDF_BYTES if maybe_pdf else MAX_PAGE_BYTES
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise DocumentError(
                            f"This is larger than {limit // 1_000_000} MB. Ask the user to add it with /library add.")
                    chunks.append(chunk)
                content = b"".join(chunks)
                if maybe_pdf:
                    if not content.startswith(b"%PDF-"):
                        raise DocumentError("This address is not a web page or a PDF. Ask the user to add it with /library add.")
                    kind = PDF_TYPE
                return str(response.url), content, kind
        except httpx.TimeoutException as error:
            raise DocumentError("The site took too long to answer.") from error
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise DocumentError("The site is not reachable.") from error
    raise DocumentError("The page redirects too often.")


# /library add downloads more than web pages (plan §3.4): one document from each address, and no links on it.
MAX_DOWNLOAD_BYTES = 200_000_000
DOWNLOAD_TIMEOUT_SECONDS = 300.0


@dataclass(frozen=True)
class Download:
    final_url: str
    # The content type without its parameters, and the file name that the site gives or the address ends with.
    content_type: str
    name: str
    path: Path
    bytes: int
    sha256: str


def download_name(url: str, disposition: str) -> str:
    """The file name from Content-Disposition, or the last part of the address, without folders."""
    found = re.search(r"filename\*\s*=\s*[\w-]+'[^']*'([^;]+)", disposition, re.IGNORECASE) or re.search(
        r'filename\s*=\s*"?([^";]+)"?', disposition, re.IGNORECASE)
    name = unquote(found[1]).strip() if found else unquote(urlsplit(url).path.rstrip("/").rpartition("/")[2])
    name = re.sub(r"[^\w.-]+", "_", name.replace("\\", "/").rpartition("/")[2]).strip("._")
    return name[:120] or "download"


async def download(client: httpx.AsyncClient, url: str, target: Path) -> Download:
    """Downloads what is at a public address to target, as fetch_page does, but of any type: at most 15 MB of HTML,
    or 200 MB of anything else. Each redirect is checked again."""
    for _ in range(MAX_REDIRECTS + 1):
        await check_public(url)
        try:
            async with client.stream(
                "GET", url, follow_redirects=False, timeout=httpx.Timeout(FETCH_TIMEOUT_SECONDS, read=DOWNLOAD_TIMEOUT_SECONDS),
                headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
            ) as response:
                if response.is_redirect and "location" in response.headers:
                    url = urljoin(url, response.headers["location"])
                    continue
                if not response.is_success:
                    raise DocumentError(f"The site answered with error {response.status_code}.")
                kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                limit = MAX_PAGE_BYTES if kind in PAGE_TYPES else MAX_DOWNLOAD_BYTES
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > limit:
                    raise DocumentError(f"It is larger than {limit // 1_000_000} MB.")
                sha, size = hashlib.sha256(), 0
                with target.open("wb") as file:
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise DocumentError(f"It is larger than {limit // 1_000_000} MB.")
                        sha.update(chunk)
                        file.write(chunk)
                final = str(response.url)
                return Download(final, kind, download_name(final, response.headers.get("content-disposition", "")),
                                target, size, sha.hexdigest())
        except httpx.TimeoutException as error:
            raise DocumentError("The site took too long to answer.") from error
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise DocumentError("The site is not reachable.") from error
    raise DocumentError("The address redirects too often.")


def name_for(url: str) -> str:
    """A file name for the page, which Docling uses as the name of the document."""
    path = urlsplit(url).path.rstrip("/").rpartition("/")[2] or urlsplit(url).hostname or "page"
    return re.sub(r"[^\w.-]+", "_", path)[:80].removesuffix(".html").removesuffix(".htm") + ".html"


def convert_page(url: str, page: bytes, target: Path) -> dict[str, Any]:
    """Converts a web page with Docling and saves it as DCLX, with the original page inside.

    Returns what the asset remembers of it: its title, and how many texts and tables it has.
    """
    # Docling takes a moment to load, so only when it is needed.
    from docling.datamodel.base_models import DocumentStream, InputFormat
    from docling.document_converter import DocumentConverter

    converter = DocumentConverter(allowed_formats=[InputFormat.HTML])
    try:
        content = main_content(page)
        result = converter.convert(DocumentStream(name=name_for(url), stream=BytesIO(content)), raises_on_error=True)
    except Exception as error:  # Docling has many errors of its own.
        raise DocumentError(f"Docling could not convert this page. {str(error)[:200]}") from error
    document = result.document
    document.save_as_doclang_archive(target, source=page)
    return {"title": page_title(page) or document.name, "texts": len(document.texts), "tables": len(document.tables),
            "pipeline": "simple", "reported": "app"}


# Parts of a page that are not its content: menus, sidebars, and Wikipedia's edit links and lists of languages.
NOT_CONTENT = (
    "script, style, noscript, template, nav, aside, footer, form, [role=navigation], [role=search], "
    "[aria-hidden=true], .mw-editsection, .vector-page-toolbar, .vector-page-titlebar-toc, #p-lang-btn, "
    ".mw-jump-link, .navbox, .metadata, .noprint, #siteSub, #contentSub"
)


def main_content(page: bytes) -> bytes:
    """The part of a page with its content: its <main>, or its only <article>, without menus.

    The whole page is kept in the DCLX file. This only decides what Docling converts.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(page, "lxml")
    articles = soup.find_all("article")
    root = soup.find("main") or soup.find(attrs={"role": "main"}) or (articles[0] if len(articles) == 1 else None) or soup.body
    if root is None:
        return page
    for element in root.select(NOT_CONTENT):
        element.decompose()
    title = soup.title.string if soup.title and soup.title.string else ""
    return f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title></head><body>{root}</body></html>".encode()


def page_title(page: bytes) -> str | None:
    found = re.search(rb"<title[^>]*>(.*?)</title>", page[:200_000], re.IGNORECASE | re.DOTALL)
    if not found:
        return None
    title = html.unescape(found[1].decode("utf-8", "replace")).strip()
    return re.sub(r"\s+", " ", title)[:200] or None


class Library:
    """Reads DCLX files, and keeps the last few in memory."""

    def __init__(self) -> None:
        self.loaded: OrderedDict[Path, Any] = OrderedDict()
        # The text of each, and where in it each item of the document is (read_text).
        self.texts: dict[Path, tuple[str, list[Mark]]] = {}
        self.indexes: OrderedDict[Path, DocumentIndex] = OrderedDict()
        self.known_headings: dict[Path, list[str]] = {}
        self.lock = Lock()

    def document(self, path: Path) -> Any:
        from docling_core.types.doc.document import DoclingDocument

        with self.lock:
            if path in self.loaded:
                self.loaded.move_to_end(path)
                return self.loaded[path]
        try:
            document = DoclingDocument.load_from_doclang_archive(path)
        except Exception as error:  # A damaged or foreign file.
            raise DocumentError("This document could not be read.") from error
        with self.lock:
            self.loaded[path] = document
            while len(self.loaded) > MAX_LOADED:
                self.loaded.popitem(last=False)
        return document

    def text(self, path: Path) -> str:
        """The text, with headings, lists and tables in Markdown, from the title on."""
        return self.marked(path)[0]

    def marked(self, path: Path) -> tuple[str, list["Mark"]]:
        with self.lock:
            cached = self.texts.get(path)
        if cached is None:
            cached = read_text(self.document(path), self.headings(path), self.descriptions(path), self.data(path))
            with self.lock:
                self.texts[path] = cached
                while len(self.texts) > MAX_LOADED:
                    self.texts.pop(next(iter(self.texts)))
        return cached

    def index(self, path: Path) -> DocumentIndex:
        """The exact places in a document (document_index.py). Raises Unreadable."""
        with self.lock:
            if path in self.indexes:
                self.indexes.move_to_end(path)
                return self.indexes[path]
        index = document_index.build(path)
        with self.lock:
            self.indexes[path] = index
            while len(self.indexes) > MAX_LOADED:
                self.indexes.popitem(last=False)
        return index

    def elements(self, path: Path, start: int, end: int) -> list[Element]:
        """The elements that a part of the text (Library.text) comes from, in their order. None when the text can be
        read but its markup can't be indexed: the text is worth more than its places."""
        try:
            index = self.index(path)
        except Unreadable:
            return []
        document, found = self.document(path), {}
        for mark in self.marked(path)[1]:
            if mark.start < end and mark.end > start:
                for reference in mark.items:
                    for element in elements_of(document, index, reference):
                        found[element.order] = element
        return [found[order] for order in sorted(found)]

    def contents(self, path: Path) -> list[dict[str, Any]]:
        """All headings as a tree (contents.py), or none when the markup can't be indexed: the text can still be read."""
        try:
            return contents(self.index(path))
        except Unreadable:
            return []

    def section(self, path: Path, number: Any, longest: int = MAX_SECTION) -> dict[str, Any]:
        """The text of a heading, by its number in the contents, with all that is below it: up to the next heading that
        is not. As in Library.text, or from the markup for what that leaves out, such as a cover before the title."""
        index = self.index(path)
        headings = index.headings()
        if type(number) is not int or not 1 <= number <= len(headings):
            raise DocumentError(f"There is no heading {str(number)[:20]}. This document has {len(headings)} headings.")
        heading = headings[number - 1]
        after = next((each for each in headings[number:] if (each.level or 1) <= (heading.level or 1)), None)
        text, marks = self.marked(path)
        starts = {reference: mark.start for mark in reversed(marks) for reference in mark.items}
        start, end = starts.get(heading.item), starts.get(after.item) if after else len(text)
        if start is not None and end is not None and start < end:
            said = text[start:end].strip()
        else:
            until = after.order if after else len(index.elements) + 1
            said = "\n".join(element.text for element in index.elements[heading.order - 1:until - 1] if element.body and element.text)
        found = contents(index)[number - 1]
        return {**found, "text": said[:longest], "characters": len(said), "title": found["text"]}

    def headings(self, path: Path) -> list[str]:
        with self.lock:
            cached = self.known_headings.get(path)
        if cached is None:
            cached = source_headings(path)
            with self.lock:
                self.known_headings[path] = cached
        return cached

    def outline(self, path: Path) -> list[str]:
        from docling_core.types.doc.document import SectionHeaderItem

        document = self.document(path)
        headings = []
        for item, _ in document.iterate_items():
            if isinstance(item, SectionHeaderItem) and (text := heading_words(document, item, self.headings(path))[0]):
                headings.append("  " * max(0, item.level - 1) + text)
        return headings[:MAX_OUTLINE]

    def descriptions(self, path: Path) -> dict[tuple[str, int], str]:
        """What the file says about its pictures and tables, by kind and number, such as ("table", 2). From the markup, as
        Docling leaves out those of tables. Most files have none, and are not indexed for it."""
        try:
            with self.lock:
                known = path in self.indexes
            if not known and b"<description" not in read_dclx(path).xml_bytes():
                return {}
            found: dict[tuple[str, int], str] = {}
            for element in self.index(path).elements:
                if element.description and element.number:
                    found.setdefault((element.kind, element.number), " ".join(element.description.split()))
            return found
        except Unreadable:
            return {}

    def data(self, path: Path) -> dict[int, list[list[str]]]:
        """What was measured in pictures, such as the numbers of a chart or the places on a map (picture_tools.py), by the
        number of the picture: rows of text, the header first. Most files have none, and are not indexed for it."""
        try:
            with self.lock:
                known = path in self.indexes
            if not known and b"<tabular" not in read_dclx(path).xml_bytes():
                return {}
            return {element.number: json.loads(element.data) for element in self.index(path).elements
                    if element.kind == "picture" and element.number and element.data}
        except Unreadable:
            return {}

    def image(self, path: Path, number: int) -> Any:
        """The image of a picture as it is in the file, with all its pixels."""
        return self.with_image(path, number)[1].get_image(self.document(path))

    def with_image(self, path: Path, number: int) -> tuple[Any, Any]:
        document = self.document(path)
        count = len(document.pictures)
        if not 1 <= number <= count:
            raise DocumentError(f"There is no picture {number}. This document has {count} pictures.")
        picture = document.pictures[number - 1]
        if not has_image(picture):
            raise DocumentError(f"Picture {number} has no image in this document.")
        return document, picture

    def picture(self, path: Path, number: int) -> dict[str, Any]:
        """Picture number (from 1, as in the [Picture N] lines of the text) as a data URL, with its page and caption, and
        what was measured in it."""
        document, picture = self.with_image(path, number)
        data = self.data(path).get(number)
        return {
            **({"data": data} if data else {}),
            "page": page_of(picture), "caption": clean(picture.caption_text(document) or ""),
            **said_of(self.descriptions(path), "picture", number),
            **picture_data(picture.get_image(document)),
        }

    def tables(self, path: Path) -> list[dict[str, Any]]:
        """Each table with its number, size, caption and first row, so that the right one can be chosen."""
        document, described = self.document(path), self.descriptions(path)
        found = []
        for number, table in enumerate(document.tables, 1):
            rows = table_rows(document, table)
            found.append({
                "table": number, "page": page_of(table), "rows": max(0, len(rows) - 1), "columns": len(rows[0]) if rows else 0,
                "caption": clean(table.caption_text(document) or "")[:200] or None,
                "header": rows[0] if rows else [], **said_of(described, "table", number),
            })
        return found

    def pictures(self, path: Path) -> list[dict[str, Any]]:
        """The pictures with an image, each with its number (as read_document numbers them), page, caption and description."""
        document, described = self.document(path), self.descriptions(path)
        return [{"picture": number, "page": page_of(picture), "caption": clean(picture.caption_text(document) or "")[:300] or None,
                 "labels": picture_labels(picture), **said_of(described, "picture", number)}
                for number, picture in enumerate(document.pictures, 1) if has_image(picture)]

    def table(self, path: Path, number: int) -> list[list[str]]:
        """The rows of a table, the first one being its header."""
        document = self.document(path)
        if not 1 <= number <= len(document.tables):
            raise DocumentError(f"There is no table {number}. This document has {len(document.tables)} tables.")
        return table_rows(document, document.tables[number - 1])


def said_of(described: dict[tuple[str, int], str], kind: str, number: int) -> dict[str, str]:
    """The description of a picture or a table, when it has one."""
    return {"description": described[kind, number]} if (kind, number) in described else {}


def elements_of(document: Any, index: DocumentIndex, reference: str) -> list[Element]:
    """The elements that became an item, or that became the item which it is in, such as the text of a bold word."""
    from docling_core.types.doc.document import RefItem

    while reference.startswith("#/") and reference != "#/body":
        if reference in index.by_item:
            return index.by_item[reference]
        parent = RefItem(cref=reference).resolve(document).parent
        if parent is None:
            break
        reference = parent.cref
    return []


def clean(text: str) -> str:
    """Text without footnote marks such as [3], and with single spaces."""
    text = re.sub(r"\s+", " ", FOOTNOTE.sub("", text))
    return re.sub(r"\( ", "(", re.sub(r" ([,.;:!?)])", r"\1", text)).strip()


def inline_words(document: Any, item: Any) -> tuple[str, list[Any]]:
    """The text of an item, and the items that hold it.

    Headings and list items from web pages can keep their words in an inline group, their first child.
    What follows a heading is below it too, so only that group belongs to its text.
    """
    from docling_core.types.doc.document import InlineGroup

    if getattr(item, "text", ""):
        return clean(item.text), []
    if isinstance(item, InlineGroup):
        group = item
    else:
        first = item.children[0].resolve(document) if item.children else None
        if not isinstance(first, InlineGroup):
            return "", []
        group = first
    parts = [part for part, _ in document.iterate_items(root=group, with_groups=True)]
    return clean(" ".join(part.text for part in parts if getattr(part, "text", ""))), parts


def text_of(document: Any, item: Any) -> str:
    return inline_words(document, item)[0]


def heading_words(document: Any, item: Any, known: list[str]) -> tuple[str, str, list[Any]]:
    """A heading, and the text that DocLang 0.12 put inside it, such as a "See also" note below it.

    known has the headings of the original page, longest first. Where one starts the text, that is the heading.
    """
    text, parts = inline_words(document, item)
    heading = next((name for name in known if text.casefold().startswith(name.casefold())), None)
    if not heading:
        return text, "", parts
    return text[:len(heading)], text[len(heading):].strip(), parts


def source_headings(path: Path) -> list[str]:
    """The headings of the original page in a DCLX file, longest first."""
    from bs4 import BeautifulSoup

    try:
        dclx = read_dclx(path)
        original = dclx.source_info()
        page = part_bytes(dclx, original["part_path"], MAX_SOURCE_PAGE_BYTES) if original and original["mimetype"] in PAGE_TYPES else b""
    except (Unreadable, ValueError, RuntimeError):
        return []
    if not page:
        return []
    soup = BeautifulSoup(main_content(page), "lxml")
    names = {clean(heading.get_text(" ")) for heading in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])}
    return sorted((name for name in names if name), key=len, reverse=True)


def has_image(picture: Any) -> bool:
    """Only an image inside the DCLX: a picture that points to an address is never fetched."""
    return picture.image is not None and str(picture.image.uri).startswith("data:")


def picture_labels(picture: Any) -> list[str]:
    """What the converter's picture classifier says a picture is, such as ['logo'] or ['flow_chart'], the likeliest
    first. Only classes with a confidence of at least a half."""
    classification = getattr(getattr(picture, "meta", None), "classification", None)
    predictions = getattr(classification, "predictions", None) or []
    ranked = sorted(predictions, key=lambda item: -(item.confidence or 0))
    return [item.class_name for item in ranked if (item.confidence or 0) >= 0.5][:3]


def page_of(picture: Any) -> int | None:
    return picture.prov[0].page_no if picture.prov else None


def picture_data(image: Any) -> dict[str, Any]:
    """An image as a PNG data URL, smaller if needed, or a JPEG if the PNG is large, such as a photo."""
    if image is None:
        raise DocumentError("The image of this picture could not be read.")
    image = image.copy()
    image.thumbnail((MAX_PICTURE_SIDE, MAX_PICTURE_SIDE))
    output = BytesIO()
    image.save(output, "PNG", optimize=True)
    kind = "png"
    if output.tell() > MAX_PICTURE_PNG_BYTES:
        output = BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=85)
        kind = "jpeg"
    data = base64.b64encode(output.getvalue()).decode()
    return {"width": image.width, "height": image.height, "image": f"data:image/{kind};base64,{data}"}


def picture_line(document: Any, number: int, picture: Any) -> str:
    """Where a picture is in the text, with its number for read_document, its page and its caption."""
    page, caption = page_of(picture), clean(picture.caption_text(document) or "")
    return f"[Picture {number}{f', page {page}' if page else ''}{f': {caption}' if caption else ''}]"


def data_line(number: int, rows: list[list[str]]) -> str:
    """That a picture has data: which, and not all of it, as a chart can have a thousand rows."""
    return f"[Data of picture {number}, measured in the image: {len(rows) - 1:,} {'row' if len(rows) == 2 else 'rows'} with {', '.join(rows[0])[:300]}]"


@dataclass(frozen=True)
class Mark:
    """Where in the text of read_text items of the document are, by their references, such as #/texts/12."""
    start: int
    end: int
    items: tuple[str, ...]


def plain_text(document: Any, known: list[str] = ()) -> str:
    return read_text(document, known)[0]


def read_text(document: Any, known: list[str] = (), described: dict[tuple[str, int], str] | None = None,
              measured: dict[int, list[list[str]]] | None = None) -> tuple[str, list[Mark]]:
    """The text of a document for a model to read: headings as #, lists as -, and tables as rows with |. And where
    each item is in it. described: what the file says about its pictures and tables (Library.descriptions), and measured: the
    data of its pictures (Library.data), in lines of their own that say so: they are no words of the document.

    Docling's Markdown pads each table cell with spaces, which makes a page with large tables ten times longer.
    """
    from docling_core.types.doc.document import (
        InlineGroup, ListItem, PictureItem, SectionHeaderItem, TableItem, TextItem, TitleItem,
    )

    described = described or {}
    table_numbers = {table.self_ref: number for number, table in enumerate(document.tables, 1)}
    has_title = any(isinstance(item, TitleItem) for item in document.texts)
    started = not has_title
    done: set[str] = set()
    # Pictures with an image are a line with their number, page and caption. Their captions are not repeated.
    numbers = {picture.self_ref: number for number, picture in enumerate(document.pictures, 1) if has_image(picture)}
    done.update(caption.cref for picture in document.pictures if picture.self_ref in numbers for caption in picture.captions)
    lines: list[str] = []
    # The places of the items: the number of the line, the start and the end in that line, and the items.
    places: list[tuple[int, int, int, tuple[str, ...]]] = []
    # DocLang 0.12 keeps no paragraphs: their words and links come back as loose texts, one after another.
    # They are joined until the next heading, list, table or picture.
    loose: list[tuple[str, str]] = []

    def add(new: list[str], *items: Any) -> None:
        """Lines of one item. The empty ones around it are not its text."""
        for line in new:
            if line and items:
                places.append((len(lines), 0, len(line), tuple(item.self_ref for item in items)))
            lines.append(line)

    def flush() -> None:
        if loose:
            line, position = clean(" ".join(text for text, _ in loose)), 0
            for text, reference in loose:
                found = line.find(text, position)
                # clean() can change where two texts meet. Then the place is the rest of the line.
                start, end = (found, found + len(text)) if found >= 0 else (position, len(line))
                places.append((len(lines), start, end, (reference,)))
                position = end if found >= 0 else position
            lines.append(line)
            loose.clear()

    for item, _ in document.iterate_items(with_groups=True):
        if item.self_ref in done:
            continue
        if isinstance(item, TableItem):
            done.update(child.self_ref for child, _ in document.iterate_items(root=item, with_groups=True))
        if isinstance(item, TitleItem):
            started = True
        if not started:
            continue
        is_loose = type(item) is TextItem and str(item.label) in ("text", "DocItemLabel.TEXT") and not item.children
        if not is_loose:
            flush()
        if isinstance(item, PictureItem):
            if item.self_ref in numbers:
                about = described.get(("picture", numbers[item.self_ref]))
                add(["", picture_line(document, numbers[item.self_ref], item), *([f"[Description of picture {numbers[item.self_ref]}: {about}]"] if about else []),
                     *([data_line(numbers[item.self_ref], measured[numbers[item.self_ref]])] if measured and numbers[item.self_ref] in measured else []),
                     ""], item)
            continue
        if is_loose:
            if text := clean(item.text):
                loose.append((text, item.self_ref))
        elif isinstance(item, TableItem):
            rows = table_rows(document, item)
            caption = clean(item.caption_text(document) or "")
            about = described.get(("table", table_numbers.get(item.self_ref, 0)))
            add(["", *([f"Table: {caption}"] if caption else []), *([f"[Description of table {table_numbers[item.self_ref]}: {about}]"] if about else []), *(" | ".join(row) for row in rows), ""], item)
        elif isinstance(item, (SectionHeaderItem, TitleItem)):
            text, rest, parts = heading_words(document, item, known)
            done.update(part.self_ref for part in parts)
            level = 1 if isinstance(item, TitleItem) else min(6, item.level + 1)
            if text:
                add(["", "#" * level + " " + text, *([rest] if rest else [])], item)
        elif isinstance(item, (ListItem, InlineGroup, TextItem)):
            text, parts = inline_words(document, item)
            done.update(part.self_ref for part in parts)
            if not text:
                continue
            add([f"- {text}" if isinstance(item, ListItem) else text], item)
    flush()
    return joined(lines, places)


def joined(lines: list[str], places: list[tuple[int, int, int, tuple[str, ...]]]) -> tuple[str, list[Mark]]:
    """The lines as one text, with at most one empty line in a row, and the places in that text."""
    starts, size = [], 0
    for line in lines:
        starts.append(size)
        size += len(line) + 1
    whole = "\n".join(lines)
    # What is left out: for each cut, where it ends and how much was left out up to there.
    ends, removed, pieces, position, total = [0], [0], [], 0, 0
    for match in re.finditer(r"\n{3,}", whole):
        pieces.append(whole[position:match.start()] + "\n\n")
        position = match.end()
        total += len(match[0]) - 2
        ends.append(position)
        removed.append(total)
    pieces.append(whole[position:])
    text = "".join(pieces)
    before = len(text) - len(text.lstrip())
    text = text.strip()

    def moved(place: int) -> int:
        return min(len(text), max(0, place - removed[bisect_right(ends, place) - 1] - before))

    return text, [Mark(moved(starts[line] + start), moved(starts[line] + end), items) for line, start, end, items in places]


def table_rows(document: Any, table: Any) -> list[list[str]]:
    """The cells of a table, row by row. Cells that span rows or columns repeat in each."""
    return [[clean(cell.text) for cell in row] for row in table.data.grid]


def passages(text: str, wanted: str, size: int = 700) -> list[tuple[str, int, int]]:
    """Short parts of the text around each place where a word appears, each with its start and end in the text."""
    found = []
    for match in re.finditer(re.escape(wanted), text, re.IGNORECASE):
        start = max(0, match.start() - size // 2)
        if found and start < found[-1][1]:
            continue
        found.append((start, min(len(text), start + size)))
        if len(found) == MAX_FOUND_PASSAGES:
            break
    return [(("…" if start else "") + text[start:end] + ("…" if end < len(text) else ""), start, end) for start, end in found]


MAX_VIEW_BYTES = 200_000_000
# A thumbnail fits in this box (twice the size that the Library shows, for sharp screens), from a page image of at
# most this many bytes.
THUMBNAIL_BOX = (96, 128)
MAX_PAGE_IMAGE_BYTES = 50_000_000


def page_thumbnail(path: Path) -> bytes | None:
    """A small WebP picture of the first page image in a DCLX file, or None if it has no page images."""
    from PIL import Image

    try:
        dclx = read_dclx(path)
        # By their numbers: page 2 comes before page 10.
        pages = dclx.page_images()
        if not pages or dclx.part_info(pages[0])["size"] > MAX_PAGE_IMAGE_BYTES:
            return None
        data = part_bytes(dclx, pages[0], MAX_PAGE_IMAGE_BYTES)
        with Image.open(BytesIO(data)) as image:
            image.thumbnail(THUMBNAIL_BOX)
            output = BytesIO()
            image.convert("RGB").save(output, "WEBP", quality=80)
        return output.getvalue()
    except (Unreadable, OSError, ValueError, Image.DecompressionBombError) as error:
        raise DocumentError("The first page of this document could not be read.") from error


def archive_for_viewer(path: Path) -> tuple[bytes, int]:
    """A DCLX file for the DocLang viewer, and how many page images it has, which decides how it is shown."""
    if path.stat().st_size > MAX_VIEW_BYTES:
        raise DocumentError(f"This document is larger than {MAX_VIEW_BYTES // 1_000_000} MB, too large to show.")
    try:
        pages = len(read_dclx(path).page_images())
    except Unreadable as error:
        raise DocumentError("This document could not be read.") from error
    return path.read_bytes(), pages
