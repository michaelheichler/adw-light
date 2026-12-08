import hashlib
import json
import os
import re
import shlex
import sys
import unittest
import zipfile
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

blocker_state = import_module("lib.blocker_state")
scan_input = import_module("lib.scan_input")
FakeGitView = import_module("lib.git_port").FakeGitView
run_hook = import_module("adw_light").run_hook

RULE_RE = re.compile(r"\(([a-z][a-z0-9_]*)\)$", re.MULTILINE)
PRINCIPLE = (
    "A test must verify what the code does for its client, never how it does it."
)
CACHE_CONTENT = "cache payload\n"
SHORT_BODY = "value = 1\n"
LONG_BODY = SHORT_BODY * 1000
BEFORE_LONG_BODY = SHORT_BODY * 999
GENERATED_BASH_NAME = "generated-bash.py"
LINGUIST_GENERATED = {"linguist-generated": "set"}


def rules_in(response):
    fields = response.get("hookSpecificOutput", {})
    text = "\n".join(
        (
            str(response.get("reason", "")),
            str(fields.get("additionalContext", "")),
            str(fields.get("permissionDecisionReason", "")),
        )
    )
    return frozenset(RULE_RE.findall(text))


def decision_in(response):
    return response.get("decision") or response.get("hookSpecificOutput", {}).get(
        "permissionDecision"
    )


