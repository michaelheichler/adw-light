import json
import sys
import time
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

from lib import blocker_state, own_writes

import adw_light

FLAGGED_PROSE = "We utilize this tool for the build.\n"
FLAGGED_RULE = "utilize"
STOP_SCAN_CAP_REASON = "stop_scan_cap"
SUBAGENT = "helper-agent"
SETUP_SPENT = 3600.0


class NestedProjectStopCases:
    event = "Stop"
    agent = ""

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        root = Path(workspace.name).resolve()
        project = root / "tproj"
        cls.nested = project / "sub"
        cls.nested.mkdir(parents=True)
        (project / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        cls.doc = project / "doc.md"
        cls.other = project / "other.md"
        cls.scratch = root / "scratch.md"
        for path in (cls.doc, cls.other, cls.scratch):
            path.write_text(FLAGGED_PROSE, encoding="utf-8")
        cls.settings = {
            "state_root": str(root / "state"),
            "ledger_root": str(root / "ledger"),
        }

    def payload(self):
        session = "s" + sha256(self.id().encode()).hexdigest()[:16]
        return {"session_id": session, "cwd": str(self.nested), "agent_id": self.agent}

    def stop(self, paths, started_at, tracked_by=None):
        payload = self.payload()
        owner = self.agent if tracked_by is None else tracked_by
        scope = blocker_state.BlockerScope(
            payload["session_id"], owner, self.settings["state_root"]
        )
        blocker_state.touch_paths(scope, [str(path) for path in paths])
        own_writes.note_written(
            payload["session_id"], owner, paths, self.settings["state_root"]
        )
        return adw_light.run(self.event, payload, self.settings, started_at=started_at)

    def not_checked_rows(self):
        ledger = Path(self.settings["ledger_root"]) / "ledger.jsonl"
        rows = [
            json.loads(line)
            for line in ledger.read_text(encoding="utf-8").splitlines()
            if line
        ]
        return [
            row
            for row in rows
            if row.get("session_id") == self.payload()["session_id"]
            and row.get("outcome") == "not_checked"
        ]

    def test_nested_cwd_scans_the_tracked_parent_project_file(self):
        """The test fails when a real bug enters the code it exercises."""
        result = self.stop([self.doc], time.monotonic())

        self.assertIn(self.doc.name, result["reason"])
        self.assertIn(FLAGGED_RULE, result["reason"])

    def test_nested_cwd_skips_a_sibling_scratch_file_outside_the_project(self):
        """A test must verify what the code does for its client, never how it does it."""
        result = self.stop([self.scratch], time.monotonic())

        self.assertNotIn("decision", result)

    def test_setup_that_spent_the_budget_records_the_unscanned_file_without_blocking(
        self,
    ):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        result = self.stop([self.doc], time.monotonic() - SETUP_SPENT)

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertNotEqual("block", result.get("decision"))
        self.assertEqual([(str(self.doc), STOP_SCAN_CAP_REASON)], rows)

    def test_file_left_unscanned_at_timeout_is_scanned_at_the_next_stop(self):
        """Act, then check the state of the system under test or its collaborators through the public API."""
        self.stop([self.doc], time.monotonic() - SETUP_SPENT)

        result = adw_light.run(
            self.event, self.payload(), self.settings, started_at=time.monotonic()
        )

        self.assertIn(FLAGGED_RULE, result["reason"])


class StopInNestedTempProject(NestedProjectStopCases, unittest.TestCase):
    def test_later_subagent_scope_records_the_unscanned_file_without_blocking(self):
        """Write a unit test for domain logic and algorithms."""
        result = self.stop(
            [self.doc], time.monotonic() - SETUP_SPENT, tracked_by=SUBAGENT
        )

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertNotEqual("block", result.get("decision"))
        self.assertEqual([(str(self.doc), STOP_SCAN_CAP_REASON)], rows)


class SubagentStopInNestedTempProject(NestedProjectStopCases, unittest.TestCase):
    event = "SubagentStop"
    agent = SUBAGENT


if __name__ == "__main__":
    unittest.main()
