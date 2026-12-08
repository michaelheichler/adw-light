from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

try:
    from . import pending_advice, regular_file
except ImportError:
    import pending_advice
    import regular_file

AG_PRE_INVOCATION = "PreInvocation"
AG_POST_INVOCATION = "PostInvocation"
AG_EVENTS = frozenset({
    "SessionStart",
    AG_PRE_INVOCATION,
    AG_POST_INVOCATION,
    "PreToolUse",
    "PostToolUse",
    "Stop",
})
STOP_SKIP_REASONS = frozenset({"USER_CANCELED", "ERROR"})
ToolNormalizer = Callable[[dict[str, Any], str], tuple[str, dict[str, Any]]]


class NormalizedInvocation(NamedTuple):
    event: str
    payload: dict[str, Any]
    passthrough: bool = False
    advice_only: bool = False


def _str_field(fields: dict[str, Any], key: str) -> str:
    value = fields.get(key)
    return value if isinstance(value, str) else ""


def _cwd_of(fields: dict[str, Any]) -> str:
    cwd = _str_field(fields, "cwd")
    if cwd:
        return cwd
    workspaces = fields.get("workspacePaths")
    if not isinstance(workspaces, list):
        return ""
    return next((entry for entry in workspaces if isinstance(entry, str) and entry), "")


def _base_payload(event: str, payload: dict[str, Any]) -> dict[str, Any]:
    hook_name = event or _str_field(payload, "hookEventName") or _str_field(payload, "hook_event_name")
    stop_active = (
        bool(payload.get("continuationActive"))
        if "continuationActive" in payload
        else bool(payload.get("stop_hook_active", False))
    )
    base: dict[str, Any] = {
        "session_id": _str_field(payload, "conversationId") or _str_field(payload, "session_id"),
        "cwd": _cwd_of(payload),
        "transcript_path": _str_field(payload, "transcriptPath") or _str_field(payload, "transcript_path"),
        "stop_hook_active": stop_active,
    }
    if hook_name:
        base["hook_event_name"] = hook_name
    for key in ("source", "turn_id", "agent_id", "agent_type"):
        value = _str_field(payload, key)
        if value:
            base[key] = value
    return base


def _resolved_target(raw_path: str, cwd: str) -> Path:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute() or not cwd:
        return candidate
    return Path(cwd) / candidate


def _write_file_content(raw_path: str, content: str, append: bool, cwd: str) -> str:
    if not append or not raw_path:
        return content
    try:
        existing = regular_file.read_regular_text(_resolved_target(raw_path, cwd))
    except (OSError, UnicodeError):
        return content
    return existing + content


def _normalize_write_file(args: dict[str, Any], cwd: str) -> tuple[str, dict[str, Any]]:
    path = _str_field(args, "Path") or _str_field(args, "file_path") or _str_field(args, "path")
    content = _str_field(args, "Content") if "Content" in args else _str_field(args, "content")
    merged = _write_file_content(path, content, bool(args.get("Append")), cwd)
    return "Write", {"file_path": path, "content": merged}


def _normalize_write_to_file(args: dict[str, Any], _cwd: str) -> tuple[str, dict[str, Any]]:
    path = _str_field(args, "TargetFile") or _str_field(args, "file_path") or _str_field(args, "path")
    content = _str_field(args, "CodeContent") if "CodeContent" in args else _str_field(args, "content")
    return "Write", {"file_path": path, "content": content}


def _normalize_edit_file(args: dict[str, Any], _cwd: str) -> tuple[str, dict[str, Any]]:
    path = _str_field(args, "Path") or _str_field(args, "file_path") or _str_field(args, "path")
    edits = args.get("Edits")
    if isinstance(edits, list) and edits:
        normalized_edits = [
            {
                "old_string": _str_field(entry, "Target"),
                "new_string": _str_field(entry, "Replacement"),
                "replace_all": True,
            }
            for entry in edits
            if isinstance(entry, dict)
        ]
        return "MultiEdit", {"file_path": path, "edits": normalized_edits}
    return "Edit", {
        "file_path": path,
        "old_string": _str_field(args, "Target"),
        "new_string": _str_field(args, "Replacement"),
        "replace_all": True,
    }


