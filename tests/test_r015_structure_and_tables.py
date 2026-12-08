import json
import time
import unittest

from fake_repo_home import DENY, FakeRepoCase, Repo, loose
from lib import markup, scanner
from lib.markdown_prose import table_cells


PROJECT = "project"
SCRATCH = "scratch"
PATH_RULE = "hard_coded_path"
SIZE_RULE = "doc_comment_size"
SCAN_SECONDS = 2
BACKTICK = "`"
FENCE = BACKTICK * 3

SPAN_ONLY_HITS = (
    ("Run `the file was written by the job` and stop.\n", "passive_voice"),
    ("Use ``the row was dropped`` today.\n", "passive_voice"),
    ("Use ```the row was dropped``` today.\n", "passive_voice"),
    ("Set `it's not the cache, it's the queue` here.\n", "binary_contrast"),
    ("Print `the system decides` on exit.\n", "false_agency"),
)

HITS_OUTSIDE_A_SPAN = (
    ("Run the file was written by the job and stop.\n", "passive_voice"),
    ("Use the row was dropped today.\n", "passive_voice"),
    ("Set it's not the cache, it's the queue here.\n", "binary_contrast"),
    ("Print the system decides on exit.\n", "false_agency"),
    ("The flag `--force` was removed by the owner.\n", "passive_voice"),
    ("Use `the row was dropped today.\n", "passive_voice"),
)

TABLE_ROWS = (
    ("| a | b |", ["", "a", "b", ""]),
    ("| a \\| b | c |", ["", "a \\| b", "c", ""]),
    ("| `a|b` | c |", ["", "`a|b`", "c", ""]),
    ("| ``x|y`` | z |", ["", "``x|y``", "z", ""]),
    ("| ``a`|b`` | c |", ["", "``a`|b``", "c", ""]),
    ("| `a ``b|c`` | d |", ["", "`a ``b|c``", "d", ""]),
    ("| ` | `` | x |", ["", "` | ``", "x", ""]),
    ("a | `b | c", ["a", "`b", "c"]),
)

LONG_CELL = BACKTICK * 20_000 + "b" * 20_000
CRAFTED_REPLY = "Results below.\n\n| " + LONG_CELL + " | tail |\n"

DOC_PROSE = (
    "The cache holds rows.",
    "Each row has a key.",
    "The key is a string.",
    "Rows expire after a day.",
    "The sweep runs at noon.",
    "Old rows go away.",
)

UNCLOSED_OPENERS = (
    (FENCE,),
    ("~~~~",),
    ("~~~~", "~~~"),
)


def structure_rules(text: str) -> set:
    return {row["rule"] for row in scanner.scan_all("notes.md", text, None)}


def timed_reply_lines(reply: str) -> tuple[bool, bool]:
    started = time.monotonic()
    prose, _numbers = markup.reply_lines(markup.markdown_lines(reply))
    return LONG_CELL in prose.splitlines(), time.monotonic() - started < SCAN_SECONDS


def docstring_module(*lines: str) -> str:
    body = "".join("    " + line + "\n" for line in lines)
    return 'def fill():\n    """Sets the cache.\n\n' + body + '    """\n    return 1\n'


def doc_rules(*lines: str) -> set:
    return {row["rule"] for row in scanner.scan_all("src/cache.py", docstring_module(*lines), None)}


def machine_path() -> str:
    return "/" + "/".join(("Users", "maren", "project", "data.json"))


def heredoc_write(target: str, content: str) -> str:
    return "cat > " + target + " <<'EOF'\n" + content + "EOF\n"


def script_with_machine_path() -> str:
    return "DATA = " + json.dumps(machine_path()) + "\n"


class StructureRulesSkipCodeSpans(unittest.TestCase):
    def test_a_structure_hit_only_inside_a_code_span_gives_no_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, rule in SPAN_ONLY_HITS:
            with self.subTest(text=text):
                rules = structure_rules(text)

                self.assertNotIn(rule, rules)

    def test_the_same_hit_outside_a_closed_span_still_gives_its_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, rule in HITS_OUTSIDE_A_SPAN:
            with self.subTest(text=text):
                rules = structure_rules(text)

                self.assertIn(rule, rules)


class ReplyTableCells(unittest.TestCase):
    def test_table_rows_split_at_pipes_outside_code_spans_and_escapes(self) -> None:
        """Use a parameterized test for several inputs."""
        for row, cells in TABLE_ROWS:
            with self.subTest(row=row):
                split = list(table_cells(row))

                self.assertEqual(split, cells)

    def test_a_reply_row_with_a_long_unclosed_backtick_run_is_split_quickly(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        outcome = timed_reply_lines(CRAFTED_REPLY)

        self.assertEqual(outcome, (True, True))


class TempDirectoryScriptWrites(FakeRepoCase):
    projects = {
        PROJECT: Repo({"README.md": "Short.\n"}),
        SCRATCH: loose({"notes.txt": "Scratch.\n"}),
    }

    def hook_environment(self) -> dict:
        return {"TMPDIR": str(self.root)}

    def path_verdict(self, command: str) -> tuple:
        decision, rules = self.bash(PROJECT, command)
        return decision, PATH_RULE in rules

    def test_a_script_written_after_cd_into_tmpdir_may_hold_a_machine_path(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = 'cd "$TMPDIR/scratch" && ' + heredoc_write("probe.py", script_with_machine_path())

        verdict = self.path_verdict(command)

        self.assertEqual(verdict, (None, False))

    def test_a_script_written_after_cd_into_braced_tmpdir_may_hold_a_machine_path(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = 'cd "${TMPDIR}/scratch" && ' + heredoc_write("probe.py", script_with_machine_path())

        verdict = self.path_verdict(command)

        self.assertEqual(verdict, (None, False))

    def test_the_same_script_written_into_the_project_still_refuses(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        command = heredoc_write("probe.py", script_with_machine_path())

        verdict = self.path_verdict(command)

        self.assertEqual(verdict, (DENY, True))

    def test_a_config_write_after_cd_into_tmpdir_passes_without_a_row(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = 'cd "$TMPDIR/scratch" && ' + heredoc_write(".agent-discipline.json", "{}\n")

        verdict = self.bash(PROJECT, command)

        self.assertEqual(verdict, (None, []))


class DocCommentFences(unittest.TestCase):
    def test_prose_after_an_unclosed_fence_counts_toward_the_size_limit(self) -> None:
        """Use a parameterized test for several inputs."""
        for openers in UNCLOSED_OPENERS:
            with self.subTest(openers=openers):
                rules = doc_rules(openers[0], *DOC_PROSE, *openers[1:])

                self.assertIn(SIZE_RULE, rules)

    def test_a_closed_fence_still_hides_its_lines_from_the_size_limit(self) -> None:
        """Feed input, check the return value."""
        rules = doc_rules(FENCE, *DOC_PROSE, FENCE)

        self.assertNotIn(SIZE_RULE, rules)


if __name__ == "__main__":
    unittest.main()
