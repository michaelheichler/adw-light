from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from . import (
    blocker_state, git_facts, held_verdicts, imported_baseline, payloads, scan_cache, session_state,
    stop_scan,
)
from .config import resolve_outcome
from .reporting import append_row, compact_block, now_iso
from .stop_stall import BlockingSet, ReasonBuilder, StopCall, StopOutcome, guarded

QUEUED_HEADER = "agent-discipline-watcher: Stop ran out of time. Work stays tracked for the next Stop."
DUPLICATES_UNCHECKED = (
    "agent-discipline-watcher: Stop ran out of time before the duplicate content check. "
    "The check runs again at the next Stop."
)
ROTATION_KEY = "stop_rotation"
SUBAGENT_NOTE_KEY = "subagent_note"
SUBAGENT_NOTE_RULE = "subagent_findings"
StateRoot = str | os.PathLike[str] | None
SUBAGENT_NOTE_HEADER = (
    "agent-discipline-watcher: these findings belong to subagents. "
    "They block only the Stop of the subagent that owns them, not this Stop."
)
HELD_STATE_UNREADABLE_REASON = "held_state_unreadable"
HELD_STATE_RELEASE = (
    "agent-discipline-watcher: ADW cannot read the state it holds for this session in {path}, "
    "so this Stop skips its checks and lets the turn end."
)


@dataclass(frozen=True, slots=True)
class BatchScanRequest:
    session_id: str
    cwd: str
    paths: tuple[str, ...]
    config: dict
    deadline: float = float("inf")


class _ScopeVerdict(NamedTuple):
    outcome: StopOutcome
    noted: tuple[str, ...] = ()


def _noted(blocking: BlockingSet) -> tuple[str, ...]:
    entries = [f"{row.get('path', '')} ({row.get('rule', '')})" for row in blocking.findings]
    return tuple(sorted(set(entries + blocking.residual)))


def _agent_written(paths: tuple[str, ...], cfg: dict) -> list[str]:
    kept = []
    for path in paths:
        snapshot = imported_baseline.lookup(cfg, path)
        if snapshot is None or imported_baseline.file_digest(path) != snapshot.digest:
            kept.append(path)
    return kept


def _batch_findings(
    request: BatchScanRequest, pending: dict[str, str], roots: tuple[Path, ...],
) -> list[dict] | None:
    if blocker_state.BATCH_KEY not in pending or len(request.paths) < 2:
        return []
    import batch
    try:
        with stop_scan.scan_alarm(request.deadline):
            paths = _agent_written(request.paths, request.config)
            rows = batch.duplicate_findings_for_paths(request.cwd, paths, request.config, roots=roots)
    except stop_scan.OutOfTime:
        return None
    return [row for row in rows if resolve_outcome(row, request.config) == "block"]


def _remaining_reason(session_id: str, agent_id: str, root) -> str:
    pending, _paths, _revision = blocker_state.details(session_id, agent_id, root)
    return "\n".join(dict.fromkeys(pending.values()))


def _residual_reasons(pending: dict[str, str], paths: list[str]) -> list[str]:
    resolved = set(paths) | {blocker_state.BATCH_KEY}
    return [value for key, value in pending.items() if key not in resolved]


def _finding_reason(blocking: BlockingSet, cfg: dict) -> ReasonBuilder:
    def build(report: str | None) -> tuple[str, str]:
        if not blocking.findings:
            return "\n".join(dict.fromkeys(blocking.residual)), ""
        reason, written = compact_block(blocking.findings, cfg, report_path=report)
        return "\n".join(dict.fromkeys([reason, *blocking.residual])), written

    return build


def _blocking_set(
    scanned: stop_scan.Rescan, findings: list[dict], residual: list[str],
) -> BlockingSet:
    owned = any(not row.get(stop_scan.INHERITED_FIELD) for row in findings) or any(v.startswith("1") for v in scanned.stamps.values())
    return BlockingSet(findings, residual, tuple(path + stamp for path, stamp in scanned.stamps.items()), owned)


