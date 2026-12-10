import os
import sys
from argparse import ArgumentParser
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from functools import partial
from importlib import import_module
from pathlib import Path
from time import monotonic
from types import ModuleType
from typing import Any

CLI_STARTED_AT = monotonic() if __name__ == "__main__" else None
ROOT = Path(__file__).resolve().parent
EVENTS = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "prompt_submit",
    "PreInvocation": "prompt_submit",
    "PostInvocation": "",
    "PreToolUse": "pre_tool",
    "PostToolUse": "record",
    "PostToolBatch": "batch",
    "PostToolUseFailure": "failure",
    "SubagentStart": "subagent_start",
    "SubagentStop": "subagent_stop",
    "Stop": "stop",
    "SessionEnd": "session_end",
}



def _deadline(started_at: float) -> float:
    return import_module("lib.stop_scan").deadline(started_at)


def observe_reply(event: str, payload: dict[str, Any], settings: dict[str, Any]) -> None:
    config_api = import_module("lib.config")
    reporting = import_module("lib.reporting")
    scanner = import_module("lib.scanner")

    message = payload.get("last_assistant_message")
    session_id = payload.get("session_id")
    if not isinstance(message, str) or not message or not isinstance(session_id, str) or not session_id:
        return
    config = config_api.payload_hook_config(settings, payload)
    markup = import_module("lib.markup")
    prose, _ = markup.reply_lines(markup.markdown_lines(message))
    turn_id = payload.get("turn_id")
    for finding in scanner.scan_all("assistant-reply.md", prose, config, document=False):
        if config_api.resolve_outcome(finding, config) != "block":
            continue
        reporting.record_decision(
            session_id=session_id, hook="reply_scan", event=event,
            family=finding.get("family", ""), rule=finding.get("rule", ""), path="assistant-reply.md",
            tool_use_id="", outcome="would_block", duration_ms=0,
            turn_id=turn_id if isinstance(turn_id, str) else "", root=config.get("ledger_root"),
        )


def run(
    event: str, payload: dict[str, Any], settings: dict[str, Any], *, started_at: float | None = None,
) -> dict[str, Any]:
    if started_at is None:
        started_at = monotonic()

    if event in {"Stop", "SubagentStop"}:
        until = _deadline(started_at)
        observe_reply(event, payload, settings)
        return import_module(EVENTS[event]).run(payload, settings, until=until)
    module_name = EVENTS.get(event)
    if event == "PostToolUse" and payload.get("tool_name", "").startswith("mcp__"):
        module_name = "mcp_success"
    if not module_name:
        return {}
    module = import_module(module_name)
    if event == "SessionStart":
        return module.run(payload, settings, drift=lambda: "")
    return _hook_response(event, module, module.run(payload, settings))


def _hook_response(event: str, module: ModuleType, result: dict[str, Any]) -> dict[str, Any]:
    hookio = import_module("lib.hookio")
    if event == "PostToolBatch":
        return module.cli_response(result)
    if event == "PreToolUse":
        return hookio.claude_pretool_response(result)
    if event == "PostToolUse":
        return hookio.claude_feedback_response(result, event)
    return result


def overflow_response(event: str, payload: dict, config: dict) -> dict:
    hookio = import_module("lib.hookio")
    blockers = import_module("lib.blocker_state")
    reason = import_module("lib.catalog_actions").notice_text("event_overflow")
    blockers.hold_undecidable(payload, config, blockers.RECORD_ERROR_KEY, reason)
    if event == "PreToolUse":
        return hookio.claude_pretool_response(hookio.deny(reason))
    if event in {"PostToolUse", "PostToolBatch"}:
        return hookio.advise(reason, event)
    if event in {"Stop", "SubagentStop"}:
        return hookio.stop_block(reason)
    return hookio.system_message(reason)


def _dispatch_antigravity(event: str, payload: dict, config: dict, *, started_at: float | None = None) -> dict:
    hookio = import_module("lib.hookio")
    adapter = import_module("lib.antigravity_adapter")
    if payload is hookio.INPUT_OVERFLOW:
        return adapter.format_response(event, overflow_response(event, payload, config), payload, config)
    if payload is hookio.PARSE_FAILURE:
        reason = import_module("lib.catalog_actions").notice_text("event_unreadable")
        raw = hookio.deny(reason) if event == "PreToolUse" else hookio.stop_block(reason)
        return adapter.format_response(event, raw, {}, config)
    normalized = adapter.normalize_event_and_payload(event, payload)
    if normalized.passthrough:
        return {}
    if normalized.advice_only:
        session_id = normalized.payload.get("session_id", "")
        delivered = (
            import_module("lib.pending_advice").deliver(session_id, config.get("state_root"), {})
            if isinstance(session_id, str) and session_id
            else {}
        )
        return adapter.format_response(event, delivered, normalized.payload, config)
    if normalized.event == "PreToolUse" and not normalized.payload.get("agent_type"):
        resolved_type = adapter.resolve_subagent_type(normalized.payload, config.get("state_root"))
        if resolved_type:
            normalized = normalized._replace(payload={**normalized.payload, "agent_type": resolved_type})
    raw = run(normalized.event, normalized.payload, config, started_at=started_at)
    return adapter.format_response(event, raw, normalized.payload, config)


