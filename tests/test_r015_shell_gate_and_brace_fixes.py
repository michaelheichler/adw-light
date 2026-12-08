import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from in_memory_hook import DENY, InMemoryHookCase, decision_of
from lib import (
    cd_landing,
    opaque_write,
    shell_self_protection,
    shell_syntax,
    shell_text,
    shell_unfold,
    temp_scope,
)

TEST_GATE = "test_write_gate"
STATE_MUTATION = "state_mutation"
STATE_DELETION = "state_deletion"
INSTALL_SURFACE = "watcher_install_surface"
TEST_FILE = "tests/x.py"
JSON_WRITE = "python3 -c \"open('notes.json','w').write('x')\""
TEST_WRITE = "python3 -c \"open('tests/x.py','w').write('x')\""
PROJECT_FILES = {
    "pyproject.toml": '[project]\nname = "fixture"\n',
    "tests/test_x.py": "x = 1\n",
    "notes.txt": "notes\n",
}

WRAPPER_SINGLE = (
    ("env -C /s python3 -c pass", ["/s"]),
    ("env -C/s python3 -c pass", ["/s"]),
    ("env --chdir /s python3 -c pass", ["/s"]),
    ("env --chdir=/s python3 -c pass", ["/s"]),
    ("env -iC /s python3 -c pass", ["/s"]),
    ("env -iC/s python3 -c pass", ["/s"]),
    ("env -i -C /s FOO=1 python3 -c pass", ["/s"]),
    ("env -C /a env -C b python3 -c pass", ["/a", "b"]),
    ("nice -n 5 env -C /s python3 -c pass", ["/s"]),
    ("sudo -D /s python3 -c pass", ["/s"]),
)
WRAPPER_EMPTY = (
    "env -u -C python3 -c pass",
    "env FOO=1 python3 -c pass",
    "env -- python3 -C x",
    "python3 -C x",
    "sudo -C 3 python3 -c pass",
)

ALIAS_WRITES = (
    "from shutil import copy\ncopy('notes.txt', '" + TEST_FILE + "')",
    "from shutil import copy as clone\nclone('notes.txt', '" + TEST_FILE + "')",
    "from os import remove\nremove('" + TEST_FILE + "')",
    "from os import *\nremove('" + TEST_FILE + "')",
    "from io import open as opener\nopener('" + TEST_FILE + "', 'w').write('x')",
    "import shutil as sh\nsh.copy('notes.txt', '" + TEST_FILE + "')",
    "writer = open\nwriter('" + TEST_FILE + "', 'w').write('x')",
    "first = open\nsecond = first\nsecond('" + TEST_FILE + "', 'w').write('x')",
    "import shutil\nclone = shutil.copy\nclone('notes.txt', '" + TEST_FILE + "')",
    "import builtins\nwriter = getattr(builtins, 'open')\n"
    "writer('" + TEST_FILE + "', 'w').write('x')",
    "import os\nfrom os import open as raw_open\nraw_open('" + TEST_FILE + "', os.O_WRONLY)",
    "import os\nfor os in []:\n    pass\nos.remove('" + TEST_FILE + "')",
    "def f(open):\n    open('" + TEST_FILE + "', 'w')",
)
ALIAS_SAFE = (
    "import os\nfrom os import open as raw_open\nraw_open('" + TEST_FILE + "', os.O_RDONLY)",
    "reader = open\nreader('" + TEST_FILE + "').read()",
    "from os import path\npath.exists('" + TEST_FILE + "')",
    "from shutil import which\nwhich('python3')",
    "from . import helper\nhelper('a', 'b')",
)
ALIAS_UNRESOLVED = (
    "import os\nlist(map(os.remove, ['" + TEST_FILE + "']))",
    "import functools\nw = functools.partial(open, mode='w')\nw('" + TEST_FILE + "')",
    "import sys\nwriter = open if sys.argv else print\nwriter('" + TEST_FILE + "', 'w')",
    "for fn in funcs:\n    fn('a/b.py', 'c/d.py')",
)
LITERAL_SPREAD_WRITES = (
    "open(**{'file': '" + TEST_FILE + "', 'mode': 'w'})",
    "import shutil\nshutil.copy(**{'src': 'notes.txt', 'dst': '" + TEST_FILE + "'})",
    "open('" + TEST_FILE + "', **{'mode': 'w'})",
)
LITERAL_SPREAD_SAFE = (
    "open(**{'file': '" + TEST_FILE + "', 'mode': 'w', 'mode': 'r'})",
    "open(**{'file': '" + TEST_FILE + "'})",
)
LITERAL_SPREAD_UNRESOLVED = (
    "extra = {'mode': 'w'}\nopen(**{'file': '" + TEST_FILE + "', **extra})",
    "import sys\nopen(**{'file': sys.argv[1], 'mode': 'w'})",
)
QUOTED_BRACE_ITEMS = (
    ("a{b,'f,g'}h", ["abh", "a'f,g'h"]),
    ('a{b,"f,g"}h', ["abh", 'a"f,g"h']),
    ("{'x',y}", ["'x'", "y"]),
    ("a{x,{y,'z,z'}}{q,r}", ["axq", "axr", "ayq", "ayr", "a'z,z'q", "a'z,z'r"]),
)
UNEXPANDED_BRACE_WORDS = ("'{a,b}'", "a{$x,b}", "a{`x`,b}", "a{$(x),b}")
ESCAPED_AND_RANGE_BRACES = (
    ("{a\\,b,c}", ["a\\,b", "c"]),
    ("{c..a}", ["c", "b", "a"]),
    ("{1..10..3}", ["1", "4", "7", "10"]),
    ("{01..03}", ["01", "02", "03"]),
    ("{-1..1}", ["-1", "0", "1"]),
    ("{a..c}{1..2}", ["a1", "a2", "b1", "b2", "c1", "c2"]),
)
LITERAL_RANGE_WORDS = ("{'a'..c}", '"{a..c}"', "{a..}", "{1..a}", "$'a\\'{b,c}'")
ESCAPED_AND_RANGE_TEST_PATHS = (
    "touch tests/{a\\,b,c}.py",
    "touch tests/{a..c}.py",
    "touch tests/t{1..3}.py",
)
LONG_ITEMS = "{" + ",".join(f"name{index:03}" for index in range(70)) + "}"
OVER_LIMIT_TEST_PATHS = (
    "touch tests/{1..129}.py",
    "touch tests/" + "{" + ",".join(f"f{index}" for index in range(129)) + "}.py",
    "touch tests/" + LONG_ITEMS + ".py",
)
HARMLESS_OVER_LIMIT = ("echo {1..200}", "touch build/{1..200}.o", "mkdir -p out/{1..300}")


