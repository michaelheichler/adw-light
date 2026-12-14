
from __future__ import annotations

import ast
import re
import tokenize
from io import StringIO
from itertools import chain
from typing import NamedTuple

try:
    from . import comment_shapes, language_index
    from .catalog_actions import action_text
    from .comment_directives import (
        HEADER_COMMENT_RE,
        is_pure_switch,
        is_unconfirmed_switch,
        tool_switch,
    )
    from .comment_reason import MARKER, states_why
    from .comment_wp_header import wordpress_plugin_header_metadata_lines
    from .comment_shapes import (
        NO_AUTHORS,
        CommentRow,
        accepted_comment_spans,
        comment_shape_findings,
        inline_comments,
        inline_slash_rows,
        without_shape_passed,
    )
    from .findings import Finding, finding_row, spanning
    from .markup import PYTHON_LANGUAGE
    from .slop_phrase import EnglishRule, PhraseFamily, _literal_office_idiom
    from .tag_lines import SECTION_LABEL_RE, is_tag_only_comment
    from .test_rules.principle_citation import without_verified_citations
except ImportError:
    import comment_shapes as flat_comment_shapes
    import language_index
    from catalog_actions import action_text
    from comment_directives import (
        HEADER_COMMENT_RE,
        is_pure_switch,
        is_unconfirmed_switch,
        tool_switch,
    )
    from comment_reason import MARKER, states_why
    from comment_wp_header import wordpress_plugin_header_metadata_lines as _flat_wp_header_lines
    from comment_shapes import (
        NO_AUTHORS,
        CommentRow,
        accepted_comment_spans,
        comment_shape_findings,
        inline_comments,
        inline_slash_rows,
        without_shape_passed,
    )
    from findings import Finding, finding_row, spanning
    from markup import PYTHON_LANGUAGE
    from slop_phrase import EnglishRule, PhraseFamily, _literal_office_idiom
    from tag_lines import SECTION_LABEL_RE, is_tag_only_comment
    from test_rules.principle_citation import without_verified_citations

    comment_shapes = flat_comment_shapes
    wordpress_plugin_header_metadata_lines = _flat_wp_header_lines

COMMENT_CHAR_CAP = 80
BYTE_ORDER_MARK = "\ufeff"
WHAT_COMMENT_ACTION = action_text("what_comment")
UNCONFIRMED_RULE = "unconfirmed_directive"
UNCONFIRMED_DETAIL = "Comment looks like a tool switch that the shape cannot confirm in "
UNCONFIRMED_ACTION = action_text(UNCONFIRMED_RULE)
VC_COMMENT_RE = re.compile(
    r"^\s*(?:previously|formerly|originally|no\s+longer|used\s+to)\b"
    r"|^\s*(?:was|were)\s+\w+"
    r"|^\s*(?!(?:embed|imbed|shred)\b)[a-z]+[^e\W]ed\b[^.!?\n]{0,60}?\b(?:from|instead\s+of|previously|formerly|before)\b"
    r"|^\s*(?!(?:embed|imbed|shred)\b)[a-z]+[^e\W]ed\s+(?:(?:\w+\s+){0,3}?(?:to|into)|(?:\w+\s+){1,3}?with)\b",
    re.IGNORECASE,
)
_MARKER_TAGS = "|".join(("TO" + "DO", "FIX" + "ME", "X" + "XX", "HA" + "CK"))
_NO_SPACE_HASH = "(?=(?:" + _MARKER_TAGS + r")\b)"
COMMENT_RE = re.compile(r"^\s*(?:///?[ \t]*|#(?!\!)(?:[ \t]+|(?=$)|" + _NO_SPACE_HASH + r")|/\*[ \t]*)(.*)")
INLINE_HASH_COMMENT_RE = re.compile(r"(?:^|(?<=\s))#(?!\!)(?:[ \t]+|(?=$)|" + _NO_SPACE_HASH + r")(.*)")
BLOCK_COMMENT_RE = re.compile(r"/\*.*?(?:\*/|\Z)|<!--.*?(?:-->|\Z)", re.DOTALL)
BLOCK_OPENER_TO_CLOSER = {"/*": "*/", "<!--": "-->"}
BLOCK_OPENER_RE = re.compile("|".join(map(re.escape, BLOCK_OPENER_TO_CLOSER)))
BLOCK_COMMENT_TAIL_RE = re.compile(
    r"(?P<block>/\*.*?(?:\*/|\Z)|<!--.*?(?:-->|\Z))(?P<tail>[^\n]*)", re.DOTALL,
)
SHELL_LANGUAGE = "Shell"
COMMENTED_CODE_RE = re.compile(r"^\s*(?://|#|/\*)\s*(def |class |if |for |while |return |import |from |const |let |var |(?!(?:" + _MARKER_TAGS + r")\()\w+\()", re.IGNORECASE)
LETTER_RE = re.compile(r"[^\W\d_]")
TAG_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 _/-]{0,24}:(?:\s|$)")
STRUCTURED_TAG_RE = re.compile(r"^(?:why|invariant):\s*\S", re.IGNORECASE)
TOOL_CODE_PREFIX_RE = re.compile(r"^(?:[A-Za-z]{1,6}\d{1,4}(?:[\s,]+|$))+")
INLINE_DIRECTIVE_SPLIT_RE = re.compile(r"\s+#\s*")
TRIPLE_STRING_RE = re.compile(r"(?P<quote>\"\"\"|''').*?(?P=quote)", re.DOTALL)


