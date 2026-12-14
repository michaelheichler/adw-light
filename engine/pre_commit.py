from __future__ import annotations

import os
import re
import shlex
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from lib.catalog_actions import notice_template, notice_text
from lib.commit_command import GitCall, UnreadableCommit, bash_command, git_calls
from lib import payloads, shell_snapshot
from lib.commit_index_source import INDEX_WRITERS, commit_blobs, commit_reads_worktree, index_blobs, staged_additions
from lib.commit_inputs import InvalidCommitFolder, RelocatedCommit, is_dynamic
from lib.baseline import OutOfTime
from lib.commit_renames import staged_test_renames
from lib.commit_staged_scan import (
    StagedScanBudget,
    StagedScanResult,
    budget_message,
    first_staged_path,
    record_deadline_gap,
    scan_staged_blobs,
)
from lib.config import SURFACE_COMMIT, StorageRoots, effective_config, resolve_outcome
from lib.language_layer import TIME_BUDGET
from lib.git_port import view
from lib.hookio import (
    PARSE_FAILURE, advise, allow, claude_pretool_response, deny, fail_closed, read_payload, write_payload,
)
from lib.merge_state import incoming_commits, session_start_head
from lib.not_checked import not_checked_row
from lib.regular_file import read_regular_text
from lib.payloads import cwd
from lib.path_policy import anchored
from lib.reporting import (
    append_row, inherited_advice, record_findings, run_with_ledger, verdict_message,
)
from lib.scanner import scan_all
from lib.shell_text import decode_ansi_c_value

COMMIT_MESSAGE_PATH = "commit_message.md"
UNREAD_RULE = "commit_unread"
CONVENTIONAL_SUBJECT_RE = re.compile(
    r"\A(?P<prefix>[A-Za-z][A-Za-z0-9_-]*(?:\([^()\r\n]+\))?!?:[ \t]+)"
)
TRAILER_PREFIX_RE = re.compile(
    r"^(?P<prefix>(?:BREAKING CHANGE|[^\s:]+)[ \t]*:[ \t]*)"
)

COMMIT_REFUSED = notice_text("commit_refused")
STAGE_SEPARATELY = notice_text("commit_stage_separately")
EDITOR_MESSAGE = notice_text("commit_editor_message")
_MESSAGE_SOURCE_PREFIXES = ("--amend", "--fixup", "--squash", "--reuse-message", "-C")
UNREAD_INDEX = notice_template("commit_unread_index")

@dataclass(frozen=True, slots=True)
class _CommitRunContext:
    payload: dict
    config: dict | None
    roots: StorageRoots


def run(
    payload: dict,
    config: dict | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
    state_root: str | os.PathLike[str] | None = None,
) -> dict:
    context = _CommitRunContext(
        payload=payload,
        config=config,
        roots=StorageRoots(state=state_root, ledger=ledger_root),
    )
    return fail_closed("commit", lambda: _checked_run(context), cwd(payload))


def _checked_run(context: _CommitRunContext) -> dict:
    if context.payload is PARSE_FAILURE:
        raise ValueError("unreadable hook payload")
    return _run(context)


def _run(context: _CommitRunContext) -> dict:
    return run_with_ledger(
        hook="pre_commit",
        payload=context.payload,
        gate=lambda turn_id: _index_checked_gate(context, turn_id),
        ledger_root=context.roots.ledger,
        state_root=context.roots.state,
    )


def _index_checked_gate(context: _CommitRunContext, turn_id: str) -> dict:
    try:
        calls = git_calls(bash_command(context.payload), _payload_cwd(context.payload))
    except (InvalidCommitFolder, RelocatedCommit) as exc:
        return deny(f"{COMMIT_REFUSED}{exc}")
    except UnreadableCommit as exc:
        return _unread(context, str(exc))
    return _gate(context, turn_id, calls) if any(call.verb == "commit" for call in calls) else allow()


def _unread(context: _CommitRunContext, reason: str) -> dict:
    _record_unread(context, reason)
    return allow()


