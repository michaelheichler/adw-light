from __future__ import annotations

import fcntl
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from . import catalog_de, families, heartbeat_marks, session_state
    from .catalog_actions import notice_text
    from .config import MAX_LISTED_ROWS, REPORT_ONLY_RULES
    from .findings import Finding, Outcome
    from .finding_output import (
        Explainer, Lead, clip as _clip, deduplicated as _deduplicated, lead_text,
        all_german, block_tail, german_row_action, listed_lines, localized, session_explainer,
        safe_component as _safe_component, safe_text as _safe_text,
    )
except ImportError:
    import catalog_de
    import families
    import heartbeat_marks
    import session_state
    from catalog_actions import notice_text
    from config import MAX_LISTED_ROWS, REPORT_ONLY_RULES
    from findings import Finding, Outcome
    from finding_output import (
        Explainer, Lead, clip as _clip, deduplicated as _deduplicated, lead_text,
        all_german, block_tail, german_row_action, listed_lines, localized, session_explainer,
        safe_component as _safe_component, safe_text as _safe_text,
    )

LEDGER_FILENAME = "ledger.jsonl"
LEDGER_LOCK_FILENAME = ".ledger.lock"
ADJUDICATION_FILENAME = "adjudications.jsonl"
REPORT_DIRNAME = "reports"
MAX_REPORT_FILES = 300
MAX_COMPACT_BYTES = 4096
MAX_COMPACT_FIELD_BYTES = 768
MAX_CURRENT_LEDGER_BYTES = 256 * 1024
MAX_CURRENT_LEDGER_ROWS = 512

OUTCOMES = Outcome
_LEDGER_PAYLOAD = ContextVar("ledger_payload", default=None)

_SECRET_VALUE = r'''(?:"(?:\\.|[^"\\])*"|'[^']*'|(?:\\.|[^\s'";&|<>])+)'''
_AUTH_NAME = r"(?:proxy-)?authorization"
_HEADER_NAME = r"(?:cookie|[\w-]*-(?:key|token|secret))"
_JSON_NAME = r"(?:[\w-]*[-_]key|(?:[\w-]*[-_])?(?:apikey|token|secret|password|passwd)|cookie)"
_FLAG_NAME = r"(?:(?:[a-z0-9]+[-_])*(?:api[-_]?key|apikey|token|secret|password|passwd)|oauth2-bearer)"
_ASSIGNED_NAME = r"(?:(?:\w*_)?(?:key|token|secret|apikey)|\w*(?:password|passwd))"
_ANY_SCHEME = r"(?:[\w.+-]+[ \t]+)?"
_KNOWN_SCHEME = r"(?:(?:bearer|basic|token|digest|negotiate)[ \t]+)?"
_HEADER_FLAG = r"(?<!\S)(?:-H|--header)(?:=|[ \t]*)"


def _within(quote):
    return rf"(?:\\.|(?!(?P={quote}))[^\\\n])+"


