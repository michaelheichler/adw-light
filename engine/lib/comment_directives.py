from __future__ import annotations

import json
import re
from collections.abc import Iterator
from enum import StrEnum
from itertools import chain
from pathlib import Path
from typing import NamedTuple

try:
    from .comment_reason import PURPOSE_NONVERBS
except ImportError:
    from comment_reason import PURPOSE_NONVERBS as _FLAT_PURPOSE_NONVERBS

    PURPOSE_NONVERBS = _FLAT_PURPOSE_NONVERBS

WORDS = json.loads(Path(__file__).with_name("comment_shape_words.json").read_text(encoding="utf-8"))


class SwitchForm(StrEnum):
    MARKUP = "markup"
    RESIDUAL = "residual"
    AT_NAME = "at"
    AT_STATE = "at_state"
    JOINED = "joined"
    CAPS_PAREN = "caps_paren"
    LABEL = "label"
    COMPOUND_VERB = "compound_verb"
    TOOL_STATE = "tool_state"
    BARE = "bare"
    RULE_TOOL = "rule_tool"


class Switch(NamedTuple):
    head: str
    reason: str
    form: SwitchForm


STATE_WORDS = frozenset[str](WORDS["switch_state_words"])
BARE_WORDS = frozenset[str](WORDS["switch_bare_words"])
COMPOUND_VERBS = frozenset[str](WORDS["switch_compound_verbs"])
STATE_ATOMS = STATE_WORDS | BARE_WORDS
NON_TOOL_TAGS = frozenset[str](
    WORDS["work_tags"] + WORDS["banned_tags"] + WORDS["switch_non_tool_tags"]
)
TOKENS = re.compile(r"\S+")
RESIDUALS = tuple(re.compile(pattern) for pattern in WORDS["switch_residual_patterns"].values())
MARKUP = re.compile(r'''<[A-Za-z][\w:-]*+(?:\s++[\w:-]++=(?:"[^"]*+"|'[^']*+'))*+\s*+/>''')
WORK_TAG = re.compile(r"@?([A-Za-z]++)(?=$|[:(])")
COMPOUND = re.compile(r"[A-Za-z][A-Za-z0-9]*+(?:[-_.][A-Za-z0-9]++)++")
HUMP = re.compile(r"[a-z][A-Z]")
RULE_CODE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,4}\d{2,5}(?![A-Za-z0-9])")
STRONG_ARG = re.compile(r'''[\d=\["'`\\$]''')
CODE_CHAR = re.compile(r'''[\d_./:=,()\[\]*$@"'`<>\\%#!+?|{}~^&;-]''')
FRAMES = (("/**", "*/"), ("/*", "*/"), ("<!--", "-->"), ("///", ""), ("//", ""), ("#", ""))
HEADER_COMMENT_RE = re.compile(
    r"^(spdx-license-identifier:|spdx-filecopyrighttext:|copyright\b|coding[:=]|-\*- coding:)",
    re.IGNORECASE,
)


def _is_state(token: str) -> bool:
    atoms = re.split(r"[-_]", token.lower().strip(",:"))
    return all(atom in STATE_ATOMS for atom in atoms)


def _is_work_tag(token: str) -> bool:
    match = WORK_TAG.match(token)
    return match is not None and match[1].upper() in NON_TOOL_TAGS


def _tool_form(first: str, second: str) -> SwitchForm | None:
    if _is_work_tag(first):
        return None
    if re.match(r"[@$][A-Za-z]", first):
        return _at_form(first, second)
    if re.match(r"[A-Za-z][\w-]*+:[^\s:/]", first):
        return SwitchForm.JOINED
    if re.match(r"[A-Z]{3,}\(", first):
        return SwitchForm.CAPS_PAREN
    if first[0].isalpha() and first.endswith(":"):
        return SwitchForm.LABEL if second else None
    return _word_form(first, second)


def _at_form(first: str, second: str) -> SwitchForm | None:
    if not second or re.search(r"[-_.]|[a-z][A-Z]", first):
        return SwitchForm.AT_NAME
    return SwitchForm.AT_STATE if _is_state(second) else None


