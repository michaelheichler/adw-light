import json
import unittest
from pathlib import Path
from unittest import mock

from in_memory_hook import DENY, InMemoryHookCase, decision_of

WRITE_UNPROVEN = "write_unproven"
WOULD_BLOCK = "would_block"


class UnprovenPayloadTests(InMemoryHookCase):
    home: Path
    state: Path
    work: Path

    def pre_tool(self, tool_name, tool_input):
        response = self.respond(
            "PreToolUse",
            {"cwd": str(self.work), "tool_name": tool_name, "tool_input": tool_input},
        )
        return decision_of(response)

    def ledger_entries(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return tuple(
            row
            for line in lines
            if line.strip()
            for row in (json.loads(line),)
            if row.get("session_id") == self.session() and row.get("rule")
        )

    def ledger_rows(self):
        return tuple((row["rule"], row["outcome"]) for row in self.ledger_entries())

    def verdict(self, tool_name, tool_input):
        return self.pre_tool(tool_name, tool_input), self.ledger_rows()

    def python_verdict(self, code):
        return self.verdict("Python", {"code": code})

    def test_python_tool_call_that_cannot_be_proven_read_only_is_allowed_with_one_row(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(
            self.python_verdict("exec(source)"),
            (None, ((WRITE_UNPROVEN, WOULD_BLOCK),)),
        )

    def test_inline_perl_ruby_and_node_payloads_get_one_report_only_row(self):
        """Prefer output based tests."""
        perl = self.pre_tool("Bash", {"command": "perl -e 'eval $ARGV[0]'"})
        ruby = self.pre_tool("Bash", {"command": "ruby -e 'eval(ARGV[0])'"})
        node = self.pre_tool("Bash", {"command": "node -e 'eval(process.argv[1])'"})

        self.assertEqual(
            ((perl, ruby, node), self.ledger_rows()),
            (
                (None, None, None),
                ((WRITE_UNPROVEN, WOULD_BLOCK),) * 3,
            ),
        )

    def test_payload_writing_banned_prose_to_a_literal_readme_is_denied(self):
        """Feed input, check the return value."""
        code = (
            'from pathlib import Path; Path("README.md").write_text("We utilize this.")'
        )

        self.assertEqual(self.python_verdict(code), (DENY, (("utilize", "block"),)))

    def test_literal_open_write_with_banned_prose_is_denied(self):
        """Feed input, check the return value."""
        code = 'open("README.md", "w").write("We utilize this.")'

        self.assertEqual(self.python_verdict(code), (DENY, (("utilize", "block"),)))

    def test_literal_target_in_the_plugin_install_or_cache_is_denied(self):
        """Stay on the public API. Do not make a private method public to test it."""
        target = self.home / ".claude/plugins/cache/adw-light/adw-light/1/notes.md"
        code = f"from pathlib import Path; Path({str(target)!r}).write_text('x')"

        self.assertEqual(
            self.python_verdict(code),
            (DENY, (("watcher_install_surface", "block"),)),
        )

    def test_literal_target_in_the_adw_state_folder_is_denied(self):
        """Everything else counts as an implementation detail."""
        target = self.state / "notes.json"
        code = f"from pathlib import Path; Path({str(target)!r}).write_text('x')"

        self.assertEqual(
            self.python_verdict(code),
            (DENY, (("state_mutation", "block"),)),
        )

    def test_unproven_payload_row_carries_session_path_and_reason(self):
        """State based."""
        decision = self.pre_tool("Python", {"code": "exec(source)"})
        rows = tuple(
            row for row in self.ledger_entries() if row["rule"] == WRITE_UNPROVEN
        )
        row: dict[str, object] = next(iter(rows), {})

        self.assertEqual(
            (
                decision,
                len(rows),
                row.get("outcome"),
                row.get("event"),
                row.get("hook"),
                row.get("session_id"),
                row.get("path"),
                bool(row.get("reason")),
            ),
            (
                None,
                1,
                WOULD_BLOCK,
                "not_checked",
                "pre_python",
                self.session(),
                str(self.work),
                True,
            ),
        )

    def test_unexpected_exception_inside_the_payload_gate_still_denies(self):
        """Fast feedback. The test runs quickly."""
        with mock.patch("pre_python.python_rejection", side_effect=RuntimeError):
            verdict = self.python_verdict("print('safe')")

        self.assertEqual(verdict[0], DENY)


if __name__ == "__main__":
    unittest.main()
