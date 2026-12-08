from __future__ import annotations

import re
from collections.abc import Iterator
from typing import NamedTuple

ENGLISH_RULE = "choppy_sentences"
GERMAN_RULE = "de_parataxis"
RULES = frozenset({ENGLISH_RULE, GERMAN_RULE})


class Lexicon(NamedTuple):
    rule: str
    joiners: frozenset[str]
    joining_re: re.Pattern[str] | None
    back_references: frozenset[str]
    articles: frozenset[str]
    fronted: frozenset[str]
    min_lowercase_share: float
    max_ordinal_digits: int


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


ENGLISH = Lexicon(
    ENGLISH_RULE,
    _words(
        "because although though while whereas when whenever where wherever if unless that which who whom whose "
        "whether and but or nor"
    ),
    None,
    _words("it this that these those they he she its their his her such"),
    frozenset(),
    _words(
        "in on at by for from with without after before during since under over through into onto about "
        "against among between within across toward towards then now here there today later soon still "
        "also however instead finally first next meanwhile thus therefore sometimes often usually perhaps "
        "maybe only even again never always"
    ),
    0.5,
    0,
)
GERMAN = Lexicon(
    GERMAN_RULE,
    _words(
        "und oder aber sondern denn doch sowie weil obwohl obgleich obschon sodass dass daß nachdem bevor "
        "ehe wenn falls sofern ob indem sobald solange sooft wobei weshalb weswegen zumal"
    ),
    re.compile(r"\bzu [a-zäöüß]+en\b|\b(?:um|ohne|statt|anstatt)\b.*\bzu\b"),
    _words(
        "er sie es das dies diese dieser dieses diesen der die dessen deren sein seine seinen seiner "
        "ihr ihre ihren ihrer"
    ),
    _words("der die das"),
    _words(
        "in im am an auf aus bei beim mit nach von vom zum zur zu vor über unter durch für gegen ohne um seit "
        "bis ab während wegen trotz neben hinter zwischen innerhalb außerhalb gemäß laut dann danach dabei "
        "dadurch damit daher deshalb deswegen trotzdem dennoch jedoch also so hier dort heute jetzt nun "
        "später zuvor zunächst anschließend schließlich außerdem zudem ebenfalls auch noch bereits schon "
        "immer oft manchmal möglicherweise vielleicht lediglich nur erst ebenso stattdessen"
    ),
    0.0,
    2,
)
SHARED_GERMAN_ABBREVIATIONS = _words("bzw vgl ggf ca")
ABBREVIATIONS = SHARED_GERMAN_ABBREVIATIONS | _words(
    "st dr mr mrs ms prof nr no vol abb fig jr sr evtl inkl bspw sog vs geh bd hrsg bzgl"
)
ENGLISH_ABBREVIATIONS = ABBREVIATIONS | {"al", "approx", "cf", "e.g", "etc", "i.e", "incl", "viz"}
GERMAN_ABBREVIATIONS = SHARED_GERMAN_ABBREVIATIONS | _words("usw abs z.b u.a d.h i.d.r")
DOTTED_ABBREVIATION_RE = re.compile(r"(?:[a-z]\.)+[a-z]")
DOTTED_GERMAN = frozenset(word for word in GERMAN_ABBREVIATIONS if "." in word)
DOTTED_LETTER_WIDTH = 2
MAX_DOTTED_WIDTH = max(map(len, DOTTED_GERMAN))
NUMERIC_ABBREVIATIONS = (
    ENGLISH_ABBREVIATIONS | GERMAN_ABBREVIATIONS | _words("ch chs eq kap pos rev pp")
    | _words("jan feb mar mär apr jun jul aug sep sept oct okt nov dec dez")
    | _words("rz mio mrd ziff anm aufl jg")
)
CAPITALIZED_NUMBER_PREFIXES = _words("Art Tab Sec Para Ed Pt")
AFTER_TERMINATOR = r"(?:(?<=[.!?])|(?<=[.!?][\"'\u201d\u2019\u201c]))"
OPENING_QUOTE = r"[\"'\u201c\u2018\u201e]"
AFTER_CLOSED_PARENTHESIS = r"(?<=\.\))"
SENTENCE_END = rf"(?:{AFTER_TERMINATOR}|{AFTER_CLOSED_PARENTHESIS})"
DIGIT_BREAK = rf"{SENTENCE_END}\s+(?={OPENING_QUOTE}?(?P<digit>\d))"


def sentence_breaks(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    for boundary in pattern.finditer(text):
        if boundary["digit"] is None or not _is_number_prefix(text, boundary.start()):
            yield boundary


def has_dotted_suffix(text: str, boundary: re.Match[str], start: int = 0) -> bool:
    following = text[boundary.end():boundary.end() + DOTTED_LETTER_WIDTH]
    suffix = following[0].lower() if following.endswith(".") else ""
    end = boundary.start()
    while end - start >= DOTTED_LETTER_WIDTH and len(suffix) < MAX_DOTTED_WIDTH:
        if text[end - 1] != ".":
            break
        letter = text[end - DOTTED_LETTER_WIDTH].lower()
        end -= DOTTED_LETTER_WIDTH
        while end > start and text[end - 1] in "([\"'":
            end -= 1
        if end > start and not text[end - 1].isspace():
            break
        suffix = f"{letter}.{suffix}" if suffix else letter
        if suffix in DOTTED_GERMAN:
            return True
        while end > start and text[end - 1].isspace():
            end -= 1
    return False


def _is_number_prefix(text: str, end: int) -> bool:
    end -= text[end - 1] in "\"'\u201d\u2019\u201c"
    if text[end - 1] != ".":
        return False
    stop = end - 1
    if stop and text[stop - 1] in "\"'.":
        return True
    start = stop
    while start and text[start - 1].isalnum():
        start -= 1
    word = text[start:stop]
    is_known_prefix = word.lower() in NUMERIC_ABBREVIATIONS or word in CAPITALIZED_NUMBER_PREFIXES
    return len(word) == 1 or word.isdecimal() or is_known_prefix
