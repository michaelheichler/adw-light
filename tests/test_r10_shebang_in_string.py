import os
import unittest
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase
from lib.scanner import scan_all
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY

SYSTEM_PATH_RULE = "hard_coded_system_path"


def shebang_line(runtime):
    separator = "/"
    return "#!" + separator + separator.join(("usr", "bin", "env")) + " " + runtime


def system_path_rules(path, text):
    return [
        row["rule"] for row in scan_all(path, text) if row["rule"] == SYSTEM_PATH_RULE
    ]


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class ShebangPathScanningTests(InMemoryHookCase):
    home: Path
    language = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        environment = mock.patch.dict(os.environ, {"HOME": str(cls.home)})
        environment.start()
        cls.addClassCleanup(environment.stop)

    def test_shebang_inside_a_test_file_string_gives_no_system_path_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        source = 'SCRIPT = """' + shebang_line("python3") + '\nprint("ready")\n"""\n'

        rules = system_path_rules("tests/test_generated.py", source)

        self.assertEqual(rules, [])

    def test_shebang_inside_a_non_test_file_string_gives_the_observe_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        source = 'SCRIPT = """' + shebang_line("python3") + '\nprint("ready")\n"""\n'

        rules = system_path_rules("src/generated.py", source)

        self.assertEqual(rules, [SYSTEM_PATH_RULE])

    def test_shebang_in_a_real_script_still_gives_the_observe_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        source = shebang_line("node") + '\nconsole.log("ready")\n'

        rules = system_path_rules("scripts/generated.js", source)

        self.assertEqual(rules, [SYSTEM_PATH_RULE])


if __name__ == "__main__":
    unittest.main()
