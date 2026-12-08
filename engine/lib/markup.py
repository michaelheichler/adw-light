import io
import json
import re
import tokenize
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from functools import lru_cache
from importlib import import_module
from pathlib import PurePath


try:
    from . import language_index
    from .brace_functions import JAVASCRIPT_LANGUAGES
    from .language_policy import Kind, LanguageName
    from .markdown_prose import QUOTED_PROSE_RE, mask_phrase_mentions, mask_quoted, reply_lines, reply_location
except ImportError:
    import language_index
    from brace_functions import JAVASCRIPT_LANGUAGES
    from language_policy import Kind, LanguageName
    from markdown_prose import QUOTED_PROSE_RE, mask_phrase_mentions, mask_quoted, reply_lines, reply_location
try:
    from .python_string_mask import (
        STRING_TOKEN_TYPES,
        TokenSpan,
        _blank_from,
        _blank_token_span,
        _python_string_spans,
        _token_error_offset,
        _token_span,
        mask_python_strings,
    )
    from .markdown_blocks import (
        BREAK_ONLY_RE,
        BREAK_THEN_HEADING_RE,
        FencePolicy,
        HEADING_RE,
        LABEL_LINE_RE,
        LINK_REFERENCE_RE,
        LIST_ITEM_RE,
        LOOSE_FENCE_RE,
        MARKDOWN_FENCE_RE,
        MARKDOWN_HEADING_RE,
        MarkdownLine,
        PIPE_RE,
        SEPARATOR_CELL_RE,
        SEPARATOR_ROW_RE,
        SETEXT_RE,
        SETEXT_UNDERLINE_RE,
        TABLE_DELIMITER_RE,
        TABLE_SEPARATOR_RE,
        THEMATIC_BREAK,
        _fence_step,
        _setext_title,
        heading_line_numbers,
        is_table_separator_row,
        markdown_heading,
        markdown_lines,
        mask_markdown_fences,
        one_row_table_separator,
    )
except ImportError:
    from python_string_mask import (
        STRING_TOKEN_TYPES,
        TokenSpan,
        _blank_from,
        _blank_token_span,
        _python_string_spans,
        _token_error_offset,
        _token_span,
        mask_python_strings,
    )
    from markdown_blocks import (
        BREAK_ONLY_RE,
        BREAK_THEN_HEADING_RE,
        FencePolicy,
        HEADING_RE,
        LABEL_LINE_RE,
        LINK_REFERENCE_RE,
        LIST_ITEM_RE,
        LOOSE_FENCE_RE,
        MARKDOWN_FENCE_RE,
        MARKDOWN_HEADING_RE,
        MarkdownLine,
        PIPE_RE,
        SEPARATOR_CELL_RE,
        SEPARATOR_ROW_RE,
        SETEXT_RE,
        SETEXT_UNDERLINE_RE,
        TABLE_DELIMITER_RE,
        TABLE_SEPARATOR_RE,
        THEMATIC_BREAK,
        _fence_step,
        _setext_title,
        heading_line_numbers,
        is_table_separator_row,
        markdown_heading,
        markdown_lines,
        mask_markdown_fences,
        one_row_table_separator,
    )


class RegionKind(Enum):
    VISIBLE_PROSE = "visible_prose"
    COMMENT = "comment"
    CODE = "code"
    STYLE = "style"
    SCRIPT = "script"
    IGNORED = "ignored"


@dataclass(frozen=True, slots=True)
class Region:
    kind: RegionKind
    start: int
    end: int
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class TextSpan:
    text: str
    start: int
    end: int

    def __post_init__(self) -> None:
        if not 0 <= self.start <= self.end <= len(self.text):
            raise ValueError("text span must fall within its text")


@dataclass(frozen=True, slots=True)
class CommentSource:
    path: str
    text: str
    regions: tuple[Region, ...]
    mixed: bool


