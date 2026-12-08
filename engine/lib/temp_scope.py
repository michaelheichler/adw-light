from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path

try:
    from . import config_roots as config_paths
except ImportError:
    import config_roots as config_paths
from typing import NamedTuple

try:
    from . import config as project_config
    from . import git_port
    from .path_policy import anchored, anchored_identity, exited_project, marked_project
    from .shell_expansion import PLAIN_VALUE_RE, Expansions
    from .shell_syntax import (
        _bare, _basename, _command_word_index, _is_literal_token, _segments, _tokens,
        _without_redirects, wrapper_directories,
    )
    from .shell_text import shell_tokens
except ImportError:
    import config as project_config
    import git_port
    from path_policy import anchored, anchored_identity, exited_project, marked_project
    from shell_expansion import PLAIN_VALUE_RE, Expansions
    from shell_syntax import (
        _bare, _basename, _command_word_index, _is_literal_token, _segments, _tokens,
        _without_redirects, wrapper_directories,
    )
    from shell_text import shell_tokens

FIXED_TEMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")
DIRECTORY_VERBS = frozenset({"cd", "pushd", "popd"})
LEADING_CD_SEPARATORS = frozenset({"&&", ";"})
EXPANDING_RE = re.compile(r"[*?\[{\\$`]")
MAX_DIRECTORY_CANDIDATES = 16
OWNER_SCRATCH = "scratch_roots"
TMPDIR_NAME = "TMPDIR"
Directories = tuple[str, ...] | None
Resolve = Callable[[str], "str | None"]


class _Walk(NamedTuple):
    cwd: Path | None
    resolve: Resolve | None
    created: frozenset[Path] = frozenset()


class _WalkPlace(NamedTuple):
    current: Directories
    previous: Directories = None


def _forms(path: Path) -> tuple[Path, ...]:
    lexical = Path(os.path.normpath(path))
    try:
        return lexical, Path(os.path.realpath(lexical))
    except (OSError, RuntimeError, ValueError):
        return (lexical,)


def temp_roots(cwd: str | os.PathLike[str] | None = None) -> tuple[Path, ...]:
    raw = (
        *FIXED_TEMP_ROOTS, tempfile.gettempdir(), os.environ.get("TMPDIR") or "",
        *owner_scratch_roots(cwd),
    )
    return tuple({form for item in raw if item for form in _forms(Path(item))})


def owner_scratch_roots(cwd: str | os.PathLike[str] | None) -> tuple[str, ...]:
    if not cwd or not Path(cwd).is_absolute():
        return ()
    config_path = project_config.project_config_path(cwd)
    try:
        stamp = config_path.stat()
    except OSError:
        return ()
    return _listed_scratch_roots(config_path, (stamp.st_mtime_ns, stamp.st_size))


@lru_cache(maxsize=32)
def _listed_scratch_roots(config_path: Path, _stamp: tuple[int, int]) -> tuple[str, ...]:
    try:
        listed = project_config.load_project_config(config_path).settings.get(OWNER_SCRATCH)
    except (OSError, ValueError, TypeError):
        return ()
    if type(listed) is not list:
        return ()
    project = config_path.parent
    return tuple(
        str(project / Path(root).expanduser()) for root in listed if type(root) is str and root
    )


def _within(path: Path, roots: tuple[Path, ...]) -> bool:
    parts = path.parts
    return any(parts[:len(root.parts)] == root.parts for root in roots)


def cwd_forms(cwd: str | os.PathLike[str]) -> tuple[Path, ...]:
    return _forms(Path(cwd))


def scratch_session(cwd: Path) -> bool:
    directory = cwd.resolve()
    return (
        _within(directory, temp_roots(cwd))
        and exited_project(cwd.absolute()) is None
        and marked_project(directory, all_ancestors=True) is None
        and (not directory.is_dir() or git_port.view().toplevel(directory) is None)
    )


def temp_variables() -> dict[str, str]:
    tmpdir = os.environ.get("TMPDIR", "")
    return {"TMPDIR": tmpdir} if PLAIN_VALUE_RE.fullmatch(tmpdir) else {}


def is_tmpdir_kept(expansions: Expansions) -> bool:
    return expansions.environment and TMPDIR_NAME not in expansions.touched


def temp_landing(word: str, current: Path) -> Path | None:
    directory = literal_directory(word, known=temp_variables())
    if directory is None:
        return None
    landing = Path(os.path.realpath(current / directory))
    return landing if landing.is_dir() and outside_project_temp(landing, current) else None


