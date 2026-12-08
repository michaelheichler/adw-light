from __future__ import annotations

from lib import payloads, session_state, stop_scan
from lib.catalog_actions import notice_text
from lib.config import payload_hook_config
from lib.end_turn import stop_outcome, unreadable_state_notice
from lib.hookio import PARSE_FAILURE, STATE_FAILURE, join_notices, read_payload, stop_block, system_message, write_payload
from lib.reporting import run_with_ledger

SUBAGENT_STOP_EVENT = "SubagentStop"


def run(payload: dict, config: dict | None = None, *, until: float | None = None) -> dict:
    try:
        if until is None:
            until = stop_scan.deadline()
        if payload is PARSE_FAILURE or not payloads.session_id(payload) or not payloads.agent_id(payload):
            return stop_block(STATE_FAILURE + notice_text("invalid_payload", event="SubagentStop"))
        cfg = payload_hook_config(config, payload)
        if notice := unreadable_state_notice(payload, cfg, "subagent_stop"):
            return system_message(notice)
        return _ledgered_stop(payload, cfg, until)
    except Exception as exc:
        return stop_block(STATE_FAILURE + str(exc))


def _ledgered_stop(payload: dict, cfg: dict, until: float) -> dict:
    def gate(turn_id: str) -> dict:
        outcome = stop_outcome(payload, cfg, hook="subagent_stop", turn_id=turn_id, until=until)
        notice = join_notices(
            session_state.take_recovery_notice(payloads.session_id(payload), cfg.get("state_root")),
            outcome.notice,
        )
        response = system_message(notice) if notice else {}
        return {**stop_block(outcome.reason), **response} if outcome.reason else response

    return run_with_ledger(
        hook="subagent_stop",
        payload=payload,
        gate=gate,
        ledger_root=cfg.get("ledger_root"),
        state_root=cfg.get("state_root"),
    )


if __name__ == "__main__":
    write_payload(run(read_payload()))