class GitFactScanTests(unittest.TestCase):
    root: Path
    repo: Path
    home: Path
    state: Path
    ignored_tool_path: Path
    cache_paths: tuple[Path, ...]
    attribute_paths: dict[str, dict[str, str]]
    generated_path: Path
    header_path: Path
    unowned_path: Path
    owned_path: Path
    office_path: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.repo = cls.root / "repo"
        cls.home = cls.root / "home"
        cls.state = cls.root / "state"
        cls.repo.mkdir()
        cls.home.mkdir()
        cls.write_cache_files()
        cls.write_attribute_and_ownership_files()
        cls.write_generated_files()
        cls.write_office_archive()

    @classmethod
    def write_cache_files(cls):
        cls.ignored_tool_path = cls.repo / "ignored-tool.v8"
        cls.ignored_tool_path.write_text(CACHE_CONTENT, encoding="utf-8")
        cls.cache_paths = tuple(
            cls.repo / f"cache-{index:03d}.v8" for index in range(125)
        )
        for path in cls.cache_paths:
            path.write_text(CACHE_CONTENT, encoding="utf-8")

    @classmethod
    def write_attribute_and_ownership_files(cls):
        cls.attribute_paths = {
            "binary.cache": {"binary": "set"},
            "no-diff.cache": {"diff": "unset"},
            "no-text.cache": {"text": "unset"},
        }
        for relative in cls.attribute_paths:
            (cls.repo / relative).write_text(CACHE_CONTENT, encoding="utf-8")
        cls.unowned_path = cls.repo / "unowned.cache"
        cls.owned_path = cls.repo / "owned.cache"
        cls.unowned_path.write_text(CACHE_CONTENT, encoding="utf-8")
        cls.owned_path.write_text(CACHE_CONTENT, encoding="utf-8")

    @classmethod
    def write_generated_files(cls):
        cls.generated_path = cls.repo / "generated.py"
        cls.generated_path.write_text(LONG_BODY, encoding="utf-8")
        (cls.repo / GENERATED_BASH_NAME).write_text(SHORT_BODY, encoding="utf-8")
        cls.header_path = cls.repo / "header.py"
        cls.header_path.write_text("# DO NOT EDIT\n" + LONG_BODY, encoding="utf-8")

    @classmethod
    def write_office_archive(cls):
        cls.office_path = cls.repo / "marked.docx"
        document = (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
            'We utilize this tool for the build.'
            '</w:t></w:r></w:p></w:body></w:document>'
        )
        with zipfile.ZipFile(cls.office_path, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("word/document.xml", document)

    def session(self, suffix):
        value = f"{self.id()}:{suffix}"
        return "s" + hashlib.sha256(value.encode()).hexdigest()[:20]

    def call(self, event, view, session, payload, *, scan_limit=None):
        body = {
            "session_id": session,
            "hook_event_name": event,
            "cwd": str(self.repo),
            **payload,
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        if scan_limit is not None:
            environment["ADW_MAX_SCAN_BYTES"] = str(scan_limit)
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(event, body, state_dir=self.state, git_view=view)

    def ledger_rows(self, session):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        return [row for line in lines if (row := json.loads(line)).get("session_id") == session]

    def view(self, *, index=None, disk=None, ignore=None, attributes=None, head=None):
        state = {"index": index or {}, "disk": disk or {}}
        if ignore is not None:
            state["ignore"] = ignore
        if attributes is not None:
            state["attributes"] = attributes
        if head is not None:
            state["revisions"] = {"base": head}
            state["refs"] = {"HEAD": "base"}
        return FakeGitView({"roots": {str(self.repo): state}})

    def linguist_generated_view(self):
        relative = self.generated_path.relative_to(self.repo).as_posix()
        before = {relative: BEFORE_LONG_BODY, GENERATED_BASH_NAME: SHORT_BODY}
        return self.view(
            index=before,
            disk={relative: LONG_BODY, GENERATED_BASH_NAME: SHORT_BODY},
            attributes={
                relative: LINGUIST_GENERATED,
                GENERATED_BASH_NAME: LINGUIST_GENERATED,
            },
            head=before,
        )

    def pre_write(self, view, session, path, content):
        return self.call(
            "PreToolUse",
            view,
            session,
            {
                "tool_name": "Write",
                "tool_input": {"file_path": str(path), "content": content},
            },
        )

    def pre_bash(self, view, session, command):
        return self.call(
            "PreToolUse",
            view,
            session,
            {"tool_name": "Bash", "tool_input": {"command": command}},
        )

    def post_bash(self, view, session, paths, *, scan_limit=None):
        command = "; ".join(f"printf x > {shlex.quote(str(path))}" for path in paths)
        return self.call(
            "PostToolUse",
            view,
            session,
            {
                "tool_name": "Bash",
                "tool_use_id": "bash-write",
                "tool_input": {"command": command},
                "tool_response": {},
            },
            scan_limit=scan_limit,
        )

    def post_write(self, view, session, path, content):
        return self.call(
            "PostToolUse",
            view,
            session,
            {
                "tool_name": "Write",
                "tool_use_id": "write-file",
                "tool_input": {"file_path": str(path), "content": content},
                "tool_response": {},
            },
        )

    def stop(self, view, session, *, scan_limit=None):
        return self.call(
            "Stop",
            view,
            session,
            {"last_assistant_message": "Done."},
            scan_limit=scan_limit,
        )

    def codex_stop(self, view, session):
        payload = {
            "session_id": session,
            "hook_event_name": "Stop",
            "cwd": str(self.repo),
            "last_assistant_message": "Done.",
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(
                "Stop", payload, host="codex", state_dir=self.state, git_view=view
            )

    def test_ignored_path_gets_no_unscannable_file_at_the_tool_call(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative = self.ignored_tool_path.relative_to(self.repo).as_posix()
        view = self.view(
            disk={relative: CACHE_CONTENT},
            ignore=[{"source": ".gitignore", "pattern": "*.v8"}],
        )

        response = self.post_bash(
            view, self.session("ignored-tool"), (self.ignored_tool_path,), scan_limit=8
        )

        self.assertNotIn("unscannable_file", rules_in(response))

    def test_125_ignored_v8_cache_files_do_not_block_stop(self):
        """A test must verify what the code does for its client, never how it does it."""
        disk = {
            path.relative_to(self.repo).as_posix(): CACHE_CONTENT
            for path in self.cache_paths
        }
        view = self.view(
            disk=disk, ignore=[{"source": ".gitignore", "pattern": "*.v8"}]
        )
        session = self.session("ignored-stop")
        tool_response = self.post_bash(view, session, self.cache_paths, scan_limit=8)

        stop_response = self.stop(view, session, scan_limit=8)

        self.assertEqual(
            (None, frozenset()),
            (
                decision_in(stop_response),
                rules_in(tool_response) | rules_in(stop_response),
            ),
        )

    def test_binary_diff_and_text_attributes_skip_the_scan(self):
        """A test must verify what the code does for its client, never how it does it."""
        disk = dict.fromkeys(self.attribute_paths, CACHE_CONTENT)
        view = self.view(disk=disk, attributes=self.attribute_paths)
        paths = tuple(self.repo / relative for relative in self.attribute_paths)
        session = self.session("attributes")
        tool_response = self.post_bash(view, session, paths, scan_limit=8)

        stop_response = self.stop(view, session, scan_limit=8)

        self.assertEqual(
            (None, frozenset()),
            (
                decision_in(stop_response),
                rules_in(tool_response) | rules_in(stop_response),
            ),
        )

    def test_bom_text_is_scanned_before_a_binary_attribute_is_applied(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.repo / "marked.md"
        relative = path.relative_to(self.repo).as_posix()
        content = "﻿We utilize this tool for the build.\n"
        view = self.view(attributes={relative: {"binary": "set"}})

        response = self.pre_write(view, self.session("bom-attribute"), path, content)

        self.assertIn("utilize", rules_in(response))

    def test_bash_bom_text_keeps_its_finding_with_a_binary_attribute(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.repo / "bash-marked.md"
        relative = path.relative_to(self.repo).as_posix()
        content = "﻿We utilize this tool for the build.\n"
        command = f"cat > {shlex.quote(relative)} <<'EOF'\n{content}EOF"
        view = self.view(attributes={relative: {"binary": "set"}})

        response = self.pre_bash(view, self.session("bash-bom-attribute"), command)

        self.assertIn("utilize", rules_in(response))

    def test_binary_attribute_skips_path_findings_for_write(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        path = self.repo / "marked.py"
        relative = path.relative_to(self.repo).as_posix()
        machine_path = str(Path("/", "Users", "maren", "data"))
        view = self.view(attributes={relative: {"binary": "set"}})

        response = self.pre_write(
            view, self.session("binary-write"), path, f'DATA = "{machine_path}"\n'
        )

        self.assertNotIn("hard_coded_path", rules_in(response))

    def test_binary_attribute_skips_path_findings_for_bash_write(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        path = self.repo / "marked.py"
        relative = path.relative_to(self.repo).as_posix()
        machine_path = str(Path("/", "Users", "maren", "data"))
        content = f'DATA = "{machine_path}"\n'
        command = f"cat > {shlex.quote(relative)} <<'EOF'\n{content}EOF"
        view = self.view(attributes={relative: {"binary": "set"}})

        response = self.pre_bash(view, self.session("binary-bash"), command)

        self.assertNotIn("hard_coded_path", rules_in(response))

    def test_binary_attribute_skips_office_archive_findings_at_record(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative = self.office_path.relative_to(self.repo).as_posix()
        view = self.view(attributes={relative: {"binary": "set"}})
        session = self.session("binary-office-record")

        response = self.post_write(view, session, self.office_path, "")
        finding_rules = [
            row.get("rule") for row in self.ledger_rows(session) if row.get("rule")
        ]

        self.assertEqual((decision_in(response), finding_rules), (None, []))

    def test_linguist_generated_makes_length_findings_inherited(self):
        """A test must verify what the code does for its client, never how it does it."""
        view = self.linguist_generated_view()
        session = self.session("linguist-generated")
        command = f"cat > {shlex.quote(GENERATED_BASH_NAME)} <<'EOF'\n{LONG_BODY}EOF"
        pre_response = self.pre_bash(view, session, command)
        self.assertEqual(
            (None, frozenset({"file_too_long"})),
            (decision_in(pre_response), rules_in(pre_response)),
        )
        tool_response = self.post_write(view, session, self.generated_path, LONG_BODY)

        stop_response = self.stop(view, session)

        self.assertEqual(
            (frozenset({"file_too_long"}), None),
            (rules_in(tool_response), decision_in(stop_response)),
        )

    def test_generated_header_phrase_alone_gives_only_a_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative = self.header_path.relative_to(self.repo).as_posix()
        before_text = "# DO NOT EDIT\n" + BEFORE_LONG_BODY
        after_text = "# DO NOT EDIT\n" + LONG_BODY
        before = {relative: before_text}
        view = self.view(index=before, disk={relative: after_text}, head=before)
        session = self.session("header-marker")
        self.post_write(view, session, self.header_path, after_text)

        stop_response = self.stop(view, session)

        self.assertEqual(
            (None, frozenset({"file_too_long"})),
            (decision_in(stop_response), rules_in(stop_response)),
        )

    def test_header_phrase_without_git_attribute_keeps_length_finding_owned(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative = self.header_path.relative_to(self.repo).as_posix()
        before_text = "# DO NOT EDIT\n" + BEFORE_LONG_BODY
        after_text = "# DO NOT EDIT\n" + LONG_BODY
        before = {relative: before_text}
        view = self.view(index=before, disk={relative: after_text}, head=before)
        session = self.session("header-marker-owned")
        self.post_write(view, session, self.header_path, after_text)
        pending, _paths, _revision = blocker_state.details(
            session, "", self.state / "state"
        )

        stop_response = self.stop(view, session)

        note = stop_response.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertEqual(
            ({str(self.header_path)}, None, 1),
            (set(pending), decision_in(stop_response), note.count("(file_too_long)")),
        )

    def test_codex_records_one_generated_header_note_without_a_response(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative = self.header_path.relative_to(self.repo).as_posix()
        before_text = "# DO NOT EDIT\n" + BEFORE_LONG_BODY
        after_text = "# DO NOT EDIT\n" + LONG_BODY
        before = {relative: before_text}
        view = self.view(index=before, disk={relative: after_text}, head=before)
        session = self.session("codex-header-marker")
        self.post_write(view, session, self.header_path, after_text)

        response = self.codex_stop(view, session)
        rows = [
            row
            for row in self.ledger_rows(session)
            if row.get("rule") == "generated_header_note"
        ]

        self.assertEqual(
            ({}, [("Stop", "observe")]),
            (
                response,
                [(row.get("event"), row.get("outcome")) for row in rows],
            ),
        )

    def test_unowned_unscannable_row_is_not_reportable(self):
        """A test must verify what the code does for its client, never how it does it."""
        row = {"rule": "unscannable_file"}

        result = scan_input.reportable_rows(
            [row], self.unowned_path, agent_wrote=False
        )

        self.assertEqual([], result)

    def test_unscannable_file_blocks_only_for_a_file_this_agent_wrote(self):
        """A test must verify what the code does for its client, never how it does it."""
        disk = {
            self.unowned_path.relative_to(self.repo).as_posix(): CACHE_CONTENT,
            self.owned_path.relative_to(self.repo).as_posix(): CACHE_CONTENT,
        }
        view = self.view(disk=disk)
        unowned_session = self.session("unowned")
        blocker_state.touch_paths(
            blocker_state.BlockerScope(unowned_session, "", self.state / "state"),
            [str(self.unowned_path)],
        )
        unowned_response = self.stop(view, unowned_session, scan_limit=8)
        owned_session = self.session("owned")
        self.post_bash(view, owned_session, (self.owned_path,), scan_limit=8)

        owned_response = self.stop(view, owned_session, scan_limit=8)

        self.assertEqual(
            (None, "block", frozenset({"unscannable_file"})),
            (
                decision_in(unowned_response),
                decision_in(owned_response),
                rules_in(owned_response),
            ),
        )


if __name__ == "__main__":
    unittest.main()
