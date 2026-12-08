import unittest

from in_memory_hook import PROJECT
from lib import scanner


RULE = "ste_synonym_rotation"
NOTE_PATH = PROJECT.name + "-notes.md"
TRUE_ROTATION = "Check the cache.\n\nVerify the result.\n"
NON_VERB_USES = {
    "determiner": "Every check in this release follows that rule. A directive look-alike that ADW cannot confirm gets the observe rule.\n",
    "copula": "The wider match is correct.\n\nFix the path.\n",
    "possessive": "The tool's fix runs first.\n\nCorrect the path.\n",
}
NOUN_MARKERS = ("the", "a", "each", "every", "this", "its", "no", "whose", "your")
STAND_ALONE_DETERMINERS = {
    "that": "Run the lookups that fetch an index.",
    "these": "Let these fetch the index.",
    "those": "Let those fetch the index.",
    "some": "Let some fetch the index.",
    "all": "They all fetch the index.",
    "any": "Do any fetch the index?",
    "her": "Let her fetch the index.",
}


def rotation_rows(text: str) -> list[tuple[str, int]]:
    rows = scanner.scan_all(NOTE_PATH, text, None)
    return [(row["rule"], row["line"]) for row in rows if row["rule"] == RULE]


class SynonymRotationCountsVerbUsesOnly(unittest.TestCase):
    def test_a_group_word_used_as_a_noun_or_adjective_gives_no_rotation(self) -> None:
        """Use a parameterized test for several inputs."""
        for cue, text in NON_VERB_USES.items():
            with self.subTest(cue=cue):
                rows = rotation_rows(text)

                self.assertEqual(rows, [])

    def test_a_group_word_after_any_noun_marker_gives_no_rotation(self) -> None:
        """Use a parameterized test for several inputs."""
        for marker in NOUN_MARKERS:
            with self.subTest(marker=marker):
                rows = rotation_rows("Verify the file.\n\nThey read " + marker + " check first.\n")

                self.assertEqual(rows, [])

    def test_two_verbs_of_one_group_give_a_rotation_on_the_second_verb(self) -> None:
        """Feed input, check the return value."""
        self.assertEqual(rotation_rows(TRUE_ROTATION), [(RULE, 3)])

    def test_an_earlier_noun_use_does_not_become_the_anchor(self) -> None:
        """Feed input, check the return value."""
        rows = rotation_rows("The check runs first.\n\nConfirm the cache.\n\nVerify the result.\n")

        self.assertEqual(rows, [(RULE, 5)])

    def test_lets_is_no_possessive_so_the_verb_after_it_counts(self) -> None:
        """Feed input, check the return value."""
        self.assertEqual(rotation_rows("Let's check the cache. Verify the result.\n"), [(RULE, 1)])

    def test_a_stand_alone_determiner_keeps_the_verb_after_it(self) -> None:
        """Use a parameterized test for several inputs."""
        for cue, sentence in STAND_ALONE_DETERMINERS.items():
            with self.subTest(cue=cue):
                rows = rotation_rows("Get the file.\n\n" + sentence + "\n")

                self.assertEqual(rows, [(RULE, 3)])

    def test_punctuation_between_a_cue_and_the_verb_keeps_the_verb(self) -> None:
        """Feed input, check the return value."""
        rows = rotation_rows("Use the parser. If it fails to do this, fix the input.\n\nCorrect the file.\n")

        self.assertEqual(rows, [(RULE, 3)])

    def test_inflected_forms_and_hyphen_joins_are_no_group_words(self) -> None:
        """Feed input, check the return value."""
        rows = rotation_rows("Verify the file.\n\nThe parser checks it and the check-in step runs.\n")

        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
