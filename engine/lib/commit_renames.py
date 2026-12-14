from __future__ import annotations

import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

try:
    from . import (
        baseline,
        file_kinds,
        fixture_prose,
        git_port,
        markup,
        protected,
        test_units,
        tests_policy,
    )
    from .commit_git_resolution import GitCall
    from .commit_index_source import INDEX_WRITERS, commit_reads_worktree
    from .git_errors import GitPortError
    from .language_policy import Kind
    from .scan_input import is_binary_content
except ImportError:
    import baseline
    import file_kinds
    import fixture_prose
    import git_port
    import markup
    import protected
    import test_units
    import tests_policy
    from commit_git_resolution import GitCall
    from commit_index_source import INDEX_WRITERS, commit_reads_worktree
    from git_errors import GitPortError
    from language_policy import Kind
    from scan_input import is_binary_content


@dataclass(frozen=True, slots=True)
class _RenameContext:
    git_view: git_port.GitView
    repo: Path
    base_revision: str
    blobs: Mapping[str, bytes]
    index_paths: frozenset[str]
    cfg: dict
    overrides: Mapping[str, str]
    until: float | None = None
    revision_cache: dict[tuple[str, str], str | None] | None = None


def _is_amend(args: Sequence[str]) -> bool:
    for arg in args:
        if arg == "--":
            break
        if arg.startswith("--am") and "--amend".startswith(arg):
            return True
    return False


def _has_prior_index_writer(repo: Path, previous: Sequence[GitCall]) -> bool:
    for earlier in previous:
        if earlier.verb not in INDEX_WRITERS:
            continue
        if earlier.repo() in (None, repo):
            return True
    return False


def _is_eligible_commit(
    repo: Path,
    call: GitCall,
    previous: Sequence[GitCall],
    blobs: Mapping[str, bytes],
    parents: Sequence[str],
) -> bool:
    if not blobs or len(parents) != 1 or not any(tests_policy.is_test_path(path) for path in blobs):
        return False
    base_revision = parents[0]
    if not base_revision or base_revision.startswith("-") or _is_amend(call.args):
        return False
    has_override = (
        call.index_only
        or call.index_file is not None
        or bool(os.environ.get("GIT_INDEX_FILE"))
    )
    if has_override or commit_reads_worktree(call.args):
        return False
    return not _has_prior_index_writer(repo, previous)


def _is_safe_repo_path(path: str) -> bool:
    if not path or path.startswith("-") or "\\" in path:
        return False
    parsed = PurePosixPath(path)
    return not parsed.is_absolute() and ".." not in parsed.parts


def _staged_renames(
    git_view: git_port.GitView,
    repo: Path,
    revision: str,
    until: float | None,
) -> dict[str, str] | None:
    if until is None:
        return git_view.staged_renames(repo, revision)
    return git_view.staged_renames(repo, revision, until=until)


def _staged_index_paths(
    git_view: git_port.GitView,
    repo: Path,
    until: float | None,
) -> frozenset[str] | None:
    try:
        listed = (
            git_view.index_paths(repo)
            if until is None
            else git_view.index_paths(repo, until=until)
        )
    except GitPortError:
        return None
    return None if listed is None else frozenset(listed)


def _head_bytes(
    git_view: git_port.GitView,
    repo: Path,
    path: str,
    until: float | None,
) -> bytes | None:
    if until is None:
        return git_view.head_bytes(repo, path)
    return git_view.head_bytes(repo, path, until=until)


def _head_text(
    git_view: git_port.GitView,
    repo: Path,
    path: str,
    revision: str,
    until: float | None,
) -> str | None:
    if until is None:
        return git_view.head_text(repo, path, revision)
    return git_view.head_text(repo, path, revision, until=until)


def _read_base_text(context: _RenameContext, old_path: str) -> str | None:
    if context.base_revision == "HEAD":
        old_raw = _head_bytes(context.git_view, context.repo, old_path, context.until)
        if not old_raw or is_binary_content(old_path, old_raw):
            return None
        old_text = old_raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    else:
        old_text = _head_text(
            context.git_view, context.repo, old_path, context.base_revision, context.until,
        )
    if not old_text or is_binary_content(old_path, old_text):
        return None
    if context.revision_cache is not None:
        context.revision_cache[(context.base_revision, old_path)] = old_text
    return old_text


def _is_unowned_shebang(path: str, text: str, overrides: Mapping[str, str]) -> bool:
    return text.startswith("#!") and file_kinds.owner_resolution(path, overrides) is None


