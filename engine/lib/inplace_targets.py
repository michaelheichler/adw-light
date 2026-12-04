from __future__ import annotations

import os
import re
from typing import NamedTuple

try:
    from .script_payload import perl_substitution
    from .shell_syntax import _bare, _basename, _command_word_index, _without_redirects, interpreter_invocation
    from .temp_scope import scratch_target
except ImportError:
    from script_payload import perl_substitution
    from shell_syntax import _bare, _basename, _command_word_index, _without_redirects, interpreter_invocation
    from temp_scope import scratch_target

PERL_SWITCHES_RE = re.compile(r"-[pnlw]*(?:i[\w.~-]*)?")
VALUE_LETTERS = {"sed": frozenset("ef"), "perl": frozenset("IeE"), "ruby": frozenset("IeE")}
SCRIPT_LETTERS = {"sed": frozenset("e"), "perl": frozenset("eE"), "ruby": frozenset("e")}
SED_LONG_VALUES = {"--expression": "e", "--file": "f"}
SED_ADDRESS = r"(?:\d+|\$|/(?:\\.|[^/\\\n])*/)"
SED_SUBSTITUTE = r"s([^\w\s\\])(?:\\.|(?!\1)[^\\\n])*\1(?:\\.|(?!\1)[^\\\n])*\1[gpiImM\d]*"
SED_TRANSLITERATE = r"y([^\w\s\\])(?:\\.|(?!\2)[^\\\n])*\2(?:\\.|(?!\2)[^\\\n])*\2"
SED_LINE_COMMANDS = r"[dDpP=nNgGhHxz{}]|[qQl]\d*"
SED_COMMAND_RE = re.compile(
    rf"\s*(?:{SED_ADDRESS}(?:\s*,\s*{SED_ADDRESS})?\s*!?\s*)?"
    rf"(?:{SED_SUBSTITUTE}|{SED_TRANSLITERATE}|{SED_LINE_COMMANDS})[ \t]*(?:[;\n]|$)"
)


class InplaceEdit(NamedTuple):
    verb: str
    targets: list[str]
    scripts: list[str]
    script_file: bool
    backup: bool
    written: list[str]


def inplace_edit(segment: list[str]) -> InplaceEdit | None:
    index = _command_word_index(segment)
    verb = _basename(segment[index]) if index < len(segment) else ""
    if verb not in VALUE_LETTERS:
        return None
    tokens = segment[index + 1:]
    words = [_bare(token) for token in tokens]
    edit = _reading(verb, words, separate_suffix=False, tokens=tokens)
    if verb == "sed" and _bsd_backup(words):
        return edit._replace(backup=True)
    return edit


def sed_reads_only(segment: list[str]) -> bool:
    words = _sed_words(segment)[1]
    values, _positions = _values_and_operand_positions("sed", words, separate_suffix=False)
    return not any(letter == "i" for letter, _value in values) and sed_script_known(segment)


def sed_script_known(segment: list[str]) -> bool:
    raw, words = _sed_words(segment)
    edit = _reading("sed", words, separate_suffix=False)
    if edit.script_file:
        return False
    dynamic = {_bare(token) for token in raw if _expands(token)}
    return bool(edit.scripts) and all(script not in dynamic and _safe_sed_script(script) for script in edit.scripts)


def _sed_words(segment: list[str]) -> tuple[list[str], list[str]]:
    raw = _without_redirects(segment[_command_word_index(segment) + 1:])
    return raw, [_bare(token) for token in raw]


def _expands(token: str) -> bool:
    single_quoted = len(token) >= 2 and token.startswith("'") and token.endswith("'")
    return not single_quoted and ("$" in token or "`" in token)


def _bsd_backup(words: list[str]) -> bool:
    bsd = _reading("sed", words, separate_suffix=True)
    return bsd.backup and bool(bsd.targets)


def _reading(
    verb: str, words: list[str], separate_suffix: bool, tokens: list[str] | None = None,
) -> InplaceEdit:
    values, positions = _values_and_operand_positions(verb, words, separate_suffix)
    scripts = [value for letter, value in values if letter in SCRIPT_LETTERS[verb]]
    positions = [position for position in positions if words[position]]
    target_positions = positions if scripts else positions[1:]
    if not scripts and positions:
        scripts = [words[positions[0]]]
    script_file = any(letter == "f" for letter, _ in values)
    backup = any(letter == "i" and value for letter, value in values)
    spelled = words if tokens is None else tokens
    targets = [words[position] for position in target_positions]
    written = [spelled[position] for position in target_positions]
    return InplaceEdit(verb, targets, scripts, script_file, backup, written)


def scratch_inplace_edit(segment: list[str], command: str, cwd: str | os.PathLike[str] | None) -> bool:
    edit = inplace_edit(segment)
    if edit is None or not edit.targets or edit.script_file or edit.backup:
        return False
    if not all(scratch_target(target, command, cwd) for target in edit.targets):
        return False
    if edit.verb == "sed":
        return all(_safe_sed_script(script) for script in edit.scripts)
    if edit.verb != "perl" or len(edit.scripts) != 1 or not _plain_perl_options(segment):
        return False
    invocation = interpreter_invocation(segment)
    return invocation is not None and invocation.payload == edit.scripts[0] and perl_substitution(edit.scripts[0])


def _plain_perl_options(segment: list[str]) -> bool:
    words = [_bare(token) for token in segment[_command_word_index(segment) + 1:]]
    options = [word for position, word in enumerate(words) if word.startswith("-") and (position == 0 or words[position - 1] != "-e")]
    return all(word == "-e" or PERL_SWITCHES_RE.fullmatch(word) for word in options)


def _values_and_operand_positions(
    verb: str, words: list[str], separate_suffix: bool,
) -> tuple[list[tuple[str, str]], list[int]]:
    values: list[tuple[str, str]] = []
    operand_positions: list[int] = []
    position = 0
    while position < len(words):
        word = words[position]
        position += 1
        if word == "--":
            return values, operand_positions + list(range(position, len(words)))
        if not word.startswith("-") or word == "-":
            operand_positions.append(position - 1)
            continue
        letter, value = _option(verb, word, separate_suffix)
        if letter and value is None:
            value = words[position] if position < len(words) else ""
            position += 1
        if letter:
            values.append((letter, value or ""))
    return values, operand_positions


def _option(verb: str, word: str, separate_suffix: bool) -> tuple[str, str | None]:
    if word.startswith("--"):
        name, separator, value = word.partition("=")
        if verb == "sed" and name == "--in-place":
            return "i", value
        letter = SED_LONG_VALUES.get(name, "") if verb == "sed" else ""
        return letter, value if separator else None
    letters = word[1:]
    for position, letter in enumerate(letters):
        if letter == "i":
            suffix = letters[position + 1:]
            return "i", (None if separate_suffix and not suffix else suffix)
        if letter in VALUE_LETTERS[verb]:
            return letter, letters[position + 1:] or None
    return "", None


def _safe_sed_script(script: str) -> bool:
    position = 0
    while position < len(script):
        match = SED_COMMAND_RE.match(script, position)
        if match is None or match.end() == position:
            return False
        position = match.end()
    return bool(script.strip())
