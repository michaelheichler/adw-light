from __future__ import annotations

import os
import re
from pathlib import Path

try:
    from . import git_port, session_state
except ImportError:
    import git_port
    import session_state

GIT_TIMEOUT_SECONDS = 30
SESSION_STARTED_KEY = "session_started_at"
SESSION_START_HEAD_KEY = "session_start_head"
STATE_FILES = (("MERGE_HEAD", ""), ("CHERRY_PICK_HEAD", ""), ("REVERT_HEAD", "^"))
FULL_OBJECT_NAME = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
SHARED_REFS = ("refs/remotes", "refs/tags")


def revision_text(repo: Path, revision: str, path: str) -> str | None:
    return git_port.view().head_text(repo, path, revision, timeout=GIT_TIMEOUT_SECONDS)


def _state_object_names(repo: Path, state_name: str) -> list[str]:
    return git_port.view().state_names(repo, state_name)


def _carried(repo: Path, commit: str, refs: tuple[str, ...]) -> bool:
    return any(line.strip() for line in git_port.view().refs_containing(repo, commit, refs))


def _is_start_ancestor(repo: Path, commit: str, start_head: str | None) -> bool:
    return start_head is not None and git_port.view().is_ancestor(repo, commit, start_head)


def _published(repo: Path, commit: str, start_head: str | None) -> bool:
    return _carried(repo, commit, SHARED_REFS) or _is_start_ancestor(repo, commit, start_head)


def _resolved(repo: Path, name: str, suffix: str, start_head: str | None) -> str | None:
    if not FULL_OBJECT_NAME.fullmatch(name):
        return None
    commit = git_port.view().resolve_commit(repo, f"{name}{suffix}")
    return commit if commit and _published(repo, commit, start_head) else None


def _state_commits(repo: Path, state_name: str, suffix: str, start_head: str | None) -> list[str]:
    names = _state_object_names(repo, state_name)
    resolved = (_resolved(repo, name, suffix, start_head) for name in names)
    return [commit for commit in resolved if commit]


def incoming_commits(repo: Path, start_head: str | None = None) -> list[str]:
    return [
        commit
        for state_name, suffix in STATE_FILES
        for commit in _state_commits(repo, state_name, suffix, start_head)
    ]


def mark_session_start(session_id: str, state_root: str | Path | None) -> None:
    current = session_state.read_state(session_id, state_root)
    if SESSION_START_HEAD_KEY in current and SESSION_STARTED_KEY not in current:
        return
    session_state.update_state(session_id, lambda state: _with_start_head(state, None), state_root)


def session_start_head(session_id: str, state_root: str | os.PathLike[str] | None) -> str | None:
    try:
        value = session_state.read_state(session_id, state_root).get(SESSION_START_HEAD_KEY)
    except (OSError, ValueError, TypeError):
        return None
    return value if type(value) is str and FULL_OBJECT_NAME.fullmatch(value) else None


def record_session_start_head(
    session_id: str, directory: Path | None, state_root: str | os.PathLike[str] | None,
) -> None:
    head = None if directory is None else git_port.view().resolve_commit(directory, "HEAD")
    session_state.update_state(session_id, lambda state: _with_start_head(state, head), state_root)


def _with_start_head(state: dict, head: str | None) -> dict:
    current = {key: value for key, value in state.items() if key != SESSION_STARTED_KEY}
    if SESSION_START_HEAD_KEY in current:
        return current
    return {**current, SESSION_START_HEAD_KEY: None if state else head}
