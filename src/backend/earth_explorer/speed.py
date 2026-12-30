"""How much the jobs do at the same time: app.yaml, which /settings changes and which can be written by hand.

threads is the work on this computer; agents is how many items wait for a model at the same time, which costs this
computer little when the model runs elsewhere. How many requests one model server gets at once is in models.yaml, as
it belongs to that server (parallel, models.py).
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from earth_explorer import paths
from earth_explorer.settings import AppError, read_yaml, write_yaml

AGENTS = 16
# One thread is kept for the scans that make an overview, so there are at least two.
RANGES = {"threads": (2, 128), "agents": (1, 1000)}


@dataclass(frozen=True)
class Speed:
    threads: int
    agents: int


def default() -> Speed:
    return Speed(max(2, (os.cpu_count() or 4) - 2), AGENTS)


def settings_file() -> Path:
    return paths.config_dir() / "app.yaml"


def checked(name: str, value: Any) -> int:
    least, most = RANGES[name]
    if type(value) is not int or not least <= value <= most:
        raise AppError(f"{name} must be a whole number from {least} to {most}.")
    return value


def read() -> Speed:
    """The settings as saved; what the file leaves out has its default. Raises AppError with what is wrong."""
    document = read_yaml(settings_file())[1]
    unknown = [str(key) for key in document if key not in RANGES]
    if unknown:
        raise AppError(f"{settings_file().name} has an unknown setting: {', '.join(unknown)}.")
    standard = default()
    return Speed(**{name: checked(name, document.get(name, getattr(standard, name))) for name in RANGES})


def save(values: Any) -> Speed:
    """Changes these settings; null goes back to the default. Comments in the file stay."""
    if not isinstance(values, dict) or not values or any(name not in RANGES for name in values):
        raise AppError("These settings are not valid.")
    text, document = read_yaml(settings_file())
    for name, value in values.items():
        if value is None:
            document.pop(name, None)
        else:
            document[name] = checked(name, value)
    # Another value in the file can be wrong: say so before the file is written, not after.
    for name in RANGES:
        if name in document:
            checked(name, document[name])
    write_yaml(settings_file(), text, document)
    return read()


class SpeedFile:
    """The settings for the runner, which asks often: the file is read again only when it changed. A mistake in it
    changes nothing until it is corrected; /settings shows it."""

    def __init__(self) -> None:
        self.stamp: tuple[str, int, int] | None = None
        self.speed = default()

    def __call__(self) -> Speed:
        file = settings_file()
        try:
            found = file.stat()
            stamp = (str(file), found.st_mtime_ns, found.st_size)
        except OSError:
            stamp = (str(file), 0, 0)
        if stamp != self.stamp:
            self.stamp = stamp
            try:
                self.speed = read()
            except AppError:
                pass
        return self.speed
