from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

try:
    from . import config_roots
    from .config import MAX_PROJECT_CONFIG_BYTES
    from .state_recovery import atomic_write
except ImportError:
    import config_roots
    from config import MAX_PROJECT_CONFIG_BYTES
    from state_recovery import atomic_write

SEAL_DIR = "config_seals"
DIGEST = re.compile(r"[0-9a-f]{64}")

StateRoot = str | os.PathLike[str] | None


def _seal_file(path: str | os.PathLike[str], state_root: StateRoot) -> Path:
    root = Path(state_root) if state_root is not None else config_roots.state_root()
    name = hashlib.sha256(os.fsencode(Path(path).resolve())).hexdigest()
    return root / SEAL_DIR / name


def store(path: str | os.PathLike[str], content: bytes, state_root: StateRoot = None) -> str:
    digest = hashlib.sha256(content).hexdigest()
    target = _seal_file(path, state_root)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(target, digest + "\n")
    return digest


def stored(path: str | os.PathLike[str], state_root: StateRoot = None) -> str | None:
    try:
        text = _seal_file(path, state_root).read_text(encoding="ascii").strip()
    except (FileNotFoundError, UnicodeDecodeError):
        return None
    return text if DIGEST.fullmatch(text) else None


def session_root(state_root: StateRoot) -> StateRoot:
    return None if os.environ.get(config_roots.STATE_ENV, "").strip() else state_root


def has_changed(path: str | os.PathLike[str], state_root: StateRoot = None) -> bool:
    seal = stored(path, state_root)
    if seal is None:
        return False
    target = Path(path)
    try:
        if target.stat().st_size > MAX_PROJECT_CONFIG_BYTES:
            return True
        current = hashlib.sha256(target.read_bytes()).hexdigest()
    except FileNotFoundError:
        return False
    return current != seal
