from __future__ import annotations

import bisect
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from importlib import import_module, metadata
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

try:
    from . import config_roots, language_index
    from .language_model import (
        PYTHON,
        CodeUnit,
        Kind,
        Layer,
        Node,
        UnitMark,
        comment_kind,
        lexer_layer,
        python_layer,
    )
    from .language_operands import OperandReader
    from .language_shapes import Outline, Role, Shape
    from .path_policy import real_path
except ImportError:
    import config_roots
    import language_index
    from language_model import (
        PYTHON,
        CodeUnit,
        Kind,
        Layer,
        Node,
        UnitMark,
        comment_kind,
        lexer_layer,
        python_layer,
    )
    from language_operands import OperandReader
    from language_shapes import Outline, Role, Shape
    from path_policy import real_path
try:
    from .tree_layer_walk import (
        BODY_SUFFIXES,
        CLOCK_STRIDE,
        CONSTRUCTOR_TYPES,
        EXPANSIONS,
        EXPECTED_FAILURE_RE,
        FUNCTION_TYPES,
        GO_TEST_NAME_RE,
        INTERPOLATION_MARKS,
        JS_TEST_CALLS,
        MARK_TYPES,
        NAME_TYPES,
        NAMING_PARENTS,
        NON_ASCII_RE,
        STRING_MARKS,
        TEST_MARK_RE,
        TEST_NAME_RE,
        _Offsets,
        _OverBudget,
        _TreeWalk,
        _container,
        _interpolation,
        _name_node,
        _test_call,
        _tree_layer,
    )
    from .outline_walk import (
        ARGUMENT_TYPES,
        ASSERT_TYPES,
        ATTRIBUTE_TYPES,
        BRANCH_TYPES,
        CALL_TYPES,
        CATCH_CASES,
        CLOSURE_SEARCH_DEPTH,
        CLOSURE_TYPES,
        LOOP_TYPES,
        LUA_CLOSURE_TYPES,
        NATIVE_LANGUAGES,
        OUTLINE_FUNCTION_TYPES,
        RUBY_CLOSURE_TYPES,
        WHITESPACE_RE,
        WRAPPER_TYPES,
        _OutlineWalk,
        _extra_closures,
    )
except ImportError:
    from tree_layer_walk import (
        BODY_SUFFIXES,
        CLOCK_STRIDE,
        CONSTRUCTOR_TYPES,
        EXPANSIONS,
        EXPECTED_FAILURE_RE,
        FUNCTION_TYPES,
        GO_TEST_NAME_RE,
        INTERPOLATION_MARKS,
        JS_TEST_CALLS,
        MARK_TYPES,
        NAME_TYPES,
        NAMING_PARENTS,
        NON_ASCII_RE,
        STRING_MARKS,
        TEST_MARK_RE,
        TEST_NAME_RE,
        _Offsets,
        _OverBudget,
        _TreeWalk,
        _container,
        _interpolation,
        _name_node,
        _test_call,
        _tree_layer,
    )
    from outline_walk import (
        ARGUMENT_TYPES,
        ASSERT_TYPES,
        ATTRIBUTE_TYPES,
        BRANCH_TYPES,
        CALL_TYPES,
        CATCH_CASES,
        CLOSURE_SEARCH_DEPTH,
        CLOSURE_TYPES,
        LOOP_TYPES,
        LUA_CLOSURE_TYPES,
        NATIVE_LANGUAGES,
        OUTLINE_FUNCTION_TYPES,
        RUBY_CLOSURE_TYPES,
        WHITESPACE_RE,
        WRAPPER_TYPES,
        _OutlineWalk,
        _extra_closures,
    )

PACK = "tree_sitter_language_pack"
PACK_DISTRIBUTION = "tree-sitter-language-pack"
REQUIREMENT_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements.txt"
PARSE_SECONDS = 1.5
PRECISE_CHARS = 262_144
LIBRARY_MISSING = "library_missing"
VERSION_MISMATCH = "version_mismatch"
DOWNLOAD_FAILED = "download_failed"
DOWNLOAD_PENDING = "download_pending"
PARSER_FAILED = "parser_failed"
SIZE_BUDGET = "size_budget"
TIME_BUDGET = "time_budget"
BUDGET_REASONS = frozenset({SIZE_BUDGET, TIME_BUDGET})
NO_GRAMMAR = "no_grammar"
PYTHON_NAME = language_index.LanguageName("Python")
PROGRAMMING = "programming"


