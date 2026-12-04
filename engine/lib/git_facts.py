from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

try:
    from . import git_port
    from .binary_content import BINARY_ATTRIBUTE_NAMES, is_marked_binary
    from .git_errors import GitPortError
except ImportError:
    import git_port
    from binary_content import BINARY_ATTRIBUTE_NAMES, is_marked_binary
    from git_errors import GitPortError

GENERATED_ATTRIBUTE = "linguist-generated"
GENERATED_VALUES = frozenset({"set", "true"})
LENGTH_ATTRIBUTES = (*BINARY_ATTRIBUTE_NAMES, GENERATED_ATTRIBUTE)
IGNORE_QUERY = "check-ignore"
ATTRIBUTE_QUERY = "check-attr"
UNCHECKED_REASON = "git_fact_query_failed"
PathLike = str | os.PathLike[str]


def fact_key(path: PathLike) -> Path:
    return Path(os.path.realpath(path))


@dataclass(frozen=True, slots=True)
class GitFacts:
    ignored: frozenset[Path] = frozenset()
    attributes: Mapping[Path, Mapping[str, str]] = field(default_factory=dict)
    failed: Mapping[Path, tuple[str, ...]] = field(default_factory=dict)

    def is_ignored(self, path: PathLike) -> bool:
        return fact_key(path) in self.ignored

    def attributes_of(self, path: PathLike) -> Mapping[str, str]:
        return self.attributes.get(fact_key(path), {})

    def is_marked_binary(self, path: PathLike) -> bool:
        return is_marked_binary(self.attributes_of(path))

    def is_generated(self, path: PathLike) -> bool:
        return self.attributes_of(path).get(GENERATED_ATTRIBUTE) in GENERATED_VALUES

    def unchecked(self) -> list[tuple[str, str]]:
        return [
            (str(root), f"{UNCHECKED_REASON}: {', '.join(queries)}")
            for root, queries in self.failed.items()
        ]


class _RootFacts:
    __slots__ = ("attributes", "failed", "ignored")

    def __init__(self) -> None:
        self.ignored: set[Path] = set()
        self.attributes: dict[Path, Mapping[str, str]] = {}
        self.failed: dict[Path, tuple[str, ...]] = {}

    def ask(self, root: Path, located: dict[str, Path], names: Sequence[str]) -> None:
        relatives = list(located)
        misses: list[str] = []
        try:
            listed = git_port.view().ignored_paths(root, relatives)
            self.ignored.update(located[name] for name in listed if name in located)
        except GitPortError:
            misses.append(IGNORE_QUERY)
        try:
            found = git_port.view().attributes(root, relatives, names)
            self.attributes.update(
                {located[name]: values for name, values in found.items() if name in located}
            )
        except GitPortError:
            misses.append(ATTRIBUTE_QUERY)
        if misses:
            self.failed[root] = tuple(misses)

    def remember(self, memo: _Memo, root: Path, keys: Iterable[Path], names: Sequence[str]) -> None:
        for key in keys:
            memo[key] = _Answer(
                frozenset(names), key in self.ignored,
                self.attributes.get(key, {}), self.failed.get(root, ()),
            )

    def recall(self, memo: _Memo, root: Path, keys: Iterable[Path]) -> None:
        for key in keys:
            answer = memo[key]
            if answer.ignored:
                self.ignored.add(key)
            self.attributes[key] = answer.attributes
            if answer.failed:
                known = self.failed.get(root, ())
                self.failed[root] = tuple(dict.fromkeys((*known, *answer.failed)))

    def facts(self) -> GitFacts:
        return GitFacts(frozenset(self.ignored), self.attributes, self.failed)


@dataclass(frozen=True, slots=True)
class _Answer:
    names: frozenset[str]
    ignored: bool
    attributes: Mapping[str, str]
    failed: tuple[str, ...]


type _Memo = dict[Path, _Answer]
_memo: ContextVar[_Memo | None] = ContextVar("adw_git_fact_memo", default=None)


@contextmanager
def remembered() -> Iterator[None]:
    if _memo.get() is not None:
        yield
        return
    token = _memo.set({})
    try:
        yield
    finally:
        _memo.reset(token)


def _is_answered(memo: _Memo, key: Path, names: Sequence[str]) -> bool:
    answer = memo.get(key)
    return answer is not None and answer.names.issuperset(names)


def _grouped(paths: Iterable[PathLike]) -> dict[Path, dict[str, Path]]:
    tops: dict[Path, Path | None] = {}
    grouped: dict[Path, dict[str, Path]] = {}
    for key in dict.fromkeys(map(fact_key, paths)):
        if key.parent not in tops:
            tops[key.parent] = git_port.view().toplevel(key.parent)
        top = tops[key.parent]
        if top is not None and key.is_relative_to(fact_key(top)):
            grouped.setdefault(top, {})[key.relative_to(fact_key(top)).as_posix()] = key
    return grouped


def query(paths: Iterable[PathLike], names: Sequence[str]) -> GitFacts:
    gathered_facts = _RootFacts()
    memo = _memo.get()
    for root, located in _grouped(paths).items():
        if memo is None:
            gathered_facts.ask(root, located, names)
            continue
        fresh = {name: key for name, key in located.items() if not _is_answered(memo, key, names)}
        if fresh:
            gathered_facts.ask(root, fresh, names)
            gathered_facts.remember(memo, root, fresh.values(), names)
        gathered_facts.recall(memo, root, located.values())
    return gathered_facts.facts()


NO_FACTS = GitFacts()
_active: ContextVar[GitFacts] = ContextVar("adw_git_facts")


def current() -> GitFacts:
    return _active.get(NO_FACTS)


@contextmanager
def gathered(facts: GitFacts) -> Iterator[GitFacts]:
    token = _active.set(facts)
    try:
        yield facts
    finally:
        _active.reset(token)


for _module_name in ("lib.git_facts", "engine.lib.git_facts", "git_facts"):
    sys.modules.setdefault(_module_name, sys.modules[__name__])
