from __future__ import annotations

import math
import signal
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from . import (
    git_facts, imported_baseline, not_checked, own_writes, path_policy, reporting, scan_input,
    session_state, temp_authorship,
)
from .baseline import (
    OutOfTime, baseline_mode, fits_deadline, remaining, split_fallback_with_snapshot, split_with_snapshot,
)
from .catalog_actions import notice_text
from .config import resolve_outcome
from .findings import Outcome, VerdictKind
from .imported_baseline import Snapshot
from .scanner import PROSE_FINDING_FAMILIES, read_scannable, scan_all
from .temp_scope import cwd_forms, outside_project_temp, temp_roots
from .tests_policy import project_root

STOP_SCAN_CAP = 6.0
FULL_TURN = STOP_SCAN_CAP / 2
MAX_NAMED_SKIPPED = 3
STOP_SCAN_CAP_REASON = "stop_scan_cap"
STOP_HOOK = "stop"
LEDGER_DIRNAME = "ledger"
INHERITED_FIELD = "inherited"
REPORT_KEY = "stop_prose_reports"
IGNORE_UNKNOWN_RULE = "ignore_fact_unknown"
IGNORE_UNKNOWN_DETAIL = (
    "Git could not report the ignore status of this file, so Stop leaves its prose unchecked."
)
Split = Callable[[dict], tuple[list[dict], list[dict]]]


class Evidence(StrEnum):
    NONE = "none"
    PROGRAM = "program"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Writer:
    session_id: str
    agent_id: str
    state_root: str | Path | None

    @classmethod
    def for_agent(cls, cfg: dict, agent_id: str) -> Writer:
        return cls(str(cfg.get("session_id") or ""), agent_id, cfg.get("state_root"))

    def redirected_hash(self, path: Path) -> str | None:
        if not self.session_id:
            return None
        return own_writes.redirected_hash(
            self.session_id, self.agent_id, path, self.state_root,
        )


def scanned_digest(path: Path, text: str) -> str | None:
    try:
        with path.open("rb") as handle:
            raw = handle.read(len(text.encode("utf-8")) + 1)
    except OSError:
        return None
    is_scanned = raw.decode("utf-8", errors="replace") == text
    return sha256(raw).hexdigest() if is_scanned else None


def _ignore_unknown(facts: git_facts.GitFacts, path: Path) -> bool:
    key = git_facts.fact_key(path)
    return any(
        git_facts.IGNORE_QUERY in queries and key.is_relative_to(git_facts.fact_key(root))
        for root, queries in facts.failed.items()
    )


def program_output(path: Path, text: str, digest: str | None, writer: Writer) -> Evidence:
    redirected = digest is not None and writer.redirected_hash(path) == digest
    if not (redirected or scan_input.mostly_tool_output(text)):
        return Evidence.NONE
    facts = git_facts.current()
    if facts.is_ignored(path):
        return Evidence.PROGRAM
    return Evidence.UNKNOWN if _ignore_unknown(facts, path) else Evidence.NONE


class PathScan(NamedTuple):
    path: Path
    blocking: list[dict]
    reported: tuple[dict, ...] = ()
    evidence: Evidence = Evidence.NONE
    digest: str = ""


def split_prose(
    rows: list[dict], cfg: dict, evidence: Evidence,
) -> tuple[list[dict], list[dict]]:
    blocking: list[dict] = []
    reported: list[dict] = []
    for row in rows:
        outcome = resolve_outcome(row, cfg)
        if evidence is not Evidence.NONE and row.get("family") in PROSE_FINDING_FAMILIES:
            outcome = resolve_outcome({**row, "severity": VerdictKind.OBSERVE.value}, cfg)
            if outcome == Outcome.WOULD_BLOCK:
                reported.append(row)
        if outcome == Outcome.BLOCK:
            blocking.append(row)
    return blocking, reported


@dataclass(slots=True)
class Rescan:
    findings: list[dict] = field(default_factory=list)
    existing: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    clean: list[str] = field(default_factory=list)
    cut: str = ""
    cut_left: float = 0.0
    stamps: dict[str, str] = field(default_factory=dict)
    paused: set[str] = field(default_factory=set)
    reports: list[PathScan] = field(default_factory=list)


