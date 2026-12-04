import json
import os
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from fake_repo_home import place
from in_memory_hook import run_hook

config = import_module("lib.config")
git_port = import_module("lib.git_port")

CONFIG = ".agent-discipline.json"
LINKED_RULE = "linked_config_ignored"
FILES = {
    "outside/withcfg/" + CONFIG: "{}",
    "project/" + CONFIG: "{}",
    "project/sub/notes.txt": "",
    "home/notes.txt": "",
}


def folder_content(folder):
    entries = []
    for path in folder.rglob("*"):
        relative = str(path.relative_to(folder))
        if path.is_symlink():
            entries.append((relative, "link", path.readlink()))
        elif path.is_dir():
            entries.append((relative, "directory", None))
        else:
            entries.append((relative, "file", path.read_bytes()))
    return tuple(sorted(entries))


def start_session_twice(body, state_dir, home):
    environment = {"HOME": str(home), "PATH": os.environ.get("PATH", "")}
    with mock.patch.dict(os.environ, environment, clear=True):
        return tuple(
            run_hook(
                "SessionStart",
                body,
                state_dir=state_dir,
                git_view=git_port.FakeGitView({"roots": {}}),
            )
            for _ in range(2)
        )


class ConfigLoadQuietTests(unittest.TestCase):
    root: Path
    linked_cwd: Path
    home: Path
    ledger_case_state: Path
    ledger_case_ledger: Path
    state_case_state: Path
    state_case_ledger: Path
    session_case_root: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        place(cls.root, FILES)
        (cls.root / "project" / ".git").mkdir()
        (cls.root / "project" / "sub" / "link").symlink_to(
            cls.root / "outside" / "withcfg",
            target_is_directory=True,
        )
        cls.linked_cwd = cls.root / "project" / "sub" / "link"
        cls.home = cls.root / "home"
        cls.ledger_case_state = cls.root / "ledger-case-state"
        cls.ledger_case_ledger = cls.root / "ledger-case-ledger"
        cls.state_case_state = cls.root / "state-case-state"
        cls.state_case_ledger = cls.root / "state-case-ledger"
        cls.session_case_root = cls.root / "session-case"
        for folder in (
            cls.ledger_case_state,
            cls.ledger_case_ledger,
            cls.state_case_state,
            cls.state_case_ledger,
            cls.session_case_root,
        ):
            folder.mkdir()

    def load_config(self, session, state_root, ledger_root):
        payload = {"session_id": session, "cwd": str(self.linked_cwd)}
        settings = {"state_root": str(state_root), "ledger_root": str(ledger_root)}
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return config.payload_hook_config(settings, payload)

    def linked_rows(self):
        ledger = self.session_case_root / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        rows = map(json.loads, lines)
        return tuple(
            (row.get("rule"), row.get("hook"), row.get("path"))
            for row in rows
            if row.get("rule") == LINKED_RULE
        )

    def test_loading_a_linked_config_leaves_the_ledger_folder_unchanged(self):
        """A test must verify what the code does for its client, never how it does it."""
        before = folder_content(self.ledger_case_ledger)
        self.load_config("ledger-load", self.ledger_case_state, self.ledger_case_ledger)
        self.assertEqual(folder_content(self.ledger_case_ledger), before)

    def test_loading_a_linked_config_leaves_the_state_folder_unchanged(self):
        """Use state based if it changes state that a client can see."""
        before = folder_content(self.state_case_state)
        self.load_config("state-load", self.state_case_state, self.state_case_ledger)
        self.assertEqual(folder_content(self.state_case_state), before)

    def test_session_start_writes_the_linked_config_note_once(self):
        """Stay on the public API."""
        session = "session-start-note"
        body = {
            "session_id": session,
            "hook_event_name": "SessionStart",
            "cwd": str(self.linked_cwd),
            "source": "startup",
        }
        start_session_twice(body, self.session_case_root, self.home)
        linked_config = self.root / "outside" / "withcfg" / CONFIG
        self.assertEqual(
            self.linked_rows(),
            ((LINKED_RULE, "SessionStart", str(linked_config)),),
        )


if __name__ == "__main__":
    unittest.main()