class _Parser(Protocol):
    def parse(self, source: bytes, /) -> Any: ...


_logged: set[tuple[str, ...]] = set()
_borrowed_sites: set[Path] = set()
_run_outs: ContextVar[set[str] | None] = ContextVar("budget_run_outs", default=None)


class _Budget:
    def __init__(self) -> None:
        self.chars = PRECISE_CHARS
        self.seconds = PARSE_SECONDS
        self.charged: set[str] = set()

    def charge(self, text: str) -> bool:
        if not self.charged.isdisjoint((text, text + "\n", text.removesuffix("\n"))):
            return True
        if len(text) > self.chars:
            return False
        self.chars -= len(text)
        self.charged.add(text)
        return True


_budget = _Budget()


@contextmanager
def own_budget(chars: int, deadline: float) -> Iterator[None]:
    global _budget
    saved = _budget
    _budget = _Budget()
    _budget.chars = chars
    _budget.seconds = max(0.0, min(PARSE_SECONDS, deadline - time.monotonic()))
    try:
        yield
    finally:
        _budget = saved


def language_of(path: str) -> str | None:
    resolution = language_index.resolve(path)
    if resolution.kind is not language_index.Kind.CODE:
        return None
    return resolution.language if resolution.language in _layered_languages() else None


def grammar_name(language_name: str) -> str | None:
    grammar = _grammar_table().get(language_index.LanguageName(language_name))
    if grammar is None and language_name in grammar_names():
        return language_name
    return grammar


@lru_cache(maxsize=1)
def _grammar_table() -> dict[str, str]:
    return dict(language_index.load_index(language_index.INDEX_PATH).grammars)


@lru_cache(maxsize=1)
def _layered_languages() -> frozenset[str]:
    index = language_index.load_index(language_index.INDEX_PATH)
    tables = (index.extensions, index.filenames, index.interpreters)
    programming = {
        candidate.language
        for table in tables for candidates in table.values() for candidate in candidates
        if candidate.linguist_type == PROGRAMMING
    }
    return frozenset(programming.intersection(_grammar_table()))


@lru_cache(maxsize=1)
def grammar_names() -> frozenset[str]:
    return frozenset(_grammar_table().values())


def reload_index() -> None:
    language_index.load_index.cache_clear()
    language_index.INDEX_PATH = language_index.active_index_path()
    for index_cache in (_grammar_table, _layered_languages, grammar_names, parse):
        index_cache.cache_clear()


def grammar_parser(grammar: str) -> tuple[_Parser | None, str]:
    return _parser(grammar, config_roots.grammar_cache_root())


def highlights_query(grammar: str) -> str | None:
    pack = _pack()
    return None if pack is None else pack.get_highlights_query(grammar)


def pins() -> dict[str, str]:
    rows = (line.strip().partition("==") for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines())
    return {name.strip(): version.strip() for name, _, version in rows if version}


@contextmanager
def run_out_watch() -> Iterator[set[str]]:
    outer = _run_outs.get()
    reasons: set[str] = set()
    token = _run_outs.set(reasons)
    try:
        yield reasons
    finally:
        _run_outs.reset(token)
        if outer is not None:
            outer.update(reasons)


def layer_for(path: str, language: str, text: str) -> Layer:
    layer = parse(language, text, config_roots.grammar_cache_root())
    if layer.precise:
        return layer
    if layer.reason in BUDGET_REASONS:
        _note_run_out(path, layer.reason)
    else:
        log_reduced_precision(path, grammar_name(language) or language, layer.reason)
    return layer


@lru_cache(maxsize=8)
def parse(language: str, text: str, cache_root: Path) -> Layer:
    grammar = grammar_name(language)
    if grammar is None:
        return lexer_layer(language, NO_GRAMMAR)
    if grammar == PYTHON:
        return python_layer(text)
    parser, reason = _parser(grammar, cache_root)
    if parser is None:
        return lexer_layer(grammar, reason)
    return _budgeted_layer(grammar, text, cache_root)


