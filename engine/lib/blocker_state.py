from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Callable, NamedTuple

from . import (
    catalog_de,
    finding_output,
    imported_baseline,
    not_checked,
    own_writes,
    path_policy,
    payloads,
    reporting,
    scan_cache,
    session_state,
)

KEY = "unresolved_blockers"
REPORT_LABELS = (
    re.escape(finding_output.FULL_REPORT),
    rf"\d+ (?:{'|'.join(map(re.escape, finding_output.MORE_FINDINGS))})",
    re.escape(catalog_de.FULL_REPORT),
    rf"\d+ (?:{'|'.join(map(re.escape, catalog_de.MORE_FINDINGS))})",
)
REPORT_LINE_RE = re.compile(rf"\n(?:{'|'.join(REPORT_LABELS)}): (?P<report>.*?)(?=\n|$)")
SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
RECORD_ERROR_KEY = "<record-error>"
BATCH_KEY = "<batch>"
BATCH_ERROR_KEY = "<batch-error>"
STALL_KEY = "stall"
DROPPED_KEY = "dropped_paths"
TOUCHED_KEY = "touched_at"
MAX_SCOPE_PATHS = 500
RESCAN_RELEASED_KEYS = frozenset({RECORD_ERROR_KEY})
RETIRED_KEYS = frozenset({"<after-run>"})
CHANGED_SINCE_WRITE = "changed_since_write"
CHANGED_SINCE_WRITE_DETAIL = (
    "The file changed after this agent wrote it, so Stop leaves it to the commit check."
)


@dataclass(frozen=True, slots=True)
class BlockerScope:
    session_id: str
    agent_id: str
    root: str | Path | None


def _scope_from_legacy(
    session_id: str,
    values: tuple[object, ...],
    tail_count: int,
) -> tuple[BlockerScope, tuple[object, ...]]:
    if len(values) not in {tail_count + 1, tail_count + 2}:
        raise TypeError("blocker state call has an invalid argument count")
    agent_id = values[0]
    if not isinstance(agent_id, str):
        raise TypeError("blocker state agent_id must be a string")
    has_root = len(values) == tail_count + 2
    root = values[-1] if has_root else None
    if root is not None and not isinstance(root, (str, Path)):
        raise TypeError("blocker state root must be a path or None")
    tail = values[1:-1] if has_root else values[1:]
    return BlockerScope(session_id, agent_id, root), tail


