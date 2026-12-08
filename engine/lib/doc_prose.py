from __future__ import annotations

import re
from collections.abc import Callable
from typing import NamedTuple

try:
    from .catalog_actions import action_text
    from .comment_directives import WORDS
    from .doc_comments import DocBlock, DocKind
    from .findings import finding_row, spanning
    from .markup import html_block_pattern, replace_html_blocks, replace_inline_code
    from .prose_structure import WORD_RE
    from .ste_rules import scan_doc_ste
    from .tag_lines import LineClass, classify_tag_line, comment_body_lines
except ImportError:
    from catalog_actions import action_text
    from comment_directives import WORDS
    from doc_comments import DocBlock, DocKind
    from findings import finding_row, spanning
    from markup import html_block_pattern, replace_html_blocks, replace_inline_code
    from prose_structure import WORD_RE
    from ste_rules import scan_doc_ste
    from tag_lines import LineClass, classify_tag_line, comment_body_lines

SIZE_RULE = 'doc_comment_size'
DOC_SCAN_PATH = 'doc-comment.md'
SCANNED_FAMILIES = frozenset({'english', 'punctuation'})
STE_ROWS_WITH_DOC_TWINS = frozenset({
    'ste_sentence_length', 'ste_paragraph_length', 'ste_contraction',
    'ste_progressive_tense', 'ste_gerund_phrase', 'ste_compound_tense',
})
PROSE_LINE_CAP = int(WORDS['doc_limits']['prose_lines'])
WORD_CAP = int(WORDS['doc_limits']['words'])
PROSE_KINDS = frozenset({LineClass.PROSE, LineClass.TAG_WITH_PROSE})
HTML_CODE_BLOCKS = html_block_pattern(('pre', 'code'), comments=False, closer_space=True)
JAVADOC_INLINE_TAG_RE = re.compile(r'\{@[A-Za-z]++[^{}]*+\}')
CODE_PLACEHOLDER = 'X'
FENCE_RE = re.compile(r'^(`{3,}|~{3,})')
DOCTEST_PROMPT = '>>>'
SIZE_ACTION = action_text(SIZE_RULE).format(lines=PROSE_LINE_CAP, words=WORD_CAP)


def _mask_block(block: str) -> str:
    newline_count = block.count('\n')
    return '\n' * newline_count if newline_count else 'X'


def _next_fence(fence: str, opener: re.Match[str] | None, line: str) -> str:
    if fence:
        return '' if line.startswith(fence) else fence
    return opener[1] if opener else ''


def _closable_openers(lines: list[str]) -> list[bool]:
    longest_later = {'`': 0, '~': 0}
    closable = [False] * len(lines)
    for index, line in reversed(list(enumerate(lines))):
        opener = FENCE_RE.match(line)
        if opener is None:
            continue
        marker = opener[1]
        closable[index] = longest_later[marker[0]] >= len(marker)
        longest_later[marker[0]] = max(longest_later[marker[0]], len(marker))
    return closable


def _code_line_flags(lines: list[str]) -> list[bool]:
    flags = []
    fence = ''
    in_doctest = False
    for line, closable in zip(lines, _closable_openers(lines), strict=True):
        opener = FENCE_RE.match(line) if closable else None
        in_doctest = line.startswith(DOCTEST_PROMPT) or (in_doctest and bool(line))
        flags.append(bool(fence or opener or in_doctest))
        fence = _next_fence(fence, opener, line)
    return flags


def _prose_part(line: str) -> str:
    tag_line = classify_tag_line(line)
    return _code_as_placeholder(tag_line.prose) if tag_line.kind in PROSE_KINDS else ''


def _code_as_placeholder(prose: str) -> str:
    without_tags = JAVADOC_INLINE_TAG_RE.sub(CODE_PLACEHOLDER, prose)
    return replace_inline_code(without_tags, _placeholder_for)


def _placeholder_for(_code: str) -> str:
    return CODE_PLACEHOLDER


def doc_prose_view(block: DocBlock) -> str:
    body_lines = comment_body_lines(block.text, docstring=block.kind is DocKind.DOCSTRING)
    body_text = '\n'.join(body_lines)
    body = replace_html_blocks(body_text, HTML_CODE_BLOCKS, _mask_block)
    lines = body.split('\n')
    flags = _code_line_flags(lines)
    pairs = zip(lines, flags, strict=True)
    kept = ('' if is_code else _prose_part(line) for line, is_code in pairs)
    return '\n'.join(kept)


def _size_rows(path: str, block: DocBlock, prose: str) -> list[dict]:
    prose_line_count = sum(1 for line in prose.split('\n') if line.strip())
    word_count = len(WORD_RE.findall(prose))
    if prose_line_count <= PROSE_LINE_CAP and word_count <= WORD_CAP:
        return []
    detail = (
        f'Doc comment has {prose_line_count} prose lines and {word_count} words '
        f'(cap {PROSE_LINE_CAP} lines, {WORD_CAP} words) in {path}'
    )
    row = finding_row('comment', SIZE_RULE, block.line, detail, block.text, SIZE_ACTION)
    return [spanning(row, block.end_line)]


def _located(row: dict, first_line: int) -> dict:
    located = dict(row, line=row['line'] + first_line - 1)
    if 'end_line' in row:
        located['end_line'] = row['end_line'] + first_line - 1
    return located


class DocScan(NamedTuple):
    path: str
    config: dict
    scan_all: Callable[..., list[dict]]


def doc_findings(scan: DocScan, block: DocBlock) -> list[dict]:
    path = scan.path
    prose = doc_prose_view(block)
    rows = _size_rows(path, block, prose)
    scanned = scan.scan_all(DOC_SCAN_PATH, prose, scan.config, document=False)
    rows.extend(
        _located(row, block.line) for row in scanned
        if row['family'] in SCANNED_FAMILIES and row['rule'] not in STE_ROWS_WITH_DOC_TWINS
    )
    rows.extend(scan_doc_ste(path, prose, block.line))
    return rows