def _dispatch(event, payload, config, *, started_at: float | None = None):
    hookio = import_module("lib.hookio")
    if not isinstance(payload, dict):
        payload = hookio.PARSE_FAILURE
    event = event or payload.get("hook_event_name") or payload.get("hookEventName") or ""
    if import_module("lib.host").is_antigravity_host():
        return _dispatch_antigravity(event, payload, config, started_at=started_at)
    if payload is hookio.INPUT_OVERFLOW:
        return overflow_response(event, payload, config)
    if payload is hookio.PARSE_FAILURE:
        reason = import_module("lib.catalog_actions").notice_text("event_unreadable")
        result = hookio.claude_pretool_response(hookio.deny(reason)) if event == "PreToolUse" else hookio.stop_block(reason)
        if event in {"PostToolUse", "PostToolBatch"}:
            result = hookio.advise(reason, event)
        return result
    return run(event, payload, config, started_at=started_at)


@contextmanager
def _hook_context(state_dir):
    plugin = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if plugin and state_dir.resolve().is_relative_to(Path(plugin).resolve()):
        raise ValueError("Choose a state directory outside the plugin tree.")
    engine = str(ROOT / "engine")
    previous = {"ADW_STATE_ROOT": os.environ.get("ADW_STATE_ROOT")}
    sys.path.insert(0, engine)
    mask = os.umask(0o077)
    try:
        state_dir = import_module("lib.config_roots").migrated_state_dir(state_dir).resolve()
        os.environ["ADW_STATE_ROOT"] = str(state_dir)
        yield {"adw_model": "", "state_root": str(state_dir / "state"), "ledger_root": str(state_dir / "ledger")}
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.umask(mask)
        sys.path.remove(engine)


def _with_view(event, payload, config, git_view, *, started_at: float | None = None):
    with import_module("lib.git_port").using_view(git_view):
        return _dispatch(event, payload, config, started_at=started_at)


def host_refusal(event: str, reason: str) -> dict:
    hookio = import_module("lib.hookio")
    if event == "PreToolUse":
        return hookio.claude_pretool_response(hookio.deny(reason))
    return hookio.stop_block(reason)


def _hosted(event: str, host: str | None, respond: Callable[[], dict]) -> dict:
    host_api = import_module("lib.host")
    try:
        wiring = host_api.parse_wiring(host)
    except host_api.UnknownHostError as error:
        return host_refusal(event, str(error))
    with host_api.wired(wiring):
        return respond()


def run_hook(event, payload, host="claude", state_dir=ROOT / ".state", git_view=None):
    started_at = monotonic()
    with _hook_context(Path(state_dir)) as config:
        respond = partial(_with_view, event, payload, config, git_view, started_at=started_at)
        return _hosted(event, host, respond)


def _event_of(event: str | None, payload: object) -> str:
    if event:
        return event
    if not isinstance(payload, dict):
        return ""
    return payload.get("hook_event_name") or payload.get("hookEventName") or ""


def main() -> None:
    parser = ArgumentParser(allow_abbrev=False)
    parser.add_argument("event", nargs="?", choices=EVENTS)
    parser.add_argument("--host")
    parser.add_argument("--state-dir", type=Path, default=ROOT / ".state")
    parser.add_argument("--git-view", type=Path)
    with ExitStack() as stack:
        try:
            args = parser.parse_args()
            config = stack.enter_context(_hook_context(args.state_dir))
            view = import_module("lib.git_port").FakeGitView.from_file(args.git_view) if args.git_view is not None else None
        except ValueError as error:
            parser.error(str(error))
        hookio = import_module("lib.hookio")
        payload = hookio.read_payload()
        respond = partial(_with_view, args.event, payload, config, view, started_at=CLI_STARTED_AT)
        hookio.write_payload(_hosted(_event_of(args.event, payload), args.host, respond))


if __name__ == "__main__":
    main()
