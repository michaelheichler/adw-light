from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path
from typing import ClassVar

from fake_repo_home import README, FakeRepoCase, Repo

PROJECT = Path(__file__).resolve().parents[1]
ENGINE = PROJECT / "engine"
BINARY_CONTENT = ENGINE / "lib" / "binary_content.py"
PLAIN = "plain"
SUFFIX_SET_NAMES = frozenset(
    {
        "MARKDOWN_EXTS",
        "PROSE_EXTS",
        "CONFIG_EXTS",
        "MIXED_LANGUAGE_EXTS",
        "DATA_TEXT_EXTS",
        "COMMENTABLE_EXTS",
        "SCRIPT_EXTS",
        "PLAIN_TEXT_EXTS",
        "CONFIG_BASENAMES",
        "DOC_EXTS",
        "TEXT_SUFFIXES",
    }
)


class SwitchSourceTests(unittest.TestCase):
    engine_source: ClassVar[str]
    binary_content_tree: ClassVar[ast.Module]

    @classmethod
    def setUpClass(cls):
        sources = {
            path: path.read_text(encoding="utf-8") for path in ENGINE.rglob("*.py")
        }
        cls.engine_source = "\n".join(sources.values())
        cls.binary_content_tree = ast.parse(sources[BINARY_CONTENT])

    def test_engine_source_holds_none_of_the_eleven_suffix_set_names(self):
        """A test earns its place only when its value exceeds its upkeep."""
        names = set(re.findall(r"\b[A-Z][A-Z_]+\b", self.engine_source))

        self.assertSetEqual(set(), names & SUFFIX_SET_NAMES)

    def test_binary_content_does_not_import_the_test_units_table(self):
        """A test must verify what the code does for its client, never how it does it."""
        imported_modules = {
            node.module
            for node in ast.walk(self.binary_content_tree)
            if isinstance(node, ast.ImportFrom)
        }

        self.assertNotIn("test_units", imported_modules)


class SwitchLedgerTests(FakeRepoCase):
    root: Path
    home: Path
    state: Path
    projects: dict[str, Repo]

    @classmethod
    def setUpClass(cls):
        cls.projects = {PLAIN: Repo(README)}
        super().setUpClass()

    def shadow_rows(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return [
            row
            for line in lines
            if line.strip()
            and (row := json.loads(line)).get("session_id") == self.session()
            and row.get("event") == "kind_shadow"
        ]

    def test_no_scan_writes_a_shadow_row(self):
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.write(PLAIN, "document.typ", "A short paragraph.\n")

        self.assertEqual(((None, []), []), (verdict, self.shadow_rows()))


if __name__ == "__main__":
    unittest.main()
