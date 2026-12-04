import json
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from commit_view_home import (
    DENY,
    SCANNED,
    CommitViewHome,
    FakeGitView,
    committed,
    deep_chain,
    run_hook,
    script,
)
from lib.commit_inputs import PIPED_SHELL

BASE = "base"
STAGED = "staged"
UNREAD = "unread"
STALE = "stale"
UNSETTLED = "unsettled"
LARGE = "large"
DEEP = "deep"
NOTES = "notes.md"
CLEAN = "Short note.\n"
FLAGGED = "We utilize this tool for the build.\n"
READABLE_COMMIT = 'git commit -m "We utilize this."'
SAFE_COMMIT = 'git commit -m "Add notes."'
OBSERVED = "would_block"
UNREAD_RULE = "commit_unread"
FAN_OUT_LEVELS = 18
FAN_OUT = (
    "".join(
        f"f{level}() {{ echo | xargs bash -c f{level + 1} bash -c f{level + 1}; }}\n"
        for level in range(FAN_OUT_LEVELS)
    )
    + f"f{FAN_OUT_LEVELS}() {{ {SAFE_COMMIT}; }}\n"
    + "export -f "
    + " ".join(f"f{level}" for level in range(FAN_OUT_LEVELS + 1))
    + "\nf0\n"
)
UNSETTLED_SCRIPT = 'bash ./h1.sh "$0"\n'
UNSETTLED_HELPERS = {
    "h1.sh": script('bash ./h2.sh "$1"\n'),
    "h2.sh": script('bash ./h3.sh "$1"\n'),
    "h3.sh": script('bash "$1"\n'),
}


class UnreadableCommitHome(CommitViewHome):
    root: ClassVar[Path]
    state: ClassVar[Path]
    git: ClassVar[FakeGitView]
    project_files: ClassVar[dict[str, dict[str, str]]] = {
        BASE: {NOTES: CLEAN},
        STAGED: {NOTES: FLAGGED},
        UNREAD: {"opaque.sh": script(SAFE_COMMIT + "\n")},
        STALE: {"s.sh": script(SAFE_COMMIT + "\n")},
        UNSETTLED: {"s.sh": script(UNSETTLED_SCRIPT), **UNSETTLED_HELPERS},
        LARGE: {"s.sh": script(FAN_OUT)},
        DEEP: deep_chain(),
    }
    locked_paths: ClassVar[tuple[tuple[str, str], ...]] = ((UNREAD, "opaque.sh"),)

    @classmethod
    def setUpClass(cls):
        cls.projects = cls.project_files
        type.__setattr__(cls, "locked", cls.locked_paths)
        super().setUpClass()
        roots = {
            str(cls.root / name): committed(files)
            for name, files in {"empty": {}, **cls.projects}.items()
        }
        staged = committed({NOTES: CLEAN})
        staged["index"] = {NOTES: FLAGGED}
        staged["disk"] = {NOTES: FLAGGED}
        roots[str(cls.root / STAGED)] = staged
        cls.git = FakeGitView({"roots": roots})

    def rows(self, session):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines()
        rows = (json.loads(line) for line in lines if line.strip())
        return [
            row for row in rows if row.get("session_id") == session and row.get("rule")
        ]

    def decision(self, response):
        output = response.get("hookSpecificOutput", {})
        return response.get("decision"), output.get("permissionDecision")

    def assert_twin(self, project, unreadable):
        self.assertEqual(SCANNED, self.message_finding(BASE, READABLE_COMMIT))
        response, session = self.respond(project, unreadable)
        observed = [(row.get("rule"), row.get("outcome")) for row in self.rows(session)]
        expected = (None, None), [(UNREAD_RULE, OBSERVED)]

        self.assertEqual(expected, (self.decision(response), observed))


