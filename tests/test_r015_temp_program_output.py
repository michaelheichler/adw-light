import os
import unittest
from hashlib import sha256
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase, run_hook

BANNED_DASH = "banned_dash"
DASH = "—"
DASHED = f"first entry {DASH} second part\nanother {DASH} entry\n"
SCRIPT = "print(1)\n"
OTHER_AGENT = "a0ther0agent"
PROJECT_FILES = {
    "pyproject.toml": '[project]\nname = "fixture"\n',
    "tool.cjs": "console.log(1)\n",
    "tools/x.py": SCRIPT,
    "gen.py": SCRIPT,
    "notes.md": DASHED,
    "agent.md": DASHED,
    "run.sh": "echo 1\n",
}
TEMP_TARGETS = ("out.json", "out.txt", "a.txt", "a.md", "x.md", "x.txt")
LAUNDERED_OUTPUT = (
    "node tool.cjs | cat agent.md > $TMPDIR/x.txt",
    "emit(){ cat agent.md; }; emit > $TMPDIR/x.txt",
    "shopt -s expand_aliases; alias emit='python3 gen.py'; emit > $TMPDIR/x.txt",
    "exec 0<gen.py; python3 > $TMPDIR/x.txt",
    "xargs python3 gen.py > $TMPDIR/x.txt",
    "node tool.cjs | tee $TMPDIR/x.txt",
    "python3 -m mod > $TMPDIR/x.txt",
)
GITNEXUS_TAIL = (
    "node tool.cjs detect-changes --scope compare --base-ref 620dc9c --repo . "
    '> "$TMPDIR/x.txt" 2>"$TMPDIR/x.err"; echo exit $?; tail -3 $TMPDIR/x.err'
)
FOREIGN_REDIRECT_OUTPUT = (
    "node tool.cjs 3>&1 > $TMPDIR/x.txt",
    "node tool.cjs > $TMPDIR/x.txt 3<agent.md",
    "node tool.cjs <agent.md > $TMPDIR/x.txt",
    "node tool.cjs >> $TMPDIR/x.txt",
)
SAME_CALL_SCRIPT = (
    "cat > $TMPDIR/g.py <<'EOF' && python3 $TMPDIR/g.py > $TMPDIR/x.md\n" + SCRIPT + "EOF"
)


