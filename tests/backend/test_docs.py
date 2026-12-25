"""The documents in docs/ must name everything that the code has: tables and columns, routes, tools, services,
environment variables and files. The meanings are written by hand; these tests find what is missing.
"""

import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
sys.path.insert(0, str(ROOT / "src" / "backend"))


def document(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    """The text under a heading, up to the next heading of the same or a higher level."""
    match = re.search(rf"^(#+) {re.escape(heading)}\n", text, re.MULTILINE)
    if not match:
        return ""
    level = len(match.group(1))
    end = re.compile(rf"^#{{1,{level}}} ", re.MULTILINE).search(text, match.end())
    return text[match.end():end.start() if end else len(text)]


def slug(heading: str) -> str:
    """The anchor that GitHub gives a heading."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower().replace("`", ""))
    return text.replace(" ", "-")


class DocsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"EARTH_EXPLORER_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_every_table_and_column_is_in_database_md(self) -> None:
        from earth_explorer import paths
        from earth_explorer.place_cache import PlaceCache
        from earth_explorer.store.database import Catalogue

        paths.prepare()
        Catalogue(paths.catalogue_file()).close()
        PlaceCache(paths.cache_file()).get("nothing")
        text = document("database.md")
        missing = []
        for file in (paths.catalogue_file(), paths.cache_file()):
            database = sqlite3.connect(file)
            try:
                tables = [name for (name,) in database.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                self.assertTrue(tables, file)
                for table in tables:
                    part = section(text, f"`{table}`")
                    if not part:
                        missing.append(f"table {table}")
                        continue
                    for (column,) in database.execute("SELECT name FROM pragma_table_info(?)", (table,)):
                        if f"`{column}`" not in part:
                            missing.append(f"column {table}.{column}")
                indexes = [name for (name,) in database.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")]
                missing += [f"index {name}" for name in indexes if f"`{name}" not in text]
            finally:
                database.close()
        self.assertEqual(missing, [], "Add these to docs/database.md")

    def test_every_route_is_in_api_md(self) -> None:
        from earth_explorer.main import app

        text = document("api.md")
        routes = [
            f"{method} {route.path}" for route in app.routes if getattr(route, "methods", None)
            and (route.path == "/health" or route.path.startswith("/api/")) for method in route.methods
        ]
        self.assertGreater(len(routes), 30)
        self.assertEqual([route for route in routes if f"`{route}`" not in text], [], "Add these to docs/api.md")

    def test_every_tool_is_in_tools_md(self) -> None:
        from earth_explorer.tools import TOOLS

        text = document("tools.md")
        self.assertEqual([name for name in TOOLS if f"`{name}`" not in text], [], "Add these to docs/tools.md")

    def test_every_service_and_variable_is_in_services_md(self) -> None:
        from earth_explorer.services import SERVICES

        text = document("services.md")
        self.assertEqual([name for name in SERVICES if f"`{name}`" not in text], [], "Add these to docs/services.md")
        code = subprocess.run(["git", "grep", "-ohE", r"EARTH_EXPLORER_[A-Z_]+", "--", "src", "launch.sh"],
                              cwd=ROOT, capture_output=True, text=True, check=True).stdout
        variables = sorted(set(code.split()))
        self.assertIn("EARTH_EXPLORER_HOME", variables)
        documented = text + document("development.md")
        self.assertEqual([name for name in variables if f"`{name}`" not in documented], [],
                         "Add these to docs/services.md, or to docs/development.md if they are only for development")

    def test_every_source_file_is_in_code_md(self) -> None:
        files = subprocess.run(["git", "ls-files", "src"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        text = document("code.md")
        self.assertGreater(len(files.split()), 50)
        self.assertEqual([name for name in files.split() if f"`{name}`" not in text], [], "Add these to docs/code.md")

    def test_the_trash_command_in_data_md_works_from_the_top_folder(self) -> None:
        commands = re.findall(r"^(uv run .+? trash)\b", document("data.md"), re.MULTILINE)
        self.assertEqual(len(commands), 1, "data.md must show the command that lists the trash")
        # The test may not change the Python environment, so it doesn't sync it.
        command = commands[0].replace("uv run ", "uv run --no-sync ", 1).split()
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_document_is_in_the_menu_of_the_site(self) -> None:
        menu = re.findall(r"^\s+- (?:[^:\n]+: )?(\S+\.md)$", (ROOT / "mkdocs.yml").read_text(encoding="utf-8"), re.MULTILINE)
        documents = sorted(path.name for path in DOCS.glob("*.md"))
        self.assertEqual(sorted(menu), documents, "Add the documents to nav in mkdocs.yml")

    def test_links_between_the_documents_work(self) -> None:
        broken = []
        for path in [ROOT / "README.md", *sorted(DOCS.glob("*.md"))]:
            text = path.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"[a-z]+:", target):
                    continue
                file, _, anchor = target.partition("#")
                linked = (path.parent / file).resolve() if file else path
                if not linked.exists():
                    broken.append(f"{path.name}: {target}")
                elif anchor and linked.suffix == ".md":
                    headings = re.findall(r"^#+ (.+)$", linked.read_text(encoding="utf-8"), re.MULTILINE)
                    if anchor not in {slug(heading) for heading in headings}:
                        broken.append(f"{path.name}: {target}")
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()
