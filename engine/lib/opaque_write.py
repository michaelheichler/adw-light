from __future__ import annotations

import ast
import re
from collections import deque
from collections.abc import Callable
from pathlib import PurePath
from typing import NamedTuple

try:
    from .catalog_actions import notice_template
    from .inplace_targets import inplace_edit
    from .node_payload import NODE_INTERPRETERS, node_json_read, can_node_write
    from .script_payload import SCRIPT_INTERPRETERS, script_write
    from .shell_parse import (
        HeredocEvent, _bare, _basename, _command_word_index, _interpreter_code_flags,
        _is_stdin_program, _logical_lines, _payload_command_index, _segments, heredoc_events,
        interpreter_invocation,
    )
except ImportError:
    from catalog_actions import notice_template
    from inplace_targets import inplace_edit
    from node_payload import NODE_INTERPRETERS, node_json_read, can_node_write
    from script_payload import SCRIPT_INTERPRETERS, script_write
    from shell_parse import (
        HeredocEvent, _bare, _basename, _command_word_index, _interpreter_code_flags,
        _is_stdin_program, _logical_lines, _payload_command_index, _segments, heredoc_events,
        interpreter_invocation,
    )


INPLACE_VERBS = frozenset({"sed", "perl", "ruby"})
AWK_VERBS = frozenset({"awk", "gawk"})
VALUE_CONSUMING_FLAGS: dict[str, frozenset[str]] = {
    "sed": frozenset({"e", "f"}),
    "perl": frozenset({"I", "e", "E"}),
    "ruby": frozenset({"I", "e", "E"}),
}
UNPROVEN_INTERPRETERS = SCRIPT_INTERPRETERS | NODE_INTERPRETERS
UNREAD_PAYLOAD = notice_template("opaque_unread")
WRITING_PAYLOAD = notice_template("opaque_writing")
PATH_CLASS_NAMES = frozenset({"Path", "PurePath", "PosixPath", "WindowsPath"})
PATH_WRITE_METHODS = frozenset({
    "write_text", "write_bytes", "touch", "mkdir", "unlink", "rmdir", "rename", "replace",
    "symlink_to", "hardlink_to", "chmod", "open",
})
WRITE_MODE_CHARS = frozenset("wax+")
PATHLIB_ONLY_WRITES = frozenset({
    "write_text", "write_bytes", "touch", "unlink", "rmdir", "symlink_to", "hardlink_to",
})
DIRECTORY_CREATORS = frozenset({"mkdir", "makedirs"})
PATH_MOVE_METHODS = frozenset({"rename", "replace"})
PATH_JOIN_METHOD = "joinpath"
FILE_WRITE_METHOD = "write"
PATH_RETURNING_METHODS = frozenset({PATH_JOIN_METHOD, "resolve", "absolute"})
TEXT_KIND = "text"
PATH_KIND = "path"
CURRENT_DIRECTORY = "."
CURRENT_DIRECTORY_CALLS = {"cwd": PATH_KIND, "getcwd": TEXT_KIND}
OS_PATH_MODULE = "os.path"
PYTHON_PREFIX = "python"
ASSIGNING_NODES = (ast.Assign, ast.AnnAssign, ast.NamedExpr)
BINDING_NODES = (
    *ASSIGNING_NODES, ast.AugAssign, ast.For, ast.AsyncFor, ast.With, ast.AsyncWith, ast.arg,
)
OS_FLAG_PREFIX = "O_"
OS_WRITE_FLAGS = frozenset({
    "O_WRONLY", "O_RDWR", "O_APPEND", "O_CREAT", "O_TRUNC", "O_EXCL", "O_TMPFILE",
})


class _Parameter(NamedTuple):
    position: int
    keyword: str


class _ModuleCall(NamedTuple):
    module: str
    function: str


class _Opener(NamedTuple):
    path: _Parameter
    mode: _Parameter
    is_writing: Callable[[ast.expr | None], bool]