def _record_unread(context: _CommitRunContext, reason: str) -> None:
    command = bash_command(context.payload)
    cwd = _payload_cwd(context.payload)
    session_id = str(context.payload.get("session_id") or "")
    row = not_checked_row(session_id=session_id, hook="pre_commit", path=str(cwd), reason=reason)
    outcome = resolve_outcome({"rule": UNREAD_RULE}, effective_config(context.config, cwd))
    row.update(
        rule=UNREAD_RULE,
        outcome=outcome.value,
        detail=reason,
        snippet=command if isinstance(command, str) else shlex.join(command),
    )
    append_row(row, context.roots.ledger)


def _covered(payload: dict, repo: Path, *, named: bool = False) -> bool:
    if not payloads.session_id(payload) or not payloads.tool_use_id(payload):
        return False
    if named:
        return True
    location = shell_snapshot.project_location(_payload_cwd(payload).resolve())
    return location is not None and Path(repo).resolve().is_relative_to(location[0])


def _gate(context: _CommitRunContext, turn_id: str, commit_cwds: list[GitCall]) -> dict:
    started = time.monotonic()
    cwd = _payload_cwd(context.payload)
    outer_cfg = effective_config(context.config, cwd)
    collected = _commit_messages(context, commit_cwds)
    if collected.failure is not None:
        return _unread(context, str(collected.failure))
    try:
        repo_scans = _repo_findings_by_repo(
            commit_cwds, context.config, _session_start(context), collected.covered,
        )
    except UnreadableCommit as exc:
        return _unread(context, str(exc))
    if repo_scans.unread:
        _record_unread(context, repo_scans.unread)
    message_findings = [
        row for text in collected.texts.values() for row in _scan_message(text, outer_cfg)
    ]
    stamp = _record_stamp(context, turn_id, started)
    return _verdict(_CommitScan(repo_scans.rows, message_findings, outer_cfg, repo_scans.budget_failure), stamp)


class _MessageRead(NamedTuple):
    text: str | None
    failure: UnreadableCommit | None = None


class _CommitMessages(NamedTuple):
    texts: dict[int, str | None]
    covered: dict[int, bool]
    failure: UnreadableCommit | None = None


def _read_message(call: GitCall) -> _MessageRead:
    try:
        return _MessageRead(_call_message(call))
    except UnreadableCommit as exc:
        return _MessageRead(None, exc)


def _commit_messages(context: _CommitRunContext, calls: list[GitCall]) -> _CommitMessages:
    texts: dict[int, str | None] = {}
    covered: dict[int, bool] = {}
    for index, call in enumerate(calls):
        if call.verb != "commit":
            continue
        covered[index] = call.new_folder or _covered(
            context.payload, call.repo() or call.cwd, named=call.parent_repo is not None,
        )
        read = _read_message(call)
        if read.failure is not None and not covered[index]:
            return _CommitMessages(texts, covered, read.failure)
        texts[index] = read.text
        if read.failure is None and read.text is None and _is_editor_message_commit(call):
            _record_unread(context, EDITOR_MESSAGE)
    return _CommitMessages(texts, covered)


def _record_stamp(context: _CommitRunContext, turn_id: str, started: float) -> _RecordStamp:
    return _RecordStamp(
        session_id=str(context.payload.get("session_id") or ""),
        tool_use_id=str(context.payload.get("tool_use_id") or ""),
        turn_id=turn_id,
        duration_ms=int((time.monotonic() - started) * 1000),
        ledger_root=context.roots.ledger,
    )


def _verdict(scan: _CommitScan, stamp: _RecordStamp) -> dict:
    decisions = _record_all(scan, stamp)
    kind, message = verdict_message(decisions, scan.outer_config) if decisions else ("release", "")
    if kind == "block":
        return deny(message)
    if scan.budget_failure:
        return deny(f"{COMMIT_REFUSED}{scan.budget_failure}")
    notice = _inherited_notice(scan)
    if kind == "observe":
        return advise("\n".join(part for part in (message, notice) if part), "PreToolUse")
    return {"systemMessage": notice} if notice else allow()


