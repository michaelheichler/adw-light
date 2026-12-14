from __future__ import annotations

import functools
import glob
import os
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import NoReturn

try:
    from .git_errors import GitPortError, NotARepository
    from .git_renames import parse_staged_renames
except ImportError:
    from git_errors import GitPortError, NotARepository
    from git_renames import parse_staged_renames

LIST_SECONDS = 2
GREP_SECONDS = 5
LITERAL_MAGIC = ":(literal)"
NO_REPOSITORY = "not a git repository"
NO_REPOSITORY_EXIT = 128
IGNORE_RESULT_EXITS = frozenset({0, 1})
GREP_REVISION = "HEAD"
SNAPSHOT_SECONDS = 5
ATTRIBUTE_SECONDS = 5
UNSPECIFIED = "unspecified"


@functools.lru_cache(maxsize=512)
def _no_work_tree(directory: str) -> bool:
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        found = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, errors="surrogateescape", timeout=LIST_SECONDS, check=False, env=clean,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return found.returncode == NO_REPOSITORY_EXIT and NO_REPOSITORY in found.stderr


def _git_list(arguments: list[str], directory: Path, timeout: int = LIST_SECONDS) -> list[str] | None:
    try:
        listed = subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True, text=True, errors="surrogateescape", timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return [path for path in listed.stdout.split("\0") if path] if listed.returncode == 0 else None


def _tree_blob(entry: str) -> tuple[str, str]:
    meta, _, path = entry.partition("\t")
    fields = meta.split()
    return (path, fields[2]) if len(fields) == 3 and fields[1] == "blob" else ("", "")


def _head_matches(root: str, needle: str) -> list[str]:
    command = ["git", "-C", root, "grep", "-l", "-z", "-F", "-e", needle, GREP_REVISION, "--"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=GREP_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    names = result.stdout.decode("utf-8", "replace").split("\0")
    return [name.split(":", 1)[1] for name in names if name.startswith(GREP_REVISION + ":")]


def _env(index_file: Path | None) -> dict[str, str] | None:
    return None if index_file is None else {**os.environ, "GIT_INDEX_FILE": str(index_file)}


def _optional(root: Path, *args: str, timeout: int = 30, errors: str = "replace") -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, errors=errors, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _bounded_bytes(root: Path, args: list[str], until: float | None) -> bytes | None:
    timeout = LIST_SECONDS if until is None else min(LIST_SECONDS, until - time.monotonic())
    if timeout <= 0:
        return None
    try:
        result = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _baseline_api() -> ModuleType:
    try:
        from . import baseline as module
    except ImportError:
        import baseline as module
    return module


def _check_deadline(until: float | None) -> float | None:
    return None if until is None else _baseline_api().remaining(until)


def _raise_out_of_time(exc: BaseException) -> NoReturn:
    raise _baseline_api().OutOfTime from exc


def _bounded_timeout(default_seconds: int | float, until: float | None) -> int | float:
    left = _check_deadline(until)
    return default_seconds if left is None else min(float(default_seconds), left)


def _optional_bytes(root: Path, *args: str, until: float | None = None) -> bytes | None:
    timeout = _bounded_timeout(LIST_SECONDS, until)
    try:
        completed = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        if until is not None:
            _raise_out_of_time(exc)
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    _check_deadline(until)
    return completed.stdout if completed.returncode == 0 else None


def _baseline(root: Path, args: list[str], until: float | None, stdin: str | None = None) -> str | None:
    api = _baseline_api()
    left = api.remaining(until)
    timeout = api.GIT_TIMEOUT_SECONDS if left is None else min(api.GIT_TIMEOUT_SECONDS, left)
    try:
        completed = subprocess.run(
            ["git", *args], cwd=str(root), text=True, capture_output=True, input=stdin,
            check=True, timeout=timeout, errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        if left is not None and left <= api.GIT_TIMEOUT_SECONDS:
            _raise_out_of_time(exc)
        api.remaining(until)
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    if until is not None:
        api.remaining(until)
    return completed.stdout


def _failure(root: Path, args: Sequence[str]) -> GitPortError:
    return GitPortError(f"git {' '.join(args)} failed in {root}")


def _listing(
    root: Path, args: list[str], index_file: Path | None = None,
    *, empty: int | None = None, until: float | None = None,
) -> list[str]:
    timeout = _bounded_timeout(30, until)
    try:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, env=_env(index_file),
            timeout=timeout, check=False,
        )
    except FileNotFoundError as exc:
        raise NotARepository("git is not available") from exc
    except subprocess.TimeoutExpired as exc:
        if until is not None:
            _raise_out_of_time(exc)
        raise _failure(root, args[:1]) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise _failure(root, args[:1]) from exc
    _check_deadline(until)
    if done.returncode == empty:
        return []
    if done.returncode == 128:
        raise NotARepository(str(root))
    if done.returncode:
        raise _failure(root, args[:1])
    return [p for p in done.stdout.decode("utf-8", "surrogateescape").split("\0") if p]


def _attribute_rows(output: str) -> list[tuple[str, str, str]]:
    fields = output.split("\0")
    return list(zip(fields[0::3], fields[1::3], fields[2::3], strict=False))


def _strict(root: Path, args: list[str], index_file: Path | None = None) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, env=_env(index_file),
            timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise _failure(root, args[:1]) from exc
    if done.returncode == 128 and "not a git repository" in done.stderr.lower():
        return None
    if done.returncode:
        raise _failure(root, args[:1])
    return done.stdout


def _index_read(
    command: list[str], root: Path, env: dict[str, str] | None,
    limit: int | None, until: float | None = None,
) -> bytes:
    timeout = _bounded_timeout(30, until)
    try:
        if limit is None:
            done = subprocess.run(
                command, cwd=root, env=env, capture_output=True, check=True, timeout=timeout,
            )
            _check_deadline(until)
            return done.stdout
        pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}
        with subprocess.Popen(command, cwd=root, env=env, **pipes) as process:
            try:
                wanted = max(limit, 1)
                raw_bytes = process.stdout.read(wanted) if process.stdout else b""
                if len(raw_bytes) < wanted and process.wait(timeout=timeout):
                    raise subprocess.CalledProcessError(process.returncode, command)
                _check_deadline(until)
                return raw_bytes[:limit]
            finally:
                process.kill()
    except subprocess.TimeoutExpired as exc:
        if until is not None:
            _raise_out_of_time(exc)
        raise