def literal_directory(
    word: str, home: str | os.PathLike[str] | None = None, *, known: dict[str, str] | None = None,
) -> str | None:
    base = config_paths.home_root(home)
    variables = {"HOME": str(base)} if home is not None else {}
    variables.update(known or {})
    directory = Expansions(variables, environment=False, well_known=False).path(word)
    if directory and word.startswith("~"):
        path = config_paths.home_relative(directory, base)
        expanded = str(path) if path is not None else os.path.expanduser(directory)
        return None if expanded == directory else expanded
    return directory or None


def outside_project_temp(
    path: str | os.PathLike[str],
    cwd: str | os.PathLike[str] | None,
    *,
    roots: tuple[Path, ...] | None = None,
    project: tuple[Path, ...] | None = None,
) -> bool:
    if not cwd or not Path(cwd).is_absolute():
        return False
    forms = _forms(anchored(path, Path(cwd or ".").absolute()))
    roots = temp_roots(cwd) if roots is None else roots
    if not all(_within(form, roots) for form in forms):
        return False
    if project is None:
        project = cwd_forms(cwd)
        if (exited := exited_project(Path(cwd))) is not None and anchored_identity(path, Path(cwd)).is_relative_to(exited):
            return False
    return not any(_within(form, project) for form in forms)


TEMP_ASSIGNMENT = re.compile(r'([a-z][a-z0-9_]*)=(.*)', re.ASCII)
TEMP_SPECIAL_NAMES = frozenset({"aliases", "commands", "fignore", "fpath", "functions", "module_path", "options", "path", "status", "watch"})
TEMP_SUBSTITUTION = re.compile(r'\$\((mktemp[ \t][^\n]*)\)')
TEMP_REFERENCE = re.compile(r'"\$(?:([a-z][a-z0-9_]*)|\{([a-z][a-z0-9_]*)\})((?:/[\w.-]+)*)"', re.ASCII)
TEMP_COMPONENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]*')
TEMP_TEMPLATE = re.compile(r'/[\w./-]+X{3,}', re.ASCII)
TEMP_WORD = re.compile(r'[A-Za-z0-9_.,/][A-Za-z0-9_.,/-]*')
TEMP_TAIL_EXPANSION = re.compile(r"[$\x60'\x22\\*?\[({]")
TMPDIR_DEFAULT = "$" + "{TMPDIR:-/tmp}"


def sealed_temp_tail(command: str, cwd: str | os.PathLike[str] | None) -> str:
    if not cwd or not Path(cwd).is_absolute() or "$(mktemp" not in command:
        return command
    directory = Path(cwd)
    bindings: dict[str, str] = {}
    start = 0
    for end, separator in _temp_statement_ends(command):
        if not _temp_statement(command[start:end].strip(), directory, bindings):
            break
        if separator not in {";", "\n", ""}:
            return command
        start = end + len(separator)
    tail = command[start:]
    return tail if bindings and _sealed_temp_consumer(tail) else command


def _sealed_temp_consumer(tail: str) -> bool:
    return TEMP_TAIL_EXPANSION.search(tail) is None and all(
        not segment or segment[0] in {"git", "bash", "sh"} for segment in _segments(tail)
    )


def _temp_statement_ends(command: str) -> Iterator[tuple[int, str]]:
    for token in shell_tokens(command):
        match = token.match
        if match is not None and match.lastgroup == "separator":
            yield match.start(), match.group()
    yield len(command), ""


def _temp_statement(text: str, cwd: Path, bindings: dict[str, str]) -> bool:
    if (assigned := TEMP_ASSIGNMENT.fullmatch(text)) is not None:
        name, value = assigned.groups()
        if name in TEMP_SPECIAL_NAMES or name in os.environ or name in bindings:
            return False
        known = _temp_reference(value, bindings)
        if known is not None or _fresh_temp_folder(value, cwd):
            bindings[name] = known or ""
            return True
        return False
    if not bindings or not text.startswith(("printf ", "cp ")):
        return False
    match _tokens(text):
        case ["cp", source, destination] if TEMP_WORD.fullmatch(source):
            return _temp_write_path(destination, bindings)
        case ["printf", value, ">" | ">>", destination] if TEMP_WORD.fullmatch(value):
            return _temp_write_path(destination, bindings)
    return False


def _temp_reference(token: str, bindings: dict[str, str]) -> str | None:
    if (match := TEMP_REFERENCE.fullmatch(token)) is None:
        return None
    plain, braced, suffix = match.groups()
    base = bindings.get(plain or braced)
    if base is None or not all(TEMP_COMPONENT.fullmatch(part) for part in suffix.split("/")[1:]):
        return None
    return base + suffix


