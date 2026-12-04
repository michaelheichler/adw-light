import json
import sys
import unittest
from collections.abc import Iterator
from importlib import import_module
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

run_hook = import_module("adw_light").run_hook
merge_state = import_module("lib.merge_state")
session_state = import_module("lib.session_state")
FakeGitView = import_module("lib.git_port").FakeGitView

START_HEAD = "a" * 40
CURRENT_HEAD = "b" * 40
INCOMING = "c" * 40
REMOTE_INCOMING = "d" * 40
TAGGED_INCOMING = "e" * 40
CLEAN = "const total = 1;\n"
FINDING = "// Loop over items to find match\nconst total = 1;\n"
DENY = "deny"
BLOCK = "block"


def fake_view(repo, **root):
    head = root.pop("head")
    merge_heads = root.pop("merge_heads")
    revisions = root.pop("revisions")
    parents = root.pop("parents")
    named_refs = dict(root.pop("refs", {}))
    if head is not None:
        named_refs.update({"HEAD": head, "refs/heads/main": head})
    blobs = dict(root.pop("index", {}))
    times = dict(root.pop("times", {}))
    return FakeGitView(
        {
            "roots": {
                str(repo): {
                    "revisions": revisions,
                    "parents": parents,
                    "refs": named_refs,
                    "times": times,
                    "index": blobs,
                    "disk": blobs,
                    "state": {"MERGE_HEAD": merge_heads},
                }
            }
        }
    )


