from __future__ import annotations

import re
from itertools import pairwise
from shlex import quote
from sys import maxsize

try:
    from .shell_text import ANSI_C_QUOTE, DOUBLE_QUOTE, SINGLE_QUOTE
except ImportError:
    import shell_text

    ANSI_C_QUOTE = shell_text.ANSI_C_QUOTE
    DOUBLE_QUOTE, SINGLE_QUOTE = shell_text.DOUBLE_QUOTE, shell_text.SINGLE_QUOTE

QUOTED_OR_ESCAPED = re.compile(rf"\\.|{ANSI_C_QUOTE}?|{SINGLE_QUOTE}?|{DOUBLE_QUOTE}?", re.DOTALL)
BRACE_SKIP_RE = re.compile(r"""\\$|[*?\[]|^[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=""", re.ASCII)
INTEGER = r"[+-]?[0-9]+"
SEQUENCE_RE = re.compile(
    rf"(?:({INTEGER})\.\.({INTEGER})|([A-Za-z])\.\.([A-Za-z]))(?:\.\.({INTEGER}))?"
)
PADDED_RE = re.compile(r"-?0[0-9]")
LOOP_VALUE_RE = re.compile(r"[\w./@%+,:=-]+", re.ASCII)
NAME_RE = re.compile(r"[A-Za-z_]\w*", re.ASCII)
SPLITTER_RE = re.compile(r"\bIFS\b")
REDIRECT_TAIL_RE = re.compile(r"(?:[<>]|>[&|])$")
BRACE_MARK_RE = re.compile(r"[{}]")
GROUP_GLOB = "*"
MAX_WORDS = 128
MAX_BRACE_WORD = 512
LOOP_OPENERS = frozenset({";", "&&", "||", "(", "&"})
LOOP_CLOSERS = frozenset({";", "&&", "||", ")"})
COMMAND_STARTERS = LOOP_OPENERS | LOOP_CLOSERS | {"|", "|&", "{", "!"}
NESTED_WORDS = frozenset({"for", "while", "until", "select", "do", "done", "case", "esac", "function", "in"})
REBINDING_WORDS = frozenset({
    "read", "unset", "declare", "local", "export", "typeset", "readonly", "mapfile", "readarray",
    "getopts", "let", "eval", "source", "printf", "wait", "coproc", "trap",
})


def unfolded(tokens: list[str], unroll: bool = True) -> list[str]:
    words: list[str] = []
    for position, token in enumerate(tokens):
        redirected = "<" in token or ">" in token or (position and REDIRECT_TAIL_RE.search(tokens[position - 1]))
        words += [token] if redirected else _bounded_words(token)
    return _unrolled(words) if unroll and not any(SPLITTER_RE.search(word) for word in words) else words


def brace_words(token: str) -> list[str]:
    words = _limited_expansion(token)
    return [token] if words is None else words


def _bounded_words(token: str) -> list[str]:
    words = _limited_expansion(token)
    return _glob_words(token) if words is None else words


def _limited_expansion(token: str) -> list[str] | None:
    if "{" not in token or "$" in token or "`" in token:
        return [token]
    syntax = brace_syntax(token)
    if BRACE_SKIP_RE.search(syntax):
        return [token]
    words = None if len(token) > MAX_BRACE_WORD else _expanded(token, syntax)
    if words is None or len(words) > MAX_WORDS:
        return None
    return [token] if "" in words else words


def _glob_words(word: str) -> list[str]:
    syntax = brace_syntax(word)
    groups = [group for group in _outer_groups(syntax) if _is_expandable(syntax, group)]
    narrowed = _globbed(word, [group for group in groups if _is_oversized(word, syntax, group)])
    words = None if len(narrowed) > MAX_BRACE_WORD else _expanded(narrowed, brace_syntax(narrowed))
    return words if words and "" not in words else [_globbed(word, groups)]


def _is_expandable(syntax: str, group: tuple[int, int]) -> bool:
    start, end = group
    body = syntax[start + 1:end]
    return "," in body or ".." in body


def _is_oversized(word: str, syntax: str, group: tuple[int, int]) -> bool:
    start, end = group
    span = slice(start, end + 1)
    return end - start > MAX_BRACE_WORD or _expanded(word[span], syntax[span]) is None


def _globbed(word: str, groups: list[tuple[int, int]]) -> str:
    pieces: list[str] = []
    cursor = 0
    for start, end in groups:
        gap = word[cursor:start]
        pieces += [gap, GROUP_GLOB] if gap or pieces[-1:] != [GROUP_GLOB] else []
        cursor = end + 1
    return "".join([*pieces, word[cursor:]])


def _outer_groups(syntax: str) -> list[tuple[int, int]]:
    opened: list[int] = []
    closed: list[tuple[int, int]] = []
    for mark in BRACE_MARK_RE.finditer(syntax):
        if mark.group() == "{":
            opened.append(mark.start())
            continue
        if opened:
            closed.append((opened.pop(), mark.start()))
    outer: list[tuple[int, int]] = []
    for group in sorted(closed):
        if not outer or group[0] > outer[-1][1]:
            outer.append(group)
    return outer


