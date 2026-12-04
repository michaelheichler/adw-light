import ast
import builtins
import importlib.util
import io
import json
import os
import runpy
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CONFIG_NAME = ".agent-discipline.json"
EVENT = "UserPromptExpansion"
CODEX_EVENT = "UserPromptSubmit"
COMMAND = "adw-light:config"
BLOCK = "block"
PROHIBITED_MODULES = {"lib.after_run", "lib.after_run_config"}


def load_hook():
    hook_path = ROOT / "hooks" / "adw_config.py"
    spec = importlib.util.spec_from_file_location("r12_adw_config_hook", hook_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(hook_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HOOK = load_hook()


def slash_payload(cwd):
    return {
        "hook_event_name": EVENT,
        "expansion_type": "slash_command",
        "command_source": "plugin",
        "command_name": COMMAND,
        "command_args": "rule filler enforce",
        "cwd": str(cwd),
        "session_id": "session-1",
    }


def codex_payload(cwd):
    return {
        "hook_event_name": CODEX_EVENT,
        "prompt": "$adw-config rule filler enforce",
        "cwd": str(cwd),
        "session_id": "session-1",
    }


def reject_after_run_imports(original_import):
    def checked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in PROHIBITED_MODULES:
            raise AssertionError(name)
        return original_import(name, globals, locals, fromlist, level)

    return checked_import


def private_engine_member_names(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    module_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "lib"
        for alias in node.names
    }
    qualified_names = {
        f"{node.value.id}.{node.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in module_names
        and node.attr.startswith("_")
    }
    imported_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.module.startswith("lib.")
        for alias in node.names
        if alias.name.startswith("_")
    }
    return sorted(qualified_names | imported_names)


class ConfigCommandRegressionTests(unittest.TestCase):
    project: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.project = Path(workspace.name).resolve()
        environment = mock.patch.dict(os.environ, {"ADW_STATE_ROOT": str(cls.project / "state")})
        environment.start()
        cls.addClassCleanup(environment.stop)

    def setUp(self):
        (self.project / CONFIG_NAME).unlink(missing_ok=True)

    def test_slash_command_with_a_session_id_writes_the_config_and_exits_zero(self):
        """Fast feedback. The test runs quickly."""
        response, status = HOOK.respond(EVENT, slash_payload(self.project))

        stored = json.loads((self.project / CONFIG_NAME).read_text(encoding="utf-8"))
        expected = (BLOCK, True, 0, {"rule_gates": {"filler": "enforce"}})
        actual = response.get("decision"), bool(response.get("reason")), status, stored
        self.assertEqual(actual, expected)

    def test_codex_prompt_with_a_session_id_writes_the_config_and_exits_zero(self):
        """Fast feedback. The test runs quickly."""
        response, status = HOOK.respond(CODEX_EVENT, codex_payload(self.project))

        stored = json.loads((self.project / CONFIG_NAME).read_text(encoding="utf-8"))
        expected = (BLOCK, True, 0, {"rule_gates": {"filler": "enforce"}})
        actual = response.get("decision"), bool(response.get("reason")), status, stored
        self.assertEqual(actual, expected)

    def test_config_command_loads_no_after_run_module(self):
        """Fast feedback. The test runs quickly."""
        guarded_import = reject_after_run_imports(builtins.__import__)

        with mock.patch("builtins.__import__", side_effect=guarded_import):
            response, status = HOOK.respond(EVENT, slash_payload(self.project))

        self.assertEqual((response.get("decision"), status), (BLOCK, 0))

    def test_config_hook_source_names_no_private_engine_function(self):
        """Stay on the public API. Do not make a private method public to test it."""
        hook_path = ROOT / "hooks" / "adw_config.py"

        private_names = private_engine_member_names(hook_path)

        self.assertEqual(private_names, [])

    def test_command_entrypoint_reports_unexpected_error_without_traceback(self):
        """A test must verify what the code does for its client, never how it does it."""
        hook_path = ROOT / "hooks" / "adw_config.py"
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            mock.patch.object(
                sys,
                "argv",
                [str(hook_path), EVENT, "--host", "claude"],
            ),
            mock.patch.object(
                sys,
                "stdin",
                io.StringIO(json.dumps(slash_payload(self.project))),
            ),
            mock.patch(
                "lib.state_recovery.atomic_write",
                side_effect=RuntimeError("write failed"),
            ),
            self.assertRaises(SystemExit) as exited,
        ):
            runpy.run_path(str(hook_path), run_name="__main__")

        response = json.loads(stdout.getvalue())
        refusal = stderr.getvalue()
        self.assertEqual(response.get("decision"), BLOCK)
        self.assertNotEqual(exited.exception.code, 0)
        self.assertEqual(len(refusal.splitlines()), 1)
        self.assertIn("RuntimeError", refusal)
        self.assertNotIn("Traceback", refusal)


if __name__ == "__main__":
    unittest.main()
