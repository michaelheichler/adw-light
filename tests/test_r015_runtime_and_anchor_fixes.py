import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple
from unittest import mock

from in_memory_hook import NO_REPOSITORY, decision_of
from adw_light import run_hook
from fake_repo_home import DENY, FakeRepoCase, Repo, loose
from lib import first_run, scanner
from lib.markdown_prose import TABLE_SOURCE_CELL
from t19_language_home import BUNDLE, GRAMMARS, LIBRARY_NEEDED, LIBRARY_READY, VENV


GO_SOURCE = "package main\n\nfunc main() {\n\t// Now we loop over all items here\n}\n"
COMMENT_BLOCKS = ("narration_comment", "what_comment")
PENDING = "download_pending"
FAILED = "download_failed"
UNCHECKED = "comments_unchecked"
OBSERVED = "would_block"
EMPTY_CACHE = "empty_cache"
FAILED_SETUP = "failed_setup"
FILE_CACHE = "file_cache"
CACHED = "cached"
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"

CELL_ANSWERS = (
    ("src/app.py", True),
    ("~/x", True),
    ("a/~", False),
    ("a/", False),
    ("//", True),
    ("file.py:12", True),
    ("file.py:12:3", True),
    ("a/b:1", True),
    ("a/b:1:2", False),
    ("`code`", True),
    ("``x``", True),
    ("``a`b``", False),
    ("`open", False),
    ("plain", False),
    ("two words", False),
    ("a/b!", False),
)
CRAFTED_CELL = "a/" * 500_000 + "!"

MARKER = "craftsman" + "-ignore"
MARKER_RULE = "suppression_escape_hatch"
SPAN_ONLY_MARKERS = (
    f"Name `{MARKER}` here.\n",
    f"Name ``{MARKER}: PY001`` here.\n",
)
MARKDOWN_MARKERS_OUTSIDE_A_SPAN = (
    (f"Add {MARKER} here.\n", (1,)),
    (f"Use `x` then {MARKER} here.\n", (1,)),
    (f"Open `{MARKER} here.\n", (1,)),
    (f"Text.\n\n```python\nvalue = 1  # {MARKER}\n```\n", (4,)),
)
NON_MARKDOWN_MARKERS = (
    ("app.py", f"value = 1  # {MARKER}\n"),
    ("app.py", f"value = 1  # `{MARKER}`\n"),
    ("app.js", f"const help = `{MARKER}`;\n"),
    ("notes.txt", f"Name `{MARKER}` here.\n"),
)

PROJECT = "project"
SCRATCH = "scratch"
SEAL = "config_seal"
GATE = "test_write_gate"
STATE_RULE = "state_mutation"
INSTALL_RULE = "watcher_install_surface"
CONFIG = ".agent-discipline.json"
UNIT_TEST = "import unittest\n\n\nclass Sums(unittest.TestCase):\n    def test_sum(self) -> None:\n        self.assertEqual(sum([1, 2]), 3)\n"
TEMP_CD = 'cd "$TMPDIR/scratch" && '
TMPDIR_REBINDS = (
    'TMPDIR=. cd "$TMPDIR/scratch" && ',
    'cd "$TMPDIR/scratch" && export TMPDIR=. && ',
    'read TMPDIR < /dev/null; cd "$TMPDIR/scratch" && ',
    'eval true; cd "$TMPDIR/scratch" && ',
)
UNTRUSTED_LANDINGS = ('cd "$TMPDIR/none" && ', 'cd "$TMPDIR/.." && ')


class ScanOutcome(NamedTuple):
    starts: int
    decision: str | None
    blocked: tuple[str, ...]
    notes: tuple[str, ...]
    reasons: tuple[str, ...]


class HomeLayout(NamedTuple):
    cache: str = "folder"
    grammars: bool = False
    record: dict | None = None


def adw_home(home: Path, layout: HomeLayout = HomeLayout()) -> Path:
    cache, grammars, record = layout
    adw = home / ".adw-lite"
    (adw / "install").mkdir(parents=True)
    (adw / "install" / "venv").symlink_to(VENV, target_is_directory=True)
    (adw / "cache").mkdir()
    if cache == "folder":
        (adw / "cache" / "grammars").mkdir()
    if cache == "file":
        (adw / "cache" / "grammars").write_text("not a folder\n", encoding="utf-8")
    if grammars:
        (adw / "cache" / "grammars" / BUNDLE).symlink_to(GRAMMARS / BUNDLE, target_is_directory=True)
    if record is not None:
        (adw / "install" / "setup.json").write_text(json.dumps(record), encoding="utf-8")
    return home


