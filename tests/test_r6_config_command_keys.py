import hashlib
import importlib.util
import json
import os
import re
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CONFIG_NAME = ".agent-discipline.json"
EVENT = "UserPromptExpansion"
COMMAND = "adw-light:config"
BLOCK = "block"
STATE_ENV = "ADW_STATE_ROOT"


def load_hook():
    hook_path = ROOT / "hooks" / "adw_config.py"
    spec = importlib.util.spec_from_file_location("r6_adw_config_hook", hook_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(hook_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HOOK = load_hook()
config = import_module("lib.config")
session_start = import_module("session_start")


def payload(project, arguments):
    return {
        "hook_event_name": EVENT,
        "expansion_type": "slash_command",
        "command_source": "plugin",
        "command_name": COMMAND,
        "command_args": arguments,
        "cwd": str(project),
    }


def respond(project, state_root, arguments):
    with mock.patch.dict(os.environ, {STATE_ENV: str(state_root)}, clear=False):
        return HOOK.respond(EVENT, payload(project, arguments))


def write_config(project, data):
    path = project / CONFIG_NAME
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def command_result(project, state_root, arguments, seed=None):
    if seed is not None:
        write_config(project, seed)
    response, status = respond(project, state_root, arguments)
    stored = json.loads((project / CONFIG_NAME).read_text(encoding="utf-8"))
    return response.get("decision"), status, stored


def refusal_result(project, state_root, arguments, key):
    response, status = respond(project, state_root, arguments)
    reason = response.get("reason", "")
    explanation = reason.replace(key, "").strip()
    return (
        response.get("decision"),
        status != 0,
        key in reason,
        bool(explanation),
        (project / CONFIG_NAME).exists(),
    )


def show_result(project, state_root, arguments, seed, expected_tokens):
    path = write_config(project, seed)
    expected_bytes = (json.dumps(seed, indent=2) + "\n").encode()
    response, status = respond(project, state_root, arguments)
    reason = response.get("reason", "")
    return (
        response.get("decision"),
        status,
        all(
            re.search(rf"(?<![A-Za-z]){re.escape(token)}(?![A-Za-z])", reason)
            for token in expected_tokens
        ),
        path.read_bytes() == expected_bytes,
    )


def start(project, state_root):
    settings = config.effective_hook_config(
        {"state_root": str(state_root)}, str(project)
    )
    response = session_start.run(
        {"hook_event_name": "SessionStart", "cwd": str(project), "source": "startup"},
        settings,
        drift=lambda: "",
    )
    return response, settings


class ConfigCommandKeyTests(unittest.TestCase):
    root: Path
    state_root: Path
    projects: dict[str, Path]

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.state_root = cls.root / "state"
        cls.state_root.mkdir()
        names = (
            "override-add",
            "override-remove",
            "fixture-add",
            "fixture-remove",
            "scratch-add",
            "scratch-remove",
            "author-add",
            "author-remove",
            "prose",
            "prose-clear",
            "show-override",
            "show-fixture",
            "show-scratch",
            "show-author",
            "show-prose",
            "show-all",
            "bad-override",
            "bad-fixture",
            "bad-scratch",
            "bad-author",
            "bad-prose",
            "hash",
            "changed",
            "matching",
            "unsealed",
        )
        cls.projects = {name: cls.root / name for name in names}
        for project in cls.projects.values():
            project.mkdir()

    def test_command_accepts_and_writes_each_of_the_five_keys(self):
        """Fast feedback. The test runs quickly."""
        cases = {
            "override_add": ("override-add", "override add *.widget Python", None),
            "override_remove": (
                "override-remove",
                "override remove *.widget",
                {"language_overrides": {"*.widget": "Python"}},
            ),
            "fixture_add": ("fixture-add", "fixture add tests/fixtures/**", None),
            "fixture_remove": (
                "fixture-remove",
                "fixture remove tests/fixtures/**",
                {"fixture_paths": ["tests/fixtures/**"]},
            ),
            "scratch_add": ("scratch-add", "scratch add .scratch", None),
            "scratch_remove": (
                "scratch-remove",
                "scratch remove .scratch",
                {"scratch_roots": [".scratch"]},
            ),
            "author_add": ("author-add", "author add Alice", None),
            "author_remove": (
                "author-remove",
                "author remove Alice",
                {"human_authors": ["Alice"]},
            ),
            "prose": ("prose", "prose de", None),
            "prose_clear": (
                "prose-clear",
                "prose clear",
                {"prose_languages": ["de"]},
            ),
        }
        actual = {
            name: command_result(
                self.projects[folder], self.state_root, arguments, seed
            )
            for name, (folder, arguments, seed) in cases.items()
        }
        expected = {
            "override_add": (BLOCK, 0, {"language_overrides": {"*.widget": "Python"}}),
            "override_remove": (BLOCK, 0, {"language_overrides": {}}),
            "fixture_add": (BLOCK, 0, {"fixture_paths": ["tests/fixtures/**"]}),
            "fixture_remove": (BLOCK, 0, {"fixture_paths": []}),
            "scratch_add": (BLOCK, 0, {"scratch_roots": [".scratch"]}),
            "scratch_remove": (BLOCK, 0, {"scratch_roots": []}),
            "author_add": (BLOCK, 0, {"human_authors": ["Alice"]}),
            "author_remove": (BLOCK, 0, {"human_authors": []}),
            "prose": (BLOCK, 0, {"prose_languages": ["de"]}),
            "prose_clear": (BLOCK, 0, {"prose_languages": []}),
        }
        self.assertEqual(actual, expected)

    def test_show_prints_each_key_and_writes_nothing(self):
        """A test must verify what the code does for its client, never how it does it."""
        cases = {
            "language_overrides": (
                "show-override",
                "override show",
                {"language_overrides": {"*.widget": "Python"}},
                ("*.widget", "Python"),
            ),
            "fixture_paths": (
                "show-fixture",
                "fixture show",
                {"fixture_paths": ["tests/fixtures/**"]},
                ("tests/fixtures/**",),
            ),
            "scratch_roots": (
                "show-scratch",
                "scratch show",
                {"scratch_roots": [".scratch"]},
                (".scratch",),
            ),
            "human_authors": (
                "show-author",
                "author show",
                {"human_authors": ["Alice"]},
                ("Alice",),
            ),
            "prose_languages": (
                "show-prose",
                "prose show",
                {"prose_languages": ["de"]},
                ("de",),
            ),
        }
        actual = {
            key: show_result(
                self.projects[folder],
                self.state_root,
                arguments,
                seed,
                expected_tokens,
            )
            for key, (folder, arguments, seed, expected_tokens) in cases.items()
        }
        expected = dict.fromkeys(cases, (BLOCK, 0, True, True))
        self.assertEqual(actual, expected)

    def test_bare_show_displays_all_owner_keys_without_changing_config_bytes(self):
        """A test must verify what the code does for its client, never how it does it."""
        seed = {
            "language_overrides": {"*.widget": "Python"},
            "fixture_paths": ["tests/fixtures/**"],
            "scratch_roots": [".scratch"],
            "human_authors": ["Casey"],
            "prose_languages": ["de"],
        }
        expected_tokens = (
            *seed,
            "*.widget", "Python", "tests/fixtures/**", ".scratch", "Casey", "de",
        )

        shown = show_result(
            self.projects["show-all"], self.state_root, "show", seed, expected_tokens
        )

        self.assertEqual((BLOCK, 0, True, True), shown)

    def test_bad_value_is_refused_with_a_non_zero_exit_and_nothing_written(self):
        """Fast feedback. The test runs quickly."""
        cases = {
            "language_overrides": ("bad-override", "override add bad\x00glob Python"),
            "fixture_paths": ("bad-fixture", "fixture add bad\x00path"),
            "scratch_roots": ("bad-scratch", "scratch add bad\x00path"),
            "human_authors": ("bad-author", "author add bad\x00name"),
            "prose_languages": ("bad-prose", "prose xx"),
        }
        actual = {
            key: refusal_result(self.projects[folder], self.state_root, arguments, key)
            for key, (folder, arguments) in cases.items()
        }
        expected = dict.fromkeys(cases, (BLOCK, True, True, True, False))
        self.assertEqual(actual, expected)

    def test_write_stores_the_sha256_of_the_file(self):
        """Fast feedback. The test runs quickly."""
        project = self.projects["hash"]
        _, status = respond(project, self.state_root, "prose de")
        path = project / CONFIG_NAME
        digest = import_module("lib.config_seal").stored(path, self.state_root)
        self.assertEqual(status, 0)
        self.assertEqual(digest, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_changed_config_gives_exactly_one_note_and_still_applies(self):
        """Fast feedback. The test runs quickly."""
        project = self.projects["changed"]
        respond(project, self.state_root, "prose en")
        write_config(project, {"prose_languages": ["de"]})
        response, settings = start(project, self.state_root)
        self.assertEqual(
            (tuple(response).count("systemMessage"), settings["prose_languages"]),
            (1, ["de"]),
        )

    def test_matching_hash_gives_no_note(self):
        """Fast feedback. The test runs quickly."""
        project = self.projects["matching"]
        respond(project, self.state_root, "prose de")
        response, _ = start(project, self.state_root)
        self.assertNotIn("systemMessage", response)

    def test_config_without_a_stored_hash_gives_no_note(self):
        """Fast feedback. The test runs quickly."""
        project = self.projects["unsealed"]
        write_config(project, {"prose_languages": ["de"]})
        response, _ = start(project, self.state_root)
        self.assertNotIn("systemMessage", response)


if __name__ == "__main__":
    unittest.main()
