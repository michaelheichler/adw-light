from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

LOOKUP_TABLES = ("extensions", "filenames", "interpreters")
CONDITION_KEYS = frozenset(("pattern", "named_pattern", "negative_pattern", "and"))
LANGUAGES_INPUT = "languages.yml"
HEURISTICS_INPUT = "heuristics.yml"

type Loader = Callable[[str], Any]
type GrammarCheck = Callable[[str], bool]
type Candidates = dict[str, list[dict[str, str]]]


class IndexBuildError(ValueError):
    pass


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def try_read_pinned(path: Path, role: str, pins: Mapping[str, Any], loader: Loader) -> Any:
    expected_sha256 = pins["inputs"][role]
    actual_sha256 = file_sha256(path)
    if actual_sha256 != expected_sha256:
        message = f"{role} at {path} has SHA-256 {actual_sha256}, the pin is {expected_sha256}"
        raise IndexBuildError(message)
    return loader(path.read_text(encoding="utf-8"))


def try_language_types(languages: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    untyped_names = sorted(name for name, entry in languages.items() if not entry.get("type"))
    if untyped_names:
        message = f"{LANGUAGES_INPUT} has languages without a type: {', '.join(untyped_names)}"
        raise IndexBuildError(message)
    return {name: entry["type"] for name, entry in languages.items()}


def lookup_tables(
    languages: Mapping[str, Mapping[str, Any]], types: Mapping[str, str]
) -> dict[str, Candidates]:
    tables: dict[str, Candidates] = {table: {} for table in LOOKUP_TABLES}
    for name, entry in languages.items():
        candidate = {"language": name, "type": types[name]}
        for table in LOOKUP_TABLES:
            for key in entry.get(table, ()):
                lookup_key = key.lower() if table == "extensions" else key
                tables[table].setdefault(lookup_key, []).append(candidate)
    return {table: sorted_candidates(rows) for table, rows in tables.items()}


def sorted_candidates(key_to_candidates: Candidates) -> Candidates:
    return {
        key: sorted(rows, key=lambda row: row["language"])
        for key, rows in key_to_candidates.items()
    }


def primary_extensions(languages: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    return {
        name: entry["extensions"][0].lower()
        for name, entry in languages.items()
        if entry.get("extensions")
    }


def primary_first(
    extensions: Candidates, primaries: Mapping[str, str], defaults: Mapping[str, str]
) -> Candidates:
    return {
        key: rows
        if key in defaults
        else sorted(rows, key=lambda row: primaries.get(row["language"]) != key)
        for key, rows in extensions.items()
    }


def heuristic_defaults(heuristics: Mapping[str, Any]) -> dict[str, str]:
    extension_to_default: dict[str, str] = {}
    for block in heuristics.get("disambiguations", ()):
        fallback = unconditional_language(block.get("rules", ()))
        for extension in block.get("extensions", ()) if fallback else ():
            extension_to_default.setdefault(extension.lower(), fallback)
    return extension_to_default


def unconditional_language(rules: Iterable[Mapping[str, Any]]) -> str:
    fallbacks = (rule["language"] for rule in rules if not CONDITION_KEYS & rule.keys())
    first_fallback = next(fallbacks, "")
    return first_fallback if isinstance(first_fallback, str) else ""


def grammar_map(
    languages: Mapping[str, Mapping[str, Any]], has_grammar: GrammarCheck
) -> dict[str, str]:
    language_to_grammar: dict[str, str] = {}
    for name, entry in languages.items():
        names = (name.lower(), *entry.get("aliases", ()))
        grammar = next((candidate for candidate in names if has_grammar(candidate)), "")
        if grammar:
            language_to_grammar[name] = grammar
    return language_to_grammar


def try_index_document(
    languages: Mapping[str, Mapping[str, Any]],
    heuristics: Mapping[str, Any],
    pins: Mapping[str, Any],
    grammar_names: frozenset[str],
) -> dict[str, Any]:
    types = try_language_types(languages)
    tables = lookup_tables(languages, types)
    defaults = heuristic_defaults(heuristics)
    return {
        "header": {"linguist_commit": pins["linguist_commit"], "inputs": dict(pins["inputs"])},
        **tables,
        "extensions": primary_first(tables["extensions"], primary_extensions(languages), defaults),
        "defaults": defaults,
        "grammars": grammar_map(languages, grammar_names.__contains__),
    }


def deterministic_json(index: Mapping[str, Any]) -> str:
    return json.dumps(index, sort_keys=True, indent=1, ensure_ascii=False) + "\n"
