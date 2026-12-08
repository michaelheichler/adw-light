from __future__ import annotations

import re
from collections.abc import Iterator
from typing import NamedTuple

try:
    from . import parataxis_lexicon as boundaries
    from .catalog_actions import action_text
    from .findings import finding_row, spanning
    from .markup import replace_inline_code
    from .parataxis_lexicon import ABBREVIATIONS, ENGLISH, Lexicon
    from .parataxis_lexicon import GERMAN as GERMAN_LEXICON
    from .prose_language import GERMAN
    from .prose_mask import is_tag_markup
    from .prose_structure import (
        LIST_ITEM_RE,
        Paragraph,
        ProseLine,
        _markdown_prose_lines,
        _source_line,
    )
except ImportError:
    import parataxis_lexicon
    from catalog_actions import action_text
    from findings import finding_row, spanning
    from markup import replace_inline_code
    from parataxis_lexicon import ABBREVIATIONS, ENGLISH, Lexicon
    from parataxis_lexicon import GERMAN as GERMAN_LEXICON
    from prose_language import GERMAN
    from prose_mask import is_tag_markup
    from prose_structure import (
        LIST_ITEM_RE,
        Paragraph,
        ProseLine,
        _markdown_prose_lines,
        _source_line,
    )

    boundaries = parataxis_lexicon

FAMILY = "english"
SENTENCE_BREAK_RE = re.compile(rf"(?<=[.!?])\s+(?=[A-ZÄÖÜ])|{boundaries.DIGIT_BREAK}")
WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
OPENING_MARKS = "([{\"'" + chr(0x201E) + chr(0x201C) + chr(0xBB)
MAX_INITIAL_LETTERS = 2
ADJECTIVE_ENDINGS = ("e", "en", "em", "er", "es")
QUOTE_AND_DASH = "".join(chr(code) for code in (0x201E, 0x201C, 0x201D, 0x201A, 0xAB, 0xBB, 0x2013, 0x2014, 0x2026))
JOINING_MARK_RE = re.compile(r"[,;()\[\]\"/" + QUOTE_AND_DASH + r"]|\.\.|\.(?!\d)\w|(?<!\d):|:(?!\d)")
CODE_LETTER = "c"
INDENTED_BLOCK = 2
MIN_LOWERCASE_WORDS = 2
ACTION = action_text("choppy_sentences")


class Thresholds(NamedTuple):
    min_run: int = 3
    linked_min_run: int = 3
    min_words: int = 3
    max_words: int = 12
    max_fronted: int = 2


class Sentence(NamedTuple):
    line: int
    text: str
    shown: str = ""
    last_line: int = 0


def _words_of(sentence: str) -> list[str]:
    return WORD_RE.findall(sentence)


def _pronoun_after_article(rest: list[str]) -> bool:
    if not rest or rest[0][:1].isupper():
        return False
    adjectives = 0
    while adjectives < len(rest) and rest[adjectives][:1].islower() and rest[adjectives].endswith(ADJECTIVE_ENDINGS):
        adjectives += 1
    return not (adjectives and adjectives < len(rest) and rest[adjectives][:1].isupper())


def opens_with_back_reference(sentence: str, lexicon: Lexicon) -> bool:
    words = _words_of(sentence)
    if not words or words[0].lower() not in lexicon.back_references:
        return False
    if words[0].lower() in lexicon.articles:
        return _pronoun_after_article(words[1:])
    return True


def _opens_fronted(sentence: str, lexicon: Lexicon) -> bool:
    words = _words_of(sentence)
    return bool(words) and (words[0].lower() in lexicon.fronted or words[0][0].isdigit())


def reads_as_prose(words: list[str], lexicon: Lexicon) -> bool:
    rest = words[1:]
    lowercase = sum(word[0].islower() for word in rest)
    if lowercase < MIN_LOWERCASE_WORDS:
        return False
    return lowercase / len(rest) >= lexicon.min_lowercase_share


def bare_main_clause(sentence: str, lexicon: Lexicon, limits: Thresholds) -> bool:
    text = sentence.strip()
    if not text.endswith(".") or JOINING_MARK_RE.search(text):
        return False
    words = _words_of(text)
    if not limits.min_words <= len(words) <= limits.max_words or not reads_as_prose(words, lexicon):
        return False
    if lexicon.joining_re is not None and lexicon.joining_re.search(text):
        return False
    checked = words[1:] if opens_with_back_reference(text, lexicon) else words
    return not any(word.lower() in lexicon.joiners for word in checked)


def _qualifies(run: list[Sentence], lexicon: Lexicon, limits: Thresholds) -> bool:
    if sum(_opens_fronted(sentence.text, lexicon) for sentence in run) > limits.max_fronted:
        return False
    if len(run) >= limits.min_run:
        return True
    linked = any(opens_with_back_reference(sentence.text, lexicon) for sentence in run[1:])
    return linked and len(run) >= limits.linked_min_run


