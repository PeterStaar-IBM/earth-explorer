"""Compares how two versions of the app, or of its packages, read the documents of a library: every element with its text, path,
numbers, cells and section, the original, the page images, and the text for a model. It only reads the library.

  uv run --project src/backend --no-sync python src/scripts/check-doclang.py --save before.json
  ... change the code or the packages ...
  uv run --project src/backend --no-sync python src/scripts/check-doclang.py --compare before.json

The file has digests, sizes and element paths, and no text of the documents.
"""

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "backend"))

# What of an element is compared one by one, to name what differs.
PARTS = ("kind", "text", "page", "last_page", "section", "body", "inside", "level", "marker", "number", "item", "cells", "image", "description", "label")


def short(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, default=str).encode()).hexdigest()[:12]


def image_of(image: Any) -> list[Any]:
    """Also as the app gave it before 2027: the digest, the width and the height."""
    return list(image) if isinstance(image, tuple) else [image.sha256, image.width, image.height]


def read(path: Path) -> dict[str, Any]:
    """What the app reads of one file. An error is a result too: it must stay the same one."""
    from earth_explorer import converter, document_index
    from earth_explorer.documents import Library, archive_for_viewer, page_thumbnail

    def tried(call: Any) -> Any:
        try:
            return call()
        except Exception as error:  # noqa: BLE001
            return f"{type(error).__name__}: {error}"

    started = time.perf_counter()
    index = tried(lambda: document_index.build(path))
    found: dict[str, Any] = {"seconds": time.perf_counter() - started}
    if isinstance(index, str):
        return {**found, "index": index}
    rows = [asdict(element) for element in index.elements]
    library = Library()
    return {
        **found, "index": [index.doclang, index.pages, index.unread, index.sha256], "paths": [row["path"] for row in rows],
        "elements": {part: [short(row[part]) for row in rows] for part in PARTS}, "digests": short([element.digest for element in index.elements]),
        "original": tried(lambda: list(converter.original_in(path))), "pages": tried(lambda: archive_for_viewer(path)[1]),
        "thumbnail": tried(lambda: short(hashlib.sha256(page_thumbnail(path) or b"").hexdigest())),
        "images": short([tried(lambda: image_of(document_index.read_image(path, element))) for element in index.elements if element.kind == "picture"]),
        "text": tried(lambda: short(library.text(path))),
        "said": tried(lambda: short(sorted((str(key), value) for key, value in library.descriptions(path).items()))),
    }


def differences(name: str, old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    found = [f"{name}: {key}" for key in sorted({*old, *new} - {"seconds", "elements", "paths"}) if old.get(key) != new.get(key)]
    if old.get("paths") != new.get("paths"):
        return [*found, f"{name}: other elements ({len(old.get('paths') or [])} before, {len(new.get('paths') or [])} now)"]
    for part in PARTS if "elements" in old else ():
        if places := [path for path, one, other in zip(old["paths"], old["elements"][part], new["elements"][part]) if one != other]:
            found.append(f"{name}: {part} of {len(places)} elements, first {places[0]}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", type=Path, default=ROOT / ".local" / "assets", help="the folder with the DCLX files")
    parser.add_argument("--workers", type=int, default=6)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--save", type=Path, metavar="FILE")
    what.add_argument("--compare", type=Path, metavar="FILE")
    chosen = parser.parse_args()
    paths = sorted(chosen.library.rglob("*.dclx"))
    with ProcessPoolExecutor(chosen.workers) as pool:
        now = dict(zip((str(path.relative_to(chosen.library)) for path in paths), pool.map(read, paths)))
    seconds = sorted(each["seconds"] for each in now.values())
    if seconds:
        print(f"{len(now)} files. The index takes {seconds[len(seconds) // 2]:.3f} s (median), {seconds[-1]:.3f} s at most, {sum(seconds):.1f} s in all.")
    if chosen.save:
        chosen.save.write_text(json.dumps(now))
        return 0
    before = json.loads(chosen.compare.read_text())
    same = [name for name in now if name in before]
    found = [line for name in same for line in differences(name, before[name], json.loads(json.dumps(now[name])))]
    print(*found, f"{len(same)} files compared, {len(found)} differences.", sep="\n")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
