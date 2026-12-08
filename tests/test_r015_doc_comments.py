import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

from lib import doc_comments, scanner
from lib.config import resolve_outcome
from in_memory_hook import language_home
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY


BLOCK = "block"
WHAT_ROWS = {"what_comment": BLOCK, "comment_shape": "would_block"}
DOC = "/** Fills every rect with one colour. */"
EXPORTED_FILL = "\nexport function fill() {}\n"
PROSE_LINES = (
    "The canvas keeps one buffer per layer.",
    "Each layer owns a clip rect.",
    "The fill call paints every rect.",
    "Colour values use the sRGB space.",
)
FIFTH_LINE = "The buffer flushes after each frame."
TAG_ONLY_LINES = ("@param {Rect[]} rects", "@returns {void}")
TAG_WITH_DESCRIPTION = "@param rects the rects that the canvas paints"
TUX_LINE = "<?php\n\ninterface Canvas\n{\n    /** @param list<Rect> $rects */\n    public function fill( array $rects, int $rgb ): void;\n}\n"
ATTACHED = {
    "Canvas.php": "<?php\n\nclass Canvas\n{\n    " + DOC + "\n    public function fill(): void {}\n}\n",
    "canvas.js": DOC + EXPORTED_FILL,
    "Canvas.java": "class Canvas {\n    " + DOC + "\n    void fill() {}\n}\n",
    "Canvas.kt": "class Canvas {\n    " + DOC + "\n    fun fill() {}\n}\n",
}
ABOVE_A_STATEMENT = {
    "Canvas.php": "<?php\n\nfunction paint($x) {\n    " + DOC + "\n    $x->fill(1);\n}\n",
    "canvas.js": "function paint(x) {\n  " + DOC + "\n  x.fill(1);\n}\n",
    "Canvas.java": "class Canvas {\n    void paint(Rect x) {\n        " + DOC + "\n        x.fill(1);\n    }\n}\n",
    "Canvas.kt": "class Canvas {\n    fun paint(x: Rect) {\n        " + DOC + "\n        x.fill(1)\n    }\n}\n",
}


def jsdoc(*lines):
    return "/**\n" + "".join(" * " + line + "\n" for line in lines) + " */" + EXPORTED_FILL


def sentence_line(words):
    return "The " + " ".join(["cache"] * (words - 2)) + " grows."


