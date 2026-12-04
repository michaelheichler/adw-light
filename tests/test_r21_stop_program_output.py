from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import unittest
from collections import Counter
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

run_hook = import_module("adw_light").run_hook
blocker_state = import_module("lib.blocker_state")
stop_scan = import_module("lib.stop_scan")
effective_config = import_module("lib.config").effective_config
resolve_outcome = import_module("lib.config").resolve_outcome
FakeGitView = import_module("lib.git_port").FakeGitView
GitPortError = import_module("lib.git_errors").GitPortError
mostly_tool_output = import_module("lib.scan_input").mostly_tool_output
scan_all = import_module("lib.scanner").scan_all
session_state = import_module("lib.session_state")

D18 = (
    "running 1 breaks of P4.4, 1 at a time\n"
    "R1.14 red: tests_policy.findings records no not_checked row for unresolved commands\n"
    "C7 red\n"
    "VBW's own work: 0.0 of 0.0 min\n"
    "  steps of 1.3 s: copies 0.6, unbroken 0.0, break R1.14 0.5, waits 0.0, saving 0.2\n"
)
FLAGGED = "We utilize it.\n"
GREP_OUTPUT = (
    "src/first.py:12: matched token\n"
    "src/second.py:20: matched token\n"
    "src/third.py:30: matched token\n\n" + FLAGGED
)
TIMESTAMPED_OUTPUT = (
    "2026-11-27 10:01:01 INFO first step\n"
    "2026-11-27 10:01:02 INFO second step\n"
    "2026-11-27 10:01:03 INFO third step\n\n" + FLAGGED
)
HALF_OUTPUT = (
    "src/first.py:12: matched token\nsrc/second.py:20: matched token\n"
    + FLAGGED
    + "This remains ordinary prose.\n"
)
RULE_RE = re.compile(r"\(([a-z][a-z0-9_]*)\)$", re.MULTILINE)
PROSE_FAMILIES = frozenset({"prose", "english", "punctuation"})
BLOCK, WOULD_BLOCK, UTILIZE = "block", "would_block", "utilize"
CHANGED_SINCE_WRITE, NOT_CHECKED = "changed_since_write", "not_checked"
IGNORE_TEXT = "runtime/\n"
REDIRECT_WRITER, TOOL_WRITER = "agent-redirect", "agent-write"

# fmt: off
AUTHORED_CASES = (
    ("write", "Write", {"file_path": "{path}", "content": FLAGGED}),
    ("edit", "Edit", {"file_path": "{path}", "old_string": "Safe text.\n", "new_string": FLAGGED}),
    ("echo", "Bash", {"command": "echo 'We utilize it.' > {path}"}),
    ("printf", "Bash", {"command": "printf '%s\\n' 'We utilize it.' > {path}"}),
    ("heredoc", "Bash", {"command": "cat > {path} <<'EOF'\nWe utilize it.\nEOF"}),
    ("here-string", "Bash", {"command": "cat > {path} <<< 'We utilize it.'"}),
    ("inline-python", "Bash", {"command": "python3 -c 'print(\"We utilize it.\")' > {path}"}),
    ("inline-node", "Bash", {"command": "node -e 'console.log(\"We utilize it.\")' > {path}"}),
    ("literal-pipeline", "Bash", {"command": "printf '%s\\n' 'We utilize it.' | cat > {path}"}),
    (
        "apply-patch-redirect-text",
        "apply_patch",
        {
            "input": (
                "*** Begin Patch\n"
                "*** Add File: {path}\n"
                "+We utilize it.\n"
                "+vbw inspect > {path}\n"
                "*** End Patch"
            )
        },
    ),
)
PRE_ALLOWED = frozenset({"here-string", "inline-python", "inline-node", "literal-python"})
# fmt: on


def decision_in(response: dict) -> str | None:
    return response.get("decision") or response.get("hookSpecificOutput", {}).get(
        "permissionDecision"
    )


def rules_in(response: dict) -> frozenset[str]:
    fields = response.get("hookSpecificOutput", {})
    text = "\n".join(
        str(value)
        for value in (
            response.get("reason", ""),
            fields.get("additionalContext", ""),
            fields.get("permissionDecisionReason", ""),
        )
    )
    return frozenset(RULE_RE.findall(text))


