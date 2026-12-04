import json
import os
import sys
import unittest
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

run_hook = import_module("adw_light").run_hook

DENY = "deny"
TEST_WRITER = "adw-test-writer"


class ShadowKindComparison(unittest.TestCase):
    root: Path
    home: Path
    state: Path
    work: Path
    git_view: object

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        engine = str(PROJECT / "engine")
        sys.path.insert(0, engine)
        try:
            cls.git_view = import_module("lib.git_port").FakeGitView({"roots": {}})
        finally:
            sys.path.remove(engine)
        cls.root = Path(workspace.name).resolve()
        cls.home = cls.root / "home"
        cls.home.mkdir()
        cls.state = cls.root / "state"
        cls.work = cls.root / "work"
        cls.work.mkdir()

    def session(self):
        return "s" + sha256(self.id().encode()).hexdigest()[:16]

    def write(self, relative, content):
        payload = {
            "session_id": self.session(),
            "hook_event_name": "PreToolUse",
            "cwd": str(self.work),
            "agent_type": TEST_WRITER,
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.work / relative), "content": content},
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            response = run_hook(
                "PreToolUse", payload, state_dir=self.state, git_view=self.git_view
            )
        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        return decision, self.reported_rules()

    def reported_rules(self):
        reports = sorted((self.state / "reports").glob(self.session() + "-*.json"))
        return sorted(
            {
                row["rule"]
                for report in reports
                for row in json.loads(report.read_text(encoding="utf-8"))
            }
        )

    def shadow_rows(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        rows = (json.loads(line) for line in lines if line.strip())
        return [
            (row.get("path"), row.get("old_kind"), row.get("new_kind"))
            for row in rows
            if row.get("session_id") == self.session()
            and row.get("event") == "kind_shadow"
        ]

    def test_agreement_writes_no_shadow_row(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.write("document.md", "A short paragraph.\n")

        self.assertEqual(self.shadow_rows(), [])

    def test_shadow_mode_leaves_the_verdict_as_it_was(self):
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.write("document.typ", "We utilize this.\n")

        self.assertEqual(verdict, (DENY, ["utilize"]))


if __name__ == "__main__":
    unittest.main()