def _word_form(first: str, second: str) -> SwitchForm | None:
    compound = COMPOUND.fullmatch(first)
    if compound and COMPOUND_VERBS.intersection(re.split(r"[-_.]", first.lower())[1:]):
        return SwitchForm.COMPOUND_VERB
    if (compound or HUMP.search(first) or re.search(r"\d", first)) and _is_state(second):
        return SwitchForm.TOOL_STATE
    if not second and first.lower() in BARE_WORDS:
        return SwitchForm.BARE
    if second and re.fullmatch(r"[a-z]+", first):
        return SwitchForm.RULE_TOOL
    return None


def _is_argument(token: str, form: SwitchForm) -> bool:
    if form == SwitchForm.LABEL:
        return bool(STRONG_ARG.search(token)) or _is_state(token)
    return bool(CODE_CHAR.search(token) or HUMP.search(token)) or _is_state(token)


def _reason_switch(head: str, reason: str, form: SwitchForm) -> Switch | None:
    if form in {SwitchForm.LABEL, SwitchForm.AT_STATE, SwitchForm.RULE_TOOL}:
        return None
    reason = reason.strip()
    if reason.startswith("(") and reason.endswith(")"):
        reason = reason[1:-1].strip()
    return Switch(head, reason, form)


Token = re.Match[str]


def _parse_arguments(first: Token, arguments: Iterator[Token], form: SwitchForm) -> Switch | None:
    body = first.string
    head_end = first.end()
    has_rule_code = False
    plain_available = form == SwitchForm.JOINED
    after_colon = False
    for argument in arguments:
        token = argument[0]
        if re.fullmatch(r"-{2,}|/{2,}", token):
            return _reason_switch(body[:head_end], body[argument.end():], form)
        if after_colon or (token.startswith("(") and head_end > first.end()):
            return _reason_switch(body[:head_end], body[argument.start():], form)
        recognized = _is_argument(token, form)
        takes_plain = not recognized and plain_available and re.fullmatch(r"[A-Za-z]+,?", token)
        if takes_plain:
            plain_available = False
        if not recognized and not takes_plain:
            separated = form == SwitchForm.AT_NAME or body[head_end - 1] == ":"
            reason = body[argument.start():]
            return _reason_switch(body[:head_end], reason, form) if separated else None
        head_end = argument.end()
        has_rule_code |= bool(RULE_CODE.search(token))
        after_colon = token.endswith(":") and not token.endswith("::") and not _is_state(token)
    if form == SwitchForm.RULE_TOOL and not has_rule_code:
        return None
    return Switch(body, "", form)


def tool_switch(body: str) -> Switch | None:
    if "\n" in body or "\r" in body:
        return None
    body = body.strip()
    if MARKUP.fullmatch(body):
        return Switch(body, "", SwitchForm.MARKUP)
    if any(pattern.fullmatch(body) for pattern in RESIDUALS):
        return Switch(body, "", SwitchForm.RESIDUAL)
    tokens = TOKENS.finditer(body)
    first = next(tokens, None)
    if first is None:
        return None
    second = next(tokens, None)
    form = _tool_form(first[0], second[0] if second else "")
    arguments = chain((second,), tokens) if second else tokens
    return _parse_arguments(first, arguments, form) if form is not None else None


def is_pure_switch(comment: str) -> bool:
    text = comment.strip()
    if "\n" in text or "\r" in text:
        return False
    if text.startswith("#!"):
        return True
    for opener, closer in FRAMES:
        if not text.startswith(opener):
            continue
        if closer and not text.endswith(closer):
            return False
        switch = tool_switch(text[len(opener):].removesuffix(closer))
        return switch is not None and not switch.reason
    return False


def is_unconfirmed_switch(body: str) -> bool:
    if "\n" in body or "\r" in body:
        return False
    tokens = body.split(maxsplit=4)
    match tokens:
        case [name, verb] | [name, verb, _] | [name, verb, _, _]:
            eligible = re.fullmatch(r"[a-z]+", name) and name not in PURPOSE_NONVERBS
        case _:
            return False
    if not eligible or _is_work_tag(name) or verb not in COMPOUND_VERBS:
        return False
    if not all(_is_argument(token, SwitchForm.TOOL_STATE) for token in tokens[2:]):
        return False
    return tool_switch(body) is None


unconfirmed_switch = is_unconfirmed_switch