COMPONENT_LANGUAGES = frozenset({LanguageName("Vue"), LanguageName("Svelte")})
MARKUP_LANGUAGES = frozenset({LanguageName("HTML"), LanguageName("XML"), LanguageName("SVG")})
TAG_REGION_LANGUAGES = COMPONENT_LANGUAGES | MARKUP_LANGUAGES
MARKDOWN_LANGUAGES = frozenset({LanguageName("Markdown"), LanguageName("MDX")})
PLAIN_TEXT_LANGUAGES = frozenset({LanguageName("Text")})
CONFIG_LANGUAGES = frozenset({
    LanguageName("JSON"), LanguageName("JSON with Comments"), LanguageName("TOML"), LanguageName("YAML"),
    LanguageName("INI"), LanguageName("Java Properties"), LanguageName("Dotenv"), LanguageName("EditorConfig"),
    LanguageName("NPM Config"), LanguageName("Ignore List"), LanguageName("Git Attributes"),
})
UNNAMED_LANGUAGE = LanguageName("")
PYTHON_LANGUAGE = LanguageName("Python")
JSON_LINES_SUFFIX = ".jsonl"
UNNAMED_TEXT_KINDS = frozenset({Kind.PROSE, Kind.OBSERVE, Kind.UNKNOWN})
TAG_RE = re.compile(r"<[^>]*>", re.DOTALL)
TEMPLATE_EXPRESSION_RE = re.compile(r"{{.*?}}|{%.*?%}|{#.*?#}", re.DOTALL)
SCRIPT_STRING_RE = re.compile(r'''(?P<quote>["'`])(?:\\.|(?!\1)[^\\])*\1''', re.DOTALL)
DOUBLE_QUOTED_RE = re.compile('"[^"\n]*"|“[^”\n]*”|„[^“\n]*“')
QUOTED_SENTENCE_END_RE = re.compile(r"[.!?]+\Z")
DOUBLE_QUOTE_MARKS = frozenset('"“”„')


LOG_EXTS = frozenset({".log"})
_BLANK_ALL_RE = re.compile(r"[^\n]")
NEWLINE_RE = re.compile("\n")
_MATCH_LINE = r"^[^\s:]+[:-]\d+[:-].*$"
_LOG_LINE = r"^[ \t]*\[?(?:\d{4}-\d{2}-\d{2}[T ])?\d{2}:\d{2}:\d{2}.*$"
TOOL_LINE_RE = re.compile(f"{_MATCH_LINE}|{_LOG_LINE}", re.MULTILINE)


