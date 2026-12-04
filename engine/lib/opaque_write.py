from __future__ import annotations

import ast
import re
from typing import NamedTuple

try:
    from .inplace_targets import inplace_edit
    from .node_payload import NODE_INTERPRETERS, node_json_read, can_node_write
    from .script_payload import SCRIPT_INTERPRETERS, script_write
    from .shell_parse import (
        _bare, _basename, _command_word_index, _interpreter_code_flags, _is_stdin_program,
        _logical_lines, _payload_command_index, _segments, interpreter_invocation,
    )
except ImportError:
    from inplace_targets import inplace_edit
    from node_payload import NODE_INTERPRETERS, node_json_read, can_node_write
    from script_payload import SCRIPT_INTERPRETERS, script_write
    from shell_parse import (
        _bare, _basename, _command_word_index, _interpreter_code_flags, _is_stdin_program,
        _logical_lines, _payload_command_index, _segments, interpreter_invocation,
    )


INPLACE_VERBS = frozenset({"sed", "perl", "ruby"})
AWK_VERBS = frozenset({"awk", "gawk"})
VALUE_CONSUMING_FLAGS: dict[str, frozenset[str]] = {
    "sed": frozenset({"e", "f"}),
    "perl": frozenset({"I", "e", "E"}),
    "ruby": frozenset({"I", "e", "E"}),
}
UNPROVEN_INTERPRETERS = SCRIPT_INTERPRETERS | NODE_INTERPRETERS
UNREAD_PAYLOAD = "The inline {name} payload is not a literal the gate can read."
WRITING_PAYLOAD = "The inline {name} payload can write or run code the gate cannot follow."
PATH_CLASS_NAMES = frozenset({"Path", "PurePath", "PosixPath", "WindowsPath"})
PATH_WRITE_METHODS = frozenset({
    "write_text", "write_bytes", "touch", "mkdir", "unlink", "rmdir", "rename", "replace",
    "symlink_to", "hardlink_to", "chmod", "open",
})
WRITE_MODE_CHARS = frozenset("wax+")
MODULE_WRITERS: dict[str, dict[str, tuple[int, ...]]] = {
    "os": {
        "remove": (0,), "unlink": (0,), "rename": (0, 1), "replace": (0, 1),
        "rmdir": (0,), "removedirs": (0,), "mkdir": (0,), "makedirs": (0,),
        "symlink": (1,), "link": (1,), "chmod": (0,), "chown": (0,),
        "truncate": (0,), "utime": (0,),
    },
    "shutil": {
        "copy": (1,), "copy2": (1,), "copyfile": (1,), "copytree": (1,),
        "copymode": (1,), "copystat": (1,), "move": (0, 1), "rmtree": (0,), "chown": (0,),
    },
}
MUTATING_VERB_RE = re.compile(
    r"\b(?:tee|cp|mv|ln|rm|truncate|chmod|chown|dd|shred|unlink)\b|\bsed\s+-i", re.IGNORECASE
)


def _is_positional_argument(token: str) -> bool:
    bare = _bare(token)
    return not bare.startswith(("-", "<", ">"))


def _bare_interpreter_name(segment: list[str]) -> str | None:
    index = _payload_command_index(segment)
    if index >= len(segment):
        return None
    name = _basename(segment[index])
    if _interpreter_code_flags(name) is None:
        return None
    trailing = segment[index + 1:]
    has_operand = any(_is_positional_argument(token) for token in trailing)
    if has_operand and not _is_stdin_program(name, trailing):
        return None
    return name


def _cluster_has_inplace(verb: str, letters: str) -> bool:
    value_consuming = VALUE_CONSUMING_FLAGS.get(verb, frozenset())
    for letter in letters:
        if letter == "i":
            return True
        if letter in value_consuming:
            return False
    return False


def _awk_has_inplace(tokens: list[str]) -> bool:
    expecting_value = False
    for token in tokens:
        bare = _bare(token)
        if expecting_value and bare.startswith("inplace"):
            return True
        if expecting_value:
            expecting_value = False
            continue
        if bare == "--inplace" or bare.startswith("--inplace="):
            return True
        if bare in ("-i", "--include"):
            expecting_value = True
            continue
        if bare.startswith("-i") and not bare.startswith("--") and bare[2:].startswith("inplace"):
            return True
    return False


