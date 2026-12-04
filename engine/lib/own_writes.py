from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import NewType

try:
    from . import imported_baseline, session_state
    from .captured_output import (
        AGENT_TEXT_RE,
        DIRECTORY_CHANGE_RE,
        INLINE_CODE_RE,
        PASSTHROUGH_STAGES,
        UNSAFE_NAME_CHARS,
        _feeds_input,
    )
    from .shell_lines import command_lines
    from .shell_parse import _journal_words
    from .shell_syntax import (
        _bare,
        _basename,
        _is_literal_token,
        _payload_command_index,
        _pipeline_groups,
    )
except ImportError:
    import imported_baseline
    import session_state
    from captured_output import (
        AGENT_TEXT_RE,
        DIRECTORY_CHANGE_RE,
        INLINE_CODE_RE,
        PASSTHROUGH_STAGES,
        UNSAFE_NAME_CHARS,
        _feeds_input,
    )
    from shell_lines import command_lines
    from shell_parse import _journal_words
    from shell_syntax import (
        _bare,
        _basename,
        _is_literal_token,
        _payload_command_index,
        _pipeline_groups,
    )

STATE_KEY = "own_writes"
SOURCE_KEY = "own_write_sources"
STATE_DIRNAME = "state"
TEXT_TOOLS = frozenset({"sed", "awk", "gawk", "mawk", "nawk", "yes", "envsubst"})
LITERAL_PRODUCERS = PASSTHROUGH_STAGES | TEXT_TOOLS
OPERATOR_MARKS = (">", "<", "&")

AgentId = NewType("AgentId", str)
ContentHash = NewType("ContentHash", str)
PathKey = NewType("PathKey", str)
StateRoot = str | os.PathLike[str] | None
Group = list[list[str]]


def path_key(path: str | os.PathLike[str]) -> PathKey:
    return PathKey(imported_baseline.path_key(path))


def _agent_records(state: dict, key: str, agent_id: AgentId) -> dict[PathKey, ContentHash]:
    stored = state.get(key)
    by_agent = stored.get(agent_id) if isinstance(stored, dict) else None
    if not isinstance(by_agent, dict):
        return {}
    return {
        PathKey(path): ContentHash(digest)
        for path, digest in by_agent.items()
        if isinstance(path, str) and isinstance(digest, str)
    }


def _agent_hashes(state: dict, agent_id: AgentId) -> dict[PathKey, ContentHash]:
    return _agent_records(state, STATE_KEY, agent_id)


def _current_hashes(paths: Iterable[str | os.PathLike[str]]) -> dict[PathKey, ContentHash | None]:
    hashes: dict[PathKey, ContentHash | None] = {}
    for path in paths:
        digest = imported_baseline.file_digest(path)
        hashes[path_key(path)] = None if digest is None else ContentHash(digest)
    return hashes


def _with_agent(state: dict, key: str, agent: AgentId, records: dict[PathKey, ContentHash]) -> dict:
    stored = state.get(key)
    by_agent = dict(stored) if isinstance(stored, dict) else {}
    by_agent[agent] = records
    return by_agent


def _merged(
    state: dict,
    agent: AgentId,
    current: dict[PathKey, ContentHash | None],
    proven: frozenset[PathKey],
) -> dict:
    hashes = _agent_hashes(state, agent)
    sources = _agent_records(state, SOURCE_KEY, agent)
    for key, digest in current.items():
        if digest is None:
            hashes.pop(key, None)
        else:
            hashes[key] = digest
        if digest is not None and key in proven:
            sources[key] = digest
        else:
            sources.pop(key, None)
    merged = {**state, STATE_KEY: _with_agent(state, STATE_KEY, agent, hashes)}
    return {**merged, SOURCE_KEY: _with_agent(state, SOURCE_KEY, agent, sources)}


def note_written(
    session_id: str, agent_id: str, paths: Iterable[str | os.PathLike[str]], state_root: StateRoot,
    redirected: Iterable[PathKey] = (),
) -> None:
    agent = AgentId(agent_id)
    current = _current_hashes(paths)
    proven = frozenset(redirected)
    if session_id and current:
        session_state.update_state(
            session_id, lambda state: _merged(state, agent, current, proven), state_root,
        )


def written_hash(
    session_id: str, agent_id: str, path: str | os.PathLike[str], state_root: StateRoot,
) -> ContentHash | None:
    state = session_state.read_state(session_id, state_root)
    return _agent_hashes(state, AgentId(agent_id)).get(path_key(path))


def redirected_hash(
    session_id: str, agent_id: str, path: str | os.PathLike[str], state_root: StateRoot,
) -> ContentHash | None:
    state = session_state.read_state(session_id, state_root)
    return _agent_records(state, SOURCE_KEY, AgentId(agent_id)).get(path_key(path))


def stored_hash(
    session_id: str, agent_id: str, path: str | os.PathLike[str], data_root: StateRoot = None,
) -> ContentHash | None:
    state_root = None if data_root is None else Path(data_root) / STATE_DIRNAME
    return written_hash(session_id, agent_id, path, state_root)


def _verb(segment: list[str]) -> str:
    index = _payload_command_index(segment)
    return _basename(segment[index]) if index < len(segment) else ""


def _is_program_group(group: Group) -> bool:
    text = " ".join(token for segment in group for token in segment)
    if AGENT_TEXT_RE.search(text) or INLINE_CODE_RE.search(text) or _feeds_input(group):
        return False
    producer = _verb(group[0])
    if not producer or producer in LITERAL_PRODUCERS:
        return False
    return all(_verb(segment) in PASSTHROUGH_STAGES for segment in group[1:])


def _is_named_target(word: str) -> bool:
    bare = _bare(word)
    return bool(bare) and _is_literal_token(word) and not UNSAFE_NAME_CHARS.intersection(bare)


class _CommandWrites:
    __slots__ = ("mixed", "proven", "unresolved")

    def __init__(self) -> None:
        self.proven: set[PathKey] = set()
        self.mixed: set[PathKey] = set()
        self.unresolved = False

    def add(self, group: Group, base: Path) -> None:
        is_program = _is_program_group(group)
        for word, append in (pair for segment in group for pair in _journal_words(segment)):
            if _bare(word).startswith(OPERATOR_MARKS):
                continue
            if not _is_named_target(word):
                self.unresolved = self.unresolved or not is_program
                continue
            key = path_key(base / _bare(word))
            (self.proven if is_program and not append else self.mixed).add(key)

    def outputs(self) -> frozenset[PathKey]:
        return frozenset() if self.unresolved else frozenset(self.proven - self.mixed)


def program_outputs(command: str, base: Path) -> frozenset[PathKey]:
    if DIRECTORY_CHANGE_RE.search(command):
        return frozenset()
    writes = _CommandWrites()
    for line in command_lines(command):
        for group in _pipeline_groups(line.text):
            writes.add(group, base)
    return writes.outputs()