def _is_write_mode(mode: ast.expr | None) -> bool:
    if mode is None:
        return False
    text = _string(mode)
    return text is None or bool(set(text) & WRITE_MODE_CHARS)


def _is_write_flags(flags: ast.expr | None) -> bool:
    return flags is not None and any(map(_is_writing_flag, _flag_leaves(flags)))


def _flag_leaves(flags: ast.expr) -> list[ast.expr]:
    if isinstance(flags, ast.BinOp) and isinstance(flags.op, ast.BitOr):
        return [*_flag_leaves(flags.left), *_flag_leaves(flags.right)]
    return [flags]


def _is_writing_flag(leaf: ast.expr) -> bool:
    if isinstance(leaf, ast.Constant):
        return leaf.value != 0
    name = _called_name(leaf)
    return not name.startswith(OS_FLAG_PREFIX) or name in OS_WRITE_FLAGS


PATH_ARGUMENT = _Parameter(0, "path")
NAME_ARGUMENT = _Parameter(0, "name")
SOURCE_ARGUMENT = _Parameter(0, "src")
DESTINATION_ARGUMENT = _Parameter(1, "dst")
MOVED_ARGUMENTS = (SOURCE_ARGUMENT, DESTINATION_ARGUMENT)
PATH_OPEN_MODE_ARGUMENT = _Parameter(0, "mode")
WRITE_DATA_ARGUMENT = _Parameter(0, "data")
MOVE_TARGET_ARGUMENT = _Parameter(0, "target")
FILE_OPENER = _Opener(_Parameter(0, "file"), _Parameter(1, "mode"), _is_write_mode)
FLAG_OPENER = _Opener(PATH_ARGUMENT, _Parameter(1, "flags"), _is_write_flags)
FILE_OPENERS = {
    "open": FILE_OPENER, "io.open": FILE_OPENER, "builtins.open": FILE_OPENER,
    "os.open": FLAG_OPENER,
}
MODULE_WRITERS: dict[str, dict[str, tuple[_Parameter, ...]]] = {
    "os": {
        "remove": (PATH_ARGUMENT,), "unlink": (PATH_ARGUMENT,), "rename": MOVED_ARGUMENTS,
        "replace": MOVED_ARGUMENTS, "rmdir": (PATH_ARGUMENT,), "removedirs": (NAME_ARGUMENT,),
        "mkdir": (PATH_ARGUMENT,), "makedirs": (NAME_ARGUMENT,), "symlink": (DESTINATION_ARGUMENT,),
        "link": (DESTINATION_ARGUMENT,), "chmod": (PATH_ARGUMENT,), "chown": (PATH_ARGUMENT,),
        "truncate": (PATH_ARGUMENT,), "utime": (PATH_ARGUMENT,),
    },
    "shutil": {
        "copy": (DESTINATION_ARGUMENT,), "copy2": (DESTINATION_ARGUMENT,),
        "copyfile": (DESTINATION_ARGUMENT,), "copytree": (DESTINATION_ARGUMENT,),
        "copymode": (DESTINATION_ARGUMENT,), "copystat": (DESTINATION_ARGUMENT,),
        "move": MOVED_ARGUMENTS, "rmtree": (PATH_ARGUMENT,), "chown": (PATH_ARGUMENT,),
    },
}
STAR_WRITERS: dict[str, frozenset[str]] = {
    "os": frozenset({*MODULE_WRITERS["os"], "open"}), "shutil": frozenset(MODULE_WRITERS["shutil"]),
    "io": frozenset({"open"}), "builtins": frozenset({"open"}),
}
STAR_IMPORT = "*"
GETATTR_NAME = "getattr"
GETATTR_ARGUMENT_COUNT = 2
PATH_LIKE_ARGUMENT_COUNT = 2
WRITE_MODE_RE = re.compile(r"[rwaxbt+]{1,3}")
MODE_KEYWORDS = frozenset({"mode", "flags"})
PATH_TEXT_KINDS = frozenset({TEXT_KIND, PATH_KIND})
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
    creates_directory: bool = False


