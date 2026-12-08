import os
import re
import unittest
from itertools import product
from unittest import mock

from in_memory_hook import LIBRARY_NEEDED, LIBRARY_READY, language_home
from lib import german_readability, parataxis, prose_structure, scanner
from lib.comment_shapes import CommentLines, CommentRow, comment_shape_findings
from lib.parataxis_lexicon import ENGLISH, GERMAN


DIGIT_START = "The parser read the file exactly. 405 docstring bodies went through."
QUOTED_DIGIT_START = "The parser stopped. \"5 rows\" stay in the queue."
NUMBER_PREFIXES = (
    "See No. 5 for the list.",
    "It took approx. 3 hours.",
    "Use a small value, e.g. 2 items.",
    "See Fig. 3 for the plot.",
    "See p. 12 for the plot.",
    "Read v. 2 of the spec.",
    "Team A vs. 4 rivals won.",
    "Read Ch. 3 first.",
    "Use Eq. 2 here.",
    "Read pp. 12 to 14.",
    "It ships Jan. 5 this year.",
    "It ships Sept. 3 this year.",
    "Written by J. 5 times.",
    "Step 1. 2 more follow.",
    "The value 3.14 holds.",
    ">>> f(1) ... 5 rows",
)
GERMAN_NUMBER_PREFIXES = (
    "Es kommt am Okt. 3 an.",
    "Es kommt am Dez. 24 an.",
    "Die Lieferung kam am 24. 12. 2025 im Lager an.",
    "Wir lesen bzw. 5 Dateien.",
    "Siehe vgl. 3 Fälle.",
    "Nimm ggf. 2 Dateien.",
    "Es dauert ca. 3 Stunden.",
)
COMMENT_PREFIXES = ("No. 5", "approx. 3", "e.g. 2", "Jan. 5", "J. 5", "1. 2", "3.14", "... 5", "bzw. 5", "Okt. 3")
OTHER_STARTS = (
    "The parser read the file. The rows stay.",
    "The parser read the file. `rows` stays.",
    "The parser read the file. tools/deploy.sh stays.",
)
COMMENT_CODE = "cache_rows = []"
ONE_SENTENCE_COMMENT = "cache_rows stays a list because the parser reads {} files once."
DIGIT_START_COMMENT = "cache_rows stays a list because the parser reads each file once. 405 files fit."
SHAPE_RULE = "comment_shape"
MARKDOWN_RULE = "ste_sentence_length"
DOC_RULE = "doc_sentence_length"
LENGTH_RULES = frozenset({MARKDOWN_RULE, DOC_RULE})
SHORT_SENTENCE = "The parser read every docstring in the standard library and counted each word exactly."
SECOND_SENTENCE = "405 docstring bodies went through the new splitter without a single false row today."
LONG_SENTENCE = (
    "The parser read every docstring in the standard library and counted each word in each body "
    "and then it wrote one row for each body it found exactly."
)
LONG_SENTENCE_WORDS = "28"


def prose_count(text: str) -> int:
    return len(list(prose_structure.sentence_spans([(1, text)])))


def german_count(text: str) -> int:
    return len(german_readability.sentences(text))


def english_parataxis_count(text: str) -> int:
    return len(parataxis.paragraph_sentences([(1, text)], ENGLISH))


def german_parataxis_count(text: str) -> int:
    return len(parataxis.paragraph_sentences([(1, text)], GERMAN))


SPLITTERS = (prose_count, german_count, english_parataxis_count, german_parataxis_count)
GERMAN_SPLITTERS = (prose_count, german_count, german_parataxis_count)


def comment_rules(text: str) -> list[str]:
    source = CommentLines([CommentRow(1, text, True, COMMENT_CODE)], ["# " + text, COMMENT_CODE])
    return [row["rule"] for row in comment_shape_findings("cache.py", source)]


def jsdoc(text: str) -> str:
    return "/**\n * " + text + "\n */\nexport function fill() {}\n"


