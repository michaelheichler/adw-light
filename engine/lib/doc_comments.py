from __future__ import annotations

from enum import StrEnum
from typing import Any, NamedTuple

try:
    from . import grammar_spans, language_index, language_layer
    from .comment_directives import WORDS
    from .tree_layer_walk import BODY_SUFFIXES, _Offsets
except ImportError:
    import grammar_spans
    import language_index
    import language_layer
    from comment_directives import WORDS
    from tree_layer_walk import BODY_SUFFIXES, _Offsets


class DocKind(StrEnum):
    COMMENT = "comment"
    DOCSTRING = "docstring"


class DocBlock(NamedTuple):
    kind: DocKind
    start: int
    end: int
    line: int
    end_line: int
    text: str


DOC_MARKERS: tuple[str, ...] = tuple(WORDS["doc_markers"])
DOC_MARKER_EXCLUSIONS: tuple[str, ...] = tuple(WORDS["doc_marker_exclusions"])
DECLARATION_SUFFIXES: tuple[str, ...] = tuple(WORDS["doc_declaration_suffixes"])
SKIP_SIBLING_MARKS: tuple[str, ...] = tuple(WORDS["doc_skip_sibling_marks"])
BODY_FIELD = "body"
DECLARATION_FIELD = "declaration"
DECLARATOR_FIELD = "declarator"
PARAMETER_FIELDS = ("parameters", "parameter")
PARAMETER_LIST_SUFFIX = "parameters"
PARAMETER_OPENER = "("
MEMBER_BODY_SUFFIX = "body"
SCOPE_CHILD_SUFFIXES = (*BODY_SUFFIXES, PARAMETER_LIST_SUFFIX)


def _end_line(node: Any) -> int:
    row, column = node.end_point
    return row if column == 0 and row > node.start_point.row else row + 1


def _is_docstring_body(node: Any) -> bool:
    parent = node.parent
    if parent is None:
        return True
    if not parent.type.endswith(DECLARATION_SUFFIXES):
        return False
    body = parent.child_by_field_name("body")
    return node == body if body is not None else node.type.endswith(BODY_SUFFIXES)


def _has_parameter_opener(owner: Any) -> bool:
    return any(child.type == PARAMETER_OPENER for child in owner.children)


def _has_declared_parameters(node: Any) -> bool:
    declarator = node
    while declarator is not None:
        if any(declarator.child_by_field_name(field) is not None for field in PARAMETER_FIELDS):
            return True
        declarator = declarator.child_by_field_name(DECLARATOR_FIELD)
    return False


def _has_parameter_field(owner: Any) -> bool:
    return _has_declared_parameters(owner) or _has_parameter_opener(owner)


def _has_unfielded_scope_child(node: Any) -> bool:
    return any(
        child.is_named and child.type.endswith(SCOPE_CHILD_SUFFIXES)
        for index, child in enumerate(node.children)
        if node.field_name_for_child(index) is None
    )


def _is_binding(declaration: Any) -> bool:
    has_body = declaration.child_by_field_name(BODY_FIELD) is not None
    defines_scope = has_body or _has_declared_parameters(declaration)
    return not (defines_scope or _has_unfielded_scope_child(declaration))


def _has_parameter_child(owner: Any) -> bool:
    child_types = (child.type for child in owner.named_children)
    has_parameter_list = any(kind.endswith(PARAMETER_LIST_SUFFIX) for kind in child_types)
    return has_parameter_list or _has_parameter_opener(owner)


def _is_declaration_shaped(node: Any) -> bool:
    declaration = node.child_by_field_name(DECLARATION_FIELD) or node
    is_mark = any(mark in node.type for mark in SKIP_SIBLING_MARKS)
    return is_mark or declaration.type.endswith(DECLARATION_SUFFIXES)


def _has_statement(body: Any) -> bool:
    return not all(_is_declaration_shaped(child) for child in body.named_children)


