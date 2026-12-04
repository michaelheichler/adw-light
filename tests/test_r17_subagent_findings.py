import json
import os
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase

from adw_light import run_hook

BLOCK = "block"
OBSERVE = "observe"
RULE = "utilize"
SUBAGENT_TYPE = "general-purpose"
FLAGGED_PROSE = "We utilize this tool for the build.\n"


class SubagentFindingTests(InMemoryHookCase):
    home: Path
    state: Path
    work: Path
    agent_type = SUBAGENT_TYPE
    first_agent_id = "agent-a"
    second_agent_id = "agent-b"

    def respond_on(self, event, payload, host="claude"):
        body = {"session_id": self.session(), "hook_event_name": event, **payload}
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(
                event,
                body,
                host=host,
                state_dir=self.state,
                git_view=self.git_view(),
            )

    def record_write(self, path, agent_id=None, host="claude"):
        tool_input = {"file_path": str(path), "content": FLAGGED_PROSE}
        payload = {
            "cwd": str(self.work),
            "tool_name": "Write",
            "tool_input": tool_input,
        }
        if agent_id is not None:
            payload.update({"agent_id": agent_id, "agent_type": self.agent_type})
        self.respond_on("PreToolUse", payload, host)
        path.write_text(FLAGGED_PROSE, encoding="utf-8")
        self.respond_on(
            "PostToolUse",
            {**payload, "tool_response": {"filePath": str(path)}},
            host,
        )

    def lead_stop(self, host="claude"):
        return self.respond_on(
            "Stop",
            {"cwd": str(self.work), "last_assistant_message": "Done."},
            host,
        )

    def subagent_stop(self, agent_id):
        return self.respond_on(
            "SubagentStop",
            {
                "cwd": str(self.work),
                "agent_id": agent_id,
                "agent_type": self.agent_type,
                "last_assistant_message": "Done.",
            },
        )

    def ledger_observe_rows(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        rows = [json.loads(line) for line in lines if line.strip()]
        return [
            row
            for row in rows
            if row.get("session_id") == self.session()
            and row.get("event") == "Stop"
            and row.get("outcome") == OBSERVE
        ]

    def two_subagent_findings(self, host="claude"):
        first = self.work / f"{self._testMethodName}-first.md"
        second = self.work / f"{self._testMethodName}-second.md"
        self.record_write(first, self.first_agent_id, host)
        self.record_write(second, self.second_agent_id, host)
        return first, second

    def note_change_sequence(self):
        first = self.work / f"{self._testMethodName}-first.md"
        second = self.work / f"{self._testMethodName}-second.md"
        self.record_write(first, self.first_agent_id)
        initial = self.lead_stop()
        unchanged = self.lead_stop()
        self.record_write(second, self.second_agent_id)
        changed = self.lead_stop()
        return initial, unchanged, changed

    def codex_ledger_sequence(self):
        first = self.work / f"{self._testMethodName}-first.md"
        second = self.work / f"{self._testMethodName}-second.md"
        self.record_write(first, self.first_agent_id, "codex")
        self.lead_stop("codex")
        after_initial = len(self.ledger_observe_rows())
        self.lead_stop("codex")
        after_unchanged = len(self.ledger_observe_rows())
        self.record_write(second, self.second_agent_id, "codex")
        self.lead_stop("codex")
        return after_initial, after_unchanged, len(self.ledger_observe_rows())

    def test_lead_stop_with_only_subagent_findings_is_not_blocked(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.two_subagent_findings()

        response = self.lead_stop()

        self.assertNotIn("decision", response)

    def test_claude_lead_gets_one_system_message_naming_subagent_file_and_rule(self):
        """A test must verify what the code does for its client, never how it does it."""
        first, second = self.two_subagent_findings()

        response = self.lead_stop()
        note = response.get("systemMessage", "")

        self.assertEqual(tuple(response).count("systemMessage"), 1)
        self.assertIn(self.first_agent_id, note)
        self.assertIn(self.second_agent_id, note)
        self.assertIn(first.name, note)
        self.assertIn(second.name, note)
        self.assertIn(RULE, note)

    def test_unchanged_set_gives_no_new_note_and_a_changed_set_gives_one(self):
        """A test must verify what the code does for its client, never how it does it."""
        initial, unchanged, changed = self.note_change_sequence()

        self.assertEqual(
            (
                "systemMessage" in initial,
                "systemMessage" in unchanged,
                "systemMessage" in changed,
            ),
            (True, False, True),
        )

    def test_codex_lead_gets_one_observe_ledger_row_per_changed_set(self):
        """A test must verify what the code does for its client, never how it does it."""
        counts = self.codex_ledger_sequence()

        self.assertEqual(counts, (1, 1, 2))

    def test_subagent_finding_blocks_that_subagents_stop(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / f"{self._testMethodName}.md"
        self.record_write(path, self.first_agent_id)

        response = self.subagent_stop(self.first_agent_id)

        self.assertEqual(response.get("decision"), BLOCK)

    def test_lead_own_findings_still_block_the_lead_stop(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / f"{self._testMethodName}.md"
        self.record_write(path)

        response = self.lead_stop()

        self.assertEqual(response.get("decision"), BLOCK)
