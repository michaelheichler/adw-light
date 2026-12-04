from __future__ import annotations

import bisect
import re

try:
    from . import language_index
    from .language_policy import LanguageName
except ImportError:
    import language_index
    from language_policy import LanguageName

JAVASCRIPT_LANGUAGES = frozenset(map(LanguageName, ("JavaScript", "TypeScript", "TSX")))
_QUOTES = "'\"`"
_CONTROL_WORDS = frozenset({"if", "for", "while", "switch", "catch", "with", "return", "else", "do", "try", "finally"})
_FUNCTION_HEADER_RE = re.compile(r"\bfunction\b[\s*]*(?P<name>[\w$]*)\s*(?:<[^>]*>)?\s*\([^)]*\)[^=]*$")
_ARROW_HEADER_RE = re.compile(r"=>\s*$")
_ARROW_NAME_RE = re.compile(r"(?P<name>[\w$]+)\s*(?::[^=]+)?=\s*(?:async\b)?")
_METHOD_HEADER_RE = re.compile(
    r"^(?:(?:async|static|get|set|public|private|protected|override|readonly)\s+)*\*?\s*"
    r"(?P<name>[\w$]+)\s*(?:<[^>]*>)?\s*\([^)]*\)\s*(?::[^{]+)?$"
)


def is_javascript_language(path: str) -> bool:
    return language_index.resolve(path).language in JAVASCRIPT_LANGUAGES


def _skip_quoted(text: str, index: int) -> int:
    quote = text[index]
    index += 1
    while index < len(text) and text[index] != quote:
        index += 2 if text[index] == "\\" else 1
    return min(index + 1, len(text))


def _end_after(text: str, needle: str, start: int) -> int:
    end = text.find(needle, start)
    return len(text) if end < 0 else end + len(needle)


REGEX_KEYWORD = re.compile(r"\b(return|throw|yield|await|case|delete|void|typeof|instanceof|in|of)\Z")


def _regex_end(text: str, index: int) -> int | None:
    end = index
    while end and text[end - 1].isspace():
        end -= 1
    previous = text[end - 1] if end else "="
    keyword = REGEX_KEYWORD.search(text, max(0, end - len("instanceof")), end)
    if previous not in "=(:,[!&|?;{}" and keyword is None:
        return None
    cursor, in_class = index + 1, False
    while cursor < len(text) and text[cursor] not in "\r\n":
        character = text[cursor]
        if character == "\\":
            cursor += 2
            continue
        if character == "/" and not in_class:
            cursor += 1
            while cursor < len(text) and text[cursor].isalpha():
                cursor += 1
            return cursor
        if character == "[":
            in_class = True
        elif character == "]":
            in_class = False
        cursor += 1
    return None


def _masked_end(text: str, index: int, javascript: bool) -> int | None:
    pair = text[index:index + 2]
    if pair == "//":
        return _end_after(text, "\n", index) - 1 if "\n" in text[index:] else len(text)
    if pair == "/*":
        return _end_after(text, "*/", index + 2)
    if javascript and text[index] == "/":
        return _regex_end(text, index)
    return _skip_quoted(text, index) if text[index] in _QUOTES else None


def masked_code(text: str, *, javascript: bool = False) -> str:
    out = list(text)
    index = 0
    while index < len(text):
        end = _masked_end(text, index, javascript)
        if end is None:
            index += 1
            continue
        out[index:end] = [character if character == "\n" else " " for character in text[index:end]]
        index = end
    return "".join(out)


def _function_name(header: str) -> str | None:
    header = " ".join(header.split())
    if found := _FUNCTION_HEADER_RE.search(header):
        return found.group("name") or "anonymous"
    if _ARROW_HEADER_RE.search(header):
        found = _ARROW_NAME_RE.search(header)
        return found.group("name") if found else "anonymous"
    found = _METHOD_HEADER_RE.match(header)
    if found and found.group("name") not in _CONTROL_WORDS:
        return found.group("name")
    return None


def _header_start(code: str, brace: int) -> int:
    start = max(code.rfind(mark, 0, brace) for mark in ";{}") + 1
    while start < brace and code[start].isspace():
        start += 1
    return start


def _brace_pairs(code: str) -> list[tuple[int, int]]:
    stack: list[int] = []
    pairs: list[tuple[int, int]] = []
    for index, character in enumerate(code):
        if character == "{":
            stack.append(index)
        elif character == "}" and stack:
            pairs.append((stack.pop(), index))
    return pairs


def block_ends(text: str, *, javascript: bool = False) -> dict[int, int]:
    return dict(_brace_pairs(masked_code(text, javascript=javascript)))


def long_brace_functions(text: str, limit: int) -> list[tuple[int, str, int]]:
    code = masked_code(text, javascript=True)
    newlines = [index for index, character in enumerate(code) if character == "\n"]
    found: list[tuple[int, str, int]] = []
    for opening, closing in _brace_pairs(code):
        start = _header_start(code, opening)
        name = _function_name(code[start:opening])
        first = bisect.bisect_left(newlines, start) + 1
        span = bisect.bisect_left(newlines, closing) + 2 - first
        if name is not None and span > limit:
            found.append((first, name, span))
    return sorted(found)
