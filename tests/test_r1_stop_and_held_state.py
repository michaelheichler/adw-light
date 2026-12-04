import importlib
import json
import sys
import unittest
from hashlib import sha256
from itertools import chain, repeat
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

blocker_state = importlib.import_module("lib.blocker_state")
end_turn = importlib.import_module("lib.end_turn")
own_writes = importlib.import_module("lib.own_writes")
session_state = importlib.import_module("lib.session_state")
FakeGitView = importlib.import_module("lib.git_port").FakeGitView
adw_light = importlib.import_module("adw_light")
run_hook = adw_light.run_hook

CLEAN_PROSE = "The build reads the plan and writes the report.\n"
FLAGGED_PROSE = "We utilize this tool for the build.\n"
STOP_SCAN_CAP_REASON = "stop_scan_cap"
HELD_STATE_UNREADABLE_REASON = "held_state_unreadable"
HELD_VERDICT_KEY = "claude_candidate_journal_upheld"
BLOCKER_KEY = "unresolved_blockers"


class StopAndHeldStateRegressions(unittest.TestCase):
    root: Path
    work: Path
    first: Path
    second: Path
    state_dir: Path
    state_root: Path
    git: Any

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.work = cls.root / "work"
        cls.work.mkdir()
        cls.first = cls.work / "first.md"
        cls.second = cls.work / "second.md"
        cls.first.write_text(CLEAN_PROSE, encoding="utf-8")
        cls.second.write_text(CLEAN_PROSE, encoding="utf-8")
        cls.state_dir = cls.root / "adw-state"
        cls.state_root = cls.state_dir / "state"
        cls.git = FakeGitView({"roots": {}})

    def session(self):
        return "s" + sha256(self.id().encode()).hexdigest()[:20]

    def payload(self):
        return {
            "session_id": self.session(),
            "cwd": str(self.work),
            "hook_event_name": "Stop",
        }

    def scope(self):
        return blocker_state.BlockerScope(self.session(), "", self.state_root)

    def state_file(self):
        return self.state_root / self.session() / "state.json"

    def track(self, paths):
        blocker_state.touch_paths(self.scope(), [str(path) for path in paths])

    def stop_with_clock(self, ticks):
        def clock():
            return next(ticks)

        fake_time = SimpleNamespace(monotonic=clock)
        with (
            mock.patch.object(adw_light, "monotonic", return_value=0.0),
            mock.patch.object(end_turn, "time", fake_time),
        ):
            return run_hook(
                "Stop", self.payload(), state_dir=self.state_dir, git_view=self.git
            )

    def damage_state(self, key, value):
        state_file = self.state_file()
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state[key] = value
        state_file.write_text(json.dumps(state), encoding="utf-8")

    def not_checked_rows(self):
        ledger = self.state_dir / "ledger" / "ledger.jsonl"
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
            if row.get("session_id") == self.session()
            and row.get("outcome") == "not_checked"
        ]

    def test_expired_stop_cap_gives_each_unscanned_file_a_not_checked_row_and_no_block(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        own_writes.note_written(
            self.session(), "", [self.first, self.second], self.state_root
        )
        self.track([self.first, self.second])
        ticks = chain((0.0, 0.0, 7.0), repeat(7.0))

        result = self.stop_with_clock(ticks)

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertNotEqual("block", result.get("decision"))
        self.assertCountEqual(
            [
                (str(self.first), STOP_SCAN_CAP_REASON),
                (str(self.second), STOP_SCAN_CAP_REASON),
            ],
            rows,
        )

    def test_files_scanned_before_the_cap_keep_their_verdict(self):
        """The test fails when a real bug enters the code it exercises."""
        self.first.write_text(FLAGGED_PROSE, encoding="utf-8")
        self.addCleanup(self.first.write_text, CLEAN_PROSE, encoding="utf-8")
        own_writes.note_written(
            self.session(), "", [self.first, self.second], self.state_root
        )
        self.track([self.first, self.second])
        ticks = chain((0.0, 0.0, 0.0, 7.0), repeat(7.0))

        result = self.stop_with_clock(ticks)

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertEqual("block", result.get("decision"))
        self.assertEqual([(str(self.second), STOP_SCAN_CAP_REASON)], rows)

    def test_unreadable_held_verdict_releases_the_turn_with_one_row(self):
        """Feed input, check the return value."""
        session_state.write_state(
            self.session(), {HELD_VERDICT_KEY: []}, self.state_root
        )
        self.damage_state(HELD_VERDICT_KEY, {"damaged": True})

        result = run_hook(
            "Stop", self.payload(), state_dir=self.state_dir, git_view=self.git
        )

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertNotEqual("block", result.get("decision"))
        self.assertEqual([(str(self.state_file()), HELD_STATE_UNREADABLE_REASON)], rows)

    def test_unreadable_blocker_state_releases_the_turn_with_one_row(self):
        """Feed input, check the return value."""
        session_state.write_state(self.session(), {BLOCKER_KEY: {}}, self.state_root)
        self.damage_state(BLOCKER_KEY, ["damaged"])

        result = run_hook(
            "Stop", self.payload(), state_dir=self.state_dir, git_view=self.git
        )

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertNotEqual("block", result.get("decision"))
        self.assertEqual([(str(self.state_file()), HELD_STATE_UNREADABLE_REASON)], rows)

    def test_damaged_journal_state_file_releases_the_turn_with_one_row_and_is_not_rewritten(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        session_state.write_state(self.session(), {}, self.state_root)
        state_file = self.state_file()
        state_file.write_text("{", encoding="utf-8")
        before = state_file.read_bytes()

        result = run_hook(
            "Stop", self.payload(), state_dir=self.state_dir, git_view=self.git
        )

        rows = [(row.get("path"), row.get("reason")) for row in self.not_checked_rows()]
        self.assertNotEqual("block", result.get("decision"))
        self.assertEqual([(str(state_file), HELD_STATE_UNREADABLE_REASON)], rows)
        self.assertEqual(before, state_file.read_bytes())


if __name__ == "__main__":
    unittest.main()
