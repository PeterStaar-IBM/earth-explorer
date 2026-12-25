"""Where the app keeps its data: one folder, its home.

The home is .local/ in the repository, or the absolute path in EARTH_EXPLORER_HOME. This is the only module that
knows the folders in it. Everything in the home is private to you: folders 700, files 600.
"""

import fcntl
import os
import time
from pathlib import Path
from typing import IO

from earth_explorer.settings import ROOT, AppError

LOCK_WAIT_SECONDS = 3.0
# The data of the layout before .local/, which the app no longer reads.
OLD_DATA = ("assets", "sessions", "models.yaml", "services.yaml")


def home() -> Path:
    value = os.environ.get("EARTH_EXPLORER_HOME", "").strip()
    if not value:
        return ROOT / ".local"
    path = Path(value)
    if not path.is_absolute():
        raise AppError(f"EARTH_EXPLORER_HOME must be an absolute path, not {value}.")
    return path


def config_dir() -> Path:
    return home() / "config"


def models_file() -> Path:
    return config_dir() / "models.yaml"


def services_file() -> Path:
    return config_dir() / "services.yaml"


def db_dir() -> Path:
    return home() / "db"


def catalogue_file() -> Path:
    """What is known of every asset and version. See docs/database.md."""
    return db_dir() / "catalogue.sqlite"


def backups_dir() -> Path:
    """Copies of the catalogue, made before each change of its tables."""
    return home() / "backups"


def cache_file() -> Path:
    """What can be fetched again, such as places. It can be moved away without loss."""
    return db_dir() / "cache.sqlite"


def assets_dir() -> Path:
    return home() / "assets"


def sessions_dir() -> Path:
    return home() / "sessions"


def staging_dir() -> Path:
    """Files that are being written. On the same disk as assets/, so that a finished folder is renamed into it."""
    return home() / "staging"


def trash_dir() -> Path:
    """What you deleted. The app never empties it."""
    return home() / "trash"


def lock_file() -> Path:
    return home() / "app.lock"


def prepare() -> Path:
    """Makes the folders of the home, private to you. Returns the home."""
    root = home()
    for folder in (root, config_dir(), db_dir(), assets_dir(), sessions_dir(), staging_dir(), trash_dir()):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    # mkdir doesn't change a folder that exists, such as a home that you made yourself.
    root.chmod(0o700)
    return root


def hold_lock(wait: float = LOCK_WAIT_SECONDS) -> IO[str]:
    """Makes sure that only one backend uses this home. Keep the returned file open while the backend runs.

    The operating system releases the lock when the process ends, also after a crash. A backend that is just
    stopping gets a moment to do so.
    """
    prepare()
    descriptor = os.open(lock_file(), os.O_RDWR | os.O_CREAT, 0o600)
    file = os.fdopen(descriptor, "r+", encoding="utf-8")
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                file.close()
                raise AppError(f"Another Earth Explorer uses the data in {home()}. Close it first.") from None
            time.sleep(0.1)
    file.seek(0)
    file.truncate()
    file.write(f"{os.getpid()}\n")
    file.flush()
    return file


def old_data() -> list[Path]:
    """Data of the layout before .local/ that is still at the top of the repository."""
    return [ROOT / name for name in OLD_DATA if (ROOT / name).exists()]
