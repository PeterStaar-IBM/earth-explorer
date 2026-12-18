"""Datasets that are stored once, and that any session can use.

Each asset has a folder with an asset.json, and a folder for each version. A version never changes.
"""

import gzip
import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

import duckdb

from backend.settings import ROOT, AppError
from backend.tables import describe_table, read_items, read_rows

MAX_PAGE_ROWS = 500
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The start of the UUID is enough, and is easier to repeat for a model.
REFERENCE = re.compile(r"([0-9a-f]{8})_v([1-9]\d{0,5})")


def assets_directory() -> Path:
    return Path(os.environ.get("EARTH_EXPLORER_ASSETS_DIR") or ROOT / "assets")


def timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def age_of(created: str) -> timedelta:
    return datetime.now(UTC) - datetime.fromisoformat(created)


def age_text(created: str) -> str:
    minutes = int(age_of(created).total_seconds() // 60)
    for size, unit in ((1440, "day"), (60, "hour"), (1, "minute")):
        if minutes >= size:
            count = minutes // size
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


def reference(asset: dict[str, Any], version: dict[str, Any]) -> str:
    return f"{asset['id'][:8]}_v{version['number']}"


class AssetStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or assets_directory()
        self.lock = RLock()

    @contextmanager
    def new_folder(self) -> Iterator[Path]:
        """A folder that gets its final name when it is complete, so that nobody reads half of it."""
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder = Path(tempfile.mkdtemp(prefix=".new-", dir=self.directory))
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def read(self, identifier: str) -> dict[str, Any] | None:
        try:
            asset = json.loads((self.directory / identifier / "asset.json").read_text(encoding="utf-8"))
            return asset if asset["id"] == identifier and asset["versions"] else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, asset: dict[str, Any], folder: Path) -> None:
        temporary = folder / ".asset.json"
        temporary.write_text(json.dumps(asset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, folder / "asset.json")

    def all(self) -> list[dict[str, Any]]:
        """All assets, with the one that changed last first."""
        try:
            names = [path.name for path in self.directory.iterdir() if UUID.fullmatch(path.name)]
        except FileNotFoundError:
            return []
        found = [asset for name in names if (asset := self.read(name))]
        return sorted(found, key=lambda asset: asset["versions"][-1]["created"], reverse=True)

    def find(self, key: str) -> dict[str, Any] | None:
        """The asset with the results of a search."""
        return next((asset for asset in self.all() if asset["origin"].get("key") == key), None)

    def add(
        self, title: str, origin: dict[str, Any], license_text: str, write: Callable[[Path], Any], *,
        areas: list[dict[str, Any]], details: dict[str, Any], replaces: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Saves a table as a new asset, or as a new version of one.

        That is the asset to replace, or else the one with the results of the same search.
        """
        with self.lock, self.new_folder() as temporary:
            asset = self.read(replaces) if replaces else self.find(origin["key"]) if "key" in origin else None
            number = asset["last_version"] + 1 if asset else 1
            created = timestamp()
            folder = temporary / f"v{number}"
            folder.mkdir()
            write(folder / "data.parquet")
            rows, columns = describe_table(folder / "data.parquet")
            (folder / "areas.json.gz").write_bytes(gzip.compress(json.dumps(areas).encode()))
            version = {
                "number": number, "created": created, "rows": rows,
                "bytes": sum(path.stat().st_size for path in folder.iterdir()), "columns": columns, **details,
            }
            if asset:
                target = self.directory / asset["id"] / folder.name
                if target.exists():
                    # Left behind when the app stopped before asset.json was saved.
                    target.rename(self.trash_folder(f"{asset['id']}_{folder.name}"))
                folder.rename(target)
                asset.update(last_version=number, versions=[*asset["versions"], version])
                self.save(asset, self.directory / asset["id"])
                return asset, version
            identifier = str(uuid4())
            while any(self.directory.glob(f"{identifier[:8]}*")):
                identifier = str(uuid4())
            asset = {
                "id": identifier, "kind": "structured", "title": title, "created": created,
                "origin": origin, "license": license_text, "last_version": number, "versions": [version],
            }
            self.save(asset, temporary)
            temporary.rename(self.directory / identifier)
            return asset, version

    def resolve(self, wanted: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """The asset and version that a reference such as 3f0c1a2b_v1 means."""
        match = REFERENCE.fullmatch(wanted)
        for folder in self.directory.glob(f"{match[1]}-*") if match else ():
            asset = self.read(folder.name)
            for version in asset["versions"] if asset else ():
                if version["number"] == int(match[2]):
                    return asset, version
        return None

    def table_path(self, asset: dict[str, Any], version: dict[str, Any]) -> Path:
        return self.directory / asset["id"] / f"v{version['number']}" / "data.parquet"

    def load(
        self, asset: dict[str, Any], version: dict[str, Any], condition: str | None = None, values: tuple[Any, ...] = (),
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """What the map needs: the name, position and link of each row, and the areas. The condition chooses rows."""
        path = self.table_path(asset, version)
        try:
            areas = json.loads(gzip.decompress(path.with_name("areas.json.gz").read_bytes()))
            return read_items(path, version["columns"], condition, values), areas
        except (OSError, EOFError, ValueError, duckdb.Error) as error:
            raise AppError(f"The dataset “{asset['title']}” could not be read.") from error

    def page(self, wanted: Any, offset: Any, limit: Any, sort: Any, descending: Any) -> dict[str, Any]:
        """Some rows of a table, to read in the app."""
        found = self.resolve(wanted) if isinstance(wanted, str) else None
        if not found:
            raise AppError("This dataset no longer exists.")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_PAGE_ROWS:
            raise AppError("This part of the table does not exist.")
        asset, version = found
        columns = [column["name"] for column in version["columns"]]
        try:
            rows = read_rows(self.table_path(asset, version), columns, offset, limit, sort, descending is True)
        except (OSError, duckdb.Error) as error:
            raise AppError(f"The dataset “{asset['title']}” could not be read.") from error
        return {"columns": version["columns"], "rows": rows, "total": version["rows"]}

    def trash_folder(self, name: str) -> Path:
        """A new folder in the trash. Nothing in the trash is ever deleted by the app."""
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        for number in count(1):
            folder = self.directory / "trash" / f"{stamp}{f'_{number}' if number > 1 else ''}" / name
            if not folder.parent.exists():
                folder.parent.mkdir(parents=True, mode=0o700)
                return folder
        raise AssertionError

    def move_to_trash(self, identifier: Any, number: Any) -> None:
        """Moves one version to the trash, or the whole asset with its last version.

        Either way, the trash gets a complete asset folder, which can be moved back.
        """
        with self.lock:
            asset = self.read(identifier) if isinstance(identifier, str) and UUID.fullmatch(identifier) else None
            left = [version for version in asset["versions"] if version["number"] != number] if asset else []
            if not asset or len(left) == len(asset["versions"]):
                raise AppError("This dataset no longer exists.")
            folder = self.directory / identifier
            try:
                target = self.trash_folder(identifier)
                if left:
                    target.mkdir()
                    moved = [version for version in asset["versions"] if version["number"] == number]
                    self.save({**asset, "versions": moved}, target)
                    self.save({**asset, "versions": left}, folder)
                    (folder / f"v{number}").rename(target / f"v{number}")
                else:
                    folder.rename(target)
            except OSError as error:
                raise AppError("This dataset could not be moved to the trash.") from error

    def overview(self) -> dict[str, Any]:
        assets = [
            {**asset, "versions": [{**version, "reference": reference(asset, version)} for version in asset["versions"]]}
            for asset in self.all()
        ]
        return {"directory": str(self.directory), "assets": assets}
