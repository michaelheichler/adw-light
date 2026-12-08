from __future__ import annotations

import re
from collections.abc import Iterator
from enum import StrEnum
from typing import NamedTuple

SECTION_LABEL_RE = re.compile(
    r"^(?:args|arguments|parameters|params|keyword args|returns?|yields?|raises?|"
    r"attributes|examples?|see also):$",
    re.IGNORECASE,
)


class LineClass(StrEnum):
    BLANK = "blank"
    TAG_ONLY = "tag_only"
    TAG_WITH_PROSE = "tag_with_prose"
    PROSE = "prose"


class TagLine(NamedTuple):
    kind: LineClass
    prose: str


_TAG = re.compile(r"[@\\][A-Za-z][A-Za-z0-9_-]*")
_XML_TAG = re.compile(r'''</?(?P<name>[A-Za-z][\w.:-]*)(?:\s(?:[^<>"']|"[^"]*"|'[^']*')*+)?/?>''')
_PLAIN = re.compile(r"[a-z]+(?:['\u2019][a-z]+)*[.,;:!?]?")
_CAPITALIZED = re.compile(r"[A-Z][a-z]+(?:['\u2019][a-z]+)*[.,;:!?]?")
_VARIABLE = re.compile(r"(?:\.\.\.|&)?\$[^\W\d]\w*")
_CLOSE = {"<": ">", "[": "]", "{": "}", "(": ")"}
_LINE_MARKER = re.compile(r"^(?:///|//!|//|#)")
_QUOTES = re.compile(r'''(?i)^[ru]?("""|'{3})''')
_STRING_FRAME = re.compile(r'''(?i)^[bfrtu]{0,2}(?P<quote>"""|'{3}|"|')''')
_ESCAPED_QUOTE = re.compile(r'''\\([\\'"])''')
_CLOSING_TAG_TAIL = re.compile(r"</[A-Za-z][\w.:-]*\s*>\s*")
CLOSING_TAG_OPENER = "</"
ESCAPED_BACKSLASH = "\\"


def _tokens(text: str) -> Iterator[str]:
    closing: list[str] = []
    start = 0
    for offset, char in enumerate(text):
        if char in _CLOSE:
            closing.append(_CLOSE[char])
            continue
        if closing and char == closing[-1]:
            closing.pop()
            continue
        if closing or not char.isspace():
            continue
        if start < offset:
            yield text[start:offset]
        start = offset + 1
    if closing:
        yield from text[start:].split()
    elif start < len(text):
        yield text[start:]


def _is_prose_word(word: str) -> bool:
    return bool(_PLAIN.fullmatch(word) or _CAPITALIZED.fullmatch(word))


def _description_start(words: list[str]) -> int | None:
    plain_indexes = [index for index, word in enumerate(words) if _PLAIN.fullmatch(word)]
    if not plain_indexes:
        return None
    first_plain, last_plain = plain_indexes[0], plain_indexes[-1]
    return next(
        index for index, word in enumerate(words)
        if index == first_plain or (index < last_plain and _CAPITALIZED.fullmatch(word))
    )


def _tag_description(text: str) -> str:
    words = list(_tokens(text))
    variable = next((index for index, word in enumerate(words) if _VARIABLE.fullmatch(word)), None)
    after_variable = variable is not None
    tail = words[variable + 1:] if variable is not None else words
    start = _description_start(tail)
    kept = [word for word in tail[start:] if word != "-"] if start is not None else []
    prose_word_count = sum(1 for word in kept if _is_prose_word(word))
    return " ".join(kept) if prose_word_count >= (1 if after_variable else 2) else ""


def _element_description(text: str) -> str:
    words = list(_tokens(text))
    start = next((index for index, word in enumerate(words) if _is_prose_word(word)), None)
    return " ".join(word for word in words[start:] if word != "-") if start is not None else ""


def classify_tag_line(body: str) -> TagLine:
    line = body.strip()
    if not line:
        return TagLine(LineClass.BLANK, "")
    if SECTION_LABEL_RE.fullmatch(line):
        return TagLine(LineClass.TAG_ONLY, "")
    if tag := _TAG.match(line):
        description = _tag_description(line[tag.end():])
    elif element := _XML_TAG.match(line):
        description = _element_description(_without_closing_tags(line[element.end():]))
    else:
        return TagLine(LineClass.PROSE, _without_closing_tags(body))
    kind = LineClass.TAG_WITH_PROSE if description else LineClass.TAG_ONLY
    return TagLine(kind, description)


def _without_closing_tags(body: str) -> str:
    prose_end = len(body)
    while (opener := body.rfind(CLOSING_TAG_OPENER, 0, prose_end)) >= 0:
        if not _CLOSING_TAG_TAIL.fullmatch(body, opener, prose_end):
            break
        prose_end = opener
    return body[:prose_end].rstrip() if prose_end < len(body) else body


def comment_body_lines(comment: str, *, docstring: bool = False) -> list[str]:
    lines = [line.strip() for line in comment.splitlines()]
    framed = _string_framed(lines) if docstring and lines else None
    body_lines = framed if framed is not None else _unframed(lines)
    return [line.strip() for line in body_lines]


def _unframed(lines: list[str]) -> list[str]:
    if not lines:
        return []
    if frame := _QUOTES.match(lines[0]):
        return _triple_quote_lines(lines, frame)
    if lines[0].startswith("/*"):
        return _block_comment_lines(lines)
    return [_LINE_MARKER.sub("", line) for line in lines]


def _triple_quote_lines(lines: list[str], frame: re.Match[str]) -> list[str]:
    opened = [lines[0][frame.end():], *lines[1:]]
    opened[-1] = opened[-1].removesuffix(frame[1])
    return opened


def _block_comment_lines(lines: list[str]) -> list[str]:
    opened = [*lines[:-1], lines[-1].removesuffix("*/")]
    opened[0] = opened[0].removeprefix("/*").removeprefix("!")
    return [line.removeprefix("*") for line in opened]


def _string_framed(lines: list[str]) -> list[str] | None:
    frame = _STRING_FRAME.match(lines[0])
    if frame is None:
        return None
    framed = [lines[0][frame.end():], *lines[1:]]
    if not framed[-1].endswith(frame["quote"]):
        return None
    framed[-1] = framed[-1].removesuffix(frame["quote"])
    return [_ESCAPED_QUOTE.sub(_unescaped_quote, line) for line in framed]


def _unescaped_quote(escape: re.Match[str]) -> str:
    return escape[0] if escape[1] == ESCAPED_BACKSLASH else escape[1]


def is_tag_only_comment(comment: str) -> bool:
    kinds = {classify_tag_line(line).kind for line in comment_body_lines(comment) if line}
    return kinds == {LineClass.TAG_ONLY}