def _inherited_notice(scan: _CommitScan) -> str:
    notices = (inherited_advice(row.inherited, row.cfg) for row in scan.repository_rows)
    return "\n".join(notice for notice in notices if notice)


class _RecordStamp(NamedTuple):
    session_id: str
    tool_use_id: str
    turn_id: str
    duration_ms: int
    ledger_root: str | os.PathLike[str] | None


@dataclass(frozen=True, slots=True)
class _RepoScan:
    cfg: dict
    owned: list[dict]
    inherited: list[dict]


class _RepoScans(NamedTuple):
    rows: list[_RepoScan]
    unread: str
    budget_failure: str = ""


class _CommitContent(NamedTuple):
    blobs: dict[str, bytes] | None
    unread: str = ""


@dataclass(frozen=True, slots=True)
class _CommitScan:
    repository_rows: list[_RepoScan]
    message_rows: list[dict]
    outer_config: dict
    budget_failure: str = ""


def _record_all(
    scan: _CommitScan, stamp: _RecordStamp
) -> list[tuple[dict, str]]:
    decisions: list[tuple[dict, str]] = []
    for row in scan.repository_rows:
        decisions.extend(record_findings(
            session_id=stamp.session_id, hook="pre_commit", event="PreCommit",
            findings=row.owned, turn_id=stamp.turn_id, tool_use_id=stamp.tool_use_id,
            duration_ms=stamp.duration_ms, root=stamp.ledger_root, config=row.cfg,
        ))
    decisions.extend(record_findings(
        session_id=stamp.session_id, hook="pre_commit", event="PreCommit",
        findings=scan.message_rows, turn_id=stamp.turn_id,
        tool_use_id=stamp.tool_use_id, duration_ms=stamp.duration_ms,
        root=stamp.ledger_root, config=scan.outer_config,
    ))
    return decisions


def _session_start(context: _CommitRunContext) -> str | None:
    session_id = str(context.payload.get("session_id") or "")
    return session_start_head(session_id, context.roots.state) if session_id else None


def _commit_content(
    repo: Path, call: GitCall, previous: list[GitCall], *, covered: bool,
) -> _CommitContent:
    unread = ""
    try:
        with _scan_index(call.index_file):
            if not call.index_only:
                added = staged_additions(repo, call, previous, STAGE_SEPARATELY)
                return _CommitContent(dict(commit_blobs(repo, call, STAGE_SEPARATELY, added)))
    except UnreadableCommit as exc:
        unread = "" if covered else str(exc)
    if not covered and (call.index_only or commit_reads_worktree(call.args)
                        or any(earlier.verb in INDEX_WRITERS for earlier in previous)):
        raise UnreadableCommit(STAGE_SEPARATELY)
    try:
        with _scan_index(call.index_file):
            return _CommitContent(dict(index_blobs(repo, call, STAGE_SEPARATELY)), unread)
    except UnreadableCommit as exc:
        if covered:
            return _CommitContent(None)
        raise UnreadableCommit(UNREAD_INDEX.format(repo=repo)) from exc


def _repo_findings_by_repo(
    calls: list[GitCall], config: dict | None, start_head: str | None, covered: dict,
) -> _RepoScans:
    rows = []
    seen = set()
    unread = ""
    budget_failure = ""
    budget = StagedScanBudget()
    for i, call in enumerate(calls):
        if call.verb != "commit" or call.new_folder or (repo := call.repo()) is None:
            continue
        cfg = effective_config(config, repo)
        blobs, unread_content = _commit_content(repo, call, calls[:i], covered=covered[i])
        unread = unread or unread_content
        if blobs is None:
            continue
        amended = "--amend" in call.args
        try:
            parents = (
                view().commit_parents(repo, "HEAD", until=budget.deadline)
                if amended
                else ["HEAD"]
            )
        except OutOfTime:
            target = first_staged_path(blobs) or str(repo)
            record_deadline_gap(target)
            budget_failure = budget_failure or budget_message(target, TIME_BUDGET)
            break
        if parents is None and not covered[i]:
            raise UnreadableCommit(UNREAD_INDEX.format(repo=repo))
        if parents is None:
            continue
        base = parents[:1]
        revision_cache: dict[tuple[str, str], str | None] = {}
        try:
            renames = staged_test_renames(
                repo, call, calls[:i], cfg, blobs, parents,
                until=budget.deadline, revision_cache=revision_cache,
            )
        except OutOfTime:
            target = first_staged_path(blobs) or str(repo)
            record_deadline_gap(target)
            budget_failure = budget_failure or budget_message(target, TIME_BUDGET)
            break
        key = (repo, tuple(base), frozenset(blobs.items()), frozenset(renames.items()))
        if key not in seen:
            scan = _repo_findings(
                repo, cfg, start_head, blobs, base, renames,
                budget=budget, revision_cache=revision_cache,
            )
            rows.append(_RepoScan(cfg, scan.findings, scan.inherited))
            budget_failure = budget_failure or scan.budget_failure
            seen.add(key)
            if budget.is_deadline_exceeded():
                break
    return _RepoScans(rows, unread, budget_failure)