def deadline(started_at: float | None = None, *, clock: Callable[[], float] = time.monotonic) -> float:
    return (clock() if started_at is None else started_at) + STOP_SCAN_CAP


def _tagged(split: Split, cfg: dict) -> list[dict]:
    if baseline_mode(cfg) != "none":
        return split(cfg)[0]
    owned, inherited = split({**cfg, "baseline": "report"})
    return [*owned, *({**row, INHERITED_FIELD: True} for row in inherited)]


def _located(rows: list[dict], path: Path, digest: str) -> list[dict]:
    return [{**row, "content_hash": digest, "path": str(path)} for row in rows]


@dataclass(frozen=True, slots=True)
class PathRequest:
    path: Path
    cfg: dict
    snapshot: Snapshot | None
    until: float
    agent_wrote: bool
    writer: Writer


def _fallback_scan(request: PathRequest) -> PathScan:
    path, cfg, snapshot, until = request.path, request.cfg, request.snapshot, request.until
    stamp = path.stat()
    unread = scan_input.fallback_findings(path)
    found = scan_input.reportable_rows(unread, path, agent_wrote=request.agent_wrote)
    remaining(until)
    rows = _tagged(
        lambda mode: split_fallback_with_snapshot(path, found, mode, snapshot, until=until), cfg,
    )
    blocking = [row for row in rows if resolve_outcome(row, cfg) == Outcome.BLOCK]
    header_marked = scan_input.has_generated_head(path)
    blocking = scan_input.without_header_lengths(blocking, header_marked=header_marked)
    return PathScan(path, _located(blocking, path, f"{stamp.st_size}:{stamp.st_mtime_ns}"))


def _text_scan(request: PathRequest, text: str) -> PathScan:
    path, cfg, snapshot, until = request.path, request.cfg, request.snapshot, request.until
    fits_deadline(text, lambda: remaining(until))
    found = scan_all(str(path), text, cfg)
    remaining(until)
    rows = _tagged(
        lambda mode: split_with_snapshot(path, found, mode, snapshot, text, until=until), cfg,
    )
    digest = sha256(text.encode("utf-8")).hexdigest()
    scanned = scanned_digest(path, text)
    evidence = program_output(path, text, scanned, request.writer)
    blocking, reported = split_prose(rows, cfg, evidence)
    header_marked = scan_input.has_generated_marker(text)
    blocking = scan_input.without_header_lengths(blocking, header_marked=header_marked)
    located = _located(blocking, path, digest)
    return PathScan(path, located, tuple(reported), evidence, scanned or digest)


def _path_rows(request: PathRequest) -> PathScan:
    text = read_scannable(request.path, request.cfg)
    remaining(request.until)
    if text is None:
        return _fallback_scan(request)
    return _text_scan(request, text)


def _owned_rows(
    path: Path, cfg: dict, until: float, *, agent_wrote: bool, writer: Writer,
) -> PathScan:
    with scan_alarm(until):
        snapshot = imported_baseline.lookup(cfg, path)
        return _path_rows(PathRequest(path, cfg, snapshot, until, agent_wrote, writer))


def released_reports(
    paths: dict[str, Path], cfg: dict, until: float,
    clock: Callable[[], float] = time.monotonic, *, agent_id: str = "",
) -> dict[str, PathScan]:
    writer = Writer.for_agent(cfg, agent_id)
    facts = git_facts.query(list(paths.values()), git_facts.LENGTH_ATTRIBUTES)
    found: dict[str, PathScan] = {}
    with git_facts.gathered(facts):
        for raw_path, path in paths.items():
            until_path = time.monotonic() + until - clock()
            try:
                scanned = _owned_rows(path, cfg, until_path, agent_wrote=False, writer=writer)
            except OutOfTime:
                break
            if scanned.evidence is Evidence.PROGRAM and scanned.reported:
                found[raw_path] = scanned
    return found


def _authored(cfg: dict) -> frozenset[str]:
    session_id = cfg.get("session_id")
    if not session_id:
        return frozenset()
    return temp_authorship.authored_temp(session_id, cfg.get("state_root"))


def _expire(_signum: int, _frame: object) -> None:
    raise OutOfTime


