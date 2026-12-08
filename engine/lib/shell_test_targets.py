from __future__ import annotations

import os
import re
from pathlib import Path, PurePath
from typing import NamedTuple

try:
    from .archive_commands import STDIN
    from .archive_members import ArchiveRead, landed_paths
    from .folder_trees import recursive_operands, scratch_tree_directory
    from .git_globs import removed_paths, tree_paths
    from .incoming_paths import missing_stash
    from .opaque_write import PythonSource, python_sources, python_writes
    from .payloads import resolved_path
    from .shell_expansion import Expansions, Tree
    from .shell_parse import _bare, _basename, _command_word_index, command_expansions, line_segments
    from .shell_syntax import _without_redirects
    from .temp_scope import (
        Directories, Resolve, _changes_directory, joined_paths, landing_directories,
        segment_directories, wrapped_directories,
    )
    from .test_units import language_of
    from .tests_policy import (
        is_test_path, outside_project, project_root, temp_scratch_repo, untracked_scratch,
    )
    from .write_targets import (
        GatedTargets, GitLookup, _git_base, gated_test_targets, mutation_targets, unknown_targets,
    )
except ImportError:
    from archive_commands import STDIN
    from archive_members import ArchiveRead, landed_paths
    from folder_trees import recursive_operands, scratch_tree_directory
    from git_globs import removed_paths, tree_paths
    from incoming_paths import missing_stash
    from opaque_write import PythonSource, python_sources, python_writes
    from payloads import resolved_path
    from shell_expansion import Expansions, Tree
    from shell_parse import _bare, _basename, _command_word_index, command_expansions, line_segments
    from shell_syntax import _without_redirects
    from temp_scope import (
        Directories, Resolve, _changes_directory, joined_paths, landing_directories,
        segment_directories, wrapped_directories,
    )
    from test_units import language_of
    from tests_policy import (
        is_test_path, outside_project, project_root, temp_scratch_repo, untracked_scratch,
    )
    from write_targets import (
        GatedTargets, GitLookup, _git_base, gated_test_targets, mutation_targets, unknown_targets,
    )

OUTER_START: tuple[str, ...] = (".",)
MAX_JUDGED_FILES = 2_000
REMOVE_VERBS = frozenset({"rm", "unlink"})
GIT_KEEPING_FLAGS = frozenset({"--cached", "-n", "--dry-run"})
RM_LONG_OPTIONS = ("cached", "dry-run", "force", "quiet", "ignore-unmatch", "sparse", "pathspec-from-file", "pathspec-file-nul")
RM_SHORT_LETTERS = frozenset("fnqr")
RM_KEEPING = ("cached", "dry-run")
PATHSPEC_FILE_FLAG = "--pathspec-from-file"
PYTHON_RELATIVE = "./"
SKIPPED_ARCHIVE = ""
SHELL_EXPANSION_RE = re.compile(r"[$`]")


class Scope(NamedTuple):
    cwd: Path
    directories: Directories
    outer: bool
    created: frozenset[Path] = frozenset()


class GateOptions(NamedTuple):
    landed: bool = False
    staged: set[str] | None = None
    unnamed: set[str] | None = None


DEFAULT_GATE_OPTIONS = GateOptions()


class _SegmentLayout(NamedTuple):
    segments: list[list[str]]
    places: list[Directories]
    resolve: Resolve | None = None


class _SegmentScan(NamedTuple):
    segment: list[str]
    expansions: Expansions
    folders: Directories
    cwd: Path


def reachable_directories(command: str, cwd: Path) -> Directories:
    found = segment_directories(line_segments(command), OUTER_START, command_expansions(command, cwd).path)
    if None in found:
        return None
    return tuple(sorted({folder for folders in found if folders for folder in folders}))


def gated_paths(
    command: str, scope: Scope, options: GateOptions = DEFAULT_GATE_OPTIONS,
) -> list[str]:
    expansions, layout = _gate_layout(command, scope, options)
    segments = layout.segments
    rows = _segment_rows(command, layout, options.unnamed)
    paths: list[str] = []
    for position, (segment, folders, from_python) in enumerate(rows):
        gated = gated_test_targets(segment, expansions)
        if gated.unresolved and options.unnamed is not None:
            options.unnamed.add(command)
        lookups = scope.outer and all(map(_changes_directory, segments[:position]))
        indexed = gated._replace(indexable=gated.indexable and lookups)
        segment_scan = _SegmentScan(segment, expansions, folders, scope.cwd)
        named = _segment_paths(segment_scan, gated) + from_python
        named.extend(_lookup_paths(indexed, folders, scope.cwd) or ())
        if options.staged is not None and _index_only_git(segment):
            options.staged.update(named)
        else:
            paths.extend(named)
        paths.extend(_side_paths(segment_scan, gated))
    return list(dict.fromkeys(paths))