@contextmanager
def _scan_index(path: Path | None):
    if path is None:
        yield
        return
    previous = os.environ.get("GIT_INDEX_FILE")
    os.environ["GIT_INDEX_FILE"] = os.fspath(path)
    try:
        yield
    finally:
        if previous is None:
            del os.environ["GIT_INDEX_FILE"]
        else:
            os.environ["GIT_INDEX_FILE"] = previous


def _repo_findings(
    repo: Path,
    cfg: dict,
    start_head: str | None,
    blobs: dict[str, bytes],
    base: list[str],
    renames: dict[str, str] | None = None,
    *,
    budget: StagedScanBudget | None = None,
    revision_cache: dict[tuple[str, str], str | None] | None = None,
) -> StagedScanResult:
    incoming = incoming_commits(repo, start_head)
    return scan_staged_blobs(
        repo, cfg, blobs, base, incoming,
        renames=renames, budget=budget, revision_cache=revision_cache,
    )


def _scan_message(text: str | None, cfg: dict) -> list[dict]:
    if not text:
        return []
    return [
        {**finding, "path": COMMIT_MESSAGE_PATH, "surface": SURFACE_COMMIT}
        for finding in scan_all(
            COMMIT_MESSAGE_PATH, text, cfg, document=False, hidden_ranges=_commit_metadata_ranges(text)
        )
    ]


def _commit_metadata_ranges(text: str) -> tuple[tuple[int, int], ...]:
    subject = CONVENTIONAL_SUBJECT_RE.match(text)
    ranges = [subject.span("prefix")] if subject else []
    ranges.extend(_trailer_metadata_ranges(text))
    return tuple(ranges)


def _trailer_metadata_ranges(text: str) -> tuple[tuple[int, int], ...]:
    lines = text.splitlines(keepends=True)
    end = len(lines) - 1
    while end >= 0 and not lines[end].strip():
        end -= 1
    start = end
    while start > 0 and lines[start - 1].strip():
        start -= 1
    if start <= 0:
        return ()
    offset = sum(len(line) for line in lines[:start])
    ranges = []
    saw_trailer = False
    for line in lines[start:end + 1]:
        match = TRAILER_PREFIX_RE.match(line)
        if match:
            ranges.append((offset + match.start("prefix"), offset + match.end("prefix")))
            saw_trailer = True
        elif not saw_trailer or not line.startswith((" ", "\t")):
            return ()
        offset += len(line)
    return tuple(ranges)


def _call_message(call: GitCall) -> str | None:
    values = _message_values(call.args, call.cwd, call.stdin, literal_only=call.new_folder)
    if values:
        return "\n\n".join(values)
    if not call.new_folder and "--amend" in call.args:
        return view().commit_message(call.parent_repo or call.cwd, "HEAD")
    return None


