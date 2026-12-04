from __future__ import annotations

import ast
import bisect
import functools
import re
from collections.abc import Collection, Iterator
from pathlib import PurePath
from typing import NamedTuple

try:
    from . import language_index
    from .brace_functions import _brace_pairs, block_ends, masked_code
    from .declaration_mask import declaration_view
    from .language_policy import LanguageName
except ImportError:
    import language_index
    from brace_functions import _brace_pairs, block_ends, masked_code
    from declaration_mask import declaration_view
    from language_policy import LanguageName

PYTHON = "python"
RUST = "rust"
JAVASCRIPT = "javascript"
LANGUAGES = {
    LanguageName("Python"): PYTHON,
    LanguageName("Rust"): RUST,
    **dict.fromkeys(map(LanguageName, ("TypeScript", "TSX", "JavaScript")), JAVASCRIPT),
}
_JS_PATH_RE = re.compile(r"\.(?:test|spec|cy)\.[jt]sx?$", re.IGNORECASE)
_JS_TEST_RE = re.compile(r"(?<![\w$.])(?P<kind>test|it|describe)(?:\.(?:only|skip|todo))?\s*\(")
_JS_CALLBACK_RE = re.compile(r"=>\s*\{|\bfunction\s*\w*\s*\([^)]*\)\s*\{")
_JS_ASSERT_RE = re.compile(r"(?<![\w$.])(?:(?:expect|assert)\s*\(|assert\s*\.\s*\w+\s*\()")
_RUST_TEST_RE = re.compile(
    r"#\[\s*(?:tokio\s*::\s*)?test\b[^\]]*\]"
    r"(?:\s*#\[[^\]]*\])*\s*"
    r"(?:pub(?:\s*\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+(?P<name>\w+)"
)
_CFG_TEST_RE = re.compile(r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]")
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
PARSER_OVERFLOW = "parser_overflow"
SYNTAX_ERROR = "syntax_error"


class ParsedPython(NamedTuple):
    tree: ast.Module | None
    gap: str = ""

    @property
    def overflow(self) -> bool:
        return self.gap == PARSER_OVERFLOW


class Unit(NamedTuple):
    path: str
    name: str
    start: int
    end: int
    body: str
    language: str
    attributes: str = ""
    shapes: tuple = ()
    offset: int = 0


def linguist_names(path: str) -> tuple[LanguageName, ...]:
    index = language_index.load_index(language_index.INDEX_PATH)
    extension_candidates = (
        candidate.language
        for suffix in language_index.dotted_suffixes(PurePath(path).name)
        for candidate in index.extensions.get(suffix, ())
    )
    resolved = language_index.resolve(path, index=index).language
    return tuple(name for name in dict.fromkeys((resolved, *extension_candidates)) if name)


def table_language(table: Collection[LanguageName], path: str) -> LanguageName | None:
    return next((name for name in linguist_names(path) if name in table), None)


def language_of(path: str) -> str | None:
    name = table_language(LANGUAGES, path)
    language = None if name is None else LANGUAGES[name]
    if language == JAVASCRIPT and not _JS_PATH_RE.search(path):
        return None
    return language


def extract(path: str, text: str) -> list[Unit]:
    language = language_of(path)
    if language == PYTHON:
        return _python_units(path, text) if "def test_" in text else []
    if language == RUST:
        return _rust_units(path, text)
    if language == JAVASCRIPT:
        return list(_javascript_units(path, text))
    return []


