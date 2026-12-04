import json
import re
import shlex
import shutil
import sys
from importlib import import_module
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase
from lib import session_state
from lib.temp_copies import source_key

FLAGGED_CONTENT = "We utilize this cache for builds.\n"
CHANGED_CONTENT = "We utilize this queue for builds.\n"
RULE_PATTERN = re.compile(r"\(([a-z][a-z0-9_]*)\)")


class TempCopyOwnerTests(InMemoryHookCase):
    root: Path
    source: Path
    state: Path
    work: Path

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = cls.root / "shared-source.md"

    def tool_payload(self, tool_name, tool_input, agent_id):
        return {
            "cwd": str(self.work),
            "tool_name": tool_name,
            "tool_input": tool_input,
            "agent_id": agent_id,
        }

    def write_source(self, agent_id, content):
        tool_input = {"file_path": str(self.source), "content": content}
        payload = self.tool_payload("Write", tool_input, agent_id)
        self.respond("PreToolUse", payload)
        self.source.write_text(content, encoding="utf-8")
        self.respond(
            "PostToolUse",
            {**payload, "tool_response": {"filePath": str(self.source)}},
        )

    def copy_source(self, agent_id):
        target = self.work / f"{self._testMethodName}-{agent_id}.md"
        command = f"cp {shlex.quote(str(self.source))} {shlex.quote(str(target))}"
        payload = self.tool_payload("Bash", {"command": command}, agent_id)
        self.respond("PreToolUse", payload)
        shutil.copyfile(self.source, target)
        response = self.respond(
            "PostToolUse",
            {**payload, "tool_response": {"stdout": "", "stderr": ""}},
        )
        return target, response

    def copy_result(self, agent_id):
        target, response = self.copy_source(agent_id)
        reported = frozenset(RULE_PATTERN.findall(json.dumps(response)))
        recorded = frozenset(filter(None, self.ledger_rules(target)))
        return recorded, reported

    def test_temp_ownership_works_with_only_flat_engine_library_imports(self):
        """A test must verify what the code does for its client, never how it does it."""
        project = Path(__file__).resolve().parents[1]
        search_path = [str(project / "engine" / "lib")] + [
            entry for entry in sys.path
            if not Path(entry or ".").resolve().is_relative_to(project)
        ]
        modules = {
            name: module for name, module in sys.modules.items()
            if name != "lib" and not name.startswith("lib.")
            and name not in {"temp_copies", "temp_authorship"}
        }

        with (
            mock.patch.object(sys, "path", search_path),
            mock.patch.dict(sys.modules, modules, clear=True),
        ):
            copies = import_module("temp_copies")
            authorship = import_module("temp_authorship")
            observed = (
                copies.source_key("source.md", self.work),
                authorship.authored_temp("", "agent-a", self.state),
            )

        self.assertEqual((str(self.work / "source.md"), frozenset()), observed)

    def test_copy_is_owned_when_its_source_hash_is_one_this_agent_wrote(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.write_source("agent-a", FLAGGED_CONTENT)

        result = self.copy_result("agent-a")

        self.assertEqual((frozenset({"utilize"}), frozenset({"utilize"})), result)

    def test_only_the_writer_of_the_copied_bytes_owns_the_copy(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.write_source("agent-a", FLAGGED_CONTENT)
        self.write_source("agent-b", CHANGED_CONTENT)

        result = self.copy_result("agent-a")

        self.assertEqual((frozenset(), frozenset({"utilize"})), result)

    def test_any_other_copy_is_imported_and_report_only(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.write_source("agent-a", FLAGGED_CONTENT)
        self.source.write_text(CHANGED_CONTENT, encoding="utf-8")

        result = self.copy_result("agent-a")

        self.assertEqual((frozenset(), frozenset({"utilize"})), result)

    def test_old_authored_set_state_loads_and_the_old_key_is_dropped(self):
        """Use state based if it changes state that a client can see."""
        self.source.write_text(FLAGGED_CONTENT, encoding="utf-8")
        state_root = self.state / "state"
        session_state.write_state(
            self.session(),
            {"authored_temp": [source_key(self.source)], "retained": True},
            state_root,
        )

        self.copy_result("agent-a")
        state = session_state.read_state(self.session(), state_root)

        self.assertEqual(
            (True, False),
            (state.get("retained"), "authored_temp" in state),
        )


if __name__ == "__main__":
    import unittest

    unittest.main()