class PythonWrites(NamedTuple):
    writes: tuple[LiteralWrite, ...]
    unresolved: bool


class PythonSource(NamedTuple):
    text: str
    dynamic: bool


class _Value(NamedTuple):
    kind: str | None
    text: str | None


class _Target(NamedTuple):
    path: str | None
    content: str | None
    creates_directory: bool = False


UNKNOWN_VALUE = _Value(None, None)
UNRESOLVED_TARGET = _Target(None, None)
NO_PYTHON_WRITES = PythonWrites((), unresolved=False)
UNREAD_PYTHON_WRITES = PythonWrites((), unresolved=True)


def python_literal_writes(source: str) -> tuple[LiteralWrite, ...]:
    return python_writes(source).writes


def python_writes(source: str) -> PythonWrites:
    try:
        tree = ast.parse(source, mode="exec")
    except (MemoryError, RecursionError, SyntaxError, ValueError):
        return NO_PYTHON_WRITES
    try:
        targets = _PythonPaths(tree).targets(tree)
    except RecursionError:
        return UNREAD_PYTHON_WRITES
    placed = tuple(
        LiteralWrite(target.path, target.content, target.creates_directory)
        for target in targets if target.path is not None
    )
    return PythonWrites(placed, unresolved=len(placed) < len(targets))


def python_sources(command: str, segments: list[list[str]]) -> list[PythonSource | None]:
    heredocs: dict[tuple[str, ...], deque[HeredocEvent]] = {}
    for event in heredoc_events(command):
        heredocs.setdefault(tuple(event.consumer_segment), deque()).append(event)
    return [_python_source(segment, heredocs.get(tuple(segment), deque())) for segment in segments]


def _python_source(segment: list[str], heredocs: deque[HeredocEvent]) -> PythonSource | None:
    invocation = interpreter_invocation(segment)
    if invocation is not None:
        code = invocation.payload if invocation.interpreter.startswith(PYTHON_PREFIX) else None
        return None if code is None else PythonSource(code, dynamic=False)
    index = _payload_command_index(segment)
    name = _basename(segment[index]) if index < len(segment) else ""
    reads_stdin = name.startswith(PYTHON_PREFIX) and _is_stdin_program(name, segment[index + 1:])
    if not (reads_stdin and heredocs):
        return None
    event = heredocs.popleft()
    return PythonSource(event.body, dynamic=event.dynamic)