def _call_end(code: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(code)):
        if code[index] == "(":
            depth += 1
        elif code[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return opening


@functools.lru_cache(maxsize=8)
def _javascript_units(path: str, text: str) -> tuple[Unit, ...]:
    code = masked_code(text, javascript=True)
    ends = dict(_brace_pairs(code))
    newlines = [index for index, character in enumerate(code) if character == "\n"]
    units = []
    for found in _JS_TEST_RE.finditer(code):
        end = _call_end(code, found.end() - 1)
        callback = _JS_CALLBACK_RE.search(code, found.end(), end)
        if callback is None or found.group("kind") == "describe":
            continue
        closing = ends.get(callback.end() - 1)
        if closing is None:
            continue
        header = text[found.start():callback.start()].split(",", 1)[0].strip()
        start = bisect.bisect_left(newlines, found.start()) + 1
        stop = bisect.bisect_left(newlines, closing) + 1
        units.append(Unit(path, header, start, stop, text[found.start():closing + 1], JAVASCRIPT))
    return tuple(units)


def _javascript_expression_end(code: str, start: int) -> int:
    stack = []
    for index in range(start, len(code)):
        char = code[index]
        if not stack and char in ";,)]}":
            return index
        if char in "([{":
            stack.append(char)
        elif char in ")]}":
            stack.pop()
    return len(code)


def javascript_scope(unit: Unit) -> str:
    code = masked_code(unit.body, javascript=True)
    ends = block_ends(unit.body, javascript=True)
    callbacks = list(_JS_CALLBACK_RE.finditer(code))
    out = list(code)
    for callback in callbacks[1:]:
        opening = callback.end() - 1
        closing = ends.get(opening)
        if closing is not None:
            out[callback.start():closing + 1] = ["\n" if char == "\n" else " "
                                               for char in code[callback.start():closing + 1]]
    for arrow in re.finditer(r"=>\s*(?!\s*\{)", code):
        end = _javascript_expression_end(code, arrow.end())
        out[arrow.start():end] = ["\n" if char == "\n" else " " for char in code[arrow.start():end]]
    return "".join(out)


def javascript_assertions(code: str) -> list[int]:
    return [found.start() for found in _JS_ASSERT_RE.finditer(code)]


def _python_tests(
    body: list[ast.stmt], lines: list[str], outer: str = "",
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str]]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from _python_tests(node.body, lines, outer + _decorator_text(node, lines))
        if isinstance(node, _FUNCTIONS) and node.name.startswith("test_"):
            yield node, outer + _decorator_text(node, lines)


def _decorator_text(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, lines: list[str]) -> str:
    if not node.decorator_list:
        return ""
    first = min(decorator.lineno for decorator in node.decorator_list)
    return "".join(line + "\n" for line in lines[first - 1:node.lineno - 1])


@functools.lru_cache(maxsize=8)
def parsed_python(text: str) -> ParsedPython:
    try:
        return ParsedPython(ast.parse(text))
    except (MemoryError, RecursionError):
        return ParsedPython(None, PARSER_OVERFLOW)
    except (SyntaxError, ValueError):
        return ParsedPython(None, SYNTAX_ERROR)


def _python_units(path: str, text: str) -> list[Unit]:
    tree = parsed_python(text).tree
    if tree is None:
        return []
    lines = text.splitlines()
    return [
        Unit(path, node.name, node.lineno, node.end_lineno or node.lineno,
             "\n".join(lines[node.lineno - 1:node.end_lineno]), PYTHON, decorators)
        for node, decorators in _python_tests(tree.body, lines)
    ]


def _rust_units(path: str, text: str) -> list[Unit]:
    visible = declaration_view(text, ".rs")
    ends = dict(_brace_pairs(visible))
    openings = sorted(ends)
    newlines = [index for index, character in enumerate(text) if character == "\n"]
    units: list[Unit] = []
    for found in _RUST_TEST_RE.finditer(visible):
        position = bisect.bisect_left(openings, found.end())
        if position == len(openings):
            continue
        header = text.rfind("\n", 0, found.start("name")) + 1
        closing = ends[openings[position]]
        start = bisect.bisect_left(newlines, header) + 1
        end = bisect.bisect_left(newlines, closing) + 1
        attributes = text[_attributes_start(text, found.start()):header]
        units.append(Unit(path, found.group("name"), start, end, text[header:closing + 1], RUST, attributes))
    return units


def _attributes_start(text: str, test_attribute: int) -> int:
    start = text.rfind("\n", 0, test_attribute) + 1
    while start:
        above = text.rfind("\n", 0, start - 1) + 1
        if not text[above:start].lstrip().startswith("#["):
            break
        start = above
    return start


def rust_cfg_test_blocks(text: str) -> list[str]:
    return [text[start:end] for start, end in rust_cfg_test_spans(declaration_view(text, ".rs"))]


def rust_cfg_test_spans(visible: str) -> list[tuple[int, int]]:
    ends = dict(_brace_pairs(visible))
    openings = sorted(ends)
    spans: list[tuple[int, int]] = []
    for found in _CFG_TEST_RE.finditer(visible):
        position = bisect.bisect_left(openings, found.end())
        stop = visible.find(";", found.end())
        if position < len(openings) and not 0 <= stop < openings[position]:
            spans.append((found.start(), ends[openings[position]] + 1))
        else:
            spans.append((found.start(), stop + 1 if stop >= 0 else len(visible)))
    return spans
