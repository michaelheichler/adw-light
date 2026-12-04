from __future__ import annotations

import json
import unittest
from pathlib import Path

from fake_repo_home import DENY, PASSED, README, FakeRepoCase, Repo

BLOCK = "block"
FILE_TOO_LONG = "file_too_long"
HARD_CODED_PATH = "hard_coded_path"
IGNORED = "ignored"
NOT_CHECKED = "not_checked"
PLAIN = "plain"
TOOL_OUTPUT_SHARE = "tool_output_share"


class ShareGuessRegressions(FakeRepoCase):
    root: Path
    home: Path
    state: Path
    projects: dict[str, Repo]

    @classmethod
    def setUpClass(cls):
        cls.projects = {
            PLAIN: Repo(README),
            IGNORED: Repo({**README, ".gitignore": "*.out\n*.log\n"}),
        }
        super().setUpClass()

    def ledger_rows(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return [
            row
            for line in lines
            if line.strip()
            and (row := json.loads(line)).get("session_id") == self.session()
        ]

    def output_statements(self):
        protected = str(self.home / ".adw-lite" / "cache" / "plugin" / "adw-light")
        return "TARGET = " + repr(protected) + "\nprint(TARGET)\n"

    def test_tool_output_share_gives_a_note_and_lifts_no_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        content = "trace.py:1: output\n" * 600 + "1\n" * 401

        verdict = self.write(PLAIN, "trace.py", content)

        rows = sorted(
            (
                row.get("rule"),
                row.get("outcome"),
                row.get("session_id"),
                row.get("path"),
            )
            for row in self.ledger_rows()
            if row.get("rule") in {FILE_TOO_LONG, TOOL_OUTPUT_SHARE}
        )
        path = str(self.root / PLAIN / "trace.py")
        self.assertEqual(
            (
                (DENY, [FILE_TOO_LONG]),
                [
                    (FILE_TOO_LONG, BLOCK, self.session(), path),
                    (TOOL_OUTPUT_SHARE, NOT_CHECKED, self.session(), path),
                ],
            ),
            (verdict, rows),
        )

    def test_out_or_log_file_classifier_scans_dense_linguist_text_suffix(self):
        """A test must verify what the code does for its client, never how it does it."""
        content = self.output_statements() + "\x01" * 100

        verdict = self.write(PLAIN, "result.dats", content)

        self.assertEqual((DENY, [HARD_CODED_PATH]), verdict)

    def test_unignored_out_or_log_file_is_scanned_even_when_it_reads_as_statements(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.write(PLAIN, "result.out", self.output_statements())

        self.assertEqual((DENY, [HARD_CODED_PATH]), verdict)

    def test_ignored_out_or_log_file_that_reads_as_code_keeps_its_path_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.write(IGNORED, "result.log", self.output_statements())

        self.assertEqual((DENY, [HARD_CODED_PATH]), verdict)

    def test_ignored_out_or_log_file_with_plain_output_stays_exempt(self):
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.write(IGNORED, "result.out", "Build completed successfully.\n")

        self.assertEqual(PASSED, verdict)


if __name__ == "__main__":
    unittest.main()
