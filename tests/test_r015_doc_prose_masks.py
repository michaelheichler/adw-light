import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from lib import scanner
from lib.doc_comments import DocBlock, DocKind
from lib.doc_prose import doc_prose_view


OPENER = "throat_clearing_opener"
SCAN_SECONDS = 2
BACKTICK = "`"
UNCLOSED_JAVADOC_TAG = "{@" + "a" * 100_000
UNCLOSED_BACKTICK_RUN = "Run " + BACKTICK * 40_000 + "b" * 40_000

ONE_WORD_TWINS = (
    ("Use ``a `x` b`` here.", "Use `x` here."),
    ("Run `` ` `` as a literal tick.", "Run `x` as a literal tick."),
    ("Nested {@code a`b} c `d`.", "Nested `a` c `d`."),
    ("See {@link Foo#bar(int)} and `baz`.", "See `a` and `b`."),
    ("{@literal <T>} and ``T``.", "`a` and `b`."),
)

LITERAL_RUNS = (
    "Mismatch ``a` here.",
    "Unclosed ``x tick.",
)

CODE_LISTS_THAT_PASS = (
    "This gate checks three things: `alpha`, `beta`, and `gamma`.",
    "We set these keys: `max_rows` and `list_item_cap`",
    "Here is the thing: `cache` and `queue`.",
    "It boils down to this: `a`, `b`, and `c` fail.",
    "It boils down to this: `a`, `b`, and `c`",
    "This gate checks: ``alpha``, ```beta```, or `gamma`.",
    "This gate checks: `alpha`, beta, and `gamma`.",
    "This means: `x` or `y`!",
    "That covers it: `build`, `test`, and `deploy step`.",
    "That function reads shell verbs only: `gated_test_targets`, `mutation_targets`, git lookups, trees and archives.",
    "That function reads shell verbs only: `cp`, `mv` and `rm`.",
)

CODE_LEADS_THAT_BLOCK = (
    "We set these keys: `max_rows`, `list_item_cap`",
    "We set these keys: `max_rows` and `list_item_cap` today, and more.",
    "It boils down to this: `cache`.",
    "It boils down to this: `cache` is empty.",
    "Here is the thing: `cache` and the queue are empty and the build stalls today.",
)

ANNOUNCING_LEADS = (
    "It boils down to this: the cache is empty.",
    "It should be noted: the cache is empty.",
    "Here is the thing: it fails.",
    "Here is the thing: it fails and `cache` stalls.",
)


def view_of(line: str) -> str:
    text = "/** " + line + " */"
    return doc_prose_view(DocBlock(DocKind.COMMENT, start=0, end=len(text), line=1, end_line=1, text=text))


def timed_view(line: str) -> tuple[str, bool]:
    started = time.monotonic()
    view = view_of(line)
    return view, time.monotonic() - started < SCAN_SECONDS


def opener_found(line: str) -> bool:
    return OPENER in {row["rule"] for row in scanner.scan_all("notes.md", line + "\n", None)}


def opener_with_and_without_backticks(line: str) -> tuple[bool, bool]:
    return opener_found(line), opener_found(line.replace(BACKTICK, ""))


class DocProseCodeMasks(unittest.TestCase):
    def test_a_code_span_or_javadoc_tag_reads_as_one_word_whatever_it_holds(self) -> None:
        """Use a parameterized test for several inputs."""
        for line, twin in ONE_WORD_TWINS:
            with self.subTest(line=line):
                view = view_of(line)

                self.assertEqual(view, view_of(twin))

    def test_a_mismatched_or_unclosed_backtick_run_stays_literal(self) -> None:
        """Use a parameterized test for several inputs."""
        for line in LITERAL_RUNS:
            with self.subTest(line=line):
                view = view_of(line)

                self.assertEqual(view, line)

    def test_an_unclosed_javadoc_tag_before_a_long_letter_run_is_read_quickly(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        outcome = timed_view(UNCLOSED_JAVADOC_TAG)

        self.assertEqual(outcome, (UNCLOSED_JAVADOC_TAG, True))

    def test_a_long_backtick_run_without_a_closer_is_read_quickly(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        outcome = timed_view(UNCLOSED_BACKTICK_RUN)

        self.assertEqual(outcome, (UNCLOSED_BACKTICK_RUN, True))


class ThroatClearingBeforeCodeLists(unittest.TestCase):
    def test_a_colon_before_a_list_of_code_spans_passes_like_its_plain_word_twin(self) -> None:
        """Use a parameterized test for several inputs."""
        for line in CODE_LISTS_THAT_PASS:
            with self.subTest(line=line):
                found = opener_with_and_without_backticks(line)

                self.assertEqual(found, (False, False))

    def test_one_code_span_or_a_list_with_more_clause_text_stays_throat_clearing_like_its_twin(self) -> None:
        """Use a parameterized test for several inputs."""
        for line in CODE_LEADS_THAT_BLOCK:
            with self.subTest(line=line):
                found = opener_with_and_without_backticks(line)

                self.assertEqual(found, (True, True))

    def test_a_lead_that_only_announces_the_point_stays_throat_clearing(self) -> None:
        """Use a parameterized test for several inputs."""
        for line in ANNOUNCING_LEADS:
            with self.subTest(line=line):
                found = opener_found(line)

                self.assertTrue(found)


if __name__ == "__main__":
    unittest.main()
