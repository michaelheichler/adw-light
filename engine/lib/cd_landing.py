from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

try:
    from .shell_expansion import Expansions
    from .shell_parse import command_expansions, line_segments
    from .shell_syntax import RESERVED_PREFIXES, _basename, _bare, _command_word_index, _tokens, _without_redirects
    from .shell_text import REDIRECT_PARTS_RE, shell_tokens
    from .temp_scope import (DIRECTORY_VERBS, EXPANDING_RE, MAX_DIRECTORY_CANDIDATES, _changes_directory,
                             _searchable, is_tmpdir_kept, mkdir_parents, temp_landing,
                             unmade_parent)
    from .tests_policy import is_test_path, project_root
except ImportError:
    from shell_expansion import Expansions
    from shell_parse import command_expansions, line_segments
    from shell_syntax import RESERVED_PREFIXES, _basename, _bare, _command_word_index, _tokens, _without_redirects
    from shell_text import REDIRECT_PARTS_RE, shell_tokens
    from temp_scope import (DIRECTORY_VERBS, EXPANDING_RE, MAX_DIRECTORY_CANDIDATES, _changes_directory,
                            _searchable, is_tmpdir_kept, mkdir_parents, temp_landing,
                            unmade_parent)
    from tests_policy import is_test_path, project_root

CD_MODES = {"-L": False, "-P": True}
ERREXIT_MODES = {("set", "-e"): True, ("set", "-o", "errexit"): True,
                 ("set", "+e"): False, ("set", "+o", "errexit"): False}
AND_OR = {"&&": True, "||": False}
LIST_ENDS = frozenset({";", "\n", "&", ""})
PIPE_ENDS = frozenset({"|", "|&"})
WRITE_OPERATORS = frozenset({">", ">>", ">|", "<>"})
SEARCH_STARTS = frozenset({".", ".."})
COMPOUND_HEADS = (RESERVED_PREFIXES - {"!"}) | {"case", "esac", "fi", "for", "select", "done", "function", "{", "}"}
CHAIN_LIMIT = 256
UNFOLLOWED_SEPARATORS = frozenset({";;", ";&", "&>"})
WORD_PART_RE = re.compile(r"""'([^']*)'|"((?:\\.|[^"\\])*)"|\\(.)|([^'"\\]+)""", re.DOTALL)
DOUBLE_PART_RE = re.compile(r'\\([$`"\\\n])|([$`])|(\\|[^\\$`]+)', re.DOTALL)
UNQUOTED_EXPANSION_RE = re.compile(r"[*?\[{$`]")


class ShellScope(NamedTuple):
    text: str
    directory: Path | None
    exported_cdpath: str | None
    separator: str = ""
    created: frozenset[Path] = frozenset()


class LandedCommand(NamedTuple):
    text: str
    scopes: tuple[ShellScope, ...]


class Cd(NamedTuple):
    operand: str
    physical: bool


class State(NamedTuple):
    directory: Path
    cdpath: str | None
    exported_cdpath: str | None
    succeeded: bool
    scopes: tuple[ShellScope, ...] = ()
    stack: tuple[Path, ...] = ()
    created: frozenset[Path] = frozenset()
    errexit: bool = False
    deferred: bool = False
    halted: bool = False
    trusts_tmpdir: bool = False
    previous: Path | None = None


class Stage(NamedTuple):
    text: str
    words: list[str]
    separator: str
    missing_test_guard: bool = False
    body: tuple[Stage, ...] | None = None


class LandingStart(NamedTuple):
    directory: Path
    cdpath: str | None


class _RawStage(NamedTuple):
    text: str
    words: list[str]
    separator: str


class _StageOrigin(NamedTuple):
    before: State
    initial: State


class _PipelineStep(NamedTuple):
    stages: list[Stage]
    required: bool | None


class _PipelineRun(NamedTuple):
    initial: State
    cwd: Path
    isolated: bool


class _CommandWords(NamedTuple):
    words: list[str]
    verb_index: int
    verb: str


class _DirectoryCall(NamedTuple):
    verb: str
    operands: list[str]
    prefix: list[str]
    cwd: Path


