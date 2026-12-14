from __future__ import annotations

import re
from typing import Final

try:
    from . import language_index
except ImportError:
    import language_index as _flat_language_index

    language_index = _flat_language_index

PHP_LANGUAGE: Final[str] = "PHP"
BYTE_ORDER_MARK: Final[str] = "\ufeff"
WORDPRESS_HEADER_BYTE_LIMIT: Final[int] = 8192
MAX_PLUGIN_NAME_LENGTH: Final[int] = 160
PLUGIN_NAME_KEY: Final[str] = "plugin name"

EARLY_PHP_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"<\?php[ \t\r\n]+(?P<block>/\*.*?\*/)",
    re.ASCII | re.DOTALL | re.IGNORECASE,
)
HEADER_FIELD_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<key>[A-Za-z]+(?: [A-Za-z]+)*):(?:[ \t]+(?P<value>\S.*)|[ \t]*)$",
    re.ASCII,
)
NUMERIC_COMPAT_VERSION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:0|[1-9]\d{0,2})\.(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2}))?",
    re.ASCII,
)
PLUGIN_VERSION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:0|[1-9]\d{0,3})\.(?:0|[1-9]\d{0,3})(?:\.(?:0|[1-9]\d{0,3}))?"
    r"(?:-(?:alpha|beta|rc|dev|pre|preview|nightly|patch|pl|a|b|p)"
    r"(?:[.-]?(?:0|[1-9]\d{0,3}))?)?"
    r"(?:\+(?:0|[1-9]\d{0,7}|[0-9a-f]{6,12}))?",
    re.ASCII | re.IGNORECASE,
)
PLUGIN_NAME_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W_]")
FORBIDDEN_NAME_MARKERS: Final[tuple[str, ...]] = ("/*", "*/", "//")
METADATA_VALIDATORS: Final[dict[str, re.Pattern[str]]] = {
    "requires at least": NUMERIC_COMPAT_VERSION_RE,
    "requires php": NUMERIC_COMPAT_VERSION_RE,
    "version": PLUGIN_VERSION_RE,
}


def _is_php_path(path: str) -> bool:
    return bool(path) and language_index.resolve(path).language == PHP_LANGUAGE


def _is_valid_plugin_name(value: str) -> bool:
    if not value or len(value) > MAX_PLUGIN_NAME_LENGTH:
        return False
    if any(marker in value for marker in FORBIDDEN_NAME_MARKERS):
        return False
    return PLUGIN_NAME_WORD_RE.search(value) is not None


def _unwrapped_header_lines(block: str) -> list[str]:
    raw_lines = block.splitlines()
    if not raw_lines:
        return []
    last_index = len(raw_lines) - 1
    unwrapped: list[str] = []
    for index, raw_line in enumerate(raw_lines):
        line = raw_line
        if index == 0:
            line = line[3:] if line.startswith("/**") and not line.startswith("/***") else line[2:]
        if index == last_index:
            line = line.removesuffix("*/")
        line = line.lstrip(" \t")
        if index > 0 and line.startswith("*") and not line.startswith("**"):
            line = line[1:].lstrip(" \t")
        unwrapped.append(line.rstrip(" \t\r"))
    return unwrapped


def _extract_validated_lines(
    lines: list[str],
    block_start_line: int,
    *,
    skip_first_line: bool,
    skip_last_line: bool,
) -> frozenset[int]:
    plugin_name_count = 0
    plugin_name_is_valid = False
    seen_metadata_keys: set[str] = set()
    duplicate_metadata_keys: set[str] = set()
    key_to_line: dict[str, int] = {}
    last_index = len(lines) - 1

    for offset, line in enumerate(lines):
        field_match = HEADER_FIELD_RE.match(line)
        if field_match is None:
            continue
        key = field_match.group("key").lower()
        value = field_match.group("value") or ""
        if key == PLUGIN_NAME_KEY:
            plugin_name_count += 1
            plugin_name_is_valid = _is_valid_plugin_name(value)
            continue
        validator = METADATA_VALIDATORS.get(key)
        if validator is None:
            continue
        if key in seen_metadata_keys:
            duplicate_metadata_keys.add(key)
            key_to_line.pop(key, None)
            continue
        seen_metadata_keys.add(key)
        shares_code_line = (skip_first_line and offset == 0) or (
            skip_last_line and offset == last_index
        )
        if not shares_code_line and validator.fullmatch(value) is not None:
            key_to_line[key] = block_start_line + offset

    if plugin_name_count != 1 or not plugin_name_is_valid:
        return frozenset()
    return frozenset(
        line_number
        for key, line_number in key_to_line.items()
        if key not in duplicate_metadata_keys
    )


def wordpress_plugin_header_metadata_lines(path: str, text: str) -> frozenset[int]:
    if not _is_php_path(path):
        return frozenset()
    clean_text = text.removeprefix(BYTE_ORDER_MARK)
    head = clean_text[:WORDPRESS_HEADER_BYTE_LIMIT]
    match = EARLY_PHP_HEADER_RE.match(head)
    if match is None:
        return frozenset()
    if len(head[:match.end()].encode("utf-8")) > WORDPRESS_HEADER_BYTE_LIMIT:
        return frozenset()
    block_start = match.start("block")
    block_start_line = clean_text.count("\n", 0, block_start) + 1
    lines = _unwrapped_header_lines(match.group("block"))
    skip_first_line = "\n" not in head[:block_start]
    trailing = head[match.end():].split("\n", 1)[0].strip()
    return _extract_validated_lines(
        lines,
        block_start_line,
        skip_first_line=skip_first_line,
        skip_last_line=bool(trailing),
    )