_SECRET_FORMS = {
    "header_quoted": (rf"{_HEADER_FLAG}(?P<hq>[\"'])[ \t]*{_HEADER_NAME}[ \t]*:[ \t]*", _within("hq")),
    "auth_quoted": (rf"(?P<aq>[\"'])[ \t]*{_AUTH_NAME}[ \t]*:[ \t]*{_ANY_SCHEME}", _within("aq")),
    "json_auth": (rf"(?P<jaq>[\"'])(?:auth|{_AUTH_NAME})(?P=jaq)[ \t]*:[ \t]*(?P<jav>[\"']){_ANY_SCHEME}", _within("jav")),
    "json_key": (rf"(?P<jkq>[\"']){_JSON_NAME}(?P=jkq)[ \t]*:[ \t]*(?P<jkv>[\"'])", _within("jkv")),
    "auth_bare": (rf"(?:(?m:^)[ \t]*{_AUTH_NAME}[ \t]*:[ \t]*|(?<![^\s=]){_AUTH_NAME}:)[\"']?{_KNOWN_SCHEME}", _SECRET_VALUE),
    "header_bare": (rf"(?<![^\s=]){_HEADER_NAME}:", _SECRET_VALUE),
    "scheme_value": (r"\A[ \t]*(?:bearer|basic)[ \t]+", r"[^\s\"'\\]+\Z"),
    "flag": (rf"(?<![\w-])--?{_FLAG_NAME}(?:=|[ \t]+(?!-))", _SECRET_VALUE),
    "assignment": (rf"(?<![\w-]){_ASSIGNED_NAME}=", _SECRET_VALUE),
}
_SECRET_TARGET = re.compile(
    "|".join(rf"(?P<{name}>{prefix}){value}" for name, (prefix, value) in _SECRET_FORMS.items()), re.IGNORECASE,
)
_SHORT_GAP = r"(?:[ \t]+(?!-)|(?=[^\s-]))"
_LONG_GAP = r"(?:=|[ \t]+(?!-))"
_CLIENT_FLAGS = {
    "wget": rf"--(?:http-|proxy-|ftp-)?user{_LONG_GAP}",
    "httpie": rf"-a{_SHORT_GAP}|--auth{_LONG_GAP}",
    "mysql": r"-p(?=[^\s-])",
    "sshpass": rf"-p{_SHORT_GAP}",
}
_CLIENT_TARGETS = {client: re.compile(rf"((?<!\S)(?:{flags})){_SECRET_VALUE}") for client, flags in _CLIENT_FLAGS.items()}
_CLIENT_SEGMENT = re.compile(
    r"(?<![\w.-])(?:(?P<wget>wget)|(?P<httpie>https?)|(?P<mysql>(?:mysql|mariadb)\w*)|(?P<sshpass>sshpass))"
    r'''(?![\w.:-])(?:"(?:\\.|[^"\\])*"|'[^']*'|[^;&|\n])*'''
)
_URL_USERINFO = re.compile(r'''(\b[a-z][\w+.-]*://)[^\s/@?#"']+@''', re.IGNORECASE)


_CLIENT_WORD = re.compile(r'''(?:\\\n|\\.|"(?:\\.|[^"\\])*"|'[^']*'|[^\s;&|()`'"\\])+|[;&|()`\n]''')
_CLIENT_BREAKS = frozenset({";", "&", "|", "(", ")", "`", "\n"})
_QUOTED_PART = re.compile(r"\\." r'|"((?:\\.|[^"\\])*)"' r"|'([^']*)'", re.DOTALL)
_CLIENT_NAMES = frozenset({"curl", "docker", "redis-cli"})
_CURL_PLAIN_LETTERS = "aBfgGhiIjJklLMnNOpqRsSvVZ0-9#:"
_CURL_VALUE_LETTERS = "AcCdDeFHKmoPQrtTwxXyYz"
_CURL_VALUE = re.compile(rf"-[{_CURL_PLAIN_LETTERS}]*[{_CURL_VALUE_LETTERS}]$")
_CLIENT_SECRET = {
    "curl": re.compile(rf"-[{_CURL_PLAIN_LETTERS}]*[buUE]|--(?:cookie|(?:proxy-)?user)(?:=|$)"),
    "docker login": re.compile(r"-p"),
    "redis-cli": re.compile(r"-a|--pass(?:=|$)"),
}
_DOCKER_VALUE_OPTIONS = {"--config", "--context", "-c", "--host", "-H", "--log-level", "-l",
                         "--tlscacert", "--tlscert", "--tlskey"}


def _client_state(client, word):
    if client is None:
        name = word.strip("\\\"'").rsplit("/", 1)[-1]
        return name if name in _CLIENT_NAMES else None
    if client == "docker option":
        return "docker"
    if word in _DOCKER_VALUE_OPTIONS:
        return "docker option"
    if word.startswith("-"):
        return "docker"
    return "docker login" if word == "login" else None


