from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

try:
    from . import pending_advice, regular_file, session_state
except ImportError:
    import pending_advice
    import regular_file
    import session_state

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
SUBAGENT_TYPE_KEY = "ag_subagent_type"
_APP_DATA_DIRS = ("antigravity-cli", "antigravity", "antigravity-ide")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_SENDER_RE = re.compile(r"\[Message\][^\n]*\bsender=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", re.IGNORECASE)
_CHILD_SCAN_BYTES = 65536
_PARENT_SCAN_BYTES = 2 * 1024 * 1024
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


def _agent_fields(payload: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    agent_id = _str_field(payload, "agentId") or _str_field(payload, "agent_id")
    if agent_id:
        fields["agent_id"] = agent_id
    agent_type = (
        _str_field(payload, "agentType")
        or _str_field(payload, "subagentType")
        or _str_field(payload, "agentName")
        or _str_field(payload, "agent_type")
    )
    if agent_type:
        fields["agent_type"] = agent_type
    return fields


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
    artifact_dir = _str_field(payload, "artifactDirectoryPath")
    if artifact_dir:
        base["artifact_dir"] = artifact_dir
    base.update(_agent_fields(payload))
    for key in ("source", "turn_id"):
        value = _str_field(payload, key)
        if value:
            base[key] = value
    return base


def _is_valid_transcript_path(transcript_path: Path, session_id: str) -> bool:
    if _UUID_RE.fullmatch(session_id) is None or len(transcript_path.parents) < 4:
        return False
    return (
        transcript_path.name == "transcript.jsonl"
        and transcript_path.parent.name == "logs"
        and transcript_path.parents[1].name == ".system_generated"
        and transcript_path.parents[2].name == session_id
    )


def _parent_id_from_child_transcript(child_path: Path) -> str:
    try:
        with child_path.open(encoding="utf-8", errors="replace") as handle:
            raw = handle.read(_CHILD_SCAN_BYTES)
    except OSError:
        return ""
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("source") != "SYSTEM" or entry.get("type") != "SYSTEM_MESSAGE":
            continue
        content = entry.get("content")
        if not isinstance(content, str):
            continue
        match = _SENDER_RE.search(content)
        if match is not None:
            return match.group(1)
    return ""


def _read_tail_bytes(path: Path, limit: int) -> bytes:
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        if size <= limit:
            handle.seek(0)
            return handle.read()
        handle.seek(size - limit)
        handle.readline()
        return handle.read()


def _read_tail_lines(path: Path, limit: int) -> list[str]:
    try:
        raw = _read_tail_bytes(path, limit)
    except OSError:
        return []
    return raw.decode("utf-8", errors="replace").splitlines()


def _unwrap_type_name(raw_type: object) -> str:
    if not isinstance(raw_type, str):
        return ""
    if raw_type.startswith('"') and raw_type.endswith('"'):
        try:
            decoded = json.loads(raw_type)
        except ValueError:
            return ""
        return decoded if isinstance(decoded, str) else ""
    return raw_type


def _parse_json_dict(line: str) -> dict[str, Any] | None:
    if not line.strip():
        return None
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def _record_invoke_calls(entry: dict[str, Any], step_index: int, pending_calls: dict[int, str]) -> None:
    tool_calls = entry.get("tool_calls")
    if not isinstance(tool_calls, list):
        return
    for idx, call in enumerate(tool_calls):
        if not isinstance(call, dict) or call.get("name") != "invoke_subagent":
            continue
        args = call.get("args")
        type_name = _unwrap_type_name(args.get("TypeName")) if isinstance(args, dict) else ""
        if type_name:
            pending_calls[step_index + 1 + idx] = type_name


def _matched_invoke_type(entry: dict[str, Any], pending_calls: dict[int, str], conv_re: re.Pattern[str]) -> str:
    step_index = entry.get("step_index")
    if not isinstance(step_index, int):
        return ""
    candidate = pending_calls.get(step_index)
    content = entry.get("content")
    if candidate and isinstance(content, str) and conv_re.search(content) is not None:
        return candidate
    return ""


def _step_subagent_type(entry: dict[str, Any], pending_calls: dict[int, str], conv_re: re.Pattern[str]) -> str:
    source, entry_type, step_index = entry.get("source"), entry.get("type"), entry.get("step_index")
    if source == "MODEL" and entry_type == "PLANNER_RESPONSE" and isinstance(step_index, int):
        _record_invoke_calls(entry, step_index, pending_calls)
        return ""
    if source == "MODEL" and entry_type == "GENERIC":
        return _matched_invoke_type(entry, pending_calls, conv_re)
    return ""


def _subagent_type_from_parent_transcript(parent_path: Path, child_id: str) -> str:
    pending_calls: dict[int, str] = {}
    conv_re = re.compile(rf'"conversationId"\s*:\s*"{re.escape(child_id)}"')
    for line in _read_tail_lines(parent_path, _PARENT_SCAN_BYTES):
        entry = _parse_json_dict(line)
        if entry is None:
            continue
        matched = _step_subagent_type(entry, pending_calls, conv_re)
        if matched:
            return matched
    return ""


def _transcript_from_artifact_dir(artifact_dir: str, session_id: str) -> Path | None:
    if not artifact_dir:
        return None
    art = Path(artifact_dir)
    for base in (art, art.parent):
        if base.name != session_id:
            continue
        candidate = base / ".system_generated" / "logs" / "transcript.jsonl"
        if candidate.is_file():
            return candidate
    return None


def _resolve_child_transcript(payload: dict[str, Any], session_id: str) -> Path | None:
    if _UUID_RE.fullmatch(session_id) is None:
        return None
    transcript = _str_field(payload, "transcript_path")
    if transcript:
        candidate = Path(transcript)
        if _is_valid_transcript_path(candidate, session_id) and candidate.is_file():
            return candidate
    from_art = _transcript_from_artifact_dir(_str_field(payload, "artifact_dir"), session_id)
    if from_art is not None:
        return from_art
    home = Path.home()
    for app_dir in _APP_DATA_DIRS:
        candidate = home / ".gemini" / app_dir / "brain" / session_id / ".system_generated" / "logs" / "transcript.jsonl"
        if candidate.is_file():
            return candidate
    return None


def _read_cached_subagent_type(session_id: str, state_root: str | Path | None) -> str | None:
    try:
        stored = session_state.read_state(session_id, state_root).get(SUBAGENT_TYPE_KEY)
    except (OSError, ValueError, TypeError):
        return None
    return stored if isinstance(stored, str) else None


def _write_cached_subagent_type(session_id: str, resolved: str, state_root: str | Path | None) -> None:
    try:
        session_state.update_state(session_id, lambda state: {**state, SUBAGENT_TYPE_KEY: resolved}, state_root)
    except (OSError, ValueError, TypeError):
        return


def resolve_subagent_type(payload: dict[str, Any], state_root: str | Path | None) -> str:
    stated = payload.get("agent_type")
    if isinstance(stated, str) and stated:
        return stated
    session_id = _str_field(payload, "session_id")
    if not session_id:
        return ""
    cached = _read_cached_subagent_type(session_id, state_root)
    if cached is not None:
        return cached
    child_path = _resolve_child_transcript(payload, session_id)
    if child_path is None:
        return ""
    parent_id = _parent_id_from_child_transcript(child_path)
    if not parent_id or _UUID_RE.fullmatch(parent_id) is None:
        return ""
    parent_path = child_path.parents[3] / parent_id / ".system_generated" / "logs" / "transcript.jsonl"
    resolved = _subagent_type_from_parent_transcript(parent_path, session_id)
    if resolved:
        _write_cached_subagent_type(session_id, resolved, state_root)
        return resolved
    return ""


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
