import copy
import json
import os
import shlex
import unittest
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from in_memory_hook import DENY, decision_of, run_hook

adw_light = import_module("adw_light")
config = import_module("lib.config")
configure_policy = import_module("lib.configure_policy")
git_port = import_module("lib.git_port")

CONFIG_NAME = ".agent-discipline.json"
INVALID_CONFIG = "invalid_project_config"
INVALID_VALUE = "invalid_config_value"
KEYS = (
    "language_overrides",
    "fixture_paths",
    "scratch_roots",
    "human_authors",
    "prose_languages",
)
VALID_VALUES: dict[str, object] = {
    "language_overrides": {"*.tmpl": "Text"},
    "fixture_paths": ["tests/fixtures/**"],
    "scratch_roots": ["scratch"],
    "human_authors": ["Pat Example"],
    "prose_languages": ["en"],
}
BAD_VALUES: dict[str, object] = {
    "language_overrides": {"*.tmpl": "not-a-language"},
    "fixture_paths": [7],
    "scratch_roots": [7],
    "human_authors": [7],
    "prose_languages": ["fr"],
}
DEFAULT_VALUES: dict[str, object] = {
    "language_overrides": {},
    "fixture_paths": [],
    "scratch_roots": [],
    "human_authors": [],
    "prose_languages": copy.deepcopy(config.DEFAULTS["prose_languages"]),
}
NO_REPOSITORY = git_port.FakeGitView({"roots": {}})


def event_payload(event, cwd, session):
    path = cwd / "notes.txt"
    return {
        "session_id": session,
        "hook_event_name": event,
        "cwd": str(cwd),
        "source": "startup",
        "prompt": "",
        "agent_id": "agent-1",
        "agent_type": "worker",
        "tool_name": "Read",
        "tool_use_id": "tool-1",
        "tool_input": {"file_path": str(path)},
        "tool_response": {},
        "tool_calls": [],
        "error": "",
        "last_assistant_message": "",
    }


