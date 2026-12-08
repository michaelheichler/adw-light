import os
import unittest
from contextlib import AbstractContextManager
from itertools import product
from pathlib import Path
from unittest import mock

from in_memory_hook import LIBRARY_NEEDED, LIBRARY_READY, language_home
from lib import scanner
from lib.doc_comments import DocBlock, DocKind
from lib.doc_prose import doc_prose_view
from lib.markup import RegionKind, extract_regions
from lib.slop_phrase import scan_slop_phrases
from lib.tag_lines import LineClass, TagLine, classify_tag_line, comment_body_lines


NOTES = "notes.txt"
PAGE = "page.html"
OPENER = "throat_clearing_opener"
META = "meta_commentary"
IDIOM = "throat_clearing_idiom"
WEIGHTED = "weighted_slop_marker"
FILLER = "formulaic_filler"
CONTRACTION = "doc_contraction"
SIZE = "doc_comment_size"
LEAD_INS = (
    ("What it boils down to is that the cache grows.", OPENER),
    ("Let me show you something about the cache.", META),
    ("In this post, we'll cover the cache.", META),
)
SPACE_RUNS = (" \t \t", " " * 40000, "\t " * 20000)
LEAD_IN_CASES = tuple((run, body, rule) for run, (body, rule) in product(SPACE_RUNS, LEAD_INS))
UNCLOSED_RUNS = (
    ("<code" * 2000, [(RegionKind.VISIBLE_PROSE, 0, 10000, 1, 1)]),
    ("<code>" * 2000, [(RegionKind.IGNORED, 0, 12000, 1, 1)]),
    ("<a " * 2000, [(RegionKind.VISIBLE_PROSE, 0, 6000, 1, 1)]),
    ("<!--" * 2000, [(RegionKind.COMMENT, 0, 8000, 1, 1)]),
)
BLOCK_OPENERS = (
    ("a <!-- x b", [(RegionKind.VISIBLE_PROSE, 0, 2, 1, 1), (RegionKind.COMMENT, 2, 10, 1, 1)]),
    ("a <script>x b", [(RegionKind.VISIBLE_PROSE, 0, 2, 1, 1), (RegionKind.SCRIPT, 2, 13, 1, 1)]),
    ("a <code>x b", [(RegionKind.VISIBLE_PROSE, 0, 2, 1, 1), (RegionKind.IGNORED, 2, 11, 1, 1)]),
    (
        "a <code>x</code> b",
        [(RegionKind.VISIBLE_PROSE, 0, 2, 1, 1), (RegionKind.IGNORED, 2, 16, 1, 1),
         (RegionKind.VISIBLE_PROSE, 16, 18, 1, 1)],
    ),
    (
        "a <code>x</Code\n> b",
        [(RegionKind.VISIBLE_PROSE, 0, 2, 1, 1), (RegionKind.IGNORED, 2, 17, 1, 2),
         (RegionKind.VISIBLE_PROSE, 17, 19, 2, 2)],
    ),
    (
        "a <codex>x</codex> b",
        [(RegionKind.VISIBLE_PROSE, 0, 2, 1, 1), (RegionKind.CODE, 2, 9, 1, 1),
         (RegionKind.VISIBLE_PROSE, 9, 10, 1, 1), (RegionKind.CODE, 10, 18, 1, 1),
         (RegionKind.VISIBLE_PROSE, 18, 20, 1, 1)],
    ),
)
SMALL_TAG_LINE = "<b>x</b>\n"
SMALL_TAG_LINES = 2000
REGIONS_PER_TAG_LINE = 4
SPLIT_PAGE = "<b>x</b>\n<b>y</b>\nz <i>w</i>\n"
FILLER_LINE = "It is important to note the cache."
FILLER_LINES = 2000
ESCAPED_DOCSTRINGS = (
    ("'It doesn\\'t change the cache.'", [(CONTRACTION, 2)]),
    ('"It says \\"stop\\" and doesn\'t wait."', [(CONTRACTION, 2)]),
    ("'It does not change the \\'cache\\'.'", []),
)
ESCAPE_BODIES = (
    ("'Path ends in \\\\'", True, ["Path ends in \\\\"]),
    ("'a \\\\\\' b'", True, ["a \\\\' b"]),
    ("# it doesn\\'t", False, ["it doesn\\'t"]),
)
SENTENCE = "It fills the rows."
TRAILING_TAG_LINES = (
    (SENTENCE + "</summary>", TagLine(LineClass.PROSE, SENTENCE)),
    ("<para>" + SENTENCE + " </para></summary>", TagLine(LineClass.TAG_WITH_PROSE, SENTENCE)),
    ("<summary>" + SENTENCE + "</p>", TagLine(LineClass.TAG_WITH_PROSE, SENTENCE)),
    ("<summary>" + SENTENCE + "</summary> trailing", TagLine(LineClass.TAG_WITH_PROSE, SENTENCE + "</summary> trailing")),
    ("Use <c>x</c> here.", TagLine(LineClass.PROSE, "Use <c>x</c> here.")),
    ("It fills </b> the rows.", TagLine(LineClass.PROSE, "It fills </b> the rows.")),
    ("</a>" * 20000, TagLine(LineClass.TAG_ONLY, "")),
)