def number_group(count: int) -> str:
    return "{" + ",".join(str(index) for index in range(count)) + "}"


def words_of(command: str) -> list[str]:
    return list(shell_text.shell_words(command))


class WrapperDirectoryParsing(unittest.TestCase):
    def test_env_and_sudo_chdir_forms_return_their_directory_operands(self) -> None:
        """Use a parameterized test for several inputs."""
        for command, expected in WRAPPER_SINGLE:
            with self.subTest(command=command):
                found = shell_syntax.wrapper_directories(words_of(command))

                self.assertEqual(found, expected)

    def test_non_chdir_wrapper_options_return_no_directories(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in WRAPPER_EMPTY:
            with self.subTest(command=command):
                found = shell_syntax.wrapper_directories(words_of(command))

                self.assertEqual(found, [])

    def test_a_fully_quoted_chdir_option_returns_an_unknown_directory(self) -> None:
        """Feed input, check the return value."""
        found = shell_syntax.wrapper_directories(words_of('env "--chdir=/s" python3 -c pass'))

        self.assertEqual(found, [None])


class TempScopeAndCdLanding(unittest.TestCase):
    project: Path

    @classmethod
    def setUpClass(cls) -> None:
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.project = Path(workspace.name).resolve() / "project"
        (cls.project / "sub" / "other").mkdir(parents=True)

    def test_wrapped_directories_resolves_relative_and_absolute_targets(self) -> None:
        """Use a parameterized test for several inputs."""
        start = ("/work/project",)
        cases = (
            ("env -C sub python3 -c pass", start, ("/work/project/sub",)),
            ("env -C /abs python3 -c pass", start, ("/abs",)),
            ('env -C "$UNSET" python3 -c pass', start, None),
            ("env -C sub python3 -c pass", None, None),
        )
        for command, folders, expected in cases:
            with self.subTest(command=command, folders=folders):
                found = temp_scope.wrapped_directories(words_of(command), folders)

                self.assertEqual(found, expected)

    def test_landing_directories_tracks_cd_back_to_the_previous_folder(self) -> None:
        """Use a parameterized test for several inputs."""
        for back in ("cd -", "cd -- -", "cd -P -", "cd '-'"):
            with self.subTest(back=back):
                segments = [["cd", "sub"], words_of(back), ["python3", "-c", "pass"]]
                found = temp_scope.landing_directories(segments, self.project)

                self.assertEqual(found, [(".",), ("sub",), (".",)])

    def test_cd_back_without_a_prior_move_or_after_an_uncertain_move_is_unknown(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            [["cd", "-"], ["python3", "-c", "pass"]],
            [["cd", "sub"], ["cd", "missing"], ["cd", "-"], ["python3", "-c", "pass"]],
        )
        for segments in cases:
            with self.subTest(segments=segments):
                found = temp_scope.landing_directories(segments, self.project)

                self.assertIsNone(found[-1])

    def test_landed_commands_restores_previous_folder_for_cd_dash_and_pushd_popd(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("cd sub && cd - && touch x.py", self.project),
            ("pushd sub && popd && cd - && touch x.py", self.project / "sub"),
            ("cd sub && (cd other) && cd - && touch x.py", self.project),
        )
        for command, expected in cases:
            with self.subTest(command=command):
                landed = cd_landing.landed_commands(command, self.project)

                folders = [[scope.directory for scope in item.scopes] for item in landed or ()]

                self.assertEqual(folders, [[expected]])

    def test_cd_dash_after_a_subshell_cd_or_without_a_prior_move_is_unlanded(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in ("(cd sub) && cd - && touch x.py", "cd - && touch x.py"):
            with self.subTest(command=command):
                landed = cd_landing.landed_commands(command, self.project)

                self.assertIsNone(landed)


class PythonWriterAliasesAndSpreads(unittest.TestCase):
    def test_imported_and_rebound_python_writers_resolve_to_literal_writes(self) -> None:
        """Use a parameterized test for several inputs."""
        for source in ALIAS_WRITES:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                written = ({item.path for item in found.writes}, found.unresolved)

                self.assertEqual(written, ({TEST_FILE}, False))

    def test_read_only_aliases_and_relative_helpers_give_no_write(self) -> None:
        """Use a parameterized test for several inputs."""
        for source in ALIAS_SAFE:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual((found.writes, found.unresolved), ((), False))

    def test_escaped_or_ambiguous_writer_aliases_mark_unresolved(self) -> None:
        """Use a parameterized test for several inputs."""
        for source in ALIAS_UNRESOLVED:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found.unresolved, True)

    def test_literal_dict_spreads_with_constant_keys_resolve_writes_and_reads(self) -> None:
        """Use a parameterized test for several inputs."""
        for source in LITERAL_SPREAD_WRITES:
            with self.subTest(kind="write", source=source):
                found = opaque_write.python_writes(source)

                written = ({item.path for item in found.writes}, found.unresolved)

                self.assertEqual(written, ({TEST_FILE}, False))

    def test_literal_dict_spread_read_modes_give_no_write(self) -> None:
        """Use a parameterized test for several inputs."""
        for source in LITERAL_SPREAD_SAFE:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual((found.writes, found.unresolved), ((), False))

    def test_non_literal_or_nested_dict_spreads_stay_unresolved(self) -> None:
        """Use a parameterized test for several inputs."""
        for source in LITERAL_SPREAD_UNRESOLVED:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found.unresolved, True)