DEFERRED_WORK_TAGS = "|".join(("TO" + "DO", "FIX" + "ME", "X" + "XX", "HA" + "CK"))
DEFERRED_TAG_RE = re.compile(r"^(?:" + DEFERRED_WORK_TAGS + r")\b:?[ \t]*", re.IGNORECASE)
CLEAN_CODE_LINE_RULES = (
    (re.compile(r"(?://|#|/\*)\s*(bug|case|fix|issue|step|note)\s+[A-Z0-9]\s*[:.\-]", re.IGNORECASE),
     "bug_label_comment", "Comment labels a case by letter or number in ", action_text("bug_label_comment"), "comment"),
    (re.compile(r"(?://|#|/\*)\s*.*\b(?:" + "|".join(("ha" + "cky", "not sure why", "work" + "around", "ug" + "ly")) + r")\b", re.IGNORECASE),
     "apology_comment", "Comment apologizes for code in ", action_text("apology_comment"), "comment"),
    (COMMENTED_CODE_RE, "commented_code",
     "Commented code remains in ", action_text("commented_code"), "code"),
)


COMMENT_BODY_RULES = (
    (lambda text: bool(VC_COMMENT_RE.match(text)), "version_control_comment",
     "Comment narrates change history in ", action_text("version_control_comment")),
    (lambda text: len(text) > COMMENT_CHAR_CAP, "long_comment",
     "Long comment in ", action_text("long_comment").format(cap=COMMENT_CHAR_CAP)),
    (lambda text: bool(re.match(r"^(?:now(?:\s+we)?|this\s+(?:function|method|class))\b", text, re.IGNORECASE)),
     "narration_comment", "Comment narrates code in ", action_text("narration_comment")),
)


READABILITY_RULES = (
    EnglishRule(PhraseFamily.compile(
        r"\b(?:hope this helps|let me know if you (?:need anything else|have any questions)|"
        r"feel free to (?:ask|reach out)|happy to (?:help|clarify|assist)|"
        r"in short,? (?:that|this) (?:is|was)|to (?:wrap|sum) (?:things |it |this )?up|"
        r"and there you have it)\b",
    ), "ai_closer", action_text("ai_closer")),
    EnglishRule(PhraseFamily.compile(
        r"^\s*(?:(?:great question|to answer your question|looking at your)\b|sure!|"
        r"(?:hello|hi|hey|welcome)(?: there| again| back)?(?=[,!:]|$)|thanks? (?:you )?for (?:asking|the question)\b)",
    ), "greeting_opener", action_text("greeting_opener")),
    EnglishRule(PhraseFamily.compile(
        r"\b(?:could|may|might|should|would)\s+(?:perhaps|possibly|potentially|probably)\b|"
        r"\b(?:perhaps|possibly|potentially|probably)\b[^.!?;,\n]{0,100}?"
        r"\b(?:could|may|might|should|would|perhaps|possibly|potentially|probably)\b",
    ), "hedge_stack", action_text("hedge_stack")),
    EnglishRule(PhraseFamily.compile(
        r"\b(?:circl(?:e|es|ed|ing) back|touch(?:es|ed|ing)? base|get(?:s|ting)? the ball rolling|"
        r"on the same page|low-hanging fruit|mov(?:e|es|ed|ing) the needle|boil(?:s|ed|ing)? the ocean|"
        r"get(?:s|ting)? (?:everyone|the team|us) aligned|reconnect(?:s|ed|ing)? on|"
        r"gain(?:s|ed|ing)? traction)\b",
        literal=_literal_office_idiom,
    ), "corporate_idiom", action_text("corporate_idiom")),
)