def under_home(home: Path) -> AbstractContextManager[object]:
    return mock.patch.dict(os.environ, {"HOME": str(home), "PATH": os.environ.get("PATH", "")}, clear=True)


def phrase_rows(text: str) -> list[tuple[str, int]]:
    return sorted((row["rule"], row["line"]) for row in scan_slop_phrases(NOTES, text, {}))


def region_rows(text: str) -> list[tuple[RegionKind, int, int, int, int]]:
    return [(region.kind, region.start, region.end, region.start_line, region.end_line) for region in extract_regions(PAGE, text)]


def python_function(docstring: str) -> str:
    return "def fill():\n    " + docstring + "\n    return 1\n"


def jsdoc(line: str) -> str:
    return "/**\n * " + line + "\n */\nexport function fill() {}\n"


def block_comment(text: str) -> DocBlock:
    return DocBlock(DocKind.COMMENT, start=0, end=len(text), line=1, end_line=text.count("\n") + 1, text=text)


class LeadInsAfterLongSpaceRuns(unittest.TestCase):
    def test_a_lead_in_after_a_space_or_tab_run_keeps_its_row_and_line(self) -> None:
        """Use a parameterized test for several inputs."""
        for run, body, rule in LEAD_IN_CASES:
            with self.subTest(run_length=len(run), body=body):
                rows = phrase_rows("Intro.\n" + run + body + "\n")

                self.assertEqual(rows, [(rule, 2)])

    def test_a_long_space_run_before_a_plain_word_gives_no_phrase_row(self) -> None:
        """Feed input, check the return value."""
        rows = phrase_rows("Intro.\n" + " " * 40000 + "word\n")

        self.assertEqual(rows, [])