def scope(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    value = payload.get("agent_id")
    return value if isinstance(value, str) else ""


def is_readable(state: dict) -> bool:
    scopes = state.get(KEY)
    if scopes is None:
        return True
    return isinstance(scopes, dict) and all(isinstance(bucket, dict) for bucket in scopes.values())


def _bucket(state: dict, agent_id: str) -> dict:
    root = state.get(KEY)
    if not isinstance(root, dict):
        return {"pending": {}, "paths": [], "revision": 0}
    value = root.get(agent_id)
    return value if isinstance(value, dict) else {"pending": {}, "paths": [], "revision": 0}


def _normalized_bucket(bucket: dict) -> tuple[dict[str, str], list[str], int]:
    raw_pending = bucket.get("pending")
    raw_paths = bucket.get("paths")
    raw_revision = bucket.get("revision")
    pending = {
        key: value for key, value in raw_pending.items()
        if isinstance(key, str) and isinstance(value, str) and key not in RETIRED_KEYS
    } if isinstance(raw_pending, dict) else {}
    paths = [value for value in raw_paths if isinstance(value, str)] if isinstance(raw_paths, list) else []
    revision = raw_revision if isinstance(raw_revision, int) and not isinstance(raw_revision, bool) else 0
    return pending, paths, revision


def _marks(bucket: dict) -> dict[str, int] | None:
    stored = bucket.get(TOUCHED_KEY)
    if not isinstance(stored, dict):
        return None
    return {key: value for key, value in stored.items() if isinstance(key, str) and type(value) is int}


def _marked(bucket: dict, keys: list[str]) -> dict:
    revision = _normalized_bucket(bucket)[2] + 1
    return {**bucket, TOUCHED_KEY: {**(_marks(bucket) or {}), **dict.fromkeys((key for key in keys if key), revision)}}


def _pruned(bucket: dict) -> dict:
    pending, paths, _revision = _normalized_bucket(bucket)
    live = {*pending, *paths}
    return {**bucket, TOUCHED_KEY: {key: value for key, value in (_marks(bucket) or {}).items() if key in live}}


def _touched_since(bucket: dict, revision: int) -> set[str]:
    pending, paths, current = _normalized_bucket(bucket)
    if current == revision:
        return set()
    marks = _marks(bucket)
    if marks is None:
        return {*pending, *paths}
    return {key for key, value in marks.items() if value > revision}


def _update_many(session_id: str, root: str | Path | None, mutations: dict[str, Callable[[dict], dict]]) -> None:
    if not session_id:
        raise ValueError("blocker_state requires a non-empty session_id")

    def change(state: dict) -> dict:
        scopes = state.get(KEY)
        scopes = dict(scopes) if isinstance(scopes, dict) else {}
        for agent_id, mutate in mutations.items():
            bucket = _bucket(state, agent_id)
            _pending, _paths, revision = _normalized_bucket(bucket)
            scopes[agent_id] = {**mutate(bucket), "revision": revision + 1}
        return {**state, KEY: scopes}

    session_state.update_state_strict(session_id, change, root)


def _update(scope: BlockerScope, mutate: Callable[[dict], dict]) -> None:
    _update_many(scope.session_id, scope.root, {scope.agent_id: mutate})


def set_pending(scope: BlockerScope | str, *values: object) -> None:
    if isinstance(scope, str):
        scope, values = _scope_from_legacy(scope, values, 2)
    if len(values) != 2 or not all(isinstance(value, str) for value in values):
        raise TypeError("set_pending requires string path and reason values")
    path, reason = values

    def mutate(bucket: dict) -> dict:
        pending, _paths, _revision = _normalized_bucket(bucket)
        pending[path or "<turn>"] = REPORT_LINE_RE.sub("", reason)
        held = _with_held_reports({**bucket, "pending": pending}, {path or "<turn>": reason})
        return _marked(held, [path or "<turn>"])

    _update(scope, mutate)


def _with_held_reports(bucket: dict, reasons: dict[str, str]) -> dict:
    pending = _normalized_bucket(bucket)[0]
    stored = bucket.get(session_state.HELD_REPORTS_KEY)
    kept = {
        key: reports for key, reports in stored.items()
        if key in pending and key not in reasons and _is_string_list(reports)
    } if isinstance(stored, dict) else {}
    fresh = {
        key: reports for key, reason in reasons.items()
        if (reports := [line["report"] for line in REPORT_LINE_RE.finditer(reason)])
    }
    return {**bucket, session_state.HELD_REPORTS_KEY: {**kept, **fresh}}


def clear_pending(scope: BlockerScope | str, *values: object) -> None:
    if isinstance(scope, str):
        scope, values = _scope_from_legacy(scope, values, 1)
    if len(values) != 1 or not isinstance(values[0], str):
        raise TypeError("clear_pending requires a string path")
    path = values[0]

    def mutate(bucket: dict) -> dict:
        pending, _paths, _revision = _normalized_bucket(bucket)
        pending.pop(path or "<turn>", None)
        return {**bucket, "pending": pending}

    _update(scope, mutate)


def touch_paths(scope: BlockerScope | str, *values: object) -> None:
    if isinstance(scope, str):
        scope, values = _scope_from_legacy(scope, values, 1)
    if (
        len(values) != 1
        or not isinstance(values[0], list)
        or not all(isinstance(path, str) for path in values[0])
    ):
        raise TypeError("touch_paths requires a list of string paths")
    paths = values[0]

    def mutate(bucket: dict) -> dict:
        current, existing, _revision = _normalized_bucket(bucket)
        return _pruned(_capped(_marked(bucket, paths), current, _joined(existing, paths)))

    _update(scope, mutate)


def _joined(existing: list[str], paths: list[str]) -> list[str]:
    touched = dict.fromkeys(path for path in paths if path)
    return [path for path in existing if path not in touched] + list(touched)


def _capped(bucket: dict, pending: dict[str, str], paths: list[str]) -> dict:
    excess = max(len(paths) - MAX_SCOPE_PATHS, 0)
    if not excess:
        return {**bucket, "pending": pending, "paths": paths}
    directory = _scan_directory(bucket.get("scan_directory"))
    cursor = bucket.get("scan_cursor")
    marks = (*pending, *scan_cache.stamps(bucket.get("scan_stamps")), *([cursor] if isinstance(cursor, str) and cursor else []))
    protected = {path_policy.anchored(path, directory) for path in marks}
    removable = paths[:max(len(_normalized_bucket(bucket)[1]), excess)]
    gone = set(islice((path for path in removable if path_policy.anchored(path, directory) not in protected), excess))
    if not gone:
        return {**bucket, "pending": pending, "paths": paths}
    count = bucket.get(DROPPED_KEY)
    total = (count if isinstance(count, int) and not isinstance(count, bool) else 0) + len(gone)
    kept = [path for path in paths if path not in gone]
    return {**bucket, "pending": pending, "paths": kept, DROPPED_KEY: total}


def apply_paths(scope: BlockerScope, paths: list[str], pending: dict[str, str | None]) -> None:

    def mutate(bucket: dict) -> dict:
        current, existing, _revision = _normalized_bucket(bucket)
        for key, reason in pending.items():
            if reason is None:
                current.pop(key or "<turn>", None)
            else:
                current[key or "<turn>"] = REPORT_LINE_RE.sub("", reason)
        reasons = {key or "<turn>": reason for key, reason in pending.items() if reason is not None}
        capped = _capped(_marked(bucket, [*paths, *reasons]), current, _joined(existing, paths))
        return _pruned(_with_held_reports(capped, reasons))

    _update(scope, mutate)


def take_dropped(scope: BlockerScope) -> int:
    stored = _bucket(session_state.read_state_strict(scope.session_id, scope.root), scope.agent_id).get(DROPPED_KEY)
    if not isinstance(stored, int) or isinstance(stored, bool) or stored <= 0:
        return 0
    claimed: list[int] = []

    def mutate(bucket: dict) -> dict:
        value = bucket.get(DROPPED_KEY)
        if isinstance(value, int) and not isinstance(value, bool):
            claimed.append(value)
        return {key: item for key, item in bucket.items() if key != DROPPED_KEY}

    _update(scope, mutate)
    return claimed[0] if claimed else 0


def stall(scope: BlockerScope, key: str = STALL_KEY) -> dict:
    stored = _bucket(session_state.read_state_strict(scope.session_id, scope.root), scope.agent_id).get(key)
    return dict(stored) if isinstance(stored, dict) else {}


def note_stall(scope: BlockerScope, record: dict, key: str = STALL_KEY) -> None:
    _update(scope, lambda bucket: {**bucket, key: record})


def stalls(session_id: str, root: str | Path | None, key: str = STALL_KEY) -> dict[str, dict]:
    scopes = session_state.read_state_strict(session_id, root).get(KEY)
    if not isinstance(scopes, dict):
        return {}
    return {
        agent_id: dict(bucket[key]) for agent_id, bucket in scopes.items()
        if isinstance(agent_id, str) and isinstance(bucket, dict) and isinstance(bucket.get(key), dict)
    }


def note_stalls(session_id: str, root: str | Path | None, records: dict[str, dict], key: str = STALL_KEY) -> None:
    def stamped(record: dict) -> Callable[[dict], dict]:
        return lambda bucket: {**bucket, key: record}

    _update_many(session_id, root, {agent_id: stamped(record) for agent_id, record in records.items()})


def _unscanned_paths(payload: dict) -> list[str]:
    cwd = Path(payloads.cwd(payload) or ".")
    writes = (call for call in payloads.tool_calls(payload) if payloads.tool_name(call).lower() in payloads.WRITE_TOOL_NAMES)
    calls = [payload, *({**call, "cwd": payloads.cwd(payload)} for call in writes)]
    raw_paths = [raw for call in calls for raw in payloads.edited_paths(call)]
    return list(dict.fromkeys(str(payloads.resolved_path(raw, cwd)) for raw in raw_paths))


def hold_undecidable(payload: object, config: object, key: str, reason: str) -> None:
    fields = payloads.exact_string_dict(payload)
    session_id = payloads.session_id(fields)
    if not session_id:
        return
    root = payloads.exact_string_dict(config).get("state_root")
    target = BlockerScope(session_id, scope(fields), root if isinstance(root, str) else None)
    try:
        paths = _unscanned_paths(fields)
        if paths:
            set_pending(target, key, reason)
            touch_paths(target, paths)
    except Exception as state_exc:
        sys.stderr.write(f"agent-discipline-watcher: blocker state update failed: {state_exc}\n")


def details(session_id: str, agent_id: str, root=None) -> tuple[dict[str, str], list[str], int]:
    bucket = _bucket(session_state.read_state_strict(session_id, root), agent_id)
    return _normalized_bucket(bucket)


def _is_string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(entry, str) for entry in value)