def _gate_layout(
    command: str, scope: Scope, options: GateOptions,
) -> tuple[Expansions, _SegmentLayout]:
    expansions, segments = command_expansions(command, scope.cwd), line_segments(command)
    resolve = expansions.path
    starts = (
        landing_directories(segments, scope.cwd, resolve, created=scope.created) if options.landed
        else segment_directories(segments, scope.directories, resolve)
    )
    return expansions, _SegmentLayout(segments, starts, resolve)


def _side_paths(scan: _SegmentScan, gated: GatedTargets) -> list[str]:
    trees = [] if _scratch_tree(scan) else (_tree_tests(scan.expansions.tree(scan.segment)) or [])
    return [*trees, *(_archive_paths(gated.archive, scan.folders, scan.cwd) or ())]


def python_payload_paths(command: str, cwd: Path) -> list[str]:
    segments = line_segments(command)
    resolve = command_expansions(command, cwd).path
    places = landing_directories(segments, cwd, resolve)
    rows = _segment_rows(command, _SegmentLayout(segments, places, resolve), None)
    return list(dict.fromkeys(path for _segment, _folders, written in rows for path in written))


def _segment_rows(
    command: str, layout: _SegmentLayout, unnamed: set[str] | None,
) -> list[tuple[list[str], Directories, list[str]]]:
    sources = python_sources(command, layout.segments)
    placed = zip(layout.segments, layout.places, strict=False)
    wrapped = [wrapped_directories(segment, place, layout.resolve) for segment, place in placed]
    placed_sources = zip(sources, wrapped, strict=False)
    found = [_python_targets(source, folders) for source, folders in placed_sources]
    if unnamed is not None and any(unplaced for _paths, unplaced in found):
        unnamed.add(command)
    paths = [written for written, _unplaced in found]
    moves = zip(layout.places, wrapped, strict=False)
    folders = [_joined_folders(place, moved) for place, moved in moves]
    return list(zip(layout.segments, folders, paths, strict=False))


def _joined_folders(place: Directories, moved: Directories) -> Directories:
    if place is None or moved is None:
        return place
    return place if moved == place else tuple(sorted({*place, *moved}))


def _python_targets(source: PythonSource | None, folders: Directories) -> tuple[list[str], bool]:
    if source is None:
        return [], False
    found = python_writes(source.text)
    written = [write.path for write in found.writes if not write.creates_directory]
    literal = [path for path in written if not (source.dynamic and SHELL_EXPANSION_RE.search(path))]
    placed = [PYTHON_RELATIVE + path if path.startswith("~") else path for path in literal]
    relative = [path for path in placed if not PurePath(path).is_absolute()]
    lost = folders is None and bool(relative)
    unplaced = found.unresolved or len(placed) < len(written) or lost
    return joined_paths(placed, folders), unplaced


def _segment_paths(scan: _SegmentScan, gated: GatedTargets) -> list[str]:
    segment, expansions, folders, cwd = scan
    if not folders or folders == OUTER_START:
        return joined_paths([*gated.paths, *mutation_targets(segment, expansions)], folders)
    paths = []
    for folder in folders:
        local = expansions._replace(cwd=str(cwd / folder))
        paths.extend(joined_paths([*gated_test_targets(segment, local).paths, *mutation_targets(segment, local)], (folder,)))
    return paths


def _scratch_directory(directory: str, cwd: Path) -> bool:
    return outside_project(directory, str(cwd)) or temp_scratch_repo(directory, str(cwd))


def _archive_paths(read: ArchiveRead | None, folders: Directories, cwd: Path) -> list[str] | None:
    if read is None:
        return []
    if folders is None:
        return None
    found: list[str] = []
    for folder in folders:
        landed = None if read.source == STDIN else landed_paths(read, cwd / folder)
        if landed is not None:
            found.extend(os.path.normpath(os.path.join(folder, path)) for path in landed)
            continue
        named = _unlanded_archive_path(read, folder, cwd)
        if named is None:
            return found or None
        if named != SKIPPED_ARCHIVE:
            found.append(named)
    return found


def _unlanded_archive_path(read: ArchiveRead, folder: str, cwd: Path) -> str | None:
    destination = str(cwd / folder / read.directory)
    in_scratch = _scratch_directory(destination, cwd)
    if in_scratch or untracked_scratch(destination, project_root(str(cwd))):
        return SKIPPED_ARCHIVE
    named = os.path.normpath(os.path.join(folder, read.directory))
    return named if is_test_path(named, str(cwd)) else None


