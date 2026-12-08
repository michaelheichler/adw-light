import os
import unittest
from itertools import chain, product
from pathlib import Path
from unittest import mock

from in_memory_hook import LIBRARY_NEEDED, LIBRARY_READY, language_home
from lib import german_readability, parataxis, prose_structure, scanner, ste_rules
from lib.parataxis_lexicon import ENGLISH, GERMAN

DOC_LENGTH = "doc_sentence_length"
COMMENT_SHAPE = "comment_shape"
MIXED_DOTTED_RUN = "Er nennt u. a. z. B. drei Dateien."
UNKNOWN_INITIALS = "Er nennt A. B. drei Dateien."
STE_LENGTH = "ste_sentence_length"
SYNONYM = "ste_synonym_rotation"
PERFECT = "doc_present_perfect"

LONG_PREFIX_TEMPLATE = (
    "The parser reads every input carefully and records each result in the report "
    "before it closes the file after the first pass {} 3 rows remain in the output "
    "after the second pass completes."
)
KEPT_PREFIXES = (
    "Rz.", "Art.", "Tab.", "Mio.", "Mrd.", "Ziff.", "Anm.",
    "Aufl.", "Jg.", "Sec.", "Para.", "Ed.", "Pt.",
)
SPLIT_PREFIXES = ("tab.", "lit.", "the tab.", "exactly.")
PAREN_DIGIT_QA = (
    "The service reads input and writes a local copy before release and updates "
    "the report with each validation result before return "
    "(the copy keeps every source row.) 5 records remain after the final scan completes."
)
PAREN_CAPITAL_QA = (
    "The service reads input and writes a local copy before release and updates "
    "the report with each validation result before return "
    "(the copy keeps every source row.) The records remain after the final scan completes."
)
PAREN_NO_PERIOD = (
    "The service reads input and writes a local copy before release "
    "(the copy keeps every row) and then 5 records remain after the final scan completes today."
)
PAREN_GROUP_OVER_LIMIT = (
    "The service reads input and writes a local copy before release and updates the report "
    "(the copy keeps every row) and then 5 records remain after the final scan completes today."
)
PAREN_EXCLAMATION = (
    "The service reads input and writes a local copy before release and updates "
    "the report with each validation result before return "
    "(see the docs!) 3 records remain after the final scan completes."
)


def prose_count(text: str) -> int:
    return len(list(prose_structure.sentence_spans([(1, text)])))


def german_count(text: str) -> int:
    return len(german_readability.sentences(text))


def english_parataxis_count(text: str) -> int:
    return len(parataxis.paragraph_sentences([(1, text)], ENGLISH))


def german_parataxis_count(text: str) -> int:
    return len(parataxis.paragraph_sentences([(1, text)], GERMAN))


SPLITTERS = (prose_count, german_count, english_parataxis_count, german_parataxis_count)
SPLITTERS_WITHOUT_GERMAN_PREFIXES = (prose_count, english_parataxis_count, german_parataxis_count)


def jsdoc(text: str) -> str:
    return "/**\n * " + text + "\n */\nexport function load() {}\n"


def rules_of(path: str, text: str) -> list[str]:
    return [row["rule"] for row in scanner.scan_all(path, text, None)]


