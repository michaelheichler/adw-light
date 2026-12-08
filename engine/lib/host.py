from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum

try:
    from .catalog_actions import notice_text
except ImportError:
    from catalog_actions import notice_text

CLAUDE = "claude"
CODEX = "codex"
OMP = "omp"
COWORK = "cowork"
ANTIGRAVITY = "antigravity"
SUPPORTED = (CLAUDE, CODEX, OMP, COWORK, ANTIGRAVITY)

OMP_ENV = "OMPCODE"
COWORK_ENV = "CLAUDE_CODE_IS_COWORK"


class UnknownHostError(RuntimeError):
    pass


class Wiring(StrEnum):
    CLAUDE = CLAUDE
    CODEX = CODEX
    ANTIGRAVITY = ANTIGRAVITY


def parse_wiring(value: str | None) -> Wiring:
    try:
        return Wiring(value or "")
    except ValueError:
        reason = notice_text("host_unknown", value=repr(value))
        raise UnknownHostError(reason) from None


_WIRING: ContextVar[Wiring] = ContextVar("adw_wiring", default=Wiring.CLAUDE)


@contextmanager
def wired(wiring: Wiring) -> Iterator[Wiring]:
    token = _WIRING.set(wiring)
    try:
        yield wiring
    finally:
        _WIRING.reset(token)


def active_wiring() -> Wiring:
    return _WIRING.get()


def _flag(environment: Mapping[str, str] | None, name: str) -> bool:
    env = os.environ if environment is None else environment
    return bool(env.get(name, "").strip())


def current_host(wiring: str, environment: Mapping[str, str] | None = None) -> str:
    parsed = parse_wiring(wiring)
    if parsed is Wiring.ANTIGRAVITY:
        return ANTIGRAVITY
    if parsed is Wiring.CODEX:
        return OMP if _flag(environment, OMP_ENV) else CODEX
    return COWORK if _flag(environment, COWORK_ENV) else CLAUDE


def active_host(environment: Mapping[str, str] | None = None) -> str:
    return current_host(active_wiring(), environment)


def is_codex_host() -> bool:
    return active_wiring() is Wiring.CODEX


def is_antigravity_host() -> bool:
    return active_wiring() is Wiring.ANTIGRAVITY


def is_omp_host(environment: Mapping[str, str] | None = None) -> bool:
    return active_host(environment) == OMP