class _MoveTarget(NamedTuple):
    change: Cd
    cwd: Path
    stack: tuple[Path, ...]
    search: str
    redirects: bool


class _StageScan(NamedTuple):
    frames: list[list[Stage]]
    group: tuple[Stage, ...] | None = None
    start: int = 0
    stage_count: int = 0
    loop_start: int | None = None


class _Placement(NamedTuple):
    base: Path
    cwd: Path
    created: frozenset[Path]


def landed_commands(
    command: str, cwd: Path, start: LandingStart | None = None,
) -> list[LandedCommand] | None:
    directory = (cwd if start is None else start.directory).absolute()
    inherited = os.environ.get("CDPATH", "") if start is None else start.cdpath
    if not any(_tracks_landing(segment) for segment in line_segments(command)):
        scopes = (ShellScope(command, directory, inherited),)
        if start is None:
            return [LandedCommand(command, scopes)]
        rendered = _render(scopes, cwd)
        return None if rendered is None else [LandedCommand(rendered, scopes)]
    stages = _stages(command)
    if stages is None:
        return None
    initial = State(directory, inherited, inherited, succeeded=True,
                    trusts_tmpdir=is_tmpdir_kept(command_expansions(command, cwd)))
    states = _walk(stages, initial, cwd)
    if states is None:
        return None
    commands: dict[LandedCommand, None] = {}
    for state in states:
        rendered = _render(state.scopes, cwd)
        if rendered is None:
            return None
        commands[LandedCommand(rendered, state.scopes)] = None
    return list(commands)


def _stages(command: str) -> list[Stage] | None:
    scan = _StageScan([[]])
    for piece in _separators(command):
        next_scan = _next_scan(scan, command, piece)
        if next_scan is None:
            return None
        scan = next_scan
    return _finished_stages(scan.frames, scan.loop_start)


def _next_scan(scan: _StageScan, command: str, piece: tuple[int, int, str]) -> _StageScan | None:
    left, right, separator = piece
    text = command[scan.start:left] + (command[left:right] if right > left + len(separator) else "")
    words = _tokens(text)
    opens_loop = words[:1] == ["for"]
    if opens_loop and scan.loop_start is not None:
        return None
    loop_start = scan.start if opens_loop else scan.loop_start
    scan = scan._replace(start=right, loop_start=loop_start)
    loop_ended = loop_start is not None and words == ["done"]
    if loop_start is not None and not loop_ended:
        return None if _is_loop_break(separator, words, opens_loop=opens_loop) else scan
    if loop_ended and loop_start is not None:
        text, scan = command[loop_start:left], scan._replace(loop_start=None)
    return _framed_scan(scan, _RawStage(text, words, separator), loop_ended=loop_ended)


def _framed_scan(scan: _StageScan, raw: _RawStage, *, loop_ended: bool) -> _StageScan | None:
    separator = raw.separator
    opens_bad_group = separator == "(" and (raw.words or scan.group is not None)
    if separator in UNFOLLOWED_SEPARATORS or opens_bad_group:
        return None
    if separator == "(":
        scan.frames.append([])
        return scan
    stage_end = "" if separator == ")" else separator
    ended = raw._replace(separator=stage_end)
    stage = Stage(raw.text, [], stage_end) if loop_ended else _stage(ended, scan.group)
    scan = scan._replace(group=None)
    if stage is False:
        return None
    if stage is not None:
        scan.frames[-1].append(stage)
        scan = scan._replace(stage_count=scan.stage_count + 1)
    closes_bad_group = separator == ")" and (len(scan.frames) == 1 or not scan.frames[-1])
    if scan.stage_count > CHAIN_LIMIT or closes_bad_group:
        return None
    return scan._replace(group=tuple(scan.frames.pop())) if separator == ")" else scan


def _is_loop_break(separator: str, words: list[str], *, opens_loop: bool) -> bool:
    return separator in {"(", ")", ""} or (not opens_loop and _tracks_landing(words))