def _is_reconcile_shape(values: tuple[object, ...]) -> bool:
    if len(values) != 3:
        return False
    revision = values[0]
    if not isinstance(revision, int) or isinstance(revision, bool):
        return False
    return _is_string_list(values[1]) and _is_string_list(values[2])


def reconcile(scope: BlockerScope | str, *values: object) -> None:
    if isinstance(scope, str):
        scope, values = _scope_from_legacy(scope, values, 3)
    if not _is_reconcile_shape(values):
        raise TypeError("reconcile requires a revision and string key and path lists")
    revision, pending_keys, paths = values

    def mutate(bucket: dict) -> dict:
        touched = _touched_since(bucket, revision)
        pending, existing, _revision = _normalized_bucket(bucket)
        for key in set(pending_keys) - touched:
            pending.pop(key, None)
        removed = set(paths) - touched
        findings, stamps = _stored_scan(bucket, _anchored_forms(bucket.get("scan_directory"), touched))
        return _pruned({**bucket, "pending": pending, "paths": [path for path in existing if path not in removed],
                        "scan_findings": findings, "scan_cursor": "", "scan_stamps": stamps, "scan_pause": []})

    _update(scope, mutate)


def _scan_directory(location: object) -> Path:
    return Path(location if isinstance(location, str) else ".").absolute()