def _globs_look_like_blocks(path: str) -> bool:
    return language_index.resolve(path).language == SHELL_LANGUAGE


def is_readable_comment(comment: str) -> bool:
    patterns = (COMMENT_RE, INLINE_HASH_COMMENT_RE, BLOCK_COMMENT_RE)
    return any(pattern.match(comment) for pattern in patterns)


def _inline_directive(text: str) -> bool:
    return all(is_pure_switch("# " + part) for part in INLINE_DIRECTIVE_SPLIT_RE.split(text))


def _judged_text(text: str) -> str | None:
    if HEADER_COMMENT_RE.search(text) or _inline_directive(text) or is_unconfirmed_switch(text):
        return None
    if is_tag_only_comment(text):
        return None
    switch = tool_switch(text)
    return text if switch is None else switch.reason or None


def _comment_text(line: str) -> str | None:
    line = line.removeprefix(BYTE_ORDER_MARK)
    leading = COMMENT_RE.match(line)
    body = leading or INLINE_HASH_COMMENT_RE.search(line)
    if not body or (leading and _is_passed_whole(line.strip())):
        return None
    return _judged_text(body.group(1).strip())


def _is_passed_whole(comment: str) -> bool:
    return is_pure_switch(comment) or is_tag_only_comment(comment)


def _comment_body_lines(text: str) -> list[tuple[int, str, str]]:
    lines = text.splitlines() or [""]
    result = []
    for number, line in enumerate(lines, 1):
        comment = _comment_text(line)
        if comment is not None:
            result.append((number, line, comment))
    return result


def _normalize_block_comments(text: str, path: str = "") -> str:
    if path and _globs_look_like_blocks(path):
        return text
    wp_metadata_lines = wordpress_plugin_header_metadata_lines(path, text) if path else frozenset()
    def replace(match: re.Match) -> str:
        start_line = text.count("\n", 0, match.start()) + 1 if wp_metadata_lines else 0
        output = []
        for offset, line in enumerate(match.group("block").splitlines(keepends=True)):
            ending = line[len(line.rstrip("\r\n")):]
            if wp_metadata_lines and start_line + offset in wp_metadata_lines:
                output.append(ending)
                continue
            body = line.rstrip("\r\n").strip()
            if body not in {"/*", "/**", "*/", "<!--", "-->"}:
                body = re.sub(r"^(?:/\*+|<!--|\*)\s*|\s*(?:\*/|-->)$", "", body)
            else:
                body = ""
            output.append(("// " + body if body else "//") + ending)
        tail = match.group("tail")
        if tail:
            output[-1] = output[-1] + " " * len(tail)
        return "".join(output)
    return BLOCK_COMMENT_TAIL_RE.sub(replace, text)


def _multiline_comment_findings(path: str, text: str) -> list[dict]:
    if _globs_look_like_blocks(path):
        return []
    return [
        spanning(Finding(family="comment", rule="prose_comment_block", line=text.count("\n", 0, match.start()) + 1, detail="Comment block narrates in " + path, force=True, snippet=(match.group(0).splitlines()[0]).strip()[:180], action=action_text("prose_comment_block"), path=None, severity=None, tool_use_id=None).to_dict(), text.count("\n", 0, match.end() - 1) + 1)
        for match in BLOCK_COMMENT_RE.finditer(text)
        if "\n" in match.group(0) and LETTER_RE.search(match.group(0))
        and not _structured_block_comment(match.group(0)) and not is_tag_only_comment(match.group(0))
    ]


def _structured_block_comment(text: str) -> bool:
    normalized = _normalize_block_comments(text)
    rows = [row[3:].strip() for row in normalized.splitlines() if row[3:].strip()]
    return bool(rows) and all(HEADER_COMMENT_RE.search(row) for row in rows)


def _tag_body(text: str) -> str:
    match = TAG_LINE_RE.match(text)
    return TOOL_CODE_PREFIX_RE.sub("", text[match.end():].strip()) if match else text


