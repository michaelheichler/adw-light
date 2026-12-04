from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

run_hook = importlib.import_module("adw_light").run_hook
is_binary_content = importlib.import_module("lib.binary_content").is_binary_content
git_port = importlib.import_module("lib.git_port")
CliGitView = git_port.CliGitView
FakeGitView = git_port.FakeGitView


ROOT = Path("/repo")
FACT_NAMES = ("binary", "diff", "text")
PATHS = ("one.txt", "two.py", "three.md")
CLEAN_COMMAND = "; ".join(f"printf clean > {path}" for path in PATHS)
HEADER_BODY = "# DO NOT EDIT\n" + "value = 1\n" * 1000
BEFORE_HEADER_BODY = "# DO NOT EDIT\n" + "value = 1\n" * 999


class RecordingGitView:
    def __init__(self, data):
        self.view = FakeGitView(data)
        self.ignore_queries = []
        self.attribute_queries = []

    def __getattr__(self, name):
        return getattr(self.view, name)

    def ignored_paths(self, root, paths):
        self.ignore_queries.append((root, tuple(paths)))
        return self.view.ignored_paths(root, paths)

    def attributes(self, root, paths, names):
        self.attribute_queries.append((root, tuple(paths), frozenset(names)))
        return {path: {} for path in paths}


class CliIgnoreGitView(RecordingGitView):
    def ignored_paths(self, root, paths):
        self.ignore_queries.append((root, tuple(paths)))
        return CliGitView().ignored_paths(root, paths)


class FailingFactGitView(RecordingGitView):
    def __init__(self, data, failing_query):
        super().__init__(data)
        self.failing_query = failing_query

    def ignored_paths(self, root, paths):
        if self.failing_query == "ignore":
            error_type = importlib.import_module("lib.git_errors").GitPortError
            raise error_type("check-ignore failed")
        return super().ignored_paths(root, paths)

    def attributes(self, root, paths, names):
        if self.failing_query == "attributes":
            error_type = importlib.import_module("lib.git_errors").GitPortError
            raise error_type("check-attr failed")
        return super().attributes(root, paths, names)


class BinaryBytesTests(unittest.TestCase):
    def test_nul_in_the_first_8000_bytes_is_binary_whatever_the_suffix_or_shebang(self):
        """Feed input, check the return value."""
        contents = (
            ("notes.txt", b"plain\0text"),
            ("module.py", b"value = 1\0\n"),
            ("script.py", b"#!python\nprint('ok')\0\n"),
        )

        found = [is_binary_content(path, content) for path, content in contents]

        self.assertEqual([True, True, True], found)

    def test_nul_at_7999_is_binary_and_at_8000_or_8001_is_not(self):
        """Compute expected values independently."""
        contents = (b"a" * 7999 + b"\0", b"a" * 8000 + b"\0", b"a" * 8001 + b"\0")

        found = [is_binary_content("sample.txt", content) for content in contents]

        self.assertEqual([True, False, False], found)

    def test_utf16_text_with_a_byte_order_mark_stays_text(self):
        """Prefer output based tests."""
        found = is_binary_content("message.txt", b"\xff\xfeh\x00i\x00\n\x00")

        self.assertFalse(found)

    def test_attribute_decides_only_after_the_mark_and_the_nul(self):
        """A test must verify what the code does for its client, never how it does it."""
        paths = ("marked.txt", "nulled.txt", "attributed.txt")
        git = FakeGitView(
            {
                "roots": {
                    str(ROOT): {
                        "attributes": {
                            "marked.txt": {"binary": "set"},
                            "nulled.txt": {"text": "set"},
                            "attributed.txt": {"binary": "set"},
                        },
                    }
                }
            }
        )
        attributes = git.attributes(ROOT, paths, FACT_NAMES)
        contents = (b"\xff\xfeh\x00i\x00", b"plain\0text", b"plain text")

        found = [
            is_binary_content(path, content, attributes[path])
            for path, content in zip(paths, contents, strict=True)
        ]

        self.assertEqual([False, True, True], found)


