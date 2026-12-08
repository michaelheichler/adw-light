from __future__ import annotations

import json
import operator
import sys
from collections.abc import Callable

try:
    from . import host, payload_projection
    from .catalog_actions import notice_template, notice_text
except ImportError:
    import host
    import payload_projection
    from catalog_actions import notice_template, notice_text


CONTRACT_MAX_CHARS = 4000
MAX_RESPONSE_BYTES = 4096
PREFIX_CHARS = 65_536
INPUT_OVERFLOW = {}
STATE_FAILURE = notice_text("state_failure")
PAYLOAD_FAILURE = notice_text("payload_failure")
CONFIG_FAILURE = notice_template("config_failure")
UNREADABLE_PAYLOAD = "unreadable hook payload"


def join_notices(*parts: str | None) -> str:
    return "\n".join(part for part in parts if part)


def payload_failure(cause: object) -> str:
    return PAYLOAD_FAILURE + str(cause)


def _is_payload_failure(exc: Exception) -> bool:
    return isinstance(exc, ValueError) and str(exc) == UNREADABLE_PAYLOAD


def _config_path(cwd: str | None) -> str | None:
    if not cwd:
        return None
    try:
        from .config import project_config_path
    except ImportError:
        from config import project_config_path
    try:
        path = project_config_path(cwd)
        return str(path) if path.exists() else None
    except (OSError, RuntimeError, ValueError):
        return None


def config_failure(subject: str, cause: object, cwd: str | None = None) -> str:
    path = _config_path(cwd)
    advice = notice_text("config_advice", path=path) if path else notice_text("config_advice_missing")
    return CONFIG_FAILURE.format(subject=subject, advice=advice) + str(cause)

_CONTRACT_TEXT = notice_template("contract")

CONTRACT = _CONTRACT_TEXT[:CONTRACT_MAX_CHARS]
CONTRACT_REMINDER = notice_text("contract_reminder")
PARSE_FAILURE = {"_parse_failure": True}


def read_payload() -> dict:
    prefix = ""
    try:
        prefix = sys.stdin.read(PREFIX_CHARS)
        raw = prefix + sys.stdin.read()
        if not raw.strip():
            return {}
        payload = json.loads(payload_projection.without_response_strings(raw))
    except (MemoryError, OverflowError):
        INPUT_OVERFLOW.clear()
        INPUT_OVERFLOW.update(payload_projection.overflow_fields(prefix))
        return INPUT_OVERFLOW
    except (ValueError, RecursionError) as exc:
        sys.stderr.write(f"agent-discipline-watcher: unreadable hook payload ({exc})\n")
        return PARSE_FAILURE
    if not operator.is_(type(payload), dict):
        sys.stderr.write("agent-discipline-watcher: unreadable hook payload (expected JSON object)\n")
        return PARSE_FAILURE
    return payload


def _clip_utf8(value: object, limit: int) -> str:
    text = str(value)
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[: max(limit - 3, 0)].decode("utf-8", errors="ignore") + "..."


def _safe_text(value: str) -> str:
    return "".join(
        character
        if character == "\n" or (
            ord(character) >= 32
            and ord(character) != 127
            and not 0x80 <= ord(character) <= 0x9F
            and not 0x202A <= ord(character) <= 0x202E
            and not 0x2066 <= ord(character) <= 0x2069
        )
        else " "
        for character in value
    )


def _clip_keeping_tail(value: object, limit: int) -> str:
    text = str(value)
    if len(text.encode("utf-8")) <= limit:
        return text
    head, newline, tail = text.rpartition("\n")
    room = limit - len(tail.encode("utf-8")) - 1
    if not newline or room < 4:
        return _clip_utf8(text, limit)
    return _clip_utf8(head, room) + "\n" + tail


def _compact_specific(specific: object, limit: int) -> dict | None:
    if not isinstance(specific, dict):
        return None
    compact: dict[str, object] = {}
    for key, key_limit in (("hookEventName", 128), ("permissionDecision", 32)):
        value = specific.get(key)
        if isinstance(value, str):
            compact[key] = _clip_utf8(_safe_text(value), key_limit)
    for key in ("additionalContext", "permissionDecisionReason"):
        value = specific.get(key)
        if isinstance(value, str):
            compact[key] = _clip_keeping_tail(value, limit)
    return compact


def _safe_fields(fields: dict, keys: tuple[str, ...]) -> dict:
    safe = dict(fields)
    for key in keys:
        value = safe.get(key)
        if isinstance(value, str):
            safe[key] = _safe_text(value)
    return safe


def _safe_step(step: object) -> object:
    if not isinstance(step, dict):
        return step
    safe = dict(step)
    sys_msg = safe.get("systemMessage")
    if isinstance(sys_msg, dict) and isinstance(sys_msg.get("systemMessage"), str):
        safe["systemMessage"] = {**sys_msg, "systemMessage": _safe_text(sys_msg["systemMessage"])}
    err_msg = safe.get("errorMessage")
    if isinstance(err_msg, dict) and isinstance(err_msg.get("userMessage"), str):
        safe["errorMessage"] = {**err_msg, "userMessage": _safe_text(err_msg["userMessage"])}
    if isinstance(safe.get("userMessage"), str):
        safe["userMessage"] = _safe_text(safe["userMessage"])
    return safe


