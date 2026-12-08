import io
import json
import os
import sys
import time
import unittest
from contextlib import AbstractContextManager, ExitStack, redirect_stderr
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from in_memory_hook import DENY, LIBRARY_NEEDED, LIBRARY_READY, NO_REPOSITORY, InMemoryHookCase, language_home
from adw_light import run_hook
from lib import first_run, git_port, language_index, language_layer, linguist_update, scanner, shell_parse
from lib import shell_write_paths
from lib.config import resolve_outcome
from lib.shell_parse import LiteralWrite, command_expansions, line_segments
from lib.tag_lines import LineClass, TagLine, classify_tag_line
from lib.write_targets import mutation_targets
from t19_language_home import VENV


BLOCK = "block"
BOM = "﻿"
WHAT = "This loops over rows and then writes results."
BLOCK_RULE = "prose_comment_block"
SLOP_RULE = "weighted_slop_marker"
PROSE_RULE = "ste_sentence_length"
TEST_GATE = "test_write_gate"
ONE_DAY = 24 * 60 * 60


def what_rows(line: int) -> list[tuple[str, int]]:
    return [("comment_shape", line), ("what_comment", line)]


DOCS_ABOVE_LOCAL_BINDINGS = (
    ("app.js", "function run() {\n  /** " + WHAT + " */\n  const value = load();\n  write(value);\n}\n", 2),
    ("App.java", "class App {\n  void run() {\n    /** " + WHAT + " */\n    int value = load();\n    write(value);\n  }\n}\n", 3),
    ("app.rs", "fn run() {\n    /// " + WHAT + "\n    let value = load();\n    write(value);\n}\n", 2),
    ("app.rs", "fn run() {\n    /// " + WHAT + "\n    let value = { load() };\n    write(value);\n}\n", 2),
)
DOCS_ABOVE_NESTED_DEFINITIONS = (
    ("app.js", "(function () {\n  /** " + WHAT + " */\n  function load() { return 1; }\n  load();\n})();\n"),
    ("app.js", "function run() {\n  /** " + WHAT + " */\n  class Page {}\n  return new Page();\n}\n"),
    ("App.java", "class App {\n  void run() {\n    /** " + WHAT + " */\n    class Page {}\n    new Page();\n  }\n}\n"),
)
TOP_LEVEL_AND_MEMBER_DOCS = (
    ("app.js", "/** " + WHAT + " */\nexport function load() { return 1; }\n"),
    ("App.java", "class App {\n  /** " + WHAT + " */\n  int load() { return 1; }\n}\n"),
)
LINE_ONE_COMMENTS = (
    ("/** " + WHAT + " */\nexport function load() { return 1; }\n", []),
    ("// " + WHAT + "\nwrite(rows);\n", what_rows(1)),
)
MULTI_LINE_BLOCKS = (
    "write(rows);\n/* The cache keeps one row per page.\n   The loader fills it on start. */\nwrite(rows);\n",
    "write(rows);\n/* The cache keeps one row per page.\n   The loader fills it on start.\n",
)
ONE_WORD_PARAGRAPHS = ("Loads.", "Reads.", "Writes.", "Sorts.", "Stores.")
TRAILING_PROSE_AFTER_A_DIRECTIVE = (
    ("app.py", "value = read()  # noqa: E501 this reads the file\n"),
    ("app.js", "/** @see " + WHAT + " */\nwrite(rows);\n"),
    ("app.js", "/** @todo " + WHAT + " */\nwrite(rows);\n"),
)
ONE_WORD_XML_LINES = (("<para>Loads.</para>", "Loads."), ("<returns>Rows</returns>", "Rows"))
BARE_XML_LINES = ('<see cref="X"/>', "<inheritdoc/>", "<summary>", "</summary>")

PROSE = ("The loader reads every row from the store and then writes each changed row back to the cache file "
         "so that the next session that starts on this machine can skip the slow scan of the whole project "
         "tree and begin work at once.\n")