def _sink(call: StopCall) -> stop_scan.NotCheckedSink:
    return stop_scan.NotCheckedSink.for_hook(call.scope.session_id, call.hook, call.cfg)


def _cut_notice(call: StopCall, scanned: stop_scan.Rescan, duplicates: list[dict] | None) -> str:
    _sink(call).record(scanned.skipped, stop_scan.STOP_SCAN_CAP_REASON)
    notices = [stop_scan.skipped_reason(scanned.skipped)] if scanned.skipped else []
    if duplicates is None:
        notices.append(DUPLICATES_UNCHECKED)
    return "\n".join(notices)


def _held_outcome(call: StopCall, blocking: BlockingSet, notice: str) -> StopOutcome:
    if not blocking.findings and not blocking.residual:
        return StopOutcome("", notice)
    outcome = guarded(call, blocking, _finding_reason(blocking, call.cfg))
    return StopOutcome(outcome.reason, "\n".join(part for part in (outcome.notice, notice) if part))


def _scan_scope(call: StopCall, state: blocker_state.ScanState, scan_paths: stop_scan.ScanPaths,
                until: float, clock: Callable[[], float]) -> tuple[stop_scan.Rescan, blocker_state.PartialScan | None]:
    scanned = stop_scan.rescan(
        state.paths, scan_paths, call.cfg, until, clock, frozenset(state.pause),
        agent_id=call.scope.agent_id,
    )
    stop_scan.record_reports(call.cfg, scanned.reports)
    skipped = set(scanned.skipped)
    scanned.stamps = {path: stamp for path, stamp in state.stamps.items() if path in skipped}
    scanned.stamps.update(scan_cache.identities(scanned.findings))
    scanned.findings.extend(row for row in state.findings if row["path"] in skipped)
    if not scanned.skipped and scanned.stamps == state.stamps:
        return scanned, None
    cursor = scanned.cut
    pause = set(state.pause).difference(scanned.paused, scanned.clean)
    if cursor and not scanned.existing and scanned.cut_left >= stop_scan.FULL_TURN:
        pause.add(cursor)
        gone = set(scanned.clean)
        cursor = next((path for path in state.paths[state.paths.index(cursor) + 1:] if path not in gone), cursor)
    clean = scanned.clean if skipped and blocker_state.BATCH_KEY not in state.pending else []
    return scanned, blocker_state.PartialScan(clean, cursor, scanned.findings, scanned.stamps, sorted(pause), str(scan_paths.directory))


def _released_reporter(call: StopCall, scan_paths: stop_scan.ScanPaths, until: float,
                       clock: Callable[[], float]) -> blocker_state.Reporter:
    def report(released: list[str]) -> frozenset[str]:
        paths = {raw: path for raw in released if (path := scan_paths.candidate(raw)) is not None}
        agent_id = call.scope.agent_id
        scans = stop_scan.released_reports(paths, call.cfg, until, clock, agent_id=agent_id)
        stop_scan.record_reports(call.cfg, scans.values())
        return frozenset(scans)

    return report


def _scope_verdict(cwd: str, call: StopCall, until: float, scan_paths: stop_scan.ScanPaths,
                   clock: Callable[[], float]) -> _ScopeVerdict:
    scope, cfg = call.scope, call.cfg
    state = blocker_state.scan_state(scope, _released_reporter(call, scan_paths, until, clock))
    pending, paths, revision = state.pending, state.paths, state.revision
    scanned, partial = _scan_scope(call, state, scan_paths, until, clock)
    request = BatchScanRequest(scope.session_id, cwd, tuple(scanned.existing), cfg, until)
    batch_cut = scanned.skipped and blocker_state.BATCH_KEY in pending
    duplicates = None if batch_cut else _batch_findings(request, pending, scan_paths.roots)
    residual = _residual_reasons(pending, paths)
    findings = scanned.findings + (duplicates or [])
    if findings or scanned.skipped or duplicates is None:
        if partial is not None:
            blocker_state.settle_partial(scope, revision, partial)
        blocking = _blocking_set(scanned, findings, residual)
        held = _held_outcome(call, blocking, _cut_notice(call, scanned, duplicates))
        return _ScopeVerdict(held, _noted(blocking))
    path_keys = set(paths)
    cleared = [key for key in pending if key in path_keys]
    if paths:
        cleared.extend([blocker_state.BATCH_KEY, *blocker_state.RESCAN_RELEASED_KEYS])
    blocker_state.reconcile(scope.session_id, scope.agent_id, revision, cleared, paths, scope.root)
    remaining = _remaining_reason(scope.session_id, scope.agent_id, scope.root)
    if not remaining:
        return _ScopeVerdict(StopOutcome("", ""))
    blocking = BlockingSet([], remaining.split("\n"))
    return _ScopeVerdict(guarded(call, blocking, lambda _report: (remaining, "")), _noted(blocking))


