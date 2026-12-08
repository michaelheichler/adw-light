from __future__ import annotations

import os
import re
from bisect import bisect_right
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from statistics import fmean, pstdev
from typing import NamedTuple

try:
    from . import parataxis_lexicon as boundaries
    from .catalog_actions import action_text
    from .findings import finding_row, spanning
    from .markup import (
        _strip_english_hidden,
        _strip_inline_code,
        markdown_lines,
    )
    from .prose_mask import is_tag_markup
    from .scan_input import int_setting as _int_setting
    from .triad_items import ListRun, forced_triad
except ImportError:
    import parataxis_lexicon
    from catalog_actions import action_text
    from findings import finding_row, spanning
    from markup import (
        _strip_english_hidden,
        _strip_inline_code,
        markdown_lines,
    )
    from prose_mask import is_tag_markup
    from scan_input import int_setting as _int_setting
    from triad_items import ListRun, forced_triad

    boundaries = parataxis_lexicon

LIST_ITEM_RE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")
CODE_START = r"`|[a-z_][a-z0-9]*(?:_[a-z0-9_]*|(?:\.[a-z_]\w*)+(?![\w.]))"
PATH_START = r"(?:(?:\.{1,2}|tools|src|tests|engine|docs)/[\w.-]+|(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,4}(?![\w-]))"
SENTENCE_BREAK_RE = re.compile(
    rf"{boundaries.SENTENCE_END}\s+"
    rf"(?={boundaries.OPENING_QUOTE}?[A-Z]|{CODE_START}|{PATH_START})|{boundaries.DIGIT_BREAK}"
)
PATH_LINE_RE = re.compile(rf"~?/?(?:{PATH_START})")
ABBREVIATION_TAIL_WIDTH = 64
WORD_RE = re.compile(r"\b\w+(?:[-']\w+)*\b")
THREE_ITEM_RE = re.compile(
    r"\b(?:[a-z]+\s+){0,2}[a-z]+,\s+(?!(?:which|we|i|it|they|he|she|because)\b)"
    r"(?:[a-z]+\s+){0,2}[a-z]+,\s+(?:and|or)\s+"
    r"(?!(?:which|we|i|it|they|he|she|because)\b)(?:[a-z]+\s+){0,2}[a-z]+(?=[.!?)]|$)",
    re.IGNORECASE,
)
MIN_VARIANCE_SENTENCES = 4
SENTENCE_VARIATION_LIMIT = 0.16
MIN_ENDING_SENTENCES = 2
MIN_ENDING_PARAGRAPHS = 3
PUNCHY_ENDING_RATIO = 0.7018
PUNCHY_SHARE_LIMIT = 0.6667
ProseLine = tuple[int, str]
Paragraph = list[ProseLine]


class _ListSpan(NamedTuple):
    start: int
    first_line: str
    last: int
    item_count: int


class SentenceSpan(NamedTuple):
    first: int
    start: int
    last: int
    end: int
    text: str


def _next_frontmatter(line: str, number: int, active: bool) -> bool:
    if not active:
        return False
    return number == 1 or line.strip() not in ("---", "...")


@lru_cache(maxsize=2)
def _markdown_prose_lines(text: str) -> tuple[tuple[int, str], ...]:
    frontmatter = text.startswith("---\n")
    result = []
    for block in markdown_lines(text):
        number, line = block.number, block.content
        in_frontmatter = frontmatter
        frontmatter = _next_frontmatter(line, number, frontmatter)
        hidden = in_frontmatter or block.hidden or block.prose_boundary
        result.append((number, "" if hidden else line))
    return tuple(result)


def _paragraphs(lines) -> Iterator[list[tuple[int, str]]]:
    prose_lines = list(lines)
    listing = _path_listing_indexes(prose_lines)
    paragraph = []
    for index, (number, line) in enumerate(prose_lines):
        if line.strip() and not LIST_ITEM_RE.match(line) and index not in listing:
            paragraph.append((number, line.strip()))
            continue
        if paragraph:
            yield paragraph
            paragraph = []
    if paragraph:
        yield paragraph


def _path_listing_indexes(lines: list[ProseLine]) -> set[int]:
    path_only = [PATH_LINE_RE.fullmatch(line.strip()) is not None for _number, line in lines]
    padded = [False, *path_only, False]
    neighbours = zip(padded, padded[1:], padded[2:], strict=False)
    return {
        index for index, (before, current, after) in enumerate(neighbours)
        if current and (before or after)
    }


def _sentences(paragraph) -> Iterator[tuple[int, str]]:
    for span in sentence_spans(paragraph):
        yield span.first, span.text


