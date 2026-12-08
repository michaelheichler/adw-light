import os
import unittest
from hashlib import sha256
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase
from lib import (
    blocker_state,
    catalog,
    catalog_actions,
    catalog_de,
    config,
    hookio,
    reporting,
    scanner,
    ste_rules,
    stop_stall,
)
from lib.prose_language import ENGLISH, GERMAN

MESSAGE_FILE = "message.md"
SAMPLES = {
    "path": "src/app.py", "count": "3", "limit": "750", "cap": "80", "lines": "4", "words": "100",
}
NEUTRAL_SAMPLE = "value"
SEMICOLON_RULE = "prose_semicolon"
SEMICOLON_MESSAGE = "The cache is empty; the build reads the plan."
MISSING_KEY = "no_such_message_key"
PRESENT_ACTION = SEMICOLON_RULE
PRESENT_NOTICE = "commit_folder_missing"
HELD_PATH = "notes.md"
FIRST_RULE = "banned_dash"
SECOND_RULE = SEMICOLON_RULE
REPORT_PATHS = ("/reports/first.json", "/reports/second.json")
OVERFLOW = {"max_rows": 1}
BLOCK_CASES: tuple[tuple[str, tuple[str, dict]], ...] = (
    ("english", (ENGLISH, {})),
    ("english overflow", (ENGLISH, OVERFLOW)),
    ("german", (GERMAN, {})),
    ("german overflow", (GERMAN, OVERFLOW)),
)


class SampleFields(dict):
    def __missing__(self, field):
        return SAMPLES.get(field, NEUTRAL_SAMPLE)


def rendered(template: str) -> str:
    return template.format_map(SampleFields())


def english_messages() -> dict[str, str]:
    sources = {
        "ACTIONS": catalog_actions.ACTIONS,
        "VARIANTS": catalog_actions.VARIANTS,
        "NOTICES": catalog_actions.NOTICES,
    }
    texts = {
        f"{name}:{key}": rendered(text)
        for name, mapping in sources.items() for key, text in mapping.items()
    }
    titles = {**catalog.RULES, **catalog.UNGATED_RULES}
    texts.update({f"title:{key}": entry.title for key, entry in titles.items()})
    texts["contract"] = hookio.CONTRACT
    return texts


def blocking_rules(text: str) -> list[str]:
    rows = [
        *scanner.scan_all(MESSAGE_FILE, text, None),
        *ste_rules.scan_ste(MESSAGE_FILE, text, {}),
        *ste_rules.scan_doc_ste(MESSAGE_FILE, text, 1),
    ]
    blocking = config.Outcome.BLOCK
    return sorted(row["rule"] for row in rows if config.resolve_outcome(row, None) is blocking)


def prose_finding(rule: str, line: int, language: str) -> dict:
    return {
        "family": "prose", "rule": rule, "line": line, "detail": rule, "snippet": rule,
        "action": catalog_actions.action_text(rule), "path": HELD_PATH, "language": language,
    }


def block_findings(language: str, first_line: int = 1) -> list[dict]:
    first = prose_finding(FIRST_RULE, first_line, language)
    return [first, prose_finding(SECOND_RULE, 2, language)]


def held_reason(state_root: Path, reason: str, report: str) -> str:
    session = "s" + sha256(f"{reason}|{report}".encode()).hexdigest()[:16]
    scope = blocker_state.BlockerScope(session, "", state_root)
    blocker_state.set_pending(scope, HELD_PATH, reason)
    pending, _paths, _revision = blocker_state.details(session, "", state_root)
    return pending[HELD_PATH]


def stop_fingerprint(held: str) -> str:
    return stop_stall.fingerprint(stop_stall.BlockingSet([], [held]))


def held_pair(state_root: Path, case: tuple[str, dict], second_line: int = 1) -> tuple[str, str]:
    language, settings = case
    lines = (1, second_line)
    reasons = [
        reporting.compact_block(block_findings(language, line), settings, report_path=report)[0]
        for line, report in zip(lines, REPORT_PATHS, strict=True)
    ]
    pairs = zip(reasons, REPORT_PATHS, strict=True)
    first, second = (held_reason(state_root, reason, report) for reason, report in pairs)
    return first, second


class EnglishMessagesPassTheStyleRules(unittest.TestCase):
    def test_no_english_message_gets_a_block_outcome_under_the_default_gates(self) -> None:
        """A machine token passes, for example a rule id, a JSON key, an enum value, or an exit code."""
        messages = english_messages()

        for key, text in messages.items():
            with self.subTest(key=key):
                self.assertEqual(blocking_rules(text), [])

    def test_a_message_with_a_semicolon_between_clauses_gets_a_block_outcome(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        rules = blocking_rules(SEMICOLON_MESSAGE)

        self.assertEqual(rules, [SEMICOLON_RULE])


class MessageAccessorsAreStrict(unittest.TestCase):
    def test_a_present_action_key_returns_its_action(self) -> None:
        """Feed input, check the return value."""
        text = catalog_actions.action_text(PRESENT_ACTION)

        self.assertEqual(text, catalog_actions.ACTIONS[PRESENT_ACTION])

    def test_a_missing_action_key_raises(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        with self.assertRaises(KeyError):
            catalog_actions.action_text(MISSING_KEY)

    def test_a_present_notice_key_fills_its_fields(self) -> None:
        """For a text-producing function, assert on a transformation of the input."""
        text = catalog_actions.notice_text(PRESENT_NOTICE, folder=HELD_PATH)

        self.assertIn(HELD_PATH, text)

    def test_a_missing_notice_key_raises(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        with self.assertRaises(KeyError):
            catalog_actions.notice_text(MISSING_KEY)


class RepeatedBlocksIgnoreTheirReportLines(InMemoryHookCase):
    state: Path

    def test_identical_blocks_with_different_report_paths_hold_the_same_reason(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        for name, case in BLOCK_CASES:
            with self.subTest(case=name):
                first, second = held_pair(self.state, case)
                self.assertEqual(first, second)

    def test_identical_blocks_with_different_report_paths_share_one_stop_fingerprint(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, case in BLOCK_CASES:
            with self.subTest(case=name):
                first, second = held_pair(self.state, case)
                self.assertEqual(stop_fingerprint(first), stop_fingerprint(second))

    def test_blocks_with_different_findings_keep_different_stop_fingerprints(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        for name, case in BLOCK_CASES:
            with self.subTest(case=name):
                first, second = held_pair(self.state, case, second_line=5)
                self.assertNotEqual(stop_fingerprint(first), stop_fingerprint(second))


class GermanInheritedRowsKeepThePreserveInstruction(InMemoryHookCase):
    state: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        patcher = mock.patch.dict(os.environ, {"ADW_STATE_ROOT": str(cls.state)})
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def test_an_inherited_german_row_carries_the_preserve_instruction(self) -> None:
        """Assert on behavior the name or literal produces."""
        advice = reporting.inherited_advice([prose_finding(FIRST_RULE, 1, GERMAN)], None)

        self.assertIn(catalog_de.PRESERVE_ACTION, advice)

    def test_a_german_block_keeps_the_rule_action(self) -> None:
        """Assert on behavior the name or literal produces."""
        finding = prose_finding(FIRST_RULE, 1, GERMAN)

        _kind, message = reporting.verdict_message([(finding, config.Outcome.BLOCK)], None)

        self.assertIn(catalog_de.RULES[FIRST_RULE].action, message)


if __name__ == "__main__":
    unittest.main()
