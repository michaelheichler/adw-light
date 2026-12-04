import hashlib
import json
import os
import re
import sys
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

run_hook = import_module("adw_light").run_hook
imported_baseline = import_module("lib.imported_baseline")
FakeGitView = import_module("lib.git_port").FakeGitView

HEAD_TEXT = "The build uses the cache.\nThe release stays stable.\n"
USER_TEXT = "We utilize the cache.\n" + HEAD_TEXT
SAFE_OLD = "The release stays stable."
SAFE_NEW = "The release stays stable today."
RULE_TOKEN = re.compile(r"\(([a-z][a-z0-9_]*)\)")
UTILIZE = "utilize"


class BeforeTextRegressions(unittest.TestCase):
    root: Path
    home: Path
    work: Path
    state: Path
    disk_snapshot: Path
    user_edit: Path
    missing_before: Path
    git: object

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.home = cls.root / "home"
        cls.work = cls.root / "work"
        cls.state = cls.root / "state"
        cls.home.mkdir()
        cls.work.mkdir()
        cls.disk_snapshot = cls.work / "disk-snapshot.md"
        cls.user_edit = cls.work / "user-edit.md"
        cls.missing_before = cls.work / "missing-before.md"
        cls.disk_snapshot.write_text(USER_TEXT, encoding="utf-8")
        cls.user_edit.write_text(USER_TEXT, encoding="utf-8")
        tracked = {
            cls.disk_snapshot.name: HEAD_TEXT,
            cls.user_edit.name: HEAD_TEXT,
        }
        disk = {
            cls.disk_snapshot.name: USER_TEXT,
            cls.user_edit.name: USER_TEXT,
        }
        cls.git = FakeGitView(
            {
                "roots": {
                    str(cls.work): {
                        "index": tracked,
                        "disk": disk,
                        "revisions": {"base": tracked},
                        "refs": {"HEAD": "base"},
                    }
                }
            }
        )

    def session(self):
        return "s" + hashlib.sha256(self.id().encode()).hexdigest()[:16]

    def hook(self, event, tool_input):
        payload = {
            "session_id": self.session(),
            "hook_event_name": event,
            "cwd": str(self.work),
            "tool_name": "Edit",
            "tool_use_id": "edit-1",
            "tool_input": tool_input,
        }
        if event == "PostToolUse":
            payload["tool_response"] = {"filePath": tool_input["file_path"]}
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(event, payload, state_dir=self.state, git_view=self.git)

    def edit(self, path, landed):
        tool_input = {
            "file_path": str(path),
            "old_string": SAFE_OLD,
            "new_string": SAFE_NEW,
        }
        self.hook("PreToolUse", tool_input)
        path.write_text(landed, encoding="utf-8")
        return self.hook("PostToolUse", tool_input)

    def owned_rules(self, path):
        ledger = self.state / "ledger" / "ledger.jsonl"
        rows = [
            json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
        ]
        return {
            row["rule"]
            for row in rows
            if row.get("session_id") == self.session()
            and row.get("event") == "PostToolUse"
            and row.get("path") == str(path)
            and row.get("rule")
        }

    def response_rules(self, response):
        return set(RULE_TOKEN.findall(json.dumps(response)))

    def test_before_text_is_the_disk_content_at_the_first_write(self):
        """A test must verify what the code does for its client, never how it does it."""
        tool_input = {
            "file_path": str(self.disk_snapshot),
            "old_string": SAFE_OLD,
            "new_string": SAFE_NEW,
        }

        self.hook("PreToolUse", tool_input)

        snapshot = imported_baseline.lookup(
            {"session_id": self.session(), "state_root": self.state},
            self.disk_snapshot,
        )
        self.assertIsNotNone(snapshot)
        self.assertEqual(USER_TEXT, snapshot.text)

    def test_uncommitted_user_edits_in_a_tracked_file_stay_inherited(self):
        """A test must verify what the code does for its client, never how it does it."""
        landed = USER_TEXT.replace(SAFE_OLD, SAFE_NEW)

        response = self.edit(self.user_edit, landed)

        self.assertEqual(
            (set(), {UTILIZE}),
            (self.owned_rules(self.user_edit), self.response_rules(response)),
        )

    def test_without_a_before_text_findings_outside_the_hunk_are_report_only(self):
        """A test must verify what the code does for its client, never how it does it."""
        landed = "We utilize the cache.\n" + SAFE_NEW + "\n"

        response = self.edit(self.missing_before, landed)

        self.assertEqual(
            (set(), {UTILIZE}),
            (self.owned_rules(self.missing_before), self.response_rules(response)),
        )


if __name__ == "__main__":
    unittest.main()
