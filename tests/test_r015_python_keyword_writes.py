import json
import unittest
from hashlib import sha256

from in_memory_hook import DENY, TEST_WRITER, InMemoryHookCase, decision_of
from lib import opaque_write
from lib.opaque_write import LiteralWrite, PythonWrites


TEST_GATE = "test_write_gate"
CONFIG_SEAL = "config_seal"
STATE_MUTATION = "state_mutation"
WRITE_UNPROVEN = "write_unproven"
PLUGIN_TEST_WRITER = "adw-light:" + TEST_WRITER
CONFIG = ".agent-discipline.json"
TEST_FILE = "tests/test_x.py"
NEW_TEST_FILE = "tests/test_y.py"
UNIT_TEST_FILE = "tests/x.py"
IMPORTS = "import io, os, shutil, sys\nfrom pathlib import Path\n"
PROJECT_FILES = {"pyproject.toml": "[project]\nname = \"fixture\"\n", TEST_FILE: "x = 1\n",
                 "notes.txt": "notes\n"}
UNREAD_TEST_WRITE = "s = str(len(sys.argv))\nopen('" + TEST_FILE + "', 'w').write(s)"

CONFIG_WRITES = (
    "open(file='" + CONFIG + "', mode='w').write('{}')",
    "shutil.copy(src='notes.txt', dst='" + CONFIG + "')",
    "Path('notes.txt').rename(target='" + CONFIG + "')",
)
TEST_WRITES = (
    "open(file='" + TEST_FILE + "', mode='w').write('x')",
    "io.open(file='" + TEST_FILE + "', mode='w').write('x')",
    "os.open(path='" + TEST_FILE + "', flags=os.O_WRONLY | os.O_CREAT)",
    "os.open('" + TEST_FILE + "', os.O_RDWR)",
    "Path('" + TEST_FILE + "').write_text(data='x')",
    "os.rename(src='notes.txt', dst='" + NEW_TEST_FILE + "')",
    "shutil.move(src='notes.txt', dst='" + NEW_TEST_FILE + "')",
    "Path('notes.txt').replace(target='" + NEW_TEST_FILE + "')",
    "os.remove(path='" + TEST_FILE + "')",
)
TEST_READS = (
    "open(file='" + TEST_FILE + "').read()",
    "open(file='" + TEST_FILE + "', mode='r').read()",
    "os.open(path='" + TEST_FILE + "', flags=os.O_RDONLY)",
    "os.open('" + TEST_FILE + "', 0)",
    "Path('" + TEST_FILE + "').open(mode='r').read()",
)


def heredoc(body: str) -> str:
    return "python3 - <<'EOF'\n" + IMPORTS + body + "\nEOF"


class KeywordWriteHarness(InMemoryHookCase):
    files = PROJECT_FILES
    case = ""

    def session(self) -> str:
        return "s" + sha256((self.id() + self.case).encode()).hexdigest()[:16]

    def pre_tool(self, call: dict, agent_type: str | None) -> tuple:
        self.case = json.dumps(call) + str(agent_type)
        payload = {"cwd": str(self.work), **call}
        if agent_type is not None:
            payload["agent_type"] = agent_type
        return decision_of(self.respond("PreToolUse", payload)), self.reported_rules()

    def python(self, body: str, agent_type: str | None = None) -> tuple:
        return self.pre_tool({"tool_name": "Python", "tool_input": {"code": IMPORTS + body}}, agent_type)

    def shell(self, body: str, agent_type: str | None = None) -> tuple:
        return self.pre_tool({"tool_name": "Bash", "tool_input": {"command": heredoc(body)}}, agent_type)

    def session_rules(self) -> set:
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        rows = (json.loads(line) for line in lines if line.strip())
        return {row.get("rule") for row in rows if row.get("session_id") == self.session()}


