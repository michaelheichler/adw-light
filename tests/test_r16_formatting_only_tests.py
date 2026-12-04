from __future__ import annotations

import unittest
from pathlib import Path

from fake_repo_home import Repo, repo_state
from in_memory_hook import TEST_WRITER, InMemoryHookCase, decision_of
from lib.format_units import unit_key
from lib.git_port import FakeGitView
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY

CITATION_RULE = "test_principle_citation"
PYTHON_REPORT_RULES = [CITATION_RULE, "wording_test_gap"]
PRINCIPLE = (
    "A test must verify what the code does for its client, never how it does it."
)
SPACING_PATH = "tests/test_spacing.py"
SPACING_HEAD = """def test_total():
    value = sum([1, 2])
    assert value == 3
"""
SPACING_AFTER = """def test_total( ):
    value=sum( [ 1, 2 ] )
    assert  value == 3
"""

LINE_JOIN_PATH = "tests/test_line_join.py"
LINE_JOIN_HEAD = """def test_total():
    value = sum(
        [1, 2],
    )
    assert value == 3
"""
LINE_JOIN_AFTER = """def test_total():
    value = sum([1, 2])
    assert value == 3
"""

LINE_SPLIT_PATH = "tests/test_line_split.py"
LINE_SPLIT_HEAD = LINE_JOIN_AFTER
LINE_SPLIT_AFTER = LINE_JOIN_HEAD

QUOTE_STYLE_PATH = "tests/test_quote_style.py"
QUOTE_STYLE_HEAD = """def test_parse():
    value = parse('x')
    assert value == 1
"""
QUOTE_STYLE_AFTER = """def test_parse():
    value = parse("x")
    assert value == 1
"""

TRAILING_COMMA_PATH = "tests/test_trailing_comma.py"
TRAILING_COMMA_HEAD = """def test_total():
    value = sum([1, 2])
    assert value == 3
"""
TRAILING_COMMA_AFTER = """def test_total():
    value = sum([1, 2,])
    assert value == 3
"""

PARENTHESES_PATH = "tests/test_parentheses.py"
PARENTHESES_HEAD = """def test_total():
    assert (sum([1, 2]) == 3)
"""
PARENTHESES_AFTER = """def test_total():
    assert sum([1, 2]) == 3
"""

TOKEN_PATH = "tests/test_changed_token.py"
TOKEN_HEAD = """def test_total():
    assert sum([1, 2]) == 3
"""
TOKEN_AFTER = """def test_total():
    assert sum([1, 2]) == 4
"""

REMOVED_CITATION_PATH = "tests/test_removed_citation.py"
REMOVED_CITATION_HEAD = f'''def test_total():
    """{PRINCIPLE}"""
    assert sum([1, 2]) == 3
'''
REMOVED_CITATION_AFTER = """def test_total():
    assert sum([1, 2]) == 3
"""

COMMENT_PATH = "tests/test_comment.py"
COMMENT_HEAD = """def test_total():
    # Explain expected total
    assert sum([1, 2]) == 3
"""
COMMENT_WHITESPACE_AFTER = """def test_total():
    #   Explain   expected total
    assert sum([1, 2]) == 3
"""
COMMENT_TEXT_AFTER = """def test_total():
    # Explain expected subtotal
    assert sum([1, 2]) == 3
"""
COMMENT_REMOVED_AFTER = """def test_total():
    assert sum([1, 2]) == 3
"""

UNPARSABLE_PATH = "tests/test_unparsable.py"
UNPARSABLE_HEAD = """def test_total(:
    assert  value == 3
"""
UNPARSABLE_AFTER = """def test_total(:
        assert  value == 3
"""

PARSERLESS_PATH = "tests/example.test.js"
PARSERLESS_HEAD = """test('total', () => {
  expect(sum([1, 2])).toBe(3);
});
"""
PARSERLESS_AFTER = """test('total', () => {
    expect(sum([1, 2])).toBe(3);
});
"""

GRAMMAR_PATH = "tests/formatting.test.js"
GRAMMAR_HEAD = """test('total', () => {
  expect(sum([1, 2])).toBe(3);
});
"""
GRAMMAR_AFTER = """test('total', () => { expect(sum([1, 2])).toBe(3); });
"""

PYTHON_HEAD_FILES = {
    SPACING_PATH: SPACING_HEAD,
    LINE_JOIN_PATH: LINE_JOIN_HEAD,
    LINE_SPLIT_PATH: LINE_SPLIT_HEAD,
    QUOTE_STYLE_PATH: QUOTE_STYLE_HEAD,
    TRAILING_COMMA_PATH: TRAILING_COMMA_HEAD,
    PARENTHESES_PATH: PARENTHESES_HEAD,
    TOKEN_PATH: TOKEN_HEAD,
    REMOVED_CITATION_PATH: REMOVED_CITATION_HEAD,
    UNPARSABLE_PATH: UNPARSABLE_HEAD,
    PARSERLESS_PATH: PARSERLESS_HEAD,
}


