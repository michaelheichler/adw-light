import json
import os
import unittest
from pathlib import Path
from unittest import mock

from in_memory_hook import DENY, TEST_WRITER, InMemoryHookCase
from lib.declared_tests import declares_tests
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY, PRINCIPLE

CITATION = "Principle: " + PRINCIPLE
KOTLIN_HOLLOW = f"""class CalculatorTest {{
    // {CITATION}
    @Test
    fun `adds values`() {{
        Calculator().add(1, 2)
    }}
}}
"""
JAVASCRIPT_HOLLOW = f"""// {CITATION}
test('adds values', () => {{
  calculate();
}});
"""


class DeclarationGrammarTests(InMemoryHookCase):
    root: Path
    home: Path
    state: Path
    work: Path
    language = True

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_declarations_come_from_the_grammar_by_linguist_name(self):
        """A test must verify what the code does for its client, never how it does it."""
        cases = (
            ("tests/example.pyw", "def test_works():\n    pass\n"),
            ("tests/example.rs", "#[test]\nfn works() {}\n"),
            (
                "tests/example_test.go",
                "package example\nfunc TestWorks(t *testing.T) {}\n",
            ),
            ("tests/example.test.js", "it('works', () => {});\n"),
            ("tests/other.test.js", "test('works', () => {});\n"),
        )

        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=False):
            declared = tuple(declares_tests(path, source) for path, source in cases)

        self.assertEqual((True, True, True, True, True), declared)

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_parse_failure_is_report_only_with_no_regex_fallback(self):
        """A test must verify what the code does for its client, never how it does it."""
        malformed = "def test_incomplete(:\n    assert True\n"

        path = self.work / "incomplete.py"

        decision, _ = self.write(path, malformed, agent_type="general-purpose")
        ledger = self.state / "ledger" / "ledger.jsonl"
        rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
        notes = [
            (row.get("reason"), row.get("outcome"))
            for row in rows
            if row.get("path") == str(path) and row.get("event") == "reduced_precision"
        ]

        self.assertEqual((None, [("syntax_error", None)]), (decision, notes))

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_hollow_test_units_come_from_the_grammar(self):
        """A test must verify what the code does for its client, never how it does it."""
        decision, rules = self.write(
            self.work / "CalculatorTest.kt", KOTLIN_HOLLOW, agent_type=TEST_WRITER
        )

        self.assertEqual((DENY, True), (decision, "hollow_test" in rules))


class MissingGrammarTests(InMemoryHookCase):
    root: Path
    home: Path
    state: Path
    work: Path

    def test_hollow_check_without_a_grammar_is_report_only(self):
        """A test must verify what the code does for its client, never how it does it."""
        decision, _ = self.write(
            self.work / "example.test.js", JAVASCRIPT_HOLLOW, agent_type=TEST_WRITER
        )
        ledger = self.state / "ledger" / "ledger.jsonl"
        rows = [
            json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
        ]
        outcomes = [row["outcome"] for row in rows if row.get("rule") == "hollow_test"]

        self.assertEqual((None, ["would_block"]), (decision, outcomes))


if __name__ == "__main__":
    unittest.main()
