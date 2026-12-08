from __future__ import annotations

import re
from bisect import bisect_right
from itertools import accumulate

try:
    from . import parataxis_lexicon as boundaries
    from .german_syllables import count_syllables
except ImportError:
    import parataxis_lexicon
    from german_syllables import count_syllables

    boundaries = parataxis_lexicon

WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+")
SENTENCE_BREAK_RE = re.compile(rf"(?<=[.!?])\s+(?=[A-ZÄÖÜ])|{boundaries.DIGIT_BREAK}")
NONTERMINAL_ABBREVIATION_RE = re.compile(
    r"\b(?:(?:z\.\s*b|d\.\s*h|u\.\s*[aä]|i\.\s*d\.\s*r)\.|"
    r"(?:dr|prof|bzw|ca|vgl|ggf|evtl|inkl|nr|abb|abs|art|kap)\.)", re.IGNORECASE,
)
DATE_ORDINAL_RE = re.compile(
    r"\b\d{1,2}\.(?=\s+(?:Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\b)"
)
LONG_WORD_LETTERS = 6
LONG_SYLLABLE_COUNT = 3


def sentence_spans(text: str) -> list[tuple[int, str]]:
    protected = sorted(found.span() for pattern in (NONTERMINAL_ABBREVIATION_RE, DATE_ORDINAL_RE)
                       for found in pattern.finditer(text))
    starts = [low for low, _ in protected]
    ends = [0, *accumulate((high for _, high in protected), max)]
    spans, start = [], 0
    for found in boundaries.sentence_breaks(SENTENCE_BREAK_RE, text):
        punctuation = found.start() - 1
        if punctuation < ends[bisect_right(starts, punctuation)]:
            continue
        spans.append((start, text[start:found.start()]))
        start = found.end()
    spans.append((start, text[start:]))
    return [(offset, part) for offset, part in spans if part.strip()]


def sentences(text: str) -> list[str]:
    return [part.strip() for _, part in sentence_spans(text.strip())]


def words(text: str) -> list[str]:
    return WORD_RE.findall(text)


def lix(text: str) -> float:
    sentence_list = sentences(text) or [text]
    word_list = words(text)
    if not word_list:
        return 0.0
    long_words = sum(1 for word in word_list if len(word) > LONG_WORD_LETTERS)
    return len(word_list) / len(sentence_list) + 100 * long_words / len(word_list)


def wiener_sachtextformel_1(text: str) -> float:
    sentence_list = sentences(text) or [text]
    word_list = words(text)
    if not word_list:
        return 0.0
    syllable_counts = [count_syllables(word) for word in word_list]
    long_syllable_share = 100 * sum(1 for count in syllable_counts if count >= LONG_SYLLABLE_COUNT) / len(word_list)
    sentence_length = len(word_list) / len(sentence_list)
    long_letter_share = 100 * sum(1 for word in word_list if len(word) > LONG_WORD_LETTERS) / len(word_list)
    one_syllable_share = 100 * sum(1 for count in syllable_counts if count == 1) / len(word_list)
    return (
        0.1935 * long_syllable_share
        + 0.1672 * sentence_length
        + 0.1297 * long_letter_share
        - 0.0327 * one_syllable_share
        - 0.875
    )
