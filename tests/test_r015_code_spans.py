import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from lib import scanner


SEMICOLON = "prose_semicolon"
DASH = "banned_dash"
DICTION = "inflated_diction"
EM_DASH = "—"

INSIDE_DOUBLE_SPAN = (
    ("- Pick ``sorted(a; b)`` when a list is wanted, then sort it.\n", SEMICOLON),
    ("- Use ``a `x`; b`` here as the call form.\n", SEMICOLON),
    ("Run ``a " + EM_DASH + " b`` before the build starts.\n", DASH),
    ("Call ``we leverage this`` from the shell when the build runs.\n", DICTION),
)

OUTSIDE_ANY_SPAN = (
    ("- Pick sorted(a; b) when a list is wanted, then sort it.\n", SEMICOLON),
    ("- Pick ``sorted(x)`` when a list is wanted; use ``list.sort(...)`` otherwise.\n", SEMICOLON),
    ("Run ``a`` before the build " + EM_DASH + " it starts.\n", DASH),
    ("We leverage ``x`` from the shell when the build runs.\n", DICTION),
)

UNCLOSED_RUNS = (
    "The ``x tick stays literal; the clause still joins.\n",
    "Write ``a` and stop; the clause joins here.\n",
)


def markdown_rules(text: str) -> set:
    return {row["rule"] for row in scanner.scan_all("notes.md", text, None)}


class DoubleBacktickSpans(unittest.TestCase):
    def test_text_only_inside_a_double_backtick_span_gives_no_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, rule in INSIDE_DOUBLE_SPAN:
            with self.subTest(text=text):
                rules = markdown_rules(text)

                self.assertNotIn(rule, rules)

    def test_the_same_text_outside_a_span_still_gives_its_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, rule in OUTSIDE_ANY_SPAN:
            with self.subTest(text=text):
                rules = markdown_rules(text)

                self.assertIn(rule, rules)

    def test_a_double_run_without_a_closing_run_stays_literal(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        for text in UNCLOSED_RUNS:
            with self.subTest(text=text):
                rules = markdown_rules(text)

                self.assertIn(SEMICOLON, rules)


if __name__ == "__main__":
    unittest.main()