def _budgeted_layer(language: str, text: str, cache_root: Path) -> Layer:
    if not _budget.charge(text):
        return lexer_layer(language, SIZE_BUDGET)
    if _budget.seconds <= 0:
        return lexer_layer(language, TIME_BUDGET)
    started = time.monotonic()
    try:
        return _tree_layer(language, text, _syntax_tree(language, text, cache_root), started + _budget.seconds)
    except _OverBudget:
        return lexer_layer(language, TIME_BUDGET)
    except Exception:
        return lexer_layer(language, PARSER_FAILED)
    finally:
        _budget.seconds -= time.monotonic() - started


def outline_for(path: str, language: str, text: str) -> Outline | None:
    grammar = grammar_name(language)
    if grammar in (None, PYTHON):
        return None
    layer = layer_for(path, language, text)
    if not layer.precise:
        return None
    try:
        return Outline(_outline(grammar, text, config_roots.grammar_cache_root()), bool(layer.errors))
    except Exception:
        log_reduced_precision(path, grammar, PARSER_FAILED)
        return None


def syntax_tree(language: str, text: str) -> Any:
    grammar = grammar_name(language)
    if grammar is None:
        raise LookupError(NO_GRAMMAR)
    return _syntax_tree(grammar, text, config_roots.grammar_cache_root())


def doc_tree(path: str, language: str, text: str) -> Any | None:
    grammar = grammar_name(language)
    tree, reason = None, NO_GRAMMAR
    if grammar is not None:
        tree, reason = _guarded_tree(grammar, text, config_roots.grammar_cache_root())
    if tree is not None:
        return tree
    if reason in BUDGET_REASONS:
        _note_run_out(path, reason)
    else:
        log_reduced_precision(path, grammar or language, reason)
    return None


def _guarded_tree(grammar: str, text: str, cache_root: Path) -> tuple[Any | None, str]:
    parser, reason = _parser(grammar, cache_root)
    if parser is None:
        return None, reason
    if not _budget.charge(text):
        return None, SIZE_BUDGET
    if _budget.seconds <= 0:
        return None, TIME_BUDGET
    return _timed_tree(grammar, text, cache_root)


def _timed_tree(grammar: str, text: str, cache_root: Path) -> tuple[Any | None, str]:
    started = time.monotonic()
    try:
        tree = _syntax_tree(grammar, text, cache_root)
    except Exception:
        tree = None
    _budget.seconds -= time.monotonic() - started
    if tree is None:
        return None, PARSER_FAILED
    if _budget.seconds < 0:
        return None, TIME_BUDGET
    return tree, ""


@lru_cache(maxsize=4)
def _syntax_tree(language: str, text: str, cache_root: Path) -> Any:
    parser, reason = _parser(language, cache_root)
    if parser is None:
        raise LookupError(reason)
    return parser.parse(text.encode("utf-8", "replace"))


@lru_cache(maxsize=4)
def _outline(language: str, text: str, cache_root: Path) -> tuple[Shape, ...]:
    walk = _OutlineWalk(language, text, _Offsets(text))
    walk.collect(_syntax_tree(language, text, cache_root).root_node)
    return tuple(sorted(walk.shapes, key=lambda shape: (shape.start, -shape.end)))


def _is_first_note(path: str, *labels: str) -> bool:
    key = (str(real_path(path)), *labels)
    is_first = key not in _logged
    _logged.add(key)
    return is_first


def _sibling(name: str) -> ModuleType:
    return import_module(__package__ + "." + name if __package__ else name)


def _note_run_out(path: str, reason: str) -> None:
    reasons = _run_outs.get()
    if reasons is not None:
        reasons.add(reason)
    if not _is_first_note(path, reason):
        return
    try:
        recorder = _sibling("not_checked")
    except ImportError as error:
        sys.stderr.write(f"ADW Lite left {path} unchecked ({reason}): {error}\n")
        return
    recorder.record_not_checked("language_layer", path, reason)