def _narrates_code(text: str) -> bool:
    if not text or not LETTER_RE.search(text):
        return False
    if DEFERRED_TAG_RE.match(text) or STRUCTURED_TAG_RE.match(text):
        return False
    return bool(LETTER_RE.search(_tag_body(text)))


def _following_code(original: str, comments: list[tuple[int, str, str]]) -> dict[int, str]:
    numbered = {number for number, _, _ in comments}
    following = {}
    next_line = ""
    for number, line in reversed(list(enumerate(original.splitlines(), 1))):
        if number in numbered:
            following[number] = next_line
        elif line.strip() and not COMMENT_RE.match(line):
            next_line = line.strip()
    return following


def _what_comment_findings(path: str, comment_rows: list[tuple[int, str, str]], following: dict[int, str]) -> list[dict]:
    rows = []
    for line_number, line, comment in comment_rows:
        if not _narrates_code(comment):
            continue
        if states_why(_tag_body(comment), following[line_number]):
            continue
        rows.append(Finding(family="comment", rule="what_comment", line=line_number, detail="Comment states what the code does in " + path, force=True, snippet=(line).strip()[:180], action=WHAT_COMMENT_ACTION, path=None, severity=None, tool_use_id=None).to_dict())
    return rows


def _comment_body_rows(path: str, line_number: int, line: str) -> list[dict]:
    text = _comment_text(line)
    if text is None:
        return []
    rows = [
        Finding(family="comment", rule=rule, line=line_number, detail=detail + path, force=True, snippet=(line).strip()[:180], action=action, path=None, severity=None, tool_use_id=None).to_dict()
        for matches, rule, detail, action in COMMENT_BODY_RULES
        if matches(text)
    ]
    rows.extend(
        Finding(family="comment", rule=rule, line=line_number, detail="Readable comment rule in " + path, force=True, snippet=(line).strip()[:180], action=action, path=None, severity=None, tool_use_id=None).to_dict()
        for family, rule, action in READABILITY_RULES
        if any(pattern.search(text) for pattern in family.patterns)
    )
    return rows


def _weak_why_findings(path: str, comment_rows: list[tuple[int, str, str]], following: dict[int, str]) -> list[dict]:
    findings = []
    for line_number, line, comment in comment_rows:
        label = bool(re.match(r"^(?:[A-Z](?:\d+)?\s*:|just in case[.!]?$)", comment, re.I))
        if not label and (not MARKER.search(comment) or states_why(comment, following[line_number])):
            continue
        findings.append(Finding(family="comment", rule="weak_why_comment", line=line_number, detail="Causal wording lacks a concrete reason in " + path, force=True, snippet=(line).strip()[:180], action=action_text("weak_why_comment"), path=None, severity=None, tool_use_id=None).to_dict())
    return findings


def scan_comment_line(path: str, line_number: int, line: str, active: frozenset[str]) -> list[dict]:
    if _comment_text(line) is None:
        return []
    rows = [
        Finding(family=family, rule=rule, line=line_number, detail=detail + path, force=True, snippet=(line).strip()[:180], action=action, path=None, severity=None, tool_use_id=None).to_dict()
        for regex, rule, detail, action, family in CLEAN_CODE_LINE_RULES
        if family in active and regex.search(line)
    ]
    rows.extend(_comment_body_rows(path, line_number, line) if "comment" in active else [])
    return rows


def comment_runs(text: str) -> list[list[tuple[int, str]]]:
    lines = text.splitlines()
    runs: list[list[tuple[int, str]]] = []
    run: list[tuple[int, str]] = []
    for number, line in enumerate(lines, 1):
        body = COMMENT_RE.match(line)
        if body and body.group(1).strip() and not _is_passed_whole(line.strip()):
            run.append((number, line))
            continue
        if run:
            runs.append(run)
        run = []
    if run:
        runs.append(run)
    return runs


def _is_header_run(run: list[tuple[int, str]]) -> bool:
    for _line_number, line in run:
        body = COMMENT_RE.match(line)
        if not body:
            return False
        text = body.group(1).strip()
        if not HEADER_COMMENT_RE.search(text):
            return False
    return True