def _finished_stages(frames: list[list[Stage]], loop_start: int | None) -> list[Stage] | None:
    if len(frames) != 1 or loop_start is not None:
        return None
    stages = frames[0]
    if stages and stages[0].separator == "&&" and sum(_changes_directory(stage.words) for stage in stages) == 1:
        stages[0] = stages[0]._replace(missing_test_guard=True)
    return stages


def _stage(raw: _RawStage, group: tuple[Stage, ...] | None) -> Stage | bool | None:
    if group is not None:
        grouped = Stage(raw.text, [], raw.separator, body=group)
        return False if _without_redirects(raw.words) else grouped
    if not raw.words:
        return None
    return False if raw.words[0] in COMPOUND_HEADS else Stage(raw.text, raw.words, raw.separator)


def _tracks_landing(words: list[str]) -> bool:
    return _directory_verb(words)[1] in DIRECTORY_VERBS or any(word.startswith("CDPATH=") for word in words)


def _directory_verb(words: list[str]) -> tuple[int, str]:
    index = _command_word_index(words)
    verb = _bare(words[index]) if index < len(words) else ""
    if verb == "builtin" and index + 1 < len(words) and words[index + 1] in DIRECTORY_VERBS:
        return index + 1, words[index + 1]
    return index, verb


def _separators(command: str) -> Iterator[tuple[int, int, str]]:
    end = 0
    for token in shell_tokens(command):
        match = token.match
        if match is None or match.lastgroup != "separator" or match.start() < end:
            continue
        start = match.start()
        pair = command[start:start + 2]
        separator = pair if pair in AND_OR or pair in {"|&", ";;", ";&", "&>"} else match.group()
        end = max(token.end, start + len(separator))
        yield start, end, separator
    yield len(command), len(command), ""


def _walk(stages: list[Stage], initial: State, cwd: Path) -> set[State] | None:
    states: set[State] | None = {initial}
    start = 0
    for end, stage in enumerate(stages):
        if stage.separator not in LIST_ENDS:
            continue
        states = _list_step(stages[start:end + 1], states or set(), cwd)
        if states is None:
            return None
        start = end + 1
    return states if start == len(stages) else None


def _list_step(chain: list[Stage], states: set[State], cwd: Path) -> set[State] | None:
    updated: set[State] = set()
    for state in states:
        result = _list_outcomes(chain, state, cwd)
        if result is None:
            return None
        updated.update(result)
        if len(updated) > MAX_DIRECTORY_CANDIDATES:
            return None
    return updated


def _list_outcomes(chain: list[Stage], state: State, cwd: Path) -> set[State] | None:
    if state.halted:
        return {state}
    result = _and_or(chain, state, cwd)
    if result is None or chain[-1].separator != "&":
        return result
    return {state._replace(scopes=item.scopes, succeeded=True) for item in result}


def _and_or(chain: list[Stage], initial: State, cwd: Path) -> set[State] | None:
    states: set[State] | None = {initial}
    start = 0
    required = None
    for end, stage in enumerate(chain):
        if stage.separator in PIPE_ENDS:
            continue
        states = _pipeline_step(_PipelineStep(chain[start:end + 1], required), states or set(), cwd)
        if states is None or len(states) > MAX_DIRECTORY_CANDIDATES:
            return None
        start = end + 1
        required = AND_OR.get(stage.separator)
    return states


def _pipeline_step(step: _PipelineStep, states: set[State], cwd: Path) -> set[State] | None:
    reached: set[State] = set()
    for state in states:
        if step.required is not None and state.succeeded != step.required:
            reached.add(state)
            continue
        result = _pipeline(step.stages, state, cwd)
        if result is None:
            return None
        reached.update(result)
    return reached


def _pipeline(stages: list[Stage], initial: State, cwd: Path) -> set[State] | None:
    states: set[State] | None = {initial}
    inverted = stages[0].words[:1] == ["!"]
    run = _PipelineRun(initial, cwd, len(stages) > 1)
    for stage in stages:
        states = _stage_step(stage, states or set(), run)
        if states is None:
            return None
    return {state._replace(succeeded=state.succeeded != inverted) for state in states or set()}