def _is_callable_body(body: Any) -> bool:
    owner = body.parent
    if owner is None:
        return False
    fielded_body = owner.child_by_field_name(BODY_FIELD)
    if fielded_body is not None:
        takes_parameters = body == fielded_body and _has_parameter_field(owner)
    else:
        takes_parameters = body.type.endswith(BODY_SUFFIXES) and _has_parameter_child(owner)
    holds_code = not body.type.endswith(MEMBER_BODY_SUFFIX) or _has_statement(body)
    return takes_parameters and holds_code


def _is_inside_callable_body(node: Any) -> bool:
    ancestor = node.parent
    while ancestor is not None and not _is_callable_body(ancestor):
        ancestor = ancestor.parent
    return ancestor is not None


def _first_string(statement: Any) -> Any | None:
    if statement.type == "expression_statement" and statement.named_child_count == 1:
        statement = statement.named_child(0)
    if statement.type == "string" and not statement.has_error:
        return statement
    return None


class _DocWalk:
    def __init__(self, text: str) -> None:
        self.text = text
        self.offsets = _Offsets(text)
        self.blocks: list[DocBlock] = []

    def record(self, kind: DocKind, span: tuple[Any, Any]) -> None:
        first, last = span
        start = self.offsets.char(first.start_byte)
        end = self.offsets.char(last.end_byte)
        while end > start and self.text[end - 1] in "\r\n":
            end -= 1
        self.blocks.append(DocBlock(
            kind, start, end, first.start_point.row + 1, _end_line(last), self.text[start:end],
        ))

    def is_doc_marker(self, node: Any) -> bool:
        start = self.offsets.char(node.start_byte)
        end = self.offsets.char(node.end_byte)
        return self.text.startswith(DOC_MARKERS, start, end) and not self.text.startswith(
            DOC_MARKER_EXCLUSIONS, start, end,
        )

    def collect(self, root: Any) -> tuple[DocBlock, ...]:
        stack = [root]
        while stack:
            parent = stack.pop()
            children = parent.named_children
            self.siblings(children, first_statement=_is_docstring_body(parent))
            stack.extend(
                child for child in children
                if child.named_child_count and "comment" not in child.type
            )
        return tuple(sorted(self.blocks, key=lambda block: block.start))

    def siblings(self, children: list[Any], *, first_statement: bool) -> None:
        pending: list[tuple[Any, Any]] = []
        previous_end = -1
        for node in children:
            if node.start_point.row > previous_end:
                pending.clear()
            previous_end = _end_line(node)
            if "comment" in node.type:
                self.add_comment(pending, node)
                continue
            if first_statement and (string := _first_string(node)) is not None:
                self.record(DocKind.DOCSTRING, (string, string))
            first_statement = False
            if pending and not any(mark in node.type for mark in SKIP_SIBLING_MARKS):
                self.attach(pending, node)
                pending.clear()

    def add_comment(self, pending: list[tuple[Any, Any]], node: Any) -> None:
        if not self.is_doc_marker(node):
            return
        previous = pending[-1][1] if pending else None
        if previous is not None and self.is_neighboring(previous, node):
            pending[-1] = (pending[-1][0], node)
        else:
            pending.append((node, node))

    def is_neighboring(self, previous: Any, node: Any) -> bool:
        if node.start_point.row > _end_line(previous):
            return False
        start = self.offsets.char(previous.end_byte)
        end = self.offsets.char(node.start_byte)
        return not self.text[start:end].strip()

    def attach(self, pending: list[tuple[Any, Any]], sibling: Any) -> None:
        declaration = sibling.child_by_field_name(DECLARATION_FIELD) or sibling
        if sibling.has_error or declaration.has_error:
            return
        if not declaration.type.endswith(DECLARATION_SUFFIXES):
            return
        if _is_binding(declaration) and _is_inside_callable_body(sibling):
            return
        for span in pending:
            self.record(DocKind.COMMENT, span)


def attached_docs(path: str, text: str) -> tuple[DocBlock, ...] | None:
    resolution = language_index.resolve(path)
    if resolution.kind == language_index.Kind.MIXED:
        return None
    if resolution.language in grammar_spans.SCRIPT_HOSTS:
        return None
    tree = language_layer.doc_tree(path, resolution.language, text)
    return None if tree is None else _DocWalk(text).collect(tree.root_node)
