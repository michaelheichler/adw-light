import sys
import unittest
from importlib import import_module
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))

declared_tests = import_module("lib.declared_tests")
test_units = import_module("lib.test_units")
principle_citation = import_module("lib.test_rules.principle_citation")
repo_building = import_module("lib.test_rules.repo_building")
tests_policy = import_module("lib.tests_policy")


class FrameworkTableTests(unittest.TestCase):
    def test_declared_test_and_test_unit_tables_are_keyed_by_linguist_name(self):
        """A test must verify what the code does for its client, never how it does it."""
        tables = (declared_tests.PATTERNS, test_units.LANGUAGES)

        keys = tuple(tuple(table) for table in tables)

        self.assertEqual(
            (("Python" in keys[0], "Python" in keys[1]), False),
            ((True, True), any(key.startswith(".") for table in keys for key in table)),
        )

    def test_citation_heads_and_repo_building_languages_are_keyed_by_linguist_name(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        tables = (principle_citation.FRAMEWORK_HEADS, repo_building.LANG)

        keys = tuple(tuple(table) for table in tables)

        self.assertEqual(
            (("Kotlin" in keys[0], "Python" in keys[1]), False),
            ((True, True), any(key.startswith(".") for table in keys for key in table)),
        )

    def test_a_test_file_with_an_unusual_suffix_of_a_known_language_is_still_read_as_tests(
        self,
    ):
        """Feed input, check the return value."""
        source = "def test_widget():\n    assert widget()\n"

        declared = declared_tests.declares_tests("tests/widget.pyw", source)
        units = test_units.extract("tests/widget.pyw", source)

        self.assertEqual(
            (True, ("test_widget",)), (declared, tuple(unit.name for unit in units))
        )

    def test_a_mixed_language_file_is_not_a_document(self):
        """Feed input, check the return value."""
        self.assertFalse(tests_policy.is_document("component.vue"))


if __name__ == "__main__":
    unittest.main()
