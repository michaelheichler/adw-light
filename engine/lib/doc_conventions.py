from __future__ import annotations

import ast
import re
from collections.abc import Callable
from typing import Any, NamedTuple, Protocol

try:
    from .catalog_actions import action_text
    from .comment_rules import CommentSource
    from .comment_shapes import human_authors
    from .declaration_mask import declaration_view
    from .doc_comments import DocBlock, DocKind, attached_docs
    from .doc_prose import DocScan, doc_findings
    from .findings import finding_row
    from .language_model import blanked
    from .markup import replace_inline_code
    from .tag_lines import comment_body_lines
except ImportError:
    from catalog_actions import action_text
    from comment_rules import CommentSource
    from comment_shapes import human_authors
    from declaration_mask import declaration_view
    from doc_comments import DocBlock, DocKind, attached_docs
    from doc_prose import DocScan, doc_findings
    from findings import finding_row
    from language_model import blanked
    from markup import replace_inline_code
    from tag_lines import comment_body_lines


REFERENCE = re.compile(r"\[([A-Za-z_]\w*(?:\.\w+)*)\]")
CODE_WORD = re.compile(r"\w+")
CODE_DOTTED_CHAIN = re.compile(r"\w+(?:\.\w+)+")
NAME_SEPARATOR = "."
REPLACED_DOC_RULES = frozenset({"what_docstring", "docstring_narration"})
REFERENCE_ACTION = action_text("unresolved_doc_reference")
type RowScan = Callable[..., list[dict]]


class ScanFacts(Protocol):
    @property
    def path(self) -> str: ...
    @property
    def text(self) -> str: ...
    @property
    def config(self) -> dict: ...
    @property
    def tree(self) -> Any: ...
    @property
    def code_file(self) -> bool: ...


class CommentScans(NamedTuple):
    contract: RowScan
    scan_all: RowScan


class CodeNames(NamedTuple):
    words: frozenset[str]
    dotted_chains: str


class DocSource(NamedTuple):
    blocks: tuple[DocBlock, ...] | None
    source: str


def doc_source(context: ScanFacts, comment_source: str) -> DocSource:
    blocks = attached_docs(context.path, context.text) if context.code_file else None
    if not blocks:
        return DocSource(blocks, comment_source)
    spans = [(block.start, block.end) for block in blocks]
    return DocSource(blocks, blanked(comment_source, spans))


def comment_findings(context: ScanFacts, docs: DocSource, scans: CommentScans) -> list[dict]:
    humans = human_authors(context.config)
    comment_source = CommentSource(context.path, docs.source, context.tree, context.text, humans)
    rows = scans.contract(comment_source)
    if not docs.blocks:
        return rows
    doc_lines = {line for block in docs.blocks for line in range(block.line, block.end_line + 1)}
    rows = [
        row for row in rows
        if row["rule"] not in REPLACED_DOC_RULES or row["line"] not in doc_lines
    ]
    names = code_names(reference_source(context.text, context.path, context.tree))
    doc_scan = DocScan(context.path, context.config, scans.scan_all)
    for block in docs.blocks:
        rows.extend(unresolved_links(block, names))
        rows.extend(doc_findings(doc_scan, block))
    return rows


def reference_source(text: str, path: str, tree: Any) -> str:
    if tree is None:
        return declaration_view(text, path)
    return " ".join(name for node in ast.walk(tree) for key in ("name", "id", "arg", "attr", "asname") if isinstance(name := getattr(node, key, None), str))


def _without_code(_code: str) -> str:
    return ""


def code_names(code: str) -> CodeNames:
    chains = "".join(
        f" {NAME_SEPARATOR}{chain}{NAME_SEPARATOR} " for chain in CODE_DOTTED_CHAIN.findall(code)
    )
    return CodeNames(frozenset(CODE_WORD.findall(code)), chains)


def _is_known_name(names: CodeNames, reference: str) -> bool:
    if NAME_SEPARATOR not in reference:
        return reference in names.words
    return f"{NAME_SEPARATOR}{reference}{NAME_SEPARATOR}" in names.dotted_chains


def unresolved_links(block: DocBlock, names: CodeNames) -> list[dict]:
    body_lines = comment_body_lines(block.text, docstring=block.kind is DocKind.DOCSTRING)
    missing = {
        (block.line + offset, match[1]): match[0]
        for offset, line in enumerate(body_lines)
        for match in REFERENCE.finditer(replace_inline_code(line, _without_code))
        if not _is_known_name(names, match[1])
    }
    return [
        finding_row("comment", "unresolved_doc_reference", line_number,
                    "No matching name in this file", snippet, REFERENCE_ACTION)
        for (line_number, _reference), snippet in missing.items()
    ]
