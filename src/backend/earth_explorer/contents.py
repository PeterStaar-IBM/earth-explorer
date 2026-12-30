"""The contents of a document: all its headings as a tree, with their pages (plan of the analysis jobs, §6.3).

They are made from the headings of the version's own file each time it is opened, and never saved. So they are right
after a repair, and again after its undo. A printed table of contents is text of the document, and stays as it is.

Levels are those of DocLang: 1 is the title of the document, and its highest sections have level 2.
"""

from collections.abc import Sequence
from typing import Any

from earth_explorer.document_index import DocumentIndex

# Of a page of the contents, for a model.
PAGE_HEADINGS = 200
LONGEST = 300


def parents(levels: Sequence[int]) -> list[int | None]:
    """For each heading the one that it is under, as positions: the nearest before it with a higher level."""
    found: list[int | None] = []
    open_ones: list[int] = []
    for place, level in enumerate(levels):
        while open_ones and levels[open_ones[-1]] >= level:
            open_ones.pop()
        found.append(open_ones[-1] if open_ones else None)
        open_ones.append(place)
    return found


def contents(index: DocumentIndex) -> list[dict[str, Any]]:
    """Every heading of the running text in its order, with its number from 1 and the number of the one above it."""
    headings = index.headings()
    above = parents([heading.level or 1 for heading in headings])
    return [{
        "heading": number, "place": heading.handle, "text": " ".join(heading.text.split())[:LONGEST], "level": heading.level or 1,
        "page": heading.page, "parent": None if parent is None else parent + 1,
    } for number, (heading, parent) in enumerate(zip(headings, above), 1)]


def jumps(levels: Sequence[int]) -> set[int]:
    """The positions of headings that are more than one level below the heading before them."""
    return {place for place, level in enumerate(levels) if place and level > levels[place - 1] + 1}


def lines(found: Sequence[dict[str, Any]]) -> list[str]:
    """The contents as lines for a model, such as "  e40 p12 3.1 Data"."""
    return [f"{'  ' * (each['level'] - 1)}{each['place']} p{each['page']} {each['text']}" for each in found]