def _normalize_replace_file_content(args: dict[str, Any], _cwd: str) -> tuple[str, dict[str, Any]]:
    path = _str_field(args, "TargetFile") or _str_field(args, "file_path")
    return "Edit", {
        "file_path": path,
        "old_string": _str_field(args, "TargetContent"),
        "new_string": _str_field(args, "ReplacementContent"),
        "replace_all": bool(args.get("AllowMultiple", False)),
    }


def _normalize_multi_replace(args: dict[str, Any], _cwd: str) -> tuple[str, dict[str, Any]]:
    path = _str_field(args, "TargetFile") or _str_field(args, "file_path")
    chunks = args.get("ReplacementChunks")
    edits = [
        {
            "old_string": _str_field(chunk, "TargetContent"),
            "new_string": _str_field(chunk, "ReplacementContent"),
            "replace_all": bool(chunk.get("AllowMultiple", False)),
        }
        for chunk in (chunks if isinstance(chunks, list) else ())
        if isinstance(chunk, dict)
    ]
    return "MultiEdit", {"file_path": path, "edits": edits}


def _normalize_run_command(args: dict[str, Any], _cwd: str) -> tuple[str, dict[str, Any]]:
    command = _str_field(args, "CommandLine") or _str_field(args, "command")
    return "Bash", {"command": command}


def _normalize_call_mcp_tool(args: dict[str, Any], _cwd: str) -> tuple[str, dict[str, Any]]:
    server = _str_field(args, "ServerName")
    tool = _str_field(args, "ToolName")
    tool_args = args.get("Arguments")
    normalized_args = dict(tool_args) if isinstance(tool_args, dict) else {}
    return f"mcp__{server}__{tool}", normalized_args


_TOOL_NORMALIZERS: dict[str, ToolNormalizer] = {
    "write_file": _normalize_write_file,
    "write_to_file": _normalize_write_to_file,
    "edit_file": _normalize_edit_file,
    "replace_file_content": _normalize_replace_file_content,
    "multi_replace_file_content": _normalize_multi_replace,
    "run_command": _normalize_run_command,
    "call_mcp_tool": _normalize_call_mcp_tool,
}


def _normalize_tool(name: str, args: dict[str, Any], cwd: str) -> tuple[str, dict[str, Any]]:
    normalizer = _TOOL_NORMALIZERS.get(name)
    if normalizer is not None:
        return normalizer(args, cwd)
    if name.startswith("mcp_") and not name.startswith("mcp__"):
        return f"mcp__{name[4:]}", dict(args)
    return name, dict(args)


def _normalize_tool_event(event: str, payload: dict[str, Any], base: dict[str, Any]) -> NormalizedInvocation:
    raw_call = payload.get("toolCall")
    tool_call = raw_call if isinstance(raw_call, dict) else {}
    raw_name = _str_field(tool_call, "name") or _str_field(payload, "tool_name")
    raw_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else payload.get("tool_input")
    args = raw_args if isinstance(raw_args, dict) else {}
    tool_name, tool_input = _normalize_tool(raw_name, args, base["cwd"])
    tool_use_id = _str_field(tool_call, "id") or _str_field(payload, "tool_use_id")
    normalized = {
        **base,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": tool_use_id,
    }
    if event == "PostToolUse":
        error = _str_field(payload, "error")
        if error:
            return NormalizedInvocation("PostToolUseFailure", {**normalized, "error": error})
    return NormalizedInvocation(event, normalized)


def _is_followup_invocation(payload: dict[str, Any]) -> bool:
    num = payload.get("invocationNum")
    return isinstance(num, int) and not isinstance(num, bool) and num > 0


