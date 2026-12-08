import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

from lib import scanner
from lib.config import resolve_outcome
from in_memory_hook import language_home
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY


BLOCK = "block"
OBSERVE = "would_block"
DOC_PATH = "canvas.js"
NOTE_PATH = "notes.md"
CONTRACTION = "It doesn't change the cache."
PROGRESSIVE = "The cache is growing per call."
PRESENT_PERFECT = "The loader has loaded the cache."
GERUND = "Load the file by reading the cache."
GROUPED = "The cache (one two three four five six) " + " ".join(["grows"] * 21) + " fast."
SHORT_SENTENCES = (
    "The cache grows.", "The disk fills.", "The job stops.", "The log rolls.",
    "The user waits.", "The fan spins.", "The lamp glows.",
)


def jsdoc(sentence):
    return "/**\n * " + sentence + "\n */\nexport function fill() {}\n"


def sentence_of(words):
    return "The " + " ".join(["cache"] * (words - 2)) + " grows."


def paragraph_of(count):
    return " ".join(SHORT_SENTENCES[:count])


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class SteRulesInDocsAndInMarkdown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = language_home()

    def outcomes(self, path, text):
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            rows = scanner.scan_all(path, text, None)
        return {row["rule"]: resolve_outcome(row).value for row in rows}

    def doc_outcome(self, sentence, rule):
        return self.outcomes(DOC_PATH, jsdoc(sentence)).get(rule)

    def note_outcome(self, sentence, rule):
        return self.outcomes(NOTE_PATH, sentence + "\n").get(rule)

    def test_a_contraction_blocks_inside_a_doc(self):
        """Feed input, check the return value."""
        self.assertEqual(self.doc_outcome(CONTRACTION, "doc_contraction"), BLOCK)

    def test_a_contraction_is_only_observed_in_markdown(self):
        """Feed input, check the return value."""
        self.assertEqual(self.note_outcome(CONTRACTION, "ste_contraction"), OBSERVE)

    def test_a_progressive_tense_blocks_inside_a_doc(self):
        """Feed input, check the return value."""
        self.assertEqual(self.doc_outcome(PROGRESSIVE, "doc_progressive_tense"), BLOCK)

    def test_a_progressive_tense_is_only_observed_in_markdown(self):
        """Feed input, check the return value."""
        self.assertEqual(self.note_outcome(PROGRESSIVE, "ste_progressive_tense"), OBSERVE)

    def test_a_present_perfect_blocks_inside_a_doc(self):
        """Feed input, check the return value."""
        self.assertEqual(self.doc_outcome(PRESENT_PERFECT, "doc_present_perfect"), BLOCK)

    def test_a_present_perfect_is_only_observed_in_markdown(self):
        """Feed input, check the return value."""
        self.assertEqual(self.note_outcome(PRESENT_PERFECT, "ste_compound_tense"), OBSERVE)

    def test_a_twenty_six_word_sentence_blocks_inside_a_doc(self):
        """Feed input, check the return value."""
        self.assertEqual(self.doc_outcome(sentence_of(26), "doc_sentence_length"), BLOCK)

    def test_a_twenty_six_word_sentence_is_only_observed_in_markdown(self):
        """Feed input, check the return value."""
        self.assertEqual(self.note_outcome(sentence_of(26), "ste_sentence_length"), OBSERVE)

    def test_a_twenty_five_word_sentence_passes_in_a_doc_and_in_markdown(self):
        """Feed input, check the return value."""
        verdicts = (self.outcomes(DOC_PATH, jsdoc(sentence_of(25))), self.outcomes(NOTE_PATH, sentence_of(25) + "\n"))

        self.assertEqual(verdicts, ({}, {}))

    def test_a_parenthesis_group_counts_as_one_word_inside_a_doc(self):
        """Feed input, check the return value."""
        self.assertEqual(self.doc_outcome(GROUPED, "doc_sentence_length"), None)

    def test_markdown_counts_every_word_inside_a_parenthesis_group(self):
        """Feed input, check the return value."""
        self.assertEqual(self.note_outcome(GROUPED, "ste_sentence_length"), OBSERVE)

    def test_a_seven_sentence_paragraph_blocks_inside_a_doc(self):
        """Feed input, check the return value."""
        self.assertEqual(self.doc_outcome(paragraph_of(7), "doc_paragraph_length"), BLOCK)

    def test_a_seven_sentence_paragraph_is_only_observed_in_markdown(self):
        """Feed input, check the return value."""
        self.assertEqual(self.note_outcome(paragraph_of(7), "ste_paragraph_length"), OBSERVE)

    def test_a_six_sentence_paragraph_passes_the_paragraph_limit(self):
        """Feed input, check the return value."""
        verdicts = (self.doc_outcome(paragraph_of(6), "doc_paragraph_length"), self.note_outcome(paragraph_of(6), "ste_paragraph_length"))

        self.assertEqual(verdicts, (None, None))

    def test_a_gerund_phrase_inside_a_doc_never_blocks(self):
        """Feed input, check the return value."""
        self.assertEqual(self.outcomes(DOC_PATH, jsdoc(GERUND)), {"doc_gerund_phrase": OBSERVE})

    def test_a_doc_made_only_of_tag_lines_gives_no_row(self):
        """Feed input, check the return value."""
        content = "/**\n * @param {Rect[]} rects\n * @returns {void}\n */\nexport function fill() {}\n"

        self.assertEqual(self.outcomes(DOC_PATH, content), {})

    def test_an_empty_markdown_file_gives_no_row(self):
        """Feed input, check the return value."""
        self.assertEqual(self.outcomes("x.md", ""), {})


if __name__ == "__main__":
    unittest.main()
