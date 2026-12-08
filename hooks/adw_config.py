from __future__ import annotations

import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from lib import config, config_seal, configure_policy, git_port
from lib.catalog_actions import notice_text
from lib.hookio import stop_block
from lib.state_recovery import atomic_write

NAME = "adw-light:config"
CODEX_PREFIX = "$adw-config"
USAGE = (
    "Use rule NAME off|observe|enforce, tests allow --for 30m, contract add|remove STRING, "
    "override add GLOB LANGUAGE or override remove GLOB, fixture|scratch|author add|remove VALUE, "
    "prose en|de|en,de|clear, or show (also override|fixture|scratch|author|prose show)."
)
WINDOW = re.compile(r"tests allow --for ([1-9][0-9]{0,2})([mh])")
REFUSED_STATUS = 2
HOSTS = frozenset({"claude", "codex"})
HOST_USAGE = "The config hook takes EVENT --host claude|codex."
RULE = re.compile(r"rule ([a-z][a-z0-9_]+) (off|observe|enforce)")
OWNER_WORDS = {
    "override": "language_overrides", "fixture": "fixture_paths", "scratch": "scratch_roots",
    "author": "human_authors", "prose": "prose_languages",
}
OVERRIDES_KEY = OWNER_WORDS["override"]
PROSE_KEY = OWNER_WORDS["prose"]
LIST_CHANGE = re.compile(r"(fixture|scratch|author) (add|remove) (.+)", re.DOTALL)
OVERRIDE_ADD = re.compile(r"override add (\S+) (.+)", re.DOTALL)
OVERRIDE_REMOVE = re.compile(r"override remove (\S+)")
PROSE_CHANGE = re.compile(r"prose (\S+)")
PROSE_CLEAR = "clear"
SHOW = re.compile(r"(?:(override|fixture|scratch|author|prose) )?show")


def user_arguments(event, payload):
    if payload.get("hook_event_name") != event or payload.get("agent_id") or payload.get("agent_type"):
        return None
    if event == "UserPromptExpansion":
        if (payload.get("expansion_type"), payload.get("command_source"), payload.get("command_name")) != ("slash_command", "plugin", NAME):
            return None
        return payload.get("command_args", "")
    prompt = payload.get("prompt")
    if event == "UserPromptSubmit" and isinstance(prompt, str):
        if prompt == CODEX_PREFIX or prompt.startswith(CODEX_PREFIX + " "):
            return prompt[len(CODEX_PREFIX):].lstrip(" ")
    return None


def _contract_change(arguments: str, settings: dict) -> dict[str, list[str]]:
    operation, _, value = arguments.partition(" ")
    if operation not in {"add", "remove"}:
        raise ValueError(USAGE)
    key = config.CONTRACT_STRINGS_KEY
    configure_policy.bounded_text(value, key)
    current = settings.get(key, [])
    if operation == "add":
        updated = current if value in current else [*current, value]
    else:
        updated = [entry for entry in current if entry != value]
    return {key: configure_policy.string_list(updated, key)}


def _listed(settings: dict, key: str) -> list:
    value = settings.get(key)
    return list(value) if type(value) is list else []


def _overrides(settings: dict) -> dict:
    value = settings.get(OVERRIDES_KEY)
    return dict(value) if type(value) is dict else {}


def _list_change(current: list, operation: str, value: str) -> list:
    if operation == "add":
        return current if value in current else [*current, value]
    return [entry for entry in current if entry != value]


def _owner_proposal(arguments: str, settings: dict) -> tuple[str, object] | None:
    if match := LIST_CHANGE.fullmatch(arguments):
        word, operation, value = match.groups()
        key = OWNER_WORDS[word]
        return key, _list_change(_listed(settings, key), operation, value)
    if match := OVERRIDE_ADD.fullmatch(arguments):
        return OVERRIDES_KEY, {**_overrides(settings), match[1]: match[2]}
    if match := OVERRIDE_REMOVE.fullmatch(arguments):
        kept = {glob: name for glob, name in _overrides(settings).items() if glob != match[1]}
        return OVERRIDES_KEY, kept
    if match := PROSE_CHANGE.fullmatch(arguments):
        return PROSE_KEY, [] if match[1] == PROSE_CLEAR else match[1].split(",")
    return None