def _flag_secret(flag, word):
    if flag is None:
        return None, None
    if flag.end() < len(word):
        return flag.end(), None
    return None, (None if word.endswith("=") else "mask")


def _client_step(client, pending, word):
    if pending:
        return (0 if pending == "mask" else None), None, client
    if client not in _CLIENT_SECRET:
        return None, None, _client_state(client, word)
    mask_from, pending = _flag_secret(_CLIENT_SECRET[client].match(word), word)
    if client == "curl" and _CURL_VALUE.match(word):
        pending = "skip"
    return mask_from, pending, client


def _client_words(target):
    client, pending = None, None
    for token in _CLIENT_WORD.finditer(target):
        word = token.group()
        if word in _CLIENT_BREAKS:
            client, pending = None, None
            continue
        if word == "\\\n":
            continue
        mask_from, pending, client = _client_step(client, pending, word)
        yield token, mask_from


def _mask_quoted_parts(word):
    counts = []

    def masked(part: re.Match[str]) -> str:
        inner = part.group(1) if part.group(1) is not None else part.group(2)
        if inner is None:
            return part.group()
        text, count = _mask_client_arguments(inner)
        counts.append(count)
        return part.group()[0] + text + part.group()[0]

    return _QUOTED_PART.sub(masked, word), sum(counts)


def _mask_client_arguments(target):
    parts, end, count = [], 0, 0
    for token, mask_from in _client_words(target):
        word = token.group()
        if mask_from is None:
            masked, found = _mask_quoted_parts(word)
        else:
            masked, found = word[:mask_from] + "***", int(word[mask_from:] != "***")
        if found:
            parts.extend((target[end:token.start()], masked))
            end, count = token.end(), count + found
    return "".join(parts) + target[end:], count


def _kept_prefix(match):
    return next(match.group(name) for name in _SECRET_FORMS if match.group(name) is not None) + "***"


def _mask_clients(target):
    counts = []

    def masked_segment(segment: re.Match[str]) -> str:
        masked, count = _CLIENT_TARGETS[segment.lastgroup].subn(r"\g<1>***", segment.group())
        counts.append(count)
        return masked

    return _CLIENT_SEGMENT.sub(masked_segment, target), sum(counts)


def mask_target(target: str) -> tuple[str, int]:
    target, arguments = _mask_client_arguments(target)
    target, userinfo = _URL_USERINFO.subn(r"\g<1>***@", target)
    target, credentials = _SECRET_TARGET.subn(_kept_prefix, target)
    masked, client_credentials = _mask_clients(target)
    return masked, arguments + userinfo + credentials + client_credentials


def ledger_session_id() -> str:
    payload = _LEDGER_PAYLOAD.get()
    session_id = payload.get("session_id") if isinstance(payload, dict) else None
    return session_id if isinstance(session_id, str) else ""


def _refused_target(decision):
    payload = _LEDGER_PAYLOAD.get()
    if not payload or decision.outcome != "block" or decision.event not in {"PreToolUse", "PreCommit"}:
        return {}
    data = payload.get("tool_input")
    data = data if isinstance(data, dict) else {}
    target = data.get("command") or data.get("file_path") or decision.path or ""
    target = target if isinstance(target, str) else ""
    masked, replacements = mask_target(target)
    fields: dict[str, str | bool] = {key: value[:300] for key in ("tool_name", "cwd") if isinstance(value := payload.get(key), str)}
    fields.update(target=masked[:300], target_truncated=len(masked) > 300)
    if replacements:
        fields["target_redacted"] = True
    return fields


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    session_id: str
    hook: str
    event: str
    family: str
    rule: str
    path: str
    tool_use_id: str
    outcome: Outcome | str
    duration_ms: int
    turn_id: str


@dataclass(frozen=True, slots=True)
class HeartbeatRecord:
    session_id: str
    hook: str
    turn_id: str
    duration_ms: int


