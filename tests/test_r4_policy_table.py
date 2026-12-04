from __future__ import annotations

import json
import os
import sys
import unittest
import zipfile
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

language_index = import_module("lib.language_index")
FakeGitView = import_module("lib.git_port").FakeGitView
run_hook = import_module("adw_light").run_hook

BLOCK = "block"
DENY = "deny"
TEST_WRITER = "adw-test-writer"
WOULD_BLOCK = "would_block"
NO_REPOSITORY = FakeGitView({"roots": {}})


class LanguagePolicyTableTests(unittest.TestCase):
    empty_index: Path
    home: Path
    root: Path
    state: Path
    work: Path
    office_path: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.home = cls.root / "home"
        cls.home.mkdir()
        cls.state = cls.root / "state"
        cls.work = cls.root / "work"
        cls.work.mkdir()
        cls.empty_index = cls.root / "empty-index.json"
        cls.empty_index.write_text("", encoding="utf-8")
        cls.office_path = cls.work / "archive.docx"
        document = (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
            'We utilize this tool for the build.'
            '</w:t></w:r></w:p></w:body></w:document>'
        )
        with zipfile.ZipFile(cls.office_path, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("word/document.xml", document)

    def session_for(self, relative: str) -> str:
        token = sha256((self.id() + relative).encode()).hexdigest()[:16]
        return "s" + token

    def write_outcome(self, relative: str, content: str):
        session = self.session_for(relative)
        payload = {
            "session_id": session,
            "hook_event_name": "PreToolUse",
            "cwd": str(self.work),
            "agent_type": TEST_WRITER,
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(self.work / relative),
                "content": content,
            },
        }
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            response = run_hook(
                "PreToolUse",
                payload,
                state_dir=self.state,
                git_view=NO_REPOSITORY,
            )
        decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
        return decision, self.finding_outcomes(session, relative)

    def office_outcome(self):
        relative = self.office_path.name
        session = self.session_for(relative)
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        recorded_payload = {
            "session_id": session,
            "hook_event_name": "PostToolUse",
            "cwd": str(self.work),
            "tool_name": "Write",
            "tool_use_id": "office-write",
            "tool_input": {"file_path": str(self.office_path), "content": ""},
            "tool_response": {},
        }
        stopped_payload = {
            "session_id": session,
            "hook_event_name": "Stop",
            "cwd": str(self.work),
            "last_assistant_message": "Done.",
        }
        with mock.patch.dict(os.environ, environment, clear=True):
            recorded = run_hook(
                "PostToolUse",
                recorded_payload,
                state_dir=self.state,
                git_view=NO_REPOSITORY,
            )
            stopped = run_hook(
                "Stop",
                stopped_payload,
                state_dir=self.state,
                git_view=NO_REPOSITORY,
            )
        permission = recorded.get("hookSpecificOutput", {}).get("permissionDecision")
        return permission, stopped.get("decision"), self.finding_outcomes(session, relative)

    def ledger_rows(self, session: str, relative: str):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        path = str(self.work / relative)
        return tuple(
            row
            for line in lines
            if line.strip()
            for row in (json.loads(line),)
            if row.get("session_id") == session and row.get("path") == path
        )

    def finding_outcomes(self, session: str, relative: str):
        return tuple(
            sorted(
                (row["rule"], row["outcome"])
                for row in self.ledger_rows(session, relative)
                if row.get("rule")
            )
        )

    def table_outcomes(self, cases):
        outcomes = []
        for relative, content in cases:
            with self.subTest(path=relative):
                outcomes.append((relative, *self.write_outcome(relative, content)))
        return outcomes

    def test_mixed_languages_keep_their_text_scanned_as_prose(self):
        """Use a parameterized test for several inputs."""
        markup = "<p>We utilize this.</p>\n"
        cases = (
            ("page.html", markup),
            ("page.vue", markup),
            ("page.svelte", markup),
            ("page.xml", markup),
            ("page.svg", markup),
            ("page.tex", "We utilize this.\n"),
            ("page.mdx", "We utilize this.\n"),
            ("page.typ", "We utilize this.\n"),
        )

        outcomes = self.table_outcomes(cases)

        self.assertEqual(
            outcomes,
            [(relative, DENY, (("utilize", BLOCK),)) for relative, _ in cases],
        )

    def test_jupyter_notebook_is_observe_only(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.write_outcome("notebook.ipynb", "def test_empty():\n    pass\n")

        self.assertEqual(outcome, (None, (("hollow_test", WOULD_BLOCK),)))

    def test_residue_suffixes_keep_todays_kind(self):
        """Use a parameterized test for several inputs."""
        cases = tuple(
            ("document" + suffix, "We utilize this.\n")
            for suffix in (".mdc", ".text", ".log", ".out", ".conf", ".lock", ".map")
        )

        outcomes = self.table_outcomes(cases)

        self.assertEqual(
            outcomes,
            [
                ("document.mdc", DENY, (("utilize", BLOCK),)),
                ("document.text", DENY, (("utilize", BLOCK),)),
                ("document.log", None, (("utilize", WOULD_BLOCK),)),
                ("document.out", None, (("utilize", WOULD_BLOCK),)),
                ("document.conf", None, ()),
                ("document.lock", None, ()),
                ("document.map", None, ()),
            ],
        )

    def test_unknown_or_conflicting_kind_makes_blocking_findings_report_only(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.write_outcome("signed.asc", "def test_empty():\n    pass\n")

        self.assertEqual(outcome, (None, (("hollow_test", WOULD_BLOCK),)))

    def test_office_prose_blocks_only_when_the_resolver_has_a_prose_policy(self):
        """Use a parameterized test for several inputs."""
        content = "We utilize this.\n"
        cases = (
            ("document.md", content),
            ("document.docx", content),
            ("document.odt", content),
            ("document.pptx", content),
            ("document.xlsx", content),
        )

        outcomes = self.table_outcomes(cases)

        self.assertEqual(
            outcomes,
            [
                ("document.md", DENY, (("utilize", BLOCK),)),
                ("document.docx", None, (("utilize", WOULD_BLOCK),)),
                ("document.odt", None, (("utilize", WOULD_BLOCK),)),
                ("document.pptx", None, (("utilize", WOULD_BLOCK),)),
                ("document.xlsx", None, (("utilize", WOULD_BLOCK),)),
            ],
        )

    def test_real_office_archive_is_report_only_at_record_and_stop(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.office_outcome()

        self.assertEqual(outcome, (None, None, (("utilize", WOULD_BLOCK),)))

    def test_file_without_name_suffix_or_shebang_reaches_the_report_only_sniff(self):
        """A test must verify what the code does for its client, never how it does it."""
        outcome = self.write_outcome("unclassified", "We utilize this.\n")

        self.assertEqual(outcome, (None, (("utilize", WOULD_BLOCK),)))

    def test_unknown_kind_records_one_observe_row_for_the_session_and_path(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative = "unclassified-note"
        session = self.session_for(relative)

        self.write_outcome(relative, "We utilize this.\n")

        rows = tuple(
            {
                "event": row.get("event"),
                "outcome": row.get("outcome"),
                "path": row.get("path"),
                "session_id": row.get("session_id"),
            }
            for row in self.ledger_rows(session, relative)
            if row.get("event") == "kind_unknown"
        )
        self.assertEqual(
            rows,
            (
                {
                    "event": "kind_unknown",
                    "outcome": "observe",
                    "path": str(self.work / relative),
                    "session_id": session,
                },
            ),
        )

    def test_unavailable_index_gives_one_note_per_run_and_blocks_nothing(self):
        """A test must verify what the code does for its client, never how it does it."""
        with mock.patch.object(language_index, "INDEX_PATH", self.empty_index):
            outcome = self.write_outcome("guide.md", "We utilize this.\n")

        self.assertEqual(
            outcome,
            (None, (("language_index_unavailable", "not_checked"),)),
        )


if __name__ == "__main__":
    unittest.main()