class PhraseRowDeduplication(unittest.TestCase):
    def test_a_marker_inside_a_longer_marker_counts_once(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        rows = phrase_rows("It is crucial to be robust and holistic.\n")

        self.assertEqual(rows, [(WEIGHTED, 1)] * 3)

    def test_two_idioms_that_touch_end_to_start_both_give_rows(self) -> None:
        """Feed input, check the return value."""
        rows = phrase_rows("I'll say it again:here's the thing.\n")

        self.assertEqual(rows, [(IDIOM, 1)] * 2)

    def test_many_filler_lines_give_one_row_per_line_with_that_line_as_snippet(self) -> None:
        """Compute expected values independently."""
        expected = [(FILLER, line, FILLER_LINE) for line in range(1, FILLER_LINES + 1)]

        found = scan_slop_phrases(NOTES, (FILLER_LINE + "\n") * FILLER_LINES, {})

        self.assertEqual(sorted((row["rule"], row["line"], row["snippet"]) for row in found), expected)


class MarkupRegions(unittest.TestCase):
    def test_each_block_opener_gives_its_region_kind_span_and_lines(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, expected in BLOCK_OPENERS:
            with self.subTest(text=text):
                self.assertEqual(region_rows(text), expected)

    def test_a_long_run_of_unclosed_openers_gives_one_region(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, expected in UNCLOSED_RUNS:
            with self.subTest(opener=text[:6]):
                self.assertEqual(region_rows(text), expected)

    def test_every_region_of_many_small_tag_lines_reports_its_own_line(self) -> None:
        """Compute expected values independently."""
        expected = [(line, line) for line in range(1, SMALL_TAG_LINES + 1) for _ in range(REGIONS_PER_TAG_LINE)]

        regions = extract_regions(PAGE, SMALL_TAG_LINE * SMALL_TAG_LINES)

        self.assertEqual([(region.start_line, region.end_line) for region in regions], expected)

    def test_a_prose_region_across_a_newline_spans_both_lines(self) -> None:
        """Feed input, check the return value."""
        regions = extract_regions(PAGE, SPLIT_PAGE)

        self.assertEqual(
            [(region.start_line, region.end_line) for region in regions],
            [(1, 1)] * 4 + [(2, 2)] * 3 + [(2, 3)] + [(3, 3)] * 4,
        )


class EscapedQuotesInDocstringBodies(unittest.TestCase):
    def test_an_escaped_backslash_stays_and_a_plain_comment_keeps_its_escape(self) -> None:
        """Use a parameterized test for several inputs."""
        for comment, docstring, expected in ESCAPE_BODIES:
            with self.subTest(comment=comment):
                self.assertEqual(comment_body_lines(comment, docstring=docstring), expected)


class TrailingClosingTags(unittest.TestCase):
    def test_closing_tags_at_the_end_of_a_line_leave_the_prose(self) -> None:
        """Use a parameterized test for several inputs."""
        for line, expected in TRAILING_TAG_LINES:
            with self.subTest(line=line[:60]):
                self.assertEqual(classify_tag_line(line), expected)

    def test_a_closing_summary_tag_after_the_sentence_leaves_the_doc_view(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        view = doc_prose_view(block_comment("/// <summary>\n/// " + SENTENCE + "</summary>"))

        self.assertEqual(view.split(), SENTENCE.split())


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class RowsThroughTheScanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = language_home()

    def rows(self, path: str, text: str) -> list[tuple[str, int]]:
        with under_home(self.home):
            found = scanner.scan_all(path, text, None)
        return sorted((row["rule"], row["line"]) for row in found)

    def doc_rows(self, path: str, text: str) -> list[tuple[str, int]]:
        return [row for row in self.rows(path, text) if row[0].startswith("doc_")]

    def test_an_escaped_quote_in_a_single_quoted_docstring_reads_as_a_quote(self) -> None:
        """Use a parameterized test for several inputs."""
        for docstring, expected in ESCAPED_DOCSTRINGS:
            with self.subTest(docstring=docstring):
                rows = self.doc_rows("cache.py", python_function(docstring))

                self.assertEqual(rows, expected)

    def test_a_doc_line_full_of_code_openers_gives_only_the_size_row(self) -> None:
        """Feed input, check the return value."""
        rows = self.rows("canvas.js", jsdoc("<code" * 20000 + ">"))

        self.assertEqual(rows, [(SIZE, 1)])

    def test_a_lead_in_after_two_hundred_thousand_spaces_keeps_its_row(self) -> None:
        """Feed input, check the return value."""
        rows = self.rows(NOTES, "Intro.\n" + " " * 200000 + LEAD_INS[0][0] + "\n")

        self.assertEqual(rows, [(OPENER, 2)])


if __name__ == "__main__":
    unittest.main()
