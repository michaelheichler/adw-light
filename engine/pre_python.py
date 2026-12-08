from __future__ import annotations

import operator
import time
from pathlib import Path
from typing import NamedTuple

import pre_write
from lib import tests_policy, wording_debt
from lib.catalog_actions import notice_template, notice_text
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
UNPROVEN_REASON = notice_template("python_unproven")
SNIPPET_LIMIT = 180


def _tool_input(payload: dict) -> dict[str, object]:
    fields = exact_string_dict(payload)
    for key in ("tool_input", "toolInput", "input"):
        value = fields.get(key)
        if operator.is_(type(value), dict):
            return exact_string_dict(value)
    raise ValueError(notice_text("python_no_input"))


def _code(payload: dict) -> str:
    value = _tool_input(payload).get("code")
    if not operator.is_(type(value), str) or not value.strip():
        raise ValueError(notice_text("python_no_code"))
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


class _PythonHook(NamedTuple):
    payload: dict
    cfg: dict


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
    hook = _PythonHook(payload, payload_hook_config(config, payload))
    return run_with_ledger(
        hook="pre_python",
        payload=payload,
        gate=lambda turn_id: _gate(hook, turn_id, unproven),
        ledger_root=hook.cfg.get("ledger_root"),
        state_root=hook.cfg.get("state_root"),
    )


def _gate(hook: _PythonHook, turn_id: str, unproven: _Unproven) -> dict:
    started = time.monotonic()
    payload, cfg = hook
    findings = _unread_findings(payload, cfg, unproven.writes)
    decisions = record_findings(
        session_id=session_id(payload), hook="pre_python", event="PreToolUse", findings=findings,
        turn_id=turn_id, tool_use_id=tool_use_id(payload),
        duration_ms=int((time.monotonic() - started) * 1000),
        root=cfg.get("ledger_root"), config=cfg,
    ) if findings else []
    kind, message = verdict_message(decisions, cfg)
    if kind == "block":
        return deny(message)
    return _record_unproven(hook, unproven)


def _unread_findings(payload: dict, cfg: dict, writes: tuple[LiteralWrite, ...]) -> list[dict]:
    folder = Path(cwd(payload) or ".")
    unread = [write for write in writes if write.content is None]
    targets = [str(resolved_path(write.path, folder)) for write in unread]
    protected = [found for target in targets for found in path_findings(target, cfg, cwd=folder)]
    files = [write for write in unread if not write.creates_directory]
    changes = [_unread_change(write.path, folder) for write in files]
    gate = tests_policy.Gate(payload, cfg, time.time())
    return protected + wording_debt.gate_findings(gate, changes)


def _unread_change(path: str, folder: Path) -> tests_policy.PendingChange:
    before = tests_policy.read_before(resolved_path(path, folder))
    return tests_policy.PendingChange(path, before, None, after_unknown=True)


def _record_unproven(hook: _PythonHook, unproven: _Unproven) -> dict:
    payload, cfg = hook
    reason = UNPROVEN_REASON.format(rejection=unproven.rejection)
    row = not_checked_row(
        session_id=session_id(payload), hook="pre_python", path=cwd(payload), reason=reason,
    )
    row.update(
        rule=UNPROVEN_RULE,
        outcome=resolve_outcome({"rule": UNPROVEN_RULE}, cfg).value,
        detail=reason,
        snippet=unproven.code.strip()[:SNIPPET_LIMIT],
    )
    append_row(row, cfg.get("ledger_root"))
    return allow()


if __name__ == "__main__":
    write_payload(run(read_payload()))