def _owner_change(arguments: str, settings: dict) -> dict[str, object] | None:
    proposal = _owner_proposal(arguments, settings)
    if proposal is None:
        return None
    key, value = proposal
    return {key: configure_policy.owner_value(key, value)}


def changes(arguments, settings, now) -> dict[str, object]:
    if not isinstance(arguments, str):
        raise ValueError(USAGE)
    if arguments.startswith("contract "):
        return _contract_change(arguments.removeprefix("contract "), settings)
    if len(arguments) > 256:
        raise ValueError(USAGE)
    if match := WINDOW.fullmatch(arguments):
        seconds = int(match[1]) * (60 if match[2] == "m" else 3600)
        if seconds > 8 * 3600:
            raise ValueError(notice_text("config_tests_window"))
        return {"tests_allow_until": int(now) + seconds}
    if match := RULE.fullmatch(arguments):
        name, state = match.groups()
        if name in config.RETIRED_RULES or name in config.FIXED_OBSERVE_RULES:
            raise ValueError(notice_text("config_no_rule_gate"))
        configure_policy.validate_policy_values({"rule_gates": {name: state}})
        return {"rule_gates": {**settings.get("rule_gates", {}), name: state}}
    if (owner := _owner_change(arguments, settings)) is not None:
        return owner
    raise ValueError(USAGE)


def _config_target(cwd: object) -> Path:
    if not isinstance(cwd, str) or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        raise ValueError(notice_text("config_no_project"))
    path = config.project_config_path(cwd)
    if not path.exists():
        root = git_port.view().toplevel(Path(cwd)) or path.parent
        path = root / config.CONFIG_NAME
    return path


def _shown_value(value: object) -> str:
    if type(value) is dict:
        entries = [f"{pattern} = {name}" for pattern, name in value.items()]
    else:
        entries = [str(entry) for entry in value] if type(value) is list else [str(value)]
    return ", ".join(entries) or "none"


def show(arguments: str, cwd: object) -> str | None:
    match = SHOW.fullmatch(arguments)
    if match is None:
        return None
    keys = (OWNER_WORDS[match[1]],) if match[1] else config.OWNER_KEYS
    path = _config_target(cwd)
    settings = config.load_project_config(path).settings
    lines = [f"{key}: {_shown_value(settings.get(key, config.DEFAULTS[key]))}" for key in keys]
    return "\n".join([notice_text("config_header", path=path), *lines])


def apply(arguments, cwd, now) -> Path:
    path = _config_target(cwd)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        base = config.load_project_config(path).data
        values = changes(arguments, config.flatten_settings(base), now)
        content = json.dumps({**base, **values}, indent=2) + "\n"
        if len(content.encode()) > config.MAX_PROJECT_CONFIG_BYTES:
            raise ValueError(notice_text("config_size_reply"))
        atomic_write(path, content)
        config_seal.store(path, content.encode())
    finally:
        os.close(descriptor)
    return path


def _updated(event: str, payload: object) -> dict:
    if not isinstance(payload, dict):
        return {}
    args = user_arguments(event, payload)
    if args is None:
        return {}
    cwd = payload.get("cwd")
    if (shown := show(args, cwd)) is not None:
        return stop_block(shown)
    return stop_block(notice_text("config_updated", changes=apply(args, cwd, time.time())))


def respond(event: str, payload: object) -> tuple[dict, int]:
    try:
        return _updated(event, payload), 0
    except (OSError, ValueError) as exc:
        return stop_block(str(exc) or USAGE), REFUSED_STATUS
    except Exception as exc:
        failure = type(exc).__name__
        return stop_block(notice_text("config_command_failed", failure=failure)), REFUSED_STATUS


def main(event: str) -> dict:
    return respond(event, json.load(sys.stdin))[0]


def _stdin_payload() -> object:
    try:
        return json.load(sys.stdin)
    except ValueError:
        return None


def hook_event(arguments: list[str]) -> str | None:
    match arguments:
        case [event, "--host", host] if host in HOSTS:
            return event
    return None


def run_hook(arguments: list[str]) -> tuple[dict, int]:
    event = hook_event(arguments)
    if event is None:
        return stop_block(HOST_USAGE), REFUSED_STATUS
    return respond(event, _stdin_payload())


if __name__ == "__main__":
    response, status = run_hook(sys.argv[1:])
    print(json.dumps(response))
    if status:
        print(response["reason"], file=sys.stderr)
    sys.exit(status)