def _blank_keep_newlines(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


@lru_cache(maxsize=2)
def _newline_offsets(text: str) -> tuple[int, ...]:
    return tuple(found.start() for found in NEWLINE_RE.finditer(text))


def _line_at(text: str, offset: int) -> int:
    return bisect_left(_newline_offsets(text), offset) + 1


def _region(kind: RegionKind, span: TextSpan) -> Region:
    end_offset = span.start if span.end <= span.start else span.end - 1
    return Region(
        kind,
        span.start,
        span.end,
        _line_at(span.text, span.start),
        _line_at(span.text, end_offset),
    )


def _append_markup_segment(regions: list[Region], span: TextSpan) -> None:
    cursor = span.start
    tags_end = max(span.text.rfind(">", span.start, span.end) + 1, span.start)
    for match in TAG_RE.finditer(span.text, span.start, tags_end):
        if cursor < match.start():
            _append_template_parts(regions, TextSpan(span.text, cursor, match.start()))
        regions.append(_region(RegionKind.CODE, TextSpan(span.text, match.start(), match.end())))
        cursor = match.end()
    if cursor < span.end:
        _append_template_parts(regions, TextSpan(span.text, cursor, span.end))


def _append_template_parts(regions: list[Region], span: TextSpan) -> None:
    cursor = span.start
    for match in TEMPLATE_EXPRESSION_RE.finditer(span.text, span.start, span.end):
        if cursor < match.start():
            regions.append(_region(RegionKind.VISIBLE_PROSE, TextSpan(span.text, cursor, match.start())))
        regions.append(_region(RegionKind.CODE, TextSpan(span.text, match.start(), match.end())))
        cursor = match.end()
    if cursor < span.end:
        regions.append(_region(RegionKind.VISIBLE_PROSE, TextSpan(span.text, cursor, span.end)))


def _block_kind(opener: re.Match[str]) -> RegionKind:
    if opener.groupdict().get("comment") is not None:
        return RegionKind.COMMENT
    tag = opener["name"].lower()
    if tag == "script":
        return RegionKind.SCRIPT
    if tag == "style":
        return RegionKind.STYLE
    return RegionKind.IGNORED


def tag_region_language(path: str, text: str) -> LanguageName | None:
    resolution = language_index.resolve(path, text.partition("\n")[0])
    has_tags = resolution.kind is Kind.MIXED and resolution.language in TAG_REGION_LANGUAGES
    return resolution.language if has_tags else None


def is_markdown(path: str) -> bool:
    resolution = language_index.resolve(path)
    unnamed_prose = resolution.language == UNNAMED_LANGUAGE and resolution.kind is Kind.PROSE
    return resolution.language in MARKDOWN_LANGUAGES or unnamed_prose


def is_plain_text(path: str) -> bool:
    resolution = language_index.resolve(path)
    unnamed_text = resolution.language == UNNAMED_LANGUAGE and resolution.kind in UNNAMED_TEXT_KINDS
    return resolution.language in PLAIN_TEXT_LANGUAGES or unnamed_text


def is_config(path: str) -> bool:
    is_json_lines_record = PurePath(path.lower()).suffix == JSON_LINES_SUFFIX
    return not is_json_lines_record and language_index.resolve(path).language in CONFIG_LANGUAGES


def extract_regions(path: str, text: str) -> tuple[Region, ...]:
    language = tag_region_language(path, text)
    if language is None:
        return (_region(RegionKind.CODE, TextSpan(text, 0, len(text))),)
    if language in COMPONENT_LANGUAGES and "<" not in text:
        return (_region(RegionKind.SCRIPT, TextSpan(text, 0, len(text))),)
    regions: list[Region] = []
    cursor = 0
    for block in html_blocks(text, MARKUP_BLOCKS):
        block_start = block.opener.start()
        if cursor < block_start:
            _append_markup_segment(regions, TextSpan(text, cursor, block_start))
        regions.append(_region(_block_kind(block.opener), TextSpan(text, block_start, block.end)))
        cursor = block.end
    if cursor < len(text):
        _append_markup_segment(regions, TextSpan(text, cursor, len(text)))
    return tuple(regions)


def render_regions(text: str, regions: tuple[Region, ...], accepted: set[RegionKind]) -> str:
    visible = list(text)
    for region in regions:
        if region.kind in accepted:
            continue
        visible[region.start:region.end] = [
            "\n" if char == "\n" else " " for char in text[region.start:region.end]
        ]
    return "".join(visible)


def mask_script_strings(text: str, regions: tuple[Region, ...]) -> str:
    visible = list(text)
    for region in regions:
        if region.kind is not RegionKind.SCRIPT:
            continue
        segment = text[region.start:region.end]
        masked = SCRIPT_STRING_RE.sub(_blank_keep_newlines, segment)
        visible[region.start:region.end] = masked
    return "".join(visible)


def _markup_comment_view(source: CommentSource) -> str:
    grammar_spans = import_module(__package__ + ".grammar_spans" if __package__ else "grammar_spans")
    found = grammar_spans.comment_spans(language_index.resolve(source.path).language, source.text)
    if found.reason:
        return render_regions(source.text, source.regions, {RegionKind.COMMENT, RegionKind.SCRIPT})
    visible = list(render_regions(source.text, source.regions, {RegionKind.SCRIPT}))
    line_starts = [0, *(index + 1 for index, character in enumerate(source.text) if character == "\n")]
    for span in found.comments:
        start = line_starts[span.start_line] + span.start_column
        end = line_starts[span.end_line] + span.end_column
        visible[start:end] = source.text[start:end]
    return "".join(visible)


def _blank_quote_inside(found: re.Match[str]) -> str:
    quoted = found.group(0)
    inside = quoted[1:-1]
    sentence_end = QUOTED_SENTENCE_END_RE.search(inside)
    kept_end = sentence_end.group(0) if sentence_end else ""
    return quoted[0] + " " * (len(inside) - len(kept_end)) + kept_end + quoted[-1]


def _mask_balanced_quotes(line: str) -> str:
    unpaired = DOUBLE_QUOTE_MARKS.intersection(DOUBLE_QUOTED_RE.sub("", line))
    return line if unpaired else DOUBLE_QUOTED_RE.sub(_blank_quote_inside, line)


def mask_double_quoted(text: str) -> str:
    return "\n".join(_mask_balanced_quotes(line) for line in text.split("\n"))


def mask_source_strings(text: str) -> str:
    return SCRIPT_STRING_RE.sub(_blank_keep_newlines, text)


def is_json_lines(text: str) -> bool:
    rows = (line for line in text.split("\n") if line.strip(" \r\t"))
    try:
        for row in rows:
            json.loads(row)
    except (ValueError, RecursionError):
        return False
    return True


def comment_scan_source(source: CommentSource) -> str:
    if source.mixed:
        return mask_script_strings(_markup_comment_view(source), source.regions)
    language = language_index.resolve(source.path).language
    if language in JAVASCRIPT_LANGUAGES:
        return mask_source_strings(source.text)
    if language == PYTHON_LANGUAGE:
        return mask_python_strings(source.text)
    if PurePath(source.path.lower()).suffix == JSON_LINES_SUFFIX and is_json_lines(source.text):
        return re.sub(r"[^\r\n]", " ", source.text)
    return source.text


FRONTMATTER_RE = re.compile(r"\A-{3}[ \t]*\n.*?^(?:-{3}|\.{3})[ \t]*$", re.DOTALL | re.MULTILINE)


def _mask_frontmatter(path: str, text: str) -> str:
    if not is_markdown(path):
        return text
    return FRONTMATTER_RE.sub(_blank_keep_newlines, text, count=1)


def _mask_tool_output(path: str, text: str) -> str:
    if is_plain_text(path) and _json_document(text):
        return _BLANK_ALL_RE.sub(" ", text)
    return text


def _json_document(text: str) -> bool:
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return False
    try:
        json.loads(stripped)
    except ValueError:
        return False
    return True


def _mask_markup(path: str, text: str) -> str:
    text = _mask_tool_output(path, text)
    text = _mask_frontmatter(path, text)
    if is_markdown(path) or is_plain_text(path):
        text = mask_markdown_fences(text)
    if path == "assistant-reply.md":
        text = _mask_reply_quotes(text)
    for pattern in FORMAT_MASK_PATTERNS.get(PurePath(path.lower()).suffix, ()):
        text = pattern.sub(_blank_keep_newlines, text)
    return text


def _mask_reply_quotes(text: str) -> str:
    quotes = re.compile(r"(?m)^[ \t]*>[^\r\n]*")
    quote_count = sum(1 for _ in quotes.finditer(text))
    own_count = sum(
        bool(line.strip()) and not line.lstrip().startswith(">") for line in text.splitlines()
    )
    return quotes.sub(_blank_keep_newlines, text) if own_count >= quote_count else text


ASCIIDOC_MASKS = (
    re.compile(r"^(-{4,}|\.{4,})\s*$.*?^\1\s*$", re.MULTILINE | re.DOTALL),
    re.compile(r"^//.*$|^:[^:]+:.*$", re.MULTILINE),
)
FORMAT_MASK_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    ".tex": (
        re.compile(
            r"\\begin\{(verbatim|lstlisting|equation\*?|align\*)\}.*?\\end\{\1\}", re.DOTALL,
        ),
        re.compile(r"\$\$.*?\$\$|\$.*?\$|\\\[.*?\\\]", re.DOTALL),
        re.compile(r"(?<!\\)%.*"),
        re.compile(r"\\[A-Za-z@]+\*?(?:\[[^]]*\])?"),
    ),
    ".adoc": ASCIIDOC_MASKS,
    ".asciidoc": ASCIIDOC_MASKS,
    ".org": (
        re.compile(
            r"^#\+begin_[^\n]*$.*?^#\+end_[^\n]*$", re.MULTILINE | re.DOTALL | re.IGNORECASE,
        ),
        re.compile(r"^\s*#.*$", re.MULTILINE),
    ),
    ".typ": (
        re.compile(r"`{3,}.*?`{3,}", re.DOTALL),
        re.compile(r"^\s*#.*$", re.MULTILINE),
    ),
}


