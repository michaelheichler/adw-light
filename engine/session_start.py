from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lib import (
    adw_copies, config as config_api, config_seal, first_run, language_index, language_layer,
    merge_state, own_writes, reporting, retention, session_state, wording_debt,
)
from lib.catalog_actions import notice_template
from lib.hookio import CONTRACT, CONTRACT_REMINDER, context, read_payload, write_payload

SESSION_START_EVENT = "SessionStart"
REMINDER_SOURCES = frozenset({"resume", "clear", "compact"})
LINKED_CONFIG_RULE = "linked_config_ignored"
LINKED_CONFIG_KEY = "linked_configs"
CONFIG_NOTES_KEY = "config_notes"
SEAL_NOTES_KEY = "config_seal_notes"
SEAL_NOTICE = notice_template("seal_notice")


@dataclass(frozen=True, slots=True)
class _ConfigNoteSite:
    session_id: str
    cwd: object
    state_root: str | None
    ledger_root: str | None


def run(payload: dict | None = None, config: dict | None = None, *, drift: Callable[[], str] | None = None) -> dict:
    fields = payload if isinstance(payload, dict) else {}
    session_id = fields.get("session_id")
    settings = config if isinstance(config, dict) else {}
    state_root = settings.get("state_root") if isinstance(settings.get("state_root"), str) else None
    if isinstance(session_id, str) and session_id:
        ledger_root = settings.get("ledger_root") if isinstance(settings.get("ledger_root"), str) else None
        fresh = _is_fresh_state(session_id, state_root)
        session_state.acquire_session_lease(session_id, state_root)
        retention.sweep(state_root=state_root, ledger_root=ledger_root)
        _store_start_head(session_id, fields.get("cwd"), state_root)
        if fresh:
            _mark_fresh_state(session_id, state_root)
        _count_wording_debt(session_id, fields.get("cwd"), state_root)
        note_site = _ConfigNoteSite(session_id, fields.get("cwd"), state_root, ledger_root)
        _note_linked_config(note_site)
        _note_config_problems(note_site)
        _promote_language_index()
        _start_setup(fields.get("cwd"))
    message = CONTRACT_REMINDER if fields.get("source") in REMINDER_SOURCES else CONTRACT
    notices = ((drift or _drift_notice)(), _seal_notice(session_id, fields.get("cwd"), state_root))
    notice = "\n".join(text for text in notices if text)
    return {**context(message, SESSION_START_EVENT), **({"systemMessage": notice} if notice else {})}


def _is_fresh_state(session_id: str, state_root: str | None) -> bool:
    try:
        return not session_state.state_file(session_id, state_root).exists()
    except (OSError, ValueError, TypeError):
        return False


def _mark_fresh_state(session_id: str, state_root: str | None) -> None:
    try:
        session_state.update_state(
            session_id, lambda state: {own_writes.STATE_KEY: {}, **state}, state_root,
        )
    except (OSError, ValueError, TypeError):
        return


def _seal_notice(session_id: object, cwd: object, state_root: str | None) -> str:
    if not isinstance(cwd, str) or not cwd:
        return ""
    try:
        path = config_api.project_config_path(cwd)
        if not config_seal.has_changed(path, config_seal.session_root(state_root)):
            return ""
        if isinstance(session_id, str) and session_id and not _is_first_seal_note(session_id, path, state_root):
            return ""
    except (OSError, ValueError, TypeError):
        return ""
    return SEAL_NOTICE.format(path=path)


def _is_first_seal_note(session_id: str, path: Path, state_root: str | None) -> bool:
    fresh: list[str] = []

    def remember(state: dict) -> dict:
        noted = state.get(SEAL_NOTES_KEY, [])
        if str(path) in noted:
            return state
        fresh.append(str(path))
        return {**state, SEAL_NOTES_KEY: [*noted, str(path)][-32:]}

    session_state.update_state(session_id, remember, state_root)
    return bool(fresh)