class IncomingAncestryTests(unittest.TestCase):
    root: Path
    repo: Path
    state: Path
    sessions: Iterator[int]

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.repo = cls.root / "repo"
        cls.repo.mkdir()
        cls.state = cls.root / "adw-state"
        cls.sessions = count()

    def session_id(self):
        return f"incoming-{next(self.sessions)}"

    def start(self, session, view):
        return run_hook(
            "SessionStart",
            {
                "session_id": session,
                "hook_event_name": "SessionStart",
                "cwd": str(self.repo),
                "source": "startup",
            },
            state_dir=self.state,
            git_view=view,
        )

    def commit(self, session, view):
        response = run_hook(
            "PreToolUse",
            {
                "session_id": session,
                "tool_use_id": f"tool-{session}",
                "hook_event_name": "PreToolUse",
                "cwd": str(self.repo),
                "tool_name": "Bash",
                "tool_input": {"command": "git commit -m test"},
            },
            state_dir=self.state,
            git_view=view,
        )
        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        ledger = self.state / "ledger" / "ledger.jsonl"
        rows = (
            []
            if not ledger.exists()
            else [
                json.loads(line)
                for line in ledger.read_text(encoding="utf-8").splitlines()
            ]
        )
        rules = frozenset(
            row["rule"]
            for row in rows
            if row.get("session_id") == session and row.get("outcome") == BLOCK
        )
        return decision, rules

    def test_session_start_stores_the_head_commit_id(self):
        """A test must verify what the code does for its client, never how it does it."""
        session = self.session_id()
        view = fake_view(
            self.repo,
            head=START_HEAD,
            merge_heads=[],
            revisions={START_HEAD: {}},
            parents={START_HEAD: []},
        )

        self.start(session, view)

        state_root = self.state / "state"
        self.assertEqual(
            (START_HEAD, START_HEAD),
            (
                merge_state.session_start_head(session, state_root),
                session_state.read_state(session, state_root).get("session_start_head"),
            ),
        )

    def test_commit_on_a_remote_ref_or_tag_is_incoming(self):
        """A test must verify what the code does for its client, never how it does it."""
        session = self.session_id()
        first_path = "src/remote.js"
        second_path = "src/tagged.js"
        start_view = fake_view(
            self.repo,
            head=START_HEAD,
            merge_heads=[],
            revisions={START_HEAD: {first_path: CLEAN, second_path: CLEAN}},
            parents={START_HEAD: []},
        )
        commit_view = fake_view(
            self.repo,
            head=CURRENT_HEAD,
            merge_heads=[REMOTE_INCOMING, TAGGED_INCOMING],
            revisions={
                CURRENT_HEAD: {first_path: CLEAN, second_path: CLEAN},
                REMOTE_INCOMING: {first_path: FINDING},
                TAGGED_INCOMING: {second_path: FINDING},
            },
            parents={CURRENT_HEAD: [], REMOTE_INCOMING: [], TAGGED_INCOMING: []},
            refs={
                "refs/remotes/origin/topic": REMOTE_INCOMING,
                "refs/tags/release": TAGGED_INCOMING,
            },
            index={first_path: FINDING, second_path: FINDING},
        )
        self.start(session, start_view)

        result = self.commit(session, commit_view)

        self.assertEqual((None, frozenset()), result)

    def test_ancestor_of_the_stored_head_is_incoming(self):
        """A test must verify what the code does for its client, never how it does it."""
        session = self.session_id()
        path = "src/ancestor.js"
        start_view = fake_view(
            self.repo,
            head=START_HEAD,
            merge_heads=[],
            revisions={START_HEAD: {path: FINDING}, INCOMING: {path: FINDING}},
            parents={START_HEAD: [INCOMING], INCOMING: []},
        )
        commit_view = fake_view(
            self.repo,
            head=CURRENT_HEAD,
            merge_heads=[INCOMING],
            revisions={
                CURRENT_HEAD: {path: CLEAN},
                START_HEAD: {path: FINDING},
                INCOMING: {path: FINDING},
            },
            parents={CURRENT_HEAD: [], START_HEAD: [INCOMING], INCOMING: []},
            index={path: FINDING},
        )
        self.start(session, start_view)

        result = self.commit(session, commit_view)

        self.assertEqual((None, frozenset()), result)

    def test_backdated_commit_no_ref_carries_is_scanned_as_owned(self):
        """A test must verify what the code does for its client, never how it does it."""
        session = self.session_id()
        path = "src/backdated.js"
        start_view = fake_view(
            self.repo,
            head=START_HEAD,
            merge_heads=[],
            revisions={START_HEAD: {path: CLEAN}},
            parents={START_HEAD: []},
        )
        commit_view = fake_view(
            self.repo,
            head=CURRENT_HEAD,
            merge_heads=[INCOMING],
            revisions={CURRENT_HEAD: {path: CLEAN}, INCOMING: {path: FINDING}},
            parents={CURRENT_HEAD: [INCOMING], INCOMING: []},
            times={INCOMING: 1},
            index={path: FINDING},
        )
        self.start(session, start_view)

        result = self.commit(session, commit_view)

        self.assertEqual((DENY, frozenset({"what_comment"})), result)

    def test_session_before_the_first_commit_applies_only_the_ref_test(self):
        """A test must verify what the code does for its client, never how it does it."""
        session = self.session_id()
        path = "src/initial.js"
        start_view = fake_view(
            self.repo,
            head=None,
            merge_heads=[],
            revisions={},
            parents={},
        )
        commit_view = fake_view(
            self.repo,
            head=None,
            merge_heads=[INCOMING],
            revisions={INCOMING: {path: FINDING}},
            parents={INCOMING: []},
            index={path: FINDING},
        )
        self.start(session, start_view)

        result = self.commit(session, commit_view)

        self.assertEqual(
            (None, DENY, frozenset({"what_comment"})),
            (merge_state.session_start_head(session, self.state / "state"), *result),
        )

    def test_old_float_state_loads_and_the_old_key_is_dropped(self):
        """A test must verify what the code does for its client, never how it does it."""
        session = self.session_id()
        path = "src/legacy-state.js"
        state_root = self.state / "state"
        session_state.write_state(session, {"session_started_at": 1.0}, state_root)
        start_view = fake_view(
            self.repo,
            head=START_HEAD,
            merge_heads=[],
            revisions={START_HEAD: {path: CLEAN}},
            parents={START_HEAD: []},
        )
        commit_view = fake_view(
            self.repo,
            head=CURRENT_HEAD,
            merge_heads=[INCOMING],
            revisions={CURRENT_HEAD: {path: CLEAN}, INCOMING: {path: FINDING}},
            parents={CURRENT_HEAD: [INCOMING], INCOMING: []},
            index={path: FINDING},
        )
        self.start(session, start_view)

        result = self.commit(session, commit_view)

        stored = merge_state.session_start_head(session, state_root)
        old_key_remains = "session_started_at" in session_state.read_state(
            session, state_root
        )
        self.assertEqual(
            (None, False, DENY, frozenset({"what_comment"})),
            (stored, old_key_remains, *result),
        )


if __name__ == "__main__":
    unittest.main()
