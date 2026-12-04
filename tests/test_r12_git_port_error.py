from __future__ import annotations

import subprocess
import sys
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from unittest import mock

if TYPE_CHECKING:
    from lib.git_fake_view import FakeGitView

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

git_port = import_module("lib.git_port")
git_errors = import_module("lib.git_errors")
CliGitView = import_module("lib.git_cli_view").CliGitView
run_hook = import_module("adw_light").run_hook

REPO = Path("/repo")
TRACKED_PATH = "sample.py"
COMMIT = "base"
REF = "refs/heads/main"


def fake_view(root=REPO):
    return git_port.FakeGitView(
        {
            "roots": {
                str(root): {
                    "revisions": {COMMIT: {TRACKED_PATH: "old\n"}},
                    "parents": {COMMIT: []},
                    "refs": {"HEAD": COMMIT, REF: COMMIT},
                    "index": {TRACKED_PATH: "new\n"},
                    "disk": {TRACKED_PATH: "new\n"},
                }
            }
        }
    )


class FailingIndexView:
    def __init__(self, delegate, error):
        self.delegate = delegate
        self.error = error

    def index_bytes(self, root, path, index_file=None, *, limit=None):
        raise self.error

    def __getattr__(self, name):
        return getattr(self.delegate, name)


class GitPortErrorContract(unittest.TestCase):
    workspace: TemporaryDirectory
    root: Path
    state: Path
    git: FakeGitView

    @classmethod
    def setUpClass(cls):
        cls.workspace = TemporaryDirectory()
        cls.addClassCleanup(cls.workspace.cleanup)
        cls.root = Path(cls.workspace.name).resolve()
        cls.state = cls.root / "state"
        cls.git = fake_view(cls.root)

    def commit_response(self, error, session):
        payload = {
            "session_id": session,
            "tool_use_id": session + "-tool",
            "cwd": str(self.root),
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": 'git commit -m "Clean change"'},
        }
        view = FailingIndexView(self.git, error)
        return run_hook("PreToolUse", payload, state_dir=self.state, git_view=view)

    def test_not_a_repository_is_caught_as_a_git_port_error(self):
        """A test must verify what the code does for its client, never how it does it."""
        with self.assertRaises(git_port.GitPortError):
            raise git_errors.NotARepository

    def test_fake_view_raises_the_git_port_error_for_a_missing_bounded_index_entry(self):
        """A test must verify what the code does for its client, never how it does it."""
        with self.assertRaises(git_port.GitPortError):
            fake_view().index_bytes(REPO, "missing.py", limit=64)

    def test_cli_view_raises_the_git_port_error_for_a_missing_bounded_index_entry(self):
        """Mock those, and only at the outermost edge of your code."""
        process = mock.MagicMock()
        process.__enter__.return_value = process
        process.stdout.read.return_value = b""
        process.wait.return_value = 128
        with (
            mock.patch("lib.git_cli_view.subprocess.Popen", return_value=process) as popen,
            self.assertRaises(git_port.GitPortError),
        ):
            CliGitView().index_bytes(REPO, "missing.py", limit=64)
        popen.assert_called_once_with(
            ["git", "show", ":missing.py"],
            cwd=REPO,
            env=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def test_cli_view_raises_the_git_port_error_for_a_missing_zero_limit_index_entry(self):
        """A test must verify what the code does for its client, never how it does it."""
        process = mock.MagicMock()
        process.__enter__.return_value = process
        process.stdout.read.return_value = b""
        process.wait.return_value = 128

        with (
            mock.patch("lib.git_cli_view.subprocess.Popen", return_value=process),
            self.assertRaises(git_port.GitPortError),
        ):
            CliGitView().index_bytes(REPO, "missing.py", limit=0)

    def test_cli_view_raises_the_git_port_error_when_git_fails(self):
        """Mock those, and only at the outermost edge of your code."""
        failure = subprocess.CalledProcessError(128, ["git", "show"])
        with (
            mock.patch("lib.git_cli_view.subprocess.run", side_effect=failure) as run,
            self.assertRaises(git_port.GitPortError),
        ):
            CliGitView().index_bytes(REPO, TRACKED_PATH)
        run.assert_called_once_with(
            ["git", "show", ":" + TRACKED_PATH],
            cwd=REPO,
            env=None,
            capture_output=True,
            check=True,
            timeout=30,
        )

    def test_commit_gate_denies_a_failed_git_read_and_names_the_git_failure(self):
        """Prefer output based tests."""
        port_response = self.commit_response(
            git_port.GitPortError("git index read failed"), "port-error"
        )
        crash_response = self.commit_response(RuntimeError(), "runtime-error")
        output = port_response["hookSpecificOutput"]
        reason = output["permissionDecisionReason"]
        self.assertEqual("deny", output["permissionDecision"])
        self.assertIn("git", reason.casefold())
        self.assertNotEqual(port_response, crash_response)

    def test_the_ten_dead_view_methods_are_gone_from_the_port_and_both_views(self):
        """Stay on the public API."""
        removed = {
            "head_blobs",
            "head_tips",
            "commit_removed_paths",
            "tree_changes",
            "revision_blobs",
            "new_commits",
            "commit_reachable",
            "ref_tips",
            "commit_head",
            "commit_bytes",
        }
        exposed = set(git_port.GitView.__dict__)
        exposed.update(CliGitView.__dict__)
        exposed.update(type(fake_view()).__dict__)
        self.assertTrue(removed.isdisjoint(exposed))

    def test_ancestry_and_ref_queries_stay_on_both_views(self):
        """A test earns its place only when its value exceeds its upkeep."""
        results = [
            subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            subprocess.CompletedProcess([], 0, stdout=REF + "\n", stderr=""),
        ]
        with mock.patch("lib.git_cli_view.subprocess.run", side_effect=results) as run:
            cli = CliGitView()
            found = (
                fake_view().is_ancestor(REPO, COMMIT),
                fake_view().refs_containing(REPO, COMMIT, [REF]),
                cli.is_ancestor(REPO, COMMIT),
                cli.refs_containing(REPO, COMMIT, [REF]),
            )
        self.assertEqual((True, [REF], True, [REF]), found)
        self.assertEqual(2, run.call_count)


if __name__ == "__main__":
    unittest.main()
