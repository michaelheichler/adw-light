import contextlib
import importlib.util
import io
import json
import types
import unittest
from importlib import import_module
from pathlib import Path

from in_memory_hook import InMemoryHookCase
from lib import catalog_actions, catalog_de, config, finding_output, scanner
from lib.catalog_actions import notice_template
from lib.prose_language import ENGLISH, GERMAN


def nested(depth: int) -> object:
    value: object = "leaf"
    for _ in range(depth):
        value = [value]
    return value


pre_python = import_module("pre_python")
ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((ROOT / "engine" / "lib" / "mcp_contract.json").read_text(encoding="utf-8"))
SLASH = "UserPromptExpansion"
WRITE_TOOL = "mcp__files__write_file"
READ_TOOL = "mcp__files__read_file"
MARKER_RULE = "deferred_work_comment"
LEGACY_FAMILY = sorted(config.GATE_FAMILIES)[0]
CONFIG_FILES = {
    "config_depth": json.dumps({"a": nested(config.MAX_PROJECT_CONFIG_DEPTH + 2)}),
    "config_delimiters": '{"a": [}',
    "config_no_object": "[]",
    "config_legacy_family": json.dumps({LEGACY_FAMILY: "yes"}),
    "config_invalid_json": '{"a": nope}',
    "config_size": " " * (config.MAX_PROJECT_CONFIG_BYTES + 1),
    "config_unreadable": "{}",
}
UNREADABLE = "config_unreadable"
NOT_FILE = "config_not_file"
CONFIG_KEYS = (*CONFIG_FILES, NOT_FILE)
MARKER_CASES = (
    ("# FIXME: fix stuff\n", catalog_actions.VARIANTS[f"{MARKER_RULE}:fixme"]),
    ("# HACK: fix stuff\n", catalog_actions.VARIANTS[f"{MARKER_RULE}:hack"]),
    ("# TODO: fix stuff\n", catalog_actions.ACTIONS[MARKER_RULE]),
)
GERMAN_MARKER_CASES = (
    ("# FIXME: fix stuff\n", catalog_de.VARIANTS[f"{MARKER_RULE}:fixme"]),
    ("# HACK: fix stuff\n", catalog_de.VARIANTS[f"{MARKER_RULE}:hack"]),
    ("# TODO: fix stuff\n", catalog_de.RULES[MARKER_RULE].action),
)


