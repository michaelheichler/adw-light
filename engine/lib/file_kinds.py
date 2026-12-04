from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from pathlib import PurePath

try:
    from . import language_index, scan_input
    from .language_policy import LANGUAGE_KINDS, Kind
    from .markup import (
        _sniff_prose,
        is_config,
        is_json_lines,
        tag_region_language,
    )
except ImportError:
    import language_index
    import scan_input
    from language_policy import LANGUAGE_KINDS, Kind
    from markup import (
        _sniff_prose,
        is_config,
        is_json_lines,
        tag_region_language,
    )


_is_config = is_config
PROSE_SCAN_KINDS = frozenset({Kind.PROSE, Kind.MIXED})
CONTENT_GUESS_KINDS = frozenset({Kind.OBSERVE, Kind.UNKNOWN})
OVERRIDES_KEY = "language_overrides"
type Overrides = Mapping[str, str] | None


class ProseBasis(StrEnum):
    SUFFIX = "suffix"
    CONTENT = "content"


def language_overrides(cfg: Mapping[str, object]) -> dict[str, str]:
    listed = cfg.get(OVERRIDES_KEY)
    if type(listed) is not dict:
        return {}
    return {pattern: choice for pattern, choice in listed.items() if type(choice) is str}


def file_resolution(
    path: str, text: str | None = None, overrides: Overrides = None
) -> language_index.Resolution:
    first_line = (text or "").partition("\n")[0]
    return language_index.resolve(path, first_line, overrides)


def owner_resolution(path: str, overrides: Overrides) -> language_index.Resolution | None:
    if not overrides:
        return None
    index = language_index.load_index(language_index.INDEX_PATH)
    return language_index.override_resolution(path, overrides, index)


def has_tag_regions(path: str, text: str) -> bool:
    return tag_region_language(path, text) is not None


def kind_is_uncertain(path: str, text: str, overrides: Overrides = None) -> bool:
    return not file_resolution(path, text, overrides).certain


def is_observe_language(path: str, text: str, overrides: Overrides = None) -> bool:
    return LANGUAGE_KINDS.get(file_resolution(path, text, overrides).language) is Kind.OBSERVE


def _prose_basis(
    path: str, text: str | None = None, overrides: Overrides = None
) -> ProseBasis | None:
    if text and text.startswith("#!") and owner_resolution(path, overrides) is None:
        return None
    kind = file_resolution(path, text, overrides).kind
    if kind in PROSE_SCAN_KINDS:
        return ProseBasis.SUFFIX
    if text is None or kind not in CONTENT_GUESS_KINDS or _is_config(path):
        return None
    return ProseBasis.CONTENT if _sniff_prose(text) else None


def _is_prose(path: str, text: str | None = None, overrides: Overrides = None) -> bool:
    return _prose_basis(path, text, overrides) is not None


def _code_file(path: str, text: str, overrides: Overrides = None) -> bool:
    suffix = PurePath(path.lower()).suffix
    if scan_input.is_binary_content(path, text):
        return False
    if suffix == ".jsonl" and is_json_lines(text):
        return False
    prose_only = _is_prose(path, text, overrides) and not has_tag_regions(path, text)
    return not prose_only and not _is_config(path)