def _file_message(value: str, cwd: Path | None, stdin: str | None) -> str:
    name = decode_ansi_c_value(value)
    if name == "-" and stdin is not None:
        return stdin
    if not name or name == "-":
        raise UnreadableCommit(notice_text("commit_message_stdin"))
    base = cwd or Path.cwd()
    path = anchored(name, base)
    literal = base / name
    if literal != path and literal.exists():
        raise UnreadableCommit(notice_text("commit_message_ambiguous_home"))
    if not base.is_dir():
        path = path.parent.resolve() / path.name
    try:
        return read_regular_text(path)
    except (OSError, UnicodeDecodeError) as exc:
        raise UnreadableCommit(notice_text("commit_message_file_unread", path=path)) from exc


def _message_file_at(tokens: list[str], cursor: int) -> tuple[str | None, int]:
    token = tokens[cursor]
    if token.startswith("--file="):
        return token.partition("=")[2], cursor + 1
    short = token[1:] if token.startswith("-") and not token.startswith("--") else ""
    flags, marker, inline = short.partition("F")
    bundled = bool(marker) and all(char in _BOOLEAN_BUNDLE_CHARS for char in flags)
    if bundled and inline:
        return inline, cursor + 1
    if token == "--file" or bundled:
        if cursor + 1 >= len(tokens):
            raise UnreadableCommit(notice_text("commit_message_file_missing"))
        return tokens[cursor + 1], cursor + 2
    return None, cursor + 1


def _message_value_at(tokens: list[str], cursor: int, cwd: Path | None = None, stdin: str | None = None, *,
                      literal_only: bool = False) -> tuple[str | None, int]:
    token = tokens[cursor]
    file_name, next_cursor = _message_file_at(tokens, cursor)
    if file_name is not None:
        if literal_only:
            return None, next_cursor
        if is_dynamic(file_name):
            raise UnreadableCommit(notice_text("commit_message_file_unresolved"))
        return _file_message(file_name, cwd, stdin), next_cursor
    if token in {"-m", "--message"} or _is_message_bundle(token):
        next_cursor = cursor + 2
        if cursor + 1 >= len(tokens):
            return None, next_cursor
        return decode_ansi_c_value(tokens[cursor + 1]), next_cursor
    name, separator, inline = token.partition("=")
    if separator and name == "--message":
        return decode_ansi_c_value(inline), cursor + 1
    flags, marker, value = token[1:].partition("m")
    if token.startswith("-") and marker and value and all(flag in _BOOLEAN_BUNDLE_CHARS for flag in flags):
        return decode_ansi_c_value(value), cursor + 1
    return None, cursor + 1


def _message_values(tokens: list[str], cwd: Path | None = None, stdin: str | None = None, *,
                    literal_only: bool = False) -> list[str]:
    values: list[str] = []
    cursor = 0
    while cursor < len(tokens):
        if tokens[cursor] == "--":
            break
        if tokens[cursor] in {"--author", "--date", "--cleanup"}:
            cursor += 2
            continue
        previous = cursor
        value, cursor = _message_value_at(tokens, cursor, cwd, stdin, literal_only=literal_only)
        checked = None if value is None else _checked_message(value, tokens, previous, literal_only=literal_only)
        if checked is not None:
            values.append(checked)
    return values


def _checked_message(value: str, tokens: list[str], start: int, *, literal_only: bool) -> str | None:
    if not is_dynamic(value) or _message_file_at(tokens, start)[0]:
        return value
    if literal_only:
        return None
    raise UnreadableCommit(notice_text("commit_message_unresolved"))


_BOOLEAN_BUNDLE_CHARS = frozenset("ainqvoes")


def _is_message_bundle(token: str) -> bool:
    if not token.startswith("-") or token.startswith("--") or len(token) <= 2:
        return False
    if token[-1] != "m":
        return False
    return all(char in _BOOLEAN_BUNDLE_CHARS for char in token[1:-1])


def _is_editor_message_commit(call: GitCall) -> bool:
    return not call.new_folder and not any(
        arg.startswith(_MESSAGE_SOURCE_PREFIXES) for arg in call.args
    )


def _payload_cwd(payload: dict) -> Path:
    return Path(payload.get("cwd") or os.getcwd())


if __name__ == "__main__":
    write_payload(claude_pretool_response(run(read_payload())))
