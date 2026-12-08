import os
import unittest
from contextlib import AbstractContextManager
from pathlib import Path
from unittest import mock

from in_memory_hook import LIBRARY_NEEDED, LIBRARY_READY, language_home
from lib import doc_prose, markup, punctuation_scan, scanner
from lib.config import resolve_outcome
from lib.doc_comments import DocBlock, DocKind
from lib.doc_conventions import code_names, unresolved_links
from lib.tag_lines import LineClass, TagLine, classify_tag_line, comment_body_lines


BLOCK = "block"
CONTRACTION = "It doesn't change the cache."
PROGRESSIVE = "The cache is growing per call."
SINGLE_DELIMITER_DOCSTRINGS = (
    ('"' + CONTRACTION + '"', "doc_contraction"),
    ("'" + PROGRESSIVE + "'", "doc_progressive_tense"),
    ('r"' + CONTRACTION + '"', "doc_contraction"),
    ('b"' + CONTRACTION + '"', "doc_contraction"),
    ('f"' + CONTRACTION + '"', "doc_contraction"),
    ('u"' + CONTRACTION + '"', "doc_contraction"),
    ('Rb"' + CONTRACTION + '"', "doc_contraction"),
    ('"""' + CONTRACTION + '"""', "doc_contraction"),
)
CASEFIX_COMMENT = "# '\\u0345': 'ιι'"
TAG_DESCRIPTIONS = (
    ("@param $rows {}", CONTRACTION),
    ("<summary>{}</summary>", CONTRACTION),
    ("@return {}", "The result."),
    ("@return {}", "Returns the sum of all rect areas"),
    ("@deprecated {}", "Use add() instead"),
)
STRUCTURAL_TAG_LINES = (
    "@param list<Rect> $rects",
    "@return array<string, int>",
    "@throws \\RuntimeException",
    "@param {Rect[]} rects",
    "@see Foo::bar()",
    "@extends Collection<int, Rect>",
    "@throws RuntimeException",
    "@throws Exception",
    "@author Jane Doe",
    "</summary>",
    "</p>",
)
PROSE_LINES = (
    "The canvas keeps one buffer per layer.",
    "Each layer owns a clip rect.",
    "The fill call paints every rect.",
    "Colour values use the sRGB space.",
)
FIFTH_LINE = "The buffer flushes after each frame."
SOFT_BREAK_DOCS = (
    (("The cache is", "growing per call."), [("doc_progressive_tense", 2)]),
    (("The loader has", "loaded the cache."), [("doc_present_perfect", 2)]),
    (("The cache is", "", "growing per call."), []),
    (("@param rows the cache is", "growing per call."), [("doc_progressive_tense", 2)]),
)
MASKS = {
    "english_hidden": markup.HTML_HIDDEN_BLOCKS,
    "doc_code": doc_prose.HTML_CODE_BLOCKS,
    "punctuation_code": punctuation_scan.HTML_CODE_BLOCKS,
    "punctuation_script_style": punctuation_scan.HTML_SCRIPT_STYLE_BLOCKS,
}
MASK_TABLE = (
    ("a <code>x</code> b", ("a # b", "a # b", "a # b", "a <code>x</code> b")),
    ("a <CODE>x</Code> b", ("a # b", "a # b", "a # b", "a <CODE>x</Code> b")),
    ("a <code>x</code > b", ("a # b", "a # b", "a <code>x</code > b", "a <code>x</code > b")),
    ("a <code>x</code\n> b", ("a # b", "a # b", "a <code>x</code\n> b", "a <code>x</code\n> b")),
    ("a <codex>x</codex> b", ("a <codex>x</codex> b",) * 4),
    ("a <code-x>y</code-x> b", ("a <code-x>y</code-x> b",) * 4),
    ("a <code><code>x</code></code> b", ("a #</code> b",) * 3 + ("a <code><code>x</code></code> b",)),
    ('a <pre class="k">x\ny</pre> b', ("a # b",) * 3 + ('a <pre class="k">x\ny</pre> b',)),
    ("a <script>x</script> b", ("a # b", "a <script>x</script> b", "a <script>x</script> b", "a # b")),
    ("a <style>x</STYLE> b", ("a # b", "a <style>x</STYLE> b", "a <style>x</STYLE> b", "a # b")),
    ("a <!-- x --> b", ("a # b",) + ("a <!-- x --> b",) * 3),
    ("a <code x b", ("a <code x b",) * 4),
    ("a <code x</code> b", ("a <code x</code> b",) * 4),
    ("a <code>x b", ("a <code>x b",) * 4),
    ("a <!-- x b", ("a <!-- x b",) * 4),
)
FILL_CODE = "function fill() {}"
REFERENCE_RESOLUTION = (
    ("[a.b]", "x.a.b.y", []),
    ("[a.b.c]", "a.b + b.c", ["[a.b.c]"]),
    ("[a]", "xa", ["[a]"]),
    ("[a]", "x.a", []),
)


