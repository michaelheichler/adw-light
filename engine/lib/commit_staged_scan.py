from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

try:
    from . import (
        git_port,
        grammar_spans,
        language_index,
        language_layer,
        not_checked,
        reporting,
        tests_policy,
    )
    from .baseline import DIFF_BUDGET, OutOfTime, baseline_mode, split_against
    from .fixture_prose import index_scan_config
    from .language_policy import Kind
    from .provenance import DiffBudgetError
    from .scan_input import is_binary_content
    from .scanner import file_length_findings, scan_all, scannable_text
    from .test_rules import principle_citation
except ImportError:
    import git_port
    import grammar_spans
    import language_index
    import language_layer
    import not_checked
    import reporting
    import tests_policy
    from baseline import DIFF_BUDGET, OutOfTime, baseline_mode, split_against
    from fixture_prose import index_scan_config
    from language_policy import Kind
    from provenance import DiffBudgetError
    from scan_input import is_binary_content
    from scanner import file_length_findings, scan_all, scannable_text
    from test_rules import principle_citation

FILE_SYNTAX_CHARS = language_layer.PRECISE_CHARS
COMMIT_SCAN_SECONDS = 8.0
COMMIT_SYNTAX_SECONDS = 7.0


@dataclass(slots=True)
class StagedScanBudget:
    file_char_cap: int = FILE_SYNTAX_CHARS
    deadline: float = field(default_factory=lambda: time.monotonic() + COMMIT_SCAN_SECONDS)
    remaining_syntax_seconds: float = COMMIT_SYNTAX_SECONDS

    def is_deadline_exceeded(self) -> bool:
        return time.monotonic() >= self.deadline

    def has_time_remaining(self) -> bool:
        return not self.is_deadline_exceeded() and self.remaining_syntax_seconds > 0.0

    def syntax_deadline(self) -> float:
        return min(self.deadline, time.monotonic() + max(0.0, self.remaining_syntax_seconds))

    def spend_syntax_seconds(self, elapsed_seconds: float) -> None:
        self.remaining_syntax_seconds = max(0.0, self.remaining_syntax_seconds - elapsed_seconds)


class StagedScanResult(NamedTuple):
    findings: list[dict]
    inherited: list[dict]
    budget_failure: str = ""


class _StepOutcome(NamedTuple):
    findings: list[dict]
    inherited: list[dict]
    failure: str = ""
    halted: bool = False


@dataclass(frozen=True, slots=True)
class _ScanRun:
    repo: Path
    cfg: dict
    base: Sequence[str]
    incoming: Sequence[str]
    renames: Mapping[str, str] | None
    budget: StagedScanBudget
    cache: dict[tuple[str, str], str | None]


def first_staged_path(blobs: Mapping[str, bytes]) -> str:
    prioritized = _prioritized_blobs(blobs)
    return prioritized[0][0] if prioritized else ""


def record_budget_gap(path: str, reason: str) -> None:
    if reporting.ledger_session_id():
        not_checked.record_not_checked("pre_commit", path, reason)


def record_deadline_gap(path: str) -> None:
    record_budget_gap(path, language_layer.TIME_BUDGET)


def budget_message(path: str, reason: str) -> str:
    return (
        f"Staged scan budget ({reason}) prevented full checking of {path}. "
        "Split the commit into smaller staged batches."
    )


def scan_staged_blobs(
    repo: Path,
    cfg: dict,
    blobs: Mapping[str, bytes],
    base: Sequence[str],
    incoming: Sequence[str],
    *,
    renames: Mapping[str, str] | None = None,
    budget: StagedScanBudget | None = None,
    revision_cache: dict[tuple[str, str], str | None] | None = None,
) -> StagedScanResult:
    run = _ScanRun(
        repo=repo,
        cfg=cfg,
        base=base,
        incoming=incoming,
        renames=renames,
        budget=budget if budget is not None else StagedScanBudget(),
        cache={} if revision_cache is None else revision_cache,
    )
    language_layer.parse.cache_clear()
    findings: list[dict] = []
    inherited: list[dict] = []
    budget_failure = ""
    has_revisions = bool(base or incoming) and baseline_mode(cfg) != "none"
    for path, raw in _prioritized_blobs(blobs):
        if is_binary_content(path, raw):
            continue
        text = raw.decode("utf-8", errors="replace")
        if _needs_deadline_block(path, text, cfg, run.budget):
            record_deadline_gap(path)
            budget_failure = budget_failure or budget_message(path, language_layer.TIME_BUDGET)
            break
        scan_step = _scan_staged_text(run, path, text)
        if scan_step.failure:
            budget_failure = budget_failure or scan_step.failure
            if scan_step.halted or run.budget.is_deadline_exceeded():
                break
            continue
        if not scan_step.findings:
            continue
        if not has_revisions:
            findings.extend({**finding, "path": path} for finding in scan_step.findings)
            continue
        step = _baseline_staged_findings(run, path, scan_step.findings, text)
        if step.failure:
            budget_failure = budget_failure or step.failure
            if step.halted or run.budget.is_deadline_exceeded():
                break
            continue
        findings.extend({**finding, "path": path} for finding in step.findings)
        if incoming:
            inherited.extend({**finding, "path": path} for finding in step.inherited)
    return StagedScanResult(findings, inherited, budget_failure)


