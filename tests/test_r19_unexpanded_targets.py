import json
from importlib import import_module
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase

VARIABLE = "$f"
REDIRECT = 'printf x > "$f"'
IN_PLACE = 'sed -i "" s/a/b/ "$f"'
NOT_CHECKED = "not_checked"
UNEXPANDED = "unexpanded_target"
UNSCANNABLE = "unscannable_file"
PASSIVE = "passive_voice"
PASSIVE_TEXT = "It is widely believed that the cache works."
INVALID_TEXT = b"\xef\xbb\xbf\xff\x00"
REPLAY_SESSION = "9627339f-4237-46b1-9606-9de1142e2127"
REPLAY_TOOL_USE = "toolu_01TiyD8M22ScrTap96tGdkDo"


class UnexpandedTargetTests(InMemoryHookCase):
    state: Path
    work: Path
    invalid_name_project: Path
    literal_name_project: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        (cls.work / "notes.md").write_text(PASSIVE_TEXT + "\n", encoding="utf-8")
        (cls.work / "budget.md").write_text("We utilize this tool.\n", encoding="utf-8")
        cls.invalid_name_project = cls.work / "invalid-name"
        cls.invalid_name_project.mkdir()
        (cls.invalid_name_project / VARIABLE).write_bytes(INVALID_TEXT)
        cls.literal_name_project = cls.work / "literal-name"
        cls.literal_name_project.mkdir()
        (cls.literal_name_project / VARIABLE).write_text(
            PASSIVE_TEXT + "\n", encoding="utf-8"
        )
        (cls.work / "invalid.md").write_bytes(INVALID_TEXT)

    def post(
        self,
        command: str,
        *,
        cwd: Path | None = None,
        session: str = "",
        tool_use_id: str = "",
    ) -> dict[str, object]:
        return self.respond(
            "PostToolUse",
            {
                "cwd": str(cwd or self.work),
                "session_id": session or self.session(),
                "tool_name": "Bash",
                "tool_use_id": tool_use_id,
                "tool_input": {"command": command},
            },
        )

    def ledger_rows(self, session: str = "") -> list[dict[str, str]]:
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        session = session or self.session()
        return [
            row
            for line in lines
            if (row := json.loads(line)).get("session_id") == session
        ]

    def not_checked_rows(self, session: str = "") -> list[dict[str, str]]:
        return [
            row
            for row in self.ledger_rows(session)
            if row.get("outcome") == NOT_CHECKED
        ]

    def not_checked_targets(
        self, session: str = ""
    ) -> list[tuple[str | None, str | None]]:
        return [
            (row.get("path"), row.get("reason"))
            for row in self.not_checked_rows(session)
        ]

    def reported_paths(self, session: str) -> set[str]:
        reports = (self.state / "reports").glob(session + "-*.json")
        return {
            Path(row["path"]).name
            for report in reports
            for row in json.loads(report.read_text(encoding="utf-8"))
            if row.get("path")
        }

    def budget_row_keys(self) -> set[str]:
        session = self.session() + "-budget"
        payload = {"cwd": str(self.work), "session_id": session}
        self.respond(
            "PostToolUse",
            {
                **payload,
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.work / "budget.md")},
            },
        )
        stop_scan = import_module("stop").stop_scan
        with mock.patch.object(stop_scan, "remaining", side_effect=stop_scan.OutOfTime):
            self.respond("Stop", payload)
        (budget_row,) = self.not_checked_rows(session)
        return set(budget_row)

    def test_redirect_to_unknown_variable_writes_one_not_checked_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.post(REDIRECT)

        self.assertEqual([(VARIABLE, UNEXPANDED)], self.not_checked_targets())
        (row,) = self.not_checked_rows()
        self.assertEqual(self.session(), row["session_id"])
        self.assertEqual(self.budget_row_keys(), set(row))

    def test_unexpanded_target_gives_no_finding_block_or_report_entry(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for index, command in enumerate((REDIRECT, IN_PLACE)):
            with self.subTest(command=command):
                session = f"{self.session()}-{index}"
                self.post(command, session=session)

                rows = self.ledger_rows(session)
                self.assertNotIn(UNSCANNABLE, {row.get("rule") for row in rows})
                self.assertNotIn("block", {row.get("outcome") for row in rows})
                self.assertNotIn(VARIABLE, self.reported_paths(session))

    def test_unexpanded_target_is_not_blocked_in_pre_or_post_tool(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for command in (REDIRECT, IN_PLACE):
            with self.subTest(command=command):
                decision, _ = self.bash(command)
                post_response = self.post(command)

                self.assertIn(decision, (None, "allow"))
                self.assertNotIn("systemMessage", post_response)
                self.assertNotEqual("block", post_response.get("decision"))

    def test_each_expansion_form_gets_one_not_checked_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for index, word in enumerate(("${f}", "$1", "$(mktemp)", "`mktemp`")):
            with self.subTest(word=word):
                session = f"{self.session()}-{index}"
                self.post(f"printf x > {word}", session=session)

                self.assertEqual(
                    [(word, UNEXPANDED)], self.not_checked_targets(session)
                )

    def test_two_writes_to_the_same_variable_give_one_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.post('printf x > "$f"; printf y >> "$f"')

        self.assertEqual([(VARIABLE, UNEXPANDED)], self.not_checked_targets())

    def test_resolvable_file_is_scanned_and_only_the_variable_gets_a_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.post(f"printf '%s\\n' '{PASSIVE_TEXT}' > notes.md; {REDIRECT}")

        self.assertIn(PASSIVE, self.ledger_rules("notes.md"))
        self.assertEqual([(VARIABLE, UNEXPANDED)], self.not_checked_targets())

    def test_existing_file_named_like_the_variable_is_not_scanned(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for index, command in enumerate(("printf x > $f", REDIRECT, IN_PLACE)):
            with self.subTest(command=command):
                session = f"{self.session()}-{index}"
                self.post(command, cwd=self.invalid_name_project, session=session)

                rows = self.ledger_rows(session)
                findings = [
                    row
                    for row in rows
                    if row.get("rule") and row.get("outcome") != NOT_CHECKED
                ]
                self.assertEqual([], findings)
                self.assertNotIn("block", {row.get("outcome") for row in rows})
                self.assertEqual(
                    [(VARIABLE, UNEXPANDED)], self.not_checked_targets(session)
                )

    def test_single_quoted_target_is_a_literal_name_and_is_scanned(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.post(f"echo '{PASSIVE_TEXT}' > '$f'", cwd=self.literal_name_project)

        self.assertIn(PASSIVE, self.ledger_rules(self.literal_name_project / VARIABLE))
        self.assertEqual([], self.not_checked_targets())

    def test_non_utf8_file_through_a_literal_path_still_blocks(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.post("printf x > invalid.md")

        findings = {
            (Path(row.get("path", "")).name, row.get("rule"), row.get("outcome"))
            for row in self.ledger_rows()
        }
        self.assertIn(("invalid.md", UNSCANNABLE, "block"), findings)
        self.assertEqual([], self.not_checked_targets())

    def test_replay_of_session_9627339f_gives_not_checked_in_place_of_block(
        self,
    ) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.post(IN_PLACE, session=REPLAY_SESSION, tool_use_id=REPLAY_TOOL_USE)

        target_rows = [
            row
            for row in self.ledger_rows(REPLAY_SESSION)
            if Path(row.get("path", "")).name == VARIABLE
        ]
        self.assertNotIn(
            ("record", "edit"),
            {(row.get("hook"), row.get("event")) for row in target_rows},
        )
        self.assertNotIn(
            (UNSCANNABLE, "block"),
            {(row.get("rule"), row.get("outcome")) for row in target_rows},
        )
        self.assertEqual(
            [(VARIABLE, UNEXPANDED)], self.not_checked_targets(REPLAY_SESSION)
        )