def bare_runs(sentences: list[Sentence], lexicon: Lexicon, limits: Thresholds) -> list[list[Sentence]]:
    runs: list[list[Sentence]] = []
    current: list[Sentence] = []
    for sentence in [*sentences, Sentence(0, "")]:
        if sentence.text and bare_main_clause(sentence.text, lexicon, limits):
            current.append(sentence)
            continue
        if _qualifies(current, lexicon, limits):
            runs.append(current)
        current = []
    return runs


def _initials(token: str) -> bool:
    parts = token.split(".")
    return all(part.isalpha() and len(part) <= MAX_INITIAL_LETTERS for part in parts) and (len(parts) > 1 or len(token) == 1)


def ends_sentence(before: str, lexicon: Lexicon) -> bool:
    if not before.endswith("."):
        return True
    words = before[:-1].split()
    token = words[-1].lstrip(OPENING_MARKS) if words else ""
    if token.isdigit():
        return len(token) > lexicon.max_ordinal_digits
    return not (_initials(token) or token.lower() in ABBREVIATIONS)


def _code_as_word(code: str) -> str:
    return CODE_LETTER * len(code)


def _code_as_capital(code: str) -> str:
    return CODE_LETTER.upper() * len(code)


class _Joined(NamedTuple):
    offsets: list[tuple[int, int]]
    prose: str
    original: str

    def sentence(self, start: int, end: int) -> Sentence:
        text = self.prose[start:end]
        tail = start + max(len(text.rstrip()) - 1, 0)
        return Sentence(_source_line(self.offsets, start), text, self.original[start:end], _source_line(self.offsets, tail))


def paragraph_sentences(paragraph: Paragraph, lexicon: Lexicon) -> list[Sentence]:
    offsets, size = [], 0
    for number, line in paragraph:
        offsets.append((size, number))
        size += len(line) + 1
    original = " ".join(line for _number, line in paragraph)
    joined = _Joined(offsets, replace_inline_code(original, _code_as_word), original)
    found, start = [], 0
    masked = replace_inline_code(original, _code_as_capital)
    for boundary in boundaries.sentence_breaks(SENTENCE_BREAK_RE, masked):
        tail = _last_token_start(joined.prose, start, boundary.start())
        if ends_sentence(joined.prose[tail:boundary.start()], lexicon):
            found.append(joined.sentence(start, boundary.start()))
            start = boundary.end()
    if joined.prose[start:].strip():
        found.append(joined.sentence(start, len(original)))
    return found


def _last_token_start(prose: str, start: int, end: int) -> int:
    position = max(start, end - 1)
    while position > start and prose[position - 1].isspace():
        position -= 1
    while position > start and not prose[position - 1].isspace():
        position -= 1
    return position


def _skipped_block(block: list[str]) -> bool:
    first = block[0]
    indented = len(first) - len(first.lstrip()) >= INDENTED_BLOCK
    return indented or any(LIST_ITEM_RE.match(line) for line in block)


def prose_blocks(lines: list[ProseLine]) -> Iterator[Paragraph]:
    numbers: list[int] = []
    texts: list[str] = []
    for number, line in [*lines, (0, "")]:
        if line.strip():
            numbers.append(number)
            texts.append(line)
            continue
        if texts and not _skipped_block(texts):
            yield [(row, text.strip()) for row, text in zip(numbers, texts)]
        numbers, texts = [], []


def blocks(path: str, lines: list[ProseLine]) -> list[Paragraph]:
    if is_tag_markup(path):
        return [[(number, line.strip())] for number, line in lines if line.strip()]
    return list(prose_blocks(lines))


def _lexicon_for(paragraph: Paragraph, languages: list[str]) -> Lexicon:
    number = paragraph[0][0]
    language = languages[number - 1] if 0 < number <= len(languages) else ""
    return GERMAN_LEXICON if language == GERMAN else ENGLISH


class Run(NamedTuple):
    lexicon: Lexicon
    sentences: list[Sentence]
    paragraph: list[Sentence]

    def lines(self) -> range:
        return range(self.sentences[0].line, self.sentences[-1].last_line + 1)


def shown(sentences: list[Sentence]) -> str:
    return " ".join(sentence.shown.strip() for sentence in sentences)


def runs_in(path: str, masked: str, languages: list[str]) -> Iterator[Run]:
    for paragraph in blocks(path, list(_markdown_prose_lines(masked))):
        lexicon = _lexicon_for(paragraph, languages)
        sentences = paragraph_sentences(paragraph, lexicon)
        for run in bare_runs(sentences, lexicon, Thresholds()):
            yield Run(lexicon, run, sentences)


def _run_finding(path: str, run: Run) -> dict:
    return spanning(finding_row(
        FAMILY, run.lexicon.rule, run.sentences[0].line,
        f"{len(run.sentences)} short main clauses in a row with nothing joining them in {path}",
        shown(run.sentences),
        ACTION,
    ), run.lines()[-1])


def scan_parataxis(path: str, masked: str, languages: list[str]) -> list[dict]:
    return [_run_finding(path, run) for run in runs_in(path, masked, languages)]