class DigitSentenceStarts(unittest.TestCase):
    def test_a_digit_after_a_period_opens_a_new_sentence_in_every_prose_splitter(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter in SPLITTERS:
            with self.subTest(splitter=splitter.__name__):
                count = splitter(DIGIT_START)

                self.assertEqual(count, 2)

    def test_a_comment_whose_second_sentence_starts_with_a_digit_spans_two_sentences(self) -> None:
        """Test through the public caller instead."""
        self.assertEqual(comment_rules(DIGIT_START_COMMENT), [SHAPE_RULE])

    def test_a_number_prefix_before_a_digit_keeps_one_sentence(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter, text in product(SPLITTERS, NUMBER_PREFIXES):
            with self.subTest(splitter=splitter.__name__, text=text):
                count = splitter(text)

                self.assertEqual(count, 1)

    def test_a_number_prefix_inside_a_comment_keeps_the_one_sentence_shape(self) -> None:
        """Use a parameterized test for several inputs."""
        for prefix in COMMENT_PREFIXES:
            with self.subTest(prefix=prefix):
                rules = comment_rules(ONE_SENTENCE_COMMENT.format(prefix))

                self.assertEqual(rules, [])

    def test_a_quoted_digit_start_opens_a_new_sentence(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter in SPLITTERS:
            with self.subTest(splitter=splitter.__name__):
                count = splitter(QUOTED_DIGIT_START)

                self.assertEqual(count, 2)

    def test_a_quoted_digit_start_inside_a_comment_spans_two_sentences(self) -> None:
        """Test through the public caller instead."""
        rules = comment_rules("cache_rows stays a list because the parser reads each file once. \"5 rows\" stay.")

        self.assertEqual(rules, [SHAPE_RULE])

    def test_german_dates_and_abbreviations_before_a_digit_keep_one_sentence(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter, text in product(GERMAN_SPLITTERS, GERMAN_NUMBER_PREFIXES):
            with self.subTest(splitter=splitter.__name__, text=text):
                count = splitter(text)

                self.assertEqual(count, 1)

    def test_capital_code_and_path_starts_still_open_a_new_prose_sentence(self) -> None:
        """Use a parameterized test for several inputs."""
        for text in OTHER_STARTS:
            with self.subTest(text=text):
                count = prose_count(text)

                self.assertEqual(count, 2)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class LengthRowsAfterADigitStart(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = language_home()

    def length_rows(self, path: str, text: str) -> list[bool]:
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            rows = scanner.scan_all(path, text, None)
        return [LONG_SENTENCE_WORDS in re.findall(r"\d+", row["detail"]) for row in rows if row["rule"] in LENGTH_RULES]

    def test_two_short_markdown_sentences_joined_by_a_digit_start_give_no_length_row(self) -> None:
        """Feed input, check the return value."""
        rows = self.length_rows("notes.md", SHORT_SENTENCE + " " + SECOND_SENTENCE + "\n")

        self.assertEqual(rows, [])

    def test_a_long_markdown_sentence_before_a_digit_start_keeps_a_row_with_its_own_word_count(self) -> None:
        """Assert on the end result a user or caller sees."""
        rows = self.length_rows("notes.md", LONG_SENTENCE + " " + SECOND_SENTENCE + "\n")

        self.assertEqual(rows, [True])

    def test_two_short_jsdoc_sentences_joined_by_a_digit_start_give_no_length_row(self) -> None:
        """Feed input, check the return value."""
        rows = self.length_rows("canvas.js", jsdoc(SHORT_SENTENCE + " " + SECOND_SENTENCE))

        self.assertEqual(rows, [])

    def test_a_long_jsdoc_sentence_before_a_digit_start_keeps_a_row_with_its_own_word_count(self) -> None:
        """Assert on the end result a user or caller sees."""
        rows = self.length_rows("canvas.js", jsdoc(LONG_SENTENCE + " " + SECOND_SENTENCE))

        self.assertEqual(rows, [True])


if __name__ == "__main__":
    unittest.main()