class _PythonPaths:
    def __init__(self, tree: ast.Module) -> None:
        self.bindings: dict[str, _Value] = {}
        nodes = [node for node in ast.walk(tree) if isinstance(node, BINDING_NODES)]
        for node in sorted(nodes, key=lambda node: (node.lineno, node.col_offset)):
            for name, value in self.bound(node):
                self.bind(name, value)
        self.writers = _WriterNames(tree)

    def targets(self, tree: ast.Module) -> list[_Target]:
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        written_openers = {opener for node in calls if (opener := _write_opener(node)) is not None}
        sources = [node for node in calls if node not in written_openers]
        called = {id(node.func) for node in calls}
        escaped = [node for node in ast.walk(tree) if self.writers.is_escaped(node, called)]
        found = [target for node in sources for target in self.call_targets(node)]
        return found + [UNRESOLVED_TARGET] * len(escaped)

    def bound(self, node: ast.AST) -> list[tuple[str, _Value]]:
        if isinstance(node, ast.arg):
            return [(node.arg, UNKNOWN_VALUE)]
        value = UNKNOWN_VALUE
        if isinstance(node, ASSIGNING_NODES) and node.value is not None:
            value = self.value(node.value)
        return [
            (name, value if isinstance(target, ast.Name) else UNKNOWN_VALUE)
            for target in _bound_targets(node) for name in _stored_names(target)
        ]

    def bind(self, name: str, value: _Value) -> None:
        known = self.bindings.setdefault(name, value)
        if known != value:
            self.bindings[name] = _Value(known.kind if known.kind == value.kind else None, None)

    def value(self, node: ast.expr) -> _Value:
        if isinstance(node, ast.Constant):
            return _Value(TEXT_KIND, node.value) if isinstance(node.value, str) else UNKNOWN_VALUE
        if isinstance(node, ast.JoinedStr):
            return _Value(TEXT_KIND, None)
        if isinstance(node, ast.Name):
            return self.bindings.get(node.id, UNKNOWN_VALUE)
        if isinstance(node, ast.BinOp):
            return self.combined(node)
        return self.called(node) if isinstance(node, ast.Call) else UNKNOWN_VALUE

    def combined(self, node: ast.BinOp) -> _Value:
        left, right = self.value(node.left), self.value(node.right)
        if isinstance(node.op, ast.Div) and left.kind == PATH_KIND:
            return _Value(PATH_KIND, _joined(left.text, right.text if right.kind else None))
        if isinstance(node.op, ast.Add) and left.kind == right.kind == TEXT_KIND:
            known = left.text is not None and right.text is not None
            return _Value(TEXT_KIND, f"{left.text}{right.text}" if known else None)
        return UNKNOWN_VALUE

    def called(self, node: ast.Call) -> _Value:
        func = node.func
        name = _called_name(func)
        if name in PATH_CLASS_NAMES:
            return _Value(PATH_KIND, self.joined_arguments(node))
        if name in CURRENT_DIRECTORY_CALLS and not node.args:
            return _Value(CURRENT_DIRECTORY_CALLS[name], CURRENT_DIRECTORY)
        if name == "str" and isinstance(func, ast.Name) and len(node.args) == 1:
            return _Value(TEXT_KIND, self.value(node.args[0]).text)
        joins_os_path = isinstance(func, ast.Attribute) and _dotted(func.value) == OS_PATH_MODULE
        if name == "join" and joins_os_path:
            return _Value(TEXT_KIND, self.joined_arguments(node))
        return self.path_method(func, node) if isinstance(func, ast.Attribute) else UNKNOWN_VALUE

    def path_method(self, func: ast.Attribute, node: ast.Call) -> _Value:
        receiver = self.value(func.value)
        if receiver.kind != PATH_KIND or func.attr not in PATH_RETURNING_METHODS:
            return UNKNOWN_VALUE
        if func.attr == PATH_JOIN_METHOD:
            return _Value(PATH_KIND, _joined(receiver.text, self.joined_arguments(node)))
        return receiver

    def joined_arguments(self, node: ast.Call) -> str | None:
        values = [self.value(arg) for arg in node.args]
        texts = [value.text for value in values if value.kind and value.text is not None]
        if node.keywords or len(texts) != len(values):
            return None
        return str(PurePath(*texts)) if texts else CURRENT_DIRECTORY

    def call_targets(self, node: ast.Call) -> tuple[_Target, ...]:
        func = node.func
        names = self.writers.call_names(func)
        file_opener = next((FILE_OPENERS[name] for name in names if name in FILE_OPENERS), None)
        if file_opener is not None:
            return self.opened(node, file_opener)
        opener = _write_opener(node)
        if opener is not None:
            return self.opened_file_write(opener, node)
        module_calls = (_module_call(name) for name in names)
        module_call = next((call for call in module_calls if call is not None), None)
        if module_call is not None:
            return self.module_targets(module_call, node)
        if self.writers.is_unresolved(func):
            return (UNRESOLVED_TARGET,) if self.is_write_like(node) else ()
        return self.method_targets(func, node) if isinstance(func, ast.Attribute) else ()

    def is_write_like(self, node: ast.Call) -> bool:
        keywords = [keyword for keyword in node.keywords if keyword.arg is not None]
        mode_keywords = (keyword.value for keyword in keywords if keyword.arg in MODE_KEYWORDS)
        modes = [*node.args[1:], *mode_keywords]
        has_write_mode = any(_is_write_mode_text(_string(mode)) for mode in modes)
        values = [*node.args, *(keyword.value for keyword in keywords)]
        path_count = sum(self.value(value).kind in PATH_TEXT_KINDS for value in values)
        return has_write_mode or path_count >= PATH_LIKE_ARGUMENT_COUNT

    def module_targets(self, call: _ModuleCall, node: ast.Call) -> tuple[_Target, ...]:
        parameters = MODULE_WRITERS[call.module].get(call.function, ())
        arguments = (_argument(node, parameter) for parameter in parameters)
        operands = [operand for operand in arguments if operand is not None]
        creates = call.function in DIRECTORY_CREATORS
        return tuple(_Target(self.value(operand).text, None, creates) for operand in operands)

    def opened(self, node: ast.Call, opener: _Opener) -> tuple[_Target, ...]:
        path = _argument(node, opener.path)
        if path is None or not opener.is_writing(_argument(node, opener.mode)):
            return ()
        return (_Target(self.value(path).text, None),)

    def opened_file_write(self, opener: ast.Call, write_call: ast.Call) -> tuple[_Target, ...]:
        content = _string(write_call.args[0]) if len(write_call.args) == 1 else None
        return tuple(target._replace(content=content) for target in self.call_targets(opener))

    def method_targets(self, func: ast.Attribute, node: ast.Call) -> tuple[_Target, ...]:
        receiver = self.value(func.value)
        if receiver.kind is None:
            return (_Target(None, None),) if func.attr in PATHLIB_ONLY_WRITES else ()
        if receiver.kind != PATH_KIND or func.attr not in PATH_WRITE_METHODS:
            return ()
        if func.attr == "open" and not _is_write_mode(_argument(node, PATH_OPEN_MODE_ARGUMENT)):
            return ()
        content = _written_text(func.attr, node)
        written = _Target(receiver.text, content, func.attr in DIRECTORY_CREATORS)
        return (written, *self.moved_targets(func.attr, node))

    def moved_targets(self, method: str, node: ast.Call) -> tuple[_Target, ...]:
        target = _argument(node, MOVE_TARGET_ARGUMENT) if method in PATH_MOVE_METHODS else None
        return () if target is None else (_Target(self.value(target).text, None),)


