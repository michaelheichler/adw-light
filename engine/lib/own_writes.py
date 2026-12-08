from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from pathlib import Path
from typing import NamedTuple, NewType

try:
    from . import imported_baseline, session_state
    from .captured_output import (
        AGENT_TEXT_RE,
        DIRECTORY_CHANGE_RE,
        INLINE_CODE_RE,
        PASSTHROUGH_STAGES,
        SCRIPT_INTERPRETERS,
        UNSAFE_NAME_CHARS,
        _feeds_input,
        _is_passthrough,
    )
    from .cd_landing import landed_commands
    from .opaque_write import _has_inplace_flag, python_sources
    from .python_payload import is_known_read_only_python
    from .shell_expansion import WIPING_COMMANDS
    from .shell_lines import command_lines
    from .shell_operators import LEADING_REDIRECT_RE
    from .shell_parse import _journal_words, command_expansions, line_segments
    from .shell_syntax import (
        RESERVED_PREFIXES,
        VERSIONED_PYTHON_RE,
        WRAPPER_COMMANDS,
        _bare,
        _basename,
        _is_literal_token,
        _is_quoted,
        _payload_command_index,
        _pipeline_groups,
        _without_redirects,
    )
    from .temp_scope import is_tmpdir_kept, literal_directory, outside_project_temp, temp_variables
    from .write_targets import writes_by_verb
except ImportError:
    import imported_baseline
    import session_state
    from captured_output import (
        AGENT_TEXT_RE,
        DIRECTORY_CHANGE_RE,
        INLINE_CODE_RE,
        PASSTHROUGH_STAGES,
        SCRIPT_INTERPRETERS,
        UNSAFE_NAME_CHARS,
        _feeds_input,
        _is_passthrough,
    )
    from cd_landing import landed_commands
    from opaque_write import _has_inplace_flag, python_sources
    from python_payload import is_known_read_only_python
    from shell_expansion import WIPING_COMMANDS
    from shell_lines import command_lines
    from shell_operators import LEADING_REDIRECT_RE
    from shell_parse import _journal_words, command_expansions, line_segments
    from shell_syntax import (
        RESERVED_PREFIXES,
        VERSIONED_PYTHON_RE,
        WRAPPER_COMMANDS,
        _bare,
        _basename,
        _is_literal_token,
        _is_quoted,
        _payload_command_index,
        _pipeline_groups,
        _without_redirects,
    )
    from temp_scope import is_tmpdir_kept, literal_directory, outside_project_temp, temp_variables
    from write_targets import writes_by_verb

STATE_KEY = "own_writes"
SOURCE_KEY = "own_write_sources"
STATE_DIRNAME = "state"
TEXT_TOOLS = frozenset({"sed", "awk", "gawk", "mawk", "nawk", "yes", "envsubst"})
LITERAL_PRODUCERS = PASSTHROUGH_STAGES | TEXT_TOOLS
OPERATOR_MARKS = (">", "<", "&")
SUBSTITUTION_RE = re.compile(r"\$\(|`|<\(|>\(")
SHAPE_VERBS = WRAPPER_COMMANDS | WIPING_COMMANDS | RESERVED_PREFIXES | frozenset({
    "alias", "unalias", "shopt", "enable", "hash", "xargs", "parallel", "function", "fc",
    "for", "select", "export", "declare", "typeset", "local", "readonly", "read", "unset",
    "mapfile", "readarray", "getopts",
})
FIND_RUNNERS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
OUTPUT_REDIRECTS = frozenset({">", "1>", "2>"})
DUPLICATED_OUTPUTS = frozenset({("2>&", "1"), (">&", "2"), ("1>&", "2")})
QUIET_STAGES = PASSTHROUGH_STAGES - {"tee"}
FUNCTION_RE = re.compile(r"[\w.:-]\s*\(\s*\)")
ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
EXPANSION_ASSIGNMENT_RE = re.compile(r"\$\{[^}]*=")

AgentId = NewType("AgentId", str)
ContentHash = NewType("ContentHash", str)
PathKey = NewType("PathKey", str)
StateRoot = str | os.PathLike[str] | None
Group = list[list[str]]
Segment = tuple[str, ...]
Resolve = Callable[[str], Path | None]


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