def log_reduced_precision(path: str, language: str, reason: str) -> None:
    if not _is_first_note(path, language, reason):
        return
    try:
        reporting = _sibling("reporting")
        reporting.append_row({
            "ts": reporting.now_iso(), "hook": "language_layer", "event": "reduced_precision",
            "path": path, "language": language, "reason": reason,
        })
    except Exception as error:
        print(f"ADW Lite scanned {path} with the fallback lexer ({reason}): {error}", file=sys.stderr)


@lru_cache(maxsize=64)
def _parser(language: str, cache_root: Path) -> tuple[_Parser | None, str]:
    try:
        return _load_parser(language, cache_root)
    except Exception:
        return None, PARSER_FAILED


def _load_parser(language: str, cache_root: Path) -> tuple[_Parser | None, str]:
    pack = _pack()
    if pack is None:
        return None, LIBRARY_MISSING
    if not _pinned():
        return None, VERSION_MISMATCH
    reason = _grammar_state(pack, cache_root, language)
    return (pack.get_parser(language), "") if not reason else (None, reason)


def _pack() -> ModuleType | None:
    pack = _imported_pack()
    return None if pack is None or _is_borrowed(pack) else pack


def _imported_pack() -> ModuleType | None:
    try:
        return import_module(PACK)
    except ImportError:
        pass
    site = _environment_site()
    if site is None:
        return None
    sys.path.append(str(site))
    _borrowed_sites.add(site.resolve())
    try:
        return import_module(PACK)
    except ImportError:
        return None


def _is_borrowed(pack: ModuleType) -> bool:
    origin = getattr(pack, "__file__", None)
    if origin is None:
        return False
    pack_site = Path(origin).resolve().parents[1]
    site = _environment_site()
    return pack_site in _borrowed_sites and (site is None or site.resolve() != pack_site)


def _environment_site() -> Path | None:
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site = config_roots.language_environment() / "lib" / version / "site-packages"
    return site if (site / PACK).is_dir() else None


def _pinned() -> bool:
    parser_distributions = _parser_distributions()
    gated = {
        name: version for name, version in pins().items()
        if _canonical(name) in parser_distributions
    }
    return _canonical(PACK_DISTRIBUTION) in map(_canonical, gated) and all(
        _installed_version(name) == version for name, version in gated.items()
    )


def _parser_distributions() -> frozenset[str]:
    requirements = (line for line in _declared_requirements() if "extra ==" not in line)
    names = (match[0] for line in requirements if (match := REQUIREMENT_NAME_RE.match(line)))
    return frozenset({_canonical(PACK_DISTRIBUTION), *map(_canonical, names)})


def _declared_requirements() -> list[str]:
    try:
        return metadata.requires(PACK_DISTRIBUTION) or []
    except metadata.PackageNotFoundError:
        pass
    site = _environment_site()
    if site is None:
        return []
    found = next(iter(metadata.distributions(name=PACK_DISTRIBUTION, path=[str(site)])), None)
    return (found.requires or []) if found else []


def _canonical(distribution: str) -> str:
    return re.sub(r"[-_.]+", "-", distribution).lower()


def _installed_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        pass
    site = _environment_site()
    origin = getattr(sys.modules.get(PACK), "__file__", None)
    if site is None or origin is None or Path(origin).resolve().parents[1] != site.resolve():
        return None
    found = next(iter(metadata.distributions(name=name, path=[str(site)])), None)
    return found.version if found else None


def _grammar_state(pack: ModuleType, cache: Path, language: str) -> str:
    try:
        pack.configure(pack.PackConfig(cache_dir=str(cache)))
        grammar_is_cached = language in pack.downloaded_languages()
    except Exception:
        return DOWNLOAD_FAILED
    return "" if grammar_is_cached else _missing_grammar_reason(cache, language)


def _missing_grammar_reason(cache: Path, language: str) -> str:
    cache_can_fill = cache.is_dir() or not cache.exists()
    grammar_can_arrive = cache_can_fill and not _has_failed_setup_fetch(language)
    return DOWNLOAD_PENDING if grammar_can_arrive else DOWNLOAD_FAILED


def _has_failed_setup_fetch(language: str) -> bool:
    record = _sibling("first_run").read_record()
    return language in record.get("requested", []) and language not in record.get("fetched", [])


