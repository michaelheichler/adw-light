from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Iterable, Mapping
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any

ENGINE = Path(__file__).resolve().parents[1] / "engine"
PACK = "tree_sitter_language_pack"
LOOKUP_TABLES = ("extensions", "filenames", "interpreters")
CONDITION_KEYS = frozenset(("pattern", "named_pattern", "negative_pattern", "and"))
LINGUIST_COMMIT = "e0c78d62c42abae6122235d8e68a7aa43eef89da"
LANGUAGES_SHA256 = "7c2bc5b59662de6c5d09cd4990e82b2541d4cd2ea7c8c213537730474f24a5c7"
HEURISTICS_SHA256 = "7fb4f1df1f8dead4bf12e3b408085f90144d3719f35db206756d762aa046aff1"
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


def try_grammar_pack() -> ModuleType:
    try:
        return import_module(PACK)
    except ImportError:
        sys.path.append(str(installed_pack_site()))
    return import_module(PACK)


def installed_pack_site() -> Path:
    if str(ENGINE) not in sys.path:
        sys.path.insert(0, str(ENGINE))
    environment = import_module("lib.config_roots").language_environment()
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    return environment / "lib" / version / "site-packages"


def build_index(
    languages_path: Path,
    heuristics_path: Path,
    output: Path,
    pins: Mapping[str, Any],
    loader: Loader,
) -> None:
    languages = try_read_pinned(languages_path, LANGUAGES_INPUT, pins, loader)
    heuristics = try_read_pinned(heuristics_path, HEURISTICS_INPUT, pins, loader)
    types = try_language_types(languages)
    tables = lookup_tables(languages, types)
    defaults = heuristic_defaults(heuristics)
    manifest_names = frozenset(try_grammar_pack().manifest_languages())
    index = {
        "header": {"linguist_commit": pins["linguist_commit"], "inputs": dict(pins["inputs"])},
        **tables,
        "extensions": primary_first(tables["extensions"], primary_extensions(languages), defaults),
        "defaults": defaults,
        "grammars": grammar_map(languages, manifest_names.__contains__),
    }
    output.write_text(deterministic_json(index), encoding="utf-8")


def deterministic_json(index: Mapping[str, Any]) -> str:
    return json.dumps(index, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def load_yaml(text: str) -> Any:
    return import_module("yaml").safe_load(text)


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the pinned Linguist language index.")
    for flag in ("--languages", "--heuristics", "--output"):
        parser.add_argument(flag, type=Path, required=True)
    parser.add_argument("--linguist-commit", default=LINGUIST_COMMIT)
    parser.add_argument("--languages-sha256", default=LANGUAGES_SHA256)
    parser.add_argument("--heuristics-sha256", default=HEURISTICS_SHA256)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    pins = {
        "linguist_commit": arguments.linguist_commit,
        "inputs": {
            LANGUAGES_INPUT: arguments.languages_sha256,
            HEURISTICS_INPUT: arguments.heuristics_sha256,
        },
    }
    try:
        build_index(arguments.languages, arguments.heuristics, arguments.output, pins, load_yaml)
    except IndexBuildError as error:
        sys.stderr.write(f"build_language_index: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