class PythonUnitKeyTests(unittest.TestCase):
    def test_whitespace_only_comment_changes_keep_the_python_unit_key_equal(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(
            unit_key(
                COMMENT_PATH,
                COMMENT_HEAD,
                1,
                len(COMMENT_HEAD.splitlines()),
            ),
            unit_key(
                COMMENT_PATH,
                COMMENT_WHITESPACE_AFTER,
                1,
                len(COMMENT_WHITESPACE_AFTER.splitlines()),
            ),
        )

    def test_changed_comment_text_changes_the_python_unit_key(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertNotEqual(
            unit_key(
                COMMENT_PATH,
                COMMENT_HEAD,
                1,
                len(COMMENT_HEAD.splitlines()),
            ),
            unit_key(
                COMMENT_PATH,
                COMMENT_TEXT_AFTER,
                1,
                len(COMMENT_TEXT_AFTER.splitlines()),
            ),
        )

    def test_removed_comment_text_changes_the_python_unit_key(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertNotEqual(
            unit_key(
                COMMENT_PATH,
                COMMENT_HEAD,
                1,
                len(COMMENT_HEAD.splitlines()),
            ),
            unit_key(
                COMMENT_PATH,
                COMMENT_REMOVED_AFTER,
                1,
                len(COMMENT_REMOVED_AFTER.splitlines()),
            ),
        )

    def test_removing_a_citation_docstring_changes_the_python_unit_key(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertNotEqual(
            unit_key(
                REMOVED_CITATION_PATH,
                REMOVED_CITATION_HEAD,
                1,
                len(REMOVED_CITATION_HEAD.splitlines()),
            ),
            unit_key(
                REMOVED_CITATION_PATH,
                REMOVED_CITATION_AFTER,
                1,
                len(REMOVED_CITATION_AFTER.splitlines()),
            ),
        )


class FormattingOnlyPythonTests(InMemoryHookCase):
    work: Path

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for relative, content in PYTHON_HEAD_FILES.items():
            path = cls.work / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    def git_view(self):
        return FakeGitView(
            {"roots": {str(self.work): repo_state(Repo(PYTHON_HEAD_FILES))}}
        )

    def formatting_verdict(self, relative: str, content: str):
        return self.write(self.work / relative, content, agent_type=TEST_WRITER)

    def write_and_stop(self, relative: str, content: str):
        path = self.work / relative
        tool_input = {"file_path": str(path), "content": content}
        payload = {
            "cwd": str(self.work),
            "tool_name": "Write",
            "agent_type": TEST_WRITER,
            "tool_input": tool_input,
        }
        write_response = self.respond("PreToolUse", payload)
        path.write_text(content, encoding="utf-8")
        self.respond(
            "PostToolUse",
            {**payload, "tool_response": {"filePath": str(path)}},
        )
        stop_response = self.respond(
            "Stop",
            {
                "cwd": str(self.work),
                "agent_type": TEST_WRITER,
                "last_assistant_message": "Done.",
            },
        )
        return (
            decision_of(write_response),
            self.reported_rules(),
            stop_response.get("decision"),
        )

    def test_spacing_only_change_in_a_python_test_stays_inherited_and_does_not_block_stop(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.write_and_stop(SPACING_PATH, SPACING_AFTER)

        self.assertEqual(outcome, (None, PYTHON_REPORT_RULES, None))

    def test_ruff_style_reformat_leaves_every_unchanged_test_inherited(self):
        """Use a parameterized test for several inputs."""
        with self.subTest(format="line join"):
            self.assertEqual(
                self.formatting_verdict(LINE_JOIN_PATH, LINE_JOIN_AFTER),
                (None, PYTHON_REPORT_RULES),
            )
        with self.subTest(format="line split"):
            self.assertEqual(
                self.formatting_verdict(LINE_SPLIT_PATH, LINE_SPLIT_AFTER),
                (None, PYTHON_REPORT_RULES),
            )
        with self.subTest(format="quote style"):
            self.assertEqual(
                self.formatting_verdict(QUOTE_STYLE_PATH, QUOTE_STYLE_AFTER),
                (None, PYTHON_REPORT_RULES),
            )
        with self.subTest(format="trailing comma"):
            self.assertEqual(
                self.formatting_verdict(TRAILING_COMMA_PATH, TRAILING_COMMA_AFTER),
                (None, PYTHON_REPORT_RULES),
            )
        with self.subTest(format="redundant parentheses"):
            self.assertEqual(
                self.formatting_verdict(PARENTHESES_PATH, PARENTHESES_AFTER),
                (None, PYTHON_REPORT_RULES),
            )

    def test_one_changed_code_token_keeps_the_test_owned_and_blocks(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.formatting_verdict(TOKEN_PATH, TOKEN_AFTER)

        self.assertEqual(outcome, ("deny", PYTHON_REPORT_RULES))

    def test_citation_comment_missing_in_the_new_version_keeps_the_test_owned(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.formatting_verdict(
            REMOVED_CITATION_PATH,
            REMOVED_CITATION_AFTER,
        )

        self.assertEqual(outcome, ("deny", PYTHON_REPORT_RULES))

    def test_unparsable_or_parserless_file_uses_the_line_comparison_and_never_crashes(
        self,
    ):
        """Use a parameterized test for several inputs."""
        with self.subTest(parser="unparsable"):
            self.assertIsNone(
                self.formatting_verdict(UNPARSABLE_PATH, UNPARSABLE_AFTER)[0]
            )
        with self.subTest(parser="unavailable"):
            self.assertIsNone(
                self.formatting_verdict(PARSERLESS_PATH, PARSERLESS_AFTER)[0]
            )


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class GrammarFormattingTests(InMemoryHookCase):
    work: Path
    language = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        path = cls.work / GRAMMAR_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(GRAMMAR_HEAD, encoding="utf-8")

    def git_view(self):
        return FakeGitView(
            {"roots": {str(self.work): repo_state(Repo({GRAMMAR_PATH: GRAMMAR_HEAD}))}}
        )

    def test_same_leaf_tokens_in_a_grammar_language_count_as_formatting_only(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.write(
            self.work / GRAMMAR_PATH,
            GRAMMAR_AFTER,
            agent_type=TEST_WRITER,
        )

        self.assertEqual(outcome, (None, [CITATION_RULE]))


if __name__ == "__main__":
    unittest.main()
