import io
import json
import re
import tokenize
from dataclasses import dataclass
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
BLOCK_TAG_RE = re.compile(
    r"(?P<comment><!--.*?(?:-->|\Z))|"
    r"<(?P<tag>script|style|code|pre)\b[^>]*>.*?(?:</(?P=tag)\s*>|\Z)",
    re.IGNORECASE | re.DOTALL,
)
TAG_RE = re.compile(r"<[^>]*>", re.DOTALL)
TEMPLATE_EXPRESSION_RE = re.compile(r"{{.*?}}|{%.*?%}|{#.*?#}", re.DOTALL)
SCRIPT_STRING_RE = re.compile(r'''(?P<quote>["'`])(?:\\.|(?!\1)[^\\])*\1''', re.DOTALL)
DOUBLE_QUOTED_RE = re.compile('"[^"\n]*"|“[^”\n]*”|„[^“\n]*“')
QUOTED_SENTENCE_END_RE = re.compile(r"[.!?]+\Z")
DOUBLE_QUOTE_MARKS = frozenset('"“”„')


LOG_EXTS = frozenset({".log"})
_BLANK_ALL_RE = re.compile(r"[^\n]")
_MATCH_LINE = r"^[^\s:]+[:-]\d+[:-].*$"
_LOG_LINE = r"^[ \t]*\[?(?:\d{4}-\d{2}-\d{2}[T ])?\d{2}:\d{2}:\d{2}.*$"
TOOL_LINE_RE = re.compile(f"{_MATCH_LINE}|{_LOG_LINE}", re.MULTILINE)


def _blank_keep_newlines(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _line_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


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
    for match in TAG_RE.finditer(span.text, span.start, span.end):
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


def _block_kind(match: re.Match) -> RegionKind:
    if match.group("comment") is not None:
        return RegionKind.COMMENT
    tag = match.group("tag").lower()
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
    for match in BLOCK_TAG_RE.finditer(text):
        if cursor < match.start():
            _append_markup_segment(regions, TextSpan(text, cursor, match.start()))
        regions.append(_region(_block_kind(match), TextSpan(text, match.start(), match.end())))
        cursor = match.end()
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
    suffix = PurePath(path.lower()).suffix
    text = _mask_tool_output(path, text)
    text = _mask_frontmatter(path, text)
    if is_markdown(path) or is_plain_text(path):
        text = mask_markdown_fences(text)
    if path == "assistant-reply.md":
        quotes = re.compile(r"(?m)^[ \t]*>[^\r\n]*")
        quote_count = sum(1 for _ in quotes.finditer(text))
        own_count = sum(bool(line.strip()) and not line.lstrip().startswith(">") for line in text.splitlines())
        if own_count >= quote_count:
            text = quotes.sub(_blank_keep_newlines, text)
    if suffix == ".tex":
        text = re.sub(
            r"\\begin\{(verbatim|lstlisting|equation\*?|align\*)\}.*?\\end\{\1\}",
            _blank_keep_newlines,
            text,
            flags=re.DOTALL,
        )
        text = re.sub(r"\$\$.*?\$\$|\$.*?\$|\\\[.*?\\\]", _blank_keep_newlines, text, flags=re.DOTALL)
        text = re.sub(r"(?<!\\)%.*", _blank_keep_newlines, text)
        return re.sub(r"\\[A-Za-z@]+\*?(?:\[[^]]*\])?", _blank_keep_newlines, text)
    if suffix in {".adoc", ".asciidoc"}:
        text = re.sub(r"^(-{4,}|\.{4,})\s*$.*?^\1\s*$", _blank_keep_newlines, text, flags=re.MULTILINE | re.DOTALL)
        return re.sub(r"^//.*$|^:[^:]+:.*$", _blank_keep_newlines, text, flags=re.MULTILINE)
    if suffix == ".org":
        text = re.sub(r"^#\+begin_[^\n]*$.*?^#\+end_[^\n]*$", _blank_keep_newlines, text, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)
        return re.sub(r"^\s*#.*$", _blank_keep_newlines, text, flags=re.MULTILINE)
    if suffix == ".typ":
        text = re.sub(r"`{3,}.*?`{3,}", _blank_keep_newlines, text, flags=re.DOTALL)
        return re.sub(r"^\s*#.*$", _blank_keep_newlines, text, flags=re.MULTILINE)
    return text


def _sniff_prose(text: str) -> bool:
    head = text[:1024]
    if head.startswith("#!"):
        return False
    letters = sum(char.isalpha() for char in head)
    spaces = sum(char.isspace() for char in head)
    return bool(re.search(r"[.!?](?:\s|$)", head) and letters + spaces and (letters + spaces) / len(head) > 0.7)


HTML_HIDDEN_RE = re.compile(r"<!--.*?-->|<(script|style|code|pre)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
HTML_ENTITY_RE = re.compile(r"&(?:[a-zA-Z][a-zA-Z0-9]*|#(?:\d+|[xX][0-9A-Fa-f]+));")
INLINE_CODE_RE = re.compile(r"`[^`]*`")


def _strip_english_hidden(text: str) -> str:
    text = HTML_HIDDEN_RE.sub(_blank_keep_newlines, text)
    return TAG_RE.sub(_blank_keep_newlines, text)


def _strip_inline_code(text: str) -> str:
    text = HTML_ENTITY_RE.sub("  ", text)
    return INLINE_CODE_RE.sub("  ", text)
