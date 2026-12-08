import json
import unittest

from in_memory_hook import DENY, PASSED, TEST_WRITER, InMemoryHookCase, decision_of
from t19_language_home import PRINCIPLE
from lib import opaque_write


TEST_GATE = "test_write_gate"
CONFIG_SEAL = "config_seal"
DUPLICATE = "duplicate_file_content"
NOT_CHECKED = "not_checked"
PLUGIN_TEST_WRITER = "adw-light:" + TEST_WRITER
HEX_TAIL = "0123456789abcdef"
UNNAMED_ID = "a" + HEX_TAIL
TEST_FILE = "tests/test_x.py"
NEW_TEST_FILE = "tests/test_new.py"
BEHAVIOR_TEST = ('def test_sum_adds_two_numbers():\n    """' + PRINCIPLE + '"""\n'
                 "    assert sum([2, 3]) == 5\n")
PROJECT_FILES = {"pyproject.toml": "[project]\nname = \"fixture\"\n", TEST_FILE: BEHAVIOR_TEST}
SHARED_ROW = " lists the vendor page count and its offset.\n"
SHARED_BODY = "".join("Row " + str(index) + SHARED_ROW for index in range(12))


def heredoc(body: str, prefix: str = "") -> str:
    return prefix + "python3 - <<'EOF'\n" + body + "\nEOF"


def teammate_id(name: str) -> str:
    return "a" + name + "-" + HEX_TAIL


def rule_outcomes(state, session: str) -> set:
    ledger = state / "ledger" / "ledger.jsonl"
    lines = ledger.read_text(encoding="utf-8").splitlines()
    rows = (json.loads(line) for line in lines if line.strip())
    return {(row["rule"], row.get("outcome")) for row in rows
            if row.get("session_id") == session and row.get("rule")}


class GateHarness(InMemoryHookCase):
    files = PROJECT_FILES

    def shell(self, command: str, agent_type: str | None = None) -> tuple:
        payload = {"cwd": str(self.work), "tool_name": "Bash", "tool_input": {"command": command}}
        if agent_type is not None:
            payload["agent_type"] = agent_type
        return self.hook("PreToolUse", payload)

    def ledger_outcomes(self) -> set:
        return rule_outcomes(self.state, self.session())


