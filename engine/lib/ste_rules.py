from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import accumulate, chain
from typing import NamedTuple

try:
    from .catalog_actions import action_text
    from .comment_directives import WORDS
    from .findings import finding_row
    from .markup import (
        _strip_english_hidden,
        _strip_inline_code,
        mask_quoted,
        replace_inline_code,
    )
    from .prose_structure import (
        LIST_ITEM_RE,
        WORD_RE,
        _markdown_prose_lines,
        _paragraphs,
        sentence_spans,
    )
    from .slop_phrase import APOSTROPHE_TRANSLATION
    from .slop_structure import _IRREGULAR_PARTICIPLES, _NOT_PARTICIPLES
except ImportError:
    from catalog_actions import action_text
    from comment_directives import WORDS
    from findings import finding_row
    from markup import (
        _strip_english_hidden,
        _strip_inline_code,
        mask_quoted,
        replace_inline_code,
    )
    from prose_structure import (
        LIST_ITEM_RE,
        WORD_RE,
        _markdown_prose_lines,
        _paragraphs,
        sentence_spans,
    )
    from slop_phrase import APOSTROPHE_TRANSLATION
    from slop_structure import _IRREGULAR_PARTICIPLES, _NOT_PARTICIPLES


PARTICLES = {'up', 'out', 'off', 'down', 'back', 'away', 'apart'}
AUX = {'am', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would', 'shall', 'should', 'can', 'could', 'may', 'might', 'must'}
DET = {'a', 'an', 'the', 'this', 'that', 'these', 'those', 'its', 'their', 'your', 'our', 'his', 'her', 'my', 'each', 'every', 'any', 'some', 'all', 'no'}
PREP = {'to', 'for', 'with', 'about', 'on', 'of', 'into', 'onto', 'upon', 'at', 'by', 'from', 'in', 'than'}
OBJECT = {'it', 'them', 'him', 'her', 'us', 'me', 'this', 'that'}
COMPOUND = {'to', 'of', 'from', 'in', 'at', 'by', 'than'}
EXEMPT = re.compile(r'circl\w* back|carr(?:y|ies|ied|ying) out|turn(?:s|ed)? out|default(?:s|ed)? off')
NOMINAL = re.compile(r'\b(?:perform(?:s|ed|ing)?|conduct(?:s|ed|ing)?|carr(?:y|ies|ied|ying) out)\s+(?:a|an|the)\s+\w+(?:tion|sion|ment|ance|ence|ysis)\s+of\b', re.IGNORECASE)
MARKETING = re.compile(r'\b(?:seamless(?:ly)?|robust(?:ly)?|cutting-edge|effortless(?:ly)?|blazing[- ]fast|world-class|state-of-the-art|game-chang(?:ing|er))\b', re.IGNORECASE)
PREDICATE = re.compile(r'\b(?:is|are|was|were|as)\s+(?:the\s+)?(?:[a-z]+est|most\s+[a-z]+|best|worst)\b(?=\s*(?:[.,;:!?)]|$))')
MEASURE = re.compile(r'\d|\b(?:than|among|versus|vs)\b', re.IGNORECASE)
TENSE = re.compile(r'\b(?:has|have|had)\s+(?:been\s+)?([a-z]+(?:ed|en)|' + '|'.join(_IRREGULAR_PARTICIPLES) + r')\b', re.IGNORECASE)
MODAL = re.compile(r"\b(?:(?:may|might|could|should|would|must|can|will|shall)(?:n't)?|cannot|can't|won't|shan't)(?:\s+(?:not|already|also|ever|even|just|never|still|very|well|\w+ly)){0,2}\s+$", re.IGNORECASE)
PATH = re.compile(r'https?://\S+|(?<!\w)(?:[.~\w-]*/)+[\w./-]+|\b[\w-]+\.[A-Za-z][\w-]*\b')
DOTTED_TOKEN = re.compile(r'\b[\w-]+(?:\.[\w-]+)+\b')
FILE_EXTENSIONS = frozenset('py js ts tsx jsx json yml yaml toml md txt sh bash zsh rs go java kt swift rb php c h cc cpp hpp cs css scss html xml csv lock cfg ini log gz tar zip'.split())
END = re.compile(r'\b(?:and|or|but|nor)\s*$', re.IGNORECASE)
GROUPS = ('check verify confirm validate', 'delete remove erase', 'start launch begin initiate', 'stop halt terminate', 'show display', 'use employ', 'fix repair correct', 'send transmit', 'get retrieve fetch obtain', 'change modify alter')
SYNONYMS = {word: group for group in GROUPS for word in group.split()}
PRONOUN_DETERMINERS = frozenset({'that', 'these', 'those', 'some', 'all', 'any', 'her'})
NOUN_MARKERS = frozenset((DET - PRONOUN_DETERMINERS) | {'whose'})
COPULAS = frozenset({'am', 'is', 'are', 'was', 'were', 'be', 'been', 'being'})
NOUN_MODIFIERS = frozenset({
    'final', 'same', 'only', 'first', 'last', 'next', 'later', 'exact', 'own', 'specific',
    'intended', 'smallest',
})
ADJECTIVE_MEMBERS = frozenset({'correct'})
ARTICLES = frozenset({'a', 'an', 'the'})
POSSESSIVE_SUFFIX = "'s"
HORTATIVE = "let's"
REPORT_ROW_CAP = 50
DOC_LIMITS = WORDS['doc_limits']
SENTENCE_WORD_CAP = int(DOC_LIMITS['sentence_words'])
PARAGRAPH_SENTENCE_CAP = int(DOC_LIMITS['paragraph_sentences'])
STE_PREFIX = 'ste_'
DOC_PREFIX = 'doc_'
NOT_VERB_ING = frozenset({
    'thing', 'nothing', 'something', 'anything', 'everything', 'string', 'during',
    'bring', 'sting', 'swing', 'cling', 'fling', 'sling', 'wring', 'spring',
    'ceiling', 'sibling', 'morning', 'evening',
    'missing', 'ongoing', 'pending', 'vexing',
})
CONTRACTION = re.compile(
    r"\b\w+(?:n't|'re|'ve|'ll|'m|'d)\b|\b(?:it|that|there|here|what|who|where|how|let|he|she)'s\b",
    re.IGNORECASE,
)
PROGRESSIVE = re.compile(
    r'\b(?:is|are|was|were|be|being)\s+'
    r'(?:(?:not|still|already|also|now|always|never|just|\w+ly)\s+)?(\w{2,}ing)\b(?!-)',
    re.IGNORECASE,
)
GERUND = re.compile(
    r'\b(?:of|after|before|by|for|without|on|upon|in|from|about|with|into|while|when|through|since)'
    r'\s+(\w{2,}ing)(?!-)\s+(\w+)',
    re.IGNORECASE,
)
GERUND_OBJECTS = frozenset(DET | OBJECT)
RUN_JOINER = ' '
COMPOUND_TAIL = re.compile(r'\s+([a-z]+)\b')
SENTENCE_PIECE = re.compile(r'[^.!?]+')
STE_SENTENCE_WORD_CAP = 25
PAST_PARTICIPLES_WITHOUT_ED = ('read', 'set', 'put', 'cut')
SYNONYM_DETAIL = 'name the same action'
GROUP_MARKER = 'X'
CLOSED_SENTENCE_GROUP = re.compile(r'\.\)$')


class JoinedRun(NamedTuple):
    text: str
    starts: list[int]
    lines: list[tuple[int, str]]


class SteHit(NamedTuple):
    rule: str
    number: int
    snippet: str
    match: str
    detail: str | None = None


class TokenLine(NamedTuple):
    text: str
    tokens: list[re.Match[str]]
    words: list[str]


@dataclass(slots=True)
class SynonymLog:
    first_by_group: dict[str, str] = field(default_factory=dict)
    seen: set[str] = field(default_factory=set)

    def rotations(self, words: list[str]) -> list[tuple[str, str]]:
        rotated = []
        for word in words:
            if word in self.seen or word not in SYNONYMS:
                continue
            self.seen.add(word)
            first = self.first_by_group.setdefault(SYNONYMS[word], word)
            if first != word:
                rotated.append((first, word))
        return rotated


def _verb_uses(token_line: TokenLine) -> list[str]:
    return [
        word for index, word in enumerate(token_line.words)
        if word in SYNONYMS and _is_verb_use(token_line, index)
    ]


def _is_verb_use(token_line: TokenLine, index: int) -> bool:
    is_complement = _is_verb_complement(token_line, index)
    return is_complement or not _is_noun_or_adjective_use(token_line, index)


def _is_noun_or_adjective_use(token_line: TokenLine, index: int) -> bool:
    cues = (_is_after_non_verb_cue, _is_after_noun_modifier)
    return any(cue(token_line, index) for cue in cues)


def _is_spaced(token_line: TokenLine, before: int) -> bool:
    tokens = token_line.tokens
    return not token_line.text[tokens[before].end():tokens[before + 1].start()].strip()


def _is_after_non_verb_cue(token_line: TokenLine, index: int) -> bool:
    if index == 0:
        return False
    return _is_spaced(token_line, index - 1) and _is_non_verb_cue(token_line.words[index - 1])


def _is_after_noun_modifier(token_line: TokenLine, index: int) -> bool:
    words = token_line.words
    return (
        index > 1 and words[index - 1] in NOUN_MODIFIERS and words[index - 2] in NOUN_MARKERS
        and _is_spaced(token_line, index - 2) and _is_spaced(token_line, index - 1)
    )


def _is_verb_complement(token_line: TokenLine, index: int) -> bool:
    words = token_line.words
    following = words[index + 1] if index + 1 < len(words) else ''
    return (
        index > 0 and words[index - 1] in COPULAS and words[index] not in ADJECTIVE_MEMBERS
        and following in ARTICLES
    )


def _is_non_verb_cue(word: str) -> bool:
    is_possessive = word.endswith(POSSESSIVE_SUFFIX) and word != HORTATIVE
    return word in NOUN_MARKERS or word in COPULAS or is_possessive


def _row(path: str, hit: SteHit) -> dict:
    title = hit.detail or hit.rule.replace('_', ' ').capitalize()
    return finding_row(
        'english', STE_PREFIX + hit.rule, hit.number, f'{title} in {path}', hit.snippet,
        action_text(STE_PREFIX + hit.rule), match=hit.match,
    )


def _as_doc(row: dict) -> dict:
    return row | {'rule': DOC_PREFIX + row['rule'].removeprefix(STE_PREFIX)}


def _phrasal(token_line: TokenLine) -> Iterator[str]:
    pairs = (_phrasal_pair(token_line, index) for index in range(1, len(token_line.words)))
    return (pair for pair in pairs if pair is not None)


def _phrasal_pair(token_line: TokenLine, index: int) -> str | None:
    words, tokens = token_line.words, token_line.tokens
    particle, verb = words[index], words[index - 1]
    if particle not in PARTICLES or verb in AUX or verb in PARTICLES or verb in DET or verb in PREP:
        return None
    before = words[max(0, index - 3):index - 1]
    if any(word in AUX or word == 'not' for word in before) or (before and before[-1] in DET):
        return None
    pair = token_line.text[tokens[index - 1].start():tokens[index].end()]
    if pair.lower() != f'{verb} {particle}' or EXEMPT.fullmatch(pair.lower()):
        return None
    return pair if _is_phrasal_follow(token_line, index) else None


def _is_phrasal_follow(token_line: TokenLine, index: int) -> bool:
    words, tokens = token_line.words, token_line.tokens
    after = words[index + 1] if index + 1 < len(words) else ''
    gap = token_line.text[tokens[index].end():tokens[index + 1].start()] if after else ''
    if gap.strip() or not after:
        return True
    if after in COMPOUND and (words[index], after) != ('out', 'to'):
        return False
    return after in DET or after in OBJECT or after in PREP


def _compound(line):
    for match in _compound_matches(line):
        yield match[0]


def _compound_matches(line: str) -> Iterator[re.Match[str]]:
    return (match for match in TENSE.finditer(line) if _is_compound_tense(line, match))


def _is_compound_tense(line: str, match: re.Match[str]) -> bool:
    verb = match[1].lower()
    if verb in _NOT_PARTICIPLES or MODAL.search(line, max(0, match.start() - 160), match.start()):
        return False
    if not (verb.endswith('ed') or verb in PAST_PARTICIPLES_WITHOUT_ED):
        return True
    tail = COMPOUND_TAIL.match(line, match.end())
    return not (tail and tail[1] not in DET and tail[1] not in PREP and not tail[1].endswith('ly'))


def _superlative_claims(line: str) -> Iterator[str]:
    sentences = (piece[0] for piece in SENTENCE_PIECE.finditer(line))
    unmeasured = (sentence for sentence in sentences if not MEASURE.search(sentence))
    return (match[0] for sentence in unmeasured for match in PREDICATE.finditer(sentence))


def _matches(token_line: TokenLine) -> Iterator[tuple[str, str]]:
    line = token_line.text
    for rule, pattern in (('nominalization', NOMINAL), ('marketing_adjective', MARKETING)):
        yield from ((rule, match[0]) for match in pattern.finditer(line))
    yield from (('marketing_adjective', claim) for claim in _superlative_claims(line))
    yield from (('compound_tense', phrase) for phrase in _compound(line))
    yield from (('phrasal_verb', phrase) for phrase in _phrasal(token_line))


def _dotted_word(match: re.Match[str]) -> str:
    parts = match[0].lower().split('.')
    if any(part.isdecimal() for part in parts):
        return 'X'
    if parts[-1] in FILE_EXTENSIONS and not all(len(part) == 1 for part in parts):
        return 'X'
    return match[0]


def _code_placeholder(_code: str) -> str:
    return 'X'


def _counted_view(text: str) -> str:
    visible = DOTTED_TOKEN.sub(_dotted_word, mask_quoted(_strip_inline_code(text)))
    return PATH.sub('X', visible).translate(APOSTROPHE_TRANSLATION)


def _lengths(path: str, sources: list[tuple[int, str]]) -> Iterator[dict]:
    return (
        _row(path, SteHit(
            'sentence_length', first, text, text,
            f'Sentence has {word_count} words (cap {STE_SENTENCE_WORD_CAP})',
        ))
        for first, text, word_count in _sentence_word_counts(sources)
        if word_count > STE_SENTENCE_WORD_CAP
    )


def _dangling(path: str, lines: list[tuple[int, str]]) -> Iterator[dict]:
    ends: dict[int, tuple[int, str]] = {}
    for number, line in lines:
        indent = len(line.expandtabs()) - len(line.expandtabs().lstrip())
        yield from _dangling_rows(path, _closed_items(ends, (number, line), indent))
        if LIST_ITEM_RE.match(line):
            ends[indent] = (number, line)


def _closed_items(
    ends: dict[int, tuple[int, str]], entry: tuple[int, str], indent: int,
) -> list[tuple[int, str]]:
    closed = []
    for start in tuple(ends):
        if entry[1].strip() and start < indent < start + 4:
            ends[start] = entry
        else:
            closed.append(ends.pop(start))
    return closed


def _dangling_rows(path: str, closed: list[tuple[int, str]]) -> Iterator[dict]:
    for last, body in closed:
        if match := END.search(body):
            yield _row(path, SteHit('dangling_conjunction', last, body, match[0]))


def _group_spans(text: str) -> Iterator[tuple[int, int]]:
    depth = 0
    start = 0
    for mark in re.finditer(r'[()]', text):
        opens = mark[0] == '('
        start = mark.start() if opens and depth == 0 else start
        closes_group = not opens and depth == 1
        depth = depth + 1 if opens else max(depth - 1, 0)
        if closes_group:
            yield start, mark.end()


def _collapse_groups(text: str) -> str:
    pieces = []
    kept_from = 0
    for start, end in _group_spans(text):
        line_breaks = '\n' * text.count('\n', start, end)
        pieces.append(text[kept_from:start] + _group_marker(text[start:end]) + line_breaks)
        kept_from = end
    pieces.append(text[kept_from:])
    return ''.join(pieces)


def _group_marker(group: str) -> str:
    closes_a_sentence = CLOSED_SENTENCE_GROUP.search(group) is not None
    return GROUP_MARKER + group[-2:] if closes_a_sentence else GROUP_MARKER


def _grouped(sources: list[tuple[int, str]]) -> list[tuple[int, str]]:
    if not sources:
        return []
    collapsed = _collapse_groups('\n'.join(line for _, line in sources)).split('\n')
    return list(zip((number for number, _ in sources), collapsed, strict=True))


def _form_matches(line: str) -> Iterator[tuple[str, re.Match[str]]]:
    for match in CONTRACTION.finditer(line):
        yield 'contraction', match
    for match in PROGRESSIVE.finditer(line):
        if match[1].lower() not in NOT_VERB_ING:
            yield 'progressive_tense', match
    for match in GERUND.finditer(line):
        if match[1].lower() not in NOT_VERB_ING and match[2].lower() in GERUND_OBJECTS:
            yield 'gerund_phrase', match


def _long_paragraphs(sources: list[tuple[int, str]]) -> Iterator[tuple[int, str, int]]:
    for paragraph in _paragraphs(sources):
        sentence_count = sum(1 for _ in sentence_spans(paragraph))
        if sentence_count > PARAGRAPH_SENTENCE_CAP:
            yield paragraph[0][0], ' '.join(line for _, line in paragraph), sentence_count


def _sentence_word_counts(sources: list[tuple[int, str]]) -> Iterator[tuple[int, str, int]]:
    items = (
        [(number, line[marker.end():])]
        for number, line in sources if (marker := LIST_ITEM_RE.match(line))
    )
    paragraphs = chain(_paragraphs(sources), items)
    for span in (span for paragraph in paragraphs for span in sentence_spans(paragraph)):
        yield span.first, span.text, len(WORD_RE.findall(_counted_view(span.text)))


def _long_sentences(sources: list[tuple[int, str]]) -> Iterator[tuple[int, str, int]]:
    return (
        (first, text, word_count) for first, text, word_count in _sentence_word_counts(sources)
        if word_count > SENTENCE_WORD_CAP
    )


def _form_rows(path: str, sources: list[tuple[int, str]]) -> Iterator[dict]:
    for number, raw in sources:
        matches = _form_matches(_counted_view(raw))
        yield from (_row(path, SteHit(rule, number, raw, match[0])) for rule, match in matches)
    yield from _paragraph_rows(path, sources)


def _paragraph_rows(path: str, sources: list[tuple[int, str]]) -> Iterator[dict]:
    for number, text, sentence_count in _long_paragraphs(_grouped(sources)):
        detail = f'Paragraph has {sentence_count} sentences (cap {PARAGRAPH_SENTENCE_CAP})'
        yield _row(path, SteHit('paragraph_length', number, text, text, detail))


def _soft_runs(sources: list[tuple[int, str]]) -> Iterator[list[tuple[int, str]]]:
    run: list[tuple[int, str]] = []
    for number, line in sources:
        if run and (not line.strip() or LIST_ITEM_RE.match(line)):
            yield run
            run = []
        if line.strip():
            run.append((number, line))
    if run:
        yield run


def _joined_run(lines: list[tuple[int, str]]) -> JoinedRun:
    views = [_counted_view(raw) for _, raw in lines]
    starts = list(accumulate((len(view) + len(RUN_JOINER) for view in views[:-1]), initial=0))
    return JoinedRun(RUN_JOINER.join(views), starts, lines)


def _run_row(path: str, run: JoinedRun, rule_match: tuple[str, re.Match[str]]) -> dict:
    rule, match = rule_match
    first = bisect_right(run.starts, match.start()) - 1
    last = bisect_right(run.starts, max(match.end() - 1, match.start())) - 1
    snippet = RUN_JOINER.join(raw for _, raw in run.lines[first:last + 1])
    return _row(path, SteHit(rule, run.lines[first][0], snippet, match[0]))


def _connected_rows(path: str, sources: list[tuple[int, str]]) -> tuple[list[dict], list[dict]]:
    runs = [_joined_run(lines) for lines in _soft_runs(sources)]
    tense_rows = [
        _run_row(path, run, ('present_perfect', match))
        for run in runs for match in _compound_matches(run.text)
    ]
    form_rows = [
        _run_row(path, run, rule_match)
        for run in runs for rule_match in _form_matches(run.text)
    ]
    return tense_rows, form_rows


def scan_doc_ste(path: str, prose: str, first_line: int) -> list[dict]:
    lines = _markdown_prose_lines(_strip_english_hidden(prose))
    sources = [(number + first_line - 1, line) for number, line in lines]
    findings, form_rows = _connected_rows(path, sources)
    for number, text, word_count in _long_sentences(_grouped(sources)):
        detail = f'Sentence has {word_count} words (cap {SENTENCE_WORD_CAP})'
        findings.append(_row(path, SteHit('sentence_length', number, text, text, detail)))
    findings.extend(form_rows)
    findings.extend(_paragraph_rows(path, sources))
    return [_as_doc(row) for row in _capped(findings)]


def _token_line(raw: str) -> TokenLine:
    line = _counted_view(raw)
    tokens = list(WORD_RE.finditer(line))
    return TokenLine(line, tokens, [token[0].lower() for token in tokens])


def scan_ste(path: str, text: str, config: dict) -> list[dict]:
    sources = []
    items = []
    findings = []
    synonyms = SynonymLog()
    for number, raw in _markdown_prose_lines(_strip_english_hidden(text)):
        neutral = replace_inline_code(raw, _code_placeholder)
        items.append((number, mask_quoted(neutral)))
        sources.append((number, raw))
        token_line = _token_line(raw)
        findings.extend(
            _row(path, SteHit(rule, number, raw, phrase)) for rule, phrase in _matches(token_line)
        )
        findings.extend(
            _row(path, SteHit(
                'synonym_rotation', number, raw, word, f'{first} and {word} {SYNONYM_DETAIL}',
            ))
            for first, word in synonyms.rotations(_verb_uses(token_line))
        )
    findings.extend(_lengths(path, sources))
    findings.extend(_dangling(path, [*items, (0, '')]))
    findings.extend(_form_rows(path, sources))
    return _capped(findings)


def _capped(findings):
    counts = Counter()
    kept = []
    for row in findings:
        counts[row['rule']] += 1
        if row['rule'] == 'ste_nominalization' or counts[row['rule']] <= REPORT_ROW_CAP:
            kept.append(row)
    return kept