def sentence_spans(paragraph: Paragraph) -> Iterator[SentenceSpan]:
    offsets = []
    chunks = []
    size = 0
    for number, line in paragraph:
        offsets.append((size, number))
        chunks.append(line)
        size += len(line) + 1
    prose = " ".join(chunks)
    for start, end in _sentence_bounds(prose):
        first, column = _position(offsets, start)
        last, stop = _position(offsets, max(end - 1, start))
        yield SentenceSpan(first, column, last, stop + 1, prose[start:end])


def _short_code_spans(prose: str) -> Iterator[tuple[int, int]]:
    delimiters = list(re.finditer(r"`+", prose))
    closing = {}
    pairs = {}
    for mark in reversed(delimiters):
        width = mark.end() - mark.start()
        if width in closing:
            pairs[mark.start()] = closing[width]
        closing[width] = mark.end()
    end = 0
    for mark in delimiters:
        if mark.start() < end or mark.start() not in pairs:
            continue
        end = pairs[mark.start()]
        if len(WORD_RE.findall(prose, mark.end(), end)) <= 8:
            yield mark.start(), end


def _sentence_bounds(prose: str) -> Iterator[tuple[int, int]]:
    start = 0
    spans = _short_code_spans(prose)
    code = next(spans, None)
    for boundary in boundaries.sentence_breaks(SENTENCE_BREAK_RE, prose):
        while code and code[1] <= boundary.start():
            code = next(spans, None)
        if code and code[0] < boundary.start():
            continue
        following = prose[boundary.end()]
        before = prose[_tail_start(prose, start, boundary.start()):boundary.start()]
        if boundary["digit"] is None and (
            _ends_with_abbreviation(before, following)
            or (following.isupper() and boundaries.has_dotted_suffix(prose, boundary, start))
        ):
            continue
        yield start, boundary.start()
        start = boundary.end()
    if prose[start:].strip():
        yield start, len(prose)


def _tail_start(prose: str, start: int, end: int) -> int:
    tail = max(start, end - ABBREVIATION_TAIL_WIDTH)
    while tail > start and not prose[tail - 1].isspace():
        tail -= 1
    return tail


def _ends_with_abbreviation(text: str, following: str) -> bool:
    words = text.split()
    word = words[-1].lower().strip("([\"'").rstrip(".") if words else ""
    if following.isupper():
        return word in boundaries.GERMAN_ABBREVIATIONS
    return (
        len(word) == 1
        or word in boundaries.ENGLISH_ABBREVIATIONS | boundaries.GERMAN_ABBREVIATIONS
        or bool(boundaries.DOTTED_ABBREVIATION_RE.fullmatch(word))
    )


def _position(offsets: list[tuple[int, int]], start: int) -> tuple[int, int]:
    size, number = offsets[max(bisect_right(offsets, (start, float("inf"))) - 1, 0)]
    return number, start - size


def _source_line(offsets: list[tuple[int, int]], start: int) -> int:
    return _position(offsets, start)[0]


def _sentence_word_counts(paragraph: Paragraph) -> list[int]:
    counts = []
    for _number, sentence in _sentences(paragraph):
        visible = _strip_inline_code(_strip_english_hidden(sentence))
        count = len(WORD_RE.findall(visible))
        if count:
            counts.append(count)
    return counts


def _low_variance_rows(path: str, paragraphs: list[Paragraph]) -> list[dict]:
    rows = []
    for paragraph in paragraphs:
        counts = _sentence_word_counts(paragraph)
        if len(counts) < MIN_VARIANCE_SENTENCES:
            continue
        variation = pstdev(counts) / fmean(counts)
        if variation >= SENTENCE_VARIATION_LIMIT:
            continue
        number, first_line = paragraph[0]
        rows.append(spanning(finding_row(
            "english", "low_sentence_variance", number,
            "Paragraph has uniform sentence lengths in " + path,
            first_line, action_text("low_sentence_variance"),
        ), paragraph[-1][0]))
    return rows


def _ending_ratio(paragraph: Paragraph) -> float | None:
    counts = _sentence_word_counts(paragraph)
    if len(counts) < MIN_ENDING_SENTENCES:
        return None
    average = fmean(counts)
    return counts[-1] / average if average else None


def _uniform_endings_rows(path: str, paragraphs: list[Paragraph]) -> list[dict]:
    found = [(paragraph, _ending_ratio(paragraph)) for paragraph in paragraphs]
    measured = [(paragraph, ratio) for paragraph, ratio in found if ratio is not None]
    if len(measured) < MIN_ENDING_PARAGRAPHS:
        return []
    punchy = [ratio <= PUNCHY_ENDING_RATIO for _paragraph, ratio in measured]
    if sum(punchy) / len(punchy) <= PUNCHY_SHARE_LIMIT:
        return []
    number, first_line = measured[0][0][0]
    return [spanning(finding_row(
        "english", "uniform_paragraph_endings", number,
        "Paragraphs all end on a short sentence in " + path,
        first_line, action_text("uniform_paragraph_endings"),
    ), measured[-1][0][-1][0])]


