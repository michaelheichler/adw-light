from __future__ import annotations

import re
from pathlib import Path

try:
    from . import payloads, session_state
except ImportError:
    import payloads
    import session_state

STATE_KEY = "agent_types"
MAX_AGENTS = 200
TEAMMATE_NAME_RE = re.compile(r"[^\w-]", re.ASCII)
TEAMMATE_NAME_LIMIT = 63
TEAMMATE_ID_PREFIX = "a"
TEAMMATE_ID_SUFFIX = "-[0-9a-f]{16}"


def remember(payload: object, state_root: str | Path | None) -> None:
    session_id, agent_id, agent_type = payloads.session_id(payload), payloads.agent_id(payload), payloads.agent_type(payload)
    if not (session_id and agent_id and agent_type):
        return

    def update(state: dict) -> dict:
        known = _known(state)
        known.pop(agent_id, None)
        kept = dict(list(known.items())[-(MAX_AGENTS - 1):])
        return {**state, STATE_KEY: {**kept, agent_id: agent_type}}

    session_state.update_state(session_id, update, state_root)


def type_of(payload: object, state_root: str | Path | None) -> str:
    stated = payloads.agent_type(payload)
    agent_id, session_id = payloads.agent_id(payload), payloads.session_id(payload)
    if stated or not (agent_id and session_id):
        return "" if is_teammate_name(agent_id, stated) else stated
    try:
        known = _known(session_state.read_state(session_id, state_root)).get(agent_id, "")
    except (OSError, ValueError):
        return ""
    return "" if is_teammate_name(agent_id, known) else known


def is_teammate_name(agent_id: str, agent_type: str) -> bool:
    spawned_name = TEAMMATE_NAME_RE.sub("", agent_type)[:TEAMMATE_NAME_LIMIT]
    teammate_id = TEAMMATE_ID_PREFIX + re.escape(spawned_name) + TEAMMATE_ID_SUFFIX
    return bool(spawned_name) and re.fullmatch(teammate_id, agent_id) is not None


def _known(state: dict) -> dict[str, str]:
    stored = state.get(STATE_KEY)
    if type(stored) is not dict:
        return {}
    return {key: value for key, value in stored.items() if type(key) is str and type(value) is str}
