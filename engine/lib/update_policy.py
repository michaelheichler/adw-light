from __future__ import annotations

import os
import pwd
from pathlib import Path
from typing import NamedTuple

try:
    from .shell_parse import _basename, _command_word_index, _words
    from .shell_syntax import wrapper_directories
    from .temp_scope import literal_directory, temp_landing
except ImportError:
    from shell_parse import _basename, _command_word_index, _words
    from shell_syntax import wrapper_directories
    from temp_scope import literal_directory, temp_landing

PREVIOUS_DIRECTORY = "-"


class CdWalk(NamedTuple):
    home: str | os.PathLike[str] | None
    trusts_tmpdir: bool = False


class _ShellPlace(NamedTuple):
    current: Path
    previous: Path | None = None


def _segment_contexts(
    segments: list[list[str]], cwd: str | os.PathLike[str] | None, walk: CdWalk,
) -> list[tuple[list[str], Path]]:
    context_home = walk.home if walk.home is not None else pwd.getpwuid(os.getuid()).pw_dir
    resolved = walk._replace(home=context_home)
    place = _ShellPlace(Path(cwd) if cwd is not None else Path.cwd())
    contexts = []
    for segment in segments:
        contexts.append((segment, place.current))
        wrapped = _wrapped_cwds(segment, place.current, resolved)
        contexts.extend((segment, folder) for folder in wrapped)
        landed = _next_shell_cwd(segment, place, resolved)
        place = place if landed == place.current else _ShellPlace(landed, place.current)
    return contexts


def _wrapped_cwds(segment: list[str], current: Path, walk: CdWalk) -> list[Path]:
    folder = current
    for word in wrapper_directories(segment):
        if word is None:
            return []
        try:
            folder = _cd_landing(word, folder, walk)
        except (OSError, ValueError):
            return []
    return [] if folder == current else [folder]


def _next_shell_cwd(segment: list[str], place: _ShellPlace, walk: CdWalk) -> Path:
    current = place.current
    words = _words(segment)
    index = _command_word_index(segment)
    if index >= len(words) or _basename(words[index]) != "cd":
        return current
    following = range(index + 1, len(words))
    operand = next((place for place in following if _is_cd_operand(words[place])), len(words))
    if operand < len(words) and words[operand] == "--":
        operand += 1
    if operand >= len(words):
        goes_home = words[index + 1:] in ([], ["--"])
        return Path(os.path.realpath(Path(walk.home))) if goes_home else current
    if words[operand] == PREVIOUS_DIRECTORY:
        return place.previous or current
    try:
        return _cd_landing(segment[operand], current, walk)
    except (OSError, ValueError):
        return current


def _is_cd_operand(word: str) -> bool:
    return word in {"--", PREVIOUS_DIRECTORY} or not word.startswith("-")


def _cd_landing(word: str, current: Path, walk: CdWalk) -> Path:
    directory = literal_directory(word, walk.home)
    if directory:
        return Path(os.path.realpath(current / directory))
    landing = temp_landing(word, current) if walk.trusts_tmpdir else None
    return current if landing is None else landing