def _store_start_head(session_id: str, cwd: object, state_root: str | None) -> None:
    directory = Path(cwd) if isinstance(cwd, str) and cwd else None
    try:
        merge_state.record_session_start_head(session_id, directory, state_root)
    except (OSError, ValueError, TypeError):
        return


def _count_wording_debt(session_id: str, cwd: object, state_root: str | None) -> None:
    if not isinstance(cwd, str) or not cwd:
        return
    try:
        wording_debt.note_session_start(session_id, cwd, state_root)
    except (OSError, ValueError, RecursionError, MemoryError):
        return


def _note_linked_config(site: _ConfigNoteSite) -> None:
    if not isinstance(site.cwd, str) or not site.cwd:
        return
    try:
        skipped = config_api.skipped_linked_config(site.cwd)
        if skipped is None:
            return
        fresh: list[str] = []

        def remember(state: dict) -> dict:
            noted = state.get(LINKED_CONFIG_KEY, [])
            if str(skipped) in noted:
                return state
            fresh.append(str(skipped))
            return {**state, LINKED_CONFIG_KEY: [*noted, str(skipped)][-32:]}

        session_state.update_state(site.session_id, remember, site.state_root)
        for path in fresh:
            reporting.append_row({
                "ts": reporting.now_iso(), "session_id": site.session_id,
                "hook": SESSION_START_EVENT, "event": SESSION_START_EVENT,
                "family": "self_protection", "rule": LINKED_CONFIG_RULE,
                "path": path, "outcome": "release",
            }, site.ledger_root)
    except (OSError, ValueError, TypeError):
        return


def _note_config_problems(site: _ConfigNoteSite) -> None:
    if not isinstance(site.cwd, str) or not site.cwd:
        return
    try:
        notes = config_api.project_config_notes(site.cwd)
        for note in _unseen_config_notes(site.session_id, notes, site.state_root):
            reporting.append_row(_config_note_row(site.session_id, note), site.ledger_root)
    except (OSError, ValueError, TypeError):
        return


def _unseen_config_notes(
    session_id: str, notes: tuple[config_api.ConfigNote, ...], state_root: str | None,
) -> list[config_api.ConfigNote]:
    if not notes:
        return []
    fresh: list[config_api.ConfigNote] = []

    def remember(state: dict) -> dict:
        noted = state.get(CONFIG_NOTES_KEY, [])
        unseen = [note for note in notes if _note_label(note) not in noted]
        fresh.extend(unseen)
        labels = [*noted, *map(_note_label, unseen)][-32:]
        return {**state, CONFIG_NOTES_KEY: labels} if unseen else state

    session_state.update_state(session_id, remember, state_root)
    return fresh


def _config_note_row(session_id: str, note: config_api.ConfigNote) -> dict:
    return {
        "ts": reporting.now_iso(), "session_id": session_id, "hook": SESSION_START_EVENT,
        "event": SESSION_START_EVENT, "family": "self_protection", "rule": note.rule,
        "path": note.path, "outcome": "release", "detail": note.detail,
        **({"config_key": note.key} if note.key else {}),
    }


def _note_label(note: config_api.ConfigNote) -> str:
    return note.rule + ":" + note.key + ":" + note.path


def _promote_language_index() -> None:
    try:
        if language_index.promote_staged_index(language_index.linguist_cache()):
            language_layer.reload_index()
    except RuntimeError:
        return


def _start_setup(cwd: object) -> None:
    project = Path(cwd) if isinstance(cwd, str) and cwd and Path(cwd).is_dir() else None
    try:
        first_run.start(project)
    except (OSError, ValueError):
        return


def _drift_notice() -> str:
    try:
        return adw_copies.notice(adw_copies.stale())
    except (OSError, RuntimeError, ValueError):
        return ""


if __name__ == "__main__":
    write_payload(run(read_payload()))
