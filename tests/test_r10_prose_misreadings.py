import importlib
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))
scan_all = importlib.import_module("lib.scanner").scan_all


class ProseMisreadingTests(unittest.TestCase):
    def test_default_variants_off_are_no_phrasal_verbs(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scan_all(
            "notes.md",
            "The rule defaults off.\n\nThe other rule defaulted off.",
        )

        self.assertNotIn("ste_phrasal_verb", [row["rule"] for row in findings])

    def test_true_phrasal_verbs_still_fire(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scan_all(
            "notes.md",
            "We spin up the job before the run.\n\nWe reach out to the team.",
        )

        self.assertEqual(
            ["ste_phrasal_verb", "ste_phrasal_verb"],
            [row["rule"] for row in findings if row["rule"] == "ste_phrasal_verb"],
        )

    def test_colons_before_inline_lists_are_no_openers(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scan_all(
            "notes.md",
            "These readers call it: config.py and stop.py.\n\n"
            "We check these values: speed, size and cost.",
        )

        self.assertNotIn("throat_clearing_opener", [row["rule"] for row in findings])

    def test_true_opener_still_blocks_and_a_counted_list_still_passes(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scan_all(
            "notes.md",
            "Here is the thing: it fails.\n\nCheck three things: speed, size and cost.",
        )

        self.assertEqual(
            ["throat_clearing_opener"],
            [
                row["rule"]
                for row in findings
                if row["rule"] == "throat_clearing_opener"
            ],
        )


if __name__ == "__main__":
    unittest.main()