def _stage_step(stage: Stage, states: set[State], run: _PipelineRun) -> set[State] | None:
    reached: set[State] = set()
    for state in states:
        result = _execute(stage, state, run.cwd)
        if result is None:
            return None
        if run.isolated:
            origin = _StageOrigin(state, run.initial)
            result = {_isolated_stage(stage, item, origin) for item in result}
        reached.update(result)
    return reached


def _isolated_stage(stage: Stage, after: State, origin: _StageOrigin) -> State:
    if origin.before.scopes == after.scopes:
        after = _record(after._replace(directory=origin.initial.directory), ":")
    last = after.scopes[-1]._replace(separator=stage.separator if stage.separator in PIPE_ENDS else "")
    return origin.initial._replace(succeeded=after.succeeded, scopes=(*after.scopes[:-1], last))


def _execute(stage: Stage, state: State, cwd: Path) -> set[State] | None:
    if stage.body is not None:
        return _subshell(stage, state, cwd)
    words = _without_redirects(stage.words)
    index, verb = _directory_verb(words)
    prefix = [word for word in words[:index] if word not in {"!", "builtin"}]
    call = _DirectoryCall(verb, words[index + 1:], prefix, cwd)
    if verb in {"cd", "pushd"}:
        return _move(stage, state, call)
    if verb == "popd":
        return _pop(stage, state, call)
    if _changes_directory(stage.words):
        return None
    return _execute_regular(stage, state, _CommandWords(words, index, verb))


def _execute_regular(stage: Stage, state: State, command: _CommandWords) -> set[State]:
    words, index, verb = command
    state = _record(_cdpath_state(state, words, verb), stage.text)
    mode = ERREXIT_MODES.get(tuple(words)) if index == 0 and words == stage.words else None
    if mode is not None:
        return {state._replace(errexit=mode, succeeded=True)}
    directory = None if state.deferred else state.directory
    created = mkdir_parents(words[1:], directory, _literal_word) if index == 0 and verb == "mkdir" else frozenset()
    if verb in {"true", "false", ":"} and words == stage.words:
        return {state._replace(succeeded=verb != "false")}
    return {state._replace(succeeded=True, created=state.created | created), state._replace(succeeded=False)}


def _cdpath_state(state: State, words: list[str], verb: str) -> State:
    if verb == "unset" and "CDPATH" in words[1:]:
        return state._replace(cdpath="", exported_cdpath="")
    if verb and verb != "export":
        return state
    values = [word.partition("=")[2] for word in words if word.startswith("CDPATH=")]
    value = Expansions({}).assigned(values[-1]) if values else state.cdpath
    exported = verb == "export" and (values or "CDPATH" in words[1:])
    inherited = value if exported else state.exported_cdpath
    return state._replace(cdpath=value, exported_cdpath=inherited)


def _subshell(stage: Stage, state: State, cwd: Path) -> set[State] | None:
    reached = _walk(list(stage.body or ()), state, cwd)
    if reached is None:
        return None
    redirects = _cd_redirects(stage.text)
    left = {_left_subshell(inner, state) for inner in reached}
    return {_record(item, f": {redirects}") for item in left} if redirects else left


def _left_subshell(inner: State, outer: State) -> State:
    return inner._replace(
        directory=outer.directory, cdpath=outer.cdpath, exported_cdpath=outer.exported_cdpath,
        stack=outer.stack, errexit=outer.errexit, deferred=outer.deferred, halted=outer.halted,
        previous=outer.previous,
    )


def _pop(stage: Stage, state: State, call: _DirectoryCall) -> set[State] | None:
    prefixed = any("=" not in word and word != "command" for word in call.prefix)
    if call.operands or not state.stack or prefixed:
        return None
    redirects = _cd_redirects(stage.text)
    if redirects:
        state = _record(state, f": {redirects}")
    popped = state._replace(
        directory=state.stack[0], stack=state.stack[1:], succeeded=True, deferred=False,
        previous=state.directory,
    )
    return {popped, state._replace(succeeded=False)} if redirects else {popped}


