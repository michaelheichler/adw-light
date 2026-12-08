from __future__ import annotations

import os
import re
from pathlib import Path
from typing import NamedTuple

try:
    from .config import MAX_PROJECT_CONFIG_BYTES
    from .config_imports import imported_config_targets
    from .opaque_write import inplace_edit_paths
    from .protected import UnresolvableTildePath, _literal, authorized, is_config_target, path_findings
    from .regular_file import open_regular
    from .shell_expansion import EXPANSION_RE, WORD_PART_RE, Expansions
    from .shell_parse import LiteralWrite, _bare, _journal_words, _redirect_paths, command_expansions, line_segments, literal_writes, write_targets
    from .shell_self_protection import _is_mutating, _segment_cwds, _session_path
    from .shell_text import _closing_paren, shell_tokens
    from .shell_test_targets import (
        OUTER_START, GateOptions, Scope, gated_paths, python_payload_paths,
    )
    from .temp_scope import command_targets, joined_paths, landing_directories, trusted_directory
    from .write_shape import shaped_write_findings
    from .write_targets import generated_paths, protected_mutation_targets
except ImportError:
    from config import MAX_PROJECT_CONFIG_BYTES
    from config_imports import imported_config_targets
    from opaque_write import inplace_edit_paths
    from protected import UnresolvableTildePath, _literal, authorized, is_config_target, path_findings
    from regular_file import open_regular
    from shell_expansion import EXPANSION_RE, WORD_PART_RE, Expansions
    from shell_parse import LiteralWrite, _bare, _journal_words, _redirect_paths, command_expansions, line_segments, literal_writes, write_targets
    from shell_self_protection import _is_mutating, _segment_cwds, _session_path
    from shell_text import _closing_paren, shell_tokens
    from shell_test_targets import (
        OUTER_START, GateOptions, Scope, gated_paths, python_payload_paths,
    )
    from temp_scope import command_targets, joined_paths, landing_directories, trusted_directory
    from write_shape import shaped_write_findings
    from write_targets import generated_paths, protected_mutation_targets

REDIRECT_HEAD_RE = re.compile(r"\d*(?:>>|>\||<>|>)[ \t]*")
WORD_TAIL_RE = re.compile(r"[^\s;&|()<>]*")

class _LiteralContext(NamedTuple):
    command: str
    cwd: Path
    home: str | os.PathLike[str] | None
    single_write: bool


def target_findings(
    command: str, config: dict | None = None, cwd: str | os.PathLike[str] | None = None,
) -> list[dict]:
    if not command or authorized(config):
        return []
    findings = []
    for path, text in _protected_shell_targets(command, None, Path(cwd or ".").absolute()).items():
        for finding in path_findings(path, config, None, text, cwd=cwd):
            item = dict(finding)
            item["path"] = path
            findings.append(item)
    return findings


def _protected_shell_targets(command: str, home: str | os.PathLike[str] | None, cwd: Path) -> dict[str, str | None]:
    expansions = command_expansions(command, cwd)
    paths = {_session_path(path, cwd) for path in write_paths(command, cwd)}
    for segment, folder in _segment_cwds(command, cwd, home):
        local = expansions._replace(cwd=str(folder))
        if _is_mutating(segment):
            paths.update(_session_path(path, folder) for path in protected_mutation_targets(segment, local))
        paths.update(imported_config_targets(segment, local, folder, cwd))
    paths.update(_session_path(path, cwd) for path in python_payload_paths(command, cwd))
    named = gated_paths(command, Scope(cwd, OUTER_START, outer=True), GateOptions(landed=True))
    for path in named:
        anchored = _session_path(path, cwd)
        if _config_destination(anchored, home, cwd) is not None:
            paths.add(anchored)
    targets = dict.fromkeys(sorted(paths))
    for path, text in _literal_protected_writes(command, home, cwd).items():
        targets[path] = text
    return targets


def _literal_protected_writes(command: str, home: str | os.PathLike[str] | None, cwd: Path) -> dict[str, str | None]:
    writes = literal_writes(command)
    context = _LiteralContext(command, cwd, home, single_write=len(writes) == 1)
    targets: dict[str, str | None] = {}
    for write in writes:
        targets.update(_write_destinations(write, context))
    return targets


def _write_destinations(write: LiteralWrite, context: _LiteralContext) -> dict[str, str | None]:
    destinations: dict[str, str | None] = {}
    for path in command_targets(write.path, context.command, context.cwd):
        anchored = _session_path(path, context.cwd)
        resolved = _config_destination(anchored, context.home, context.cwd)
        config_text = None if resolved is None else _config_text(resolved, write, context)
        destinations[anchored] = write.text if resolved is None else config_text
    return destinations


def _config_text(resolved: Path, write: LiteralWrite, context: _LiteralContext) -> str | None:
    return _project_literal_config(context, resolved, write) if context.single_write else None


