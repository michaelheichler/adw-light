from __future__ import annotations

import operator
import time
from pathlib import Path
from typing import NamedTuple

import pre_write
from lib.config import payload_hook_config, resolve_outcome
from lib.hookio import PARSE_FAILURE, allow, deny, fail_closed, read_payload, write_payload
from lib.not_checked import not_checked_row
from lib.opaque_write import LiteralWrite, python_literal_writes
from lib.payloads import cwd, exact_string_dict, resolved_path, session_id, tool_use_id
from lib.protected import path_findings
from lib.python_payload import python_rejection
from lib.reporting import append_row, record_findings, run_with_ledger, verdict_message

PYTHON_TOOL = "Python"
UNPROVEN_RULE = "write_unproven"
UNPROVEN_REASON = (
    "The Python tool call could not be proven read-only. The checker rejected {rejection}."
)
SNIPPET_LIMIT = 180


def _tool_input(payload: dict) -> dict[str, object]:
    fields = exact_string_dict(payload)
    for key in ("tool_input", "toolInput", "input"):
        value = fields.get(key)
        if operator.is_(type(value), dict):
            return exact_string_dict(value)
    raise ValueError("Python tool input is missing")


def _code(payload: dict) -> str:
    value = _tool_input(payload).get("code")
    if not operator.is_(type(value), str) or not value.strip():
        raise ValueError("Python tool input must contain non-empty string code")
    return value


def run(payload: dict, config: dict | None = None) -> dict:
    return fail_closed("Python", lambda: _checked_run(payload, config), cwd(payload))


def _checked_run(payload: dict, config: dict | None) -> dict:
    if payload is PARSE_FAILURE:
        raise ValueError("unreadable hook payload")
    code = _code(payload)
    rejection = python_rejection(code, cwd=cwd(payload) or None)
    if not rejection:
        return allow()
    writes = python_literal_writes(code)
    scanned = _scanned_refusal(payload, config, writes)
    return scanned or _unproven(payload, config, _Unproven(code, rejection, writes))


class _Unproven(NamedTuple):
    code: str
    rejection: str
    writes: tuple[LiteralWrite, ...]


def _scanned_refusal(payload: dict, config: dict | None, writes: tuple[LiteralWrite, ...]) -> dict:
    for write in writes:
        if write.content is None:
            continue
        tool_input = {"file_path": write.path, "content": write.content}
        written = {**payload, "tool_name": "Write", "tool_input": tool_input}
        reply = pre_write.run(written, config)
        if reply.get("decision") == "block":
            return reply
    return {}


def _unproven(payload: dict, config: dict | None, unproven: _Unproven) -> dict:
    cfg = payload_hook_config(config, payload)
    return run_with_ledger(
        hook="pre_python",
        payload=payload,
        gate=lambda turn_id: _gate(payload, cfg, turn_id, unproven),
        ledger_root=cfg.get("ledger_root"),
        state_root=cfg.get("state_root"),
    )


def _gate(payload: dict, cfg: dict, turn_id: str, unproven: _Unproven) -> dict:
    started = time.monotonic()
    folder = Path(cwd(payload) or ".")
    findings = [
        finding for write in unproven.writes if write.content is None
        for finding in path_findings(str(resolved_path(write.path, folder)), cfg, cwd=folder)
    ]
    decisions = record_findings(
        session_id=session_id(payload), hook="pre_python", event="PreToolUse", findings=findings,
        turn_id=turn_id, tool_use_id=tool_use_id(payload),
        duration_ms=int((time.monotonic() - started) * 1000),
        root=cfg.get("ledger_root"), config=cfg,
    ) if findings else []
    kind, message = verdict_message(decisions, cfg)
    if kind == "block":
        return deny(message)
    return _record_unproven(payload, cfg, unproven.code, unproven.rejection)


def _record_unproven(payload: dict, cfg: dict, code: str, rejection: str) -> dict:
    reason = UNPROVEN_REASON.format(rejection=rejection)
    row = not_checked_row(
        session_id=session_id(payload), hook="pre_python", path=cwd(payload), reason=reason,
    )
    row.update(
        rule=UNPROVEN_RULE,
        outcome=resolve_outcome({"rule": UNPROVEN_RULE}, cfg).value,
        detail=reason,
        snippet=code.strip()[:SNIPPET_LIMIT],
    )
    append_row(row, cfg.get("ledger_root"))
    return allow()


if __name__ == "__main__":
    write_payload(run(read_payload()))