class UnreadableCommitPolicy(UnreadableCommitHome):
    def test_readable_commit_with_a_blocking_staged_finding_is_denied(self):
        """The test fails when a real bug enters the code it exercises."""
        response, session = self.respond(STAGED, SAFE_COMMIT)
        findings = frozenset(
            (row.get("path"), row.get("rule")) for row in self.blocked_rows(session)
        )

        expected = DENY, frozenset({(NOTES, "utilize")})

        self.assertEqual(expected, (self.decision(response)[1], findings))

    def test_each_unreadable_command_runs_while_its_readable_twin_is_scanned(self):
        """Use a parameterized test for several inputs."""
        cases = {
            "piped_shell": (BASE, "printf '%s\\n' 'git commit -m x' | bash"),
            "named_script": (BASE, 'bash "$D/commit.sh" commit'),
            "stale_script": (STALE, "touch ./s.sh && bash ./s.sh"),
            "missing_script": (BASE, "touch marker && bash ./missing.sh"),
            "unread_script": (UNREAD, "bash ./opaque.sh"),
            "oversized_process_input": (LARGE, "bash ./s.sh"),
            "unsettled_command": (UNSETTLED, "bash ./s.sh"),
            "too_deep": (DEEP, "bash ./deep1.sh"),
            "ambiguous_function": (BASE, "f() { cd .; }; f() { cd ..; }; f"),
            "relocated_commit": (BASE, "GIT_INDEX_FILE=$IDX " + SAFE_COMMIT),
            "index_write_in_same_call": (
                BASE,
                "touch notes.md && GIT_INDEX_FILE=.git/index " + SAFE_COMMIT,
            ),
            "worktree_write_in_same_call": (
                BASE,
                "touch notes.md && git commit -a -m 'Add notes.'",
            ),
            "worktree_commit_options": (
                BASE,
                "git commit --frobnicate -m 'Add notes.'",
            ),
            "worktree_commit_flags": (BASE, "git commit -z -m 'Add notes.'"),
            "worktree_commit_paths": (BASE, "git commit -a -m 'Add notes.' notes.md"),
        }

        for reason, (project, unreadable) in cases.items():
            with self.subTest(reason=reason):
                self.assert_twin(project, unreadable)

    def test_unread_commit_writes_exactly_one_observe_row_naming_the_reason(self):
        """Feed input, check the return value."""
        command = "printf '%s\\n' 'git commit -m x' | bash"
        response, session = self.respond(BASE, command)
        rows = self.rows(session)
        row: dict[str, object] = next(iter(rows), {})

        self.assertEqual(
            ((None, None), 1, UNREAD_RULE, OBSERVED, PIPED_SHELL, command),
            (
                self.decision(response),
                len(rows),
                row.get("rule"),
                row.get("outcome"),
                row.get("detail"),
                row.get("snippet"),
            ),
        )

    def test_unread_commit_with_tool_use_id_writes_one_not_checked_row(self):
        """Use state based if it changes state that a client can see."""
        session = self.id()
        payload = {
            "cwd": str(self.project(BASE)),
            "session_id": session,
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_use_id": "toolu_commit",
            "tool_input": {"command": "git commit"},
        }
        response = run_hook(
            "PreToolUse", payload, state_dir=self.state, git_view=self.git
        )
        rows = self.rows(session)
        row: dict[str, object] = next(iter(rows), {})

        self.assertEqual(
            ((None, None), 1, "not_checked", UNREAD_RULE, OBSERVED),
            (
                self.decision(response),
                len(rows),
                row.get("event"),
                row.get("rule"),
                row.get("outcome"),
            ),
        )

    def test_unread_commit_row_carries_session_path_and_reason(self):
        """Use state based if it changes state that a client can see."""
        command = "printf '%s\\n' 'git commit -m x' | bash"
        _, session = self.respond(BASE, command)
        rows = self.rows(session)
        row: dict[str, object] = next(iter(rows), {})

        self.assertEqual(
            (session, str(self.root / BASE), PIPED_SHELL),
            (row.get("session_id"), row.get("path"), row.get("reason")),
        )

    def test_unexpected_exception_inside_the_commit_gate_still_denies(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch("pre_commit._checked_run", side_effect=RuntimeError):
            response, _ = self.respond(BASE, SAFE_COMMIT)

        self.assertEqual(DENY, self.decision(response)[1])


if __name__ == "__main__":
    unittest.main()