def _anchored_forms(location: object, paths: set[str]) -> set[str]:
    directory = _scan_directory(location)
    return {str(path_policy.anchored(path, directory)) for path in paths}


def _stored_scan(bucket: dict, held: set[str]) -> tuple[list[dict], dict[str, str]]:
    rows = [row for row in scan_cache.rows(bucket.get("scan_findings")) if row["path"] in held]
    stamps = {path: stamp for path, stamp in scan_cache.stamps(bucket.get("scan_stamps")).items() if path in held}
    return rows, stamps


class ScanState(NamedTuple):
    pending: dict[str, str]
    paths: list[str]
    revision: int
    findings: list[dict]
    stamps: dict[str, str]
    pause: list[str]


def _own_hashes(state: dict, agent_id: str) -> dict | None:
    stored = state.get(own_writes.STATE_KEY)
    if not isinstance(stored, dict):
        return None
    hashes = stored.get(agent_id)
    return hashes if isinstance(hashes, dict) else {}


class _ChangedBytes(NamedTuple):
    path: str
    recorded: bool


def _foreign_bytes(state: dict, agent_id: str) -> dict[str, _ChangedBytes | None]:
    bucket = _bucket(state, agent_id)
    hashes = _own_hashes(state, agent_id)
    directory = _scan_directory(bucket.get("scan_directory"))
    foreign: dict[str, _ChangedBytes | None] = {}
    for raw in _normalized_bucket(bucket)[1]:
        path = path_policy.anchored(raw, directory)
        stored = None if hashes is None else hashes.get(own_writes.path_key(path))
        digest = imported_baseline.file_digest(path)
        never_wrote = hashes is not None and stored is None
        if digest is not None and digest != stored:
            noted = hashes is None or _is_digest(stored)
            foreign[raw] = None if never_wrote else _ChangedBytes(str(path), noted)
    return foreign


def _is_digest(stored: object) -> bool:
    return isinstance(stored, str) and SHA256_HEX_RE.fullmatch(stored) is not None


def _note_changed(scope: BlockerScope, path: str) -> None:
    ledger = None if scope.root is None else Path(scope.root).parent / "ledger"
    reporting.append_row({
        "ts": reporting.now_iso(), "session_id": scope.session_id, "hook": "stop", "event": "Stop",
        "family": "", "rule": CHANGED_SINCE_WRITE, "path": path, "tool_use_id": "", "turn_id": "",
        "outcome": not_checked.NOT_CHECKED, "duration_ms": 0, "detail": CHANGED_SINCE_WRITE_DETAIL,
    }, ledger)


def _released(bucket: dict, gone: set[str]) -> dict:
    pending, paths, _revision = _normalized_bucket(bucket)
    kept = [path for path in paths if path not in gone]
    released_keys = gone if kept else gone | RESCAN_RELEASED_KEYS
    held = {key: value for key, value in pending.items() if key not in released_keys}
    held_forms = _anchored_forms(bucket.get("scan_directory"), set(kept))
    findings, stamps = _stored_scan(bucket, held_forms)
    paused = bucket["scan_pause"] if _is_string_list(bucket.get("scan_pause")) else []
    return _pruned({
        **bucket, "pending": held, "paths": kept, "scan_findings": findings, "scan_stamps": stamps,
        "scan_pause": [path for path in paused if path not in gone],
    })


Reporter = Callable[[list[str]], frozenset[str]]


def _none_reported(_released: list[str]) -> frozenset[str]:
    return frozenset()