def _alarm_free() -> bool:
    if not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        return False
    return signal.getitimer(signal.ITIMER_REAL)[0] == 0


@contextmanager
def scan_alarm(until: float) -> Iterator[None]:
    left = remaining(until)
    if math.isinf(left) or not _alarm_free():
        yield
        return
    previous = signal.signal(signal.SIGALRM, _expire)
    try:
        signal.setitimer(signal.ITIMER_REAL, left)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _ledger_root(cfg: dict) -> str | Path | None:
    ledger_root, state_root = cfg.get("ledger_root"), cfg.get("state_root")
    if ledger_root is None and state_root is not None:
        ledger_root = Path(state_root).parent / LEDGER_DIRNAME
    return ledger_root


@dataclass(frozen=True, slots=True)
class NotCheckedSink:
    session_id: str
    hook: str
    ledger_root: str | Path | None

    @classmethod
    def for_hook(cls, session_id: str, hook: str, cfg: dict) -> NotCheckedSink:
        return cls(session_id, hook, _ledger_root(cfg))

    def record(self, paths: Iterable[object], reason: str) -> None:
        for path in paths:
            row = not_checked.not_checked_row(
                session_id=self.session_id, hook=self.hook, path=str(path), reason=reason,
            )
            reporting.append_row(row, self.ledger_root)


def _stop_row(session_id: str, path: Path, **fields: object) -> dict:
    return {
        "ts": reporting.now_iso(), "session_id": session_id, "hook": STOP_HOOK, "event": "Stop",
        "path": str(path), "tool_use_id": "", "turn_id": "", "duration_ms": 0, **fields,
    }


def _report_row(session_id: str, scan: PathScan, row: dict) -> dict:
    return _stop_row(
        session_id, scan.path, family=row.get("family", ""), rule=row.get("rule", ""),
        line=row.get("line"), outcome=Outcome.WOULD_BLOCK.value, detail=row.get("detail", ""),
    )


def _reported_digests(stored: object) -> list[str]:
    if isinstance(stored, str):
        return [stored]
    listed = stored if isinstance(stored, list) else []
    return [digest for digest in listed if isinstance(digest, str)]


def _is_new_report(session_id: str, state_root: str | Path | None, scan: PathScan) -> bool:
    key = own_writes.path_key(scan.path)
    claimed: list[bool] = []

    def claim(state: dict) -> dict:
        stored = state.get(REPORT_KEY)
        reports = dict(stored) if isinstance(stored, dict) else {}
        digests = _reported_digests(reports.get(key))
        if scan.digest in digests:
            return state
        claimed.append(True)
        return {**state, REPORT_KEY: {**reports, key: [*digests, scan.digest]}}

    session_state.update_state_strict(session_id, claim, state_root)
    return bool(claimed)


def record_reports(cfg: dict, scans: Iterable[PathScan]) -> None:
    session_id, ledger_root = str(cfg.get("session_id") or ""), _ledger_root(cfg)
    for scan in scans:
        if not session_id or not scan.reported:
            continue
        if scan.evidence is Evidence.UNKNOWN:
            row = _stop_row(
                session_id, scan.path, family="", rule=IGNORE_UNKNOWN_RULE,
                outcome=not_checked.NOT_CHECKED, detail=IGNORE_UNKNOWN_DETAIL,
            )
            reporting.append_row(row, ledger_root)
        elif scan.evidence is Evidence.PROGRAM and _is_new_report(
            session_id, cfg.get("state_root"), scan,
        ):
            for row in scan.reported:
                reporting.append_row(_report_row(session_id, scan, row), ledger_root)


@dataclass(frozen=True, slots=True)
class ScanPaths:
    directory: Path
    project: str
    roots: tuple[Path, ...]
    project_forms: tuple[Path, ...] | None = None

    @classmethod
    def from_cwd(cls, cwd: str) -> ScanPaths:
        directory = Path(cwd or ".").absolute()
        project = project_root(str(directory))
        forms = cwd_forms(project) if project and Path(project).is_absolute() else None
        return cls(directory, project, temp_roots(), forms)

    def candidate(self, raw_path: object) -> Path | None:
        if not isinstance(raw_path, str) or not raw_path:
            return None
        path = path_policy.anchored(raw_path, self.directory)
        if outside_project_temp(path, self.project, roots=self.roots, project=self.project_forms) or not path.is_file():
            return None
        return path


