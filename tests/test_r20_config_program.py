import hashlib
import unittest
from pathlib import Path
from types import MappingProxyType

from fake_repo_home import DENY, PASSED, FakeRepoCase, Repo

PRINCIPLE = (
    "A test must verify what the code does for its client, never how it does it."
)
SEALED = (DENY, ["config_seal"])
SOURCE = "value = 1\n"


class ConfigProgramClassification(FakeRepoCase):
    projects = MappingProxyType(
        {
            "project": Repo(
                {
                    "README.md": "Short.\n",
                    "hooks/adw_config.py": SOURCE,
                    "hooks/adw_config": SOURCE,
                    "hooks/lib.adw_config": SOURCE,
                    "hooks/merge_hooks.py": SOURCE,
                }
            )
        }
    )
    root: Path
    home: Path
    label: str
    project: Path
    other: Path
    lint_script: Path
    config_script: Path
    merge_script: Path

    @classmethod
    def arrange(cls):
        cls.project = cls.root / "project"
        cls.other = cls.root / "other"
        cls.other.mkdir()
        (cls.other / "hooks").mkdir()
        (cls.other / "hooks" / "adw_config.py").write_text(SOURCE, encoding="utf-8")
        (cls.other / "hooks" / "merge_hooks.py").write_text(SOURCE, encoding="utf-8")
        cls.lint_script = (
            cls.home
            / ".claude"
            / "skills"
            / "clean-code-principles-python-silen"
            / "scripts"
            / "clean_check.py"
        )
        cls.lint_script.parent.mkdir(parents=True)
        cls.lint_script.write_text(SOURCE, encoding="utf-8")
        cls.config_script = cls.project / "hooks" / "adw_config.py"
        cls.merge_script = cls.project / "hooks" / "merge_hooks.py"

    def session(self):
        identity = self.id() + self.__dict__.get("label", "")
        return "s" + hashlib.sha256(identity.encode()).hexdigest()[:16]

    def outcomes(self, rows):
        return {
            label: self.labeled_bash(label, command, cwd)
            for label, (command, cwd) in rows.items()
        }

    def labeled_bash(self, label, command, cwd=None):
        self.label = label
        return self.bash("project", command, cwd=cwd)

    def test_lint_script_checks_config_as_an_input_from_either_directory(self):
        """A test must verify what the code does for its client, never how it does it."""
        relative_lint = (
            f"python3 {self.lint_script} hooks/adw_config.py hooks/merge_hooks.py"
        )
        rows = {
            "project_one_input": (
                f"python3 {self.lint_script} hooks/adw_config.py",
                self.project,
            ),
            "other_one_input": (
                f"python3 {self.lint_script} hooks/adw_config.py",
                self.other,
            ),
            "project_two_inputs": (relative_lint, self.project),
            "project_after_cd": (
                f"cd {self.project} && {relative_lint} 2>/dev/null",
                self.other,
            ),
            "other_two_inputs": (relative_lint, self.other),
            "other_absolute_inputs": (
                f"python3 {self.lint_script} {self.config_script} {self.merge_script}",
                self.other,
            ),
        }

        outcomes = self.outcomes(rows)

        self.assertEqual(outcomes, dict.fromkeys(rows, PASSED))

    def test_module_tools_may_check_one_or_more_inputs(self):
        """A test must verify what the code does for its client, never how it does it."""
        rows = {
            f"{module}_one_input": (
                f"python3 -m {module} hooks/adw_config.py",
                self.project,
            )
            for module in ("py_compile", "ruff check", "mypy")
        } | {
            f"{module}_two_inputs": (
                f"python3 -m {module} hooks/adw_config.py hooks/merge_hooks.py",
                self.project,
            )
            for module in ("py_compile", "ruff check", "mypy")
        }

        outcomes = self.outcomes(rows)

        self.assertEqual(outcomes, dict.fromkeys(rows, PASSED))

    def test_config_identity_depends_on_script_or_module_position(self):
        """A test must verify what the code does for its client, never how it does it."""
        changing = "tests on"
        sealed_rows = {
            "script_with_suffix": (
                f"python3 hooks/adw_config.py {changing}",
                self.project,
            ),
            "script_without_suffix": (
                f"python3 hooks/adw_config {changing}",
                self.project,
            ),
            "module_short_separate": (
                f"python3 -m adw_config {changing}",
                self.project,
            ),
            "module_long_separate": (
                f"python3 -m lib.adw_config {changing}",
                self.project,
            ),
            "module_short_joined": (f"python3 -madw_config {changing}", self.project),
            "module_long_joined": (
                f"python3 -mlib.adw_config {changing}",
                self.project,
            ),
            "script_rule_change": (
                "python3 hooks/adw_config.py rule comment_shape off",
                self.project,
            ),
            "joined_module_rule_change": (
                "python3 -mlib.adw_config rule comment_shape off",
                self.project,
            ),
        }
        passing_rows = {
            "script_with_module_name": (
                f"python3 hooks/lib.adw_config {changing}",
                self.project,
            ),
            "module_with_script_name": (
                f"python3 -m adw_config.py {changing}",
                self.project,
            ),
        }
        rows = sealed_rows | passing_rows

        outcomes = self.outcomes(rows)

        self.assertEqual(
            outcomes,
            dict.fromkeys(sealed_rows, SEALED) | dict.fromkeys(passing_rows, PASSED),
        )

    def test_python_options_and_wrappers_preserve_target_selection(self):
        """A test must verify what the code does for its client, never how it does it."""
        option_rows = {
            "isolated": "-I",
            "warning": "-W ignore",
            "implementation": "-X dev",
        }
        sealed_rows = (
            {
                label: (f"python3 {option} hooks/adw_config.py tests on", self.project)
                for label, option in option_rows.items()
            }
            | {
                f"env_{label}": (
                    f"env MODE=check python3 {option} hooks/adw_config.py tests on",
                    self.project,
                )
                for label, option in option_rows.items()
            }
            | {
                "module_after_implementation_option": (
                    "python3 -X dev -m lib.adw_config tests on",
                    self.project,
                ),
                "env_module_after_implementation_option": (
                    "env MODE=check python3 -X dev -m lib.adw_config tests on",
                    self.project,
                ),
                "env_joined_module": (
                    "env MODE=check python3 -mlib.adw_config tests on",
                    self.project,
                ),
            }
        )
        wrapped_lint = f"env MODE=check python3 -I {self.lint_script}"
        passing_rows = {
            "wrapped_lint": (
                f"{wrapped_lint} hooks/adw_config.py hooks/merge_hooks.py",
                self.project,
            )
        }
        rows = sealed_rows | passing_rows

        outcomes = self.outcomes(rows)

        self.assertEqual(
            outcomes,
            dict.fromkeys(sealed_rows, SEALED) | dict.fromkeys(passing_rows, PASSED),
        )

    def test_config_status_and_help_depend_on_the_actual_arguments(self):
        """A test must verify what the code does for its client, never how it does it."""
        read_only_arguments = (
            "",
            "status",
            "-h",
            "--help",
            "tests status",
            "tests -h",
            "tests --help",
            "family status",
            "family -h",
            "family --help",
            "prose-languages status",
            "prose-languages -h",
            "prose-languages --help",
            "contract status",
            "contract -h",
            "contract --help",
            "rule status",
            "rule -h",
            "rule --help",
        )
        passing_rows = {
            f"script_{index}": (
                f"python3 hooks/adw_config.py {arguments}".rstrip(),
                self.project,
            )
            for index, arguments in enumerate(read_only_arguments)
        } | {
            f"module_{index}": (
                f"python3 -m lib.adw_config {arguments}".rstrip(),
                self.project,
            )
            for index, arguments in enumerate(read_only_arguments)
        }
        excluded_arguments = tuple(
            f"{subcommand} {flag}"
            for subcommand in ("UserPromptExpansion", "UserPromptSubmit")
            for flag in ("status", "-h", "--help")
        )
        sealed_rows = (
            {
                f"excluded_script_{index}": (
                    f"python3 hooks/adw_config.py {arguments}",
                    self.project,
                )
                for index, arguments in enumerate(excluded_arguments)
            }
            | {
                f"excluded_module_{index}": (
                    f"python3 -m lib.adw_config {arguments}",
                    self.project,
                )
                for index, arguments in enumerate(excluded_arguments)
            }
            | {
                f"excluded_joined_module_{index}": (
                    f"python3 -mlib.adw_config {arguments}",
                    self.project,
                )
                for index, arguments in enumerate(excluded_arguments)
            }
        )
        rows = passing_rows | sealed_rows

        outcomes = self.outcomes(rows)

        self.assertEqual(
            outcomes,
            dict.fromkeys(passing_rows, PASSED) | dict.fromkeys(sealed_rows, SEALED),
        )

    def test_inline_payload_decision_stays_separate_from_script_inputs(self):
        """A test must verify what the code does for its client, never how it does it."""
        rows = {
            "config_payload": ("python3 -c \"value = 'adw_config'\"", self.project),
            "unrelated_payload": ("python3 -c \"value = 'settings'\"", self.project),
        }

        outcomes = self.outcomes(rows)

        self.assertEqual(
            outcomes, {"config_payload": SEALED, "unrelated_payload": PASSED}
        )

    def test_non_python_file_readers_pass(self):
        """A test must verify what the code does for its client, never how it does it."""
        rows = {
            "cat": ("cat hooks/adw_config.py", self.project),
            "sed": ("sed -n '1p' hooks/adw_config.py", self.project),
            "grep": ("grep value hooks/adw_config.py", self.project),
            "ruff": ("ruff check hooks/adw_config.py", self.project),
            "mypy": ("mypy hooks/adw_config.py", self.project),
        }

        outcomes = self.outcomes(rows)

        self.assertEqual(outcomes, dict.fromkeys(rows, PASSED))

    def test_each_chained_command_is_classified_separately(self):
        """A test must verify what the code does for its client, never how it does it."""
        two_input_lint = (
            f"python3 {self.lint_script} hooks/adw_config.py hooks/merge_hooks.py"
        )
        one_input_lint = f"python3 {self.lint_script} hooks/adw_config.py"
        rows = {
            "lint_only": (f"{two_input_lint} && {two_input_lint}", self.project),
            "lint_then_change": (
                f"{one_input_lint} && python3 hooks/adw_config.py tests on",
                self.project,
            ),
        }

        outcomes = self.outcomes(rows)

        self.assertEqual(outcomes, {"lint_only": PASSED, "lint_then_change": SEALED})


if __name__ == "__main__":
    unittest.main()
