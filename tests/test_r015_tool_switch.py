from hashlib import sha256
import unittest

from in_memory_hook import DENY, PASSED, InMemoryHookCase
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY


WHAT = "what_comment"
SHAPE = "comment_shape"
UNCONFIRMED = "unconfirmed_directive"
DASH_BREAK = "dash_break"
WHY_REASON = "the offset exists, because the vendor API counts pages from one"
VENDOR_CAUSE = "the vendor API counts pages from one"
LOG_LINE = "console.log(1);\n"

PURE_SWITCHES = (
    ("stan.php", "<?php\n// @phpstan-ignore-next-line\n$x = foo();\n"),
    ("sniff.php", "<?php\n// phpcs:ignore Generic.Files.LineLength\n$x = foo();\n"),
    ("psalm.php", "<?php\n/** @psalm-suppress MixedAssignment */\n$x = foo();\n"),
    ("bandit.py", "# nosec B101\nassert ready\n"),
    ("build.go", "//go:build linux\n\npackage main\n"),
    ("marks.swift", "// MARK: - Lifecycle\nfunc load() {}\n"),
    ("Dockerfile", "# syntax=docker/dockerfile:1\nFROM alpine\n"),
    ("lint.js", "// eslint-disable-next-line no-console\nconsole.log(1);\n"),
    ("flake.py", "import os  # noqa: E501\n"),
    ("typed.py", "value = vendor.retry  # type: ignore[attr-defined]\n"),
    ("run.sh", "#!/usr/bin/env bash\necho ok\n"),
    ("inlineLint.js", "export const a = 1; // eslint-disable-line no-console\n"),
)

NARRATING_LOOKALIKES = (
    ("note.js", "// note: this handles rects\nconsole.log(1);\n"),
    ("generate.go", "//go:generate this loops over every page\npackage main\n"),
    ("skip.js", "// we skip\nconsole.log(1);\n"),
)

LEADING_LOOKALIKES = (
    ("istanbul.js", "// istanbul ignore next\nfunction probe() {}\n"),
    ("yamllint.py", "# yamllint disable\nvalue = 1\n"),
    ("yamllint.rb", "# yamllint disable\nvalue = 1\n"),
    ("yamllintInline.py", "value = 1  # yamllint disable\n"),
)

ORDINARY_WHAT_COMMENTS = (
    ("digest.js", "// compute file MD5\nconsole.log(1);\n"),
    ("round.js", "// rounded off\nconsole.log(1);\n"),
)


def lint_switch(reason: str) -> str:
    return "// eslint-disable-next-line no-console -- " + reason + "\nconsole.log(1);\n"


class CommentGate(InMemoryHookCase):
    written = ""

    def session(self) -> str:
        return "s" + sha256((self.id() + self.written).encode()).hexdigest()[:16]

    def verdict(self, name: str, content: str) -> tuple:
        self.written = name
        return self.write(self.work / name, content)


class PureToolSwitches(CommentGate):
    def test_pure_tool_switches_pass_without_any_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, content in PURE_SWITCHES:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, PASSED)

    def test_narrating_lookalikes_of_a_tool_switch_block_as_what_comments(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        for name, content in NARRATING_LOOKALIKES:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, (DENY, [WHAT]))


class SwitchReasons(CommentGate):
    def test_switch_whose_reason_narrates_the_code_blocks_as_a_what_comment(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.verdict("whatReason.js", lint_switch("this loops twice"))

        self.assertEqual(verdict, (DENY, [WHAT]))

    def test_switch_whose_reason_gives_the_cause_passes_without_any_row(self) -> None:
        """Use a parameterized test for several inputs."""
        block_switch = "/* eslint-disable no-console -- " + WHY_REASON + " */\n" + LOG_LINE
        cases = (("whyReason.js", lint_switch(WHY_REASON)), ("whyBlock.js", block_switch))
        for name, content in cases:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, PASSED)

    def test_double_hyphen_in_prose_still_gives_a_dash_break(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (("skipDash.js", "// we skip the rects -- " + VENDOR_CAUSE + "\n" + LOG_LINE),
                 ("noteDash.js", "// note: the offset exists -- because " + VENDOR_CAUSE + "\n"
                  + LOG_LINE),
                 ("reasonDash.js", lint_switch("the offset exists -- because " + VENDOR_CAUSE)))
        for name, content in cases:
            with self.subTest(name=name):
                _, rules = self.verdict(name, content)

                self.assertIn(DASH_BREAK, rules)


class UnconfirmedDirectives(CommentGate):
    def test_switch_lookalike_the_shape_cannot_confirm_gets_only_an_unconfirmed_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, content in LEADING_LOOKALIKES:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, (None, [UNCONFIRMED]))

    def test_short_what_comments_stay_ordinary_what_comments(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        for name, content in ORDINARY_WHAT_COMMENTS:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, (DENY, [WHAT]))


class PythonInlineComments(CommentGate):
    def test_inline_python_comment_without_a_space_that_restates_the_code_gets_a_shape_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.verdict("tight.py", "y = x + 1  #add one\n")

        self.assertEqual(verdict, (None, [SHAPE]))

    def test_inline_python_comment_without_a_space_that_gives_the_cause_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.verdict("tightWhy.py", "y = x + 1  #" + WHY_REASON + "\n")

        self.assertEqual(verdict, PASSED)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class GrammarInlineComments(CommentGate):
    language = True

    def test_inline_comment_that_restates_the_code_gets_a_shape_row(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (("addOne.js", "const y = x + 1; // add one\n"), ("addOne.go", "package main\n\nvar y = x + 1 // add one\n"))
        for name, content in cases:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, (None, [SHAPE]))

    def test_inline_comment_that_gives_the_cause_passes(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("offset.js", "const y = x + 1; // " + WHY_REASON + "\n"),
            ("offset.go", "package main\n\nvar y = x + 1 // " + WHY_REASON + "\n"),
        )
        for name, content in cases:
            with self.subTest(name=name):
                verdict = self.verdict(name, content)

                self.assertEqual(verdict, PASSED)

    def test_inline_switch_lookalike_gets_only_an_unconfirmed_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.verdict("istanbulInline.js", "function probe() {} // istanbul ignore next\n")

        self.assertEqual(verdict, (None, [UNCONFIRMED]))


if __name__ == "__main__":
    unittest.main()