def _baseline_staged_findings(
    run: _ScanRun, path: str, scanned: list[dict], text: str,
) -> _StepOutcome:
    base_path = run.renames.get(path, path) if run.renames else path
    try:
        previous = _previous_texts(run, path, base_path)
    except OutOfTime:
        record_deadline_gap(path)
        return _StepOutcome([], [], budget_message(path, language_layer.TIME_BUDGET), halted=True)
    return _split_staged_findings(run, previous, path, scanned, text)


def _prioritized_blobs(blobs: Mapping[str, bytes]) -> list[tuple[str, bytes]]:
    test_blobs: list[tuple[str, bytes]] = []
    other_blobs: list[tuple[str, bytes]] = []
    for path, raw in blobs.items():
        if _is_test_staged_path(path):
            test_blobs.append((path, raw))
        else:
            other_blobs.append((path, raw))
    return test_blobs + other_blobs


def _is_test_staged_path(path: str) -> bool:
    return tests_policy.is_test_path(path) or principle_citation.named_test_path(path)


def _uses_syntax_budget(path: str, text: str) -> bool:
    resolution = language_index.resolve(path, text.partition("\n")[0])
    if resolution.language in grammar_spans.SCRIPT_HOSTS:
        return True
    if resolution.kind is not Kind.CODE:
        return False
    return language_layer.grammar_name(resolution.language) is not None


def _needs_deadline_block(
    path: str, text: str, cfg: dict, budget: StagedScanBudget,
) -> bool:
    if budget.is_deadline_exceeded():
        return True
    if budget.has_time_remaining() or scannable_text(text, cfg) is None:
        return False
    return _uses_syntax_budget(path, text)


def _cached_revision_text(run: _ScanRun, revision: str, target_path: str) -> str | None:
    key = (revision, target_path)
    if key not in run.cache:
        run.cache[key] = git_port.view().head_text(
            run.repo, target_path, revision, until=run.budget.deadline,
        )
    return run.cache[key]


def _previous_texts(run: _ScanRun, path: str, base_path: str) -> list[str | None]:
    base_texts = [_cached_revision_text(run, rev, base_path) for rev in run.base]
    incoming_texts = [_cached_revision_text(run, rev, path) for rev in run.incoming]
    return base_texts + incoming_texts


def _deadline_outcome(path: str) -> _StepOutcome:
    record_deadline_gap(path)
    return _StepOutcome([], [], budget_message(path, language_layer.TIME_BUDGET), halted=True)


def _scan_staged_text(run: _ScanRun, path: str, text: str) -> _StepOutcome:
    if scannable_text(text, run.cfg) is None:
        length_rows = file_length_findings(path, text)
        if run.budget.is_deadline_exceeded():
            return _deadline_outcome(path)
        return _StepOutcome(length_rows, [])
    scan_cfg = index_scan_config(run.cfg, path, run.repo)
    started = time.monotonic()
    with (
        language_layer.own_budget(run.budget.file_char_cap, run.budget.syntax_deadline()),
        language_layer.run_out_watch() as run_outs,
    ):
        scanned = scan_all(path, text, scan_cfg)
    if _uses_syntax_budget(path, text):
        run.budget.spend_syntax_seconds(time.monotonic() - started)
    if run_outs:
        language_layer.parse.cache_clear()
        reason = sorted(run_outs)[0]
        halted = reason == language_layer.TIME_BUDGET
        return _StepOutcome([], [], budget_message(path, reason), halted=halted)
    if run.budget.is_deadline_exceeded():
        return _deadline_outcome(path)
    return _StepOutcome(scanned, [])


def _split_staged_findings(
    run: _ScanRun,
    previous: Sequence[str | None],
    path: str,
    scanned: list[dict],
    text: str,
) -> _StepOutcome:
    present = [before for before in previous if before is not None]
    if not scanned or not present or baseline_mode(run.cfg) == "none":
        if run.budget.is_deadline_exceeded():
            return _deadline_outcome(path)
        return _StepOutcome(scanned, [])
    started = time.monotonic()
    with (
        language_layer.own_budget(run.budget.file_char_cap, run.budget.syntax_deadline()),
        language_layer.run_out_watch() as run_outs,
    ):
        outcome = _run_split_against(run, previous, path, scanned, text)
    if _uses_syntax_budget(path, text):
        run.budget.spend_syntax_seconds(time.monotonic() - started)
    if outcome.failure:
        return outcome
    if run_outs:
        language_layer.parse.cache_clear()
        reason = sorted(run_outs)[0]
        halted = reason == language_layer.TIME_BUDGET
        return _StepOutcome([], [], budget_message(path, reason), halted=halted)
    return _deadline_outcome(path) if run.budget.is_deadline_exceeded() else outcome


def _run_split_against(
    run: _ScanRun,
    previous: Sequence[str | None],
    path: str,
    scanned: list[dict],
    text: str,
) -> _StepOutcome:
    try:
        owned, carried = split_against(
            previous, path, scanned, run.cfg, text, until=run.budget.deadline,
        )
    except OutOfTime:
        language_layer.parse.cache_clear()
        return _deadline_outcome(path)
    except DiffBudgetError:
        language_layer.parse.cache_clear()
        record_budget_gap(path, DIFF_BUDGET)
        return _StepOutcome([], [], budget_message(path, DIFF_BUDGET), halted=True)
    return _StepOutcome(owned, carried)
