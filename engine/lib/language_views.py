from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import PurePath
from typing import Any, NamedTuple

try:
    from . import language_index
    from .comment_rules import BLOCK_OPENER_RE, BLOCK_OPENER_TO_CLOSER
    from .declaration_mask import declaration_view
    from .grammar_spans import DEFAULT_SCRIPT, SCRIPT_HOSTS, script_language
    from .language_layer import PYTHON_NAME, language_of, layer_for, syntax_tree
    from .language_model import COMMENT_KINDS, TEXT_KINDS, Kind, Layer, blanked, shifted
    from .markup import CommentSource, Region, RegionKind, comment_scan_source, render_regions
    from .tree_layer_walk import _Offsets
except ImportError:
    import language_index
    from comment_rules import BLOCK_OPENER_RE, BLOCK_OPENER_TO_CLOSER
    from declaration_mask import declaration_view
    from grammar_spans import DEFAULT_SCRIPT, SCRIPT_HOSTS, script_language
    from language_layer import PYTHON_NAME, language_of, layer_for, syntax_tree
    from language_model import COMMENT_KINDS, TEXT_KINDS, Kind, Layer, blanked, shifted
    from markup import CommentSource, Region, RegionKind, comment_scan_source, render_regions
    from tree_layer_walk import _Offsets

SCRIPT_OPEN_RE = re.compile(r"<script\b[^>]*>", re.IGNORECASE)
SCRIPT_CLOSE = "</script"


def comment_views(source: CommentSource) -> tuple[str, ...]:
    lexer = comment_scan_source(source)
    layers = _source_layers(source)
    if not layers or not all(layer.precise for layer in layers):
        return (lexer,)
    base = render_regions(source.text, source.regions, {RegionKind.COMMENT, RegionKind.SCRIPT}) if source.mixed else source.text
    text_spans = [span for layer in layers for span in _comment_spans(source.text, layer)]
    stray = [] if source.mixed else _stray_blocks(source.text, layers[0])
    precise = blanked(base, text_spans + [block.opener for block in stray])
    if not any(layer.errors for layer in layers):
        return (precise,)
    return (precise, blanked(lexer, _openers_clear_of_errors(source.text, stray, layers[0])))


class _Block(NamedTuple):
    start: int
    opener_end: int
    end: int
    node_end: int
    has_closer: bool

    @property
    def opener(self) -> tuple[int, int]:
        return self.start, self.opener_end

    def error_scope_end(self, line_ends: _LineEnds) -> int:
        if self.has_closer:
            return self.end
        return max(self.node_end, line_ends.after(self.opener_end))


class _LineEnds:
    def __init__(self, text: str) -> None:
        self.text = text
        self.current = -1

    def after(self, offset: int) -> int:
        if self.current < offset:
            newline = self.text.find("\n", offset)
            self.current = len(self.text) if newline < 0 else newline
        return self.current


class _CloserCursor:
    def __init__(self, text: str, closer: str) -> None:
        self.width = len(closer)
        self.starts = (found.start() for found in re.finditer(re.escape(closer), text))
        self.current = next(self.starts, None)

    def closer_end(self, opener_end: int) -> int | None:
        while self.current is not None and self.current < opener_end:
            self.current = next(self.starts, None)
        return None if self.current is None else self.current + self.width


class _OpenerScan:
    def __init__(self, text: str, root: Any, layer: Layer) -> None:
        self.text = text
        self.root = root
        self.offsets = _Offsets(text)
        self.text_end = len(text.rstrip())
        self.comments = _merged_spans([_Span(*span) for span in layer.spans(COMMENT_KINDS)])
        self.comment = next(self.comments, None)
        self.cursors = {
            opener: _CloserCursor(text, closer) for opener, closer in BLOCK_OPENER_TO_CLOSER.items()
        }
        self.chars_encoded = 0
        self.bytes_encoded = 0

    def stray_blocks(self, opener: re.Match[str] | None) -> list[_Block]:
        stray: list[_Block] = []
        while opener is not None:
            block = self.block(opener)
            if self.is_comment(block):
                resume = block.end
            else:
                stray.append(block)
                resume = block.opener_end
            opener = BLOCK_OPENER_RE.search(self.text, resume)
        return stray

    def block(self, opener: re.Match[str]) -> _Block:
        closer_end = self.cursors[opener.group()].closer_end(opener.end())
        opener_byte = self.byte_offset(opener.start())
        opener_end_byte = opener_byte + len(opener.group())
        node = self.root.named_descendant_for_byte_range(opener_byte, opener_end_byte)
        end = self.text_end if closer_end is None else closer_end
        node_end = self.offsets.char(node.end_byte)
        return _Block(opener.start(), opener.end(), end, node_end, closer_end is not None)

    def is_comment(self, block: _Block) -> bool:
        if block.has_closer:
            return block.end <= block.node_end
        return block.node_end >= len(self.text) or self.is_in_comment_to_end(block.start)

    def is_in_comment_to_end(self, offset: int) -> bool:
        while self.comment is not None and self.comment.end <= offset:
            self.comment = next(self.comments, None)
        return (
            self.comment is not None
            and self.comment.start <= offset
            and self.comment.end >= self.text_end
        )

    def byte_offset(self, char_offset: int) -> int:
        skipped = self.text[self.chars_encoded:char_offset]
        self.bytes_encoded += len(skipped.encode("utf-8", "replace"))
        self.chars_encoded = char_offset
        return self.bytes_encoded