class NumberPrefixesAndDottedAbbreviations(unittest.TestCase):
    def test_added_number_prefixes_stay_joined_in_all_four_splitters(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter, prefix in product(SPLITTERS, KEPT_PREFIXES):
            with self.subTest(splitter=splitter.__name__, prefix=prefix):
                count = splitter(LONG_PREFIX_TEMPLATE.format(prefix))

                self.assertEqual(count, 1)

    def test_lowercase_and_plain_words_before_a_digit_still_split(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = chain(
            product(SPLITTERS, SPLIT_PREFIXES),
            product(SPLITTERS_WITHOUT_GERMAN_PREFIXES, ("art.",)),
        )
        for splitter, prefix in cases:
            with self.subTest(splitter=splitter.__name__, prefix=prefix):
                count = splitter(LONG_PREFIX_TEMPLATE.format(prefix))

                self.assertEqual(count, 2)

    def test_dotted_german_abbreviations_stay_joined_and_initials_still_split(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("Die Liste nennt z. B. 3 Einträge.", 1),
            ("Die Liste nennt i. d. R. 3 Einträge.", 1),
            ("Die Liste nennt z. B. Dateien und Ordner.", 1),
            (MIXED_DOTTED_RUN, 1),
            ("Plan A. B. Smith runs.", 3),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(prose_count(text), expected)

    def test_german_tab_prefix_matches_plain_tab_for_uniform_paragraphs(self) -> None:
        """Feed input, check the return value."""
        body = "Ein kurzer Satz steht hier. " * 7
        with_dot = (
            body + "Siehe Tab. 2 im Anhang.\n\n"
            + body + "Ein Satz folgt noch.\n\n"
            + body + "Noch ein Satz folgt.\n\n"
            + "Ein Satz. Zwei Sätze. Drei Sätze. Vier Sätze. Fünf Sätze. Sechs Sätze.\n"
        )
        without_dot = with_dot.replace("Tab. 2", "Tab 2")

        self.assertEqual(rules_of("bericht.md", with_dot), rules_of("bericht.md", without_dot))


class ClosedParenthesisAndPathLists(unittest.TestCase):
    def test_period_in_closed_parenthesis_before_digit_splits_in_all_splitters(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter in SPLITTERS:
            with self.subTest(splitter=splitter.__name__):
                self.assertEqual(splitter(PAREN_DIGIT_QA), 2)

    def test_exclamation_inside_closed_parenthesis_before_digit_stays_joined(self) -> None:
        """Use a parameterized test for several inputs."""
        for splitter in SPLITTERS:
            with self.subTest(splitter=splitter.__name__):
                self.assertEqual(splitter(PAREN_EXCLAMATION), 1)

    def test_period_in_closed_parenthesis_before_capital_splits_in_prose_only(self) -> None:
        """Feed input, check the return value."""
        counts = tuple(splitter(PAREN_CAPITAL_QA) for splitter in SPLITTERS)

        self.assertEqual(counts, (2, 1, 1, 1))

    def test_consecutive_path_lines_give_no_prose_sentence_length_row(self) -> None:
        """Feed input, check the return value."""
        paths = "\n".join(f"src/probe/module_{index:04d}.py" for index in range(80)) + "\n"

        self.assertNotIn(STE_LENGTH, rules_of("scratch.md", paths))

    def test_single_path_line_in_wrapped_sentence_and_inline_path_keep_length_row(self) -> None:
        """Use a parameterized test for several inputs."""
        wrapped = (
            "The parser reads every file in the directory before it checks\n"
            "src/probe/module_0001.py\n"
            "and records each result in the report before it closes the file "
            "after the final pass.\n"
        )
        inline = (
            "The parser reads src/probe/module_0001.py in the directory before it checks "
            "and records each result in the report before it closes the file "
            "after the final pass.\n"
        )
        for kind, text in (("wrapped", wrapped), ("inline", inline)):
            with self.subTest(kind=kind):
                self.assertIn(STE_LENGTH, rules_of("notes.md", text))

    def test_prose_sentence_over_the_limit_with_a_parenthesis_group_keeps_length_row(self) -> None:
        """Feed input, check the return value."""
        self.assertIn(STE_LENGTH, rules_of("notes.md", PAREN_GROUP_OVER_LIMIT))


class SynonymCuesAndEdgeInputs(unittest.TestCase):
    def test_verb_complement_after_copula_counts_while_adjective_correct_does_not(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("Verify the source.\n\nThe only thing you need to do is check the output.\n", True),
            ("Fix the file.\n\nThe output is correct.\n", False),
            ("Fix the file.\n\nAll four are correct the next time.\n", False),
        )
        for text, expected in cases:
            with self.subTest(expected=expected, text=text):
                self.assertEqual(SYNONYM in rules_of("notes.md", text), expected)

    def test_noun_after_modifier_skips_rotation_while_verb_uses_keep_it(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("Verify the source.\n\nThe final check runs first.\n", False),
            ("Verify the source.\n\nThe tests check the output.\n", True),
            ("Verify the source.\n\nThe agents only check the output.\n", True),
            ("Verify the file.\n\nRun the tests that check.\n", True),
        )
        for text, expected in cases:
            with self.subTest(expected=expected, text=text):
                self.assertEqual(SYNONYM in rules_of("notes.md", text), expected)

    def test_empty_newline_only_and_code_only_inputs_give_no_synonym_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text in ("", "\n\n", "`check verify confirm`\n"):
            with self.subTest(text=text):
                self.assertNotIn(SYNONYM, rules_of("probe.md", text))


class SoftBreaksAndLinearSplitters(unittest.TestCase):
    def test_crlf_soft_break_keeps_start_line_and_list_or_heading_blocks_tense(self) -> None:
        """Use a parameterized test for several inputs."""
        cases: tuple[tuple[str, list[tuple[str, int]]], ...] = (
            ("The loader has\r\nloaded the cache.", [(PERFECT, 20)]),
            ("- The loader has\n- loaded the cache.", []),
            ("The loader has\n## Heading\nloaded the cache.", []),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                found = ste_rules.scan_doc_ste("doc.py", text, 20)
                rows = [(row["rule"], row["line"]) for row in found]

                self.assertEqual(rows, expected)

    def test_large_repeated_abbreviations_stay_one_sentence_in_both_splitters(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("z. B. " * 20000 + "Ende.", ENGLISH, "english"),
            ("bzw. Der " * 20000 + "Ende.", GERMAN, "german"),
        )
        for text, lexicon, label in cases:
            with self.subTest(lexicon=label):
                prose_sentences = len(list(prose_structure.sentence_spans([(1, text)])))
                para_sentences = len(parataxis.paragraph_sentences([(1, text)], lexicon))

                self.assertEqual((prose_sentences, para_sentences), (1, 1))


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class DocPathPrefixAndParenthesisRows(unittest.TestCase):
    home: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.home = language_home()

    def doc_rules(self, text: str) -> list[str]:
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            rows = scanner.scan_all("canvas.js", jsdoc(text), None)
        return [row["rule"] for row in rows if row["rule"] == DOC_LENGTH]

    def test_doc_sentence_length_tracks_prefixes_dotted_abbreviations_and_parentheses(self) -> None:
        """Use a parameterized test for several inputs."""
        cases: tuple[tuple[str, list[str]], ...] = (
            (LONG_PREFIX_TEMPLATE.format("Rz."), [DOC_LENGTH]),
            (LONG_PREFIX_TEMPLATE.format("z. B."), [DOC_LENGTH]),
            (PAREN_DIGIT_QA, []),
            (PAREN_CAPITAL_QA, []),
            (PAREN_NO_PERIOD, []),
            (PAREN_GROUP_OVER_LIMIT, [DOC_LENGTH]),
        )
        for text, expected in cases:
            with self.subTest(expected=expected, text=text[:40]):
                self.assertEqual(self.doc_rules(text), expected)

    def comment_rules(self, sentence: str) -> list[str]:
        source = "// Fixes #123: " + sentence + "\nconst count = 1;\n"
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return rules_of("app.js", source)

    def test_comment_with_a_mixed_dotted_abbreviation_run_counts_one_sentence(self) -> None:
        """Test through the public caller instead."""
        self.assertNotIn(COMMENT_SHAPE, self.comment_rules(MIXED_DOTTED_RUN))

    def test_comment_with_unknown_initials_still_counts_several_sentences(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        self.assertIn(COMMENT_SHAPE, self.comment_rules(UNKNOWN_INITIALS))


if __name__ == "__main__":
    unittest.main()