def _flush_comment_run(path: str, run: list[tuple[int, str]]) -> list[dict]:
    if len(run) < 2 or _is_header_run(run):
        return []
    line_number, line = run[0]
    return [spanning(Finding(family="comment", rule="prose_comment_block", line=line_number, detail="Comment block narrates in " + path, force=True, snippet=(line).strip()[:180], action=action_text("prose_comment_block", "run"), path=None, severity=None, tool_use_id=None).to_dict(), run[-1][0])]


def _scan_comment_blocks(path: str, text: str) -> list[dict]:
    findings: list[dict] = []
    for run in comment_runs(text):
        findings.extend(_flush_comment_run(path, run))
    return findings


def _scope_docstring(scope) -> tuple[int, str] | None:
    body = getattr(scope, "body", [])
    first = body[0] if body else None
    if not isinstance(first, ast.Expr):
        return None
    value = first.value
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        return None
    return getattr(first, "lineno", 1), value.value


def _structured_api_docstring(value: str) -> bool:
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not lines or not states_why(lines[0]):
        return False
    section = False
    for line in lines[1:]:
        if SECTION_LABEL_RE.match(line) or re.match(r"^(?:Raises?|Returns?|Yields?)\s+\S", line):
            section = True
        elif not section:
            return False
    return section


def _narrating_docstring(scope) -> tuple[int, str] | None:
    hit = _scope_docstring(scope)
    if not hit or "\n" not in hit[1].strip() or _structured_api_docstring(hit[1]):
        return None
    return hit


def _what_docstring_rows(path: str, hit: tuple[int, str], code: str) -> list[dict]:
    start, value = hit
    rows = []
    structured = False
    for offset, raw_line in enumerate(value.splitlines()):
        line = raw_line.strip()
        if offset > 0 and (SECTION_LABEL_RE.match(line) or re.match(r"^(?:Raises?|Returns?|Yields?)\s+\S", line)):
            structured = True
        if not _narrates_code(line):
            structured = structured or bool(SECTION_LABEL_RE.match(line))
            continue
        if structured:
            continue
        if states_why(_tag_body(line), code):
            continue
        rows.append(Finding(family="comment", rule="what_docstring", line=start + offset, detail="Docstring states what the code does in " + path, force=True, snippet=(line).strip()[:180], action=action_text("what_docstring"), path=None, severity=None, tool_use_id=None).to_dict())
    return rows


def _docstring_scopes(tree) -> list:
    if tree is None:
        return []
    return [tree, *(node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))]


def _what_docstring_findings(path: str, tree, lines: list[str]) -> list[dict]:
    findings = []
    for scope in _docstring_scopes(tree):
        hit = _scope_docstring(scope)
        if hit:
            next_node = next(iter(scope.body[1:]), None)
            code = " ".join(filter(None, (lines[scope.lineno - 1] if hasattr(scope, "name") else "", lines[next_node.lineno - 1] if next_node else "")))
            findings.extend(_what_docstring_rows(path, hit, code))
    return findings


def _scan_docstrings(path: str, tree) -> list[dict]:
    findings: list[dict] = []
    for scope in _docstring_scopes(tree):
        narration = _narrating_docstring(scope)
        if narration:
            findings.append(spanning(Finding(family="comment", rule="docstring_narration", line=narration[0], detail="Multi-line docstring narrates in " + path, force=True, snippet=(narration[1]).strip()[:180], action=action_text("docstring_narration"), path=None, severity=None, tool_use_id=None).to_dict(), getattr(scope.body[0], "end_lineno", None)))
    return findings


def _lexical_docstring_findings(path: str, text: str) -> list[dict]:
    findings = []
    for match in TRIPLE_STRING_RE.finditer(text):
        value = match.group(0)[3:-3]
        if "\n" not in value.strip() or _structured_api_docstring(value):
            continue
        line = text.count("\n", 0, match.start()) + 1
        before = [row.strip() for row in text[:match.start()].splitlines() if row.strip()]
        if before and not _lexical_scope_header(before):
            continue
        findings.append(spanning(Finding(family="comment", rule="docstring_narration", line=line, detail="Multi-line docstring narrates in " + path, force=True, snippet=(value).strip()[:180], action=action_text("docstring_narration"), path=None, severity=None, tool_use_id=None).to_dict(), text.count("\n", 0, match.end() - 1) + 1))
    return findings



