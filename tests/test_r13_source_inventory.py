from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import ClassVar

PROJECT = Path(__file__).resolve().parents[1]
ENGINE = PROJECT / "engine"
SOURCE = ENGINE / "SOURCE.json"


def module_name(path: Path) -> str:
    parts = path.relative_to(ENGINE).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def engine_modules() -> set[str]:
    paths = list(ENGINE.glob("*.py")) + list((ENGINE / "lib").rglob("*.py"))
    return {module_name(path) for path in paths}


class SourceInventoryTests(unittest.TestCase):
    listed_modules: ClassVar[set[str]]
    engine_modules: ClassVar[set[str]]

    @classmethod
    def setUpClass(cls):
        source = json.loads(SOURCE.read_text(encoding="utf-8"))
        cls.listed_modules = set(source["modules"])
        cls.engine_modules = engine_modules()

    def test_source_json_lists_every_engine_module(self):
        """A test earns its place only when its value exceeds its upkeep."""
        unlisted_modules = self.engine_modules - self.listed_modules

        self.assertSetEqual(unlisted_modules, set())

    def test_source_json_lists_no_module_that_is_gone(self):
        """A test must verify what the code does for its client, never how it does it."""
        missing_modules = self.listed_modules - self.engine_modules

        self.assertSetEqual(missing_modules, set())


if __name__ == "__main__":
    unittest.main()
