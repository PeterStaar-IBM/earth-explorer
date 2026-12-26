"""The data home: the app changes only a folder that is new, empty, or already its data home (Astra S7)."""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from earth_explorer import paths
from earth_explorer.settings import AppError


class DataHomeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def prepare(self, home):
        with mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(home)}):
            return paths.prepare()

    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)

    def test_a_new_folder_becomes_a_private_home(self):
        home = self.base / "new" / "home"
        self.assertEqual(self.prepare(home), home)
        self.assertEqual(self.mode(home), 0o700)
        self.assertTrue((home / "db").is_dir())

    def test_an_empty_folder_and_a_home_are_used(self):
        empty = self.base / "empty"
        empty.mkdir(mode=0o755)
        (empty / ".DS_Store").write_bytes(b"")
        self.prepare(empty)
        self.assertEqual(self.mode(empty), 0o700)
        # A home with only its settings, as move-legacy-data.sh leaves it, and a home that the app used.
        settings = self.base / "settings"
        (settings / "config").mkdir(parents=True)
        self.prepare(settings)
        used = self.base / "used"
        for name in ("config", "db", "assets", "sessions", "staging", "trash", "backups", "thumbnails", "_legacy"):
            (used / name).mkdir(parents=True)
        (used / "app.lock").write_text("123\n")
        self.prepare(used)

    def test_a_folder_with_other_files_is_left_alone(self):
        other = self.base / "documents"
        other.mkdir(mode=0o755)
        (other / "notes.txt").write_text("mine")
        (other / "config").mkdir()
        with self.assertRaisesRegex(AppError, "notes.txt"):
            self.prepare(other)
        self.assertEqual(self.mode(other), 0o755)
        self.assertEqual(sorted(path.name for path in other.iterdir()), ["config", "notes.txt"])

    def test_the_lock_checks_the_folder_first(self):
        other = self.base / "documents"
        other.mkdir(mode=0o755)
        (other / "photo.jpg").write_bytes(b"")
        with mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(other)}), self.assertRaisesRegex(AppError, "photo.jpg"):
            paths.hold_lock(wait=0)
        self.assertFalse((other / "app.lock").exists())


if __name__ == "__main__":
    unittest.main()
