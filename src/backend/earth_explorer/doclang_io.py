"""The one place where the app opens DocLang archives (DCLX) with DocLang's native engine: with the limits of the app, and with
the app's own errors.

DocLang is imported when a file is opened, and not when the backend starts.
"""

import importlib.util
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

from earth_explorer.settings import AppError

MISSING = "DocLang's native engine is not installed. Close Earth Explorer and run npm run setup."


def check_engine() -> None:
    """Says at the start of the backend, and not at the first document, that the engine is missing: the doclang 0.12.0 on
    PyPI doesn't have it, and neither has an environment from before. It looks for the file, which is faster than the import."""
    found = importlib.util.find_spec("doclang")
    if not found or not any(
            (Path(folder) / f"_native{suffix}").is_file() for folder in found.submodule_search_locations or () for suffix in EXTENSION_SUFFIXES):
        raise AppError(MISSING)
