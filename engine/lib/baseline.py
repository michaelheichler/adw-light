from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

try:
    from . import git_facts, git_port, imported_baseline, not_checked, reporting
    from .imported_baseline import Check, Snapshot, text_digest
    from .provenance import OWNED_RULES, DiffBudgetError, Provenance, compare_any
    from .scanner import PROSE_FINDING_FAMILIES, scan_all
    from .regular_file import read_regular_text
except ImportError:
    import git_facts
    import git_port
    import imported_baseline
    import not_checked
    import reporting
    from imported_baseline import Check, Snapshot, text_digest
    from provenance import OWNED_RULES, DiffBudgetError, Provenance, compare_any
    from scanner import PROSE_FINDING_FAMILIES, scan_all
    from regular_file import read_regular_text


LENGTH_RULES = frozenset({"file_too_long", "unscannable_file"})
BASELINE_MODES = ("git", "report", "none")
DEFAULT_BASELINE_MODE = "report"
GIT_TIMEOUT_SECONDS = 2
BASELINE_SCAN_BYTES_PER_SECOND = 250_000
DIFF_BUDGET = "diff_budget"
Texts = Sequence[str | None]


def baseline_mode(cfg: dict) -> str:
    mode = cfg.get("baseline")
    return mode if mode in BASELINE_MODES else DEFAULT_BASELINE_MODE


class OutOfTime(Exception):
    pass


def remaining(until: float | None) -> float | None:
    if until is None:
        return None
    left = until - time.monotonic()
    if left <= 0:
        raise OutOfTime
    return left


def _repo_relative(path: Path, until: float | None) -> tuple[Path, str] | None:
    directory = path.parent
    if not directory.is_dir():
        return None
    top = git_port.view().toplevel(directory, until=until)
    if top is None:
        return None
    try:
        relative = path.resolve().relative_to(top.resolve())
    except (OSError, ValueError):
        return None
    return directory, relative.as_posix()


def committed_text(path: Path, until: float | None = None) -> str | None:
    located = _repo_relative(path, until)
    if located is None:
        return None
    directory, relative = located
    return git_port.view().head_text(directory, relative, until=until)


def partition(findings: list[dict], provenance: Provenance) -> tuple[list[dict], list[dict]]:
    owned = [row for row in findings if provenance.owns(row)]
    kept = {id(row) for row in owned}
    return owned, [row for row in findings if id(row) not in kept]


def _line_count(text: str) -> int:
    return len(text.splitlines()) or 1


def _inherited_length(path: Path, before: str, after: str | None) -> bool:
    if after is None:
        return False
    return _line_count(after) <= _line_count(before) or git_facts.current().is_generated(path)


def _length_relief(
    halves: tuple[list[dict], list[dict]], path: Path, before: str, after: str | None,
) -> tuple[list[dict], list[dict]]:
    owned, inherited = halves
    if not _inherited_length(path, before, after):
        return owned, inherited
    moved = [row for row in owned if row.get("rule") in LENGTH_RULES]
    return [row for row in owned if row.get("rule") not in LENGTH_RULES], inherited + moved


def _deadline_check(until: float | None) -> Check:
    return _open_check if until is None else lambda: remaining(until)


def _open_check() -> float | None:
    try:
        return remaining(None)
    except OutOfTime as error:
        raise DiffBudgetError from error


def fits_deadline(text: str, check: Check) -> None:
    left = check()
    if isinstance(left, float) and len(text) > left * BASELINE_SCAN_BYTES_PER_SECOND:
        raise OutOfTime


def _current(path: Path, text: str | None) -> str | None:
    if text is not None:
        return text
    try:
        return read_regular_text(path, errors="replace")
    except OSError:
        return None


@dataclass(frozen=True, slots=True)
class _ScanSession:
    check: Check
    cache: dict[str, list[dict]] = field(default_factory=dict)


def _cached_scan(
    path: str, before: str, cfg: dict, session: _ScanSession | None,
) -> list[dict]:
    if session is not None and before in session.cache:
        session.check()
        return session.cache[before]
    if session is not None:
        fits_deadline(before, session.check)
    rows = scan_all(path, before, cfg)
    if session is not None:
        session.cache[before] = rows
    return rows


