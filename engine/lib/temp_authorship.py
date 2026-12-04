from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
from types import EllipsisType
from typing import NamedTuple

try:
    from . import session_state
    from .imported_baseline import file_digest
    from .temp_copies import Cwd, source_key
except ImportError:
    import session_state
    from imported_baseline import file_digest
    from temp_copies import Cwd, source_key

AUTHORED_FILENAME = "authored_temp.jsonl"
MALFORMED_MARKER = "authored_temp.malformed-noticed"
LEGACY_KEYS = ("authored_temp", "authored_temp_overflow")
MAX_LINES = 200_000
FULL_MARKER = "authored_temp.full-noticed"
MALFORMED_NOTICE = (
    "agent-discipline-watcher: {count} damaged lines in the scratch provenance file were skipped. "
    "A copy of those temp files counts as imported."
)


class Authored(NamedTuple):
    agent: str
    sha256: str
    path: str


class StoreRead(NamedTuple):
    records: list[Authored]
    malformed: int


def _record(value: object) -> Authored | None:
    if not isinstance(value, dict):
        return None
    fields = [value.get(name) for name in Authored._fields]
    if not all(isinstance(field, str) for field in fields) or len(value) != len(fields):
        return None
    return Authored(*fields)


def _read(store: Path) -> StoreRead:
    try:
        lines = store.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return StoreRead([], 0)
    records: list[Authored] = []
    malformed = 0
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        record = _record(value)
        if record is not None:
            records.append(record)
        elif not isinstance(value, str):
            malformed += 1
    return StoreRead(records, malformed)


def _write_all(descriptor: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(descriptor, view):]


def _last_byte(store: Path) -> bytes:
    with store.open("rb") as handle:
        handle.seek(-1, os.SEEK_END)
        return handle.read(1)


def _append_locked(directory: Path, records: list[Authored]) -> bool:
    store = directory / AUTHORED_FILENAME
    seen = set(_read(store).records)
    fresh = [record for record in dict.fromkeys(records) if record not in seen]
    fresh = fresh[:max(0, MAX_LINES - len(seen))]
    full = len(seen) + len(fresh) >= MAX_LINES
    if not fresh:
        return full
    descriptor = os.open(store, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        torn = os.fstat(descriptor).st_size > 0 and _last_byte(store) != b"\n"
        lines = "".join(json.dumps(record._asdict()) + "\n" for record in fresh)
        _write_all(descriptor, (("\n" if torn else "") + lines).encode("utf-8"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return full


def _append(directory: Path, records: list[Authored]) -> bool:
    lock_fd = os.open(directory / session_state.LOCK_FILENAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        return _append_locked(directory, records)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def _written(agent_id: str, paths: list[str], cwd: Cwd) -> list[Authored]:
    records = []
    for path in paths:
        key = source_key(path, cwd)
        digest = file_digest(key)
        if digest is not None:
            records.append(Authored(agent_id, digest, key))
    return records


def note_authored_temp(
    session_id: str, agent_id: str, paths: list[str], cwd: Cwd, root: Cwd,
) -> bool:
    records = _written(agent_id, paths, cwd) if session_id else []
    if not records:
        return False
    directory = session_state.session_directory(session_id, root)
    directory.mkdir(parents=True, exist_ok=True)
    if not _append(directory, records):
        return False
    try:
        (directory / FULL_MARKER).touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


def _drop_legacy_keys(session_id: str, root: Cwd) -> None:
    state = session_state.read_state(session_id, root)
    if any(key in state for key in LEGACY_KEYS):
        session_state.update_state(
            session_id, lambda state: {key: value for key, value in state.items() if key not in LEGACY_KEYS}, root,
        )


def _directory(session_id: str, root: Cwd) -> Path | None:
    if not session_id:
        return None
    directory = session_state.session_directory(session_id, root)
    return directory if directory.is_dir() else None


def _records(session_id: str, root: Cwd) -> list[Authored]:
    directory = _directory(session_id, root)
    if directory is None:
        return []
    _drop_legacy_keys(session_id, root)
    return _read(directory / AUTHORED_FILENAME).records


def authored_paths(session_id: str, root: Cwd) -> frozenset[str]:
    return frozenset(record.path for record in _records(session_id, root))


def authored_temp(
    session_id: str, agent_id: str | Cwd, root: Cwd | EllipsisType = ...,
) -> frozenset[str]:
    if root is ...:
        return authored_paths(session_id, agent_id)
    records = _records(session_id, root)
    return frozenset(record.sha256 for record in records if record.agent == agent_id)


def take_malformed_notice(session_id: str, root: Cwd) -> str:
    directory = _directory(session_id, root)
    if directory is None:
        return ""
    malformed = _read(directory / AUTHORED_FILENAME).malformed
    if not malformed:
        return ""
    try:
        os.close(os.open(directory / MALFORMED_MARKER, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return ""
    return MALFORMED_NOTICE.format(count=malformed)