def _sniff_prose(text: str) -> bool:
    head = text[:1024]
    if head.startswith("#!"):
        return False
    letters = sum(char.isalpha() for char in head)
    spaces = sum(char.isspace() for char in head)
    return bool(re.search(r"[.!?](?:\s|$)", head) and letters + spaces and (letters + spaces) / len(head) > 0.7)


HTML_TAG_END_RE = re.compile(">")
HTML_COMMENT_END_RE = re.compile("-->")
HTML_COMMENT_OPENER = "(?P<comment><!--)"
HTML_ENTITY_RE = re.compile(r"&(?:[a-zA-Z][a-zA-Z0-9]*|#(?:\d+|[xX][0-9A-Fa-f]+));")
BACKTICK_RUN_RE = re.compile(r"`+")
INLINE_CODE_GAP = "  "
INLINE_CODE_WORD = "x" * len(INLINE_CODE_GAP)


@dataclass(frozen=True, slots=True)
class HtmlBlockPattern:
    opener: re.Pattern[str]
    closer_tail: str
    runs_to_end: bool = False


@dataclass(frozen=True, slots=True)
class HtmlBlock:
    opener: re.Match[str]
    end: int


def html_block_pattern(
    names: tuple[str, ...], *, comments: bool, closer_space: bool,
) -> HtmlBlockPattern:
    element = "<(?P<name>" + "|".join(names) + r")\b"
    opener = f"{HTML_COMMENT_OPENER}|{element}" if comments else element
    return HtmlBlockPattern(re.compile(opener, re.IGNORECASE), r"\s*>" if closer_space else ">")