def session_written(session_id: str, state_root: StateRoot) -> frozenset[PathKey]:
    state = session_state.read_state(session_id, state_root) if session_id else {}
    stored = state.get(STATE_KEY)
    listed = stored if isinstance(stored, dict) else {}
    agents = [agent for agent in listed if isinstance(agent, str)]
    return frozenset(
        key for agent in agents for key in _agent_records(state, STATE_KEY, AgentId(agent))
    )


class OwnWriter(NamedTuple):
    paths: frozenset[PathKey]

    def has_written(self, path: Path) -> bool:
        return path_key(path) in self.paths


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


def _named_target(base: Path, word: str) -> Path | None:
    return base / _bare(word) if _is_named_target(word) else None


def _temp_target(base: Path, known: dict[str, str], word: str) -> Path | None:
    named = _named_target(base, word)
    expanded = literal_directory(word, known=known) if named is None and known else None
    return named if expanded is None else Path(expanded)


def _is_authored(script: Path | None, written: set[PathKey], writer: OwnWriter) -> bool:
    return script is None or path_key(script) in written or writer.has_written(script)


class ScriptRun(NamedTuple):
    scripts: list[Path | None]
    proven: frozenset[PathKey]


class _CommandWrites:
    __slots__ = ("mixed", "proven", "unresolved")

    def __init__(self) -> None:
        self.proven: set[PathKey] = set()
        self.mixed: set[PathKey] = set()
        self.unresolved = False

    def add(self, group: Group, resolve: Resolve) -> frozenset[PathKey]:
        is_program = _is_program_group(group)
        proven: set[PathKey] = set()
        for word, append in (pair for segment in group for pair in _journal_words(segment)):
            if _bare(word).startswith(OPERATOR_MARKS):
                continue
            target = resolve(word)
            if target is None:
                self.unresolved = self.unresolved or not is_program
                continue
            (proven if is_program and not append else self.mixed).add(path_key(target))
        self.proven |= proven
        return frozenset(proven)

    def demote(self, runs: list[ScriptRun], writer: OwnWriter) -> None:
        written = self.proven | self.mixed
        for scripts, proven in runs:
            if any(_is_authored(script, written, writer) for script in scripts):
                self.mixed |= proven

    def outputs(self) -> frozenset[PathKey]:
        return frozenset() if self.unresolved else frozenset(self.proven - self.mixed)


def program_outputs(command: str, base: Path) -> frozenset[PathKey]:
    if DIRECTORY_CHANGE_RE.search(command):
        return frozenset()
    writes = _CommandWrites()
    resolve = partial(_named_target, base)
    for line in command_lines(command):
        for group in _pipeline_groups(line.text):
            writes.add(group, resolve)
    return writes.outputs()


def _landed_pipelines(command: str, cwd: Path) -> list[tuple[str, Path]] | None:
    landed = landed_commands(command, cwd)
    if landed is None or len(landed) != 1:
        return None
    pipelines: list[tuple[str, Path]] = []
    stages: list[str] = []
    for scope in landed[0].scopes:
        if scope.directory is None:
            return None
        stages.extend([scope.text, scope.separator])
        if not scope.separator:
            pipelines.append((" ".join(stages), scope.directory))
            stages = []
    return None if stages else pipelines


def _read_only_payloads(text: str, directory: Path) -> frozenset[Segment]:
    segments = line_segments(text)
    sources = python_sources(text, segments)
    return frozenset(
        tuple(segment) for segment, source in zip(segments, sources, strict=False)
        if source is not None and not source.dynamic
        and is_known_read_only_python(source.text, cwd=str(directory))
    )


def _is_interpreter(segment: list[str]) -> bool:
    verb = _verb(segment)
    return verb in SCRIPT_INTERPRETERS or VERSIONED_PYTHON_RE.fullmatch(verb) is not None


def _has_hidden_writer(group: Group, read_only: frozenset[Segment]) -> bool:
    is_program = _is_program_group(group)
    return any(
        writes_by_verb(segment) or _has_inplace_flag(segment) or _verb(segment) in WIPING_COMMANDS
        or (not is_program and _is_interpreter(segment) and tuple(segment) not in read_only)
        for segment in group
    )