def _queued_summary(queued: blocker_state.QueuedScope | None, scan_paths: stop_scan.ScanPaths) -> str:
    if queued is None:
        return ""
    return stop_scan.queued_summary(queued.paths, scan_paths) or ("pending checks" if queued.has_pending else "")


def _stop_call(payload: dict, cfg: dict, hook: str, turn_id: str) -> StopCall:
    session_id = payloads.session_id(payload)
    scope = blocker_state.BlockerScope(session_id, payloads.agent_id(payload), cfg.get("state_root"))
    event = "SubagentStop" if scope.agent_id else "Stop"
    return StopCall(scope, {**cfg, "session_id": session_id}, hook, event, turn_id)


def _deferred_summary(
    call: StopCall, queued: blocker_state.QueuedScope | None, scan_paths: stop_scan.ScanPaths,
) -> str:
    if queued is not None:
        unscanned = stop_scan.queued_paths(queued.paths, scan_paths)
        _sink(call).record(unscanned, stop_scan.STOP_SCAN_CAP_REASON)
    return _queued_summary(queued, scan_paths)


@dataclass(frozen=True, slots=True)
class _StopRequest:
    payload: dict
    cfg: dict
    hook: str
    turn_id: str
    until: float
    scan_paths: stop_scan.ScanPaths
    clock: Callable[[], float]


def _stop_verdict(request: _StopRequest) -> _ScopeVerdict:
    call = _stop_call(request.payload, request.cfg, request.hook, request.turn_id)
    scope = call.scope
    if request.clock() >= request.until:
        queued = blocker_state.queued_scopes(scope.session_id, scope.root).get(scope.agent_id)
        summary = _deferred_summary(call, queued, request.scan_paths)
        return _ScopeVerdict(StopOutcome("", f"{QUEUED_HEADER}\n{summary}" if summary else ""))
    cwd = payloads.cwd(request.payload)
    with git_facts.remembered():
        stop_scan.remember_facts(blocker_state.tracked_paths(scope), request.scan_paths)
        verdict = _scope_verdict(cwd, call, request.until, request.scan_paths, request.clock)
    return verdict._replace(outcome=_with_dropped_notice(scope, verdict.outcome))


def stop_outcome(
    payload: dict,
    cfg: dict,
    *,
    hook: str = "stop",
    turn_id: str = "",
    until: float | None = None,
    scan_paths: stop_scan.ScanPaths | None = None,
    clock: Callable[[], float] | None = None,
) -> StopOutcome:
    clock = time.monotonic if clock is None else clock
    if not payloads.session_id(payload):
        return StopOutcome("", "")
    until = stop_scan.deadline(clock=clock) if until is None else until
    if scan_paths is None:
        scan_paths = stop_scan.ScanPaths.from_cwd(payloads.cwd(payload))
    return _stop_verdict(_StopRequest(payload, cfg, hook, turn_id, until, scan_paths, clock)).outcome


