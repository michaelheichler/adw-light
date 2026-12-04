from __future__ import annotations

try:
    from . import reporting
except ImportError:
    import reporting

NOT_CHECKED = "not_checked"


def not_checked_row(*, session_id: str, hook: str, path: str, reason: str) -> dict[str, str]:
    return {
        "ts": reporting.now_iso(), "session_id": session_id, "hook": hook,
        "event": NOT_CHECKED, "outcome": NOT_CHECKED, "path": path, "reason": reason,
    }


def record_not_checked(hook: str, path: str, reason: str) -> None:
    session_id = reporting.ledger_session_id()
    row = not_checked_row(session_id=session_id, hook=hook, path=path, reason=reason)
    reporting.append_row(row)