@dataclass(frozen=True, slots=True)
class LedgerInvocation:
    hook: str
    payload: dict
    ledger_root: str | os.PathLike[str] | None
    state_root: str | os.PathLike[str] | None


@dataclass(frozen=True, slots=True)
class LedgerScope:
    hook: str
    turn_id: str


_LEDGER_SCOPE: ContextVar[LedgerScope | None] = ContextVar("ledger_scope", default=None)


@dataclass(frozen=True, slots=True)
class Adjudication:
    family: str
    ref_ts: str
    label: bool


def _reports_dir() -> Path:
    return session_state.plugin_data_home() / REPORT_DIRNAME


def _prune_reports(directory: Path, keep: int, state_root: Path) -> None:
    try:
        entries = sorted(directory.glob("*.json"), key=lambda entry: entry.stat().st_mtime)
        if len(entries) <= keep:
            return
        protected = session_state.referenced_blocker_reports(state_root)
    except (OSError, ValueError, AttributeError):
        return
    for stale in entries[: max(len(entries) - keep, 0)]:
        if str(stale) in protected:
            continue
        try:
            stale.unlink()
        except OSError:
            pass


def write_full_report(findings: list[dict], config: dict | None = None) -> str:
    fields = config or {}
    session_id = _safe_component(fields.get("session_id"), "session")
    turn_id = _safe_component(fields.get("turn_id"), "turn")
    directory = _reports_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{session_id}-{turn_id}-{uuid.uuid4().hex}.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.fchmod(descriptor, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(findings, handle, ensure_ascii=True, indent=2)
    _prune_reports(directory, MAX_REPORT_FILES, Path(fields.get("state_root") or directory.parent / "state"))
    return str(path)


BLOCK_LEAD = notice_text("block_lead")
OBSERVE_LEAD = notice_text("observe_lead")


BLOCK_LEADS = Lead(BLOCK_LEAD, catalog_de.BLOCK_LEAD)
REPORT_ONLY_STATUS = "report only"


def compact_block(
    findings: list[dict],
    config: dict | None = None,
    lead: str | Lead = BLOCK_LEADS,
    explainer: Explainer | None = None,
    report_path: str | None = None,
) -> tuple[str, str]:
    max_rows = min(int((config or {}).get("max_rows", MAX_LISTED_ROWS)), MAX_LISTED_ROWS)
    row_action = german_row_action(lead)
    unique = [localized(finding, row_action) for finding in _deduplicated(findings, config)]
    report = report_path or write_full_report(unique, config)
    shown = _clip(report, MAX_COMPACT_FIELD_BYTES)
    german = all_german(unique)
    head = _clip(lead_text(lead, german), MAX_COMPACT_FIELD_BYTES)
    frame = (head, block_tail(len(unique), shown, german))
    lines, sent = listed_lines(unique[:max(max_rows, 1)], explainer or session_explainer(config), MAX_COMPACT_FIELD_BYTES, frame)
    return "\n".join([head, *lines, block_tail(len(unique) - sent, shown, german)]), report


def reported_beside(decisions: list[tuple[dict, str]]) -> list[dict]:
    return [
        {**finding, "status": REPORT_ONLY_STATUS} for finding, outcome in decisions
        if outcome == Outcome.WOULD_BLOCK and finding.get("rule") in REPORT_ONLY_RULES
    ]


def verdict_message(
    decisions: list[tuple[dict, str]], config: dict | None = None
) -> tuple[str, str]:
    blocking = [finding for finding, outcome in decisions if outcome == Outcome.BLOCK]
    if blocking:
        return "block", compact_block(blocking + reported_beside(decisions), config)[0]
    observed = [finding for finding, outcome in decisions if outcome == Outcome.WOULD_BLOCK]
    if not observed:
        return "release", ""
    return "observe", compact_block(observed, config, lead=Lead(OBSERVE_LEAD, catalog_de.OBSERVE_LEAD))[0]


def inherited_advice(findings: list[dict], config: dict | None = None) -> str:
    live = [finding for finding in findings if _resolve_outcome(finding, config) != Outcome.RELEASE]
    if not live:
        return ""
    lead = Lead(
        notice_text("baseline_lead", count=len(live)),
        catalog_de.INHERITED_LEAD.format(count=len(live)),
        catalog_de.PRESERVE_ACTION,
    )
    inherited = [{**finding, "action": notice_text("inherited_action")} for finding in live]
    return compact_block(inherited, config, lead=lead)[0]


def _default_ledger_root() -> Path:
    return session_state.plugin_data_home() / "ledger"


def _ledger_dir(root: str | os.PathLike[str] | None) -> Path:
    return Path(root) if root is not None else _default_ledger_root()


@contextmanager
def ledger_lock(root: str | os.PathLike[str] | None) -> Iterator[None]:
    directory = _ledger_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(directory / LEDGER_LOCK_FILENAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def ledger_path(root: str | os.PathLike[str] | None = None) -> Path:
    return _ledger_dir(root) / LEDGER_FILENAME


def now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _ledger_row(**fields) -> dict:
    return {"ts": now_iso(), **fields}


def append_row(row: dict, root: str | os.PathLike[str] | None = None) -> None:
    try:
        line = json.dumps(row, ensure_ascii=True)
        with (
            ledger_lock(root),
            (_ledger_dir(root) / LEDGER_FILENAME).open("a", encoding="utf-8") as handle,
        ):
            handle.write(line + "\n")
    except Exception as exc:
        sys.stderr.write(f"agent-discipline-watcher: ledger append failed: {exc}\n")


def _read_turn_id(
    session_id: str, state_root: str | os.PathLike[str] | None = None
) -> str:
    if not session_id:
        return ""
    try:
        value = session_state.read_state(session_id, state_root).get("turn_id")
    except Exception:
        return ""
    return value if isinstance(value, str) else ""


def _decision_from_fields(fields: dict[str, object]) -> tuple[DecisionRecord, object]:
    values = dict(fields)
    root = values.pop("root", None)
    turn_id = values.pop("turn_id", "")
    required = {
        "session_id", "hook", "event", "family", "rule", "path",
        "tool_use_id", "outcome", "duration_ms",
    }
    if set(values) != required:
        raise TypeError(f"record_decision fields must be {sorted(required)!r}")
    return DecisionRecord(turn_id=turn_id, **values), root


def record_decision(*values: object, **fields: object) -> None:
    if len(values) == 1 and isinstance(values[0], DecisionRecord):
        decision = values[0]
        root = fields.pop("root", None)
        if fields:
            raise TypeError("DecisionRecord only accepts a root keyword")
    elif not values:
        decision, root = _decision_from_fields(fields)
    else:
        raise TypeError("record_decision requires a DecisionRecord or named legacy fields")
    if decision.outcome not in tuple(Outcome):
        raise ValueError(f"unknown outcome: {decision.outcome!r}")
    append_row(
        _ledger_row(
            session_id=decision.session_id, hook=decision.hook,
            event=decision.event, family=decision.family, rule=decision.rule,
            path=decision.path, tool_use_id=decision.tool_use_id,
            turn_id=decision.turn_id, outcome=decision.outcome,
            duration_ms=decision.duration_ms, **_refused_target(decision),
        ),
        root,
    )


def _heartbeat_from_fields(fields: dict[str, object]) -> tuple[HeartbeatRecord, object]:
    values = dict(fields)
    root = values.pop("root", None)
    duration_ms = values.pop("duration_ms", 0)
    required = {"session_id", "hook", "turn_id"}
    if set(values) != required:
        raise TypeError(f"record_heartbeat fields must be {sorted(required)!r}")
    return HeartbeatRecord(duration_ms=duration_ms, **values), root


def record_heartbeat(*values: object, **fields: object) -> None:
    if len(values) == 1 and isinstance(values[0], HeartbeatRecord):
        heartbeat = values[0]
        root = fields.pop("root", None)
        if fields:
            raise TypeError("HeartbeatRecord only accepts a root keyword")
    elif not values:
        heartbeat, root = _heartbeat_from_fields(fields)
    else:
        raise TypeError("record_heartbeat requires a HeartbeatRecord or named legacy fields")
    append_row(
        _ledger_row(
            session_id=heartbeat.session_id, hook=heartbeat.hook,
            event="observed", family="", rule="", path="", tool_use_id="",
            turn_id=heartbeat.turn_id, outcome="", duration_ms=heartbeat.duration_ms,
        ),
        root,
    )


def _resolve_outcome(finding: dict, config: dict | None) -> str:
    try:
        from .config import resolve_outcome
    except ImportError:
        from config import resolve_outcome
    return resolve_outcome(finding, config)


def record_findings(
    *,
    session_id: str,
    hook: str,
    event: str,
    findings: list[dict],
    turn_id: str,
    tool_use_id: str = "",
    duration_ms: int = 0,
    root: str | os.PathLike[str] | None = None,
    config: dict | None = None,
) -> list[tuple[dict, str]]:
    candidates = _deduplicated(findings, {"session_id": session_id, "turn_id": turn_id})
    evaluated = [
        (Finding.from_dict(finding), finding, _resolve_outcome(finding, config))
        for finding in candidates
    ]
    if session_id:
        for value, _finding, outcome in evaluated:
            record_decision(
                session_id=session_id, hook=hook, event=event, family=value.family, rule=value.rule,
                path=value.path or "", tool_use_id=tool_use_id, outcome=outcome,
                duration_ms=duration_ms, turn_id=turn_id, root=root,
            )
    return [(finding, outcome) for _value, finding, outcome in evaluated]


def _ledger_call(
    values: tuple[object, ...],
    fields: dict[str, object],
) -> tuple[LedgerInvocation, Callable[[str], dict]]:
    if len(values) == 2 and isinstance(values[0], LedgerInvocation) and callable(values[1]):
        if fields:
            raise TypeError("LedgerInvocation cannot be combined with named fields")
        return values[0], values[1]
    if values:
        raise TypeError("run_with_ledger requires named legacy fields or an invocation and gate")
    legacy = dict(fields)
    gate = legacy.pop("gate", None)
    invocation = LedgerInvocation(
        hook=legacy.pop("hook"),
        payload=legacy.pop("payload"),
        ledger_root=legacy.pop("ledger_root", None),
        state_root=legacy.pop("state_root", None),
    )
    if legacy or not callable(gate):
        raise TypeError("run_with_ledger legacy fields are invalid")
    return invocation, gate


def run_with_ledger(*values: object, **fields: object) -> dict:
    invocation, gate = _ledger_call(values, fields)
    session_id = str(invocation.payload.get("session_id") or "")
    host_turn_id = invocation.payload.get("turn_id")
    turn_id = (
        host_turn_id if isinstance(host_turn_id, str) and host_turn_id
        else _read_turn_id(session_id, invocation.state_root)
    ) if session_id else ""
    if session_id:
        session_state.acquire_session_lease(session_id, invocation.state_root)
    started = time.monotonic()
    token = _LEDGER_PAYLOAD.set(invocation.payload)
    scope_token = _LEDGER_SCOPE.set(LedgerScope(invocation.hook, turn_id))
    try:
        return gate(turn_id)
    finally:
        _LEDGER_SCOPE.reset(scope_token)
        _LEDGER_PAYLOAD.reset(token)
        duration_ms = int((time.monotonic() - started) * 1000)
        if session_id and heartbeat_marks.worth_a_row(session_id, invocation.hook, turn_id, invocation.state_root, duration_ms):
            record_heartbeat(
                HeartbeatRecord(session_id, invocation.hook, turn_id, duration_ms),
                root=invocation.ledger_root,
            )


def _json_row(line: str) -> dict | None:
    if not line.strip():
        return None
    try:
        row = json.loads(line)
    except json.JSONDecodeError:
        return None
    return row if isinstance(row, dict) else None


def read_jsonl(filename: str, root: str | os.PathLike[str] | None = None) -> list[dict]:
    path = _ledger_dir(root) / filename
    if not path.exists():
        return []
    rows = (_json_row(line) for line in path.read_text(encoding="utf-8").splitlines())
    return [row for row in rows if row is not None]


_read_jsonl = read_jsonl


def _ledger_tail_lines(root: str | os.PathLike[str] | None, max_bytes: int) -> list[str]:
    path = _ledger_dir(root) / LEDGER_FILENAME
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            window = max(1, int(max_bytes))
            handle.seek(max(0, size - window))
            data = handle.read(window)
    except OSError:
        return []
    if size > len(data):
        newline = data.find(b"\n")
        data = data[newline + 1:] if newline >= 0 else b""
    return data.decode("utf-8", errors="ignore").splitlines()


def read_session_turn(
    session_id: str,
    turn_id: str,
    root: str | os.PathLike[str] | None = None,
    *,
    max_bytes: int = MAX_CURRENT_LEDGER_BYTES,
    max_rows: int = MAX_CURRENT_LEDGER_ROWS,
) -> list[dict]:
    if not (isinstance(session_id, str) and session_id and isinstance(turn_id, str) and turn_id):
        return []
    rows: list[dict] = []
    for line in reversed(_ledger_tail_lines(root, max_bytes)):
        row = _json_row(line)
        if row is None or row.get("session_id") != session_id:
            continue
        if row.get("turn_id") != turn_id or len(rows) >= max(1, int(max_rows)):
            break
        rows.append(row)
    rows.reverse()
    return rows


read_current_session_turn = read_session_turn
read_current_turn = read_session_turn


def observe_report(
    family: str, root: str | os.PathLike[str] | None = None
) -> list[dict]:
    wanted = families.covered(family)
    return [
        row
        for row in read_jsonl(LEDGER_FILENAME, root)
        if row.get("outcome") == "would_block" and row.get("family") in wanted
    ]


def adjudicate(adjudication: Adjudication | str, *values: object) -> dict:
    if isinstance(adjudication, str):
        if len(values) not in {2, 3} or not isinstance(values[0], str):
            raise TypeError("adjudicate requires family, reference timestamp, label, and optional root")
        adjudication = Adjudication(adjudication, values[0], bool(values[1]))
        root = values[2] if len(values) == 3 else None
    else:
        if len(values) > 1:
            raise TypeError("Adjudication accepts at most one root")
        root = values[0] if values else None
    row = {
        "family": adjudication.family,
        "ref_ts": adjudication.ref_ts,
        "label": adjudication.label,
        "adjudicated_at": now_iso(),
    }
    try:
        directory = _ledger_dir(root)
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / ADJUDICATION_FILENAME).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=True) + "\n")
    except Exception as exc:
        sys.stderr.write(f"agent-discipline-watcher: adjudication write failed: {exc}\n")
    return row


def false_signal_rate(
    family: str, root: str | os.PathLike[str] | None = None
) -> float | None:
    turn_ids = {
        row["turn_id"]
        for row in read_jsonl(LEDGER_FILENAME, root)
        if isinstance(row.get("turn_id"), str) and row.get("turn_id")
    }
    if len(turn_ids) < 20:
        return None
    false_count = sum(
        1
        for row in read_jsonl(ADJUDICATION_FILENAME, root)
        if row.get("family") in families.covered(family) and row.get("label") is False
    )
    return false_count * 20 / len(turn_ids)
