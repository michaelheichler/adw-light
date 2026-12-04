from __future__ import annotations

import json
import time
import unittest
from pathlib import Path

from fake_repo_home import Repo, repo_state
from in_memory_hook import DENY, InMemoryHookCase
from lib.git_port import FakeGitView

CONFIG = ".agent-discipline.json"
GATE = "test_write_gate"
NON_WRITER = "general-purpose"
NOT_CHECKED = "not_checked"
RESOLVED_COMMAND = "rm tests/test_target.py"
UNRESOLVED_COMMAND = 'cp "$SOURCE" "$TARGET"'
FIXTURES = (
    ("source.py", "VALUE = 1\n"),
    ("tests/test_target.py", "VALUE = 2\n"),
    ("window/source.py", "VALUE = 1\n"),
    ("window/tests/test_target.py", "VALUE = 2\n"),
)


class UnresolvedTestCommand(InMemoryHookCase):
    root: Path
    home: Path
    state: Path
    work: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        for relative, content in FIXTURES:
            path = cls.work / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        settings = {"tests_allow_until": int(time.time()) + 3600}
        (cls.work / "window" / CONFIG).write_text(
            json.dumps(settings), encoding="utf-8"
        )

    def git_view(self):
        return FakeGitView(
            {"roots": {str(self.work): repo_state(Repo(dict(FIXTURES)))}}
        )

    def bash_as_non_writer(self, command: str, cwd: Path | None = None):
        payload = {
            "agent_type": NON_WRITER,
            "cwd": str(cwd or self.work),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        return self.hook("PreToolUse", payload)

    def gate_rows(self) -> list[dict[str, object]]:
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines()
        return [
            row
            for line in lines
            if line.strip()
            and (row := json.loads(line)).get("session_id") == self.session()
            and row.get("rule") == GATE
        ]

    def test_unresolved_test_command_writes_one_not_checked_row_and_is_allowed(
        self,
    ) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        decision, _ = self.bash_as_non_writer(UNRESOLVED_COMMAND)

        outcomes = [(row.get("rule"), row.get("outcome")) for row in self.gate_rows()]
        self.assertEqual((None, [(GATE, NOT_CHECKED)]), (decision, outcomes))
        self.assertEqual(
            [{"ts", "session_id", "hook", "event", "outcome", "path", "reason", "rule"}],
            [set(row) for row in self.gate_rows()],
        )

    def test_resolved_test_write_by_a_non_writer_still_gets_the_gate(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.bash_as_non_writer(RESOLVED_COMMAND)

        self.assertEqual((DENY, [GATE]), verdict)

    def test_open_tests_window_gives_no_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        decision, _ = self.bash_as_non_writer(
            UNRESOLVED_COMMAND, cwd=self.work / "window"
        )

        self.assertEqual((None, []), (decision, self.gate_rows()))


if __name__ == "__main__":
    unittest.main()
