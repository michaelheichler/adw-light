import importlib
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))
scanner = importlib.import_module("lib.scanner")


class QuotedWordsTests(unittest.TestCase):
    def _assert_quoted_phrase_has_no_findings(
        self,
        phrase: str,
        opening_quote: str,
        closing_quote: str,
    ) -> None:
        findings = scanner.scan_all(
            "memory/note.md",
            opening_quote + phrase + closing_quote,
            {},
        )

        self.assertEqual([], findings)

    def _assert_quote_hides_opening_families(
        self,
        quote: str,
        opening_quote: str,
        closing_quote: str,
    ) -> None:
        with self.subTest(quote=quote, family="formulaic_opener"):
            self._assert_quoted_phrase_has_no_findings(
                "In a world where systems fail, checks matter.",
                opening_quote,
                closing_quote,
            )
        with self.subTest(quote=quote, family="formulaic_filler"):
            self._assert_quoted_phrase_has_no_findings(
                "It is worth noting that checks matter.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="filler_phrase"):
            self._assert_quoted_phrase_has_no_findings(
                "At its core, the check matters.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="throat_clearing_opener"):
            self._assert_quoted_phrase_has_no_findings(
                "The check starts. Here is the point: checks matter.",
                opening_quote,
                closing_quote,
            )
        with self.subTest(quote=quote, family="throat_clearing_idiom"):
            self._assert_quoted_phrase_has_no_findings(
                "It turns out the check fails.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="emphasis_crutch"):
            self._assert_quoted_phrase_has_no_findings(
                "Make no mistake, checks matter.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="meta_commentary"):
            self._assert_quoted_phrase_has_no_findings(
                "The check starts. In this article, we will test the check.",
                opening_quote,
                closing_quote,
            )

    def _assert_quote_hides_claim_families(
        self,
        quote: str,
        opening_quote: str,
        closing_quote: str,
    ) -> None:
        with self.subTest(quote=quote, family="meta_commentary_idiom"):
            self._assert_quoted_phrase_has_no_findings(
                "You already know this, but checks fail.",
                opening_quote,
                closing_quote,
            )
        with self.subTest(quote=quote, family="telling_not_showing"):
            self._assert_quoted_phrase_has_no_findings(
                "This is genuinely hard.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="vague_declarative"):
            self._assert_quoted_phrase_has_no_findings(
                "The stakes are high.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="performative_emphasis"):
            self._assert_quoted_phrase_has_no_findings(
                "The failures exist, I promise.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="banned_adverb"):
            self._assert_quoted_phrase_has_no_findings(
                "Just ship it.", opening_quote, closing_quote
            )
        with self.subTest(quote=quote, family="business_jargon"):
            self._assert_quoted_phrase_has_no_findings(
                "We need a deep dive before release.", opening_quote, closing_quote
            )

    def test_quoted_owner_words_give_no_banned_adverb(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scanner.scan_all(
            "memory/note.md",
            'The owner said "Just ship it today." We ship it.',
            {},
        )

        self.assertNotIn("banned_adverb", [row["rule"] for row in findings])

    def test_the_same_word_outside_quotes_still_gives_banned_adverb(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scanner.scan_all("memory/note.md", "Just ship it.", {})

        self.assertIn("banned_adverb", [row["rule"] for row in findings])

    def test_straight_curly_and_german_quotes_hide_their_text_from_every_prose_family(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        self._assert_quote_hides_opening_families("straight", '"', '"')
        self._assert_quote_hides_claim_families("straight", '"', '"')
        self._assert_quote_hides_opening_families("curly", "“", "”")
        self._assert_quote_hides_claim_families("curly", "“", "”")
        self._assert_quote_hides_opening_families("german", "„", "“")
        self._assert_quote_hides_claim_families("german", "„", "“")

    def test_words_outside_the_quotes_on_the_same_line_are_still_scanned(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scanner.scan_all(
            "memory/note.md",
            'The owner said "Ship it." Just ship it.',
            {},
        )

        self.assertIn("banned_adverb", [row["rule"] for row in findings])

    def test_line_with_an_unbalanced_double_quote_is_scanned_in_full(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scanner.scan_all(
            "memory/note.md",
            'The owner said "Just ship it today. We ship it.',
            {},
        )

        self.assertIn("banned_adverb", [row["rule"] for row in findings])

    def test_line_with_three_double_quotes_is_scanned_in_full(self):
        """A test must verify what the code does for its client, never how it does it."""
        findings = scanner.scan_all(
            "memory/note.md",
            'The owner said "Just ship it." Then said "Proceed.',
            {},
        )

        self.assertIn("banned_adverb", [row["rule"] for row in findings])


if __name__ == "__main__":
    unittest.main()