def _scan_candidates(paths: list[str], scan_paths: ScanPaths, excluded: list[str]) -> Iterator[tuple[str, Path]]:
    for raw_path in paths:
        if (path := scan_paths.candidate(raw_path)) is not None:
            yield raw_path, path
        else:
            excluded.append(raw_path)


def rescan(paths: list[str], scan_paths: ScanPaths, cfg: dict, until: float,
           clock: Callable[[], float] = time.monotonic, pause: frozenset[str] = frozenset(),
           *, agent_id: str = "") -> Rescan:
    result = Rescan()
    listed = list(_scan_candidates(paths, scan_paths, result.clean))
    scan_run = _RescanRun(
        cfg, scan_paths.directory, _authored(cfg), Writer.for_agent(cfg, agent_id),
        until, clock, pause,
    )
    facts = git_facts.query([path for _, path in listed], git_facts.LENGTH_ATTRIBUTES)
    sink = NotCheckedSink.for_hook(str(cfg.get("session_id") or ""), STOP_HOOK, cfg)
    for root, reason in facts.unchecked():
        sink.record([root], reason)
    with git_facts.gathered(facts):
        _scan_listed(scan_run, iter(listed), result)
    return result


@dataclass(frozen=True, slots=True)
class _RescanRun:
    cfg: dict
    directory: Path
    authored: frozenset[str]
    writer: Writer
    until: float
    clock: Callable[[], float]
    pause: frozenset[str]


def _scan_listed(
    scan_run: _RescanRun, candidates: Iterator[tuple[str, Path]], result: Rescan,
) -> None:
    for raw_path, path in candidates:
        if raw_path in scan_run.pause:
            result.skipped.append(str(path))
            result.paused.add(raw_path)
            continue
        left = scan_run.until - scan_run.clock()
        try:
            scanned = _timed_scan(scan_run, path, left)
        except OutOfTime:
            result.cut_left = left
            result.skipped.extend([str(path), *(str(unchecked) for _, unchecked in candidates)])
            result.cut = raw_path
            break
        result.existing.append(str(path))
        result.findings.extend(scanned.blocking)
        result.reports.append(scanned)
        if not scanned.blocking:
            result.clean.append(raw_path)


def _timed_scan(scan_run: _RescanRun, path: Path, left: float) -> PathScan:
    if left <= 0:
        raise OutOfTime
    wrote = str(path_policy.anchored_identity(path, scan_run.directory)) in scan_run.authored
    until_path = time.monotonic() + left
    return _owned_rows(path, scan_run.cfg, until_path, agent_wrote=wrote, writer=scan_run.writer)


def skipped_reason(skipped: list[str]) -> str:
    names = sorted(Path(path).name for path in skipped)[:MAX_NAMED_SKIPPED]
    return _skip_notice(len(skipped), names)


def queued_paths(paths: list[object], scan_paths: ScanPaths) -> list[Path]:
    return [path for raw in paths if (path := scan_paths.candidate(raw)) is not None]


def remember_facts(paths: Iterable[str], scan_paths: ScanPaths) -> None:
    git_facts.query(queued_paths([*paths], scan_paths), git_facts.LENGTH_ATTRIBUTES)


def queued_summary(paths: list[object], scan_paths: ScanPaths) -> str:
    candidates = queued_paths(paths, scan_paths)
    count = len(candidates)
    names = [path.name for path in candidates[:MAX_NAMED_SKIPPED]]
    if not count:
        return ""
    noun = "file" if count == 1 else "files"
    preview = " (" + ", ".join(sorted(names)) + ")"
    return f"{count} {noun}{preview}"


def _skip_notice(count: int, names: list[str]) -> str:
    noun = "file" if count == 1 else "files"
    named = ": " + ", ".join(names) if names else ""
    more = f" and {count - len(names)} more" if names and count > len(names) else ""
    tracked = "It stays" if count == 1 else "They stay"
    return notice_text(
        "stop_skipped", count=count, noun=noun, named=named, more=more, tracked=tracked,
    )