def _scratch_tree(scan: _SegmentScan) -> bool:
    segment, expansions, folders, cwd = scan
    paths = [expansions.path(raw) for raw, _follow in recursive_operands(segment)]
    if not paths or folders is None or any(path is None for path in paths):
        return False
    return all(scratch_tree_directory(cwd / folder / str(path), cwd) for path in paths for folder in folders)


def _tree_tests(tree: Tree | None) -> list[str] | None:
    candidates = [] if tree is None else [path for path in tree.files if is_test_path(path) or language_of(path)]
    return candidates if len(candidates) <= MAX_JUDGED_FILES else None


def _lookup_paths(gated: GatedTargets, folders: Directories, cwd: Path) -> list[str] | None:
    lookup = gated.lookup
    if lookup is None:
        return []
    if folders is None or not gated.indexable:
        literal = [os.path.join(lookup.base, path) for path in lookup.pathspecs]
        named_files = folders is not None and all(_names_a_file(path, folders, cwd) for path in literal)
        return [] if not lookup.strict or named_files else None
    found: list[str] = []
    for folder in folders:
        listed = _listed(lookup, cwd / folder / lookup.base)
        if listed is None:
            return None if lookup.strict else found
        found.extend(os.path.normpath(os.path.join(folder, lookup.base, path)) for path in listed)
    return found


def _listed(lookup: GitLookup, directory: Path) -> list[str] | None:
    if lookup.tree is None:
        return removed_paths(lookup.pathspecs, directory)
    sourced = tree_paths(lookup.tree, lookup.pathspecs, directory)
    if lookup.tree != "stash@{0}":
        return sourced
    current = removed_paths(lookup.pathspecs, directory)
    if sourced is None and missing_stash(directory):
        return current
    return None if sourced is None or current is None else [*sourced, *current]


def _names_a_file(path: str, folders: tuple[str, ...], cwd: Path) -> bool:
    candidates = [cwd / folder / path for folder in folders]
    return any(map(Path.is_file, candidates)) and not any(map(Path.is_dir, candidates))


def removal_targets(command: str, cwd: Path) -> frozenset[Path]:
    expansions = command_expansions(command, cwd)
    named: list[str] = []
    for segment in line_segments(command):
        paths = _removal_paths(segment, expansions)
        if not paths:
            return frozenset()
        named.extend(paths)
    return frozenset(resolved_path(path, cwd) for path in named)


def only_files(removed: frozenset[Path]) -> frozenset[Path]:
    return removed if removed and all(map(Path.is_file, removed)) else frozenset()


def _removal_paths(segment: list[str], expansions: Expansions) -> list[str] | None:
    if _without_redirects(segment) != segment or expansions.calls(segment) is not None:
        return None
    index = _command_word_index(segment)
    verb = _basename(segment[index]) if index < len(segment) else ""
    if verb in REMOVE_VERBS:
        return None if unknown_targets(segment, expansions) else mutation_targets(segment, expansions)
    words = segment[index + 1:]
    _, position = _git_base(words)
    if verb != "git" or words[position:position + 1] != ["rm"] or _keeps_files(words[position + 1:]):
        return None
    gated = gated_test_targets(segment, expansions)
    return None if gated.unresolved else list(gated.paths)


def _index_only_git(segment: list[str]) -> bool:
    index = _command_word_index(segment)
    if _without_redirects(segment) != segment or index >= len(segment) or _basename(segment[index]) != "git":
        return False
    words = [_bare(word) for word in segment[index + 1:]]
    _, position = _git_base(words)
    rest = words[position + 1:]
    options = [word for word in (rest[:rest.index("--")] if "--" in rest else rest) if word.startswith("-") and word != "-"]
    verb = words[position] if position < len(words) else ""
    if verb == "read-tree":
        return not any("u" in word[1:] for word in options if not word.startswith("--"))
    if verb == "write-tree":
        return True
    state: dict[str, bool] = dict.fromkeys(RM_KEEPING, False)
    return verb == "rm" and all(_rm_option(word, state) for word in options) and any(state.values())


def _rm_option(word: str, state: dict[str, bool]) -> bool:
    if not word.startswith("--"):
        state["dry-run"] = state["dry-run"] or "n" in word
        return set(word[1:]) <= RM_SHORT_LETTERS
    name = word[2:].partition("=")[0]
    stem = name.removeprefix("no-")
    exact = [option for option in RM_LONG_OPTIONS if option == stem]
    matches = exact or [option for option in RM_LONG_OPTIONS if stem and option.startswith(stem)]
    if len(matches) != 1:
        return False
    if matches[0] in state:
        state[matches[0]] = stem == name
    return True


def _keeps_files(words: list[str]) -> bool:
    return any(word in GIT_KEEPING_FLAGS or word.startswith(PATHSPEC_FILE_FLAG) for word in words)