def _three_item_finding(path: str, number: int, evidence: str) -> dict:
    return finding_row(
        "english", "three_item_list", number,
        "Passage uses a three-item list in " + path,
        evidence, action_text("three_item_list"),
    )


def _closes_a_longer_series(visible: str, start: int) -> bool:
    return visible[:start].rstrip().endswith(",")


def _is_three_item_series(visible: str) -> bool:
    return any(
        not _closes_a_longer_series(visible, match.start())
        for match in THREE_ITEM_RE.finditer(visible)
    )


def _three_items_in_line(path: str, number: int, line: str) -> list[dict]:
    rows = []
    for _sentence_line, sentence in _sentences([(number, line)]):
        visible = _strip_inline_code(_strip_english_hidden(sentence))
        if _is_three_item_series(visible):
            rows.append(_three_item_finding(path, number, sentence))
    return rows


def _three_items_in_paragraph(path: str, paragraph: Paragraph) -> list[dict]:
    return [
        finding
        for number, line in paragraph
        for finding in _three_items_in_line(path, number, line)
    ]


def _three_item_rows(path: str, paragraphs: list[Paragraph]) -> list[dict]:
    rows = []
    for paragraph in paragraphs:
        rows.extend(_three_items_in_paragraph(path, paragraph))
    return rows


def _three_item_markdown_rows(path: str, lines: list[ProseLine]) -> list[dict]:
    rows = []
    run = ListRun()
    for number, line in [*lines, (0, "")]:
        if run.take(number, line, LIST_ITEM_RE.match(line) is not None):
            continue
        if forced_triad(run):
            rows.append(spanning(_three_item_finding(path, run.start, run.first), run.last))
        run = ListRun()
    return rows


def _paragraph_groups(path: str, lines: list[ProseLine]) -> list[Paragraph]:
    if is_tag_markup(path):
        return [[(number, line.strip())] for number, line in lines if line.strip()]
    return list(_paragraphs(lines))


def _rhythm_rows(path: str, lines: list[ProseLine]) -> list[dict]:
    paragraphs = _paragraph_groups(path, lines)
    rows = _low_variance_rows(path, paragraphs)
    rows.extend(_uniform_endings_rows(path, paragraphs))
    rows.extend(_three_item_rows(path, paragraphs))
    rows.extend(_three_item_markdown_rows(path, lines))
    return rows


def _is_list_continuation(line: str, count: int, item_indent: int) -> bool:
    if not count or not line.strip():
        return False
    return len(line) - len(line.lstrip()) > item_indent


def _claude_config_root() -> Path:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path(os.path.expanduser("~")) / ".claude"


def _memory_index(path: str) -> bool:
    try:
        target = Path(path).resolve()
        projects = (_claude_config_root() / "projects").resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    memory = target.parent
    return target.name == "MEMORY.md" and memory.name == "memory" and memory.parent.parent == projects


def _oversized_list_rows(path: str, lines, cap: int) -> list[dict]:
    if _memory_index(path):
        return []
    return [
        spanning(finding_row(
            "english", "oversized_list", span.start,
            "List exceeds the item cap in " + path,
            span.first_line, action_text("oversized_list"),
        ), span.last)
        for span in _list_spans(lines)
        if span.item_count > cap
    ]


def _list_spans(lines: list[ProseLine]) -> Iterator[_ListSpan]:
    count = start = last = item_indent = 0
    kinds = {True: 0, False: 0}
    first_line = ""
    for number, line in [*lines, (0, "")]:
        checkbox = bool(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\[[ xX]\]", line))
        is_item = bool(LIST_ITEM_RE.match(line))
        if not is_item and _is_list_continuation(line, count, item_indent):
            last = number
            continue
        if is_item:
            item_indent = len(line) - len(line.lstrip())
            start, first_line = (number, line) if count == 0 else (start, first_line)
            kinds[checkbox] += 1
            count, last = count + 1, number
            continue
        if count:
            yield _ListSpan(start, first_line, last, max(kinds.values()))
        count = 0
        kinds = {True: 0, False: 0}


def scan_prose_structure(path: str, text: str, config: dict) -> list[dict]:
    lines = list(_markdown_prose_lines(text))
    list_cap = _int_setting(config, "list_item_cap", "ADW_LIST_ITEM_CAP", 8)
    findings = _oversized_list_rows(path, lines, list_cap)
    findings.extend(_rhythm_rows(path, lines))
    return findings
