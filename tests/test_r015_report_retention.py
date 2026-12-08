import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase
from lib import blocker_state, catalog_actions, catalog_de, reporting, session_state
from lib.findings import Finding
from lib.import_advice import imported_advice
from lib.prose_language import ENGLISH, GERMAN

HELD_PATH = "notes.md"
OTHER_PATH = "other.md"
FIRST_RULE = "banned_dash"
SECOND_RULE = "prose_semicolon"
THIRD_RULE = "prose_colon"
OVERFLOW = {"max_rows": 1}
NEWER_REPORTS = reporting.MAX_REPORT_FILES
OLD_TIME = 1_000_000_000
LANGUAGES = (ENGLISH, GERMAN)
WRITERS = ("set_pending", "apply_paths")
HELD_CASES = {
    f"{language} {tail} {writer}": (language, settings, writer)
    for language in LANGUAGES
    for tail, settings in (("report", {}), ("overflow", OVERFLOW))
    for writer in WRITERS
}
LEGACY_CASES = ("legacy", "legacy then set_pending")
CLEARED = "cleared"
HELD_KEY = session_state.HELD_REPORTS_KEY
FILES_NOUN = dict(catalog_de.IMPORTED_LEAD.nouns)["files"]


def prose_finding(rule: str, line: int, language: str) -> dict:
    return {
        "family": "prose", "rule": rule, "line": line, "detail": rule, "snippet": rule,
        "action": catalog_actions.action_text(rule), "path": HELD_PATH, "language": language,
    }


def copied_finding(index: int) -> dict:
    return {**prose_finding(FIRST_RULE, 1, GERMAN), "path": f"copy{index}.md"}


def findings(language: str, count: int) -> list[dict]:
    rules = (FIRST_RULE, SECOND_RULE, THIRD_RULE)
    return [prose_finding(rule, line, language) for line, rule in enumerate(rules[:count], start=1)]


def report_of(message: str) -> str:
    return blocker_state.REPORT_LINE_RE.findall(message)[0]


def counted_word(text: str, count: int, words: int = 1) -> str:
    pattern = r"\S+?" + r" \S+?" * (words - 1)
    return re.findall(rf"(?<!\d){count} ({pattern})[.:]?(?:\s|$)", text)[0]


def scope_for(name: str, state: Path) -> blocker_state.BlockerScope:
    session = "s" + re.sub(r"[^a-z0-9]", "", name.lower())
    return blocker_state.BlockerScope(session, "", state)


def hold(name: str, case: tuple[str, dict, str], state: Path) -> str:
    language, settings, writer = case
    reason = reporting.compact_block(findings(language, 2), settings)[0]
    scope = scope_for(name, state)
    if writer == "set_pending":
        blocker_state.set_pending(scope, HELD_PATH, reason)
    else:
        blocker_state.apply_paths(scope, [HELD_PATH], {HELD_PATH: reason})
    return report_of(reason)


def hold_legacy(name: str, state: Path) -> str:
    reason = reporting.compact_block(findings(GERMAN, 2), OVERFLOW)[0]
    scope = scope_for(name, state)
    bucket = {"pending": {HELD_PATH: reason}, "paths": [], "revision": 1}
    session_state.write_state(scope.session_id, {blocker_state.KEY: {"": bucket}}, state)
    if name != LEGACY_CASES[0]:
        other = reporting.compact_block(findings(ENGLISH, 1), {})[0]
        blocker_state.set_pending(scope, OTHER_PATH, other)
    return report_of(reason)


def hold_cleared(state: Path) -> str:
    reason = reporting.compact_block(findings(ENGLISH, 2), {})[0]
    scope = scope_for(CLEARED, state)
    blocker_state.set_pending(scope, HELD_PATH, reason)
    blocker_state.clear_pending(scope, HELD_PATH)
    return report_of(reason)


def stored_scope(pending: object, held: object) -> dict:
    return {"pending": {HELD_PATH: pending}, HELD_KEY: held}


def malformed_scopes() -> dict[str, tuple[object, str]]:
    reason = reporting.compact_block(findings(ENGLISH, 1), {})[0]
    numbered, listed, text, neighbour = (reporting.write_full_report([], None) for _ in range(4))
    return {
        "held value None": (stored_scope(reason, {HELD_PATH: None}), report_of(reason)),
        "pending reason a number": (stored_scope(1, {HELD_PATH: [numbered]}), numbered),
        "scope a list": ([listed], listed),
        "held_reports a string": (stored_scope(1, text), text),
        "valid neighbour": (stored_scope(reason, {HELD_PATH: [neighbour]}), neighbour),
    }


class StateRootCase(InMemoryHookCase):
    state: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        patcher = mock.patch.dict(os.environ, {"ADW_STATE_ROOT": str(cls.state)})
        patcher.start()
        cls.addClassCleanup(patcher.stop)


