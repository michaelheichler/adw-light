from __future__ import annotations

import importlib
import json
import os
import shlex
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "engine"))

entry_api = importlib.import_module("adw_light")
run_hook = entry_api.run_hook
hookio = importlib.import_module("lib.hookio")
host_api = importlib.import_module("lib.host")
PARSE_FAILURE = hookio.PARSE_FAILURE
CLAUDE = host_api.CLAUDE
CODEX = host_api.CODEX
COWORK = host_api.COWORK
OMP = host_api.OMP
current_host = host_api.current_host
CLAUDE_RESPONSE_KEYS = frozenset({"systemMessage", "hookSpecificOutput"})
CODEX_RESPONSE_KEYS = frozenset({"hookSpecificOutput"})


def hook_commands(path: Path) -> tuple[tuple[str, ...], ...]:
    document = json.loads(path.read_text(encoding="utf-8"))
    commands = (
        hook["command"]
        for groups in document["hooks"].values()
        for group in groups
        for hook in group["hooks"]
    )
    return tuple(tuple(shlex.split(command)) for command in commands)


class HostWiringTests(unittest.TestCase):
    root: ClassVar[Path]
    state: ClassVar[Path]
    plugin: ClassVar[Path]

    @classmethod
    def setUpClass(cls) -> None:
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.state = cls.root / "state"
        cls.plugin = cls.root / "plugin"

    def environment(self, **flags: str) -> dict[str, str]:
        return {
            "HOME": str(self.root),
            "PATH": os.environ.get("PATH", ""),
            "ADW_STATE_ROOT": str(self.state),
            "CLAUDE_PLUGIN_ROOT": str(self.plugin),
            **flags,
        }

    def host_observation(
        self, family: str, **flags: str
    ) -> tuple[str, frozenset[str]]:
        with mock.patch.dict(os.environ, self.environment(**flags), clear=True):
            response = run_hook(
                "PostToolUse", PARSE_FAILURE, host=family, state_dir=self.state
            )
            selected = current_host(family, os.environ)
            return selected, frozenset(response)

    def host_denial(self, host: str | None) -> tuple[str | None, str]:
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": str(PROJECT / "README.md")},
        }
        arguments = [str(PROJECT / "adw_light.py"), "PreToolUse"]
        if host is not None:
            arguments.extend(("--host", host))
        responses: list[dict[str, object]] = []
        with (
            mock.patch.dict(os.environ, self.environment(), clear=True),
            mock.patch.object(sys, "argv", arguments),
            mock.patch.object(hookio, "read_payload", return_value=payload),
            mock.patch.object(hookio, "write_payload", side_effect=responses.append),
        ):
            entry_api.main()
        output = responses[0]["hookSpecificOutput"]
        return output.get("permissionDecision"), output.get(
            "permissionDecisionReason", ""
        )

    def test_hook_files_pass_the_host_as_a_literal_argument(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        claude = hook_commands(PROJECT / "hooks" / "hooks.json")
        codex = hook_commands(PROJECT / "hooks" / "codex-hooks.json")

        observed = (
            tuple(command[-2:] for command in claude),
            tuple(command[-2:] for command in codex),
            tuple("ADW_CODEX_HOOK=1" in command for command in (*claude, *codex)),
        )
        expected = (
            (("--host", CLAUDE),) * len(claude),
            (("--host", CODEX),) * len(codex),
            (False,) * (len(claude) + len(codex)),
        )
        self.assertEqual(expected, observed)

    def test_each_host_value_picks_its_response_shape_and_config_roots(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        observed = (
            self.host_observation(CLAUDE),
            self.host_observation(CODEX),
        )
        expected = (
            (
                CLAUDE,
                CLAUDE_RESPONSE_KEYS,
            ),
            (
                CODEX,
                CODEX_RESPONSE_KEYS,
            ),
        )
        self.assertEqual(expected, observed)

    def test_codex_environment_flag_without_host_codex_stays_claude(self) -> None:
        """Prefer output based tests."""
        observed = self.host_observation(CLAUDE, ADW_CODEX_HOOK="1")
        expected = (
            CLAUDE,
            CLAUDE_RESPONSE_KEYS,
        )
        self.assertEqual(expected, observed)

    def test_missing_host_is_denied_naming_the_missing_value(self) -> None:
        """Prefer output based tests."""
        decision, reason = self.host_denial(None)

        self.assertEqual("deny", decision)
        self.assertIn("None", reason)

    def test_unknown_host_is_denied_naming_the_bad_value(self) -> None:
        """Prefer output based tests."""
        decision, reason = self.host_denial("gemini")

        self.assertEqual("deny", decision)
        self.assertIn("gemini", reason)

    def test_cowork_resolves_only_inside_the_claude_wiring(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        observed = (
            self.host_observation(CLAUDE, CLAUDE_CODE_IS_COWORK="1"),
            self.host_observation(CODEX, CLAUDE_CODE_IS_COWORK="1"),
        )
        expected = (
            (COWORK, CLAUDE_RESPONSE_KEYS),
            (
                CODEX,
                CODEX_RESPONSE_KEYS,
            ),
        )
        self.assertEqual(expected, observed)

    def test_omp_resolves_only_inside_the_codex_wiring(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        observed = (
            self.host_observation(CODEX, OMPCODE="1"),
            self.host_observation(CLAUDE, OMPCODE="1"),
        )
        expected = (
            (
                OMP,
                CODEX_RESPONSE_KEYS,
            ),
            (
                CLAUDE,
                CLAUDE_RESPONSE_KEYS,
            ),
        )
        self.assertEqual(expected, observed)


if __name__ == "__main__":
    unittest.main()
