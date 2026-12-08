import json
import unittest

from in_memory_hook import DENY, LIBRARY_NEEDED, LIBRARY_READY, InMemoryHookCase

CONFIG_NAME = ".agent-discipline.json"
PASSIVE = "passive_voice"
REFERENCE = "unresolved_doc_reference"
NOTES = "docs/notes.md"
PASSIVE_NOTES = "# Notes\n\nThe file was changed.\n"
LOADER = "src/loader.js"
LOADER_SOURCE = "/**\n * Load the rows through [MissingLoader] for the report.\n */\nexport function load() {\n  return 1;\n}\n"


def enforced(rule):
    return {CONFIG_NAME: json.dumps({"rule_gates": {rule: "enforce"}})}


def rule_outcomes(case, rule):
    ledger = (case.state / "ledger" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    rows = map(json.loads, ledger)
    return sorted({(row["rule"], row["outcome"]) for row in rows
                   if row.get("session_id") == case.session() and row.get("rule") == rule})


class PassiveVoiceByDefault(InMemoryHookCase):
    def test_passive_sentence_is_reported_as_observe_without_a_deny(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.write(self.work / NOTES, PASSIVE_NOTES)
        self.assertEqual((verdict, rule_outcomes(self, PASSIVE)), ((None, [PASSIVE]), [(PASSIVE, "would_block")]))


class PassiveVoiceEnforcedByTheProject(InMemoryHookCase):
    files = enforced(PASSIVE)

    def test_project_config_that_enforces_the_rule_denies_a_passive_sentence(self):
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.write(self.work / NOTES, PASSIVE_NOTES)
        self.assertEqual((verdict, rule_outcomes(self, PASSIVE)), ((DENY, [PASSIVE]), [(PASSIVE, "block")]))


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class DocReferenceByDefault(InMemoryHookCase):
    language = True

    def test_doc_link_to_a_missing_name_is_reported_as_observe_without_a_deny(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.write(self.work / LOADER, LOADER_SOURCE)
        self.assertEqual((verdict, rule_outcomes(self, REFERENCE)), ((None, [REFERENCE]), [(REFERENCE, "would_block")]))


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class DocReferenceEnforcedByTheProject(InMemoryHookCase):
    language = True
    files = enforced(REFERENCE)

    def test_project_config_that_enforces_the_rule_denies_a_doc_link_to_a_missing_name(self):
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.write(self.work / LOADER, LOADER_SOURCE)
        self.assertEqual((verdict, rule_outcomes(self, REFERENCE)), ((DENY, [REFERENCE]), [(REFERENCE, "block")]))


if __name__ == "__main__":
    unittest.main()
