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

from lib import blocker_state, end_turn, own_writes
from lib.config import payload_hook_config

import adw_light

EXPIRED = 0.0
OPEN = float("inf")
SETUP_SPENT = 3600.0
PREVIEW_LIMIT = 3
SCRATCH_COUNT = 100
FLAGGED_PROSE = "We utilize this tool for the build.\n"
FLAGGED_RULE = "utilize"
CLEAN_PROSE = "The build reads the plan and writes the report.\n"
DUPLICATE_PROSE = (
    "The build reads the plan file, checks each step, and writes one report per run.\n"
    * 4
)
DUPLICATE_RULE = "duplicate_file_content"
STOP_SCAN_CAP_REASON = "stop_scan_cap"
PENDING_MARKER = "held_check_marker"
MISSING_NAME = "null"
FIRST = "alpha-agent"
SECOND = "bravo-agent"
THIRD = "charlie-agent"


class StopAfterDeadline(unittest.TestCase):
    state: str
    work: Path
    clean: Path
    flagged: list[Path]
    single: Path
    copies: list[Path]
    scratch: Path
    missing: Path
    probes: list[Path]

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        root = Path(workspace.name).resolve()
        cls.state = str(root / "state")
        cls.work = root / "work"
        scratch = root / "scratch"
        cls.work.mkdir()
        scratch.mkdir()
        cls.clean = cls.work / "clean.md"
        cls.clean.write_text(CLEAN_PROSE, encoding="utf-8")
        cls.flagged = [cls.work / f"flagged{index}.md" for index in range(4)]
        cls.single = cls.work / "single.md"
        cls.copies = [cls.work / "copy_a.md", cls.work / "copy_b.md"]
        cls.scratch = scratch / "probe.md"
        cls.missing = root / "gone" / MISSING_NAME
        cls.probes = [scratch / f"probe{index}.md" for index in range(SCRATCH_COUNT)]
        for path in [*cls.flagged, cls.single, cls.scratch, *cls.probes]:
            path.write_text(FLAGGED_PROSE, encoding="utf-8")
        for path in cls.copies:
            path.write_text(DUPLICATE_PROSE, encoding="utf-8")

    def payload(self, agent=""):
        session = "s" + sha256(self.id().encode()).hexdigest()[:16]
        return {"session_id": session, "cwd": str(self.work), "agent_id": agent}

    def config(self):
        return payload_hook_config({"state_root": self.state}, self.payload())

    def scope(self, agent):
        return blocker_state.BlockerScope(
            self.payload()["session_id"], agent, self.state
        )

    def track(self, agent, paths):
        blocker_state.touch_paths(self.scope(agent), [str(path) for path in paths])
        own_writes.note_written(
            self.payload()["session_id"], agent, paths, self.state
        )

    def queued(self, agent):
        return blocker_state.queued_scopes(
            self.payload()["session_id"], self.state
        ).get(agent)

    def foreign(self, until, clock=None):
        return end_turn.foreign_outcome(
            self.payload(), self.config(), "", until=until, clock=clock
        )

    def clock_running_out_after_first_scope_settles(self, until):
        def now():
            first = self.queued(FIRST)
            return until if first is None or not first.paths else until - 1.0

        return now

    def names_in(self, note, paths):
        return [path.name for path in paths if path.name in note]

    def not_checked_rows(self):
        ledger = Path(self.state).parent / "ledger" / "ledger.jsonl"
        if not ledger.exists():
            return []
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

    def test_scopes_after_the_clock_runs_out_report_their_queued_files(self):
        """Keep one act."""
        self.track(FIRST, [self.clean])
        self.track(SECOND, self.flagged)
        self.track(THIRD, [self.single])
        until = time.monotonic() + SETUP_SPENT

        note = self.foreign(
            until, self.clock_running_out_after_first_scope_settles(until)
        ).notice

        self.assertIn(f"{SECOND}: {len(self.flagged)}", note)
        self.assertIn(f"{THIRD}: 1", note)
        self.assertEqual(PREVIEW_LIMIT, len(self.names_in(note, self.flagged)))
        self.assertIn(self.single.name, note)
        self.assertNotIn(FIRST, note)
        self.assertNotIn(FLAGGED_RULE, note)

    def test_deferred_scope_keeps_its_paths_tracked(self):
        """Name the bug."""
        self.track(SECOND, self.flagged)

        self.foreign(EXPIRED)

        self.assertEqual(
            [str(path) for path in self.flagged], self.queued(SECOND).paths
        )

    def test_deferred_paths_are_scanned_at_the_next_stop(self):
        """The test fails when a real bug enters the code it exercises."""
        self.track(SECOND, self.flagged)
        self.foreign(EXPIRED)

        reason = self.foreign(OPEN).reason

        self.assertIn(FLAGGED_RULE, reason)
        self.assertIn(SECOND, reason)

    def test_pending_only_scope_is_listed_and_keeps_its_blocker(self):
        """Feed input, check the return value."""
        blocker_state.set_pending(self.scope(SECOND), "<turn>", PENDING_MARKER)

        note = self.foreign(EXPIRED).notice

        self.assertIn(SECOND, note)
        self.assertTrue(self.queued(SECOND).has_pending)

    def test_pending_only_blocker_is_reported_at_the_next_stop(self):
        """Write a unit test for domain logic and algorithms."""
        blocker_state.set_pending(self.scope(SECOND), "<turn>", PENDING_MARKER)
        self.foreign(EXPIRED)

        reason = self.foreign(OPEN).reason

        self.assertIn(PENDING_MARKER, reason)

    def test_parent_stop_after_the_deadline_lists_its_own_and_subagent_files(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.track("", [self.single])
        self.track(SECOND, self.flagged)
        self.track(THIRD, [self.clean])

        result = adw_light.run(
            "Stop",
            self.payload(),
            {"state_root": self.state},
            started_at=time.monotonic() - SETUP_SPENT,
        )

        note = result.get("systemMessage", "")
        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        expected_paths = [self.single, *self.flagged, self.clean]
        self.assertNotEqual("block", result.get("decision"))
        self.assertIn(self.single.name, note)
        self.assertIn(SECOND, note)
        self.assertIn(THIRD, note)
        self.assertNotIn(FLAGGED_RULE, note)
        self.assertCountEqual(
            [(str(path), STOP_SCAN_CAP_REASON) for path in expected_paths], rows
        )

    def test_subagent_stop_after_the_deadline_lists_its_files_and_keeps_them(self):
        """Use output based if the code returns a value."""
        self.track(SECOND, self.flagged)

        outcome = end_turn.stop_outcome(
            self.payload(SECOND), self.config(), hook="subagent_stop", until=EXPIRED
        )

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertEqual("", outcome.reason)
        self.assertEqual(
            PREVIEW_LIMIT, len(self.names_in(outcome.notice, self.flagged))
        )
        self.assertEqual(
            [str(path) for path in self.flagged], self.queued(SECOND).paths
        )
        self.assertCountEqual(
            [(str(path), STOP_SCAN_CAP_REASON) for path in self.flagged], rows
        )

    def test_duplicate_check_left_by_the_deadline_blocks_at_the_next_stop(self):
        """Unit test domain code."""
        self.track(SECOND, self.copies)
        blocker_state.set_pending(
            self.scope(SECOND), blocker_state.BATCH_KEY, PENDING_MARKER
        )
        self.foreign(EXPIRED)

        reason = self.foreign(OPEN).reason

        self.assertIn(DUPLICATE_RULE, reason)

    def test_deferred_preview_leaves_out_scratch_and_missing_files(self):
        """Compute expected values independently."""
        self.track(SECOND, [self.scratch, self.missing, self.single])

        note = self.foreign(EXPIRED).notice

        self.assertIn(f"{SECOND}: 1", note)
        self.assertIn(self.single.name, note)
        self.assertNotIn(self.scratch.name, note)
        self.assertNotIn(MISSING_NAME, note)

    def test_deferred_scope_holding_only_scratch_files_is_not_listed(self):
        """Keep one act."""
        self.track(SECOND, [self.scratch, self.missing])

        note = self.foreign(EXPIRED).notice

        self.assertEqual("", note)

    def test_deferred_scope_with_many_scratch_and_missing_files_is_not_listed(self):
        """Name the bug."""
        self.track(SECOND, [*self.probes[:4], self.missing])

        note = self.foreign(EXPIRED).notice

        self.assertEqual("", note)

    def test_deferred_count_covers_only_real_files_among_many_scratch_files(self):
        """Use precomputed results from the domain."""
        real = [self.single, self.clean, self.flagged[0]]
        self.track(SECOND, [*self.probes, *real])

        note = self.foreign(EXPIRED).notice

        self.assertIn(f"{SECOND}: {len(real)}", note)
        self.assertNotIn(self.probes[0].name, note)


if __name__ == "__main__":
    unittest.main()
