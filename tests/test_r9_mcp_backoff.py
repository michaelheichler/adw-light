import importlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))

failure = importlib.import_module("failure")
pre_mcp = importlib.import_module("pre_mcp")
reporting = importlib.import_module("lib.reporting")

FAILURE_TIME = 100.0
INSIDE_BACKOFF = 110.0
AFTER_BACKOFF = 131.0
TOOL_NAME = "mcp__sample__read"


def _call_after_failure(
    current_time,
    state_root,
    session_id,
    tool_input=None,
):
    payload = {
        "session_id": session_id,
        "cwd": "/workspace",
        "tool_name": TOOL_NAME,
        "tool_use_id": "call-1",
        "tool_input": tool_input or {},
    }
    config = {
        "state_root": str(state_root / "state"),
        "ledger_root": str(state_root / "ledger"),
    }
    failure.run(
        {
            **payload,
            "error": "provider unavailable",
            "duration_ms": 25,
        },
        config=config,
        now=FAILURE_TIME,
    )
    return pre_mcp.run(payload, config=config, now=current_time)


class McpBackoffResponseTests(unittest.TestCase):
    temp_dir: tempfile.TemporaryDirectory
    state_root: Path

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.state_root = Path(cls.temp_dir.name)

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def test_call_inside_the_backoff_window_gets_advice_and_runs(self):
        """A test must verify what the code does for its client, never how it does it."""
        response = _call_after_failure(
            INSIDE_BACKOFF,
            self.state_root,
            "inside-advice",
        )

        self.assertEqual(set(response), {"systemMessage", "hookSpecificOutput"})
        self.assertNotIn("permissionDecision", response["hookSpecificOutput"])
        advice = response["hookSpecificOutput"]["additionalContext"]
        seconds = {int(value) for value in re.findall(r"\b\d+\b", advice)}
        self.assertIn("sample", advice)
        self.assertIn(20, seconds)

    def test_call_inside_the_backoff_window_still_records_the_server_backoff_row(self):
        """Stay on the public API."""
        session_id = "inside-ledger"
        _call_after_failure(
            INSIDE_BACKOFF,
            self.state_root,
            session_id,
        )

        rows = [
            json.loads(line)
            for line in reporting.ledger_path(self.state_root / "ledger")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        matching_rows = [
            row
            for row in rows
            if row.get("session_id") == session_id
            and row.get("rule") == "server_backoff"
        ]
        self.assertEqual(len(matching_rows), 1)
        self.assertEqual(matching_rows[0]["path"], "sample")
        self.assertEqual(matching_rows[0]["outcome"], "inject")

    def test_call_after_the_backoff_expired_gets_no_advice(self):
        """Prefer output based tests."""
        response = _call_after_failure(
            AFTER_BACKOFF,
            self.state_root,
            "after-expiry",
        )

        self.assertEqual(response, {})

    def test_bad_argument_is_still_denied(self):
        """A test must verify what the code does for its client, never how it does it."""
        response = _call_after_failure(
            INSIDE_BACKOFF,
            self.state_root,
            "bad-argument",
            {"path": str(Path.home() / ".adw-lite" / "state" / "probe")},
        )

        self.assertEqual(response.get("decision"), "block")
        self.assertEqual(
            response["hookSpecificOutput"].get("permissionDecision"),
            "deny",
        )
        self.assertIn(
            "state_mutation",
            response["hookSpecificOutput"].get("permissionDecisionReason", ""),
        )


if __name__ == "__main__":
    unittest.main()
