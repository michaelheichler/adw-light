from __future__ import annotations

from pathlib import Path
from typing import Callable, NamedTuple

from lib import (
    blocker_state, git_facts, host, payloads, scan_input, session_state, stop_scan, turn_retry,
)
from lib.binary_content import CONTENT_SAMPLE_BYTES
from lib.config import payload_hook_config, resolve_outcome
from lib.end_turn import record_subagent_note, subagent_note, turn_outcome, unreadable_state_notice
from lib.hookio import (
    PARSE_FAILURE,
    STATE_FAILURE,
    advise,
    join_notices,
    read_payload,
    stop_block,
    system_message,
    write_payload,
)
from lib.regular_file import open_regular
from lib.reporting import append_row, now_iso, run_with_ledger

STOP_EVENT = "Stop"
HEADER_NOTE_RULE = "generated_header_note"
HEADER_NOTE_LEAD = (
    "agent-discipline-watcher: a generated-header phrase is the only sign that "
    "these files are generated, so their length findings stay a note and do not block this Stop. "
    "Mark a file that a tool writes as linguist-generated in .gitattributes "
    "to make that a git fact."
)


class _StopTurn(NamedTuple):
    payload: dict
    cfg: dict
    until: float


def _has_header_phrase(path: Path) -> bool:
    try:
        with open_regular(path) as handle:
            head = handle.read(CONTENT_SAMPLE_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return False
    return scan_input.has_generated_marker(head)


def _header_marked(payload: dict, cfg: dict, scan_paths: stop_scan.ScanPaths) -> list[Path]:
    scope = blocker_state.BlockerScope(
        payloads.session_id(payload), payloads.agent_id(payload), cfg.get("state_root"),
    )
    tracked = blocker_state.scan_state(scope).paths
    candidates = (scan_paths.candidate(raw_path) for raw_path in tracked)
    return [path for path in candidates if path is not None and _has_header_phrase(path)]


def _length_row(path: Path, cfg: dict) -> dict | None:
    counted = scan_input.file_line_count(path)
    if counted is None:
        return None
    row = scan_input.fallback_findings_from_count(path, *counted)[0]
    if row.get("rule") != "file_too_long" or resolve_outcome(row, cfg) != "block":
        return None
    return row


def _note_line(row: dict, path: Path) -> str:
    return f"{path}:{row['line']} {row['detail']}. {row['action']} ({row['rule']})"


def _header_note(marked: list[Path], cfg: dict, reason: str) -> str:
    if not marked:
        return ""
    facts = git_facts.query(marked, (git_facts.GENERATED_ATTRIBUTE,))
    lines = []
    with git_facts.gathered(facts):
        for path in marked:
            blocked = facts.is_generated(path) or str(path) in reason
            row = None if blocked else _length_row(path, cfg)
            if row is not None:
                lines.append(_note_line(row, path))
    return join_notices(HEADER_NOTE_LEAD, *lines) if lines else ""


def _record_header_note(payload: dict, cfg: dict, turn_id: str, note: str) -> None:
    append_row({
        "ts": now_iso(), "session_id": payloads.session_id(payload), "hook": "stop",
        "event": STOP_EVENT, "family": "code", "rule": HEADER_NOTE_RULE, "path": "",
        "tool_use_id": "", "turn_id": turn_id, "outcome": "observe", "duration_ms": 0,
        "detail": note,
    }, cfg.get("ledger_root"))


def _record_codex_notes(turn: _StopTurn, turn_id: str, note: str, header_note: str) -> None:
    if note:
        record_subagent_note(turn.payload, turn.cfg, turn_id, note)
    if header_note:
        _record_header_note(turn.payload, turn.cfg, turn_id, header_note)


def _verdict(turn: _StopTurn, turn_id: str) -> dict:
    with git_facts.remembered():
        return _remembered_verdict(turn, turn_id)


def _remembered_verdict(turn: _StopTurn, turn_id: str) -> dict:
    payload, cfg, until = turn
    scan_paths = stop_scan.ScanPaths.from_cwd(payloads.cwd(payload))
    marked = _header_marked(payload, cfg, scan_paths)
    ended = turn_outcome(payload, cfg, turn_id, until=until, scan_paths=scan_paths)
    outcome, foreign, noted = ended
    header_note = _header_note(marked, cfg, outcome.reason)
    session_id, state_root = payloads.session_id(payload), cfg.get("state_root")
    own = join_notices(session_state.take_recovery_notice(session_id, state_root), outcome.notice)
    note = subagent_note(session_id, state_root, noted)
    on_codex = host.is_codex_host()
    if on_codex:
        _record_codex_notes(turn, turn_id, note, header_note)
    lead_note = "" if on_codex else join_notices(header_note, note)
    if outcome.reason:
        shown = join_notices(own, lead_note)
        return {**stop_block(outcome.reason), **(system_message(shown) if shown else {})}
    if on_codex:
        return {}
    notice = join_notices(own, foreign.notice, lead_note)
    shown = system_message(notice) if notice else {}
    return {**advise(header_note, STOP_EVENT), **shown} if header_note else shown


def _closed_turn_id(session_id: str, cfg: dict, retry: bool) -> str:
    if retry:
        return ""
    value = session_state.read_state(session_id, cfg.get("state_root")).get("turn_id")
    session_state.advance_turn(session_id, cfg.get("state_root"))
    return value if isinstance(value, str) else ""


def _gate(turn: _StopTurn) -> Callable[[str], dict]:
    def gate(turn_id: str) -> dict:
        return _verdict(turn, turn_id)

    return gate


def _run(payload: dict, config: dict | None, until: float) -> dict:
    cfg = payload_hook_config(config, payload)
    if notice := unreadable_state_notice(payload, cfg, "stop"):
        return {} if host.is_codex_host() else system_message(notice)
    session_id = payloads.session_id(payload)
    retry_turn_id = turn_retry.retry_turn_id(session_id, cfg.get("state_root"))
    state_turn_id = _closed_turn_id(session_id, cfg, payloads.stop_hook_active(payload))
    known = payloads.turn_id(payload) or retry_turn_id or state_turn_id
    return run_with_ledger(
        hook="stop",
        payload=payload,
        gate=_gate(_StopTurn(payload, cfg, until)),
        ledger_root=cfg.get("ledger_root"),
        state_root=cfg.get("state_root"),
    )


def run(
    payload: dict,
    config: dict | None = None,
    *,
    provider: object | None = None,
    until: float | None = None,
) -> dict:
    try:
        if payload is PARSE_FAILURE or not payloads.session_id(payload):
            return stop_block(STATE_FAILURE + "invalid Stop payload")
        return _run(payload, config, stop_scan.deadline() if until is None else until)
    except Exception as exc:
        return stop_block(STATE_FAILURE + str(exc))


if __name__ == "__main__":
    write_payload(run(read_payload()))