def _has_same_kind(
    context: _RenameContext,
    old_path: str,
    old_text: str,
    new_path: str,
    new_text: str,
) -> bool:
    old_res = file_kinds.file_resolution(old_path, old_text, context.overrides)
    new_res = file_kinds.file_resolution(new_path, new_text, context.overrides)
    certain_same = (
        old_res.certain
        and new_res.certain
        and old_res.kind not in {Kind.UNKNOWN, Kind.OBSERVE}
        and old_res.kind == new_res.kind
        and old_res.language == new_res.language
    )
    if not certain_same:
        return False
    same_shebang = _is_unowned_shebang(old_path, old_text, context.overrides) == (
        _is_unowned_shebang(new_path, new_text, context.overrides)
    )
    same_tags = file_kinds.has_tag_regions(old_path, old_text) == (
        file_kinds.has_tag_regions(new_path, new_text)
    )
    same_jsonl = markup.is_json_lines(old_text) == markup.is_json_lines(new_text)
    return same_shebang and same_tags and (
        same_jsonl if PurePosixPath(old_path.lower()).suffix == ".jsonl" else True
    )


def _has_protected_path(repo: Path, cfg: dict, path: str, content: str) -> bool:
    return bool(protected.path_findings(str(repo / path), cfg, cwd=repo, content=content))


def _matches_staged_blob(context: _RenameContext, new_path: str, new_raw: bytes) -> bool:
    try:
        staged_raw = (
            context.git_view.index_bytes(context.repo, new_path)
            if context.until is None
            else context.git_view.index_bytes(context.repo, new_path, until=context.until)
        )
    except GitPortError:
        return False
    return staged_raw == new_raw


def _has_matching_test_paths(context: _RenameContext, old_path: str, new_path: str) -> bool:
    safe_distinct = (
        _is_safe_repo_path(old_path)
        and _is_safe_repo_path(new_path)
        and old_path != new_path
        and new_path in context.blobs
        and new_path in context.index_paths
        and old_path not in context.index_paths
    )
    matching_policy = (
        tests_policy.is_test_path(old_path)
        and tests_policy.is_test_path(new_path)
        and tests_policy.in_fixture_dir(old_path) == tests_policy.in_fixture_dir(new_path)
        and fixture_prose.is_owner_fixture(context.cfg, old_path)
        == fixture_prose.is_owner_fixture(context.cfg, new_path)
        and not markup.is_config(old_path)
        and not markup.is_config(new_path)
        and test_units.language_of(old_path) == test_units.language_of(new_path)
    )
    return safe_distinct and matching_policy


def _is_verified_test_rename(context: _RenameContext, old_path: str, new_path: str) -> bool:
    baseline.remaining(context.until)
    if not _has_matching_test_paths(context, old_path, new_path):
        return False
    new_raw = context.blobs[new_path]
    if (
        not new_raw
        or is_binary_content(new_path, new_raw)
        or not _matches_staged_blob(context, new_path, new_raw)
    ):
        return False
    new_base = _head_text(
        context.git_view, context.repo, new_path, context.base_revision, context.until,
    )
    if context.revision_cache is not None:
        context.revision_cache[(context.base_revision, new_path)] = new_base
    if new_base is not None:
        return False
    old_text = _read_base_text(context, old_path)
    if old_text is None:
        return False
    new_text = new_raw.decode("utf-8", errors="replace")
    if not _has_same_kind(context, old_path, old_text, new_path, new_text):
        return False
    old_protected = _has_protected_path(context.repo, context.cfg, old_path, old_text)
    new_protected = _has_protected_path(context.repo, context.cfg, new_path, new_text)
    return not old_protected and not new_protected


def _verified_renames(
    context: _RenameContext, raw_renames: Mapping[str, str],
) -> dict[str, str]:
    source_counts = Counter(raw_renames.values())
    verified: dict[str, str] = {}
    for new_path, old_path in raw_renames.items():
        baseline.remaining(context.until)
        if (
            source_counts[old_path] == 1
            and old_path not in raw_renames
            and _is_verified_test_rename(context, old_path, new_path)
        ):
            verified[new_path] = old_path
    return verified


def staged_test_renames(
    repo: Path,
    call: GitCall,
    previous: Sequence[GitCall],
    cfg: dict,
    blobs: Mapping[str, bytes],
    parents: Sequence[str],
    *,
    until: float | None = None,
    revision_cache: dict[tuple[str, str], str | None] | None = None,
) -> dict[str, str]:
    eligible = baseline.baseline_mode(cfg) != "none" and _is_eligible_commit(
        repo, call, previous, blobs, parents,
    )
    if not eligible:
        return {}
    baseline.remaining(until)
    git_view = git_port.view()
    raw_renames = _staged_renames(git_view, repo, parents[0], until)
    index_paths = None if not raw_renames else _staged_index_paths(git_view, repo, until)
    if not raw_renames or index_paths is None:
        baseline.remaining(until)
        return {}
    context = _RenameContext(
        git_view=git_view,
        repo=repo,
        base_revision=parents[0],
        blobs=blobs,
        index_paths=index_paths,
        cfg=cfg,
        overrides=file_kinds.language_overrides(cfg),
        until=until,
        revision_cache=revision_cache,
    )
    verified = _verified_renames(context, raw_renames)
    baseline.remaining(until)
    return verified