def _bound_targets(node: ast.AST) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return [item.optional_vars for item in node.items if item.optional_vars is not None]
    if isinstance(node, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign, ast.For, ast.AsyncFor)):
        return [node.target]
    return []


def _stored_names(target: ast.expr) -> list[str]:
    names = [node for node in ast.walk(target) if isinstance(node, ast.Name)]
    return [node.id for node in names if isinstance(node.ctx, ast.Store)]


def _joined(base: str | None, extra: str | None) -> str | None:
    return None if base is None or extra is None else str(PurePath(base, extra))


def _called_name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else ""


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f"{node.value.id}.{node.attr}"
    return ""


def _string(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _write_opener(node: ast.Call) -> ast.Call | None:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr != FILE_WRITE_METHOD:
        return None
    return func.value if isinstance(func.value, ast.Call) else None


def _argument(node: ast.Call, parameter: _Parameter) -> ast.expr | None:
    leading = node.args[:parameter.position + 1]
    starred = [argument for argument in leading if isinstance(argument, ast.Starred)]
    named = [keyword.value for keyword in node.keywords if keyword.arg == parameter.keyword]
    spreads = [keyword.value for keyword in node.keywords if keyword.arg is None]
    spread = [value for item in spreads for value in _spread_values(item, parameter.keyword)]
    candidates = [*named, *(starred[:1] or leading[parameter.position:]), *spread]
    return candidates[0] if candidates else None


def _spread_values(spread: ast.expr, keyword: str) -> list[ast.expr]:
    if not isinstance(spread, ast.Dict):
        return [spread]
    keys = [None if key is None else _string(key) for key in spread.keys]
    if None in keys:
        return [spread]
    supplied = [value for key, value in zip(keys, spread.values, strict=True) if key == keyword]
    return supplied[-1:]


def _written_text(method: str, node: ast.Call) -> str | None:
    data = _argument(node, WRITE_DATA_ARGUMENT) if method == "write_text" else None
    return None if data is None else _string(data)


class _WriterNames:
    def __init__(self, tree: ast.Module) -> None:
        self.names: dict[str, str | None] = {}
        self.alias_values: set[int] = set()
        kinds = (*BINDING_NODES, ast.Import, ast.ImportFrom)
        nodes = [node for node in ast.walk(tree) if isinstance(node, kinds)]
        for node in sorted(nodes, key=lambda node: (node.lineno, node.col_offset)):
            for name, target in self.bound(node):
                self.bind(name, target)

    def bound(self, node: ast.AST) -> list[tuple[str, str | None]]:
        if isinstance(node, ast.Import):
            return [_imported_module(alias) for alias in node.names]
        if isinstance(node, ast.ImportFrom):
            return _imported_names(node)
        if isinstance(node, ast.arg):
            return [(node.arg, None)]
        targets = _bound_targets(node)
        value = node.value if isinstance(node, ASSIGNING_NODES) else None
        if value is not None and len(targets) == 1 and isinstance(targets[0], ast.Name):
            self.alias_values.add(id(value))
            return [(targets[0].id, self.reference(value))]
        return [(name, None) for target in targets for name in _stored_names(target)]

    def bind(self, name: str, target: str | None) -> None:
        known = self.names.setdefault(name, target)
        if known != target:
            self.names[name] = None

    def reference(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return self.names.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            base = self.reference(node.value)
            return None if base is None else f"{base}.{node.attr}"
        if not (isinstance(node, ast.Call) and _is_getattr(node)):
            return None
        base, attribute = self.reference(node.args[0]), _string(node.args[1])
        return None if base is None or attribute is None else f"{base}.{attribute}"

    def call_names(self, func: ast.expr) -> list[str]:
        literal = func.id if isinstance(func, ast.Name) else _dotted(func)
        return [name for name in dict.fromkeys((self.reference(func), literal)) if name]

    def is_unresolved(self, func: ast.expr) -> bool:
        return isinstance(func, ast.Name) and func.id in self.names and self.names[func.id] is None

    def is_escaped(self, node: ast.AST, called: set[int]) -> bool:
        if not isinstance(node, ast.expr) or id(node) in called or id(node) in self.alias_values:
            return False
        is_loaded = isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load)
        return (is_loaded or _is_getattr(node)) and _is_writer(self.reference(node))


def _imported_module(alias: ast.alias) -> tuple[str, str | None]:
    if alias.asname is not None:
        return alias.asname, alias.name
    head = alias.name.partition(".")[0]
    return head, head


def _imported_names(node: ast.ImportFrom) -> list[tuple[str, str | None]]:
    module = "." * node.level + (node.module or "")
    if any(alias.name == STAR_IMPORT for alias in node.names):
        return [(name, f"{module}.{name}") for name in sorted(STAR_WRITERS.get(module, ()))]
    return [(alias.asname or alias.name, f"{module}.{alias.name}") for alias in node.names]


def _is_getattr(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        return False
    arguments_fit = len(node.args) == GETATTR_ARGUMENT_COUNT and not node.keywords
    return node.func.id == GETATTR_NAME and arguments_fit and _string(node.args[1]) is not None


def _module_call(name: str) -> _ModuleCall | None:
    module, _, function = name.rpartition(".")
    return _ModuleCall(module, function) if module in MODULE_WRITERS else None


def _is_writer(name: str | None) -> bool:
    if name is None or name in FILE_OPENERS:
        return name is not None
    call = _module_call(name)
    return call is not None and call.function in MODULE_WRITERS[call.module]


def _is_write_mode_text(text: str | None) -> bool:
    if text is None or WRITE_MODE_RE.fullmatch(text) is None:
        return False
    return bool(set(text) & WRITE_MODE_CHARS)
