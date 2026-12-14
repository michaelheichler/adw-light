from __future__ import annotations

import difflib
import hashlib
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from typing import NamedTuple

REGULAR_FILE_MODES = frozenset({"100644", "100755"})
EMPTY_BLOB_OIDS = frozenset({
    "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813",
})
RAW_HEADER_FIELDS = 5
MIN_RENAME_STATUS_LENGTH = 2
MIN_RENAME_SIMILARITY = 0.5
MAX_INEXACT_PAIRS = 4096
SIMILARITY_SIZE_RATIO = 2


class _RawRename(NamedTuple):
    old_path: str
    new_path: str
    old_mode: str
    new_mode: str
    old_oid: str
    new_oid: str


class _RawDiffSummary(NamedTuple):
    renames: list[_RawRename]
    deleted_oid_counts: Counter[str]
    added_oid_counts: Counter[str]
    added_only_oids: set[str]
    deleted_only_oids: set[str]
    non_rename_paths: set[str]


def _parse_raw_header(entry_header: bytes) -> tuple[str, str, str, str, str] | None:
    if not entry_header.startswith(b":"):
        return None
    try:
        parts = entry_header[1:].decode("ascii").split()
    except UnicodeDecodeError:
        return None
    if len(parts) != RAW_HEADER_FIELDS:
        return None
    return parts[0], parts[1], parts[2], parts[3], parts[4]


def _is_rename_status(status: str) -> bool:
    return len(status) >= MIN_RENAME_STATUS_LENGTH and status[0] == "R" and status[1:].isdigit()


def _record_paired_entry(
    summary: _RawDiffSummary,
    header: tuple[str, str, str, str, str],
    old_path: str,
    new_path: str,
) -> None:
    old_mode, new_mode, old_oid, new_oid, status = header
    if _is_rename_status(status):
        summary.renames.append(
            _RawRename(old_path, new_path, old_mode, new_mode, old_oid, new_oid),
        )
        summary.deleted_oid_counts[old_oid] += 1
        summary.added_oid_counts[new_oid] += 1
        return
    summary.added_oid_counts[new_oid] += 1
    summary.added_only_oids.add(new_oid)
    summary.non_rename_paths.update((old_path, new_path))


def _record_single_entry(
    summary: _RawDiffSummary,
    header: tuple[str, str, str, str, str],
    changed_path: str,
) -> None:
    _old_mode, _new_mode, old_oid, new_oid, status = header
    summary.non_rename_paths.add(changed_path)
    if status == "A":
        summary.added_oid_counts[new_oid] += 1
        summary.added_only_oids.add(new_oid)
    elif status == "D":
        summary.deleted_oid_counts[old_oid] += 1
        summary.deleted_only_oids.add(old_oid)


def _collect_raw_diff(raw_output: bytes) -> _RawDiffSummary | None:
    if not raw_output:
        return _RawDiffSummary([], Counter(), Counter(), set(), set(), set())
    trimmed = raw_output[:-1] if raw_output.endswith(b"\0") else raw_output
    fields = trimmed.split(b"\0")
    summary = _RawDiffSummary([], Counter(), Counter(), set(), set(), set())
    cursor = 0
    while cursor < len(fields):
        header = _parse_raw_header(fields[cursor])
        if header is None:
            return None
        cursor += 1
        if header[4].startswith(("R", "C")):
            if cursor + 1 >= len(fields) or not fields[cursor] or not fields[cursor + 1]:
                return None
            old_path = os.fsdecode(fields[cursor])
            new_path = os.fsdecode(fields[cursor + 1])
            _record_paired_entry(summary, header, old_path, new_path)
            cursor += 2
        else:
            if cursor >= len(fields) or not fields[cursor]:
                return None
            _record_single_entry(summary, header, os.fsdecode(fields[cursor]))
            cursor += 1
    return summary


def _is_unambiguous_rename(
    entry: _RawRename,
    summary: _RawDiffSummary,
    source_path_counts: Counter[str],
    dest_path_counts: Counter[str],
) -> bool:
    valid_modes = entry.old_mode in REGULAR_FILE_MODES and entry.new_mode in REGULAR_FILE_MODES
    valid_blobs = (
        entry.old_path != entry.new_path
        and entry.old_oid not in EMPTY_BLOB_OIDS
        and entry.new_oid not in EMPTY_BLOB_OIDS
    )
    unique_paths = (
        source_path_counts[entry.old_path] == 1
        and dest_path_counts[entry.new_path] == 1
        and entry.old_path not in dest_path_counts
        and entry.new_path not in source_path_counts
        and entry.old_path not in summary.non_rename_paths
        and entry.new_path not in summary.non_rename_paths
    )
    unique_oids = (
        summary.deleted_oid_counts[entry.old_oid] == 1
        and summary.added_oid_counts[entry.new_oid] == 1
        and entry.old_oid not in summary.added_only_oids
        and entry.new_oid not in summary.deleted_only_oids
    )
    return valid_modes and valid_blobs and unique_paths and unique_oids