def _compact_step(step: object, limit: int) -> object:
    if not isinstance(step, dict):
        return step
    compact = dict(step)
    sys_msg = compact.get("systemMessage")
    if isinstance(sys_msg, dict) and isinstance(sys_msg.get("systemMessage"), str):
        compact["systemMessage"] = {**sys_msg, "systemMessage": _clip_keeping_tail(sys_msg["systemMessage"], limit)}
    err_msg = compact.get("errorMessage")
    if isinstance(err_msg, dict) and isinstance(err_msg.get("userMessage"), str):
        compact["errorMessage"] = {**err_msg, "userMessage": _clip_keeping_tail(err_msg["userMessage"], limit)}
    if isinstance(compact.get("userMessage"), str):
        compact["userMessage"] = _clip_keeping_tail(compact["userMessage"], limit)
    return compact


def _sanitized_payload(payload: dict) -> dict:
    safe_payload = _safe_fields(payload, ("reason", "systemMessage", "terminationBehavior"))
    specific = safe_payload.get("hookSpecificOutput")
    if isinstance(specific, dict):
        safe_payload["hookSpecificOutput"] = _safe_fields(
            specific, ("hookEventName", "permissionDecision", "additionalContext", "permissionDecisionReason"),
        )
    steps = safe_payload.get("injectSteps")
    if isinstance(steps, list):
        safe_payload["injectSteps"] = [_safe_step(step) for step in steps]
    return safe_payload


def _serialized(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def _within_envelope(safe_payload: dict) -> bool:
    return len(_serialized(safe_payload).encode("utf-8")) <= MAX_RESPONSE_BYTES


def fits_once(message: str) -> bool:
    return sends_whole(claude_pretool_response(deny(message)))


def sends_whole(payload: dict) -> bool:
    return _within_envelope(_sanitized_payload(payload))


def _compacted(safe_payload: dict, model: int, user: int) -> dict:
    if "injectSteps" in safe_payload and isinstance(safe_payload["injectSteps"], list):
        compacted: dict[str, object] = {
            "injectSteps": [_compact_step(step, model) for step in safe_payload["injectSteps"]],
        }
        if isinstance(safe_payload.get("terminationBehavior"), str):
            compacted["terminationBehavior"] = _clip_utf8(safe_payload["terminationBehavior"], 64)
        return compacted
    if "decision" in safe_payload:
        reason = _clip_keeping_tail(safe_payload.get("reason", ""), model)
        compacted = {"decision": _clip_utf8(safe_payload["decision"], 64), "reason": reason}
    else:
        compacted = {"systemMessage": _clip_keeping_tail(safe_payload.get("reason", safe_payload.get("systemMessage", "")), user)}
        if "reason" in safe_payload:
            compacted["reason"] = _clip_keeping_tail(safe_payload["reason"], model)
    compact_specific = _compact_specific(safe_payload.get("hookSpecificOutput"), model)
    if compact_specific:
        compacted["hookSpecificOutput"] = compact_specific
    return compacted


def _largest(fits: Callable[[int], bool]) -> int:
    low, high = 0, MAX_RESPONSE_BYTES
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


def _bounded_payload(payload: dict) -> dict:
    safe_payload = _sanitized_payload(payload)
    if _within_envelope(safe_payload):
        return safe_payload
    if _within_envelope(_compacted(safe_payload, MAX_RESPONSE_BYTES, 0)):
        user = _largest(lambda size: _within_envelope(_compacted(safe_payload, MAX_RESPONSE_BYTES, size)))
        return _compacted(safe_payload, MAX_RESPONSE_BYTES, user)
    model = _largest(lambda size: _within_envelope(_compacted(safe_payload, size, size)))
    return _compacted(safe_payload, model, model)


def write_payload(payload: dict) -> None:
    sys.stdout.write(_serialized(_bounded_payload(payload)))
    sys.stdout.write("\n")


def deny(reason: str) -> dict:
    return {
        "decision": "block",
        "reason": reason,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }


def claude_pretool_response(payload: dict) -> dict:
    specific = payload.get("hookSpecificOutput")
    if not isinstance(specific, dict) or specific.get("permissionDecision") != "deny":
        return payload
    return {"hookSpecificOutput": dict(specific)}


def claude_feedback_response(payload: dict, event: str) -> dict:
    if payload.get("decision") != "block":
        return payload
    return advise(str(payload.get("reason") or notice_text("feedback_fallback")), event)


def allow() -> dict:
    return {}


def context(message: str, event: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}


def stop_block(reason: str) -> dict:
    return {"decision": "block", "reason": reason}


def system_message(message: str) -> dict:
    return {"systemMessage": message}


def advise(message: str, event: str) -> dict:
    if host.is_codex_host():
        return context(message, event)
    return {
        "systemMessage": message,
        "hookSpecificOutput": {"hookEventName": event, "additionalContext": message},
    }


def fail_closed(subject: str, fn: Callable[[], dict], cwd: str | None = None) -> dict:
    try:
        return fn()
    except Exception as exc:
        return deny(payload_failure(exc) if _is_payload_failure(exc) else config_failure(subject, exc, cwd))