def under_home(home):
    return mock.patch.dict(os.environ, {"HOME": str(home), "PATH": os.environ.get("PATH", "")}, clear=True)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class GrammarDocComments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = language_home()

    def outcomes(self, path, text):
        with under_home(self.home):
            rows = scanner.scan_all(path, text, None)
        return {row["rule"]: resolve_outcome(row).value for row in rows}

    def blocking(self, path, text):
        return sorted(rule for rule, outcome in self.outcomes(path, text).items() if outcome == BLOCK)

    def doc_lines(self, text):
        with under_home(self.home):
            blocks = doc_comments.attached_docs("canvas.js", text)
        return tuple(block.line for block in blocks)

    def test_tag_only_doc_above_an_interface_method_passes(self):
        """Feed input, check the return value."""
        self.assertEqual(self.outcomes("Canvas.php", TUX_LINE), {})

    def test_tag_only_var_doc_above_an_assignment_passes(self):
        """Feed input, check the return value."""
        content = "<?php\n\nfunction make_one() {\n    /** @var Foo $x */\n    $x = make();\n    return $x;\n}\n"

        self.assertEqual(self.outcomes("Canvas.php", content), {})

    def test_return_tag_with_a_description_above_a_statement_is_a_what_comment(self):
        """Feed input, check the return value."""
        content = "<?php\n\nfunction paint($x) {\n    /** @return the list of rects */\n    $x->fill(1);\n}\n"

        self.assertEqual(self.outcomes("Canvas.php", content), WHAT_ROWS)

    def test_python_tag_line_comment_passes(self):
        """Feed input, check the return value."""
        self.assertEqual(self.outcomes("canvas.py", "def fill(x):\n    # @param x\n    return x\n"), {})

    def test_attached_doc_prose_passes_the_one_line_rules_in_four_languages(self):
        """Use a parameterized test for several inputs."""
        verdicts = {path: self.outcomes(path, content) for path, content in ATTACHED.items()}

        self.assertEqual(verdicts, dict.fromkeys(ATTACHED, {}))

    def test_the_same_doc_above_a_statement_is_a_what_comment_in_four_languages(self):
        """Use a parameterized test for several inputs."""
        verdicts = {path: self.outcomes(path, content) for path, content in ABOVE_A_STATEMENT.items()}

        self.assertEqual(verdicts, dict.fromkeys(ABOVE_A_STATEMENT, WHAT_ROWS))

    def test_two_star_and_three_slash_markers_open_a_doc(self):
        """Use a parameterized test for several inputs."""
        markers = ("/** Fills every rect. */", "/// Fills every rect.")

        self.assertEqual([self.doc_lines(marker + EXPORTED_FILL) for marker in markers], [(1,), (1,)])

    def test_four_slashes_and_an_empty_block_open_no_doc(self):
        """Use a parameterized test for several inputs."""
        markers = ("//// Fills every rect.", "/**/")

        self.assertEqual([self.doc_lines(marker + EXPORTED_FILL) for marker in markers], [(), ()])

    def test_four_slash_text_above_a_function_is_a_what_comment(self):
        """Feed input, check the return value."""
        self.assertEqual(self.outcomes("canvas.js", "//// Fills every rect with one colour." + EXPORTED_FILL), WHAT_ROWS)

    def test_rust_doc_line_above_a_public_function_passes(self):
        """Feed input, check the return value."""
        self.assertEqual(self.outcomes("loader.rs", "/// This function loads the file.\npub fn load() {}\n"), {})

    def test_csharp_doc_run_with_a_summary_tag_passes(self):
        """Feed input, check the return value."""
        content = "class Canvas\n{\n    /// <summary>\n    /// Fills every rect with one colour.\n    /// </summary>\n    public void Fill() {}\n}\n"

        self.assertEqual(self.outcomes("Canvas.cs", content), {})

    def test_doc_with_four_prose_lines_fits_the_size_limit(self):
        """Feed input, check the return value."""
        self.assertEqual(self.blocking("canvas.js", jsdoc(*PROSE_LINES)), [])

    def test_doc_with_five_prose_lines_is_over_the_size_limit(self):
        """Feed input, check the return value."""
        self.assertEqual(self.blocking("canvas.js", jsdoc(*PROSE_LINES, FIFTH_LINE)), ["doc_comment_size"])

    def test_doc_with_one_hundred_words_fits_the_size_limit(self):
        """Feed input, check the return value."""
        content = jsdoc(*[sentence_line(25)] * 4)

        self.assertEqual(self.blocking("canvas.js", content), [])

    def test_doc_with_one_hundred_and_one_words_is_over_the_size_limit(self):
        """Feed input, check the return value."""
        content = jsdoc(*[sentence_line(25)] * 3, sentence_line(25) + " Done.")

        self.assertEqual(self.blocking("canvas.js", content), ["doc_comment_size"])

    def test_tag_only_lines_do_not_count_toward_the_size_limit(self):
        """Feed input, check the return value."""
        self.assertEqual(self.blocking("canvas.js", jsdoc(*PROSE_LINES, *TAG_ONLY_LINES)), [])

    def test_a_tag_line_with_a_description_counts_toward_the_size_limit(self):
        """Feed input, check the return value."""
        self.assertEqual(self.blocking("canvas.js", jsdoc(*PROSE_LINES, TAG_WITH_DESCRIPTION)), ["doc_comment_size"])


class DocCommentsWithoutTheGrammar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.home = Path(workspace.name) / "home"
        (cls.home / ".adw-lite" / "install").mkdir(parents=True)
        (cls.home / ".adw-lite" / "cache" / "grammars").mkdir(parents=True)

    def test_attached_doc_keeps_the_what_comment_rows_when_the_grammar_is_missing(self):
        """Feed input, check the return value."""
        with under_home(self.home):
            rows = scanner.scan_all("canvas.js", DOC + EXPORTED_FILL, None)

        self.assertEqual({row["rule"]: resolve_outcome(row).value for row in rows}, WHAT_ROWS)


if __name__ == "__main__":
    unittest.main()