class InlinePythonTestWritesRefused(GateHarness):
    def test_heredoc_that_writes_a_test_through_a_bound_name_is_refused(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = heredoc("p = '" + TEST_FILE + "'\nopen(p, 'w').write('x')")

        self.assertEqual(self.shell(command), (DENY, [TEST_GATE]))

    def test_heredoc_that_writes_a_test_through_a_bound_path_object_is_refused(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        body = "from pathlib import Path\np = Path('" + TEST_FILE + "')\np.write_text('x')"
        command = heredoc(body)

        self.assertEqual(self.shell(command), (DENY, [TEST_GATE]))

    def test_inline_python_argument_that_writes_a_test_is_refused(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = "python3 -c \"open('" + TEST_FILE + "', 'w').write('x')\""

        self.assertEqual(self.shell(command), (DENY, [TEST_GATE]))

    def test_heredoc_after_a_folder_change_resolves_its_path_in_that_folder(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        command = heredoc("open('test_y.py', 'w').write('x')", prefix="cd tests && ")

        self.assertEqual(self.shell(command), (DENY, [TEST_GATE]))

    def test_heredoc_that_writes_the_project_config_is_sealed(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = heredoc("open('.agent-discipline.json', 'w').write('{}')")

        decision, rules = self.shell(command)

        self.assertEqual(decision, DENY)
        self.assertIn(CONFIG_SEAL, rules)


class InlinePythonOtherWritesPass(GateHarness):
    def test_heredoc_that_only_reads_a_test_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = heredoc("p = '" + TEST_FILE + "'\nprint(open(p).read())")

        self.assertEqual(self.shell(command), PASSED)

    def test_heredoc_that_writes_a_file_outside_the_tests_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = heredoc("p = 'docs/notes.txt'\nopen(p, 'w').write('x')")

        self.assertEqual(self.shell(command), PASSED)

    def test_heredoc_that_writes_a_test_in_the_system_temp_folder_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        scratch_test = self.root / "scratch" / TEST_FILE
        command = heredoc("open('" + str(scratch_test) + "', 'w').write('x')")

        self.assertEqual(self.shell(command), PASSED)

    def test_test_writer_may_run_the_same_heredoc(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        command = heredoc("p = '" + TEST_FILE + "'\nopen(p, 'w').write('x')")

        self.assertEqual(self.shell(command, agent_type=PLUGIN_TEST_WRITER), PASSED)

    def test_folder_creation_under_the_tests_passes(self) -> None:
        """Use a parameterized test for several inputs."""
        bodies = ("import os\nos.makedirs('tests/probe_dir')",
                  "from pathlib import Path\nPath('tests/probe_dir').mkdir()")
        for body in bodies:
            with self.subTest(body=body):
                verdict = self.shell(heredoc(body))

                self.assertEqual(verdict, PASSED)


class InlinePythonUnreadTargets(GateHarness):
    def test_write_to_an_argument_path_passes_with_a_not_checked_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        decision, _ = self.shell(heredoc("import sys\nopen(sys.argv[1], 'w').write('x')"))

        self.assertEqual((decision, self.ledger_outcomes()), (None, {(TEST_GATE, NOT_CHECKED)}))

    def test_heredoc_path_with_a_shell_variable_passes_with_a_not_checked_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        command = "python3 - <<EOF\nopen('$PROBE_DIR/" + TEST_FILE + "', 'w').write('x')\nEOF"

        decision, _ = self.shell(command)

        self.assertEqual((decision, self.ledger_outcomes()), (None, {(TEST_GATE, NOT_CHECKED)}))


class PythonWriteReading(unittest.TestCase):
    def test_paths_built_from_parts_resolve_to_the_written_file(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("from pathlib import Path\n(Path('tests') / 'x.py').write_text('y')",
                   "import os\nopen(os.path.join('tests', 'x.py'), 'w').write('y')")
        for source in sources:
            with self.subTest(source=source):
                paths = {write.path for write in opaque_write.python_writes(source).writes}

                self.assertEqual(paths, {"tests/x.py"})

    def test_name_bound_to_two_paths_is_unresolved(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        source = "p = 'tests/a.py'\np = 'tests/b.py'\nopen(p, 'w').write('y')"

        found = opaque_write.python_writes(source)

        self.assertEqual(found, opaque_write.PythonWrites((), unresolved=True))

    def test_string_and_frame_methods_named_like_path_writers_give_no_write(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("s = load()\ns.replace('a', 'b')", "df = load()\ndf.rename(columns={'a': 'b'})")
        for source in sources:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found, opaque_write.PythonWrites((), unresolved=False))

    def test_literal_writes_keep_their_path_and_content(self) -> None:
        """Feed input, check the return value."""
        source = "p = 'notes.txt'\nopen(p, 'w').write('y')\nopen('out.txt', 'w')"

        writes = opaque_write.python_literal_writes(source)

        self.assertEqual({write.path for write in writes}, {"notes.txt", "out.txt"})


class TeammateNamesAtTheTestGate(InMemoryHookCase):
    files = PROJECT_FILES

    def write_test(self, agent_id: str, agent_type: str | None) -> tuple:
        tool_input = {"file_path": str(self.work / NEW_TEST_FILE), "content": BEHAVIOR_TEST}
        payload = {"cwd": str(self.work), "tool_name": "Write", "agent_id": agent_id,
                   "tool_input": tool_input}
        if agent_type is not None:
            payload["agent_type"] = agent_type
        response = self.respond("PreToolUse", payload)
        return decision_of(response), TEST_GATE in self.ledger_rules(self.work / NEW_TEST_FILE)

    def spawn(self, agent_id: str, agent_type: str) -> None:
        payload = {"cwd": str(self.work), "agent_id": agent_id, "agent_type": agent_type}
        self.respond("SubagentStart", payload)

    def test_teammate_whose_name_is_the_test_writer_type_is_refused(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.write_test(teammate_id(TEST_WRITER), TEST_WRITER)

        self.assertEqual(verdict, (DENY, True))

    def test_teammate_with_any_other_name_is_refused(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        verdict = self.write_test(teammate_id("tw-docs"), "tw-docs")

        self.assertEqual(verdict, (DENY, True))

    def test_teammate_name_matches_its_id_after_the_name_cleanup(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        verdict = self.write_test(teammate_id("adw-lightadw-test-writer"), PLUGIN_TEST_WRITER)

        self.assertEqual(verdict, (DENY, True))

    def test_remembered_teammate_name_is_refused(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        self.spawn(teammate_id(TEST_WRITER), TEST_WRITER)

        verdict = self.write_test(teammate_id(TEST_WRITER), None)

        self.assertEqual(verdict, (DENY, True))

    def test_unnamed_test_writer_may_write_a_test(self) -> None:
        """Use a parameterized test for several inputs."""
        for agent_type in (PLUGIN_TEST_WRITER, TEST_WRITER):
            with self.subTest(agent_type=agent_type):
                verdict = self.write_test(UNNAMED_ID, agent_type)

                self.assertEqual(verdict, (None, False))

    def test_remembered_unnamed_test_writer_may_write_a_test(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        self.spawn(UNNAMED_ID, PLUGIN_TEST_WRITER)

        verdict = self.write_test(UNNAMED_ID, None)

        self.assertEqual(verdict, (None, False))


class DuplicateFilesInTheBatch(InMemoryHookCase):
    files = {"pyproject.toml": "[project]\nname = \"fixture\"\n", "dup/first.txt": SHARED_BODY,
             "dup/second.txt": SHARED_BODY}

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        scratch = cls.root / "scratch"
        scratch.mkdir()
        (scratch / "first.txt").write_text(SHARED_BODY, encoding="utf-8")
        (scratch / "second.txt").write_text(SHARED_BODY, encoding="utf-8")

    def batch_rules(self, folder) -> set:
        calls = [{"tool_name": "Write", "tool_use_id": "write-" + name, "tool_response": {},
                  "tool_input": {"file_path": str(folder / name), "content": SHARED_BODY}}
                 for name in ("first.txt", "second.txt")]
        self.respond("PostToolBatch", {"cwd": str(self.work), "tool_calls": calls})
        return {rule for rule, _ in rule_outcomes(self.state, self.session())}

    def test_identical_scratch_files_outside_the_project_give_no_duplicate_row(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        rules = self.batch_rules(self.root / "scratch")

        self.assertNotIn(DUPLICATE, rules)

    def test_identical_files_inside_the_project_give_a_duplicate_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        rules = self.batch_rules(self.work / "dup")

        self.assertIn(DUPLICATE, rules)


if __name__ == "__main__":
    unittest.main()
