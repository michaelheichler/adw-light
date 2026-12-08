import unittest

from fake_repo_home import DENY, PASSED, FakeRepoCase, Repo, loose
from lib import scanner


SEAL = "config_seal"
OPENER = "throat_clearing_opener"
PROJECT = "project"
EXPORT = "export/base"
STATED_ACTIONS = (
    "It skips the marker. It canonicalises names: lowercase, and each run of spaces becomes one dash.\n",
    "It parses the header: the first line holds the version.\n",
)
ANNOUNCING_LEADS = (
    "It boils down to this: the cache is empty.\n",
    "It always means trouble: the cache is empty.\n",
    "It bears repeating: the cache is empty.\n",
    "It should be noted: the cache is empty.\n",
)


def prose_rules(text: str) -> set:
    return {row["rule"] for row in scanner.scan_all("notes.md", text, None)}


class ScratchExportRemoval(FakeRepoCase):
    projects = {
        PROJECT: Repo({"README.md": "Short.\n"}),
        EXPORT: loose({".agent-discipline.json": "{}\n", ".gitignore": "*.log\n"}),
    }

    def hook_environment(self) -> dict:
        return {"TMPDIR": str(self.root)}

    def test_removing_a_temp_export_named_through_tmpdir_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.bash(PROJECT, 'rm -rf "$TMPDIR/export"')

        self.assertEqual(verdict, PASSED)

    def test_removing_a_temp_export_named_through_a_variable_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.bash(PROJECT, 'D="$TMPDIR/export"; rm -rf "$D"')

        self.assertEqual(verdict, PASSED)

    def test_removing_the_export_from_a_working_folder_inside_it_refuses(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.bash(PROJECT, 'rm -rf "$TMPDIR/export"', cwd=self.root / EXPORT)

        self.assertEqual(verdict, (DENY, [SEAL]))

    def test_removing_the_config_copy_itself_refuses(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.bash(PROJECT, 'rm -rf "$TMPDIR/export/base/.agent-discipline.json"')

        self.assertEqual(verdict, (DENY, [SEAL]))


class StatedActionLeads(unittest.TestCase):
    def test_a_lead_that_states_what_it_does_before_a_colon_is_no_throat_clearing(self) -> None:
        """Use a parameterized test for several inputs."""
        for text in STATED_ACTIONS:
            with self.subTest(text=text):
                rules = prose_rules(text)

                self.assertNotIn(OPENER, rules)

    def test_a_lead_that_only_announces_the_point_stays_throat_clearing(self) -> None:
        """Use a parameterized test for several inputs."""
        for text in ANNOUNCING_LEADS:
            with self.subTest(text=text):
                rules = prose_rules(text)

                self.assertIn(OPENER, rules)


if __name__ == "__main__":
    unittest.main()
