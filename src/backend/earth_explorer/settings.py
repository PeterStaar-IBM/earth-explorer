"""Settings files that people can edit by hand, and that the app can change without losing comments."""

import os
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any

import httpx
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

# The repository: src/backend/earth_explorer/settings.py is three folders below it.
ROOT = Path(__file__).resolve().parents[3]


class AppError(Exception):
    """A problem to show to the user."""


def parse_url(value: str) -> str | None:
    """Returns a clean web address, or None if it is not valid."""
    try:
        url = httpx.URL(value.strip().rstrip("/"))
    except httpx.InvalidURL:
        return None
    return str(url) if url.scheme in ("http", "https") and url.host and not url.userinfo else None


def read_yaml(path: Path) -> tuple[str, dict[str, Any]]:
    """Returns the file's text and its parsed content, which remembers comments."""
    try:
        text = path.read_text(encoding="utf-8")
        document = YAML().load(text)
    except FileNotFoundError:
        return "", {}
    except (OSError, UnicodeDecodeError) as error:
        raise AppError(f"Could not read {path.name}.") from error
    except YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = f" near line {mark.line + 1}" if mark else ""
        raise AppError(f"{path.name} is not valid YAML{line}.") from error
    if document is None:
        return text, {}
    if not isinstance(document, dict):
        raise AppError(f"{path.name} needs settings such as name: value.")
    return text, document


def write_yaml(path: Path, text: str, document: dict[str, Any]) -> None:
    yaml = YAML()
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 4096
    output = StringIO()
    yaml.dump(document, output)
    content = output.getvalue()
    if text.strip() and not isinstance(document, CommentedMap):
        # The file only had comments, which the parsed document doesn't include.
        content = f"{text.rstrip()}\n\n{content}"

    # Replace the file in one step. Temporary files are private, which suits API keys.
    path = path.resolve()
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=f".{path.stem}-", delete=False
        ) as file:
            temporary = file.name
            file.write(content)
        os.replace(temporary, path)
    except OSError as error:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
        raise AppError(f"Could not save {path.name}.") from error
