from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Iterable, Iterator
from functools import lru_cache
from importlib import import_module
from typing import Any, NamedTuple

try:
    from . import language_layer
    from .tree_layer_walk import _Offsets
except ImportError:
    import language_layer
    from tree_layer_walk import _Offsets

BINDING = "tree_sitter"
COMMENT_CAPTURE = "comment"
NO_GRAMMAR = language_layer.NO_GRAMMAR
SHEBANG = "#!"
LINE_ENDS = "\r\n"
SCRIPT_HOSTS = frozenset({"HTML", "Vue", "Svelte"})
SCRIPT_ELEMENT = "script_element"
SCRIPT_BODY = "raw_text"
SCRIPT_TAG = "start_tag"
LANG_ATTR_RE = re.compile(r"""\blang\s*=\s*["']?(\w+)""", re.IGNORECASE)
SCRIPT_LANGUAGES = {"ts": "TypeScript", "typescript": "TypeScript", "tsx": "TSX"}
DEFAULT_SCRIPT = "JavaScript"

type CharRange = tuple[int, int]


class Span(NamedTuple):
    start_line: int
    start_column: int
    end_line: int
    end_column: int


class CommentSpans(NamedTuple):
    comments: tuple[Span, ...]
    directives: tuple[Span, ...] = ()
    reason: str = ""


def comment_spans(language_name: str, text: str) -> CommentSpans:
    ranges, reason = _comment_ranges(language_name, text)
    lines = _Lines(text)
    directives = tuple(found for found in ranges if _is_directive(text, found))
    comments = tuple(found for found in ranges if found not in directives)
    return CommentSpans(lines.spans(comments), lines.spans(directives), reason)


def script_language(opening_tag: str) -> str:
    attribute = LANG_ATTR_RE.search(opening_tag)
    return SCRIPT_LANGUAGES.get(attribute.group(1).lower(), DEFAULT_SCRIPT) if attribute else DEFAULT_SCRIPT


def _comment_ranges(language_name: str, text: str) -> tuple[tuple[CharRange, ...], str]:
    grammar = language_layer.grammar_name(language_name)
    if grammar is None:
        return (), NO_GRAMMAR
    parser, reason = language_layer.grammar_parser(grammar)
    if parser is None:
        return (), reason
    try:
        root = parser.parse(text.encode("utf-8", "replace")).root_node
        nodes = _query_comments(grammar, parser.language, root) or tuple(_matching(root, _is_comment_node))
    except ValueError:
        return (), language_layer.PARSER_FAILED
    offsets = _Offsets(text)
    ranges = {_trimmed(text, offsets.char(node.start_byte), offsets.char(node.end_byte)) for node in nodes}
    reasons = [reason]
    if language_name in SCRIPT_HOSTS:
        for body_ranges, body_reason in _script_ranges(text, offsets, root):
            ranges.update(body_ranges)
            reasons.append(body_reason)
    return tuple(sorted(ranges)), next(filter(None, reasons), "")


def _script_ranges(text: str, offsets: _Offsets, root: Any) -> Iterator[tuple[tuple[CharRange, ...], str]]:
    for element in _matching(root, _is_script_element):
        tags = [child for child in element.children if child.type == SCRIPT_TAG]
        bodies = [child for child in element.children if child.type == SCRIPT_BODY]
        if not bodies:
            continue
        opening = text[offsets.char(tags[0].start_byte):offsets.char(tags[0].end_byte)] if tags else ""
        start, end = offsets.char(bodies[0].start_byte), offsets.char(bodies[0].end_byte)
        body_ranges, reason = _comment_ranges(script_language(opening), text[start:end])
        yield tuple((start + first, start + last) for first, last in body_ranges), reason


def _matching(root: Any, is_match: Callable[[Any], bool]) -> Iterator[Any]:
    pending = [root]
    while pending:
        node = pending.pop()
        if is_match(node):
            yield node
        else:
            pending.extend(reversed(node.children))


def _is_comment_node(node: Any) -> bool:
    return node.is_named and COMMENT_CAPTURE in node.type.lower()


def _is_script_element(node: Any) -> bool:
    return node.type == SCRIPT_ELEMENT


def _trimmed(text: str, start: int, end: int) -> CharRange:
    return start, start + len(text[start:end].rstrip(LINE_ENDS))


def _is_directive(text: str, found: CharRange) -> bool:
    return found[0] == 0 and text.startswith(SHEBANG)


def _query_comments(grammar: str, language: Any, root: Any) -> tuple[Any, ...]:
    query = _comment_query(grammar, language)
    if query is None:
        return ()
    captures = import_module(BINDING).QueryCursor(query).captures(root)
    found = {
        (node.start_byte, node.end_byte): node
        for name, nodes in captures.items() if _is_comment_capture(name)
        for node in nodes
    }
    return tuple(found.values())


@lru_cache(maxsize=64)
def _comment_query(grammar: str, language: Any) -> Any:
    source = language_layer.highlights_query(grammar)
    if not source or "@" + COMMENT_CAPTURE not in source:
        return None
    return import_module(BINDING).Query(language, source)


def _is_comment_capture(name: str) -> bool:
    return name == COMMENT_CAPTURE or name.startswith(COMMENT_CAPTURE + ".")


class _Lines:
    def __init__(self, text: str) -> None:
        self.starts = [0, *(index + 1 for index, character in enumerate(text) if character == "\n")]

    def spans(self, ranges: Iterable[CharRange]) -> tuple[Span, ...]:
        return tuple(Span(*self.point(start), *self.point(end)) for start, end in ranges)

    def point(self, offset: int) -> tuple[int, int]:
        line = bisect.bisect_right(self.starts, offset) - 1
        return line, offset - self.starts[line]
