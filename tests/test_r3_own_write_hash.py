import hashlib
import shlex
from pathlib import Path

from in_memory_hook import InMemoryHookCase
from lib import own_writes


class OwnWriteHashTests(InMemoryHookCase):
    state: Path
    work: Path

    def record_write(self, tool_name, tool_input, path, content, agent_id):
        payload = {
            "cwd": str(self.work),
            "tool_name": tool_name,
            "tool_input": tool_input,
            "agent_id": agent_id,
        }
        self.respond("PreToolUse", payload)
        path.write_bytes(content)
        tool_response = (
            {"filePath": str(path)}
            if tool_name != "Bash"
            else {"stdout": "", "stderr": ""}
        )
        self.respond("PostToolUse", {**payload, "tool_response": tool_response})

    def stored_hash(self, agent_id, path):
        return own_writes.stored_hash(self.session(), agent_id, path, self.state)

    def test_write_and_edit_store_the_hash_by_session_agent_and_path(self):
        """Use state based if it changes state that a client can see."""
        write_path = self.work / "written.json"
        edit_path = self.work / "edited.json"
        edit_path.write_bytes(b'{"value": 1}\n')
        write_bytes = b'{"value": 2}\n'
        edit_bytes = b'{"value": 3}\n'
        self.record_write(
            "Write",
            {"file_path": str(write_path), "content": write_bytes.decode()},
            write_path,
            write_bytes,
            "agent-a",
        )
        self.record_write(
            "Edit",
            {
                "file_path": str(edit_path),
                "old_string": '{"value": 1}',
                "new_string": '{"value": 3}',
            },
            edit_path,
            edit_bytes,
            "agent-a",
        )

        self.assertEqual(
            (
                hashlib.sha256(write_bytes).hexdigest(),
                hashlib.sha256(edit_bytes).hexdigest(),
            ),
            (
                self.stored_hash("agent-a", write_path),
                self.stored_hash("agent-a", edit_path),
            ),
        )

    def test_two_agents_writing_the_same_path_keep_separate_hashes(self):
        """Use state based if it changes state that a client can see."""
        path = self.work / "shared.json"
        first_bytes = b'{"agent": 1}\n'
        second_bytes = b'{"agent": 2}\n'
        self.record_write(
            "Write",
            {"file_path": str(path), "content": first_bytes.decode()},
            path,
            first_bytes,
            "agent-a",
        )
        self.record_write(
            "Write",
            {"file_path": str(path), "content": second_bytes.decode()},
            path,
            second_bytes,
            "agent-b",
        )

        self.assertEqual(
            (
                hashlib.sha256(first_bytes).hexdigest(),
                hashlib.sha256(second_bytes).hexdigest(),
            ),
            (self.stored_hash("agent-a", path), self.stored_hash("agent-b", path)),
        )

    def test_parsed_shell_write_stores_the_hash(self):
        """Use state based if it changes state that a client can see."""
        path = self.work / "shell.json"
        content = b'{"shell": true}\n'
        command = (
            f"printf %s {shlex.quote(content.decode())} > {shlex.quote(str(path))}"
        )
        self.record_write("Bash", {"command": command}, path, content, "agent-shell")

        self.assertEqual(
            hashlib.sha256(content).hexdigest(), self.stored_hash("agent-shell", path)
        )
