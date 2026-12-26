"""Lists that come in pages, read with an index (keyset paging), so that a page is as fast with 20,000 items as with 20.

A cursor holds the list it belongs to, the sort key of the last item it showed, and the revision of the list when
its first page was read. When the revision changed, the next page says so: the view keeps what it shows, and offers
to refresh.
"""

import base64
import json
from typing import Any

from earth_explorer.settings import AppError

PAGE_SIZE = 50
MAX_PAGE_SIZE = 100


def revision_of(db: Any, list_name: str) -> str:
    """The revision of a list: a counter in list_revisions, so that it costs the same with any history (Astra S2)."""
    row = db.execute("SELECT revision FROM list_revisions WHERE list = ?", (list_name,)).fetchone()
    return str(row[0] if row else 0)


def raise_revision(db: Any, list_name: str) -> None:
    """In the transaction of a change of the list."""
    db.execute(
        "INSERT INTO list_revisions VALUES (?, 1) ON CONFLICT (list) DO UPDATE SET revision = revision + 1",
        (list_name,),
    )


def page_size(limit: Any) -> int:
    if limit is None:
        return PAGE_SIZE
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise AppError(f"A page has 1 to {MAX_PAGE_SIZE} items.")
    return limit


def encode(list_name: str, last: list[Any], revision: str) -> str:
    text = json.dumps({"list": list_name, "last": last, "revision": revision}, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


# The longest value of a sort key in a cursor: a time, an id or a file name is much shorter.
MAX_KEY_LENGTH = 500


def decode(cursor: Any, list_name: str, key: tuple[str, ...]) -> dict[str, Any] | None:
    """The cursor of the next page, or None for the first page. Its last item has one text for each column of key."""
    if cursor in (None, ""):
        return None
    try:
        found = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        last = found["last"]
        if (found["list"] == list_name and isinstance(found["revision"], str) and isinstance(last, list)
                and len(last) == len(key)
                and all(isinstance(value, str) and 0 < len(value) <= MAX_KEY_LENGTH for value in last)):
            return found
    except (TypeError, ValueError, KeyError):
        pass
    raise AppError("This list is out of date. Refresh it.")


def page(
    rows: list[Any], size: int, list_name: str, key: tuple[str, ...], revision: str, after: dict[str, Any] | None,
) -> dict[str, Any]:
    """What a page says about itself. rows has one row more than the page, if there is a next page."""
    first_revision = after["revision"] if after else revision
    more = len(rows) > size
    return {
        "has_more": more,
        "next_cursor": encode(list_name, [rows[size - 1][name] for name in key], first_revision) if more else None,
        "changed": first_revision != revision,
    }
