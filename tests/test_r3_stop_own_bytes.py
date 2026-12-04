import json
from pathlib import Path

from in_memory_hook import InMemoryHookCase
from lib import blocker_state, session_state
from lib.git_port import FakeGitView

BLOCK = "block"
CHANGED_SINCE_WRITE = "changed_since_write"
FLAGGED_RULE = "utilize"
FLAGGED_PROSE = "We utilize this tool for the build.\n"
OTHER_FLAGGED_PROSE = "We utilize this cache for the release.\n"
NOT_CHECKED = "not_checked"


class StopOwnBytesTests(InMemoryHookCase):
    state: Path
    view: FakeGitView
    work: Path

    def git_view(self):
        return getattr(self, "view", super().git_view())

    def record_write(self, path, content, agent_id="agent-a"):
        payload = {
            "cwd": str(self.work),
            "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": content},
            "agent_id": agent_id,
        }
        self.respond("PreToolUse", payload)
        path.write_text(content, encoding="utf-8")
        self.respond(
            "PostToolUse",
            {**payload, "tool_response": {"filePath": str(path)}},
        )

    def stop(self, agent_id="agent-a"):
        return self.respond(
            "Stop",
            {
                "cwd": str(self.work),
                "agent_id": agent_id,
                "last_assistant_message": "Done.",
            },
        )

    def ledger_rows(self, path=None, event=None):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        rows = [json.loads(line) for line in lines if line.strip()]
        return [
            row
            for row in rows
            if row.get("session_id") == self.session()
            and (path is None or row.get("path") == str(path))
            and (event is None or row.get("event") == event)
        ]

    def report_paths(self):
        return set((self.state / "reports").glob(self.session() + "-*.json"))

    def new_report_rules(self, before):
        reports = self.report_paths() - before
        return {
            row["rule"]
            for report in reports
            for row in json.loads(report.read_text(encoding="utf-8"))
        }

    def test_same_bytes_at_stop_still_block(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "same-bytes.md"
        self.record_write(path, FLAGGED_PROSE)
        reports_before = self.report_paths()

        response = self.stop()
        rules = self.new_report_rules(reports_before)

        self.assertEqual((response.get("decision"), rules), (BLOCK, {FLAGGED_RULE}))

    def test_file_changed_by_another_actor_does_not_block_stop(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "changed-by-other.md"
        self.record_write(path, FLAGGED_PROSE)
        path.write_text(OTHER_FLAGGED_PROSE, encoding="utf-8")

        response = self.stop()

        self.assertNotIn("decision", response)

    def test_changed_file_gets_exactly_one_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "changed-note.md"
        self.record_write(path, FLAGGED_PROSE)
        path.write_text(OTHER_FLAGGED_PROSE, encoding="utf-8")

        self.stop()
        rows = [
            row
            for row in self.ledger_rows(path, "Stop")
            if row.get("rule") == CHANGED_SINCE_WRITE
        ]

        self.assertEqual(
            [(row.get("rule"), row.get("outcome")) for row in rows],
            [(CHANGED_SINCE_WRITE, NOT_CHECKED)],
        )

    def test_changed_ignored_tool_output_keeps_the_changed_note_and_reports_prose(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / ".vbw" / "runtime" / "changed-output.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        ignored = {".vbw/.gitignore": "runtime/\n"}
        self.view = FakeGitView(
            {
                "roots": {
                    str(self.work): {
                        "index": ignored,
                        "disk": ignored,
                        "revisions": {"base": ignored},
                        "refs": {"HEAD": "base"},
                        "ignore": [
                            {"source": ".vbw/.gitignore", "pattern": "runtime/"}
                        ],
                    }
                }
            }
        )
        self.record_write(path, FLAGGED_PROSE)
        path.write_text(
            "src/a.py:1: output\nsrc/b.py:2: output\nsrc/c.py:3: output\n"
            + OTHER_FLAGGED_PROSE,
            encoding="utf-8",
        )

        response = self.stop()
        rows = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(path, "Stop")
        ]

        self.assertEqual(
            ("decision" in response, rows.count((CHANGED_SINCE_WRITE, NOT_CHECKED)),
             (FLAGGED_RULE, "would_block") in rows),
            (False, 1, True),
        )

    def test_file_gone_at_stop_gives_no_finding_no_note_and_no_block(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "gone-at-stop.md"
        self.record_write(path, FLAGGED_PROSE)
        path.unlink()

        response = self.stop()
        rows = self.ledger_rows(path, "Stop")

        self.assertEqual(("decision" in response, rows), (False, []))

    def test_file_the_agent_never_wrote_gets_no_stop_block(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "never-written.md"
        path.write_text(FLAGGED_PROSE, encoding="utf-8")
        scope = blocker_state.BlockerScope(
            self.session(), "agent-a", str(self.state / "state")
        )
        blocker_state.touch_paths(scope, [str(path)])

        response = self.stop()

        self.assertNotIn("decision", response)

    def test_old_state_without_the_hash_key_loads_and_its_files_get_the_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "old-state.md"
        path.write_text(FLAGGED_PROSE, encoding="utf-8")
        session_state.write_state(
            self.session(),
            {
                "unresolved_blockers": {
                    "agent-a": {
                        "pending": {},
                        "paths": [str(path)],
                        "revision": 1,
                    }
                }
            },
            self.state / "state",
        )

        response = self.stop()
        notes = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(path, "Stop")
            if row.get("rule") == CHANGED_SINCE_WRITE
        ]

        self.assertEqual(
            ("decision" in response, notes),
            (False, [(CHANGED_SINCE_WRITE, NOT_CHECKED)]),
        )

    def test_legacy_changed_ignored_tool_output_keeps_note_and_report_rows(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / ".vbw" / "runtime" / "legacy-output.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        ignored = {".vbw/.gitignore": "runtime/\n"}
        self.view = FakeGitView(
            {
                "roots": {
                    str(self.work): {
                        "index": ignored,
                        "disk": ignored,
                        "revisions": {"base": ignored},
                        "refs": {"HEAD": "base"},
                        "ignore": [
                            {"source": ".vbw/.gitignore", "pattern": "runtime/"}
                        ],
                    }
                }
            }
        )
        path.write_text(
            "src/a.py:1: output\nsrc/b.py:2: output\nsrc/c.py:3: output\n"
            + FLAGGED_PROSE,
            encoding="utf-8",
        )
        session_state.write_state(
            self.session(),
            {
                "unresolved_blockers": {
                    "agent-a": {
                        "pending": {},
                        "paths": [str(path)],
                        "revision": 1,
                    }
                }
            },
            self.state / "state",
        )

        response = self.stop()
        rows = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(path, "Stop")
        ]

        self.assertEqual(
            (
                "decision" in response,
                rows.count((CHANGED_SINCE_WRITE, NOT_CHECKED)),
                rows.count((FLAGGED_RULE, "would_block")),
            ),
            (False, 1, 1),
        )

    def test_file_skipped_at_stop_is_still_checked_at_commit(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "checked-at-commit.md"
        self.record_write(path, FLAGGED_PROSE)
        path.write_text(OTHER_FLAGGED_PROSE, encoding="utf-8")
        stopped = self.stop()
        relative = path.relative_to(self.work).as_posix()
        self.view = FakeGitView(
            {
                "roots": {
                    str(self.work): {
                        "index": {relative: OTHER_FLAGGED_PROSE},
                        "disk": {relative: OTHER_FLAGGED_PROSE},
                        "revisions": {"base": {}},
                        "refs": {"HEAD": "base"},
                    }
                }
            }
        )

        committed = self.respond(
            "PreToolUse",
            {
                "cwd": str(self.work),
                "tool_name": "Bash",
                "tool_input": {"command": "git commit -m check"},
                "agent_id": "agent-a",
            },
        )
        commit_rules = {
            row.get("rule")
            for row in self.ledger_rows(event="PreCommit")
            if row.get("outcome") == BLOCK
        }

        self.assertEqual(
            (
                "decision" in stopped,
                committed.get("hookSpecificOutput", {}).get("permissionDecision"),
                commit_rules,
            ),
            (False, "deny", {FLAGGED_RULE}),
        )
