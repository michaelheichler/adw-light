import importlib.util
import json
import os
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_runner():
    runner_path = ROOT / "tools" / "run_tests.py"
    spec = importlib.util.spec_from_file_location("r13_run_tests", runner_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(runner_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUNNER = load_runner()


def run_with_elapsed(state_root, commit, elapsed):
    stamp = state_root / "suite-passes" / f"{commit}.json"
    with (
        patch.object(RUNNER, "clean_commit", side_effect=(commit, commit)),
        patch.object(RUNNER, "committed_tree", return_value=nullcontext(ROOT)),
        patch.object(RUNNER, "run_suite", return_value=(0, 1, elapsed)),
        patch.dict(os.environ, {"ADW_STATE_ROOT": str(state_root)}),
        patch.object(sys, "argv", ["run_tests.py"]),
    ):
        status = RUNNER.main()
    payload = json.loads(stamp.read_text()) if stamp.exists() else None
    return status, payload


class SuiteLimitTests(unittest.TestCase):
    state_root: Path

    @classmethod
    def setUpClass(cls):
        state = TemporaryDirectory()
        cls.addClassCleanup(state.cleanup)
        cls.state_root = Path(state.name)

    def test_suite_of_300_seconds_or_longer_writes_no_stamp_and_exits_non_zero(self):
        """A test must verify what the code does for its client, never how it does it."""
        status, stamp = run_with_elapsed(self.state_root, "at-limit", 300.0)

        self.assertEqual((status != 0, stamp), (True, None))

    def test_passing_suite_under_300_seconds_writes_the_stamp(self):
        """A test must verify what the code does for its client, never how it does it."""
        status, stamp = run_with_elapsed(self.state_root, "under-limit", 299.9)

        self.assertEqual((status, stamp["wall_seconds"]), (0, 299.9))


if __name__ == "__main__":
    unittest.main()