class BraceWordsWithQuotedItems(unittest.TestCase):
    def test_quoted_commas_and_braces_stay_inside_one_ordered_alternative(self) -> None:
        """Use a parameterized test for several inputs."""
        for word, expected in QUOTED_BRACE_ITEMS:
            with self.subTest(word=word):
                self.assertEqual(shell_unfold.brace_words(word), expected)

    def test_fully_quoted_or_dynamic_brace_words_stay_one_word(self) -> None:
        """Use a parameterized test for several inputs."""
        for word in UNEXPANDED_BRACE_WORDS:
            with self.subTest(word=word):
                self.assertEqual(shell_unfold.brace_words(word), [word])

    def test_a_group_of_128_alternatives_expands_to_128_words(self) -> None:
        """Feed input, check the return value."""
        words = shell_unfold.brace_words(number_group(128))

        self.assertEqual(len(words), 128)

    def test_a_group_of_129_alternatives_stays_one_raw_word(self) -> None:
        """Feed input, check the return value."""
        word = number_group(129)

        self.assertEqual(shell_unfold.brace_words(word), [word])

    def test_escaped_commas_and_sequence_ranges_expand_in_bash_order(self) -> None:
        """Use a parameterized test for several inputs."""
        for word, expected in ESCAPED_AND_RANGE_BRACES:
            with self.subTest(word=word):
                self.assertEqual(shell_unfold.brace_words(word), expected)

    def test_quoted_or_malformed_ranges_and_ansi_c_quotes_stay_one_word(self) -> None:
        """Use a parameterized test for several inputs."""
        for word in LITERAL_RANGE_WORDS:
            with self.subTest(word=word):
                self.assertEqual(shell_unfold.brace_words(word), [word])

    def test_a_range_of_128_words_expands_to_128_words(self) -> None:
        """Feed input, check the return value."""
        words = shell_unfold.brace_words("{1..128}")

        self.assertEqual(len(words), 128)

    def test_a_range_of_129_words_stays_one_raw_word(self) -> None:
        """Feed input, check the return value."""
        self.assertEqual(shell_unfold.brace_words("{1..129}"), ["{1..129}"])

    def test_an_over_limit_range_inside_a_path_stays_one_raw_word(self) -> None:
        """Feed input, check the return value."""
        word = "tests/{1..129}.py"

        self.assertEqual(shell_unfold.brace_words(word), [word])


