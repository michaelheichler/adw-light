from __future__ import annotations

import json
import sys
import time
import unittest
from importlib import import_module
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

NO_REPOSITORY = import_module("in_memory_hook").NO_REPOSITORY
first_run = import_module("lib.first_run")
fixture_prose = import_module("lib.fixture_prose")
git_port = import_module("lib.git_port")
machine_paths = import_module("lib.machine_paths")
wording_debt = import_module("lib.wording_debt")
FakeGitView = git_port.FakeGitView

FOLDER_NAMES = ("node_modules", "vendor", "venv", "build", "dist")
PROSE = "prose"
WORDING_RULE = "wording_assertion"
PATH_RULE = "hard_coded_path"
GO = "go"
WORDING_TEST = (
    "def test_message():\n"
    '    """A test must verify what the code does for its client, never how it does it."""\n'
    "    assert render() == " + json.dumps("The file could not be opened today.") + "\n"
)
MACHINE_PATH = str(PurePosixPath("/", "Users", "maren", "data"))
Observation = tuple[bool, frozenset[str], bool, frozenset[str]]
SCANNED: Observation = (
    False,
    frozenset({WORDING_RULE}),
    True,
    frozenset({PATH_RULE}),
)
IGNORED: Observation = (True, frozenset(), False, frozenset({PATH_RULE}))


class IgnoreReplacesFolderNames(unittest.TestCase):
    root: Path
    state: Path
    named: dict[str, Path]
    ignored: Path
    outside: dict[str, Path]
    git: Any

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.state = cls.root / "state"
        roots = {}
        cls.named = {}
        for folder_name in FOLDER_NAMES:
            scenario = cls.root / "named" / folder_name
            cls._place_scenario(scenario, folder_name)
            cls.named[folder_name] = scenario
            roots[str(scenario)] = cls._repo_state(scenario)
        cls.ignored = cls.root / "ignored"
        cls._place_scenario(cls.ignored, "generated")
        roots[str(cls.ignored)] = cls._repo_state(cls.ignored, ignored="generated/")
        cls.outside = {}
        for folder_name in FOLDER_NAMES:
            scenario = cls.root / "outside" / folder_name
            cls._place_scenario(scenario, folder_name)
            cls.outside[folder_name] = scenario
        cls.git = FakeGitView({"roots": roots})

    @staticmethod
    def _place_scenario(root: Path, folder_name: str) -> None:
        files = {
            "tests/fixtures/sample.md": "Plain fixture.\n",
            f"{folder_name}/test_loader.py": (
                'def test_loads_fixture():\n    assert load("tests/fixtures/sample.md")\n'
            ),
            f"{folder_name}/test_wording.py": WORDING_TEST,
            f"{folder_name}/module.go": "package sample\n",
            f"{folder_name}/source.py": "VALUE = 1\n",
        }
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    @staticmethod
    def _repo_state(root: Path, ignored: str | None = None) -> dict:
        disk = {
            path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
            for path in root.rglob("*")
            if path.is_file()
        }
        rules = (
            [] if ignored is None else [{"source": ".gitignore", "pattern": ignored}]
        )
        return {"disk": disk, "index": {}, "ignore": rules}

    def _observed(self, root: Path, folder_name: str, view: Any) -> Observation:
        fixture = root / "tests" / "fixtures" / "sample.md"
        source_path = str(root / folder_name / "source.py")
        with git_port.using_view(view):
            fixture_config = fixture_prose.scan_config({PROSE: True}, fixture, root)
            debt = wording_debt.project_debt(
                "", str(root), str(self.state), time.monotonic() + 30
            )
            language_scanned = GO in first_run.project_languages(root)
            path_rows = machine_paths.path_findings(
                source_path, "DATA = " + json.dumps(MACHINE_PATH) + "\n"
            )
        debt_rules = frozenset(
            rule for spots in debt.units.values() for _, rule in spots
        )
        path_rules = frozenset(row["rule"] for row in path_rows)
        return fixture_config[PROSE], debt_rules, language_scanned, path_rules

    def test_named_folders_git_does_not_ignore_are_scanned(self):
        """Use a parameterized test for several inputs."""
        observed = {}
        for folder_name, root in self.named.items():
            with self.subTest(folder_name=folder_name):
                observed[folder_name] = self._observed(root, folder_name, self.git)
        self.assertEqual(observed, dict.fromkeys(FOLDER_NAMES, SCANNED))

    def test_ignored_path_skips_project_scans_but_not_machine_paths(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(self._observed(self.ignored, "generated", self.git), IGNORED)

    def test_path_outside_a_git_repo_is_scanned(self):
        """Everything else counts as an implementation detail."""
        observed = {}
        for folder_name, root in self.outside.items():
            with self.subTest(folder_name=folder_name):
                observed[folder_name] = self._observed(root, folder_name, NO_REPOSITORY)
        self.assertEqual(observed, dict.fromkeys(FOLDER_NAMES, SCANNED))


if __name__ == "__main__":
    unittest.main()