def finding(family: str, rule: str, line: int) -> dict:
    identity = {"family": family, "rule": rule, "line": line}
    return {**identity, "detail": "", "snippet": "", "action": ""}


def bash_payload(command: str) -> dict:
    return {
        "tool_name": "Bash",
        "tool_use_id": "bash-" + hashlib.sha256(command.encode()).hexdigest()[:12],
        "tool_input": {"command": command},
        "tool_response": {"stdout": "", "stderr": ""},
    }


def write_payload(
    path: Path, content: str, tool_name: str = "Write", tool_input: dict | None = None
) -> dict:
    return {
        "tool_name": tool_name,
        "tool_use_id": tool_name.lower() + "-write",
        "tool_input": tool_input or {"file_path": str(path), "content": content},
        "tool_response": {"filePath": str(path)},
    }


def unreadable_ignore(self, root: Path, path: str, *, excludes_file: bool = False):
    raise GitPortError("ignore facts unavailable")


UnknownView = type("Unknown", (FakeGitView,), {"ignore_match": unreadable_ignore})
DELETE = object()
INVALID_HASHES = {
    "missing": DELETE,
    "malformed": "bad",
    "stale": hashlib.sha256(D18.encode()).hexdigest(),
    "wrong-type": 0,
    "unreadable": None,
}


def replace_digest(value: object, digest: str, replacement: object) -> object:
    if value == digest:
        return replacement
    if isinstance(value, dict):
        pairs = (
            (
                replace_digest(key, digest, replacement),
                replace_digest(item, digest, replacement),
            )
            for key, item in value.items()
        )
        return {
            key: item for key, item in pairs if key is not DELETE and item is not DELETE
        }
    if isinstance(value, list):
        items = (replace_digest(item, digest, replacement) for item in value)
        return [item for item in items if item is not DELETE]
    return value