class GitFactHookTests(unittest.TestCase):
    root: Path
    home: Path
    state: Path
    repo_data: dict
    header_path: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve() / "repo"
        cls.root.mkdir()
        cls.home = cls.root.parent / "home"
        cls.home.mkdir()
        cls.state = cls.root.parent / "state"
        cls.header_path = cls.root / "header.py"
        cls.header_path.write_text(HEADER_BODY, encoding="utf-8")
        relative = cls.header_path.relative_to(cls.root).as_posix()
        cls.repo_data = {
            "roots": {
                str(cls.root): {
                    "index": {relative: BEFORE_HEADER_BODY},
                    "disk": {relative: HEADER_BODY},
                    "revisions": {"base": {relative: BEFORE_HEADER_BODY}},
                    "refs": {"HEAD": "base"},
                }
            }
        }

    def session(self):
        return "s" + hashlib.sha256(self.id().encode()).hexdigest()[:20]

    def run_bash(self, git_view):
        payload = {
            "cwd": str(self.root),
            "session_id": self.session(),
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": CLEAN_COMMAND},
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(
                "PreToolUse", payload, state_dir=self.state, git_view=git_view
            )

    def run_write(self, git_view):
        payload = {
            "cwd": str(self.root),
            "session_id": self.session(),
            "hook_event_name": "PostToolUse",
            "tool_name": "Write",
            "tool_use_id": "write-header",
            "tool_input": {
                "file_path": str(self.header_path),
                "content": HEADER_BODY,
            },
            "tool_response": {},
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(
                "PostToolUse", payload, state_dir=self.state, git_view=git_view
            )

    def run_stop(self, git_view):
        payload = {
            "cwd": str(self.root),
            "session_id": self.session(),
            "hook_event_name": "Stop",
            "last_assistant_message": "Done.",
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook("Stop", payload, state_dir=self.state, git_view=git_view)

    def ledger_rows(self):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return [
            row
            for line in lines
            if line.strip()
            and (row := json.loads(line)).get("session_id") == self.session()
        ]

    def test_ignore_and_attribute_queries_run_once_per_hook_call(self):
        """Use communication based only for calls to unmanaged dependencies."""
        git = RecordingGitView(self.repo_data)

        response = self.run_bash(git)

        expected_ignore = [(self.root, PATHS)]
        expected_attributes = [
            (self.root, PATHS, frozenset((*FACT_NAMES, "linguist-generated")))
        ]
        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        self.assertEqual(
            (None, expected_ignore, expected_attributes),
            (decision, git.ignore_queries, git.attribute_queries),
        )

    def test_generated_header_stop_queries_each_git_fact_once(self):
        """Verify mocks fully."""
        git = RecordingGitView(self.repo_data)
        self.run_write(git)
        git.ignore_queries.clear()
        git.attribute_queries.clear()
        relative = self.header_path.relative_to(self.root).as_posix()

        response = self.run_stop(git)

        expected_ignore = [(self.root, (relative,))]
        expected_attributes = [
            (
                self.root,
                (relative,),
                frozenset((*FACT_NAMES, "linguist-generated")),
            )
        ]
        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        self.assertEqual(
            (None, expected_ignore, expected_attributes),
            (decision, git.ignore_queries, git.attribute_queries),
        )

    def test_git_error_in_the_fact_queries_gives_a_not_checked_row_and_no_block(self):
        """Stay on the public API."""
        git = FailingFactGitView(self.repo_data, "ignore")

        response = self.run_bash(git)

        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        outcomes = [row["outcome"] for row in self.ledger_rows() if row.get("outcome")]
        self.assertEqual((None, ["not_checked"]), (decision, outcomes))

    def test_fatal_cli_ignore_error_gives_a_not_checked_row_and_no_block(self):
        """Mock an interface you own that wraps an unmanaged dependency."""
        git = CliIgnoreGitView(self.repo_data)
        failed = mock.Mock(returncode=128, stdout="", stderr="fatal")

        with mock.patch("lib.git_cli_view.subprocess.run", return_value=failed):
            response = self.run_bash(git)

        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        outcomes = [row["outcome"] for row in self.ledger_rows() if row.get("outcome")]
        self.assertEqual((None, ["not_checked"]), (decision, outcomes))

    def test_git_attribute_error_gives_a_not_checked_row_and_no_block(self):
        """Stay on the public API."""
        git = FailingFactGitView(self.repo_data, "attributes")

        response = self.run_bash(git)

        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        outcomes = [row["outcome"] for row in self.ledger_rows() if row.get("outcome")]
        self.assertEqual((None, ["not_checked"]), (decision, outcomes))


if __name__ == "__main__":
    unittest.main()
