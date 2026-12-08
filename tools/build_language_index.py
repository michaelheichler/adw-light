from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any

ENGINE = Path(__file__).resolve().parents[1] / "engine"
PACK = "tree_sitter_language_pack"
LINGUIST_COMMIT = "e0c78d62c42abae6122235d8e68a7aa43eef89da"
LANGUAGES_SHA256 = "7c2bc5b59662de6c5d09cd4990e82b2541d4cd2ea7c8c213537730474f24a5c7"
HEURISTICS_SHA256 = "7fb4f1df1f8dead4bf12e3b408085f90144d3719f35db206756d762aa046aff1"

type Loader = Callable[[str], Any]


def engine_module(name: str) -> ModuleType:
    if str(ENGINE) not in sys.path:
        sys.path.insert(0, str(ENGINE))
    return import_module(name)


index_build = engine_module("lib.linguist_index_build")
LANGUAGES_INPUT = index_build.LANGUAGES_INPUT
HEURISTICS_INPUT = index_build.HEURISTICS_INPUT
IndexBuildError = index_build.IndexBuildError


def try_grammar_pack() -> ModuleType:
    try:
        return import_module(PACK)
    except ImportError:
        sys.path.append(str(installed_pack_site()))
    return import_module(PACK)


def installed_pack_site() -> Path:
    environment = engine_module("lib.config_roots").language_environment()
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    return environment / "lib" / version / "site-packages"


def build_index(
    languages_path: Path,
    heuristics_path: Path,
    output: Path,
    pins: Mapping[str, Any],
    loader: Loader,
) -> None:
    languages = index_build.try_read_pinned(languages_path, LANGUAGES_INPUT, pins, loader)
    heuristics = index_build.try_read_pinned(heuristics_path, HEURISTICS_INPUT, pins, loader)
    manifest_names = frozenset(try_grammar_pack().manifest_languages())
    index = index_build.try_index_document(languages, heuristics, pins, manifest_names)
    output.write_text(index_build.deterministic_json(index), encoding="utf-8")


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
