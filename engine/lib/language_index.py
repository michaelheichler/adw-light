from __future__ import annotations

import json
import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path, PurePath, PurePosixPath
from types import MappingProxyType
from typing import NamedTuple, NewType

try:
    from . import config_roots
    from .language_policy import (
        Kind,
        LanguageName,
        LinguistType,
        language_kind,
        residue_suffix_kind,
    )
except ImportError:
    import config_roots
    from language_policy import (
        Kind,
        LanguageName,
        LinguistType,
        language_kind,
        residue_suffix_kind,
    )

SHIPPED_INDEX_PATH = Path(__file__).with_name("language_index.json")
LINGUIST_CACHE_DIR = "linguist"
ACTIVE_INDEX_NAME = "language_index.json"
STAGED_INDEX_NAME = "language_index.staged.json"
INDEX_BYTE_CAP = 4 * 1024 * 1024
UNAVAILABLE_RULE = "language_index_unavailable"
UNKNOWN = Kind.UNKNOWN
CODE_SIDE_KINDS = frozenset({Kind.CODE, Kind.MIXED})
SHEBANG = "#!"
ENV_PROGRAM = "env"
ENV_OPERAND_SHORT_OPTIONS = frozenset("uCPa")
ENV_OPERAND_LONG_OPTIONS = frozenset({"--unset", "--chdir", "--argv0"})
VERSION_SUFFIX_RE = re.compile(r"(?:\.\d+)+$")

LookupKey = NewType("LookupKey", str)
GrammarName = NewType("GrammarName", str)


class IndexProblem(StrEnum):
    MISSING = "missing"
    UNREADABLE = "unreadable"
    TOO_LARGE = "too_large"
    EMPTY = "empty"
    DAMAGED = "damaged"


class IndexNote(NamedTuple):
    rule: str
    path: str
    problem: IndexProblem


class Candidate(NamedTuple):
    language: LanguageName
    linguist_type: LinguistType


type CandidateTable = Mapping[LookupKey, tuple[Candidate, ...]]
type DefaultTable = Mapping[LookupKey, LanguageName]
type GrammarTable = Mapping[LanguageName, GrammarName]

EMPTY_CANDIDATES: CandidateTable = MappingProxyType({})
EMPTY_DEFAULTS: DefaultTable = MappingProxyType({})
EMPTY_GRAMMARS: GrammarTable = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class LanguageIndex:
    available: bool
    notes: tuple[IndexNote, ...] = ()
    extensions: CandidateTable = EMPTY_CANDIDATES
    filenames: CandidateTable = EMPTY_CANDIDATES
    interpreters: CandidateTable = EMPTY_CANDIDATES
    defaults: DefaultTable = EMPTY_DEFAULTS
    grammars: GrammarTable = EMPTY_GRAMMARS


class IndexUnavailableError(Exception):
    def __init__(self, problem: IndexProblem) -> None:
        super().__init__(problem)
        self.problem = problem


@cache
def load_index(path: Path) -> LanguageIndex:
    try:
        index = try_parse_index(try_read_index(path))
    except IndexUnavailableError as error:
        note = IndexNote(UNAVAILABLE_RULE, str(path), error.problem)
        index = LanguageIndex(available=False, notes=(note,))
    return index