UNIT_TEST = "import unittest\n\n\nclass Sums(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(sum([1, 2]), 3)\n"
PROJECT_FILES = {"pyproject.toml": "[project]\nname = \"fixture\"\n", "tests/test_x.py": "x = 1\n"}
STDIN_PROGRAM_HEADS = (
    "python3 - <<'EOF' > notes.md",
    "python3 <<'EOF' > notes.md",
    "python3 -I - <<'EOF' > notes.md",
    "node - <<'EOF' > notes.md",
    "bash <<'EOF' > notes.md",
    "python3 - <<'EOF' | tee notes.md",
)
DATA_HEREDOC_HEADS = (
    "cat <<'EOF' > notes.md",
    "cat > notes.md <<'EOF'",
    "tee notes.md <<'EOF'",
    "tee -a notes.md <<'EOF'",
    "python3 tool.py <<'EOF' > notes.md",
)
TEST_FILE_HEADS = ("python3 - <<'EOF' > tests/test_new.py", "tee tests/test_x.py <<'EOF'")
TEE_HEREDOCS = ("tee out.md <<'EOF'\nhi\nEOF\n", "tee -a out.md <<'EOF'\nhi\nEOF\n", "tee out.md <<EOF\nhi\nEOF\n")
TEE_TARGETS = (
    ("tee -a out.md", ["out.md"], ["out.md"], ["out.md"]),
    ("tee out.md other.md", ["out.md", "other.md"], ["out.md", "other.md"], ["other.md", "out.md"]),
    ("tee out.md > /dev/null", ["out.md"], ["out.md"], ["out.md"]),
    ("tee out.md 2>err.log", ["out.md"], ["out.md", "err.log"], ["err.log", "out.md"]),
)
NOUN_UNDERSCORES = "The underscore marks a variable. The underscore separates two names. The underscore appears in the result.\n"
VERB_UNDERSCORES = "We underscore the risk. This underscores the importance of tests. The results underscore how fragile the cache is.\n"

QA2C_SUFFIX = ".qa2c"
GO_ENTRY = {"language": "Go", "type": "programming"}
PLUGIN_ROOT = "/plugin"


def heredoc(head: str, body: str) -> str:
    return head + "\n" + body + "EOF\n"


def under_home(home: Path) -> ExitStack:
    stack = ExitStack()
    environment = {"HOME": str(home), "PATH": os.environ.get("PATH", ""), first_run.PLUGIN_ROOT_ENV: PLUGIN_ROOT}
    stack.enter_context(mock.patch.dict(os.environ, environment, clear=True))
    stack.enter_context(git_port.using_view(NO_REPOSITORY))
    return stack


def scan_rows(home: Path, path: str, text: str) -> list[tuple[str, int]]:
    with under_home(home):
        found = scanner.scan_all(path, text, None)
    return sorted((row["rule"], row["line"]) for row in found)


def ready_record(**extra: object) -> dict:
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    return {"status": "ready", "version": version, "pins": language_layer.pins(), "ts": time.time(),
            "grammars": ["python"], **extra}


def adw_home(home: Path, record: dict | None = None) -> Path:
    install = home / ".adw-lite" / "install"
    install.mkdir(parents=True)
    (install / "venv").symlink_to(VENV, target_is_directory=True)
    (home / ".adw-lite" / "cache").mkdir()
    if record is not None:
        (install / first_run.RECORD_NAME).write_text(json.dumps(record), encoding="utf-8")
    return home


def linguist_cache_of(home: Path) -> Path:
    cache = home / ".adw-lite" / "cache" / language_index.LINGUIST_CACHE_DIR
    cache.mkdir()
    return cache


def staged_index_with_go_suffix(cache: Path) -> None:
    document = json.loads(language_index.SHIPPED_INDEX_PATH.read_text(encoding="utf-8"))
    document["extensions"][QA2C_SUFFIX] = [GO_ENTRY]
    (cache / language_index.STAGED_INDEX_NAME).write_text(json.dumps(document), encoding="utf-8")


def mark_checked(cache: Path, checked_at: float) -> None:
    linguist_update.try_mark_checked(linguist_update.stamp_path(cache), checked_at)


def finished(returncode: int) -> mock.Mock:
    return mock.Mock(returncode=returncode)


class ReleaseServer:
    def __init__(self, host: str, timeout: float) -> None:
        self.host = host

    def request(self, *_request: object, **_options: object) -> None:
        return None

    def getresponse(self) -> mock.Mock:
        body = b'{"tag_name": "v9.9.9"}' if self.host == "api.github.com" else b"name: data\n"
        return mock.Mock(status=200, read=lambda _cap: body)

    def close(self) -> None:
        return None