def _is_reshaping(segment: list[str]) -> bool:
    words = [_bare(word) for word in _without_redirects(segment)]
    verb = _basename(words[0]) if words else ""
    return (
        ASSIGNMENT_RE.match(verb) is not None or verb in SHAPE_VERBS
        or (verb == "find" and not FIND_RUNNERS.isdisjoint(words))
        or (verb == "printf" and "-v" in words)
    )


def _has_reshaping_construct(command: str) -> bool:
    texts = [line.text for line in command_lines(command)]
    return (
        SUBSTITUTION_RE.search(command) is not None
        or any(FUNCTION_RE.search(text) or EXPANSION_ASSIGNMENT_RE.search(text) for text in texts)
        or any(_is_reshaping(segment) for segment in line_segments(command))
    )


def _program_file(words: list[str], directory: Path) -> Path | None:
    first = _bare(words[0])
    if _is_interpreter(words):
        script = _bare(words[1]) if len(words) > 1 else "-"
        found = None if script.startswith("-") else str(directory / script)
    else:
        entries = os.environ.get("PATH", "").split(os.pathsep)
        search = os.pathsep.join(entry for entry in entries if entry and Path(entry).is_absolute())
        found = str(directory / first) if "/" in first else shutil.which(first, path=search)
    program = None if found is None else Path(found)
    return program if program is not None and program.is_file() else None


def _is_quiet_stage(segment: list[str], directory: Path) -> bool:
    words = _without_redirects(segment)
    return (
        bool(words) and _payload_command_index(segment) == 0 and _verb(segment) in QUIET_STAGES
        and all(_is_named_target(word) for word in words) and _is_passthrough(segment, directory)
    )


def _has_output_shape(group: Group, directory: Path) -> bool:
    head, *stages = group
    words = _without_redirects(head)
    redirects = (redirect for segment in group for redirect in _redirects(segment))
    return (
        bool(words) and _is_program_group(group) and _payload_command_index(head) == 0
        and all(_is_named_target(word) for word in words)
        and all(map(_is_output_redirect, redirects))
        and all(_is_quiet_stage(stage, directory) for stage in stages)
    )


def _redirects(segment: list[str]) -> Iterator[tuple[str, str]]:
    for position, token in enumerate(segment):
        operator = None if _is_quoted(token) else LEADING_REDIRECT_RE.match(token)
        if operator is None:
            continue
        rest = token[operator.end():]
        word = rest or (segment[position + 1] if position + 1 < len(segment) else "")
        yield operator.group(), _bare(word)


def _is_output_redirect(redirect: tuple[str, str]) -> bool:
    operator, word = redirect
    return (bool(word) and operator in OUTPUT_REDIRECTS) or redirect in DUPLICATED_OUTPUTS


def _producer_inputs(group: Group, directory: Path) -> list[Path | None]:
    words = _without_redirects(group[0])
    program = _program_file(words, directory) if _has_output_shape(group, directory) else None
    operands = (directory / _bare(word) for word in words[1:] if not _bare(word).startswith("-"))
    return [program, *(path for path in operands if path.is_file())]


def temp_program_outputs(
    command: str, cwd: Path, *, writer: OwnWriter | None = None,
) -> frozenset[PathKey]:
    pipelines = None if _has_reshaping_construct(command) else _landed_pipelines(command, cwd)
    if pipelines is None:
        return frozenset()
    known = temp_variables() if is_tmpdir_kept(command_expansions(command, cwd)) else {}
    writes = _CommandWrites()
    runs: list[ScriptRun] = []
    for text, directory in pipelines:
        resolve = partial(_temp_target, directory, known)
        read_only = _read_only_payloads(text, directory)
        for group in _groups(text):
            proven = writes.add(group, resolve)
            runs.append(ScriptRun(_producer_inputs(group, directory) if proven else [], proven))
            writes.unresolved = writes.unresolved or _has_hidden_writer(group, read_only)
    writes.demote(runs, writer or OwnWriter(frozenset()))
    return frozenset(key for key in writes.outputs() if outside_project_temp(key, cwd))


def _groups(text: str) -> Iterator[Group]:
    return (group for line in command_lines(text) for group in _pipeline_groups(line.text))