def release_foreign_bytes(scope: BlockerScope, reported: Reporter = _none_reported) -> None:
    state = session_state.read_state_strict(scope.session_id, scope.root)
    foreign = _foreign_bytes(state, scope.agent_id)
    revision = _normalized_bucket(_bucket(state, scope.agent_id))[2]
    removed: list[str] = []

    def mutate(bucket: dict) -> dict:
        gone = set(foreign) - _touched_since(bucket, revision)
        removed.extend(sorted(gone))
        return _released(bucket, gone)

    if foreign:
        _update(scope, mutate)
    handled = reported(removed) if removed else frozenset()
    for raw in removed:
        changed = foreign[raw]
        if changed is not None and (changed.recorded or raw not in handled):
            _note_changed(scope, changed.path)


def _scan_bucket(scope: BlockerScope, reported: Reporter | None) -> dict:
    if reported is not None:
        release_foreign_bytes(scope, reported)
    state = session_state.read_state_strict(scope.session_id, scope.root)
    if reported is not None:
        return _bucket(state, scope.agent_id)
    return _released(_bucket(state, scope.agent_id), set(_foreign_bytes(state, scope.agent_id)))


def tracked_paths(scope: BlockerScope) -> list[str]:
    state = session_state.read_state_strict(scope.session_id, scope.root)
    return _normalized_bucket(_bucket(state, scope.agent_id))[1]


def scan_state(scope: BlockerScope, reported: Reporter | None = None) -> ScanState:
    bucket = _scan_bucket(scope, reported)
    pending, paths, revision = _normalized_bucket(bucket)
    cursor = bucket.get("scan_cursor")
    rotation_start = paths.index(cursor) if cursor in paths else 0
    rotated = paths[rotation_start:] + paths[:rotation_start]
    return ScanState(pending, rotated, revision, scan_cache.rows(bucket.get("scan_findings")),
                     scan_cache.stamps(bucket.get("scan_stamps")), bucket["scan_pause"] if _is_string_list(bucket.get("scan_pause")) else [])


class PartialScan(NamedTuple):
    clean: list[str]
    cursor: str
    findings: list[dict]
    stamps: dict[str, str]
    pause: list[str]
    directory: str


def settle_partial(scope: BlockerScope, revision: int, partial: PartialScan) -> None:

    def change(state: dict) -> dict:
        bucket = _bucket(state, scope.agent_id)
        scopes = dict(state[KEY]) if isinstance(state.get(KEY), dict) else {}
        pending, existing, current = _normalized_bucket(bucket)
        touched = _touched_since(bucket, revision)
        gone = set(partial.clean) - touched
        for key in gone:
            pending.pop(key, None)
        findings, stamps = _merged_scan(bucket, partial, touched)
        scopes[scope.agent_id] = _pruned({
            **bucket, "pending": pending, "paths": [path for path in existing if path not in gone],
            "scan_cursor": partial.cursor, "scan_findings": scan_cache.compact(findings, _row_limit(scopes, scope.agent_id)),
            "scan_directory": partial.directory, "scan_stamps": stamps,
            "scan_pause": [path for path in partial.pause if path not in touched], "revision": current + 1,
        })
        return {**state, KEY: scopes}

    session_state.update_state_strict(scope.session_id, change, scope.root)


def _merged_scan(bucket: dict, partial: PartialScan, touched: set[str]) -> tuple[list[dict], dict[str, str]]:
    fresh = {row["path"] for row in partial.findings} | partial.stamps.keys()
    rows, stamps = _stored_scan(bucket, _anchored_forms(partial.directory, touched) - fresh)
    return [*partial.findings, *rows], {**stamps, **partial.stamps}


def _row_limit(scopes: dict, agent_id: str) -> int:
    used = sum(len(scan_cache.rows(other.get("scan_findings"))) for agent, other in scopes.items()
               if agent != agent_id and isinstance(other, dict))
    return max(0, min(scan_cache.SCOPE_LIMIT, scan_cache.SESSION_LIMIT - used))


def snapshot(session_id: str, agent_id: str, root=None) -> tuple[list[str], list[str]]:
    pending, paths, _revision = details(session_id, agent_id, root)
    return list(pending.values()), paths


class QueuedScope(NamedTuple):
    paths: list[object]
    has_pending: bool


def _queued_scope(bucket: dict) -> QueuedScope:
    paths = bucket.get("paths")
    pending, _paths, _revision = _normalized_bucket(bucket)
    return QueuedScope(paths if isinstance(paths, list) else [], bool(pending))


def queued_scopes(session_id: str, root: str | Path | None) -> dict[str, QueuedScope]:
    scopes = session_state.read_state_strict(session_id, root).get(KEY)
    if not isinstance(scopes, dict):
        return {}
    return {
        agent_id: _queued_scope(bucket) for agent_id, bucket in scopes.items()
        if isinstance(agent_id, str) and isinstance(bucket, dict)
    }
