import time
import unittest

from t13_wording_home import (
    ASSERTION,
    PASSED,
    Outcome,
    WordingHome,
    denial,
    lines,
    quoted,
    words,
)
from t20_layer_home import CITATION, CONTEXT, LIBRARY_NEEDED, LIBRARY_READY

TEST = "src/__tests__/legacy.test.js"
LEGACY_PROJECT = "legacy"
HOOK_SECONDS = 10
CASES = 3_500
SCANNED_CASES = 2_000
INHERITED_ONLY = Outcome(CONTEXT, ())
SIZE_BUDGET_ROW = ("language_layer", "not_checked", "not_checked", "size_budget")


def jest_case(number):
    return lines(
        f"test('case {number}', () => {{", f"  const label = 'item-{number}';",
        f"  expect(format(label)).toBe('item-{number}');", "});", "",
    )


LEGACY = "".join(jest_case(number) for number in range(CASES))
EDITED = CITATION + "\n" + LEGACY.replace("item-0'", "item-zero'", 1).removesuffix("\n")
SCANNED = "".join(jest_case(number) for number in range(SCANNED_CASES))
WORDED_CASE = SCANNED_CASES // 2
TOKEN_LINE = f"  expect(format(label)).toBe('item-{WORDED_CASE}');"
WORDED_LINE = "  expect(format(label)).toBe(" + quoted(words("The", "item", "could", "not", "be", "shown", "today.")) + ");"
WORDED = CITATION + "\n" + SCANNED.replace(TOKEN_LINE, WORDED_LINE, 1).removesuffix("\n")
WORDED_AT = WORDED.splitlines().index(WORDED_LINE) + 1


class LargeJestEditCases:
    home: WordingHome
    exact = False
    large_outcome = INHERITED_ONLY
    expected_size_budget_rows: tuple[tuple[str, str, str, str], ...] = ()

    @classmethod
    def setUpClass(cls):
        cls.home = WordingHome.open(cls, cls.exact, {LEGACY_PROJECT: {TEST: LEGACY}})

    def timed_edit(self):
        started = time.monotonic()
        outcome = self.home.outcome(self, TEST, EDITED, project=LEGACY_PROJECT)
        return outcome, time.monotonic() - started

    def large_not_checked_rows(self):
        path = str(self.home.project(LEGACY_PROJECT) / TEST)
        return tuple(
            (row.get("hook"), row.get("event"), row.get("outcome"), row.get("reason"))
            for row in self.home.ledger()
            if row.get("path") == path and row.get("reason") == "size_budget"
        )

    def test_fixture_is_a_legacy_file_of_at_least_300_kb(self):
        self.assertGreaterEqual(len(LEGACY.encode("utf-8")), 300_000)

    def test_edit_of_a_large_existing_jest_file_is_answered_within_the_hook_budget(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome, seconds = self.timed_edit()

        self.assertEqual(
            (outcome, seconds < HOOK_SECONDS, self.large_not_checked_rows()),
            (self.large_outcome, True, self.expected_size_budget_rows),
        )

    def test_edit_that_adds_a_sentence_assertion_deep_in_a_jest_file_is_denied_on_that_line(self):
        """Protection against regressions. The test fails when a real bug enters the code it exercises."""
        outcome = self.home.outcome(self, TEST, WORDED, project=LEGACY_PROJECT)
        self.assertEqual(outcome, denial(ASSERTION, WORDED_AT))


class LargeJestEditWithTheFallbackLexer(LargeJestEditCases, unittest.TestCase):
    exact = False


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class LargeJestEditWithTheLanguageLayer(LargeJestEditCases, unittest.TestCase):
    exact = True
    large_outcome = PASSED
    expected_size_budget_rows = (SIZE_BUDGET_ROW,)


if __name__ == "__main__":
    unittest.main()
