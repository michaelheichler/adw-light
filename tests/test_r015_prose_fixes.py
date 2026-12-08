import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from lib import prose_language, scanner


SEMICOLON = "prose_semicolon"
DOC_REFERENCE = "unresolved_doc_reference"
GERMAN = "de"
ENGLISH = "en"
WHY_REASON = "the offset exists, because the vendor API counts pages from one"
CALLED_LINE = "\nexport function fill() {}\n"


def rules_of(name: str, text: str) -> set:
    return {row["rule"] for row in scanner.scan_all(name, text, None)}


def lint_switch(head_rules: str, reason: str) -> str:
    return "// eslint-disable-next-line " + head_rules + " -- " + reason + "\nconsole.log(1);\n"


def doc_comment(body: str) -> str:
    return "/** " + body + " */" + CALLED_LINE


class SemicolonsInToolSwitches(unittest.TestCase):
    def test_semicolon_in_the_switch_head_gives_no_semicolon_row(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        rules = rules_of("fixture.js", lint_switch("no-console;no-alert", WHY_REASON))

        self.assertNotIn(SEMICOLON, rules)

    def test_semicolon_in_the_switch_reason_still_gives_a_semicolon_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        reason = "the offset exists; the vendor API counts pages from one"

        rules = rules_of("fixture.js", lint_switch("no-console", reason))

        self.assertIn(SEMICOLON, rules)


class DoubleBacktickCodeInLanguageDetection(unittest.TestCase):
    def test_german_words_only_inside_a_double_backtick_span_do_not_count(self) -> None:
        """Feed input, check the return value."""
        text = "The build ``und der die das ist nicht`` runs first."

        signal = prose_language.paragraph_signal(text)

        self.assertEqual(signal.language, ENGLISH)

    def test_german_words_outside_the_span_still_count(self) -> None:
        """Feed input, check the return value."""
        signal = prose_language.paragraph_signal("Der ``build`` und die das ist nicht gut.")

        self.assertEqual(signal.language, GERMAN)

    def test_backticks_split_by_a_line_break_stay_literal(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        signal = prose_language.paragraph_signal("The build `und der\ndie das ist nicht` runs.")

        self.assertEqual(signal.language, GERMAN)


class DoubleBacktickCodeInDocReferences(unittest.TestCase):
    def test_link_only_inside_a_double_backtick_span_gives_no_reference_row(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        rules = rules_of("fill.js", doc_comment("Calls ``[missing]`` first."))

        self.assertNotIn(DOC_REFERENCE, rules)

    def test_link_outside_any_span_still_gives_a_reference_row(self) -> None:
        """Use a parameterized test for several inputs."""
        bodies = ("Calls ``x`` then [missing] first.", "Calls ``[missing] first.")
        for body in bodies:
            with self.subTest(body=body):
                rules = rules_of("fill.js", doc_comment(body))

                self.assertIn(DOC_REFERENCE, rules)


if __name__ == "__main__":
    unittest.main()