def _temp_write_path(token: str, bindings: dict[str, str]) -> bool:
    fallback = _temp_reference(token, bindings)
    if not fallback:
        return False
    first = Path("/") / Path(fallback).parts[1]
    return not first.exists() and not first.is_symlink() and not os.access(first.parent, os.W_OK)


def _fresh_temp_folder(value: str, cwd: Path) -> bool:
    call = TEMP_SUBSTITUTION.fullmatch(value[1:-1] if value.startswith('"') and value.endswith('"') else value)
    if call is None:
        return False
    root = next((path for path in (cwd, *cwd.parents) if (path / ".git").exists()), cwd)
    default = os.environ.get("TMPDIR") or "/tmp"
    match _tokens(call[1]):
        case ["mktemp", "-d"] | ["mktemp", "-d", "-t"]:
            folder = Path(default)
        case ["mktemp", "-d", "-t", prefix] if TEMP_COMPONENT.fullmatch(_bare(prefix)):
            folder = Path(default)
        case ["mktemp", "-d", template]:
            folder = _temp_template_parent(template, default)
        case _:
            return False
    return folder is not None and folder.is_absolute() and outside_project_temp(folder / "adw-new-temp", root)


def _temp_template_parent(token: str, default: str) -> Path | None:
    template = _bare(token)
    if token.startswith('"' + TMPDIR_DEFAULT + "/"):
        template = default.rstrip("/") + template[len(TMPDIR_DEFAULT):]
    if not TEMP_TEMPLATE.fullmatch(template) or ".." in Path(template).parts:
        return None
    return Path(template).parent


def leading_directory(command: str) -> str | None:
    lines = command.splitlines()
    tokens = _tokens(lines[0]) if lines else []
    if len(tokens) < 3 or tokens[0] != "cd" or tokens[2] not in LEADING_CD_SEPARATORS or _bare(tokens[1]).startswith("-"):
        return None
    changes = [segment for line in lines for segment in _segments(line) if _changes_directory(segment)]
    return literal_directory(tokens[1], known=temp_variables()) if len(changes) == 1 else None


def trusted_directory(command: str, cwd: str | os.PathLike[str] | None) -> str | None:
    directory = leading_directory(command)
    if directory is None or _tokens(command.splitlines()[0])[2] != "&&":
        return None
    absolute = anchored(directory, Path(cwd or ".").absolute())
    return directory if absolute.is_dir() and os.access(absolute, os.X_OK) else None


def logical_directory(directory: str, cwd: Path) -> Path | None:
    operand = Path(directory)
    if ".." in operand.parts:
        return None
    path = cwd / operand
    if any(part.is_symlink() for part in (path, *path.parents)):
        return None
    return Path(os.path.normpath(path))


def command_targets(path: str, command: str, cwd: str | os.PathLike[str] | None) -> list[str]:
    directory = leading_directory(command)
    if directory is None or path.startswith("~") or Path(path).is_absolute():
        return [path]
    joined = os.path.join(directory, path)
    return [joined] if trusted_directory(command, cwd) else [joined, path]


def scratch_target(path: str, command: str, cwd: str | os.PathLike[str] | None) -> bool:
    if not _plain_path(path) or path.startswith("~"):
        return False
    if Path(path).is_absolute():
        return outside_project_temp(path, cwd)
    directory = trusted_directory(command, cwd)
    return directory is not None and outside_project_temp(anchored(directory, Path(cwd or ".").absolute()) / path, cwd)


def segment_directories(segments: list[list[str]], start: Directories, resolve: Resolve | None = None) -> list[Directories]:
    return _walked_directories(segments, start, _Walk(None, resolve))


def landing_directories(
    segments: list[list[str]], cwd: str | os.PathLike[str] | None, resolve: Resolve | None = None,
    *, created: frozenset[Path] = frozenset(),
) -> list[Directories]:
    return _walked_directories(segments, (".",), _Walk(Path(cwd or ".").absolute(), resolve, created))


def joined_paths(paths: list[str], folders: Directories) -> list[str]:
    anchored = [path for path in paths if path.startswith("~") or os.path.isabs(path)]
    relative = [path for path in paths if path not in anchored]
    return anchored + [os.path.normpath(os.path.join(folder, path)) for path in relative for folder in folders or ()]