def under_home(home: Path) -> AbstractContextManager[object]:
    return mock.patch.dict(os.environ, {"HOME": str(home), "PATH": os.environ.get("PATH", "")}, clear=True)


def python_function(docstring: str) -> str:
    return "def fill():\n    " + docstring + "\n    return 1\n"


def jsdoc(*lines: str) -> str:
    return "/**\n" + "".join(" * " + line + "\n" for line in lines) + " */\nexport function fill() {}\n"


def csharp_doc(*lines: str) -> str:
    return "class Canvas\n{\n" + "".join("    /// " + line + "\n" for line in lines) + "    public void Fill() {}\n}\n"


def block_comment(text: str) -> DocBlock:
    return DocBlock(DocKind.COMMENT, start=0, end=len(text), line=1, end_line=text.count("\n") + 1, text=text)


def as_hash(_block: str) -> str:
    return "#"


def missing_references(doc: str, code: str) -> list[tuple[int, str]]:
    rows = unresolved_links(block_comment(doc), code_names(code))
    return [(row["line"], row["snippet"]) for row in rows]


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class DocRowsThroughTheScanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = language_home()

    def rows(self, path: str, text: str) -> list[tuple[str, int]]:
        with under_home(self.home):
            found = scanner.scan_all(path, text, None)
        return sorted((row["rule"], row["line"]) for row in found)

    def doc_rows(self, path: str, text: str) -> list[tuple[str, int]]:
        return [row for row in self.rows(path, text) if row[0].startswith("doc_")]

    def blocking(self, path: str, text: str) -> list[str]:
        with under_home(self.home):
            found = scanner.scan_all(path, text, None)
        return sorted(row["rule"] for row in found if resolve_outcome(row).value == BLOCK)

    def test_a_single_delimiter_docstring_gives_the_doc_row_like_its_triple_quoted_twin(self) -> None:
        """Use a parameterized test for several inputs."""
        for docstring, rule in SINGLE_DELIMITER_DOCSTRINGS:
            with self.subTest(docstring=docstring):
                rows = self.doc_rows("cache.py", python_function(docstring))

                self.assertEqual(rows, [(rule, 2)])

    def test_a_plain_comment_framed_in_quotes_keeps_its_comment_rows(self) -> None:
        """Feed input, check the return value."""
        rows = self.rows("cache.py", "def fill():\n    " + CASEFIX_COMMENT + "\n    return 1\n")

        self.assertEqual(rows, [("comment_shape", 2), ("what_comment", 2)])

    def test_a_contraction_in_a_jsdoc_param_description_gives_a_doc_row(self) -> None:
        """Feed input, check the return value."""
        rows = self.doc_rows("canvas.js", jsdoc("@param $rows " + CONTRACTION))

        self.assertEqual(rows, [("doc_contraction", 2)])

    def test_a_contraction_in_a_csharp_summary_gives_a_doc_row(self) -> None:
        """Feed input, check the return value."""
        rows = self.doc_rows("Canvas.cs", csharp_doc("<summary>" + CONTRACTION + "</summary>"))

        self.assertEqual(rows, [("doc_contraction", 3)])

    def test_a_csharp_summary_with_four_prose_lines_fits_the_size_limit(self) -> None:
        """Feed input, check the return value."""
        blocking = self.blocking("Canvas.cs", csharp_doc("<summary>", *PROSE_LINES, "</summary>"))

        self.assertEqual(blocking, [])

    def test_a_csharp_summary_with_five_prose_lines_is_over_the_size_limit(self) -> None:
        """Feed input, check the return value."""
        content = csharp_doc("<summary>", *PROSE_LINES, FIFTH_LINE, "</summary>")

        self.assertEqual(self.blocking("Canvas.cs", content), ["doc_comment_size"])

    def test_tense_rows_read_across_a_soft_break_but_not_across_a_blank_line(self) -> None:
        """Use a parameterized test for several inputs."""
        for lines, expected in SOFT_BREAK_DOCS:
            with self.subTest(lines=lines):
                rows = self.doc_rows("canvas.js", jsdoc(*lines))

                self.assertEqual(rows, expected)

    def test_markdown_tense_rows_stay_on_one_line(self) -> None:
        """Feed input, check the return value."""
        rows = self.rows("notes.md", "The cache is\ngrowing per call.\n")

        self.assertEqual(rows, [])