def load_config_hook() -> types.ModuleType:
    hook_path = ROOT / "hooks" / "adw_config.py"
    spec = importlib.util.spec_from_file_location("r015_adw_config_hook", hook_path)
    if spec is None or spec.loader is None:
        raise ImportError(hook_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONFIG_HOOK = load_config_hook()


def instruction(key: str) -> str:
    return notice_template(key).rpartition("}")[2]


def show_payload(cwd: object, arguments: object = "show") -> dict:
    return {
        "hook_event_name": SLASH, "expansion_type": "slash_command", "command_source": "plugin",
        "command_name": CONFIG_HOOK.NAME, "command_args": arguments, "cwd": str(cwd),
    }


def marker_rows(source: str) -> list[dict]:
    rows = scanner.scan_all("probe.py", "value = 1\n" + source, None)
    return [row for row in rows if row["rule"] == MARKER_RULE]


def marker_actions(source: str) -> list[str]:
    return [row["action"] for row in marker_rows(source)]


def tagged_marker_rows(source: str, language: str) -> list[dict]:
    return [{**row, "language": language} for row in marker_rows(source)]


class ModuleFolderCase(InMemoryHookCase):
    work: Path


def write_configs(work: Path) -> None:
    for key, text in CONFIG_FILES.items():
        (work / key).mkdir()
        (work / key / config.CONFIG_NAME).write_text(text, encoding="utf-8")


class ConfigErrorsEndWithTheirInstruction(ModuleFolderCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        write_configs(cls.work)
        (cls.work / UNREADABLE / config.CONFIG_NAME).chmod(0)
        cls.addClassCleanup((cls.work / UNREADABLE / config.CONFIG_NAME).chmod, 0o600)
        (cls.work / NOT_FILE / config.CONFIG_NAME).mkdir(parents=True)

    def test_each_config_load_error_ends_the_config_reply_with_its_instruction(self) -> None:
        """Use a parameterized test for several inputs."""
        for key in CONFIG_KEYS:
            with self.subTest(key=key):
                reply, status = CONFIG_HOOK.respond(SLASH, show_payload(self.work / key))
                ending = reply["reason"].endswith(instruction(key))
                self.assertEqual((status, ending), (CONFIG_HOOK.REFUSED_STATUS, True))

    def test_an_unexpected_failure_ends_the_reply_with_the_command_failed_instruction(self) -> None:
        """For a text-producing function, assert on a transformation of the input."""
        reply, status = CONFIG_HOOK.respond(SLASH, show_payload(self.work, arguments=0))

        expected = catalog_actions.notice_text("config_command_failed", failure=TypeError.__name__)
        self.assertEqual((status, reply["reason"]), (CONFIG_HOOK.REFUSED_STATUS, expected))

    def test_a_valid_config_shows_without_a_refusal(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        _reply, status = CONFIG_HOOK.respond(SLASH, show_payload(self.work))

        self.assertEqual(status, 0)


class PythonCausesEndTheDenyReason(ModuleFolderCase):
    def python_reason(self, extra: dict) -> str:
        payload = {
            "session_id": self.session(), "hook_event_name": "PreToolUse",
            "cwd": str(self.work), "tool_name": "Python", **extra,
        }
        return pre_python.run(payload)["hookSpecificOutput"]["permissionDecisionReason"]

    def test_a_call_without_tool_input_ends_with_the_python_no_input_instruction(self) -> None:
        """Assert on behavior the name or literal produces."""
        reason = self.python_reason({})

        self.assertTrue(reason.endswith(instruction("python_no_input")))

    def test_blank_code_ends_with_the_python_no_code_instruction(self) -> None:
        """Assert on behavior the name or literal produces."""
        reason = self.python_reason({"tool_input": {"code": "  "}})

        self.assertTrue(reason.endswith(instruction("python_no_code")))


class McpArgumentCausesEndTheDenyReason(ModuleFolderCase):
    def mcp_reason(self, tool_input: dict) -> str:
        payload = {"cwd": str(self.work), "tool_name": WRITE_TOOL, "tool_input": tool_input}
        with contextlib.redirect_stderr(io.StringIO()):
            response = self.respond("PreToolUse", payload)
        return response["hookSpecificOutput"]["permissionDecisionReason"]

    def test_each_rejected_mcp_argument_ends_the_deny_reason_with_its_instruction(self) -> None:
        """Use a parameterized test for several inputs."""
        cases = (
            ("mcp_uri_not_local", {"file_path": "file://server/share/x.txt"}),
            ("mcp_uri_percent", {"file_path": f"file://{self.work}/a%zz"}),
            ("mcp_inspection_limit", {"items": nested(CONTRACT["max_argument_depth"] + 2)}),
        )
        for key, tool_input in cases:
            with self.subTest(key=key):
                self.assertTrue(self.mcp_reason(tool_input).endswith(instruction(key)))

    def test_a_local_file_uri_is_not_denied(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        tool_input = {"path": f"file://{self.work}/notes.txt"}
        payload = {"cwd": str(self.work), "tool_name": READ_TOOL, "tool_input": tool_input}

        response = self.respond("PreToolUse", payload)

        self.assertNotIn("hookSpecificOutput", response)


class WorkMarkersPickTheirOwnAction(unittest.TestCase):
    def test_each_work_marker_tag_gets_its_own_action_variant(self) -> None:
        """Use a parameterized test for several inputs."""
        for source, expected in MARKER_CASES:
            with self.subTest(source=source):
                self.assertEqual(marker_actions(source), [expected])

    def test_a_well_formed_todo_marker_gets_no_marker_row(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        actions = marker_actions("# TODO: Cache the index to cut startup time.\n")

        self.assertEqual(actions, [])


class GermanWorkMarkersKeepTheirVariant(unittest.TestCase):
    def test_a_german_marker_row_gets_the_german_text_of_its_tag_variant(self) -> None:
        """Use a parameterized test for several inputs."""
        for source, expected in GERMAN_MARKER_CASES:
            with self.subTest(source=source):
                rows = tagged_marker_rows(source, GERMAN)
                actions = [finding_output.localized(row)["action"] for row in rows]
                self.assertEqual(actions, [expected])

    def test_an_english_marker_row_stays_unchanged(self) -> None:
        """Use a parameterized test for several inputs."""
        for source, _expected in MARKER_CASES:
            with self.subTest(source=source):
                rows = tagged_marker_rows(source, ENGLISH)
                self.assertEqual([finding_output.localized(row) for row in rows], rows)


if __name__ == "__main__":
    unittest.main()