def wrapped_directories(
    segment: list[str], folders: Directories, resolve: Resolve | None = None,
) -> Directories:
    for word in wrapper_directories(segment):
        target = None if word is None else _operand_folder(word, resolve)
        if target is None or folders is None:
            return None
        folders = tuple(sorted({os.path.normpath(Path(folder) / target) for folder in folders}))
    return folders


def _walked_directories(segments: list[list[str]], start: Directories, walk: _Walk) -> list[Directories]:
    place = _WalkPlace(start)
    found: list[Directories] = []
    for segment in segments:
        found.append(place.current)
        place = _next_walk_place(segment, place, walk)
    return found


def _next_walk_place(segment: list[str], place: _WalkPlace, walk: _Walk) -> _WalkPlace:
    if _is_previous_directory_cd(segment):
        return _WalkPlace(place.previous, place.current)
    reached = _after_directory_change(segment, place.current, walk)
    if not _changes_directory(segment):
        return place._replace(current=reached)
    current = place.current
    known = reached is not None and current is not None
    certain = known and (reached == current or not set(current or ()) & set(reached or ()))
    return _WalkPlace(reached, current if certain else None)


def _is_previous_directory_cd(segment: list[str]) -> bool:
    words = [_bare(word) for word in _without_redirects(segment)]
    index = _command_word_index(words)
    if index >= len(words) or _basename(words[index]) != "cd":
        return False
    operands = words[index + 1:]
    while operands[:1] in (["-L"], ["-P"]):
        operands = operands[1:]
    return operands in (["-"], ["--", "-"])


def _after_directory_change(segment: list[str], current: Directories, walk: _Walk) -> Directories:
    segment = _without_redirects(segment)
    index = _command_word_index(segment)
    if index < len(segment) and _bare(segment[index]) == "builtin":
        return None
    if current is None or not _changes_directory(segment):
        return current
    target = _cd_target(segment[index:], walk.resolve)
    if target is None:
        return None
    moved = {os.path.normpath(os.path.join(folder, target)) for folder in current}
    landed = walk.cwd is not None and all(_landable(walk.cwd / folder, walk.created) for folder in moved)
    kept = set() if landed else set(current)
    reached = tuple(sorted(kept | moved))
    return reached if len(reached) <= MAX_DIRECTORY_CANDIDATES else None


def _searchable(folder: Path) -> bool:
    return folder.is_dir() and os.access(folder, os.X_OK)


def _landable(path: Path, created: frozenset[Path]) -> bool:
    return _searchable(path) or bool(created and path.resolve() in created)


def mkdir_parents(words: list[str], cwd: Path | None, resolve: Resolve) -> frozenset[Path]:
    if not words or words[0] not in {"-p", "--parents"}:
        return frozenset()
    operands = words[2:] if words[1:2] == ["--"] else words[1:]
    created: set[Path] = set()
    for literal in map(resolve, operands):
        if literal is None or literal.startswith("-"):
            return frozenset()
        path = Path(os.path.expanduser(literal))
        if ".." in path.parts or cwd is None and not path.is_absolute():
            return frozenset()
        path = Path(os.path.realpath((cwd or Path("/")) / path))
        created.update(folder for folder in (path, *path.parents) if not folder.exists())
    return frozenset(created)


def unmade_parent(path: Path, created: frozenset[Path]) -> bool:
    if not created:
        return False
    parent = path.parent.resolve()
    return parent not in created and not parent.exists() and any(folder in created for folder in parent.parents)


def _cd_target(words: list[str], resolve: Resolve | None) -> str | None:
    operands = [word for word in words[1:] if not _bare(word).startswith("-")]
    verb = _basename(words[0])
    if verb == "pushd":
        pushed = [word for word in words[1:] if word != "--"]
        if len(pushed) != 1 or _bare(pushed[0]).startswith(("-", "+")):
            return None
    elif verb != "cd" or len(operands) > 1 or "-" in map(_bare, words[1:]):
        return None
    if not operands:
        return str(config_paths.home_root())
    return _operand_folder(operands[0], resolve)


def _operand_folder(word: str, resolve: Resolve | None) -> str | None:
    folder = resolve(word) if resolve is not None else (_bare(word) if _plain_path(word) else None)
    return None if folder is None else os.path.expanduser(os.fspath(folder))


def _plain_path(token: str) -> bool:
    bare = _bare(token)
    return bool(bare) and not bare.startswith("-") and _is_literal_token(token) and not EXPANDING_RE.search(bare)


def _changes_directory(segment: list[str]) -> bool:
    index = _command_word_index(segment)
    return index < len(segment) and _basename(segment[index]) in DIRECTORY_VERBS