def _with_dropped_notice(scope: blocker_state.BlockerScope, outcome: StopOutcome) -> StopOutcome:
    dropped = blocker_state.take_dropped(scope)
    if not dropped:
        return outcome
    capped = (
        f"agent-discipline-watcher: {dropped} older edited files without a pending finding left the Stop rescan, "
        f"because one scope tracks at most {blocker_state.MAX_SCOPE_PATHS} files."
    )
    return StopOutcome(outcome.reason, "\n".join(part for part in (outcome.notice, capped) if part))


def _is_held_state_readable(state: dict | None) -> bool:
    if state is None:
        return False
    return held_verdicts.is_readable(state) and blocker_state.is_readable(state)


def unreadable_state_notice(payload: dict, cfg: dict, hook: str) -> str:
    session_id, root = payloads.session_id(payload), cfg.get("state_root")
    if _is_held_state_readable(session_state.read_unrepaired(session_id, root)):
        return ""
    path = session_state.state_file(session_id, root)
    sink = stop_scan.NotCheckedSink.for_hook(session_id, hook, cfg)
    sink.record([path], HELD_STATE_UNREADABLE_REASON)
    return HELD_STATE_RELEASE.format(path=path)


def unresolved_reason(payload: dict, cfg: dict) -> str:
    return stop_outcome(payload, cfg).reason


@dataclass(frozen=True, slots=True)
class _Rotation:
    payload: dict
    cfg: dict
    turn_id: str
    until: float
    scan_paths: stop_scan.ScanPaths
    clock: Callable[[], float]
    own: str | None


class _ScopeRun(NamedTuple):
    agent_id: str
    outcome: StopOutcome
    deferred: bool
    noted: tuple[str, ...] = ()


class TurnOutcome(NamedTuple):
    own: StopOutcome
    foreign: StopOutcome
    noted: tuple[str, ...] = ()


def _rotated(agent_ids: list[str], start: object) -> list[str]:
    if start not in agent_ids:
        return agent_ids
    at = agent_ids.index(start)
    return [*agent_ids[at:], *agent_ids[:at]]


def _next_start(order: list[str], index: int, started: bool) -> str:
    return order[(index + 1) % len(order)] if started and index == 0 else order[index]


def _scanned(rotation: _Rotation, agent_id: str) -> _ScopeRun:
    request = _StopRequest(
        {**rotation.payload, "agent_id": agent_id}, rotation.cfg, "stop", rotation.turn_id,
        rotation.until, rotation.scan_paths, rotation.clock,
    )
    verdict = _stop_verdict(request)
    return _ScopeRun(agent_id, verdict.outcome, False, verdict.noted)


def _deferred_run(
    rotation: _Rotation, agent_id: str, queued: blocker_state.QueuedScope | None,
) -> _ScopeRun | None:
    payload = {**rotation.payload, "agent_id": agent_id}
    call = _stop_call(payload, rotation.cfg, "stop", rotation.turn_id)
    summary = _deferred_summary(call, queued, rotation.scan_paths)
    return _ScopeRun(agent_id, StopOutcome("", summary), deferred=True) if summary else None


def _store_start(rotation: _Rotation, order: list[str], start: str | None) -> None:
    if start is not None and start != order[0]:
        session_state.update_state_strict(
            payloads.session_id(rotation.payload), lambda state: {**state, ROTATION_KEY: start}, rotation.cfg.get("state_root"),
        )


def _scope_runs(rotation: _Rotation, agent_ids: list[str], queued: dict[str, blocker_state.QueuedScope]) -> list[_ScopeRun]:
    stored = session_state.read_state_strict(payloads.session_id(rotation.payload), rotation.cfg.get("state_root"))
    order = _rotated(agent_ids, stored.get(ROTATION_KEY))
    runs: list[_ScopeRun] = []
    waiting: list[_ScopeRun] = []
    ran_out: str | None = None
    for index, agent_id in enumerate(order):
        started = rotation.clock() < rotation.until
        if started or agent_id == rotation.own:
            runs.append(_scanned(rotation, agent_id))
        elif deferred := _deferred_run(rotation, agent_id, queued.get(agent_id)):
            waiting.append(deferred)
        if ran_out is None and (not started or rotation.clock() >= rotation.until):
            ran_out = _next_start(order, index, started)
    _store_start(rotation, order, ran_out)
    return [*runs, *waiting]