class KeywordWritesRefused(KeywordWriteHarness):
    def test_python_tool_keyword_writes_to_the_project_config_are_sealed(self) -> None:
        """Use a parameterized test for several inputs."""
        for body in CONFIG_WRITES:
            with self.subTest(body=body):
                decision, rules = self.python(body)

                self.assertEqual((decision, CONFIG_SEAL in rules), (DENY, True))

    def test_heredoc_keyword_writes_to_the_project_config_are_sealed(self) -> None:
        """Use a parameterized test for several inputs."""
        for body in CONFIG_WRITES:
            with self.subTest(body=body):
                decision, rules = self.shell(body)

                self.assertEqual((decision, CONFIG_SEAL in rules), (DENY, True))

    def test_python_tool_keyword_writes_to_a_test_are_refused(self) -> None:
        """Use a parameterized test for several inputs."""
        for body in TEST_WRITES:
            with self.subTest(body=body):
                decision, rules = self.python(body)

                self.assertEqual((decision, TEST_GATE in rules), (DENY, True))

    def test_heredoc_keyword_writes_to_a_test_are_refused(self) -> None:
        """Use a parameterized test for several inputs."""
        for body in TEST_WRITES:
            with self.subTest(body=body):
                decision, rules = self.shell(body)

                self.assertEqual((decision, TEST_GATE in rules), (DENY, True))

    def test_python_tool_write_of_unread_content_to_a_test_is_refused(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        decision, rules = self.python(UNREAD_TEST_WRITE)

        self.assertEqual((decision, TEST_GATE in rules), (DENY, True))

    def test_python_tool_keyword_open_on_a_state_folder_file_is_refused(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        body = "open(file=" + repr(str(self.state / "notes.json")) + ", mode='w').write('{}')"

        decision, rules = self.python(body)

        self.assertEqual((decision, STATE_MUTATION in rules), (DENY, True))


class KeywordWritesAllowed(KeywordWriteHarness):
    def test_test_writer_may_write_unread_content_to_a_test_with_an_unproven_row(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        decision, _ = self.python(UNREAD_TEST_WRITE, agent_type=PLUGIN_TEST_WRITER)

        self.assertEqual((decision, WRITE_UNPROVEN in self.session_rules()), (None, True))

    def test_keyword_and_flag_reads_of_a_test_pass(self) -> None:
        """Use a parameterized test for several inputs."""
        for body in TEST_READS:
            with self.subTest(body=body):
                decision, rules = self.python(body)

                self.assertEqual((decision, TEST_GATE in rules), (None, False))

    def test_keyword_write_to_a_test_in_the_system_temp_folder_passes(self) -> None:
        """Use a parameterized test for several inputs."""
        scratch_test = str(self.root / "scratch" / TEST_FILE)
        body = "open(file=" + repr(scratch_test) + ", mode='w').write('x')"
        for channel in (self.python, self.shell):
            with self.subTest(channel=channel.__name__):
                decision, rules = channel(body)

                self.assertEqual((decision, rules), (None, []))

    def test_unread_content_to_a_file_outside_the_tests_passes(self) -> None:
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        decision, rules = self.python("s = str(len(sys.argv))\nopen('docs/notes.txt', 'w').write(s)")

        self.assertEqual((decision, rules), (None, []))

    def test_write_to_an_argument_path_passes_with_an_unproven_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        decision, _ = self.python("open(sys.argv[1], 'w').write('x')")

        self.assertEqual((decision, WRITE_UNPROVEN in self.session_rules()), (None, True))


class PythonWriteReading(unittest.TestCase):
    def test_opened_file_write_returns_its_path_once_with_the_written_text(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("p = '" + UNIT_TEST_FILE + "'\nopen(p, 'w').write('x')",
                   "open(file='" + UNIT_TEST_FILE + "', mode='w').write('x')",
                   "from pathlib import Path\nPath('" + UNIT_TEST_FILE + "').open('w').write('x')")
        for source in sources:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found, PythonWrites((LiteralWrite(UNIT_TEST_FILE, "x"),), unresolved=False))

    def test_named_keyword_path_beats_a_keyword_spread(self) -> None:
        """Feed input, check the return value."""
        source = "open(**opts, file='" + UNIT_TEST_FILE + "', mode='w').write('x')"

        found = opaque_write.python_writes(source)

        self.assertEqual(found, PythonWrites((LiteralWrite(UNIT_TEST_FILE, "x"),), unresolved=False))

    def test_spread_at_or_before_the_path_position_leaves_the_path_unresolved(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("open(*args).write('x')", "import shutil\nshutil.copy('a', *dsts)",
                   "import shutil\nshutil.copy(*pair)")
        for source in sources:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found.unresolved, True)

    def test_a_literal_dict_spread_with_constant_keys_reads_like_keywords(self) -> None:
        """Feed input, check the return value."""
        source = "open(**{'file': '" + UNIT_TEST_FILE + "', 'mode': 'w'})"

        found = opaque_write.python_writes(source)

        self.assertEqual(({write.path for write in found.writes}, found.unresolved), ({UNIT_TEST_FILE}, False))

    def test_flag_open_with_an_unknown_or_writing_flag_is_a_write(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("import os\nos.open('" + UNIT_TEST_FILE + "', flags)",
                   "import os\nos.open('" + UNIT_TEST_FILE + "', 1)")
        for source in sources:
            with self.subTest(source=source):
                paths = {write.path for write in opaque_write.python_writes(source).writes}

                self.assertEqual(paths, {UNIT_TEST_FILE})

    def test_read_only_flag_opens_give_no_write(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("import os\nos.open('" + UNIT_TEST_FILE + "', 0)",
                   "import os\nos.open('" + UNIT_TEST_FILE + "', os.O_RDONLY | os.O_CLOEXEC)")
        for source in sources:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found, PythonWrites((), unresolved=False))

    def test_string_and_frame_methods_named_like_path_writers_give_no_write(self) -> None:
        """Use a parameterized test for several inputs."""
        sources = ("'abc'.replace('a', 'b')", "df = load()\ndf.rename(columns={'a': 'b'})")
        for source in sources:
            with self.subTest(source=source):
                found = opaque_write.python_writes(source)

                self.assertEqual(found, PythonWrites((), unresolved=False))


if __name__ == "__main__":
    unittest.main()