class TempProgramOutputInTheBatch(InMemoryHookCase):
    files = PROJECT_FILES
    root: Path
    home: Path
    state: Path
    work: Path
    temp: Path
    case = ""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.temp = cls.root / "tmp"
        cls.temp.mkdir()
        for name in TEMP_TARGETS:
            (cls.temp / name).write_text(DASHED, encoding="utf-8")
        (cls.temp / "g.py").write_text(SCRIPT, encoding="utf-8")
        (cls.work / "out.txt").write_text(DASHED, encoding="utf-8")

    def session(self) -> str:
        return "s" + sha256((self.id() + self.case).encode()).hexdigest()[:16]

    def respond(self, event: str, payload: dict) -> dict:
        body = {"session_id": self.session(), "hook_event_name": event, **payload}
        environment = {
            "HOME": str(self.home),
            "PATH": os.environ.get("PATH", ""),
            "TMPDIR": str(self.temp),
        }
        with mock.patch.dict(os.environ, environment, clear=True):
            return run_hook(event, body, state_dir=self.state, git_view=self.git_view())

    def record_write(self, path: Path, agent_id: str) -> None:
        tool_input = {"file_path": str(path), "content": SCRIPT}
        payload = {"cwd": str(self.work), "tool_name": "Write", "tool_use_id": "write-1",
                   "tool_response": {}, "tool_input": tool_input}
        if agent_id:
            payload["agent_id"] = agent_id
        self.respond("PostToolUse", payload)

    def begin(self, case: str) -> None:
        self.case = case
        self.start_session()

    def post_batch(self, command: str, target: Path) -> set:
        call = {"tool_name": "Bash", "tool_use_id": "bash-1", "tool_response": {},
                "tool_input": {"command": command}}
        self.respond("PostToolBatch", {"cwd": str(self.work), "tool_calls": [call]})
        return self.ledger_rules(target)

    def batch_rules(self, command: str, target: Path) -> set:
        self.begin(command)
        return self.post_batch(command, target)

    def test_untouched_program_output_into_a_temp_file_gives_no_batch_row(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ('node tool.cjs > "$TMPDIR/out.json"', "out.json"),
            (f'cd {self.work} && node tool.cjs > "$TMPDIR/out.json"', "out.json"),
            ("python3 tools/x.py > $TMPDIR/out.txt 2>&1", "out.txt"),
            ("python3 gen.py > $TMPDIR/x.md", "x.md"),
        )
        for command, name in cases:
            with self.subTest(command=command):
                self.assertEqual(self.batch_rules(command, self.temp / name), set())

    def test_literal_text_redirected_into_a_temp_file_keeps_banned_dash(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            (f'echo "a {DASH} b" > $TMPDIR/a.txt', "a.txt"),
            (f"cat > $TMPDIR/a.md <<'EOF'\na {DASH} b\nEOF", "a.md"),
            (f"python3 -c \"print('a {DASH} b')\" > $TMPDIR/a.txt", "a.txt"),
        )
        for command, name in cases:
            with self.subTest(command=command):
                self.assertIn(BANNED_DASH, self.batch_rules(command, self.temp / name))

    def test_script_any_agent_of_the_session_wrote_keeps_banned_dash(self) -> None:
        """Use a parameterized test for several inputs."""
        for agent_id in ("", OTHER_AGENT):
            with self.subTest(agent_id=agent_id):
                self.begin("authored-by-" + agent_id)
                self.record_write(self.work / "gen.py", agent_id)

                rules = self.post_batch("python3 gen.py > $TMPDIR/x.md", self.temp / "x.md")

                self.assertIn(BANNED_DASH, rules)

    def test_script_written_in_the_same_call_keeps_banned_dash(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        rules = self.batch_rules(SAME_CALL_SCRIPT, self.temp / "x.md")

        self.assertIn(BANNED_DASH, rules)

    def test_hidden_writer_in_the_same_call_keeps_banned_dash(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            "node tool.cjs > $TMPDIR/x.txt && cp notes.md $TMPDIR/x.txt",
            "node tool.cjs > $TMPDIR/x.txt; stamp=$(date)",
        )
        for command in cases:
            with self.subTest(command=command):
                self.assertIn(BANNED_DASH, self.batch_rules(command, self.temp / "x.txt"))

    def test_laundered_or_reshaped_program_output_keeps_banned_dash(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in LAUNDERED_OUTPUT:
            with self.subTest(command=command):
                self.assertIn(BANNED_DASH, self.batch_rules(command, self.temp / "x.txt"))

    def test_path_prefix_run_of_a_session_written_script_keeps_banned_dash(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        command = "PATH=.:$PATH run.sh > $TMPDIR/x.txt"
        self.begin(command)
        self.record_write(self.work / "run.sh", "")

        rules = self.post_batch(command, self.temp / "x.txt")

        self.assertIn(BANNED_DASH, rules)

    def test_filter_stage_and_gitnexus_shape_into_a_temp_file_give_no_batch_row(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            "node tool.cjs | grep pattern > $TMPDIR/x.txt",
            f"cd {self.work} && {GITNEXUS_TAIL}",
        )
        for command in cases:
            with self.subTest(command=command):
                self.assertEqual(self.batch_rules(command, self.temp / "x.txt"), set())

    def test_extra_descriptor_input_or_append_redirect_keeps_banned_dash(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in FOREIGN_REDIRECT_OUTPUT:
            with self.subTest(command=command):
                self.assertIn(BANNED_DASH, self.batch_rules(command, self.temp / "x.txt"))

    def test_stderr_joined_to_stdout_into_a_temp_file_gives_no_batch_row(self) -> None:
        """Feed input, check the return value."""
        rules = self.batch_rules("node tool.cjs > $TMPDIR/x.txt 2>&1", self.temp / "x.txt")

        self.assertEqual(rules, set())

    def test_program_output_into_a_project_file_keeps_banned_dash(self) -> None:
        """Use a parameterized test for several inputs."""
        for command in ("node tool.cjs > out.txt", f"cd {self.work} && node tool.cjs > out.txt"):
            with self.subTest(command=command):
                self.assertIn(BANNED_DASH, self.batch_rules(command, self.work / "out.txt"))


if __name__ == "__main__":
    unittest.main()