def import_without_yaml(name: str) -> object:
    if name == "yaml":
        raise ModuleNotFoundError(name)
    return mock.Mock(manifest_languages=lambda: ["go"])


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class DocCommentRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = language_home()

    def rows(self, path: str, text: str) -> list[tuple[str, int]]:
        return scan_rows(self.home, path, text)

    def test_a_doc_above_a_local_binding_inside_a_function_gets_the_ordinary_comment_rows(self) -> None:
        """Use a parameterized test for several inputs."""
        for path, text, line in DOCS_ABOVE_LOCAL_BINDINGS:
            with self.subTest(path=path, text=text):
                rows = self.rows(path, text)

                self.assertEqual(rows, what_rows(line))

    def test_a_doc_above_a_nested_definition_inside_a_function_attaches_and_gives_no_rows(self) -> None:
        """Use a parameterized test for several inputs."""
        for path, text in DOCS_ABOVE_NESTED_DEFINITIONS:
            with self.subTest(path=path, text=text):
                rows = self.rows(path, text)

                self.assertEqual(rows, [])

    def test_top_level_and_member_docs_still_attach(self) -> None:
        """Use a parameterized test for several inputs."""
        for path, text in TOP_LEVEL_AND_MEMBER_DOCS:
            with self.subTest(path=path):
                rows = self.rows(path, text)

                self.assertEqual(rows, [])

    def test_a_leading_byte_order_mark_gives_the_same_rows_as_the_text_without_it(self) -> None:
        """Use a parameterized test for several inputs."""
        for text, expected in LINE_ONE_COMMENTS:
            with self.subTest(text=text):
                rows = (self.rows("app.js", BOM + text), self.rows("app.js", text))

                self.assertEqual(rows, (expected, expected))

    def test_a_multi_line_block_comment_gives_one_block_row_for_its_span(self) -> None:
        """Use a parameterized test for several inputs."""
        for text in MULTI_LINE_BLOCKS:
            with self.subTest(text=text):
                block_rows = [row for row in self.rows("app.js", text) if row[0] == BLOCK_RULE]

                self.assertEqual(block_rows, [(BLOCK_RULE, 2)])

    def test_five_one_word_xml_paragraphs_are_over_the_doc_size_limit(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        lines = "".join("    /// <para>" + word + "</para>\n" for word in ONE_WORD_PARAGRAPHS)
        content = "class Canvas\n{\n" + lines + "    public void Fill() {}\n}\n"

        with under_home(self.home):
            found = scanner.scan_all("Canvas.cs", content, None)

        self.assertEqual([row["rule"] for row in found if resolve_outcome(row).value == BLOCK], ["doc_comment_size"])

    def test_prose_after_a_lint_directive_or_a_reference_tag_gets_the_what_comment_rows(self) -> None:
        """Use a parameterized test for several inputs."""
        for path, text in TRAILING_PROSE_AFTER_A_DIRECTIVE:
            with self.subTest(text=text):
                rows = self.rows(path, text)

                self.assertEqual(rows, what_rows(1))

    def test_a_reference_tag_without_a_description_gives_no_rows(self) -> None:
        """Feed input, check the return value."""
        rows = self.rows("app.js", "/** @see */\nwrite(rows);\n")

        self.assertEqual(rows, [])


class XmlTagLineClasses(unittest.TestCase):
    def test_a_one_word_xml_description_counts_as_prose(self) -> None:
        """Use a parameterized test for several inputs."""
        for line, prose in ONE_WORD_XML_LINES:
            with self.subTest(line=line):
                tag_line = classify_tag_line(line)

                self.assertEqual(tag_line, TagLine(LineClass.TAG_WITH_PROSE, prose))

    def test_a_reference_element_and_bare_tags_stay_tag_only(self) -> None:
        """Use a parameterized test for several inputs."""
        for line in BARE_XML_LINES:
            with self.subTest(line=line):
                tag_line = classify_tag_line(line)

                self.assertEqual(tag_line, TagLine(LineClass.TAG_ONLY, ""))


class HeredocProseThroughTheHook(InMemoryHookCase):
    files = PROJECT_FILES
    command = ""

    def session(self) -> str:
        return "s" + sha256((self.id() + self.command).encode()).hexdigest()[:16]

    def verdict(self, command: str) -> tuple:
        self.command = command
        decision, rules = self.bash(command)
        return decision, tuple(rules)

    def test_an_interpreter_program_read_from_stdin_is_not_prose_of_its_redirect_target(self) -> None:
        """Use a parameterized test for several inputs."""
        for head in STDIN_PROGRAM_HEADS:
            with self.subTest(head=head):
                self.verdict(heredoc(head, PROSE))

                self.assertEqual(self.ledger_rules("notes.md"), set())

    def test_a_heredoc_that_is_data_for_its_command_is_still_prose_of_the_target(self) -> None:
        """Use a parameterized test for several inputs."""
        for head in DATA_HEREDOC_HEADS:
            with self.subTest(head=head):
                self.verdict(heredoc(head, PROSE))

                self.assertEqual(self.ledger_rules("notes.md"), {PROSE_RULE})

    def test_tee_with_a_stderr_redirect_scans_its_heredoc_only_as_the_tee_file(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        self.verdict(heredoc("tee notes.md 2>err.log <<'EOF'", PROSE))

        self.assertEqual((self.ledger_rules("notes.md"), self.ledger_rules("err.log")), ({PROSE_RULE}, set()))

    def test_a_test_file_written_through_a_heredoc_by_a_non_writer_is_denied(self) -> None:
        """Use a parameterized test for several inputs."""
        for head in TEST_FILE_HEADS:
            with self.subTest(head=head):
                verdict = self.verdict(heredoc(head, UNIT_TEST))

                self.assertEqual(verdict, (DENY, (TEST_GATE,)))


class ShellWriteTargets(unittest.TestCase):
    def test_a_tee_heredoc_names_only_the_tee_file_as_its_write_target(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in TEE_HEREDOCS:
            with self.subTest(command=command):
                targets = (shell_parse.write_paths(command), [write.path for write in shell_parse.literal_writes(command)])

                self.assertEqual(targets, (["out.md"], ["out.md"]))

    def test_tee_append_writes_its_heredoc_body_in_append_mode(self) -> None:
        """Feed input, check the return value."""
        writes = shell_parse.literal_writes("tee -a out.md <<'EOF'\nhi\nEOF\n")

        self.assertEqual(writes, [LiteralWrite("out.md", "hi\n", True)])

    def test_tee_targets_keep_their_file_operands_and_real_redirects(self) -> None:
        """Use a parameterized test for several inputs."""
        for command, parsed, gated, mutated in TEE_TARGETS:
            with self.subTest(command=command):
                expansions = command_expansions(command)
                targets = (shell_parse.write_paths(command), shell_write_paths.write_paths(command),
                           sorted(path for segment in line_segments(command) for path in mutation_targets(segment, expansions)))

                self.assertEqual(targets, (parsed, gated, mutated))

    def test_a_program_read_from_stdin_writes_no_literal_text_but_keeps_its_redirect_target(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        command = heredoc("python3 - <<'EOF' > out.md", "print(1)\n")

        targets = (shell_parse.literal_writes(command), shell_parse.write_paths(command))

        self.assertEqual(targets, ([], ["out.md"]))


class UnderscoreSlopMarker(unittest.TestCase):
    def marker_rows(self, text: str) -> list[tuple[str, int]]:
        return sorted((row["rule"], row["line"]) for row in scanner.scan_all("notes.md", text, None)
                      if row["rule"] == SLOP_RULE)

    def test_the_noun_underscore_is_not_a_slop_marker(self) -> None:
        """Feed input, check the return value."""
        rows = self.marker_rows(NOUN_UNDERSCORES)

        self.assertEqual(rows, [])

    def test_the_verb_underscore_still_counts_as_a_slop_marker(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        rows = self.marker_rows(VERB_UNDERSCORES)

        self.assertEqual(rows, [(SLOP_RULE, 1)] * 3)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class LinguistCheckAndIndexPromotion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        now = time.time()
        cls.promoted = adw_home(cls.root / "promoted", ready_record())
        cache = linguist_cache_of(cls.promoted)
        staged_index_with_go_suffix(cache)
        mark_checked(cache, now)
        cls.project = cls.root / "project"
        cls.project.mkdir()
        (cls.project / ("main" + QA2C_SUFFIX)).write_text("package main\n", encoding="utf-8")
        cls.plain = adw_home(cls.root / "plain")
        cls.read_only_setup = cls.read_only(adw_home(cls.root / "read_only_setup", ready_record()))
        cls.writable_setup = adw_home(cls.root / "writable_setup", ready_record())
        cls.started = {
            "read_only_same_day": (cls.read_only(adw_home(cls.root / "same_day", ready_record(linguist_ts=now - 60))), False),
            "read_only_next_day": (cls.read_only(adw_home(cls.root / "next_day", ready_record(linguist_ts=now - 2 * ONE_DAY))), True),
            "writable_next_day": (adw_home(cls.root / "writable_next_day", ready_record()), True),
        }
        mark_checked(linguist_cache_of(cls.started["writable_next_day"][0]), now - 2 * ONE_DAY)

    @classmethod
    def read_only(cls, home: Path) -> Path:
        cache = linguist_cache_of(home)
        cache.chmod(0o555)
        cls.addClassCleanup(cache.chmod, 0o755)
        return home

    def job_started_in(self, home: Path) -> tuple[bool, int]:
        with under_home(home), mock.patch.object(first_run.subprocess, "Popen") as popen:
            started = first_run.start(None)
        return started, popen.call_count

    def check_due_in(self, home: Path, record: dict) -> bool:
        with under_home(home):
            return first_run.is_linguist_check_due(record)

    def test_a_promoted_index_with_a_new_language_starts_the_setup_job_in_the_same_session_start(self) -> None:
        """Mock those, and only at the outermost edge of your code."""
        self.addCleanup(language_layer.reload_index)
        payload = {"session_id": "promotion", "hook_event_name": "SessionStart", "cwd": str(self.project), "source": "startup"}

        with under_home(self.promoted), mock.patch.object(first_run.subprocess, "Popen") as popen:
            run_hook("SessionStart", payload, state_dir=self.root / "state", git_view=NO_REPOSITORY)

        self.assertEqual((popen.call_count, popen.call_args.args[0][-2:]), (1, ["--project", str(self.project)]))

    def test_a_missing_yaml_module_ends_the_refresh_with_a_failure_code_and_no_staged_index(self) -> None:
        """Mock an interface you own that wraps an unmanaged dependency."""
        cache = self.root / "refresh"

        with mock.patch.object(linguist_update, "HTTPSConnection", ReleaseServer), \
                mock.patch.object(linguist_update, "import_module", import_without_yaml), redirect_stderr(io.StringIO()):
            exit_code = linguist_update.refresh(cache)

        self.assertEqual((exit_code, (cache / language_index.STAGED_INDEX_NAME).exists()), (1, False))

    def test_a_setup_job_on_a_read_only_cache_records_its_attempt_so_the_check_is_not_due_again(self) -> None:
        """Act, then check the state of the system under test or its collaborators through the public API."""
        with under_home(self.read_only_setup), mock.patch.object(first_run.subprocess, "run") as run:
            record = first_run.setup([])
            due = first_run.is_linguist_check_due(record)

        self.assertEqual((record["linguist"], due, run.call_count), (first_run.LINGUIST_FAILED, False, 0))

    def test_a_setup_job_on_a_writable_cache_runs_the_check_once_and_stamps_it(self) -> None:
        """Mock those, and only at the outermost edge of your code."""
        with under_home(self.writable_setup), \
                mock.patch.object(first_run.subprocess, "run", return_value=finished(0)) as run:
            record = first_run.setup([])
            stamped, due = first_run.linguist_stamp().exists(), first_run.is_linguist_check_due(record)

        self.assertEqual((record["linguist"], stamped, due, run.call_count, str(first_run.LINGUIST_ENTRY) in run.call_args.args[0]),
                         (first_run.LINGUIST_CHECKED, True, False, 1, True))

    def test_a_session_start_runs_the_linguist_check_job_at_most_once_a_day(self) -> None:
        """Use a parameterized test for several inputs."""
        for name, (home, expected) in self.started.items():
            with self.subTest(case=name):
                outcome = self.job_started_in(home)

                self.assertEqual(outcome, (expected, int(expected)))

    def test_a_missing_or_malformed_attempt_time_counts_as_no_recent_attempt(self) -> None:
        """Use a parameterized test for several inputs."""
        for attempted_at in ("yesterday", True, time.time() + 10 * ONE_DAY, None):
            with self.subTest(attempted_at=attempted_at):
                record = {**ready_record(), first_run.LINGUIST_ATTEMPT_KEY: attempted_at}

                due = self.check_due_in(self.plain, record)

                self.assertTrue(due)

    def test_an_attempt_a_minute_ago_makes_the_check_not_due(self) -> None:
        """Feed input, check the return value."""
        record = ready_record(linguist_ts=time.time() - 60)

        due = self.check_due_in(self.plain, record)

        self.assertFalse(due)


if __name__ == "__main__":
    unittest.main()