def python_comment_tokens(text: str) -> dict[int, str]:
    notes: dict[int, str] = {}
    try:
        for token in tokenize.generate_tokens(StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                notes[token.start[0]] = token.string
    except (tokenize.TokenError, IndentationError):
        pass
    return notes


def _is_python(path: str) -> bool:
    return language_index.resolve(path).language == PYTHON_LANGUAGE


class CommentSource(NamedTuple):
    path: str
    source: str
    tree: ast.Module | None
    original: str
    humans: frozenset[str] = NO_AUTHORS


def _row_span(row: dict) -> tuple[object, object, object]:
    return row["rule"], row["line"], row.get("end_line")


def scan_comment_contract(comment_source: CommentSource) -> list[dict]:
    path, source, tree, original, humans = comment_source
    source, original = source.removeprefix(BYTE_ORDER_MARK), original.removeprefix(BYTE_ORDER_MARK)
    findings = _multiline_comment_findings(path, source)
    block_spans = {_row_span(row) for row in findings}
    comments, following, rows = _shape_input(path, source, original)
    normalized = _normalize_block_comments(source, path)
    findings.extend(_what_comment_findings(path, comments, following))
    findings.extend(_what_docstring_findings(path, tree, original.splitlines()))
    run_rows = _scan_comment_blocks(path, normalized)
    findings.extend(row for row in run_rows if _row_span(row) not in block_spans)
    findings.extend(_scan_docstrings(path, tree))
    if tree is None and _is_python(path):
        findings.extend(_lexical_docstring_findings(path, original))
    findings.extend(_weak_why_findings(path, comments, following))
    comment_lines = comment_shapes.CommentLines(rows, original.splitlines())
    findings.extend(comment_shape_findings(path, comment_lines, humans))
    findings.extend(_unconfirmed_findings(path, normalized, original))
    return findings


def _unconfirmed_findings(path: str, normalized: str, original: str) -> list[dict]:
    leading = (
        (number, body.group(1).strip()) for number, line in enumerate(normalized.splitlines(), 1)
        if (body := COMMENT_RE.match(line) or INLINE_HASH_COMMENT_RE.search(line))
    )
    inline = ((comment.line, comment.body) for comment in inline_comments(path, original))
    line_to_text = {
        number: text for number, text in chain(leading, inline) if is_unconfirmed_switch(text)
    }
    lines = original.splitlines()
    return [
        finding_row("comment", UNCONFIRMED_RULE, number, UNCONFIRMED_DETAIL + path,
                    lines[number - 1] if number <= len(lines) else text, UNCONFIRMED_ACTION)
        for number, text in sorted(line_to_text.items())
    ]


def shape_passed_removed(path: str, source: str, original: str, findings: list[dict]) -> list[dict]:
    rows = _shape_input(path, source, original)[2]
    return without_shape_passed(without_verified_citations(path, original, findings), accepted_comment_spans(rows, original.splitlines()))


def _shape_input(path: str, source: str, original: str) -> tuple[list[tuple[int, str, str]], dict[int, str], list[CommentRow]]:
    source, original = source.removeprefix(BYTE_ORDER_MARK), original.removeprefix(BYTE_ORDER_MARK)
    normalized = _normalize_block_comments(source, path)
    comments = _comment_body_lines(normalized)
    following = _following_code(original, comments)
    rows = _shape_rows(comments, following)
    selection = comment_shapes.InlineSelection({row.line for row in rows}, _judged_text)
    rows.extend(inline_slash_rows(path, original, selection))
    return comments, following, sorted(rows)


def _inline_code(line: str, comment: str) -> str:
    cut = line.rfind(comment) if comment else -1
    return line[:cut].rstrip().rstrip("/#* ").strip() if cut > 0 else line.strip()


def _shape_rows(comments: list[tuple[int, str, str]], following: dict[int, str]) -> list[CommentRow]:
    rows = []
    for number, line, comment in comments:
        leading = bool(COMMENT_RE.match(line))
        rows.append(CommentRow(number, comment, leading, following[number] if leading else _inline_code(line, comment)))
    return rows


def _lexical_scope_header(lines: list[str]) -> bool:
    for line in reversed(lines):
        if re.match(r"(?:async\s+)?def\b|class\b", line):
            return True
        if line.endswith(":") and line not in {"):", "]:", "}:"}:
            return False
        if re.match(r"(?:return|raise|yield|import|from|[A-Za-z_]\w*\s*=)\b", line):
            return False
    return False