def brace_syntax(word: str) -> str:
    return QUOTED_OR_ESCAPED.sub(lambda match: match.group()[0].ljust(len(match.group())), word)


def _expanded(word: str, syntax: str) -> list[str] | None:
    groups = (_group(syntax, start) for start, char in enumerate(syntax) if char == "{")
    group = next((found for found in groups if found is not None), None)
    if group is None:
        return [word]
    start, end, commas = group
    if commas:
        choices = _alternatives(word, syntax, [start, *commas, end])
    else:
        choices = _sequence(word[start + 1:end])
    if choices is None:
        return None
    tails = _expanded(word[end + 1:], syntax[end + 1:])
    if tails is None or len(choices) * len(tails) > MAX_WORDS:
        return None
    return [word[:start] + choice + tail for choice in choices for tail in tails]


def _alternatives(word: str, syntax: str, cuts: list[int]) -> list[str] | None:
    found: list[str] = []
    for left, right in pairwise(cuts):
        item = slice(left + 1, right)
        inner = _expanded(word[item], syntax[item])
        if inner is None or len(found) + len(inner) > MAX_WORDS:
            return None
        found.extend(inner)
    return found


def _sequence(body: str) -> list[str] | None:
    match = SEQUENCE_RE.fullmatch(body)
    if match is None:
        return ["{" + body + "}"]
    first, last, first_letter, last_letter, step_text = match.groups()
    start, stop = (ord(first_letter), ord(last_letter)) if first_letter else (int(first), int(last))
    step = int(step_text or "1")
    if not all(-maxsize - 1 <= value <= maxsize for value in (start, stop, step)):
        return ["{" + body + "}"]
    stride = abs(step) or 1
    if abs(stop - start) // stride >= MAX_WORDS:
        return None
    direction = 1 if start <= stop else -1
    values = range(start, stop + direction, direction * stride)
    if first_letter:
        return [quote(chr(value)) if chr(value) != "\\" else "''" for value in values]
    width = max(len(first), len(last)) if PADDED_RE.match(first) or PADDED_RE.match(last) else 0
    return [str(value).zfill(width) for value in values]


def _group(word: str, start: int) -> tuple[int, int, list[int]] | None:
    if word[start] != "{":
        return None
    depth, commas = 0, []
    for index in range(start, len(word)):
        char = word[index]
        depth += {"{": 1, "}": -1}.get(char, 0)
        if char == "," and depth == 1:
            commas.append(index)
        if depth == 0:
            expandable = commas or SEQUENCE_RE.fullmatch(word, start + 1, index)
            return (start, index, commas) if expandable else None
    return None


def _unrolled(tokens: list[str]) -> list[str]:
    for start, token in enumerate(tokens):
        if token != "for" or (start and tokens[start - 1] not in LOOP_OPENERS):
            continue
        loop = _loop(tokens, start)
        if loop is None:
            continue
        name, values, body, end = loop
        unrolled = ["{"]
        for value in values:
            unrolled += [*_bound(body, name, value), ";"]
        return tokens[:start] + unrolled + [f"{name}={values[-1]}", ";", "}"] + _unrolled(tokens[end:])
    return tokens


def _loop(tokens: list[str], start: int) -> tuple[str, list[str], list[str], int] | None:
    try:
        name, keyword = tokens[start + 1], tokens[start + 2]
        split = tokens.index(";", start + 3)
        close = tokens.index("done", split)
    except (IndexError, ValueError):
        return None
    values = tokens[start + 3:split]
    body = tokens[split + 2:close]
    body = body[:-1] if body[-1:] == [";"] else body
    if not NAME_RE.fullmatch(name) or keyword != "in" or tokens[split + 1:split + 2] != ["do"]:
        return None
    if not values or len(values) > MAX_WORDS or not all(LOOP_VALUE_RE.fullmatch(value) for value in values):
        return None
    if close + 1 < len(tokens) and tokens[close + 1] not in LOOP_CLOSERS:
        return None
    return (name, values, body, close + 1) if body and _binds_only_plainly(body, name) else None


def _binds_only_plainly(body: list[str], name: str) -> bool:
    reference = re.compile(rf"\$(?:\{{{name}\}}|{name}(?!\w))")
    for position, token in enumerate(body):
        leads = position == 0 or body[position - 1] in COMMAND_STARTERS
        if token in NESTED_WORDS or token in REBINDING_WORDS or (leads and token == ".") or re.match(rf"{name}(?:\[[^\]]*\])?\+?=", token):
            return False
        if name not in token:
            continue
        mentions = len(re.findall(rf"\$\{{?[#!]?{name}(?!\w)", token))
        plain = len(reference.findall(token))
        if mentions != plain or (plain and re.search(r"['\\*?\[]|\$\$", token)):
            return False
    return True


def _bound(body: list[str], name: str, value: str) -> list[str]:
    reference = re.compile(rf"\$(?:\{{{name}\}}|{name}(?!\w))")
    return [reference.sub(lambda _: value, token) for token in body]
