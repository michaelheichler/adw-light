import json
import shlex
from pathlib import Path
from unittest import mock

from in_memory_hook import DENY, TEST_WRITER, InMemoryHookCase
from lib import temp_scope

CONFIG_NAME = ".agent-discipline.json"
FLAGGED_PROSE = "We utilize this queue for builds.\n"
TODO_BODY = "Add CSV export to the report view to let users share results"


class OwnerKeysApplyTests(InMemoryHookCase):
    language = True
    work: Path
    override_project: Path
    owner_fixture_project: Path
    scratch_project: Path
    owner_scratch: Path
    system_temp: Path
    author_project: Path
    language_project: Path

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.override_project = cls.project(
            "override",
            {
                "language_overrides": {
                    "README.md": "Python",
                    "script.js": "Text",
                    "*.tmpl": "Python",
                    "*.generated": "Text",
                }
            },
        )
        cls.owner_fixture_project = cls.project(
            "owner-fixture",
            {"fixture_paths": ["golden/output.md"]},
        )
        referral_test = cls.owner_fixture_project / "tests" / "test_loader.py"
        referral_test.parent.mkdir(parents=True)
        referral_test.write_text('FIXTURE = "fixtures/sample.md"\n', encoding="utf-8")
        cls.scratch_project = cls.project("scratch", {})
        cls.owner_scratch = Path("/", "adw-r6-owner-scratch")
        cls.system_temp = Path("/", "adw-r6-system-temp")
        cls.write_config(
            cls.scratch_project,
            {"scratch_roots": [str(cls.owner_scratch)]},
        )
        cls.unresolved_scratch_project = cls.project(
            "unresolved-scratch",
            {"scratch_roots": ["~vbw-f15-no-such-user-9284"]},
        )
        cls.author_project = cls.project(
            "author",
            {"human_authors": ["Claude"]},
        )
        cls.language_project = cls.project(
            "language",
            {"prose_languages": ["de"]},
        )

    @classmethod
    def project(cls, name, config):
        project = cls.work / name
        project.mkdir()
        cls.write_config(project, config)
        return project

    @staticmethod
    def write_config(project, config):
        (project / CONFIG_NAME).write_text(json.dumps(config), encoding="utf-8")

    def test_language_override_wins_over_filename_shebang_and_extension(self):
        """A test must verify what the code does for its client, never how it does it."""
        shebang_prose = f"#!node\n{FLAGGED_PROSE}"
        exact_code = self.override_project / "README.md"
        exact_prose = self.override_project / "script.js"
        glob_code = self.override_project / "report.tmpl"
        glob_prose = self.override_project / "report.generated"
        writes = (
            (exact_code, FLAGGED_PROSE),
            (exact_prose, shebang_prose),
            (glob_code, FLAGGED_PROSE),
            (glob_prose, shebang_prose),
        )
        command = " && ".join(
            f"printf %s {shlex.quote(content)} > {shlex.quote(str(path))}"
            for path, content in writes
        )

        decision, _ = self.hook(
            "PreToolUse",
            {
                "cwd": str(self.override_project),
                "tool_name": "Bash",
                "tool_input": {"command": command},
            },
        )

        self.assertEqual(
            (DENY, set(), {"utilize"}, set(), {"utilize"}),
            (
                decision,
                self.ledger_rules(exact_code),
                self.ledger_rules(exact_prose),
                self.ledger_rules(glob_code),
                self.ledger_rules(glob_prose),
            ),
        )

    def test_owner_fixture_path_skips_prose_rules_and_the_search_is_only_a_hint(self):
        """Prefer output based tests."""
        owner_fixture = self.owner_fixture_project / "golden" / "output.md"
        referred_fixture = (
            self.owner_fixture_project / "tests" / "fixtures" / "sample.md"
        )
        command = " && ".join(
            f"printf %s {shlex.quote(FLAGGED_PROSE)} > {shlex.quote(str(path))}"
            for path in (owner_fixture, referred_fixture)
        )

        decision, _ = self.hook(
            "PreToolUse",
            {
                "cwd": str(self.owner_fixture_project),
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "agent_type": TEST_WRITER,
            },
        )

        self.assertEqual(
            (DENY, set(), {"utilize"}),
            (
                decision,
                self.ledger_rules(owner_fixture),
                self.ledger_rules(referred_fixture),
            ),
        )

    def test_write_under_an_owner_scratch_root_counts_as_scratch(self):
        """Feed input, check the return value."""
        owner_target = self.owner_scratch / "owner.md"
        system_target = self.system_temp / "system.md"
        fixed_target = Path("/", "tmp", "adw-r6-fixed-root.md")
        command = " && ".join(
            f"printf %s {shlex.quote(FLAGGED_PROSE)} > {shlex.quote(str(path))}"
            for path in (owner_target, system_target, fixed_target)
        )

        with mock.patch.object(
            temp_scope.tempfile, "gettempdir", return_value=str(self.system_temp)
        ):
            decision, _ = self.hook(
                "PreToolUse",
                {
                    "cwd": str(self.scratch_project),
                    "tool_name": "Bash",
                    "tool_input": {"command": command},
                },
            )

        self.assertEqual(
            (None, set(), set(), set()),
            (
                decision,
                self.ledger_rules(owner_target),
                self.ledger_rules(system_target),
                self.ledger_rules(fixed_target),
            ),
        )

    def test_unresolved_scratch_user_does_not_crash_shell_classification(self):
        """Feed input, check the return value."""
        target = self.unresolved_scratch_project / "notes.md"
        command = f"printf %s note > {shlex.quote(str(target))}"

        decision, _ = self.hook(
            "PreToolUse",
            {
                "cwd": str(self.unresolved_scratch_project),
                "tool_name": "Bash",
                "tool_input": {"command": command},
            },
        )

        self.assertEqual((None, set()), (decision, self.ledger_rules(target)))

    def test_todo_by_a_listed_human_author_is_not_blocked(self):
        """A test must verify what the code does for its client, never how it does it."""
        listed_target = self.author_project / "listed.py"
        unlisted_target = self.author_project / "unlisted.py"
        listed_content = "\n".join(
            (
                "def export(rows):",
                "    # TODO(Claude): " + TODO_BODY,
                "    raise NotImplementedError",
            )
        )
        unlisted_content = listed_content.replace("Claude", "Codex")
        command = " && ".join(
            f"printf %s {shlex.quote(content)} > {shlex.quote(str(path))}"
            for path, content in (
                (listed_target, listed_content),
                (unlisted_target, unlisted_content),
            )
        )

        decision, _ = self.hook(
            "PreToolUse",
            {
                "cwd": str(self.author_project),
                "tool_name": "Bash",
                "tool_input": {"command": command},
            },
        )

        self.assertEqual(
            (DENY, set(), {"agent_marker_author"}),
            (
                decision,
                self.ledger_rules(listed_target),
                self.ledger_rules(unlisted_target),
            ),
        )

    def test_declared_prose_language_picks_the_rule_language(self):
        """Feed input, check the return value."""
        content = (
            "Außerdem the build passed for the tests. "
            "Ferner the cache stayed warm for the runs.\n"
        )

        result = self.write(self.language_project / "notes.md", content)

        self.assertEqual((None, ["de_repeated_connector"]), result)


if __name__ == "__main__":
    import unittest

    unittest.main()