class ShellGateWrapperAndBraceHooks(InMemoryHookCase):
    root: Path
    home: Path
    state: Path
    work: Path
    landing: Path
    install: Path
    files = PROJECT_FILES
    case = ""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.landing = cls.root / "landing"
        cls.landing.mkdir(exist_ok=True)
        cls.install = cls.home / ".adw-lite" / "install"
        cls.state.mkdir(parents=True, exist_ok=True)

    def session(self) -> str:
        return "s" + sha256((self.id() + self.case).encode()).hexdigest()[:16]

    def run_bash(self, command: str) -> tuple[str | None, list[str]]:
        self.case = command
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", ""), "TMPDIR": str(self.root)}
        payload = {"cwd": str(self.work), "tool_name": "Bash", "tool_input": {"command": command}}
        with mock.patch.dict(os.environ, env, clear=True):
            response = self.respond("PreToolUse", payload)
        return decision_of(response), self.reported_rules()

    def test_env_chdir_into_protected_or_test_folders_is_denied(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (f"env -C {self.state} {JSON_WRITE}", STATE_MUTATION),
            (f"env -C {self.install} {JSON_WRITE}", INSTALL_SURFACE),
            (f"env -C {self.work / 'tests'} python3 -c \"open('x.py','w').write('x')\"", TEST_GATE),
            (f"env -C {self.landing} true > tests/y.py", TEST_GATE),
        )
        for command, rule in cases:
            with self.subTest(rule=rule, command=command):
                decision, rules = self.run_bash(command)

                self.assertEqual((decision, rule in rules), (DENY, True))

    def test_env_chdir_into_temp_landing_folder_allows_write(self) -> None:
        """Feed input, check the return value."""
        command = f"env -C {self.landing} python3 -c \"open('x.py','w').write('x')\""

        decision, rules = self.run_bash(command)

        self.assertEqual((decision, rules), (None, []))

    def test_cd_dash_returns_to_project_and_state_folders_for_gate_checks(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (f'cd "{self.landing}" && cd - && {TEST_WRITE}', TEST_GATE),
            (f'cd {self.state} && cd "{self.landing}" && cd - && {JSON_WRITE}', STATE_MUTATION),
        )
        for command, rule in cases:
            with self.subTest(rule=rule):
                decision, rules = self.run_bash(command)

                self.assertEqual((decision, rule in rules), (DENY, True))

    def protection_rules(self, command: str, cwd: Path) -> list[str]:
        env = {
            "HOME": str(self.home),
            "PATH": os.environ.get("PATH", ""),
            "ADW_STATE_ROOT": str(self.state),
        }
        with mock.patch.dict(os.environ, env, clear=True):
            findings = shell_self_protection.command_findings(command, self.home, cwd)
        return [row["rule"] for row in findings]

    def test_large_brace_expansion_on_state_deletion_still_denies(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        items = ",".join(f"v{index}" for index in range(30000))

        rules = self.protection_rules(f"rm -rf {self.state}/{{{items}}}", self.work)

        self.assertEqual(rules, [STATE_DELETION])

    def test_nested_and_escaped_brace_expansion_keeps_state_deletion_detection(self) -> None:
        """Use a parameterized test for several inputs."""
        for tail in ("a{b,c{d,e}}h", "a\\{b,c\\}"):
            with self.subTest(tail=tail):
                rules = self.protection_rules(f"rm -rf {self.state}/{tail}", self.work)

                self.assertEqual(rules, [STATE_DELETION])

    def test_quoted_item_inside_a_brace_group_keeps_state_deletion_detection(self) -> None:
        """Test through the public caller instead."""
        rules = self.protection_rules(f"rm -rf {self.state}/a{{b,c{{d,e}},'f,g'}}h", self.work)

        self.assertEqual(rules, [STATE_DELETION])

    def test_quoted_brace_item_in_a_state_or_install_target_keeps_its_guard(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (f"cp a {self.state}/{{'x',y}}", [STATE_MUTATION]),
            (f"rm -rf {self.install}/{{'x',y}}", [INSTALL_SURFACE]),
        )
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(self.protection_rules(command, self.work), expected)

    def test_quoted_brace_item_in_a_temp_landing_target_gives_no_guard(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in (f"cp a {self.landing}/{{'x',y}}", f"rm -rf {self.landing}/{{'x',y}}"):
            with self.subTest(command=command):
                self.assertEqual(self.protection_rules(command, self.work), [])

    def test_quoted_brace_item_in_a_test_path_is_denied_by_the_test_gate(self) -> None:
        """Test through the public caller instead."""
        decision, rules = self.run_bash("touch tests/{'a',b}.py")

        self.assertEqual((decision, TEST_GATE in rules), (DENY, True))

    def test_quoted_brace_item_outside_the_test_folder_passes_the_test_gate(self) -> None:
        """Feed input, check the return value."""
        decision, rules = self.run_bash("touch notes/{'a',b}.py")

        self.assertEqual((decision, rules), (None, []))

    def test_escaped_comma_and_range_braces_in_a_test_path_are_denied(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in ESCAPED_AND_RANGE_TEST_PATHS:
            with self.subTest(command=command):
                decision, rules = self.run_bash(command)

                self.assertEqual((decision, TEST_GATE in rules), (DENY, True))

    def test_escaped_comma_and_range_braces_outside_the_test_folder_pass(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in ESCAPED_AND_RANGE_TEST_PATHS:
            with self.subTest(command=command):
                decision, rules = self.run_bash(command.replace("tests/", "notes/"))

                self.assertEqual((decision, rules), (None, []))

    def test_escaped_comma_and_range_braces_keep_state_deletion_detection(self) -> None:
        """Use a parameterized test for several inputs."""
        for tail in ("{a\\,b,c}", "v{1..40000}"):
            with self.subTest(tail=tail):
                rules = self.protection_rules(f"rm -rf {self.state}/{tail}", self.work)

                self.assertEqual(rules, [STATE_DELETION])

    def test_escaped_comma_and_range_braces_in_a_temp_landing_give_no_guard(self) -> None:
        """Use a parameterized test for several inputs."""
        for tail in ("{a\\,b,c}", "v{1..40000}"):
            with self.subTest(tail=tail):
                rules = self.protection_rules(f"rm -rf {self.landing}/{tail}", self.work)

                self.assertEqual(rules, [])

    def test_over_limit_brace_words_in_a_test_path_are_denied(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in OVER_LIMIT_TEST_PATHS:
            with self.subTest(size=len(command)):
                decision, rules = self.run_bash(command)

                self.assertEqual((decision, TEST_GATE in rules), (DENY, True))

    def test_over_limit_brace_words_into_state_or_install_keep_their_guard(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (f"cp a {self.state}/{{1..129}}", STATE_MUTATION),
            (f"rm -rf {self.install}/{{1..129}}", INSTALL_SURFACE),
            (f"rm -rf {self.state}/v{{1..40000}}", STATE_DELETION),
        )
        for command, rule in cases:
            with self.subTest(rule=rule):
                decision, rules = self.run_bash(command)

                self.assertEqual((decision, rule in rules), (DENY, True))

    def test_plain_glob_destinations_in_state_or_install_keep_their_guard(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (f"cp a {self.state}/*", STATE_MUTATION),
            (f"ln -s a {self.install}/*", INSTALL_SURFACE),
        )
        for command, rule in cases:
            with self.subTest(rule=rule):
                decision, rules = self.run_bash(command)

                self.assertEqual((decision, rule in rules), (DENY, True))

    def test_harmless_over_limit_brace_commands_pass_with_no_rule(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in HARMLESS_OVER_LIMIT:
            with self.subTest(command=command):
                self.assertEqual(self.run_bash(command), (None, []))

    def test_cd_dash_runs_the_next_segment_in_the_folder_before_the_last_move(self) -> None:
        """Use a parameterized test for several inputs."""
        back = "cd - && touch notes.json"
        cases: tuple[tuple[str, Path, list[str]], ...] = (
            (f"cd {self.state} && cd {self.landing} && {back}", self.work, [STATE_MUTATION]),
            (f"cd {self.landing} && cd {self.state} && {back}", self.work, []),
            ("cd - && touch notes.json", self.state, [STATE_MUTATION]),
            ("cd - && touch notes.json", self.work, []),
        )
        for command, start, expected in cases:
            with self.subTest(command=command, start=start):
                rules = self.protection_rules(command, start)

                self.assertEqual(rules, expected)

if __name__ == "__main__":
    unittest.main()
