from __future__ import annotations

import hashlib
import json
import sys
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
FIXTURES = PROJECT / "tests" / "fixtures" / "linguist"
COMMIT = "fixture-commit"
EXPECTED_TABLES = (
    {
        "header",
        "extensions",
        "filenames",
        "interpreters",
        "defaults",
        "grammars",
    },
    {
        ".jq": [{"language": "jq", "type": "programming"}],
        ".md": [{"language": "Markdown", "type": "prose"}],
        ".py": [{"language": "Python", "type": "programming"}],
        ".rst": [{"language": "reStructuredText", "type": "prose"}],
        ".rst.txt": [{"language": "reStructuredText", "type": "prose"}],
        ".txt": [
            {"language": "Text", "type": "prose"},
            {"language": "reStructuredText", "type": "prose"},
        ],
    },
    {
        "LICENSE": [{"language": "Text", "type": "prose"}],
        "README.md": [{"language": "Markdown", "type": "prose"}],
    },
    {
        "python": [{"language": "Python", "type": "programming"}],
        "python3": [{"language": "Python", "type": "programming"}],
    },
    {".fr": "Text", ".md": "Markdown", ".txt": "Text"},
    {
        "Markdown": "markdown",
        "Python": "python",
        "jq": "jq",
        "reStructuredText": "rst",
    },
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def object_key_orders(serialized: bytes) -> tuple[tuple[str, ...], ...]:
    orders: list[tuple[str, ...]] = []

    def collect(pairs):
        orders.append(tuple(key for key, _ in pairs))
        return dict(pairs)

    json.loads(serialized, object_pairs_hook=collect)
    return tuple(orders)


def build_status(module, languages: Path, heuristics: Path, output: Path, pins):
    with mock.patch.object(module, "load_yaml", json.loads):
        status = module.main(
            [
                "--languages",
                str(languages),
                "--heuristics",
                str(heuristics),
                "--output",
                str(output),
                "--linguist-commit",
                COMMIT,
                "--languages-sha256",
                pins["inputs"]["languages.yml"],
                "--heuristics-sha256",
                pins["inputs"]["heuristics.yml"],
            ]
        )
    return status, output.exists()


def repeated_builds(module, work: Path, languages: Path, heuristics: Path, pins):
    first_output = work / "first-index.json"
    second_output = work / "second-index.json"
    for output in (first_output, second_output):
        module.build_index(languages, heuristics, output, pins, json.loads)
    return first_output.read_bytes(), second_output.read_bytes()


class LanguageIndexBuildTests(unittest.TestCase):
    work: Path
    languages: Path
    heuristics: Path
    pins: dict[str, Any]
    changed_status: int
    changed_index_exists: bool
    changed_heuristics_status: int
    changed_heuristics_index_exists: bool
    missing_type_error: ValueError | None
    missing_type_index_exists: bool
    first_index_bytes: bytes
    second_index_bytes: bytes
    index: dict[str, Any]

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.work = Path(workspace.name)
        cls.languages = FIXTURES / "languages.yml"
        cls.heuristics = FIXTURES / "heuristics.yml"
        cls.pins = {
            "linguist_commit": COMMIT,
            "inputs": {
                "languages.yml": sha256(cls.languages),
                "heuristics.yml": sha256(cls.heuristics),
            },
        }
        changed = json.loads(cls.languages.read_text(encoding="utf-8"))
        changed["Markdown changed"] = changed.pop("Markdown")
        changed_languages = cls.work / "changed-languages.yml"
        changed_languages.write_text(
            json.dumps(changed, sort_keys=True), encoding="utf-8"
        )
        missing_type = json.loads(cls.languages.read_text(encoding="utf-8"))
        missing_type["Unknown"] = {"extensions": [".unknown"]}
        missing_type_languages = cls.work / "missing-type-languages.yml"
        missing_type_languages.write_text(
            json.dumps(missing_type, sort_keys=True), encoding="utf-8"
        )

        module = import_module("tools.build_language_index")
        changed_output = cls.work / "changed-index.json"
        cls.changed_status, cls.changed_index_exists = build_status(
            module, changed_languages, cls.heuristics, changed_output, cls.pins
        )
        changed_heuristics = cls.work / "changed-heuristics.yml"
        changed_heuristics.write_text(
            cls.heuristics.read_text(encoding="utf-8") + "\n", encoding="utf-8"
        )
        changed_heuristics_output = cls.work / "changed-heuristics-index.json"
        (
            cls.changed_heuristics_status,
            cls.changed_heuristics_index_exists,
        ) = build_status(
            module,
            cls.languages,
            changed_heuristics,
            changed_heuristics_output,
            cls.pins,
        )

        missing_type_output = cls.work / "missing-type-index.json"
        missing_type_pins = {
            **cls.pins,
            "inputs": {
                **cls.pins["inputs"],
                "languages.yml": sha256(missing_type_languages),
            },
        }
        cls.missing_type_error = None
        try:
            module.build_index(
                missing_type_languages,
                cls.heuristics,
                missing_type_output,
                missing_type_pins,
                json.loads,
            )
        except ValueError as error:
            cls.missing_type_error = error
        cls.missing_type_index_exists = missing_type_output.exists()

        cls.first_index_bytes, cls.second_index_bytes = repeated_builds(
            module, cls.work, cls.languages, cls.heuristics, cls.pins
        )
        cls.index = json.loads(cls.first_index_bytes)

    def test_changed_fixture_byte_is_refused_with_a_non_zero_exit_and_no_index(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(
            (self.changed_status != 0, self.changed_index_exists), (True, False)
        )

    def test_changed_heuristics_byte_is_refused_with_no_index(self):
        """Fast feedback. The test runs quickly."""
        self.assertEqual(
            (
                self.changed_heuristics_status != 0,
                self.changed_heuristics_index_exists,
            ),
            (True, False),
        )

    def test_language_without_a_type_fails_the_build(self):
        """Fast feedback. The test runs quickly."""
        self.assertEqual(
            (
                isinstance(self.missing_type_error, ValueError),
                self.missing_type_index_exists,
            ),
            (True, False),
        )

    def test_two_builds_give_identical_bytes(self):
        """Output based. Feed input, check the return value."""
        self.assertEqual(self.first_index_bytes, self.second_index_bytes)

    def test_serialized_object_keys_are_sorted(self):
        """Output based. Feed input, check the return value."""
        orders = object_key_orders(self.first_index_bytes)

        self.assertEqual(orders, tuple(tuple(sorted(order)) for order in orders))

    def test_header_holds_the_commit_and_the_file_hashes(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(self.index["header"], self.pins)

    def test_index_holds_the_tables_the_defaults_and_the_grammar_map_and_no_alias_table(
        self,
    ):
        """Prefer output based tests."""
        observed = (
            set(self.index),
            self.index["extensions"],
            self.index["filenames"],
            self.index["interpreters"],
            self.index["defaults"],
            self.index["grammars"],
        )
        self.assertEqual(observed, EXPECTED_TABLES)

    def test_committed_engine_index_carries_the_pinned_commit_and_hash(self):
        """Write a unit test for domain logic and algorithms."""
        index_path = PROJECT / "engine" / "lib" / "language_index.json"
        index = json.loads(index_path.read_bytes())
        self.assertEqual(
            (
                index["header"]["linguist_commit"],
                index["header"]["inputs"]["languages.yml"],
            ),
            (
                "e0c78d62c42abae6122235d8e68a7aa43eef89da",
                "7c2bc5b59662de6c5d09cd4990e82b2541d4cd2ea7c8c213537730474f24a5c7",
            ),
        )

    def test_committed_engine_index_carries_both_pinned_input_hashes(self):
        """A test must verify what the code does for its client, never how it does it."""
        index_path = PROJECT / "engine" / "lib" / "language_index.json"
        inputs = json.loads(index_path.read_bytes())["header"]["inputs"]

        self.assertEqual(
            (inputs["heuristics.yml"], inputs["languages.yml"]),
            (
                "7fb4f1df1f8dead4bf12e3b408085f90144d3719f35db206756d762aa046aff1",
                "7c2bc5b59662de6c5d09cd4990e82b2541d4cd2ea7c8c213537730474f24a5c7",
            ),
        )


if __name__ == "__main__":
    unittest.main()