def _stray_blocks(text: str, layer: Layer) -> list[_Block]:
    first_opener = BLOCK_OPENER_RE.search(text)
    if first_opener is None:
        return []
    try:
        root = syntax_tree(layer.language, text).root_node
    except LookupError:
        return []
    return _OpenerScan(text, root, layer).stray_blocks(first_opener)


class _Span(NamedTuple):
    start: int
    end: int


def _openers_clear_of_errors(
    text: str, stray: list[_Block], layer: Layer,
) -> list[tuple[int, int]]:
    errors = _merged_spans([_Span(node.start, node.end) for node in layer.errors])
    error = next(errors, None)
    line_ends = _LineEnds(text)
    clear: list[tuple[int, int]] = []
    for block in stray:
        while error is not None and error.end <= block.start:
            error = next(errors, None)
        if error is None or error.start >= block.error_scope_end(line_ends):
            clear.append(block.opener)
    return clear


def _merged_spans(spans: list[_Span]) -> Iterator[_Span]:
    joined: list[_Span] = []
    for span in sorted(spans):
        if joined and span.start < joined[-1].end:
            joined[-1] = joined[-1]._replace(end=max(joined[-1].end, span.end))
        else:
            joined.append(span)
    return iter(joined)


def code_views(path: str, text: str) -> tuple[str, ...]:
    lexer = declaration_view(text, PurePath(path.lower()).suffix)
    language = language_of(path)
    if language is None or language == PYTHON_NAME:
        return (lexer,)
    layer = layer_for(path, language, text)
    if not layer.precise:
        return (lexer,)
    precise = code_view(text, layer)
    return (precise, lexer) if layer.errors else (precise,)


def code_view(text: str, layer: Layer) -> str:
    return blanked(text, _code_spans(layer))


def merged_findings(primary: list[dict], extra: list[dict]) -> list[dict]:
    seen = {(row.get("rule"), row.get("line")) for row in primary}
    return primary + [row for row in extra if (row.get("rule"), row.get("line")) not in seen]


def script_layer_reasons(source: CommentSource) -> frozenset[str]:
    layers = _source_layers(source) if source.mixed else []
    return frozenset(layer.reason for layer in layers if not layer.precise)


def _source_layers(source: CommentSource) -> list[Layer]:
    if source.mixed:
        return _script_layers(source) if language_index.resolve(source.path).language in SCRIPT_HOSTS else []
    language = language_of(source.path)
    if language is None or language == PYTHON_NAME:
        return []
    return [layer_for(source.path, language, source.text)]


def _script_layers(source: CommentSource) -> list[Layer]:
    layers = []
    for region in source.regions:
        if region.kind is RegionKind.SCRIPT:
            start, end, language = _script_body(source.text, region)
            layers.append(shifted(layer_for(source.path, language, source.text[start:end]), start))
    return layers


def _script_body(text: str, region: Region) -> tuple[int, int, str]:
    opening = SCRIPT_OPEN_RE.match(text, region.start, region.end)
    if opening is None:
        return region.start, region.end, DEFAULT_SCRIPT
    closing = text.rfind(SCRIPT_CLOSE, opening.end(), region.end)
    language = script_language(opening.group(0))
    return opening.end(), closing if closing >= 0 else region.end, language


def _comment_spans(text: str, layer: Layer) -> list[tuple[int, int]]:
    spans = layer.spans(TEXT_KINDS)
    spans.extend(
        (node.start, node.end) for node in layer.nodes
        if node.kind is Kind.IDENTIFIER and text.startswith("`", node.start)
    )
    return spans


def _code_spans(layer: Layer) -> list[tuple[int, int]]:
    openings = {node.start for node in layer.nodes if node.kind is Kind.STRING}
    spans = layer.spans(COMMENT_KINDS)
    spans.extend((start + (start in openings), end) for start, end in layer.spans(TEXT_KINDS))
    return spans