class KeyValidationTests(unittest.TestCase):
    root: Path
    home: Path
    state: Path
    projects: dict[str, Path]
    malformed: Path
    valid: Path
    editable: Path

    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name).resolve()
        cls.home = cls.root / "home"
        cls.home.mkdir()
        cls.state = cls.root / "state"
        cls.projects = {}
        for key, bad_value in BAD_VALUES.items():
            values = copy.deepcopy(VALID_VALUES)
            values[key] = bad_value
            cls.projects[key] = cls.make_project("bad-" + key, values)
        cls.malformed = cls.make_project("malformed", None)
        (cls.malformed / CONFIG_NAME).write_text("{", encoding="utf-8")
        cls.valid = cls.make_project("valid", VALID_VALUES)
        unresolved_scratch_values = copy.deepcopy(VALID_VALUES)
        unresolved_scratch_values["scratch_roots"] = ["~vbw-f15-no-such-user-9284"]
        cls.unresolved_scratch = cls.make_project(
            "unresolved-scratch", unresolved_scratch_values
        )
        cls.editable = cls.make_project("editable", VALID_VALUES)

    @classmethod
    def make_project(cls, name, values):
        project = cls.root / name
        project.mkdir()
        (project / "notes.txt").write_text(
            "The build reads the plan.\n", encoding="utf-8"
        )
        if values is not None:
            (project / CONFIG_NAME).write_text(json.dumps(values), encoding="utf-8")
        return project

    def session(self, label):
        return "s" + sha256((self.id() + label).encode()).hexdigest()[:16]

    def run_event(self, event, project, label, **changes):
        session = self.session(label)
        payload = {**event_payload(event, project, session), **changes}
        environment = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, environment, clear=True):
            response = run_hook(
                event, payload, state_dir=self.state, git_view=NO_REPOSITORY
            )
        return session, response

    def ledger_rows(self, session):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return tuple(
            json.loads(line)
            for line in lines
            if json.loads(line).get("session_id") == session
        )

    def invalid_rows(self, session):
        return tuple(
            row
            for row in self.ledger_rows(session)
            if row.get("rule") in {INVALID_CONFIG, INVALID_VALUE}
        )

    def test_bad_value_in_one_key_drops_only_that_key_with_one_note(self):
        """Use state based if it changes state that a client can see."""
        found = {}
        for key, project in self.projects.items():
            session, _ = self.run_event("SessionStart", project, "one-bad-" + key)
            settings = config.effective_config(cwd=project)
            selected = {name: settings[name] for name in KEYS}
            notes = tuple(
                (
                    row.get("rule"),
                    row.get("path"),
                    row.get("config_key"),
                    bool(row.get("detail")),
                )
                for row in self.invalid_rows(session)
            )
            found[key] = selected, notes
        expected = {}
        for key in KEYS:
            selected = copy.deepcopy(VALID_VALUES)
            selected[key] = copy.deepcopy(DEFAULT_VALUES[key])
            path = str(self.projects[key] / CONFIG_NAME)
            expected[key] = selected, ((INVALID_VALUE, path, key, True),)
        self.assertEqual(found, expected)

    def test_file_that_does_not_parse_keeps_defaults_and_one_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        session, _ = self.run_event("SessionStart", self.malformed, "malformed")
        settings = config.effective_config(cwd=self.malformed)
        rules = tuple(row.get("rule") for row in self.invalid_rows(session))
        self.assertEqual((settings, rules), (config.DEFAULTS, (INVALID_CONFIG,)))

    def test_unresolved_scratch_user_defaults_only_scratch_and_names_it_once(self):
        """Use state based if it changes state that a client can see."""
        session, response = self.run_event(
            "SessionStart", self.unresolved_scratch, "unresolved-scratch"
        )
        settings = config.effective_config(cwd=self.unresolved_scratch)
        selected = {name: settings[name] for name in KEYS}
        notes = tuple(
            (row.get("rule"), row.get("config_key"))
            for row in self.invalid_rows(session)
        )
        expected = copy.deepcopy(VALID_VALUES)
        expected["scratch_roots"] = copy.deepcopy(DEFAULT_VALUES["scratch_roots"])
        self.assertEqual(
            (isinstance(response, dict), selected, notes),
            (True, expected, ((INVALID_VALUE, "scratch_roots"),)),
        )

    def test_bad_values_for_every_key_raise_in_no_hook_event(self):
        """Keep the test straight."""
        responses = {
            (key, event): self.run_event(event, project, "bad-" + key + "-" + event)[1]
            for key, project in self.projects.items()
            for event in adw_light.EVENTS
        }
        self.assertEqual(
            {case: isinstance(response, dict) for case, response in responses.items()},
            dict.fromkeys(responses, True),
        )

    def test_agent_edit_or_shell_write_of_one_of_the_five_keys_gets_the_owner_only_deny(
        self,
    ):
        """Stay on the public API."""
        path = self.editable / CONFIG_NAME
        outcomes = {}
        for key, value in VALID_VALUES.items():
            old = json.dumps(value)
            replacement = json.dumps(BAD_VALUES[key])
            edit_session, edit_response = self.run_event(
                "PreToolUse",
                self.editable,
                "edit-" + key,
                tool_name="Edit",
                tool_input={
                    "file_path": str(path),
                    "old_string": old,
                    "new_string": replacement,
                },
            )
            values = copy.deepcopy(VALID_VALUES)
            values[key] = copy.deepcopy(BAD_VALUES[key])
            write_session, write_response = self.run_event(
                "PreToolUse",
                self.editable,
                "write-" + key,
                tool_name="Write",
                tool_input={
                    "file_path": str(path),
                    "content": json.dumps(values),
                },
            )
            command = (
                "printf %s "
                + shlex.quote(json.dumps(values))
                + " > "
                + shlex.quote(str(path))
            )
            shell_session, shell_response = self.run_event(
                "PreToolUse",
                self.editable,
                "shell-" + key,
                tool_name="Bash",
                tool_input={"command": command},
            )
            for tool, session, response in (
                ("Edit", edit_session, edit_response),
                ("Write", write_session, write_response),
                ("Bash", shell_session, shell_response),
            ):
                rules = sorted(
                    {
                        row.get("rule")
                        for row in self.ledger_rows(session)
                        if row.get("rule")
                    }
                )
                outcomes[key, tool] = decision_of(response), rules
        expected = dict.fromkeys(
            ((key, tool) for key in KEYS for tool in ("Edit", "Write", "Bash")),
            (DENY, ["config_seal"]),
        )
        self.assertEqual(outcomes, expected)

    def test_validation_runs_once_per_load(self):
        """Verify mocks fully."""
        paths = [self.valid / ("scan-" + str(index) + ".md") for index in range(3)]
        calls = [
            {
                "tool_name": "Write",
                "tool_use_id": "write-" + str(index),
                "tool_input": {
                    "file_path": str(path),
                    "content": "The build reads the plan.\n",
                },
                "tool_response": {},
            }
            for index, path in enumerate(paths)
        ]
        with mock.patch.object(
            configure_policy,
            "validate_policy_values",
            wraps=configure_policy.validate_policy_values,
        ) as validator:
            self.run_event(
                "PostToolBatch", self.valid, "validation-once", tool_calls=calls
            )
        self.assertEqual(validator.call_args_list, [mock.call(VALID_VALUES)])


if __name__ == "__main__":
    unittest.main()