def _has_inplace_flag(segment: list[str]) -> bool:
    index = _command_word_index(segment)
    if index >= len(segment):
        return False
    verb = _basename(segment[index])
    if verb in AWK_VERBS:
        return _awk_has_inplace(segment[index + 1:])
    if verb not in INPLACE_VERBS:
        return False
    for token in segment[index + 1:]:
        bare = _bare(token)
        if bare == "--in-place" or bare.startswith("--in-place="):
            return True
        if bare.startswith("-") and not bare.startswith("--") and _cluster_has_inplace(verb, bare[1:]):
            return True
    return False


def inplace_edit_paths(command: str) -> list[str]:
    edits = (inplace_edit(segment) for line, _, _ in _logical_lines(command) for segment in _segments(line) if _has_inplace_flag(segment))
    return [target for edit in edits if edit is not None for target in edit.written]


def unproven_payload(command: str, directory: str) -> str:
    for segment in _segments(command):
        invocation = interpreter_invocation(segment)
        if invocation is None or invocation.interpreter not in UNPROVEN_INTERPRETERS:
            continue
        reason = _payload_doubt(invocation.interpreter, invocation.payload, (directory,))
        if reason:
            return reason
    return ""


def _payload_doubt(name: str, payload: str | None, directories: tuple[str, ...]) -> str:
    if payload is None:
        return UNREAD_PAYLOAD.format(name=name)
    if name in NODE_INTERPRETERS:
        writes = not node_json_read(name, payload, directories) and can_node_write(payload, directories)
    else:
        writes = script_write(payload)
    return WRITING_PAYLOAD.format(name=name) if writes else ""


class LiteralWrite(NamedTuple):
    path: str
    content: str | None


def python_literal_writes(source: str) -> tuple[LiteralWrite, ...]:
    try:
        tree = ast.parse(source, mode="exec")
    except (MemoryError, RecursionError, SyntaxError, ValueError):
        return ()
    calls = (node for node in ast.walk(tree) if isinstance(node, ast.Call))
    return tuple(write for node in calls for write in _call_writes(node))


def _call_writes(node: ast.Call) -> tuple[LiteralWrite, ...]:
    func = node.func
    if isinstance(func, ast.Name) and func.id == "open":
        path = _string(node.args[0]) if node.args else None
        writes = path is not None and _is_write_mode(node.args[1:2], node.keywords)
        return (LiteralWrite(path, None),) if writes and path is not None else ()
    if not isinstance(func, ast.Attribute):
        return ()
    if func.attr == "write" and isinstance(func.value, ast.Call):
        return _opened_file_write(func.value, node)
    if isinstance(func.value, ast.Name) and func.value.id in MODULE_WRITERS:
        positions = MODULE_WRITERS[func.value.id].get(func.attr, ())
        paths = (_string(node.args[index]) for index in positions if index < len(node.args))
        return tuple(LiteralWrite(path, None) for path in paths if path is not None)
    path = _path_literal(func.value) if func.attr in PATH_WRITE_METHODS else None
    if path is None or (func.attr == "open" and not _is_write_mode(node.args[:1], node.keywords)):
        return ()
    content = _string(node.args[0]) if func.attr == "write_text" and node.args else None
    return (LiteralWrite(path, content),)


def _opened_file_write(opener: ast.Call, write_call: ast.Call) -> tuple[LiteralWrite, ...]:
    content = _string(write_call.args[0]) if len(write_call.args) == 1 else None
    if content is None:
        return ()
    return tuple(LiteralWrite(target.path, content) for target in _call_writes(opener))


def _string(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _path_literal(node: ast.expr) -> str | None:
    if not isinstance(node, ast.Call) or len(node.args) != 1 or node.keywords:
        return None
    func = node.func
    named = isinstance(func, ast.Name) and func.id in PATH_CLASS_NAMES
    dotted = isinstance(func, ast.Attribute) and func.attr in PATH_CLASS_NAMES
    return _string(node.args[0]) if named or dotted else None


def _is_write_mode(args: list[ast.expr], keywords: list[ast.keyword]) -> bool:
    modes = [*args, *(keyword.value for keyword in keywords if keyword.arg == "mode")]
    if not modes:
        return False
    mode = _string(modes[0])
    return mode is None or bool(set(mode) & WRITE_MODE_CHARS)