@dataclass(slots=True)
class _ForwardSearch:
    text: str
    regex: re.Pattern[str]
    asked_from: int | None = None
    found: re.Match[str] | None = None

    def next_from(self, start: int) -> re.Match[str] | None:
        is_known = (
            self.asked_from is not None and self.asked_from <= start
            and (self.found is None or self.found.start() >= start)
        )
        if not is_known:
            self.asked_from = start
            self.found = self.regex.search(self.text, start)
        return self.found


@dataclass(slots=True)
class _HtmlBlockSearch:
    text: str
    pattern: HtmlBlockPattern
    tag_ends: _ForwardSearch
    comment_ends: _ForwardSearch
    closers: dict[str, _ForwardSearch]

    def block_end(self, opener: re.Match[str]) -> int | None:
        if opener.groupdict().get("comment"):
            return self._ending(self.comment_ends.next_from(opener.end()))
        tag_end = self.tag_ends.next_from(opener.end())
        if tag_end is None:
            return None
        return self._ending(self._closer(opener["name"].lower()).next_from(tag_end.end()))

    def _ending(self, closer: re.Match[str] | None) -> int | None:
        if closer is not None:
            return closer.end()
        return len(self.text) if self.pattern.runs_to_end else None

    def _closer(self, name: str) -> _ForwardSearch:
        closer = "</" + re.escape(name) + self.pattern.closer_tail
        if closer not in self.closers:
            self.closers[closer] = _ForwardSearch(self.text, re.compile(closer, re.IGNORECASE))
        return self.closers[closer]