def _move(stage: Stage, state: State, call: _DirectoryCall) -> set[State] | None:
    if any("=" not in word and word != "command" for word in call.prefix):
        return None
    change = _cd(call.operands, call.verb) or _temp_cd(call.operands, call.verb, state)
    change = change or _previous_cd(call.operands, call.verb, state)
    if change is None:
        return None
    stack = (state.directory, *state.stack) if call.verb == "pushd" else state.stack
    assignments = [word.partition("=")[2] for word in call.prefix if word.startswith("CDPATH=")]
    search = Expansions({}).assigned(assignments[-1]) if assignments else state.cdpath
    if search is None and _uses_cdpath(change.operand):
        return None
    redirects = _cd_redirects(stage.text)
    if redirects:
        state = _record(state, f": {redirects}")
    target = _MoveTarget(change, call.cwd, stack, search or "", bool(redirects))
    return _move_outcomes(stage, state, target)


def _move_outcomes(stage: Stage, state: State, target: _MoveTarget) -> set[State]:
    candidates = _candidates(target.change.operand, state.directory, target.search)
    physical = target.change.physical
    based = (_base(candidate, physical, state.created) for candidate in candidates)
    bases = {base for base in based if base is not None}
    moved = state._replace(
        succeeded=True, stack=target.stack, deferred=False, previous=state.directory,
    )
    outcomes = {moved._replace(directory=base) for base in bases}
    if not bases or target.redirects:
        halt = state.errexit and stage.separator in LIST_ENDS - {"&"} and stage.words[:1] != ["!"]
        outcomes.add(state._replace(succeeded=False, deferred=True, halted=halt))
    if not bases and stage.missing_test_guard:
        missing = _missing_test_bases(candidates, target.cwd)
        outcomes.update(moved._replace(directory=base) for base in missing)
    return outcomes


def _temp_cd(words: list[str], verb: str, state: State) -> Cd | None:
    is_single_cd = verb == "cd" and len(words) == 1 and state.trusts_tmpdir
    landing = temp_landing(words[0], state.directory) if is_single_cd else None
    return None if landing is None else Cd(str(landing), physical=False)


def _previous_cd(words: list[str], verb: str, state: State) -> Cd | None:
    operands, physical = _cd_operands(words, verb)
    returns = verb == "cd" and len(operands) == 1 and _unquoted(operands[0]) == "-"
    return Cd(str(state.previous), physical) if returns and state.previous is not None else None


def _cd_operands(words: list[str], verb: str) -> tuple[list[str], bool]:
    physical = False
    while verb == "cd" and words and words[0] in CD_MODES:
        physical = CD_MODES[words[0]]
        words = words[1:]
    return (words[1:] if words[:1] == ["--"] else words), physical


def _cd(words: list[str], verb: str = "cd") -> Cd | None:
    words, physical = _cd_operands(words, verb)
    if not words:
        return Cd("~", physical) if verb == "cd" else None
    operand = _unquoted(words[0])
    flagged = operand is None or operand.startswith(("-", "+") if verb == "pushd" else "-")
    return None if flagged or len(words) != 1 else Cd(operand, physical)


def _unquoted(word: str) -> str | None:
    pieces: list[str] = []
    cursor = 0
    for match in WORD_PART_RE.finditer(word):
        single, double, escaped, plain = match.groups()
        if match.start() != cursor or plain is not None and UNQUOTED_EXPANSION_RE.search(plain):
            return None
        piece = _double_quoted(double) if double is not None else single if single is not None else plain
        if escaped is not None:
            piece = "" if escaped == "\n" else escaped
        if piece is None:
            return None
        pieces.append(piece)
        cursor = match.end()
    text = "".join(pieces)
    quoted_tilde = text.startswith("~") and not word.startswith("~")
    return None if cursor != len(word) or not text or quoted_tilde else text


def _double_quoted(body: str) -> str | None:
    pieces: list[str] = []
    for match in DOUBLE_PART_RE.finditer(body):
        escaped, expanding, plain = match.groups()
        if expanding is not None:
            return None
        pieces.append(plain if escaped is None else "" if escaped == "\n" else escaped)
    return "".join(pieces)


