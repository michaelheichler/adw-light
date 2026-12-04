import hashlib
import json
import sys
import unittest
from contextlib import nullcontext
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

run_hook = import_module("adw_light").run_hook
baseline = import_module("lib.baseline")
fixture_prose = import_module("lib.fixture_prose")
Finding = import_module("lib.findings").Finding
FakeGitView = import_module("lib.git_port").FakeGitView
imported_baseline = import_module("lib.imported_baseline")
Snapshot = imported_baseline.Snapshot
text_digest = imported_baseline.text_digest


BASELINE_TEXT = "The cache stores the result.\n"
FLAGGED_PROSE = "We " + "util" + "ize this tool " + "—" + " for the build.\n"
FIXTURE = "tests/fixtures/sample.md"
NOTES = "notes.md"
NOT_CHECKED = "not_checked"
WOULD_BLOCK = "would_block"


def finding_at_first_line(path):
    return Finding(
        family="prose",
        rule="ste_phrasal_verb",
        line=1,
        detail="machine detail",
        force=None,
        snippet="machine snippet",
        action="machine action",
        path=path,
        severity=None,
        tool_use_id=None,
    ).to_dict()


class DiffAndSearchLimitCases(unittest.TestCase):
    root: Path
    state: Path
    fixture: Path
    notes: Path
    inherited_notes: Path
    git: Any
    snapshot_blob: Path
    snapshot: Any
    search_candidates: tuple[str, ...]
    search_source: Any

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.state = cls.root / "state"
        cls.fixture = cls.root / FIXTURE
        cls.notes = cls.root / NOTES
        cls.inherited_notes = cls.root / "inherited.md"
        cls.fixture.parent.mkdir(parents=True)
        cls.fixture.write_text(BASELINE_TEXT, encoding="utf-8")
        cls.notes.write_text(BASELINE_TEXT, encoding="utf-8")
        cls.inherited_notes.write_text(FLAGGED_PROSE, encoding="utf-8")
        revision = {FIXTURE: BASELINE_TEXT, NOTES: BASELINE_TEXT}
        cls.git = FakeGitView(
            {
                "roots": {
                    str(cls.root): {
                        "disk": revision,
                        "index": revision,
                        "revisions": {"head": revision},
                        "refs": {"HEAD": "head"},
                    },
                },
            }
        )
        cls.snapshot_blob = cls.root / "snapshot.txt"
        cls.snapshot_blob.write_text(BASELINE_TEXT, encoding="utf-8")
        cls.snapshot = Snapshot(text_digest(BASELINE_TEXT), cls.snapshot_blob)
        cls.search_candidates = tuple(
            f"tests/test_candidate_{number}.py"
            for number in range(fixture_prose.MAX_READ_FILES + 1)
        )
        cls.search_source = fixture_prose.Source(
            (FIXTURE,),
            lambda _name: cls.search_candidates,
            lambda _path: b"",
        )

    def session(self):
        return "s" + hashlib.sha256(self.id().encode()).hexdigest()[:20]

    def write_gate(self, path, content, source=None, diff_budget=False):
        payload = {
            "cwd": str(self.root),
            "session_id": self.session(),
            "hook_event_name": "PreToolUse",
            "tool_name": "Write",
            "agent_id": "agent-1",
            "agent_type": "adw-test-writer",
            "tool_input": {"file_path": str(path), "content": content},
        }
        source_patch = (
            mock.patch.object(fixture_prose, "disk_source", return_value=source)
            if source is not None
            else nullcontext()
        )
        budget_patch = (
            mock.patch.object(baseline, "remaining", return_value=0.0)
            if diff_budget
            else nullcontext()
        )
        with source_patch, budget_patch:
            return run_hook(
                "PreToolUse", payload, state_dir=self.state, git_view=self.git
            )

    def write_decisions_with_diff_clocks(self, path, content):
        with mock.patch.object(baseline, "remaining", return_value=None):
            fast = self.write_gate(path, content)
        with mock.patch.object(baseline, "remaining", side_effect=baseline.OutOfTime):
            expired = self.write_gate(path, content)
        return self.decision(fast), self.decision(expired)

    def ledger_rows(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines()
        rows = (json.loads(line) for line in lines if line.strip())
        return [row for row in rows if row.get("session_id") == self.session()]

    @staticmethod
    def decision(response):
        return response.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_run_out_diff_budget_yields_no_owned_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        finding = finding_at_first_line(str(self.notes))
        clock = (0.0, 0.0, 0.0, 0.0, 9.999999)
        with mock.patch.object(baseline.time, "monotonic", side_effect=clock):
            owned, inherited = baseline.split_with_snapshot(
                self.notes,
                [finding],
                {"baseline": "report"},
                self.snapshot,
                FLAGGED_PROSE,
                until=10.0,
            )

        self.assertEqual(([], [finding]), (owned, inherited))

    def test_run_out_diff_budget_writes_one_not_checked_row(self):
        """A test must verify what the code does for its client, never how it does it."""
        response = self.write_gate(self.notes, FLAGGED_PROSE, diff_budget=True)
        rows = [
            (row.get("session_id"), row.get("path"), row.get("reason"))
            for row in self.ledger_rows()
            if row.get("outcome") == NOT_CHECKED
        ]

        expected = [(self.session(), str(self.notes), "diff_budget")], None

        self.assertEqual(expected, (rows, self.decision(response)))

    def test_fixture_search_past_its_limit_writes_one_not_checked_row(self):
        """A test must verify what the code does for its client, never how it does it."""
        response = self.write_gate(
            self.fixture, FLAGGED_PROSE, source=self.search_source
        )
        rows = [
            (row.get("path"), row.get("reason"))
            for row in self.ledger_rows()
            if row.get("outcome") == NOT_CHECKED
        ]

        expected = [(str(self.fixture), "search_limit")], None

        self.assertEqual(expected, (rows, self.decision(response)))

    def test_fixture_search_past_its_limit_keeps_prose_findings_report_only(self):
        """A test must verify what the code does for its client, never how it does it."""
        response = self.write_gate(
            self.fixture, FLAGGED_PROSE, source=self.search_source
        )
        outcomes = {
            row["outcome"]
            for row in self.ledger_rows()
            if row.get("path") == str(self.fixture)
            and row.get("outcome") != NOT_CHECKED
        }

        self.assertEqual((None, {WOULD_BLOCK}), (self.decision(response), outcomes))

    def test_same_input_passes_with_a_fast_and_an_expiring_clock(self):
        """A test must verify what the code does for its client, never how it does it."""
        decisions = self.write_decisions_with_diff_clocks(
            self.inherited_notes, FLAGGED_PROSE
        )

        self.assertEqual((None, None), decisions)


if __name__ == "__main__":
    unittest.main()