class TagLineClasses(unittest.TestCase):
    def test_a_tag_description_keeps_its_capitalized_first_word(self) -> None:
        """Use a parameterized test for several inputs."""
        for shape, description in TAG_DESCRIPTIONS:
            with self.subTest(shape=shape, description=description):
                tag_line = classify_tag_line(shape.format(description))

                self.assertEqual(tag_line, TagLine(LineClass.TAG_WITH_PROSE, description))

    def test_structural_tags_and_bare_closing_tags_stay_tag_only(self) -> None:
        """Use a parameterized test for several inputs."""
        for line in STRUCTURAL_TAG_LINES:
            with self.subTest(line=line):
                tag_line = classify_tag_line(line)

                self.assertEqual(tag_line, TagLine(LineClass.TAG_ONLY, ""))

    def test_a_docstring_without_a_closing_delimiter_keeps_its_text(self) -> None:
        """Feed input, check the return value."""
        docstring = '"' + CONTRACTION

        self.assertEqual(comment_body_lines(docstring, docstring=True), [docstring])


class HtmlBlockMasks(unittest.TestCase):
    def test_each_mask_hides_only_its_closed_blocks(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, expected in MASK_TABLE:
            with self.subTest(text=text):
                masked = tuple(markup.replace_html_blocks(text, pattern, as_hash) for pattern in MASKS.values())

                self.assertEqual(masked, expected)

    def test_a_doc_view_keeps_the_line_count_of_a_masked_code_block(self) -> None:
        """Feed input, check the return value."""
        view = doc_prose.doc_prose_view(block_comment("/** a <code>x\ny</code> b */"))

        self.assertEqual(view, "a \n b")

    def test_a_doc_full_of_unclosed_code_openers_keeps_its_text(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        openers = "<code" * 64000

        view = doc_prose.doc_prose_view(block_comment("/** " + openers + " */"))

        self.assertEqual(view, openers)


class UnresolvedDocReferences(unittest.TestCase):
    def test_a_missing_name_twice_on_one_line_gives_one_row(self) -> None:
        """Feed input, check the return value."""
        rows = missing_references("/** See [Missing] and [Missing]. */", FILL_CODE)

        self.assertEqual(rows, [(1, "[Missing]")])

    def test_a_missing_name_on_two_lines_gives_a_row_per_line(self) -> None:
        """Feed input, check the return value."""
        rows = missing_references("/**\n * See [Missing].\n * See [Missing].\n */", FILL_CODE)

        self.assertEqual(rows, [(2, "[Missing]"), (3, "[Missing]")])

    def test_distinct_missing_names_on_one_line_each_give_a_row(self) -> None:
        """Feed input, check the return value."""
        rows = missing_references("/** See [fill] and [Missing] and [Missing] and [Other.name]. */", FILL_CODE)

        self.assertEqual(rows, [(1, "[Missing]"), (1, "[Other.name]")])

    def test_a_reference_resolves_only_against_a_whole_name_or_dotted_chain(self) -> None:
        """Use a parameterized test for several inputs."""
        for reference, code, expected in REFERENCE_RESOLUTION:
            with self.subTest(reference=reference, code=code):
                snippets = [snippet for _line, snippet in missing_references("/** See " + reference + ". */", code)]

                self.assertEqual(snippets, expected)


if __name__ == "__main__":
    unittest.main()