def parse_staged_renames(raw_output: bytes) -> dict[str, str]:
    summary = _collect_raw_diff(raw_output)
    if summary is None or not summary.renames:
        return {}
    source_path_counts = Counter(entry.old_path for entry in summary.renames)
    dest_path_counts = Counter(entry.new_path for entry in summary.renames)
    return {
        entry.new_path: entry.old_path
        for entry in summary.renames
        if _is_unambiguous_rename(entry, summary, source_path_counts, dest_path_counts)
    }


def _blob_oid(blob: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(blob) + blob, usedforsecurity=False).hexdigest()


def _group_nonempty_by_oid(blobs: Mapping[str, bytes]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for path, blob in blobs.items():
        if blob:
            grouped[_blob_oid(blob)].append(path)
    return grouped


def _exact_renames(
    deleted: Mapping[str, bytes], added: Mapping[str, bytes],
) -> tuple[dict[str, str], dict[str, bytes], dict[str, bytes]]:
    deleted_by_oid = _group_nonempty_by_oid(deleted)
    added_by_oid = _group_nonempty_by_oid(added)
    matched: dict[str, str] = {}
    excluded_deleted: set[str] = set()
    excluded_added: set[str] = {
        path for paths in added_by_oid.values() if len(paths) > 1 for path in paths
    }
    for oid, old_paths in deleted_by_oid.items():
        new_paths = added_by_oid.get(oid, [])
        if len(old_paths) > 1 or len(new_paths) > 1:
            excluded_deleted.update(old_paths)
            excluded_added.update(new_paths)
        elif len(new_paths) == 1:
            matched[new_paths[0]] = old_paths[0]
            excluded_deleted.add(old_paths[0])
            excluded_added.add(new_paths[0])
    remaining_deleted = {
        path: blob for path, blob in deleted.items() if blob and path not in excluded_deleted
    }
    remaining_added = {
        path: blob for path, blob in added.items() if blob and path not in excluded_added
    }
    return matched, remaining_deleted, remaining_added


def _blob_similarity(old_blob: bytes, new_blob: bytes) -> float:
    small = min(len(old_blob), len(new_blob))
    large = max(len(old_blob), len(new_blob))
    if large == 0 or small * SIMILARITY_SIZE_RATIO < large:
        return 0.0
    if b"\0" in old_blob or b"\0" in new_blob:
        matcher = difflib.SequenceMatcher(None, old_blob, new_blob, autojunk=False)
        return sum(block.size for block in matcher.get_matching_blocks()) / large
    old_lines = old_blob.splitlines(keepends=True)
    new_lines = new_blob.splitlines(keepends=True)
    line_matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    matched_bytes = sum(
        sum(len(line) for line in old_lines[block.a:block.a + block.size])
        for block in line_matcher.get_matching_blocks()
    )
    return matched_bytes / large


def _unique_best(scores: Mapping[str, float]) -> str | None:
    if not scores:
        return None
    best_score = max(scores.values())
    winners = [path for path, score in scores.items() if score == best_score]
    return winners[0] if len(winners) == 1 else None


def _inexact_renames(
    deleted: Mapping[str, bytes],
    added: Mapping[str, bytes],
    check: Callable[[], object] | None = None,
) -> dict[str, str]:
    if not deleted or not added or len(deleted) * len(added) > MAX_INEXACT_PAIRS:
        return {}
    by_new: dict[str, dict[str, float]] = defaultdict(dict)
    by_old: dict[str, dict[str, float]] = defaultdict(dict)
    for old_path, old_blob in deleted.items():
        if check is not None:
            check()
        for new_path, new_blob in added.items():
            if check is not None:
                check()
            score = _blob_similarity(old_blob, new_blob)
            if score >= MIN_RENAME_SIMILARITY:
                by_new[new_path][old_path] = score
                by_old[old_path][new_path] = score
    return {
        new_path: best_old
        for new_path, old_scores in by_new.items()
        if (best_old := _unique_best(old_scores)) is not None
        and _unique_best(by_old[best_old]) == new_path
    }


def match_staged_renames(
    base_tree: Mapping[str, bytes],
    index_tree: Mapping[str, bytes],
    *,
    check: Callable[[], object] | None = None,
) -> dict[str, str]:
    if check is not None:
        check()
    deleted = {path: blob for path, blob in base_tree.items() if path not in index_tree}
    added = {path: blob for path, blob in index_tree.items() if path not in base_tree}
    matched, remaining_deleted, remaining_added = _exact_renames(deleted, added)
    matched.update(_inexact_renames(remaining_deleted, remaining_added, check))
    return matched