def normalize_event_and_payload(event: str, payload: dict[str, Any]) -> NormalizedInvocation:
    ag_event = event or _str_field(payload, "hookEventName") or _str_field(payload, "hook_event_name")
    base = _base_payload(ag_event, payload)
    if ag_event == "SessionStart":
        return NormalizedInvocation("SessionStart", base)
    if ag_event == AG_PRE_INVOCATION:
        if _is_followup_invocation(payload):
            return NormalizedInvocation("UserPromptSubmit", base, advice_only=True)
        prompt = _str_field(payload, "lastUserInput") or _str_field(payload, "prompt")
        return NormalizedInvocation("UserPromptSubmit", {**base, "prompt": prompt})
    if ag_event == AG_POST_INVOCATION:
        return NormalizedInvocation(AG_POST_INVOCATION, base, passthrough=True)
    if ag_event in {"PreToolUse", "PostToolUse"}:
        return _normalize_tool_event(ag_event, payload, base)
    if ag_event == "Stop":
        reason = _str_field(payload, "terminationReason")
        return NormalizedInvocation("Stop", base, passthrough=reason in STOP_SKIP_REASONS)
    return NormalizedInvocation(ag_event, base)


def _specific_text(specific: object) -> list[str]:
    if not isinstance(specific, dict):
        return []
    return [
        value
        for key in ("permissionDecisionReason", "additionalContext")
        if isinstance((value := specific.get(key)), str) and value
    ]


def _extract_text(result: dict[str, Any]) -> str:
    parts = _specific_text(result.get("hookSpecificOutput"))
    parts.extend(
        value
        for key in ("reason", "systemMessage")
        if isinstance((value := result.get(key)), str) and value
    )
    return "\n".join(dict.fromkeys(parts))


def _is_denied(result: dict[str, Any]) -> bool:
    specific = result.get("hookSpecificOutput")
    return result.get("decision") == "block" or (
        isinstance(specific, dict) and specific.get("permissionDecision") == "deny"
    )


def _queue_advice(text: str, payload: dict[str, Any], config: dict[str, Any]) -> None:
    session_id = payload.get("session_id")
    if not text or not isinstance(session_id, str) or not session_id:
        return
    try:
        pending_advice.hold(session_id, text, config.get("state_root"))
    except (OSError, ValueError, TypeError):
        return


def _format_pre_tool(fields: dict[str, Any], text: str, payload: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    if _is_denied(fields):
        return {"decision": "deny", "reason": text or "Blocked by ADW Lite."}
    _queue_advice(text, payload, config)
    return {"decision": "allow"}


def _format_pre_invocation(fields: dict[str, Any], text: str) -> dict[str, Any]:
    if fields.get("decision") == "block":
        return {
            "injectSteps": [{"errorMessage": {"userMessage": text or "Blocked by ADW Lite."}}],
            "terminationBehavior": "terminate",
        }
    return (
        {"injectSteps": [{"systemMessage": {"systemMessage": text}}], "terminationBehavior": ""}
        if text
        else {}
    )


def _format_stop(fields: dict[str, Any], text: str, payload: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    if fields.get("decision") == "block":
        return {
            "decision": "continue",
            "reason": text or "Resolve ADW Lite findings before stopping.",
        }
    _queue_advice(text, payload, config)
    return {}


def format_response(
    ag_event: str,
    result: dict[str, Any],
    context: tuple[dict[str, Any], dict[str, Any]] | dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload, cfg = context if isinstance(context, tuple) else (context, config or {})
    fields = result if isinstance(result, dict) else {}
    text = _extract_text(fields)
    if ag_event == "PreToolUse":
        return _format_pre_tool(fields, text, payload, cfg)
    if ag_event == "PostToolUse":
        _queue_advice(text, payload, cfg)
        return {}
    if ag_event == "SessionStart":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]} if text else {}
    if ag_event == AG_PRE_INVOCATION:
        return _format_pre_invocation(fields, text)
    if ag_event == "Stop":
        return _format_stop(fields, text, payload, cfg)
    return {}