def _config_destination(path: str, home: str | os.PathLike[str] | None, cwd: Path) -> Path | None:
    try:
        literal = _literal(path, home)
    except UnresolvableTildePath:
        return None
    if literal is None:
        return None
    resolved = Path(os.path.realpath(literal))
    return resolved if is_config_target(literal, resolved, cwd) else None


def _project_literal_config(
    context: _LiteralContext, path: Path, write: LiteralWrite,
) -> str | None:
    segments = line_segments(context.command)
    if len(segments) == 2 and trusted_directory(context.command, context.cwd) is not None:
        segments = segments[1:]
    if len(segments) != 1 or len(segments[0]) < 3:
        return None
    verb, *_, operator, _ = segments[0]
    if verb not in {"echo", "printf"} or operator not in {">", ">>"}:
        return None
    if len(_redirect_paths(segments[0])) != 1:
        return None
    if not write.append:
        return write.text
    try:
        with open_regular(path) as handle:
            before = handle.read(MAX_PROJECT_CONFIG_BYTES + 1)
        if len(before) <= MAX_PROJECT_CONFIG_BYTES:
            return before.decode("utf-8") + write.text
    except (OSError, UnicodeError):
        return None
    return None


def _shell_targets(
    command: str, cwd: str | os.PathLike[str] | None = None, *, created: frozenset[Path] = frozenset(),
) -> dict[str, str | None]:
    targets: dict[str, str | None] = dict.fromkeys(write_paths(command, cwd, created=created))
    targets.update(dict(write_targets(command)))
    return targets


def write_paths(
    command: str, cwd: str | os.PathLike[str] | None = None, *, created: frozenset[Path] = frozenset(),
) -> list[str]:
    expansions = command_expansions(command, cwd)
    segments = line_segments(command)
    directories = landing_directories(segments, cwd, expansions.path, created=created)
    redirected = [
        path for segment, folders in zip(segments, directories)
        for path in joined_paths(_destinations(segment, expansions), folders)
    ]
    edited = (_edited_path(word, expansions) for word in inplace_edit_paths(command))
    known = (path for path in edited if path is not None)
    landed = (target for path in known for target in command_targets(path, command, cwd))
    return [*redirected, *landed]


def unexpanded_write_targets(command: str, cwd: str | os.PathLike[str] | None = None) -> list[str]:
    expansions = command_expansions(command, cwd)
    spelled = _substituted_redirect_words(command)
    journaled = (word for segment in line_segments(command) for word, _ in _journal_words(segment))
    words = [*(_spelled(word, spelled) for word in journaled), *inplace_edit_paths(command)]
    unproven = (word for word in words if _is_unproven(word, expansions))
    return list(dict.fromkeys(_bare(word) for word in unproven))


def _substituted_redirect_words(command: str) -> list[str]:
    words = []
    for token in shell_tokens(command):
        match = token.match
        substituted = command.startswith("$(", token.end - 1)
        if match is None or match.lastgroup != "redirect" or not substituted:
            continue
        head = REDIRECT_HEAD_RE.match(match.group())
        if head is not None:
            start = match.start() + head.end()
            words.append(command[start:_substitution_end(command, token.end)])
    return words


def _substitution_end(command: str, opened: int) -> int:
    end = opened
    while command.startswith("(", end):
        end = _closing_paren(command, end + 1) + 1
        tail = WORD_TAIL_RE.match(command, end)
        end = end if tail is None else tail.end()
    return end


def _spelled(word: str, spelled: list[str]) -> str:
    if not word.endswith("$") or _bare(word) != word:
        return word
    whole = next((candidate for candidate in spelled if candidate.startswith(word)), word)
    if whole in spelled:
        spelled.remove(whole)
    return whole


def _is_unproven(word: str, expansions: Expansions) -> bool:
    return _has_unquoted_expansion(word) and expansions.path(word) is None


def _edited_path(word: str, expansions: Expansions) -> str | None:
    path = expansions.path(word)
    if path is not None or _has_unquoted_expansion(word):
        return path
    return _bare(word)


def _has_unquoted_expansion(word: str) -> bool:
    parts = WORD_PART_RE.finditer(word)
    texts = (part.group(2) if part.group(2) is not None else part.group(4) for part in parts)
    escapes = (match.group(1) for text in texts if text for match in EXPANSION_RE.finditer(text))
    return any(escape is None for escape in escapes)


def _destinations(segment: list[str], expansions: Expansions) -> list[str]:
    redirected = [path for path in (expansions.path(word) for word, _ in _journal_words(segment)) if path is not None]
    return redirected + generated_paths(segment, expansions)


def write_findings(command: str, config: dict | None = None, cwd: str | os.PathLike[str] | None = None) -> list[dict]:
    return shaped_write_findings(command, config, None if cwd is None else Path(cwd))[0]