def html_blocks(text: str, pattern: HtmlBlockPattern) -> list[HtmlBlock]:
    search = _HtmlBlockSearch(
        text, pattern,
        _ForwardSearch(text, HTML_TAG_END_RE), _ForwardSearch(text, HTML_COMMENT_END_RE), {},
    )
    blocks: list[HtmlBlock] = []
    position = 0
    while opener := pattern.opener.search(text, position):
        block_end = search.block_end(opener)
        if block_end is None:
            position = opener.start() + 1
        else:
            blocks.append(HtmlBlock(opener, block_end))
            position = block_end
    return blocks


def html_block_spans(text: str, pattern: HtmlBlockPattern) -> list[tuple[int, int]]:
    return [(block.opener.start(), block.end) for block in html_blocks(text, pattern)]


def replace_html_blocks(
    text: str, pattern: HtmlBlockPattern, replacement: Callable[[str], str],
) -> str:
    pieces: list[str] = []
    copied_until = 0
    for start, end in html_block_spans(text, pattern):
        pieces += [text[copied_until:start], replacement(text[start:end])]
        copied_until = end
    return "".join(pieces) + text[copied_until:]


def blank_keeping_newlines(segment: str) -> str:
    return _BLANK_ALL_RE.sub(" ", segment)


HTML_HIDDEN_BLOCKS = html_block_pattern(
    ("script", "style", "code", "pre"), comments=True, closer_space=True,
)
MARKUP_BLOCKS = replace(HTML_HIDDEN_BLOCKS, runs_to_end=True)


def _strip_english_hidden(text: str) -> str:
    text = replace_html_blocks(text, HTML_HIDDEN_BLOCKS, blank_keeping_newlines)
    return _strip_tags(text)


def _strip_tags(text: str) -> str:
    tags_end = text.rfind(">") + 1
    return TAG_RE.sub(_blank_keep_newlines, text[:tags_end]) + text[tags_end:]


def _strip_inline_code(text: str) -> str:
    text = HTML_ENTITY_RE.sub(INLINE_CODE_GAP, text)
    return replace_inline_code(text, _inline_code_gap)


def _inline_code_gap(_code: str) -> str:
    return INLINE_CODE_GAP


def _name_inline_code(text: str) -> str:
    text = HTML_ENTITY_RE.sub(INLINE_CODE_GAP, text)
    return replace_inline_code(text, _inline_code_word)


def _inline_code_word(_code: str) -> str:
    return INLINE_CODE_WORD


def replace_inline_code(text: str, replacement: Callable[[str], str]) -> str:
    pieces: list[str] = []
    copied_until = 0
    for start, end in inline_code_spans(text):
        pieces += [text[copied_until:start], replacement(text[start:end])]
        copied_until = end
    return "".join(pieces) + text[copied_until:]


def inline_code_spans(text: str) -> list[tuple[int, int]]:
    runs = [found.span() for found in BACKTICK_RUN_RE.finditer(text)]
    closers = _same_length_closers(runs)
    spans: list[tuple[int, int]] = []
    opener = 0
    while opener < len(runs):
        closer = closers[opener]
        if closer is None:
            opener += 1
        else:
            spans.append((runs[opener][0], runs[closer][1]))
            opener = closer + 1
    return spans


def _same_length_closers(runs: list[tuple[int, int]]) -> list[int | None]:
    next_run_of_length: dict[int, int] = {}
    closers: list[int | None] = [None] * len(runs)
    for index, (start, end) in reversed(list(enumerate(runs))):
        closers[index] = next_run_of_length.get(end - start)
        next_run_of_length[end - start] = index
    return closers