def colon_ownership(
    path: str,
    rows: list[dict],
    befores: Sequence[str],
    cfg: dict,
    *,
    session: _ScanSession | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    ordinary = [row for row in rows if row["rule"] != "prose_colon"]
    colons = [row for row in rows if row["rule"] == "prose_colon"]
    if not colons:
        return ordinary, [], []
    minimum = min(row["occurrences"] for row in colons)
    counts = (
        row["occurrences"]
        for before in befores
        if before.count(":") >= minimum
        for row in _cached_scan(path, before, cfg, session)
        if row["rule"] == "prose_colon"
    )
    prior = max(counts, default=0)
    added = [row for row in colons if row["occurrences"] > prior]
    carried = [row for row in colons if row["occurrences"] <= prior]
    return ordinary, added, carried


def _span(row: dict) -> tuple[object, int, int]:
    first = int(row.get("line") or 1)
    return row.get("rule"), first, int(row.get("end_line") or first)


def _is_prose_run(row: dict) -> bool:
    _, first, last = _span(row)
    return last > first and row.get("family") in PROSE_FINDING_FAMILIES


def carried_prose_runs(
    path: str,
    owned: list[dict],
    befores: Sequence[str],
    cfg: dict,
    *,
    session: _ScanSession | None = None,
) -> tuple[list[dict], list[dict]]:
    if not any(_is_prose_run(row) for row in owned):
        return owned, []
    earlier = {
        _span(row)
        for before in befores
        for row in _cached_scan(path, before, cfg, session)
        if _is_prose_run(row)
    }
    carried = [row for row in owned if _is_prose_run(row) and _span(row) in earlier]
    kept = {id(row) for row in carried}
    return [row for row in owned if id(row) not in kept], carried


def split_pending_file(path: Path, rows: list[dict], cfg: dict, after: str, before: str | None = None) -> tuple[list[dict], list[dict]]:
    if not any(row["rule"] == "prose_colon" for row in rows):
        return split_committed(path, rows, cfg, after)
    old = _current(path, before) or ""
    ordinary, added, carried = colon_ownership(str(path), rows, [old], cfg)
    owned, inherited = split_committed(path, ordinary, cfg, after)
    return owned + added, inherited + (carried if baseline_mode(cfg) == "report" else [])


def _owned_split(path: Path, findings: list[dict], befores: list[str], text: str | None, check: Check, cfg: dict) -> tuple[list[dict], list[dict]]:
    current = _current(path, text)
    if current is None or all(row.get("rule") in OWNED_RULES for row in findings):
        return findings, []
    unique_befores = list(dict.fromkeys(befores))
    if current in unique_befores:
        check()
        owned = [row for row in findings if row.get("rule") in OWNED_RULES]
        inherited = [row for row in findings if row.get("rule") not in OWNED_RULES]
        return owned, inherited
    session = _ScanSession(check)
    ordinary, added, carried = colon_ownership(
        str(path), findings, unique_befores, cfg, session=session,
    )
    if ordinary:
        provenance = compare_any(str(path), unique_befores, current, check)
        owned, inherited = partition(ordinary, provenance)
    else:
        owned, inherited = [], []
    owned, runs = carried_prose_runs(str(path), owned, unique_befores, cfg, session=session)
    return owned + added, inherited + carried + runs


def _split_texts(path: Path, findings: list[dict], cfg: dict, befores: list[str], text: str | None, check: Check) -> tuple[list[dict], list[dict]]:
    relieving = next((before for before in befores if _inherited_length(path, before, text)), befores[0])
    owned, inherited = _length_relief(_owned_split(path, findings, befores, text, check, cfg), path, relieving, text)
    return owned, inherited if baseline_mode(cfg) == "report" else []


def _against(path: Path, findings: list[dict], cfg: dict, before: str, text: str | None, check: Check) -> tuple[list[dict], list[dict]]:
    return _split_texts(path, findings, cfg, [before], text, check)


def _split_snapshot(
    path: Path, findings: list[dict], cfg: dict, snapshot: Snapshot, text: str | None, check: Check,
) -> tuple[list[dict], list[dict]] | None:
    if text is not None and text_digest(text, check) == snapshot.digest:
        return [], findings if baseline_mode(cfg) == "report" else []
    before = snapshot.read(check)
    if before is None:
        return None
    return _against(path, findings, cfg, before, text, check)


def split_committed(
    path: Path, findings: list[dict], cfg: dict, text: str | None = None, *, until: float | None = None,
) -> tuple[list[dict], list[dict]]:
    if not findings or baseline_mode(cfg) == "none":
        return findings, []
    return split_with_snapshot(path, findings, cfg, imported_baseline.lookup(cfg, path), text, until=until)


def split_with_snapshot(
    path: Path, findings: list[dict], cfg: dict, snapshot: Snapshot | None, text: str | None = None, *,
    until: float | None = None,
) -> tuple[list[dict], list[dict]]:
    if not findings or baseline_mode(cfg) == "none":
        return findings, []
    check = _deadline_check(until)
    try:
        if snapshot is not None and (split := _split_snapshot(path, findings, cfg, snapshot, text, check)):
            return split
        before = committed_text(path, until)
        if before is None:
            return _outside_hunk(path, findings, cfg, text)
        return _against(path, findings, cfg, before, text, check)
    except DiffBudgetError:
        _note_diff_budget(path)
        return [], findings if baseline_mode(cfg) == "report" else []


def _hunk_lines(parts: list[str], current: str) -> set[int] | None:
    lines: set[int] = set()
    for part in filter(None, parts):
        start = current.find(part)
        if start < 0:
            return None
        first = current.count("\n", 0, start) + 1
        lines.update(range(first, first + part.count("\n") + 1))
    return lines


def _has_hunk_line(row: dict, lines: set[int]) -> bool:
    _, first, last = _span(row)
    return not lines.isdisjoint(range(first, last + 1))


def _outside_hunk(
    path: Path, findings: list[dict], cfg: dict, text: str | None,
) -> tuple[list[dict], list[dict]]:
    parts = imported_baseline.edited_hunk(cfg, path)
    current = None if parts is None else _current(path, text)
    lines = None if parts is None or current is None else _hunk_lines(parts, current)
    if lines is None:
        return findings, []
    owned = [row for row in findings if row.get("rule") in OWNED_RULES or _has_hunk_line(row, lines)]
    kept = {id(row) for row in owned}
    outside = [row for row in findings if id(row) not in kept]
    return owned, outside if baseline_mode(cfg) == "report" else []


def _note_diff_budget(path: Path) -> None:
    if reporting.ledger_session_id():
        not_checked.record_not_checked("baseline", str(path), DIFF_BUDGET)



def _inherited_fallback(path: Path, snapshot: Snapshot | None, until: float | None) -> bool:
    check = _deadline_check(until)
    if snapshot is not None and imported_baseline.file_digest(path, check) == snapshot.digest:
        return True
    return git_facts.current().is_generated(path)


def split_fallback(path: Path, rows: list[dict], cfg: dict, *, until: float | None = None) -> tuple[list[dict], list[dict]]:
    if not rows or baseline_mode(cfg) == "none":
        return rows, []
    return split_fallback_with_snapshot(path, rows, cfg, imported_baseline.lookup(cfg, path), until=until)


def split_fallback_with_snapshot(
    path: Path, rows: list[dict], cfg: dict, snapshot: Snapshot | None, *, until: float | None = None,
) -> tuple[list[dict], list[dict]]:
    if not rows or baseline_mode(cfg) == "none" or not _inherited_fallback(path, snapshot, until):
        return rows, []
    return [], rows if baseline_mode(cfg) == "report" else []


def split_against(
    texts: Texts,
    path: str,
    findings: list[dict],
    cfg: dict,
    text: str,
    *,
    until: float | None = None,
) -> tuple[list[dict], list[dict]]:
    present = [before for before in texts if before is not None]
    if not findings or not present or baseline_mode(cfg) == "none":
        if until is not None:
            remaining(until)
        return findings, []
    split_result = _split_texts(Path(path), findings, cfg, present, text, _deadline_check(until))
    if until is not None:
        remaining(until)
    return split_result


def strip_committed(
    path: Path, findings: list[dict], cfg: dict, text: str | None = None, *, until: float | None = None,
) -> list[dict]:
    return split_committed(path, findings, cfg, text, until=until)[0]


def strip_against(
    texts: Texts,
    path: str,
    findings: list[dict],
    cfg: dict,
    text: str,
    *,
    until: float | None = None,
) -> list[dict]:
    return split_against(texts, path, findings, cfg, text, until=until)[0]
