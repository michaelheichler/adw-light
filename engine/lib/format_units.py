from __future__ import annotations

import ast
from collections.abc import Iterator
from typing import Any, NamedTuple

try:
    from . import language_layer
    from .comment_rules import python_comment_tokens
    from .test_rules import module_scopes, module_tree
except ImportError:
    import language_layer
    from comment_rules import python_comment_tokens
    from test_rules import module_scopes, module_tree

LINES = "lines"
PYTHON_AST = "python_ast"
LEAVES = "leaves"
COMMENT_TYPE = "comment"


class UnitKey(NamedTuple):
    kind: str
    code: tuple[str, ...]
    comments: tuple[str, ...] = ()


def _collapsed(text: str) -> str:
    return " ".join(text.split())


def line_key(text: str, first: int, last: int) -> UnitKey:
    return UnitKey(LINES, tuple(_collapsed(line) for line in text.split("\n")[first - 1:last]))


def _python_key(text: str, first: int, last: int) -> UnitKey | None:
    tree = module_tree(text)
    scope = module_scopes(tree).get((first, last)) if tree else None
    if scope is None:
        return None
    comments = tuple(
        _collapsed(comment) for line, comment in sorted(python_comment_tokens(text).items()) if first <= line <= last
    )
    return UnitKey(PYTHON_AST, (ast.dump(scope, include_attributes=False),), comments)


def _leaf_text(node: Any) -> str:
    text = node.text.decode("utf-8", "replace")
    return _collapsed(text) if COMMENT_TYPE in node.type else text


def _leaves(root: Any, low_row: int, high_row: int) -> Iterator[str]:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.end_point[0] < low_row or node.start_point[0] > high_row:
            continue
        if node.child_count:
            pending.extend(reversed(node.children))
        elif node.start_point[0] >= low_row and node.end_byte > node.start_byte:
            yield _leaf_text(node)


def _grammar_key(path: str, language: str, text: str, first: int, last: int) -> UnitKey | None:
    layer = language_layer.layer_for(path, language, text)
    if not layer.precise or layer.errors:
        return None
    try:
        tree = language_layer.syntax_tree(language, text)
    except LookupError:
        return None
    return UnitKey(LEAVES, tuple(_leaves(tree.root_node, first - 1, last - 1)))


def unit_key(path: str, text: str, first: int, last: int) -> UnitKey:
    language = language_layer.language_of(path)
    if language == language_layer.PYTHON_NAME:
        key = _python_key(text, first, last)
    else:
        key = _grammar_key(path, language, text, first, last) if language else None
    return key or line_key(text, first, last)
