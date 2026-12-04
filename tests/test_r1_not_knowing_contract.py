import json
import os
import sys
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

batch = import_module("batch")
failure = import_module("failure")
pre_write = import_module("pre_write")
prompt_submit = import_module("prompt_submit")
record = import_module("record")
session_end = import_module("session_end")
session_start = import_module("session_start")
stop = import_module("stop")
subagent_start = import_module("subagent_start")
subagent_stop = import_module("subagent_stop")
fixture_prose = import_module("lib.fixture_prose")
held_verdicts = import_module("lib.held_verdicts")
session_state = import_module("lib.session_state")
git_port = import_module("lib.git_port")
run_hook = import_module("adw_light").run_hook
FakeGitViewBase: Any = git_port.FakeGitView


class LimitGitView(FakeGitViewBase):
    def disk_paths(self, root):
        raise fixture_prose.SearchLimit


NO_REPOSITORY = git_port.FakeGitView({"roots": {}})
LIMIT_REACHED = LimitGitView({"roots": {}})


class NotKnowingContractTests(unittest.TestCase):
    root: Path
    home: Path
    work: Path
    prompt_work: Path
    budget_path: Path
    fixture_path: Path
    config_path: Path
    state_dir: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.home = cls.root / "home"
        cls.home.mkdir()
        cls.work = cls.root / "work"
        (cls.work / "tests" / "fixtures").mkdir(parents=True)
        cls.budget_path = cls.work / "budget.md"
        cls.budget_path.write_text("We utilize this tool.\n", encoding="utf-8")
        cls.fixture_path = cls.work / "tests" / "fixtures" / "sample.txt"
        cls.fixture_path.write_text("plain fixture data\n", encoding="utf-8")
        cls.prompt_work = cls.root / "prompt-work"
        cls.prompt_work.mkdir()
        cls.config_path = cls.prompt_work / ".agent-discipline.json"
        cls.config_path.write_text(
            json.dumps({"data_boundary": {"enabled": True}}), encoding="utf-8"
        )
        cls.state_dir = cls.root / "adw-state"
        environment = mock.patch.dict(
            os.environ,
            {"HOME": str(cls.home), "PATH": os.environ.get("PATH", "")},
            clear=True,
        )
        environment.start()
        cls.addClassCleanup(environment.stop)

    def run_event(self, event, session, payload, git_view=NO_REPOSITORY):
        body = {
            "session_id": session,
            "hook_event_name": event,
            "cwd": str(self.work),
            **payload,
        }
        return run_hook(event, body, state_dir=self.state_dir, git_view=git_view)

    def run_prompt_event(self, session, payload):
        body = {
            "session_id": session,
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(self.prompt_work),
            **payload,
        }
        return run_hook(
            "UserPromptSubmit",
            body,
            state_dir=self.state_dir,
            git_view=NO_REPOSITORY,
        )

    def ledger_rows(self, session):
        ledger = self.state_dir / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return [
            row
            for line in lines
            if (row := json.loads(line)).get("session_id") == session
        ]

    @staticmethod
    def decision(response):
        return response.get("hookSpecificOutput", {}).get(
            "permissionDecision", response.get("decision")
        )

    def assert_not_checked_case(self, trigger):
        response, rows = trigger()
        not_checked = [row for row in rows if row.get("outcome") == "not_checked"]
        self.assertEqual(1, len(not_checked))
        self.assertEqual("not_checked", not_checked[0]["outcome"])
        self.assertIsNone(self.decision(response))
        return set(not_checked[0])

    def budget_case(self):
        session = "r1-budget"
        self.run_event(
            "PostToolUse",
            session,
            {"tool_name": "Write", "tool_input": {"file_path": str(self.budget_path)}},
        )
        with mock.patch.object(
            stop.stop_scan, "remaining", side_effect=stop.stop_scan.OutOfTime
        ):
            response = self.run_event("Stop", session, {})
        return response, self.ledger_rows(session)

    def limit_case(self):
        session = "r1-limit"
        response = self.run_event(
            "PreToolUse",
            session,
            {
                "tool_name": "Write",
                "tool_input": {
                    "file_path": str(self.fixture_path),
                    "content": "plain fixture data\n",
                },
            },
            LIMIT_REACHED,
        )
        return response, self.ledger_rows(session)

    def unreadable_state_case(self):
        session = "r1-unreadable-state"
        state_root = self.state_dir / "state"
        session_state.update_state(
            session,
            lambda state: {**state, held_verdicts.UPHELD_KEY: "unreadable"},
            state_root,
        )
        response = self.run_event("Stop", session, {})
        return response, self.ledger_rows(session)

    def test_budget_limit_and_unreadable_state_give_the_same_row_shape_and_allow(self):
        """A test must verify what the code does for its client, never how it does it."""
        budget_keys: set[str] = set()
        limit_keys: set[str] = set()
        unreadable_state_keys: set[str] = set()

        with self.subTest(kind="budget"):
            budget_keys = self.assert_not_checked_case(self.budget_case)
        with self.subTest(kind="limit"):
            limit_keys = self.assert_not_checked_case(self.limit_case)
        with self.subTest(kind="unreadable_state"):
            unreadable_state_keys = self.assert_not_checked_case(
                self.unreadable_state_case
            )

        self.assertEqual(budget_keys, limit_keys)
        self.assertEqual(budget_keys, unreadable_state_keys)

    def test_exception_inside_a_pre_tool_gate_still_denies(self):
        """Fast feedback. The test runs quickly."""
        with mock.patch.object(pre_write, "scan_all", side_effect=RuntimeError):
            response = self.run_event(
                "PreToolUse",
                "r1-pre-tool-crash",
                {
                    "tool_name": "Write",
                    "tool_input": {
                        "file_path": str(self.work / "plain.txt"),
                        "content": "plain data\n",
                    },
                },
            )

        self.assertEqual("deny", self.decision(response))

    def test_exception_inside_the_stop_gate_still_blocks(self):
        """Fast feedback. The test runs quickly."""
        with mock.patch.object(
            stop.stop_scan.ScanPaths, "from_cwd", side_effect=RuntimeError
        ):
            response = self.run_event("Stop", "r1-stop-crash", {})

        self.assertEqual("block", self.decision(response))

    def test_exception_inside_user_prompt_gate_preserves_block(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(
            prompt_submit.reporting, "record_decision", side_effect=RuntimeError
        ):
            response = self.run_prompt_event("r1-prompt-crash", {"prompt": "@file"})

        self.assertEqual("block", self.decision(response))

    def test_exception_inside_post_tool_gate_returns_fail_closed_feedback(self):
        """Fast feedback. The test runs quickly."""
        with mock.patch.object(record, "effective_config", side_effect=RuntimeError):
            response = self.run_event(
                "PostToolUse",
                "r1-post-tool-crash",
                {"tool_name": "Write", "tool_input": {}},
            )

        specific = response.get("hookSpecificOutput", {})
        self.assertEqual(
            ("PostToolUse", str, True, str, True),
            (
                specific.get("hookEventName"),
                type(specific.get("additionalContext")),
                bool(specific.get("additionalContext")),
                type(response.get("systemMessage")),
                bool(response.get("systemMessage")),
            ),
        )

    def test_exception_inside_post_tool_batch_gate_returns_fail_closed_feedback(self):
        """Fast feedback. The test runs quickly."""
        with mock.patch.object(batch, "payload_hook_config", side_effect=RuntimeError):
            response = self.run_event(
                "PostToolBatch", "r1-post-tool-batch-crash", {"tool_calls": []}
            )

        specific = response.get("hookSpecificOutput", {})
        self.assertEqual(
            ("PostToolBatch", str, True, str, True),
            (
                specific.get("hookEventName"),
                type(specific.get("additionalContext")),
                bool(specific.get("additionalContext")),
                type(response.get("systemMessage")),
                bool(response.get("systemMessage")),
            ),
        )

    def test_exception_inside_subagent_stop_gate_still_blocks(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(subagent_stop, "stop_outcome", side_effect=RuntimeError):
            response = self.run_event(
                "SubagentStop", "r1-subagent-stop-crash", {"agent_id": "agent"}
            )

        self.assertEqual("block", self.decision(response))

    def test_exception_inside_session_start_gate_preserves_context(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(
            session_start.adw_copies, "stale", side_effect=RuntimeError
        ):
            response = self.run_event(
                "SessionStart", "r1-session-start-crash", {"source": "startup"}
            )

        specific = response.get("hookSpecificOutput", {})
        self.assertEqual(
            ("SessionStart", str, True),
            (
                specific.get("hookEventName"),
                type(specific.get("additionalContext")),
                bool(specific.get("additionalContext")),
            ),
        )

    def test_exception_inside_post_tool_failure_gate_returns_empty_response(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(failure, "normalize_payload", side_effect=RuntimeError):
            response = self.run_event(
                "PostToolUseFailure",
                "r1-post-tool-failure-crash",
                {"tool_name": "Write", "error": "failed"},
            )

        self.assertEqual({}, response)

    def test_exception_inside_subagent_start_gate_preserves_context(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(
            subagent_start.agent_types, "remember", side_effect=RuntimeError
        ):
            response = self.run_event(
                "SubagentStart", "r1-subagent-start-crash", {"agent_id": "agent"}
            )

        specific = response.get("hookSpecificOutput", {})
        self.assertEqual(
            ("SubagentStart", str, True),
            (
                specific.get("hookEventName"),
                type(specific.get("additionalContext")),
                bool(specific.get("additionalContext")),
            ),
        )

    def test_exception_inside_session_end_gate_returns_empty_response(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(
            session_end, "effective_hook_config", side_effect=RuntimeError
        ):
            response = self.run_event("SessionEnd", "r1-session-end-crash", {})

        self.assertEqual({}, response)


if __name__ == "__main__":
    unittest.main()