def try_read_index(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            raw_index = stream.read(INDEX_BYTE_CAP + 1)
    except FileNotFoundError as error:
        raise IndexUnavailableError(IndexProblem.MISSING) from error
    except OSError as error:
        raise IndexUnavailableError(IndexProblem.UNREADABLE) from error
    if len(raw_index) > INDEX_BYTE_CAP:
        raise IndexUnavailableError(IndexProblem.TOO_LARGE)
    if not raw_index.strip():
        raise IndexUnavailableError(IndexProblem.EMPTY)
    try:
        index_text = raw_index.decode("utf-8")
    except UnicodeDecodeError as error:
        raise IndexUnavailableError(IndexProblem.DAMAGED) from error
    return index_text


def try_parse_index(index_text: str) -> LanguageIndex:
    try:
        document = json.loads(index_text)
    except (ValueError, RecursionError) as error:
        raise IndexUnavailableError(IndexProblem.DAMAGED) from error
    try_table(document, "header")
    return LanguageIndex(
        available=True,
        extensions=try_candidate_table(document, "extensions"),
        filenames=try_candidate_table(document, "filenames"),
        interpreters=try_candidate_table(document, "interpreters"),
        defaults=try_default_table(document),
        grammars=try_grammar_table(document),
    )


def try_default_table(document: object) -> DefaultTable:
    key_to_language = {
        LookupKey(key): LanguageName(name) for key, name in try_name_table(document, "defaults")
    }
    return MappingProxyType(key_to_language)


def try_grammar_table(document: object) -> GrammarTable:
    language_to_grammar = {
        LanguageName(name): GrammarName(grammar)
        for name, grammar in try_name_table(document, "grammars")
    }
    return MappingProxyType(language_to_grammar)


def try_table(document: object, table_name: str) -> dict[object, object]:
    table = document.get(table_name) if isinstance(document, dict) else None
    if not isinstance(table, dict):
        raise IndexUnavailableError(IndexProblem.DAMAGED)
    return table


def try_candidate_table(document: object, table_name: str) -> CandidateTable:
    key_to_candidates = {
        LookupKey(try_string(key)): try_candidates(rows)
        for key, rows in try_table(document, table_name).items()
    }
    return MappingProxyType(key_to_candidates)


def try_name_table(document: object, table_name: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        (try_string(key), try_string(name)) for key, name in try_table(document, table_name).items()
    )


def try_candidates(rows: object) -> tuple[Candidate, ...]:
    if not isinstance(rows, list) or not rows:
        raise IndexUnavailableError(IndexProblem.DAMAGED)
    return tuple(try_candidate(row) for row in rows)


def try_candidate(row: object) -> Candidate:
    if not isinstance(row, dict):
        raise IndexUnavailableError(IndexProblem.DAMAGED)
    return Candidate(
        LanguageName(try_string(row.get("language"))),
        LinguistType(try_string(row.get("type"))),
    )


def try_string(value: object) -> str:
    if type(value) is not str or not value:
        raise IndexUnavailableError(IndexProblem.DAMAGED)
    return value


@dataclass(frozen=True, slots=True)
class Resolution:
    language: LanguageName
    kind: Kind
    certain: bool


UNRESOLVED = Resolution(LanguageName(""), Kind.UNKNOWN, certain=False)
PROBE_PATH_TO_LANGUAGE = MappingProxyType({
    "probe.py": LanguageName("Python"),
    "probe.js": LanguageName("JavaScript"),
    "README.md": LanguageName("Markdown"),
    "Makefile": LanguageName("Makefile"),
})


def resolve(
    path: str,
    first_line: str = "",
    overrides: Mapping[str, str] | None = None,
    index: LanguageIndex | None = None,
) -> Resolution:
    language_index = load_index(INDEX_PATH) if index is None else index
    resolution = UNRESOLVED
    if language_index.available:
        resolution = (
            override_resolution(path, overrides or {}, language_index)
            or table_resolution(
                language_index, language_index.filenames, LookupKey(PurePath(path).name)
            )
            or table_resolution(
                language_index, language_index.interpreters, interpreter_key(first_line)
            )
            or extension_resolution(PurePath(path).name, language_index)
            or UNRESOLVED
        )
    return resolution


def override_resolution(
    path: str, overrides: Mapping[str, str], language_index: LanguageIndex
) -> Resolution | None:
    name = PurePath(path).name
    owner_choices = (
        owner_choice(choice, language_index)
        for pattern, choice in overrides.items()
        if is_owner_pattern_match(pattern, path, name)
    )
    return next((resolution for resolution in owner_choices if resolution is not None), None)


def owner_choice(choice: str, language_index: LanguageIndex) -> Resolution | None:
    if choice in Kind.__members__.values():
        return Resolution(LanguageName(""), Kind(choice), certain=True)
    language = LanguageName(choice)
    linguist_type = linguist_type_of(language, language_index)
    if linguist_type is None:
        return None
    return Resolution(language, language_kind(language, linguist_type), certain=True)


def linguist_type_of(language: LanguageName, language_index: LanguageIndex) -> LinguistType | None:
    tables = (language_index.extensions, language_index.filenames, language_index.interpreters)
    listed_types = (
        candidate.linguist_type
        for table in tables
        for candidates in table.values()
        for candidate in candidates
        if candidate.language == language
    )
    return next(listed_types, None)


def is_owner_pattern_match(pattern: str, path: str, name: str) -> bool:
    return pattern in {path, name} or fnmatchcase(name, pattern) or fnmatchcase(path, pattern)


def interpreter_key(first_line: str) -> LookupKey:
    words = first_line.removeprefix(SHEBANG).split() if first_line.startswith(SHEBANG) else []
    program = PurePosixPath(words[0]).name if words else ""
    if program == ENV_PROGRAM:
        program = env_command(words[1:])
    return LookupKey(VERSION_SUFFIX_RE.sub("", PurePosixPath(program).name))


def env_command(arguments: list[str]) -> str:
    command = ""
    operand_is_due = False
    for word in arguments:
        if not operand_is_due and not is_env_option(word):
            command = word
            break
        operand_is_due = not operand_is_due and has_separate_operand(word)
    return command


def is_env_option(word: str) -> bool:
    return word.startswith("-") or "=" in word


def has_separate_operand(option: str) -> bool:
    is_short_cluster = option.startswith("-") and not option.startswith("--")
    short_letters = option[1:] if is_short_cluster else ""
    operand_positions = [
        position for position, letter in enumerate(short_letters)
        if letter in ENV_OPERAND_SHORT_OPTIONS
    ]
    short_operand_is_separate = operand_positions[:1] == [len(short_letters) - 1]
    return option in ENV_OPERAND_LONG_OPTIONS or short_operand_is_separate


def extension_resolution(name: str, language_index: LanguageIndex) -> Resolution | None:
    resolutions = (
        residue_resolution(suffix)
        or table_resolution(
            language_index, language_index.extensions, suffix, language_index.defaults
        )
        for suffix in dotted_suffixes(name)
    )
    return next((resolution for resolution in resolutions if resolution is not None), None)


def residue_resolution(suffix: LookupKey) -> Resolution | None:
    residue_kind = residue_suffix_kind(suffix)
    unnamed = LanguageName("")
    return None if residue_kind is None else Resolution(unnamed, residue_kind, certain=True)


def dotted_suffixes(name: str) -> tuple[LookupKey, ...]:
    lowered = name.lower()
    return tuple(
        LookupKey(lowered[position:])
        for position, character in enumerate(lowered)
        if character == "."
    )


def table_resolution(
    language_index: LanguageIndex,
    table: CandidateTable,
    key: LookupKey,
    defaults: DefaultTable = EMPTY_DEFAULTS,
) -> Resolution | None:
    candidates = table.get(key, ()) if key else ()
    default_language = defaults.get(key, LanguageName(""))
    return (
        settled_resolution(candidates, default_language, language_index.grammars)
        if candidates
        else None
    )


def settled_resolution(
    candidates: tuple[Candidate, ...], default_language: LanguageName, grammars: GrammarTable
) -> Resolution:
    language_to_kind = {
        candidate.language: language_kind(candidate.language, candidate.linguist_type)
        for candidate in candidates
    }
    agreed_kinds = set(language_to_kind.values())
    if len(agreed_kinds) == 1:
        language = preferred_language(tuple(language_to_kind), grammars)
        kind_is_known = UNKNOWN not in agreed_kinds
        resolution = Resolution(language, language_to_kind[language], certain=kind_is_known)
    elif default_language in language_to_kind:
        resolution = Resolution(default_language, language_to_kind[default_language], certain=True)
    elif agreed_kinds == CODE_SIDE_KINDS:
        code_languages = tuple(
            language for language, kind in language_to_kind.items() if kind is Kind.CODE
        )
        resolution = Resolution(
            preferred_language(code_languages, grammars), Kind.CODE, certain=True
        )
    else:
        resolution = UNRESOLVED
    return resolution


def preferred_language(
    languages: tuple[LanguageName, ...], grammars: GrammarTable
) -> LanguageName:
    return next((language for language in languages if language in grammars), languages[0])


def linguist_cache() -> Path:
    return config_roots.cache_root() / LINGUIST_CACHE_DIR


def is_usable_index(language_index: LanguageIndex) -> bool:
    return language_index.available and all(
        resolve(path, index=language_index).language == language
        for path, language in PROBE_PATH_TO_LANGUAGE.items()
    )


def try_usable_index(path: Path) -> LanguageIndex:
    language_index = try_parse_index(try_read_index(path))
    if not is_usable_index(language_index):
        raise IndexUnavailableError(IndexProblem.DAMAGED)
    return language_index


def active_index_path() -> Path:
    try:
        cached_index = linguist_cache() / ACTIVE_INDEX_NAME
    except RuntimeError:
        return SHIPPED_INDEX_PATH
    return cached_index if is_usable_index(load_index(cached_index)) else SHIPPED_INDEX_PATH


def promote_staged_index(cache: Path) -> bool:
    staged_index = cache / STAGED_INDEX_NAME
    try:
        try_usable_index(staged_index)
        staged_index.replace(cache / ACTIVE_INDEX_NAME)
    except IndexUnavailableError as error:
        index_was_promoted = False
        if error.problem is not IndexProblem.MISSING:
            discard_staged(staged_index)
    except OSError:
        index_was_promoted = False
    else:
        index_was_promoted = True
    return index_was_promoted


def discard_staged(staged_index: Path) -> None:
    with suppress(OSError):
        staged_index.unlink(missing_ok=True)


INDEX_PATH = active_index_path()