def _cd_redirects(text: str) -> str:
    return " ".join(
        token.match.group() for token in shell_tokens(text)
        if token.match is not None and token.match.lastgroup in {"redirect", "dup"}
    )


def _missing_test_bases(candidates: list[Path], cwd: Path) -> set[Path]:
    root = project_root(str(cwd))
    return {
        Path(os.path.normpath(path)) for path in candidates
        if not path.exists() and is_test_path(str(_placed(path, cwd) / "adw-placeholder"), root)
    }


def _uses_cdpath(operand: str) -> bool:
    return not Path(os.path.expanduser(operand)).is_absolute() and operand.partition("/")[0] not in SEARCH_STARTS


def _candidates(operand: str, cwd: Path, cdpath: str) -> list[Path]:
    path = Path(os.path.expanduser(operand))
    local = cwd / path
    if not _uses_cdpath(operand):
        return [local]
    return [local, *(cwd / os.path.expanduser(entry) / path for entry in cdpath.split(os.pathsep) if entry)]


def _base(candidate: Path, physical: bool, created: frozenset[Path]) -> Path | None:
    logical = Path(os.path.normpath(candidate))
    if not physical and _searchable(logical):
        return logical
    real = Path(os.path.realpath(candidate))
    if real in created:
        return real if physical else logical
    return real if _searchable(candidate) else None


def _record(state: State, text: str) -> State:
    directory = None if state.deferred else state.directory
    scope = ShellScope(text, directory, state.exported_cdpath, created=state.created)
    return state._replace(scopes=(*state.scopes, scope))


def _render(scopes: tuple[ShellScope, ...], cwd: Path) -> str | None:
    pieces: list[str] = []
    previous = cwd.absolute()
    for scope in scopes:
        if scope.directory is None:
            continue
        directory = _placed(scope.directory, cwd)
        prefix = "" if directory == previous else _cd_prefix(directory)
        if prefix is None:
            return None
        previous = directory
        text = _placed_redirects(scope.text, _Placement(directory, cwd, scope.created))
        if text is None:
            return None
        pieces.extend([prefix, text, f" {scope.separator} " if scope.separator else "\n"])
    return "".join(pieces)


def _cd_prefix(directory: Path) -> str | None:
    quoted = _quoted(directory)
    return None if quoted is None else f"cd {quoted} && "


def _placed(path: Path, cwd: Path) -> Path:
    real = Path(os.path.realpath(path))
    for anchor in (cwd, Path(project_root(str(cwd)))):
        root = Path(os.path.realpath(anchor))
        if real == root or root in real.parents:
            return anchor / real.relative_to(root)
    return real


def _placed_redirects(rest: str, placement: _Placement) -> str | None:
    pieces: list[str] = []
    cursor = 0
    for token in shell_tokens(rest):
        match = token.match
        parts = REDIRECT_PARTS_RE.match(match.group()) if match is not None and match.lastgroup == "redirect" else None
        word = _literal_word(parts[3]) if parts is not None and parts[2] in WRITE_OPERATORS else None
        if word is None or parts is None or match is None or word.startswith(("/", "~")):
            continue
        destination = _placed(placement.base / word, placement.cwd)
        replacement = _redirect_replacement(parts, destination, placement.created)
        if replacement is None:
            return None
        pieces.extend([rest[cursor:match.start()], *replacement])
        cursor = match.end()
    return "".join([*pieces, rest[cursor:]])


def _redirect_replacement(
    parts: re.Match[str], destination: Path, created: frozenset[Path],
) -> list[str] | None:
    if unmade_parent(destination, created):
        return []
    quoted = _quoted(destination)
    return None if quoted is None else [parts[1], parts[2], quoted]


def _literal_word(word: str) -> str | None:
    bare = _unquoted(word)
    return None if bare is None or EXPANDING_RE.search(bare) else bare


def _quoted(path: Path) -> str | None:
    text = str(path)
    return None if "'" in text or "\n" in text else shlex.quote(text)