def _foreign(runs: list[_ScopeRun]) -> StopOutcome:
    reasons = [f"{run.agent_id}: {run.outcome.reason}" for run in runs if run.outcome.reason]
    deferred = [f"{run.agent_id}: {run.outcome.notice}" for run in runs if run.deferred]
    notices = [run.outcome.notice for run in runs if run.outcome.notice and not run.deferred]
    queued = [QUEUED_HEADER, *deferred] if deferred else []
    return StopOutcome("\n".join(reasons), "\n".join([*notices, *queued]))


def foreign_outcome(
    payload: dict,
    cfg: dict,
    turn_id: str,
    *,
    until: float,
    scan_paths: stop_scan.ScanPaths | None = None,
    clock: Callable[[], float] | None = None,
) -> StopOutcome:
    scan_paths = stop_scan.ScanPaths.from_cwd(payloads.cwd(payload)) if scan_paths is None else scan_paths
    rotation = _Rotation(payload, cfg, turn_id, until, scan_paths, time.monotonic if clock is None else clock, None)
    queued = blocker_state.queued_scopes(payloads.session_id(payload), cfg.get("state_root"))
    return _foreign(_scope_runs(rotation, [agent_id for agent_id in queued if agent_id], queued))


def turn_outcome(
    payload: dict,
    cfg: dict,
    turn_id: str,
    *,
    until: float,
    scan_paths: stop_scan.ScanPaths | None = None,
    clock: Callable[[], float] | None = None,
) -> TurnOutcome:
    own = payloads.agent_id(payload)
    scan_paths = stop_scan.ScanPaths.from_cwd(payloads.cwd(payload)) if scan_paths is None else scan_paths
    rotation = _Rotation(payload, cfg, turn_id, until, scan_paths, time.monotonic if clock is None else clock, own)
    call = _stop_call(payload, cfg, "stop", turn_id)
    reporter = _released_reporter(call, scan_paths, until, rotation.clock)
    with git_facts.remembered():
        stop_scan.remember_facts(blocker_state.tracked_paths(call.scope), scan_paths)
        blocker_state.release_foreign_bytes(call.scope, reporter)
        queued = blocker_state.queued_scopes(payloads.session_id(payload), cfg.get("state_root"))
        other_agents = (agent_id for agent_id in queued if agent_id and agent_id != own)
        runs = _scope_runs(rotation, [own, *other_agents], queued)
    mine = next(run.outcome for run in runs if run.agent_id == own)
    others = [run for run in runs if run.agent_id != own]
    noted = tuple(f"{run.agent_id}: {entry}" for run in others for entry in run.noted)
    return TurnOutcome(mine, _foreign(others), noted)


def _is_new_note_set(session_id: str, root: StateRoot, noted: tuple[str, ...]) -> bool:
    digest = sha256(json.dumps(sorted(noted)).encode("utf-8")).hexdigest()
    if session_state.read_state_strict(session_id, root).get(SUBAGENT_NOTE_KEY) == digest:
        return False
    session_state.update_state_strict(
        session_id, lambda state: {**state, SUBAGENT_NOTE_KEY: digest}, root,
    )
    return True


def subagent_note(session_id: str, root: StateRoot, noted: tuple[str, ...]) -> str:
    if not _is_new_note_set(session_id, root, noted) or not noted:
        return ""
    return "\n".join([SUBAGENT_NOTE_HEADER, *noted])


def record_subagent_note(payload: dict, cfg: dict, turn_id: str, note: str) -> None:
    append_row({
        "ts": now_iso(), "session_id": payloads.session_id(payload), "hook": "stop",
        "event": "Stop", "family": "", "rule": SUBAGENT_NOTE_RULE, "path": "", "tool_use_id": "",
        "turn_id": turn_id, "outcome": "observe", "duration_ms": 0, "detail": note,
    }, cfg.get("ledger_root"))