def setup_record(requested: list[str], fetched: list[str]) -> dict:
    return {"status": "ready", "version": PYTHON_VERSION, "requested": list(requested), "fetched": list(fetched)}


def finished_run(command: list[str], **_options: object) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(command, 1 if command[-2] == "rust" else 0)


def ledger_summary(rows: list[dict]) -> tuple[tuple[str, ...], ...]:
    blocked = tuple(sorted({row["rule"] for row in rows if row.get("outcome") == "block"}))
    notes = tuple(row["outcome"] for row in rows if row.get("rule") == UNCHECKED)
    reasons = tuple(sorted({row["reason"] for row in rows if row.get("event") == "reduced_precision"}))
    return blocked, notes, reasons


def marker_lines(path: str, text: str) -> tuple[int, ...]:
    return tuple(sorted(row["line"] for row in scanner.scan_all(path, text, None) if row["rule"] == MARKER_RULE))


def heredoc_write(target: str, content: str) -> str:
    return "cat > " + target + " <<'EOF'\n" + content + "EOF\n"


def python_heredoc(statement: str) -> str:
    return "python3 - <<'EOF'\n" + statement + "\nEOF\n"


def python_inline(statement: str, *arguments: str) -> str:
    return " ".join(("python3 -c " + json.dumps(statement), *arguments))


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class GrammarLookupDuringAScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.state = cls.root / "state"
        cls.work = cls.root / "work"
        cls.work.mkdir()
        cls.homes = {
            EMPTY_CACHE: adw_home(cls.root / EMPTY_CACHE),
            FAILED_SETUP: adw_home(cls.root / FAILED_SETUP, HomeLayout(record=setup_record(["go"], []))),
            FILE_CACHE: adw_home(cls.root / FILE_CACHE, HomeLayout(cache="file")),
            CACHED: adw_home(cls.root / CACHED, HomeLayout(grammars=True)),
        }

    def go_write(self, home_name: str) -> ScanOutcome:
        session = "s" + hashlib.sha256((self.id() + home_name).encode()).hexdigest()[:16]
        path = self.work / (session + ".go")
        body = {"session_id": session, "hook_event_name": "PreToolUse", "cwd": str(self.work), "tool_name": "Write",
                "tool_input": {"file_path": str(path), "content": GO_SOURCE}}
        environment = {"HOME": str(self.homes[home_name]), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as popen:
            response = run_hook("PreToolUse", body, state_dir=self.state, git_view=NO_REPOSITORY)
        return ScanOutcome(popen.call_count, decision_of(response), *ledger_summary(self.ledger_rows(session, path)))

    def ledger_rows(self, session: str, path: Path) -> list[dict]:
        lines = (self.state / "ledger" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        rows = (json.loads(line) for line in lines if line.strip())
        return [row for row in rows if row.get("session_id", session) == session and row.get("path") == str(path)]

    def test_a_scan_with_an_empty_grammar_cache_downloads_nothing_and_notes_the_unchecked_comments(self) -> None:
        """Feed input, check the return value."""
        outcome = self.go_write(EMPTY_CACHE)

        self.assertEqual(outcome, ScanOutcome(0, None, (), (OBSERVED,), (PENDING,)))

    def test_a_grammar_that_can_never_arrive_falls_back_to_the_lexer_and_keeps_the_comment_rows(self) -> None:
        """Use a parameterized test for several inputs."""
        for home_name in (FAILED_SETUP, FILE_CACHE):
            with self.subTest(home=home_name):
                outcome = self.go_write(home_name)

                self.assertEqual((outcome.starts, outcome.decision, outcome.blocked, outcome.reasons),
                                 (0, DENY, COMMENT_BLOCKS, (FAILED,)))

    def test_a_cached_grammar_parses_precisely_without_starting_a_process(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        outcome = self.go_write(CACHED)

        self.assertEqual(outcome, ScanOutcome(0, DENY, COMMENT_BLOCKS, (), ()))

    def test_the_setup_job_runs_the_fetcher_once_per_wanted_grammar_and_keeps_the_ones_that_arrived(self) -> None:
        """Mock those, and only at the outermost edge of your code."""
        home = self.homes[EMPTY_CACHE]
        environment = {"HOME": str(home), "PATH": os.environ.get("PATH", "")}
        cache = str(home / ".adw-lite" / "cache" / "grammars")

        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(first_run.subprocess, "run", side_effect=finished_run) as run:
            fetched = first_run.fetch_grammars({"version": PYTHON_VERSION}, ("go", "rust"))

        self.assertEqual((fetched, [tuple(call.args[0][-3:-1]) for call in run.call_args_list]),
                         (["go"], [(cache, "go"), (cache, "rust")]))


class TableSourceCells(unittest.TestCase):
    def test_a_cell_counts_as_source_only_when_it_holds_code_a_path_or_a_file_location(self) -> None:
        """Compute expected values independently."""
        for cell, expected in CELL_ANSWERS:
            with self.subTest(cell=cell):
                matched = TABLE_SOURCE_CELL.fullmatch(cell) is not None

                self.assertEqual(matched, expected)

    def test_a_megabyte_cell_of_path_pieces_with_a_bad_tail_is_not_a_source_cell(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        match = TABLE_SOURCE_CELL.fullmatch(CRAFTED_CELL)

        self.assertIsNone(match)


class SuppressionMarkerInCodeSpans(unittest.TestCase):
    def test_a_marker_only_inside_a_markdown_code_span_gives_no_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text in SPAN_ONLY_MARKERS:
            with self.subTest(text=text):
                lines = marker_lines("notes.md", text)

                self.assertEqual(lines, ())

    def test_a_markdown_marker_outside_a_closed_span_still_gives_its_row(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, expected in MARKDOWN_MARKERS_OUTSIDE_A_SPAN:
            with self.subTest(text=text):
                lines = marker_lines("notes.md", text)

                self.assertEqual(lines, expected)

    def test_code_and_plain_text_files_still_flag_a_marker_inside_backticks(self) -> None:
        """Use a parameterized test for several inputs."""
        for path, text in NON_MARKDOWN_MARKERS:
            with self.subTest(path=path, text=text):
                lines = marker_lines(path, text)

                self.assertEqual(lines, (1,))


class SessionPerCommand(FakeRepoCase):
    command = ""

    def session(self) -> str:
        return "s" + hashlib.sha256((self.id() + self.command).encode()).hexdigest()[:16]

    def verdict(self, command: str) -> tuple:
        self.command = command
        decision, rules = self.bash(PROJECT, command)
        return decision, tuple(rules)

    def report_snippets(self, rule: str) -> tuple[str, ...]:
        reports = sorted((self.state / "reports").glob(self.session() + "-*.json"))
        rows = (row for report in reports for row in json.loads(report.read_text(encoding="utf-8")))
        return tuple(sorted(row["snippet"] for row in rows if row["rule"] == rule))


class TempFolderCdAnchors(SessionPerCommand):
    projects = {
        PROJECT: Repo({"README.md": "Short.\n", "sub/notes.txt": "Notes.\n"}),
        SCRATCH: loose({"notes.txt": "Scratch.\n"}),
    }

    def hook_environment(self) -> dict:
        return {"TMPDIR": str(self.root)}

    def test_a_config_write_after_cd_into_the_temp_folder_passes_like_its_absolute_spelling(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        for command in (TEMP_CD + heredoc_write(CONFIG, "{}\n"), heredoc_write('"$TMPDIR/scratch/' + CONFIG + '"', "{}\n")):
            with self.subTest(command=command):
                verdict = self.verdict(command)

                self.assertEqual(verdict, (None, ()))

    def test_a_test_file_written_after_cd_into_the_temp_folder_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.verdict(TEMP_CD + heredoc_write("probe_protected.py", UNIT_TEST))

        self.assertEqual(verdict, (None, ()))

    def test_a_rebound_tmpdir_keeps_the_config_write_denied(self) -> None:
        """Use a parameterized test for several inputs."""
        for prefix in TMPDIR_REBINDS:
            with self.subTest(prefix=prefix):
                decision, rules = self.verdict(prefix + heredoc_write(CONFIG, "{}\n"))

                self.assertEqual((decision, SEAL in rules), (DENY, True))

    def test_a_rebound_tmpdir_keeps_the_test_file_gated(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.verdict(TMPDIR_REBINDS[0] + heredoc_write("probe_protected.py", UNIT_TEST))

        self.assertEqual(verdict, (DENY, (GATE,)))

    def test_a_missing_or_escaping_temp_landing_keeps_the_config_write_denied(self) -> None:
        """Use a parameterized test for several inputs."""
        for prefix in UNTRUSTED_LANDINGS:
            with self.subTest(prefix=prefix):
                decision, rules = self.verdict(prefix + heredoc_write(CONFIG, "{}\n"))

                self.assertEqual((decision, SEAL in rules), (DENY, True))

    def test_a_project_config_write_is_sealed_at_the_folder_the_shell_lands_in(self) -> None:
        """Use a parameterized test for several inputs."""
        for prefix, folder in (("", self.root / PROJECT), ("cd sub && ", self.root / PROJECT / "sub")):
            with self.subTest(prefix=prefix):
                decision, _rules = self.verdict(prefix + heredoc_write(CONFIG, "{}\n"))

                self.assertEqual((decision, self.report_snippets(SEAL)), (DENY, (str(folder / CONFIG),)))

    def test_a_test_file_written_after_cd_into_a_project_folder_keeps_the_test_gate(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.verdict("cd sub && " + heredoc_write("tests/test_x.py", UNIT_TEST))

        self.assertEqual(verdict, (DENY, (GATE,)))


class PythonPayloadProtectedWrites(SessionPerCommand):
    projects = {
        PROJECT: Repo({"README.md": "Short.\n"}),
        SCRATCH: loose({"notes.txt": "Scratch.\n"}),
    }

    @classmethod
    def arrange(cls) -> None:
        cls.state_folder = cls.home / ".adw-lite" / "state"
        cls.install_folder = cls.home / ".adw-lite" / "install"
        for folder in (cls.state_folder, cls.install_folder):
            folder.mkdir(parents=True)
            (folder / "notes.json").write_text("{}\n", encoding="utf-8")

    def test_python_payloads_that_change_the_state_folder_deny_as_state_mutation(self) -> None:
        """Use a parameterized test for several inputs."""
        state_file = json.dumps(str(self.state_folder / "notes.json"))
        payloads = (
            python_heredoc(f"open({state_file}, 'w').write('x')"),
            python_inline(f"open({state_file}, 'w').write('x')"),
            python_inline(f"import pathlib; pathlib.Path({state_file}).write_text('x')"),
            python_inline(f"import shutil; shutil.rmtree({json.dumps(str(self.state_folder))})"),
            python_inline(f"import os; os.remove({state_file})"),
        )
        for command in payloads:
            with self.subTest(command=command):
                verdict = self.verdict(command)

                self.assertEqual(verdict, (DENY, (STATE_RULE,)))

    def test_python_payloads_that_write_into_the_install_folder_deny_as_install_surface(self) -> None:
        """Use a parameterized test for several inputs."""
        install_file = json.dumps(str(self.install_folder / "notes.json"))
        payloads = (
            python_heredoc(f"open({install_file}, 'w').write('x')"),
            python_inline(f"open({install_file}, 'w').write('x')"),
        )
        for command in payloads:
            with self.subTest(command=command):
                verdict = self.verdict(command)

                self.assertEqual(verdict, (DENY, (INSTALL_RULE,)))

    def test_python_payloads_that_write_elsewhere_or_only_read_protected_files_pass(self) -> None:
        """Use a parameterized test for several inputs."""
        payloads = (
            python_inline(f"open({json.dumps(str(self.root / SCRATCH / 'out.txt'))}, 'w').write('x')"),
            python_heredoc("open('notes.txt', 'w').write('x')"),
            python_inline(f"print(open({json.dumps(str(self.state_folder / 'notes.json'))}).read())"),
            python_heredoc(f"print(open({json.dumps(str(self.install_folder / 'notes.json'))}).read())"),
        )
        for command in payloads:
            with self.subTest(command=command):
                verdict = self.verdict(command)

                self.assertEqual(verdict, (None, ()))

    def test_a_python_payload_whose_target_comes_from_its_arguments_keeps_passing(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = python_inline("import sys; open(sys.argv[1], 'w').write('x')", str(self.state_folder / "notes.json"))

        verdict = self.verdict(command)

        self.assertEqual(verdict, (None, ()))


if __name__ == "__main__":
    unittest.main()