class StopProgramOutputTests(unittest.TestCase):
    repo: Path
    home: Path
    state: Path
    view: object

    @classmethod
    def setUpClass(cls) -> None:
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        root = Path(workspace.name).resolve()
        cls.repo, cls.home, cls.state = root / "repo", root / "home", root / "state"
        cls.repo.mkdir()
        cls.home.mkdir()
        (cls.repo / ".git").mkdir()
        ignore_path = cls.repo / ".vbw" / ".gitignore"
        ignore_path.parent.mkdir()
        ignore_path.write_text(IGNORE_TEXT, encoding="utf-8")
        (cls.repo / ".vbw" / "runtime" / "scratch").mkdir(parents=True)
        cls.view = cls.make_view()

    @classmethod
    def make_view(cls, tracked: dict[str, str] | None = None, view_type=FakeGitView):
        committed = {".vbw/.gitignore": IGNORE_TEXT, **(tracked or {})}
        state = {
            "index": committed,
            "disk": committed,
            "revisions": {"base": committed},
            "refs": {"HEAD": "base"},
            "ignore": [{"source": ".vbw/.gitignore", "pattern": "runtime/"}],
        }
        return view_type({"roots": {str(cls.repo): state}})

    def session(self, suffix: str) -> str:
        return "s" + hashlib.sha256(f"{self.id()}:{suffix}".encode()).hexdigest()[:20]

    def path(self, suffix: str) -> Path:
        path = self.repo / ".vbw" / "runtime" / "scratch" / f"{suffix}.txt"
        path.unlink(missing_ok=True)
        return path

    def plain_path(self, suffix: str) -> Path:
        path = self.repo / f"{suffix}.txt"
        path.unlink(missing_ok=True)
        return path

    def respond(
        self,
        event: str,
        session: str,
        payload: dict,
        view: object | None = None,
        agent_id: str = "",
    ) -> dict:
        body = {
            "session_id": session,
            "hook_event_name": event,
            "cwd": str(self.repo),
            "agent_id": agent_id,
            **payload,
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(
                event, body, state_dir=self.state, git_view=view or self.view
            )

    def start(
        self, session: str, view: object | None = None, agent_id: str = ""
    ) -> None:
        self.respond(
            "SessionStart", session, {"source": "startup"}, view, agent_id=agent_id
        )

    def post_bash(
        self,
        session: str,
        path: Path,
        content: str,
        command: str,
        view: object | None = None,
    ) -> None:
        path.write_text(content, encoding="utf-8")
        self.respond("PostToolUse", session, bash_payload(command), view)

    def post_write(
        self,
        session: str,
        path: Path,
        content: str,
        tool_name: str = "Write",
        tool_input: dict | None = None,
    ) -> None:
        path.write_text(content, encoding="utf-8")
        payload = write_payload(path, content, tool_name, tool_input)
        self.respond("PostToolUse", session, payload)

    def post_as(self, session: str, agent_id: str, path: Path, payload: dict) -> None:
        path.write_text(FLAGGED, encoding="utf-8")
        self.respond("PostToolUse", session, payload, agent_id=agent_id)

    def stop(
        self, session: str, view: object | None = None, agent_id: str = ""
    ) -> dict:
        return self.respond(
            "SubagentStop" if agent_id else "Stop",
            session,
            {"last_assistant_message": "Done."},
            view,
            agent_id=agent_id,
        )

    def ledger_rows(self, session: str, event: str = "Stop") -> list[dict]:
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return [
            row
            for line in lines
            if line.strip()
            for row in [json.loads(line)]
            if row.get("session_id") == session and row.get("event") == event
        ]

    def stop_multiset(self, session: str, path: Path) -> Counter:
        return Counter(
            (
                row.get("session_id"),
                row.get("path"),
                row.get("rule"),
                row.get("line"),
                row.get("outcome"),
            )
            for row in self.ledger_rows(session)
            if row.get("path") == str(path)
        )

    def expected_prose(self, session: str, path: Path, content: str) -> Counter:
        cfg = effective_config({}, str(self.repo))
        prose = [
            row
            for row in scan_all(str(path), content, cfg)
            if row.get("family") in PROSE_FAMILIES
        ]
        self.assertTrue(
            [row for row in prose if str(resolve_outcome(row, cfg)) == BLOCK]
        )
        self.assertFalse(mostly_tool_output(content))
        return Counter(
            (session, str(path), row["rule"], row["line"], WOULD_BLOCK) for row in prose
        )

    def requeue(self, session: str, path: Path) -> None:
        blocker_state.touch_paths(
            blocker_state.BlockerScope(session, "", self.state / "state"), [str(path)]
        )

    def assert_redirect_report(
        self, suffix: str, command: str, content: str = FLAGGED
    ) -> None:
        session, path = self.session(suffix), self.path(suffix)
        self.start(session)
        rendered_command = command.format(path=path)
        self.post_bash(session, path, content, rendered_command)
        self.respond(
            "PostToolBatch",
            session,
            {"tool_calls": [bash_payload(rendered_command)]},
        )
        stopped = self.stop(session)
        rows = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(session)
            if row.get("path") == str(path)
        ]
        self.assertEqual((decision_in(stopped), rows), (None, [(UTILIZE, WOULD_BLOCK)]))

    def assert_authored_block(
        self, suffix: str, tool_name: str, tool_input: dict
    ) -> None:
        session, path = self.session(suffix), self.path(suffix)
        rendered = {
            key: value.format(path=path) if isinstance(value, str) else value
            for key, value in tool_input.items()
        }
        if tool_name == "Edit":
            path.write_text("Safe text.\n", encoding="utf-8")
        self.start(session)
        pre = self.respond(
            "PreToolUse", session, {"tool_name": tool_name, "tool_input": rendered}
        )
        self.post_write(session, path, FLAGGED, tool_name, rendered)
        stopped = self.stop(session)
        expected_pre = (None, False) if suffix in PRE_ALLOWED else ("deny", True)
        self.assertEqual(
            (
                decision_in(pre),
                UTILIZE in rules_in(pre),
                decision_in(stopped),
                UTILIZE in rules_in(stopped),
            ),
            (*expected_pre, BLOCK, True),
        )

    def damage_hash_record(
        self, session: str, content: str, fact: str
    ) -> tuple[dict, dict]:
        digest = hashlib.sha256(content.encode()).hexdigest()
        root = self.state / "state"
        before = session_state.read_state_strict(session, root)
        after = session_state.update_state_strict(
            session,
            lambda state: replace_digest(state, digest, INVALID_HASHES[fact]),
            root,
        )
        return before, after

    def invalid_redirect_hash_outcome(
        self, suffix: str, path: Path, fact: str
    ) -> tuple[str | None, bool, bool, bool]:
        session = self.session(suffix)
        self.start(session)
        self.post_bash(session, path, HALF_OUTPUT, f"vbw inspect > {path} 2>&1")
        before, after = self.damage_hash_record(session, HALF_OUTPUT, fact)
        changed = before != after
        stopped = self.stop(session)
        outcomes = frozenset(
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(session)
            if row.get("path") == str(path)
        )
        reported = (UTILIZE, WOULD_BLOCK) in outcomes
        return decision_in(stopped), UTILIZE in rules_in(stopped), reported, changed

    def assert_invalid_redirect_hash_is_ordinary(self, fact: str) -> None:
        self.assertFalse(mostly_tool_output(HALF_OUTPUT))
        ignored = self.invalid_redirect_hash_outcome(
            "ignored-" + fact, self.path("ignored-" + fact), fact
        )
        ordinary = self.invalid_redirect_hash_outcome(
            "plain-" + fact, self.plain_path("plain-" + fact), fact
        )
        self.assertEqual(
            (ignored, ordinary[2]), ((ordinary[0], ordinary[1], False, True), False)
        )

    def writer_outcomes(self) -> list[tuple[str | None, bool]]:
        shared = self.path("writer-shared")
        first, second = self.session("writers-first"), self.session("writers-second")
        redirect = bash_payload(f"vbw inspect > {shared}")
        write = write_payload(shared, FLAGGED)
        self.start(first)
        self.start(second)
        self.post_as(first, REDIRECT_WRITER, shared, redirect)
        self.post_as(first, TOOL_WRITER, shared, write)
        self.post_as(second, REDIRECT_WRITER, shared, write)
        self.post_as(second, TOOL_WRITER, shared, redirect)
        stops = (
            self.stop(first, agent_id=REDIRECT_WRITER),
            self.stop(first, agent_id=TOOL_WRITER),
            self.stop(second, agent_id=REDIRECT_WRITER),
            self.stop(second, agent_id=TOOL_WRITER),
        )
        return [
            (decision_in(stopped), UTILIZE in rules_in(stopped)) for stopped in stops
        ]

    def assert_content_report(self, suffix: str, content: str, provenance: str) -> None:
        session, path = self.session(suffix), self.path(suffix)
        self.start(session)
        if provenance == "other":
            path.write_text(content, encoding="utf-8")
            self.requeue(session, path)
        else:
            self.post_write(session, path, content)
            if provenance != "own":
                self.damage_hash_record(session, content, provenance)
        first = self.stop(session)
        first_rows = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(session)
            if row.get("path") == str(path)
        ]
        self.requeue(session, path)
        second = self.stop(session)
        second_rows = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(session)
            if row.get("path") == str(path)
        ]
        self.assertEqual(
            (decision_in(first), first_rows, decision_in(second), second_rows),
            (None, [(UTILIZE, WOULD_BLOCK)], None, [(UTILIZE, WOULD_BLOCK)]),
        )

    def test_redirect_reports_each_prose_finding_once(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        session, path = self.session("redirect-once"), self.path("p44_run")
        command = f"vbw mutate P4.4 --run > {path} 2>&1"
        self.start(session)
        expected_first = self.expected_prose(session, path, D18)
        self.post_bash(session, path, D18, command)
        first = self.stop(session)
        first_rows = self.stop_multiset(session, path)
        self.requeue(session, path)
        second = self.stop(session)
        second_rows = self.stop_multiset(session, path)
        changed = D18 + FLAGGED
        expected_changed = self.expected_prose(session, path, changed)
        self.post_bash(session, path, changed, command)
        third = self.stop(session)
        third_rows = self.stop_multiset(session, path)
        actual = [decision_in(first), first_rows, decision_in(second), second_rows]
        actual.extend((decision_in(third), third_rows))
        expected = [None, expected_first, None, expected_first]
        expected.extend((None, expected_first + expected_changed))
        self.assertEqual(actual, expected)

    def test_redirect_deduplication_remembers_every_reported_version(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        session, path = self.session("redirect-a-b-a"), self.path("redirect-a-b-a")
        command = f"vbw inspect > {path}"
        first, second = FLAGGED, "We utilize the cache.\n"
        self.start(session)
        self.post_bash(session, path, first, command)
        self.stop(session)
        self.post_bash(session, path, second, command)
        self.stop(session)
        self.post_bash(session, path, first, command)

        stopped = self.stop(session)
        counts = Counter(
            row.get("rule")
            for row in self.ledger_rows(session)
            if row.get("path") == str(path) and row.get("outcome") == WOULD_BLOCK
        )

        self.assertEqual((decision_in(stopped), counts[UTILIZE]), (None, 2))

    def test_redirect_deduplication_remembers_versions_beyond_the_recent_cache(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        session = self.session("redirect-many-a")
        path = self.path("redirect-many-a")
        command = f"vbw inspect > {path}"
        first = FLAGGED
        self.start(session)
        self.post_bash(session, path, first, command)
        self.stop(session)
        for index in range(65):
            content = f"We utilize cache version {index}.\n"
            self.post_bash(session, path, content, command)
            self.stop(session)
        self.post_bash(session, path, first, command)

        stopped = self.stop(session)
        counts = Counter(
            row.get("rule")
            for row in self.ledger_rows(session)
            if row.get("path") == str(path) and row.get("outcome") == WOULD_BLOCK
        )

        self.assertEqual((decision_in(stopped), counts[UTILIZE]), (None, 66))

    def test_content_evidence_reports_once_without_redirect_evidence(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(
            (
                mostly_tool_output(GREP_OUTPUT),
                mostly_tool_output(TIMESTAMPED_OUTPUT),
                mostly_tool_output(HALF_OUTPUT),
            ),
            (True, True, False),
        )
        cases = (
            ("own", GREP_OUTPUT, "own"),
            ("other", TIMESTAMPED_OUTPUT, "other"),
            ("missing", GREP_OUTPUT, "missing"),
            ("malformed", TIMESTAMPED_OUTPUT, "malformed"),
            ("unreadable", GREP_OUTPUT, "unreadable"),
        )
        for suffix, content, provenance in cases:
            with self.subTest(suffix):
                self.assert_content_report(suffix, content, provenance)

    def test_redirect_evidence_depends_on_recorded_bytes_and_writer(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for suffix, command in (
            ("external", "vbw inspect > {path} 2>&1"),
            ("script", "python3 own_script.py > {path} 2>&1"),
        ):
            with self.subTest(suffix):
                self.assert_redirect_report(suffix, command)
        for suffix, command in (
            (
                "literal-python",
                "python3 -c 'print(\"We utilize it.\")' > {path}",
            ),
            (
                "literal-printf",
                "printf '%s\\n' 'We utilize it.' > {path}",
            ),
        ):
            with self.subTest(suffix):
                self.assert_authored_block(suffix, "Bash", {"command": command})
        with self.subTest("changed"):
            session, path = self.session("changed"), self.path("changed")
            self.start(session)
            self.post_bash(session, path, FLAGGED, f"vbw inspect > {path} 2>&1")
            path.write_text(FLAGGED + "Changed bytes.\n", encoding="utf-8")
            stopped = self.stop(session)
            changed_rows = [
                (row.get("rule"), row.get("outcome"))
                for row in self.ledger_rows(session)
                if row.get("path") == str(path)
            ]
            self.assertEqual(
                (decision_in(stopped), changed_rows),
                (None, [(CHANGED_SINCE_WRITE, NOT_CHECKED)]),
            )
        with self.subTest("writers"):
            self.assertEqual(
                self.writer_outcomes(),
                [(None, False), (BLOCK, True), (BLOCK, True), (None, False)],
            )

    def test_agent_prose_keeps_its_pretool_and_stop_verdicts(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for suffix, tool_name, tool_input in AUTHORED_CASES:
            with self.subTest(suffix):
                self.assert_authored_block(suffix, tool_name, tool_input)
        self.assert_redirect_report("pure-same-bytes", "vbw inspect > {path} 2>&1")

    def test_identical_write_clears_redirect_status(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        session, path = self.session("redirect-identical-write"), self.path(
            "redirect-identical-write"
        )
        self.start(session)
        self.post_bash(session, path, FLAGGED, f"vbw inspect > {path}")
        self.post_write(session, path, FLAGGED)

        stopped = self.stop(session)

        self.assertEqual(
            (decision_in(stopped), UTILIZE in rules_in(stopped)), (BLOCK, True)
        )

    def test_edit_and_append_do_not_inherit_redirect_status(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        with self.subTest("edit"):
            session, path = self.session("redirect-edit"), self.path("redirect-edit")
            self.start(session)
            self.post_bash(session, path, FLAGGED, f"vbw inspect > {path}")
            initial = self.stop(session)
            edited = "Safe prefix.\n" + FLAGGED
            edit = {"file_path": str(path), "old_string": FLAGGED, "new_string": edited}
            self.post_write(session, path, edited, "Edit", edit)
            stopped = self.stop(session)
            self.assertEqual(
                (
                    decision_in(initial),
                    decision_in(stopped),
                    UTILIZE in rules_in(stopped),
                ),
                (None, BLOCK, True),
            )
        with self.subTest("append"):
            session, path = self.session("agent-append"), self.path("agent-append")
            self.start(session)
            self.post_write(session, path, FLAGGED)
            self.post_bash(
                session, path, FLAGGED + "Program output.\n", f"vbw inspect >> {path}"
            )
            stopped = self.stop(session)
            self.assertEqual(
                (decision_in(stopped), UTILIZE in rules_in(stopped)), (BLOCK, True)
            )

    def test_ignore_and_hash_facts_are_not_guessed(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        with self.subTest("ignored"):
            self.assert_redirect_report("ignored", "vbw inspect > {path} 2>&1")
        with self.subTest("tracked"):
            tracked_path = self.path("tracked")
            relative = tracked_path.relative_to(self.repo).as_posix()
            tracked_view = self.make_view({relative: "Safe text.\n"})
            tracked_session = self.session("tracked")
            self.start(tracked_session, tracked_view)
            self.post_bash(
                tracked_session,
                tracked_path,
                GREP_OUTPUT,
                f"vbw inspect > {tracked_path}",
                tracked_view,
            )
            tracked_stop = self.stop(tracked_session, tracked_view)
            self.assertEqual(
                (decision_in(tracked_stop), UTILIZE in rules_in(tracked_stop)),
                (BLOCK, True),
            )
        with self.subTest("unknown-ignore"):
            session, path = self.session("unknown"), self.path("unknown")
            self.start(session)
            self.post_bash(session, path, GREP_OUTPUT, f"vbw inspect > {path}")
            stopped = self.stop(session, self.make_view(view_type=UnknownView))
            rows = self.ledger_rows(session)
            self.assertEqual(
                (
                    decision_in(stopped),
                    [row.get("outcome") for row in rows].count(NOT_CHECKED),
                    (UTILIZE, WOULD_BLOCK)
                    in {(row.get("rule"), row.get("outcome")) for row in rows},
                ),
                (None, 1, False),
            )
        for fact in ("missing", "malformed", "stale", "wrong-type"):
            with self.subTest("invalid-hash-" + fact):
                self.assert_invalid_redirect_hash_is_ordinary(fact)

    def test_reported_prose_does_not_release_other_blockers(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        session, path = self.session("mixed"), self.path("mixed")
        self.start(session)
        self.post_bash(session, path, FLAGGED, f"vbw inspect > {path}")
        mixed = [
            finding("english", UTILIZE, 1),
            finding("comment", "narration_comment", 2),
            finding("code", "function_too_long", 3),
            finding("english", "unscannable_file", 4),
        ]
        with mock.patch.object(stop_scan, "scan_all", return_value=mixed):
            stopped = self.stop(session)
        prose_rows = [
            (row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows(session)
            if row.get("path") == str(path) and row.get("rule") == UTILIZE
        ]
        blocked = frozenset({"narration_comment", "function_too_long", "unscannable_file"})
        self.assertEqual(
            (decision_in(stopped), blocked.issubset(rules_in(stopped)), prose_rows),
            (BLOCK, True, [(UTILIZE, WOULD_BLOCK)]),
        )
