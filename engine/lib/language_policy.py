from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType
from typing import NewType

LanguageName = NewType("LanguageName", str)
LinguistType = NewType("LinguistType", str)


class Kind(StrEnum):
    PROSE = "prose"
    CODE = "code"
    MIXED = "mixed"
    OBSERVE = "observe"
    UNKNOWN = "unknown"


TYPE_KINDS = MappingProxyType({
    LinguistType("prose"): Kind.PROSE,
    LinguistType("programming"): Kind.CODE,
    LinguistType("markup"): Kind.CODE,
    LinguistType("data"): Kind.CODE,
})


LANGUAGE_KINDS = MappingProxyType({
    LanguageName("HTML"): Kind.MIXED,
    LanguageName("Vue"): Kind.MIXED,
    LanguageName("Svelte"): Kind.MIXED,
    LanguageName("XML"): Kind.MIXED,
    LanguageName("SVG"): Kind.MIXED,
    LanguageName("TeX"): Kind.MIXED,
    LanguageName("MDX"): Kind.MIXED,
    LanguageName("Typst"): Kind.MIXED,
    LanguageName("Jupyter Notebook"): Kind.OBSERVE,
})

RESIDUE_SUFFIX_KINDS = MappingProxyType({
    ".mdc": Kind.PROSE,
    ".text": Kind.PROSE,
    ".log": Kind.OBSERVE,
    ".out": Kind.OBSERVE,
    ".conf": Kind.CODE,
    ".lock": Kind.CODE,
    ".map": Kind.CODE,
})


def language_kind(language: LanguageName, linguist_type: LinguistType) -> Kind:
    return LANGUAGE_KINDS.get(language) or TYPE_KINDS.get(linguist_type, Kind.UNKNOWN)


def residue_suffix_kind(suffix: str) -> Kind | None:
    return RESIDUE_SUFFIX_KINDS.get(suffix)