class CliGitView:
    def has_work_tree(self, directory: Path) -> bool:
        return not _no_work_tree(str(directory))

    def toplevel(
        self, directory: Path, *, strict: bool = False, until: float | None = None, timeout: int = 2,
        errors: str = "replace", newline_only: bool = False,
    ) -> Path | None:
        args = ["rev-parse", "--show-toplevel"]
        if strict:
            text = _strict(directory, args)
        elif until is not None or (timeout == 2 and errors == "replace"):
            text = _baseline(directory, args, until)
        else:
            text = _optional(directory, *args, timeout=timeout, errors=errors)
        if text is None:
            return None
        name = text.rstrip("\n") if newline_only else text.strip()
        return Path(name) if name or newline_only else None

    def common_dir(self, directory: Path) -> Path | None:
        text = _optional(directory, "rev-parse", "--path-format=absolute", "--git-common-dir", timeout=5, errors="surrogateescape")
        return Path(os.path.realpath(text.strip())) if text and text.strip() else None

    def worktree_roots(self, directory: Path) -> list[Path] | None:
        entries = _git_list(["worktree", "list", "--porcelain", "-z"], directory)
        return None if not entries else [Path(row[9:]) for row in entries if row.startswith("worktree ")]

    def state_names(self, root: Path, name: str) -> list[str]:
        if name not in {"MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"}:
            return []
        text = _optional(root, "rev-parse", "--git-path", name)
        if not text or not text.strip():
            return []
        try:
            return (root / text.strip()).read_text(encoding="utf-8").split()
        except (OSError, UnicodeDecodeError):
            return []

    def tracked_paths(self, root: Path, pathspecs: Sequence[str] = (), *, timeout: int = 2) -> list[str] | None:
        args = ["--", *pathspecs] if pathspecs else []
        text = _optional(root, "ls-files", "-z", *args, timeout=timeout, errors="surrogateescape")
        return None if text is None else [name for name in text.split("\0") if name]

    def disk_paths(self, root: Path) -> list[str] | None:
        return _listing(root, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])

    def porcelain_status(self, root: Path, *, until: float | None = None) -> list[str] | None:
        args = ["--no-optional-locks", "status", "--porcelain", "-z", "-uall", "--no-renames"]
        data = _bounded_bytes(root, args, until)
        return None if data is None else [os.fsdecode(row) for row in data.split(b"\0") if row]

    def head_bytes(self, root: Path, path: str, *, until: float | None = None) -> bytes | None:
        return _optional_bytes(root, "show", f"HEAD:{path}", until=until)


    def clean_blob_ids(self, root: Path) -> dict[str, str] | None:
        dirty = _git_list(["status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames"], root, SNAPSHOT_SECONDS)
        if dirty is None:
            return None
        head = _git_list(["ls-tree", "-r", "-z", "--full-tree", "HEAD"], root, SNAPSHOT_SECONDS) or []
        changed = {entry[3:] for entry in dirty}
        return {path: oid for path, oid in map(_tree_blob, head) if path and path not in changed}

    def index_entries(self, root: Path) -> dict[str, str] | None:
        listed = _git_list(["ls-files", "-s", "-z"], root, SNAPSHOT_SECONDS)
        return None if listed is None else {path: meta for meta, _, path in (entry.partition("\t") for entry in listed)}

    def ignored_files(self, root: Path, *, config_only: bool = False, directory: bool = False,
                      timeout: float = 2) -> list[str] | None:
        spec = ["--", ":(glob,icase)**/.agent-discipline.json"] if config_only else []
        folded = ["--directory"] if directory else []
        return _git_list(["ls-files", "-z", "--others", "--ignored", "--exclude-standard", *folded, *spec], root, timeout)

    def index_paths(
        self, root: Path, index_file: Path | None = None, *, until: float | None = None,
    ) -> list[str] | None:
        return _listing(root, ["ls-files", "-z"], index_file, until=until)

    def tree_paths(self, root: Path, tree: str, pathspecs: Sequence[str], *, until: float | None = None) -> list[str] | None:
        if tree.startswith("-"):
            return None
        raw = _bounded_bytes(root, ["ls-tree", "-r", "-z", "--name-only", tree, "--", *pathspecs], until)
        return None if raw is None else [os.fsdecode(name) for name in raw.split(b"\0") if name]

    def matched_paths(self, root: Path, pathspecs: Sequence[str]) -> list[str] | None:
        expanded = [match for pattern in pathspecs for match in glob.glob(pattern, root_dir=root, recursive=True, include_hidden=True)]
        listed = _git_list(["ls-files", "-z", "--", *pathspecs, *(LITERAL_MAGIC + match for match in expanded)], root)
        return None if listed is None else sorted({*expanded, *listed})

    def is_tracked(self, root: Path, path: str) -> bool:
        return _optional(root, "ls-files", "--error-unmatch", "--", path, timeout=5, errors="surrogateescape") is not None

    def ignore_match(self, root: Path, path: str, *, excludes_file: bool = False) -> tuple[str, str] | None:
        flags = ["-c", f"core.excludesFile={os.devnull}"] if excludes_file else []
        text = _optional(root, *flags, "check-ignore", "-v", "--", path, timeout=5, errors="surrogateescape")
        parts = text.partition("\t")[0].split(":", 2) if text else []
        return (parts[0], parts[2]) if len(parts) == 3 else None

    def ignored_paths(self, root: Path, paths: Sequence[str]) -> set[str]:
        if not paths:
            return set()
        args = ["check-ignore", "--stdin", "-z"]
        try:
            result = subprocess.run(["git", *args], cwd=root, input="\0".join(paths) + "\0",
                                    capture_output=True, text=True, timeout=5, check=False)
        except FileNotFoundError:
            return set()
        except (OSError, subprocess.SubprocessError) as exc:
            raise _failure(root, args[:1]) from exc
        if result.returncode == NO_REPOSITORY_EXIT and NO_REPOSITORY in result.stderr:
            return set()
        if result.returncode not in IGNORE_RESULT_EXITS:
            raise _failure(root, args[:1])
        return set(paths).intersection(name for name in result.stdout.split("\0") if name)

    def attributes(
        self, root: Path, paths: Sequence[str], names: Sequence[str],
    ) -> dict[str, dict[str, str]]:
        found: dict[str, dict[str, str]] = {path: {} for path in paths}
        if not paths or not names:
            return found
        args = ["check-attr", "-z", "--stdin", *names]
        try:
            done = subprocess.run(
                ["git", *args], cwd=root, input="\0".join(paths) + "\0", capture_output=True,
                text=True, errors="surrogateescape", timeout=ATTRIBUTE_SECONDS, check=False,
            )
        except FileNotFoundError as exc:
            raise NotARepository("git is not available") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise _failure(root, args[:1]) from exc
        if done.returncode == NO_REPOSITORY_EXIT:
            raise NotARepository(str(root))
        if done.returncode:
            raise _failure(root, args[:1])
        for path, name, value in _attribute_rows(done.stdout):
            if path in found and value != UNSPECIFIED:
                found[path][name] = value
        return found

    def is_unchanged(self, root: Path, path: str) -> bool:
        return _optional(root, "diff", "--quiet", "HEAD", "--", path, timeout=5) is not None

    def staged_paths(self, root: Path, index_file: Path | None = None) -> list[str] | None:
        text = _strict(root, ["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"], index_file)
        return None if text is None else [path for path in text.split("\0") if path]

    def staged_renames(
        self, root: Path, revision: str = "HEAD", index_file: Path | None = None,
        *, until: float | None = None,
    ) -> dict[str, str] | None:
        if not revision or revision.startswith("-"):
            return None
        timeout = _bounded_timeout(30, until)
        command = [
            "git", "-c", "diff.renames=true", "diff", "--cached", "--raw", "-z",
            "-M", "--no-abbrev", "--end-of-options", revision, "--",
        ]
        try:
            done = subprocess.run(
                command, cwd=root, capture_output=True, env=_env(index_file),
                timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            if until is not None:
                _raise_out_of_time(exc)
            return None
        except (OSError, subprocess.SubprocessError):
            return None
        _check_deadline(until)
        return None if done.returncode != 0 else parse_staged_renames(done.stdout)

    def diff_paths(self, root: Path, spans: Sequence[str]) -> list[str] | None:
        if any(span.startswith("-") for span in spans):
            return None
        return _git_list(["diff", "--name-only", "-z", "--no-renames", *spans, "--"], root)

    def commit_parents(self, root: Path, ref: str, *, until: float | None = None) -> list[str] | None:
        text = _baseline(root, ["rev-list", "--parents", "-n", "1", "--end-of-options", ref, "--"], until)
        return text.split()[1:] if text else None

    def head_text(
        self, root: Path, path: str, revision: str = "HEAD", *, until: float | None = None,
        errors: str = "replace", timeout: int = 2,
    ) -> str | None:
        if revision.startswith("-"):
            return None
        args = ["show", f"{revision}:{path}"]
        return _baseline(root, args, until) if until is not None or (timeout == 2 and errors == "replace") else _optional(root, *args, errors=errors, timeout=timeout)

    def index_bytes(
        self, root: Path, path: str, index_file: Path | None = None,
        *, limit: int | None = None, until: float | None = None,
    ) -> bytes:
        if limit is not None and limit < 0:
            raise ValueError("negative byte limit")
        command = ["git", "show", ":" + path]
        try:
            return _index_read(command, root, _env(index_file), limit, until=until)
        except (OSError, subprocess.SubprocessError) as exc:
            raise _failure(root, command[1:]) from exc

    def index_text(self, root: Path, path: str, index_file: Path | None = None) -> str | None:
        try:
            return self.index_bytes(root, path, index_file).decode("utf-8", "replace")
        except GitPortError:
            return None


    def commit_message(self, root: Path, revision: str, *, until: float | None = None) -> str | None:
        args = ["show", "--no-notes", "--no-show-signature", "-s", "--pretty=format:%B", "--end-of-options", revision, "--"]
        raw = _bounded_bytes(root, args, until)
        return None if raw is None else raw.decode("utf-8", "replace")

    def commit_paths(self, root: Path, revision: str, *, until: float | None = None) -> list[str] | None:
        args = ["diff-tree", "--root", "--diff-merges=first-parent", "--no-commit-id", "--no-renames", "-r", "--raw", "-z", "--diff-filter=AMT", "--end-of-options", revision, "--"]
        raw = _bounded_bytes(root, args, until)
        if raw is None:
            return None
        fields = iter(raw.rstrip(b"\0").split(b"\0"))
        return [os.fsdecode(name) for meta, name in zip(fields, fields) if meta.split()[1] != b"160000"]


    def resolve_commit(self, root: Path, spec: str) -> str | None:
        text = _optional(root, "rev-parse", "--verify", "--quiet", "--end-of-options", spec + "^{commit}")
        return text.strip() if text and text.strip() else None

    def ref_heads(self, root: Path) -> dict[str, str] | None:
        text = _optional(root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", timeout=SNAPSHOT_SECONDS, errors="surrogateescape")
        if text is None:
            return None
        return {name: oid for oid, _, name in (line.partition(" ") for line in text.splitlines()) if name}

    def refs_containing(self, root: Path, commit: str, refs: Sequence[str]) -> list[str]:
        if any(ref.startswith("-") for ref in refs):
            return []
        text = _optional(root, "for-each-ref", "--count=1", "--contains", commit, "--format=%(refname)", *refs)
        return text.splitlines() if text else []

    def is_ancestor(self, root: Path, commit: str, descendant: str = "HEAD") -> bool:
        if commit.startswith("-") or descendant.startswith("-"):
            return False
        return _optional(root, "merge-base", "--is-ancestor", commit, descendant) is not None

    def config_value(self, root: Path, key: str, *, flags: Sequence[str] = (), env: Mapping[str, str] | None = None) -> str | None:
        try:
            done = subprocess.run(["git", *flags, "config", "--get", key], cwd=root, env=env,
                                  capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    def config_entries(self, root: Path, pattern: str, *, file: str | None = None) -> list[str] | None:
        source = ["-f", file] if file is not None else []
        return _git_list(["config", "--no-includes", "-z", *source, "--get-regexp", "--", pattern], root)

    def grep_tracked(self, root: Path, needle: str) -> list[str]:
        return _head_matches(str(root), needle)

    def grep_index(self, root: Path, needle: str, index_file: Path | None = None) -> list[str]:
        return _listing(root, ["grep", "--cached", "-z", "-l", "-I", "-F", "-e", needle], index_file, empty=1)