class InheritedReportsLoadAsFindings(StateRootCase):
    def test_inherited_report_rows_load_through_finding_from_dict(self) -> None:
        """Feed input, check the return value."""
        for language in LANGUAGES:
            with self.subTest(language=language):
                advice = reporting.inherited_advice(findings(language, 1), None)
                rows = json.loads(Path(report_of(advice)).read_text(encoding="utf-8"))
                self.assertEqual([Finding.from_dict(row).rule for row in rows], [FIRST_RULE])

    def test_a_report_row_with_an_unknown_key_is_refused(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        row = {**prose_finding(FIRST_RULE, 1, GERMAN), "action_de": catalog_de.PRESERVE_ACTION}

        with self.assertRaises(ValueError):
            Finding.from_dict(row)


class HeldReportsSurvivePruning(StateRootCase):
    held: dict[str, str]
    legacy: dict[str, str]
    cleared: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        blockers = cls.state / "state"
        cls.held = {name: hold(name, case, blockers) for name, case in HELD_CASES.items()}
        cls.legacy = {name: hold_legacy(name, blockers) for name in LEGACY_CASES}
        cls.cleared = hold_cleared(blockers)
        for report in (*cls.held.values(), *cls.legacy.values(), cls.cleared):
            os.utime(report, (OLD_TIME, OLD_TIME))
        for _ in range(NEWER_REPORTS):
            reporting.write_full_report([], None)

    def test_a_pending_blocker_keeps_its_report_after_newer_reports(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, report in self.held.items():
            with self.subTest(case=name):
                self.assertTrue(Path(report).exists())

    def test_a_legacy_held_reason_keeps_its_report_after_newer_reports(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, report in self.legacy.items():
            with self.subTest(case=name):
                self.assertTrue(Path(report).exists())

    def test_a_cleared_blocker_loses_its_report_after_newer_reports(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        self.assertFalse(Path(self.cleared).exists())


class MalformedBlockerStateKeepsReports(StateRootCase):
    cases: dict[str, tuple[object, str]]
    cleared: str
    created: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        blockers = cls.state / "state"
        cls.cases = malformed_scopes()
        cls.cleared = hold_cleared(blockers)
        scopes = {name: stored for name, (stored, _report) in cls.cases.items()}
        session_state.write_state("smalformed", {blocker_state.KEY: scopes}, blockers)
        for _scope, report in (*cls.cases.values(), (None, cls.cleared)):
            os.utime(report, (OLD_TIME, OLD_TIME))
        cls.created = [reporting.write_full_report([], None) for _ in range(NEWER_REPORTS)][-1]

    def test_report_creation_over_malformed_blocker_state_returns_an_existing_report(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        self.assertTrue(Path(self.created).exists())

    def test_each_report_a_malformed_state_references_survives_newer_reports(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, (_scope, report) in self.cases.items():
            with self.subTest(case=name):
                self.assertTrue(Path(report).exists())

    def test_a_cleared_blocker_beside_malformed_state_loses_its_report(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        self.assertFalse(Path(self.cleared).exists())


class GermanCountsPickTheNounForm(StateRootCase):
    def test_the_inherited_lead_counts_findings_in_the_right_form(self) -> None:
        """Use a parameterized test for several inputs."""
        for count, noun in ((1, catalog_de.FINDINGS.singular), (2, catalog_de.FINDINGS.plural)):
            with self.subTest(count=count):
                lead = reporting.inherited_advice(findings(GERMAN, count), None).splitlines()[0]
                self.assertEqual(counted_word(lead, count), noun)

    def test_the_imported_lead_counts_findings_and_files_in_the_right_form(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (1, catalog_de.FINDINGS.singular, FILES_NOUN.singular),
            (2, catalog_de.FINDINGS.plural, FILES_NOUN.plural),
        )
        for count, finding_noun, file_noun in cases:
            with self.subTest(count=count):
                rows = [copied_finding(index) for index in range(count)]
                lead = imported_advice(rows).splitlines()[0]
                files = counted_word(lead.partition(" in ")[2], count, words=2)
                found = (counted_word(lead, count), files)
                self.assertEqual(found, (finding_noun, file_noun))

    def test_the_overflow_label_counts_hidden_findings_in_the_right_form(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = ((1, catalog_de.MORE_FINDINGS.singular), (2, catalog_de.MORE_FINDINGS.plural))
        for extra, noun in cases:
            with self.subTest(extra=extra):
                message = reporting.compact_block(findings(GERMAN, extra + 1), OVERFLOW)[0]
                tail = message.splitlines()[-1]
                self.assertEqual(tail.partition(": ")[0], f"{extra} {noun}")


if __name__ == "__main__":
    unittest.main()
