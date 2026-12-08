import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

from lib import scanner
from lib.config import resolve_outcome
from in_memory_hook import language_home
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY


BLOCK = "block"
MODULE = "loader.py"
WHAT_COMMENT = "def show(paths):\n    # loop over the paths\n    for path in paths:\n        print(path)\n"
WHY_COMMENT = "def ordered(paths):\n    # Sorted because the cache expects a stable order.\n    return sorted(paths)\n"
ONE_LINE_DOCSTRING = 'def load():\n    """Load the path."""\n    return 1\n'
NARRATING_DOCSTRING = (
    'def load():\n    """Load the path.\n\n    It reads the file.\n    It parses the lines.\n'
    '    It strips the blanks.\n    It splits the fields.\n    It returns the rows.\n    """\n    return 1\n'
)
SECTIONED_DOCSTRING = (
    'def load(path):\n    """Load the rows from the path.\n\n    The loader reads the file once.\n\n'
    '    Args:\n        path: the file to read.\n\n    {header}\n        the parsed rows.\n    """\n    return path\n'
)


def under_home(home):
    return mock.patch.dict(os.environ, {"HOME": str(home), "PATH": os.environ.get("PATH", "")}, clear=True)


def blocking_under(home, text):
    with under_home(home):
        rows = scanner.scan_all(MODULE, text, None)
    return sorted({row["rule"] for row in rows if resolve_outcome(row).value == BLOCK})


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class PythonCommentsWithTheGrammar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = language_home()

    def test_a_comment_that_narrates_the_loop_is_a_what_comment(self):
        """Feed input, check the return value."""
        self.assertEqual(blocking_under(self.home, WHAT_COMMENT), ["what_comment"])

    def test_a_comment_that_gives_the_reason_passes(self):
        """Feed input, check the return value."""
        self.assertEqual(blocking_under(self.home, WHY_COMMENT), [])

    def test_a_one_line_docstring_passes(self):
        """Feed input, check the return value."""
        self.assertEqual(blocking_under(self.home, ONE_LINE_DOCSTRING), [])

    def test_a_docstring_with_six_prose_lines_is_over_the_size_limit(self):
        """Feed input, check the return value."""
        self.assertEqual(blocking_under(self.home, NARRATING_DOCSTRING), ["doc_comment_size"])

    def test_section_headers_do_not_count_toward_the_size_limit(self):
        """Feed input, check the return value."""
        content = SECTIONED_DOCSTRING.format(header="Returns:")

        self.assertEqual(blocking_under(self.home, content), [])

    def test_a_prose_line_in_place_of_a_section_header_counts_toward_the_size_limit(self):
        """Feed input, check the return value."""
        content = SECTIONED_DOCSTRING.format(header="It gives back the rows.")

        self.assertEqual(blocking_under(self.home, content), ["doc_comment_size"])


class PythonDocstringsWithoutTheGrammar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.home = Path(workspace.name) / "home"
        (cls.home / ".adw-lite" / "install").mkdir(parents=True)
        (cls.home / ".adw-lite" / "cache" / "grammars").mkdir(parents=True)

    def test_a_narrating_docstring_keeps_the_old_docstring_rules(self):
        """Feed input, check the return value."""
        self.assertEqual(blocking_under(self.home, NARRATING_DOCSTRING), ["docstring_narration", "what_docstring"])


if __name__ == "__main__":
    unittest.main()
