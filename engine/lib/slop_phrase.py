from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple, cast

try:
    from .catalog_actions import action_text
    from .findings import Finding, FindingDict
    from .markup import (
        _line_at,
        _name_inline_code,
        _strip_english_hidden,
        _strip_inline_code,
        mask_phrase_mentions,
    )
    from .prose_structure import _markdown_prose_lines
except ImportError:
    from catalog_actions import action_text
    from findings import Finding, FindingDict
    from markup import (
        _line_at,
        _name_inline_code,
        _strip_english_hidden,
        _strip_inline_code,
        mask_phrase_mentions,
    )
    from prose_structure import _markdown_prose_lines


LiteralCheck = Callable[[str, re.Match[str]], bool]
APOSTROPHE_TRANSLATION = str.maketrans({"’": "'", "‘": "'", "`": "'"})
TECHNICAL_OBJECT_RE = re.compile(
    r"\b(?:archive|tarball|zip|tuple|bytes?|buffer|packet|struct|payload|route|routing|"
    r"directory|file|syntax|menu|tree|graph|path|parser|stream|BOM|UTF-8|"
    r"cache|value|descriptor|socket|process|destination|storage|record|row|node|page|entry)\b"
    r"|\b\w+\([^\n)]*\)|\b\d+(?:\.\d+)?\b|(?:\.?\.?/)[\w./-]+",
    re.IGNORECASE,
)
MEASURABLE_PROPERTY_RE = re.compile(
    r"(?:fast|slow|deterministic|reliable|secure|portable|readable|thread-safe)", re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PhraseFamily:
    patterns: tuple[re.Pattern[str], ...]
    literal: LiteralCheck | None = None

    @classmethod
    def compile(cls, *patterns: str, literal: LiteralCheck | None = None) -> PhraseFamily:
        return cls(tuple(re.compile(pattern, re.I) for pattern in patterns), literal)


def phrase_text(text: str) -> str:
    return mask_phrase_mentions(text).translate(APOSTROPHE_TRANSLATION)


def _literal_use(text: str) -> bool:
    return bool(TECHNICAL_OBJECT_RE.search(text) or MEASURABLE_PROPERTY_RE.fullmatch(text.strip()))


class EnglishRule(NamedTuple):
    family: PhraseFamily
    name: str
    action: str


class WeightedMarker(NamedTuple):
    phrase: str
    weight: int


class PhraseMatch(NamedTuple):
    phrase: str
    weight: float
    start: int


class ScanText(NamedTuple):
    path: str
    source: str
    visible: str
    code_as_words: str


class FindingMatch(NamedTuple):
    rule: str
    match: PhraseMatch
    density: float | None


WEIGHTED_MARKERS = (
    WeightedMarker("delve", 3),
    WeightedMarker("ever-evolving", 3),
    WeightedMarker("thought-provoking", 3),
    WeightedMarker("in today's rapidly evolving", 3),
    WeightedMarker("foster", 2),
    WeightedMarker("pivotal", 2),
    WeightedMarker("nuanced", 2),
    WeightedMarker("robust", 2),
    WeightedMarker("holistic", 2),
    WeightedMarker("synergy", 2),
    WeightedMarker("paradigm", 2),
    WeightedMarker("encompass", 2),
    WeightedMarker("intricate", 2),
    WeightedMarker("comprehensive", 2),
    WeightedMarker("underscores", 2),
    WeightedMarker("underscore", 2),
    WeightedMarker("cornerstone", 2),
    WeightedMarker("underpinning", 2),
    WeightedMarker("facilitating", 2),
    WeightedMarker("harnessing", 2),
    WeightedMarker("spearheading", 2),
    WeightedMarker("revolutionize", 2),
    WeightedMarker("cutting-edge", 2),
    WeightedMarker("deep dive", 2),
    WeightedMarker("at the forefront", 2),
    WeightedMarker("at its core", 2),
    WeightedMarker("it is crucial", 2),
    WeightedMarker("it is essential", 2),
    WeightedMarker("plays a crucial role", 2),
    WeightedMarker("crucial", 1),
    WeightedMarker("enhance", 1),
    WeightedMarker("innovative", 1),
    WeightedMarker("streamline", 1),
    WeightedMarker("optimize", 1),
    WeightedMarker("elevate", 1),
    WeightedMarker("empower", 1),
    WeightedMarker("stakeholder", 1),
    WeightedMarker("ecosystem", 1),
    WeightedMarker("actionable", 1),
    WeightedMarker("seamless", 1),
    WeightedMarker("seamlessly", 1),
    WeightedMarker("furthermore", 1),
    WeightedMarker("moreover", 1),
    WeightedMarker("consequently", 1),
    WeightedMarker("nevertheless", 1),
    WeightedMarker("in essence", 1),
    WeightedMarker("having said that", 1),
    WeightedMarker("that being said", 1),
    WeightedMarker("with that in mind", 1),
    WeightedMarker("in this context", 1),
    WeightedMarker("in light of", 1),
    WeightedMarker("as we navigate", 1),
    WeightedMarker("it goes without saying", 1),
    WeightedMarker("the bottom line", 1),
    WeightedMarker("key takeaway", 1),
    WeightedMarker("food for thought", 1),
    WeightedMarker("resonate", 1),
    WeightedMarker("aligns with", 1),
    WeightedMarker("bolster", 1),
    WeightedMarker("catalyst", 1),
    WeightedMarker("arguably", 1),
    WeightedMarker("notably", 1),
    WeightedMarker("specifically", 1),
    WeightedMarker("essentially", 1),
    WeightedMarker("fundamentally", 1),
    WeightedMarker("inherently", 1),
    WeightedMarker("intricacies", 1),
)

FORMULAIC_OPENERS = (
    r"in (?:the|a) (?:world|era|age|landscape) (?:where|of|that)",
    r"(?:are you |ever )?(?:looking|wondering|struggling|trying) to",
    r"(?:imagine|picture) (?:this|a world)",
    r"(?:whether you'?re|if you'?re) (?:a |an )?(?:seasoned|beginner|new)",
    r"(?:in|throughout) (?:recent years|the past decade|today'?s society)",
    r"(?:it'?s no (?:secret|surprise)|there'?s no denying) that",
    r"as (?:technology|the world|we|society) continues to",
    r"the (?:rise|emergence|advent|proliferation) of",
)
FILLER_PATTERNS = (
    r"(?:it is|it's) worth (?:noting|remembering|mentioning|highlighting|considering|understanding|recognizing)",
    r"it is (?:important|worth|crucial|essential|interesting) to (?:note|remember|mention|highlight|consider|understand|recognize)",
    r"on (?:the )?one hand\b.{3,120}\bon the other(?: hand)?",
    r"(?:this|that|which) (?:is to say|means that|implies that|suggests that|indicates that)",
    r"(?:first and foremost|last but not least)",
    r"(?:without (?:a )?doubt|beyond (?:a )?shadow of (?:a )?doubt)",
)
_SENTENCE_START = r"(?:^|(?<=[.!?\n]))[ \t]*+"
_LEAD_WORD = r"[a-z]+(?:'[a-z]+)?"
_LEAD_PRONOUN = r"(?=[^:.!?\n]*(?:\b(?:i|we|you|me|us|it|this|that|here|there|what)\b|'(?:s|ll|m|re|ve|d)\b))"
_LEAD_IN = _SENTENCE_START + (
    rf"(?:{_LEAD_PRONOUN}(?:{_LEAD_WORD}[ \t]+){{0,5}}{_LEAD_WORD}:(?=[ \t]+\S)"
    rf"|(?:{_LEAD_WORD}[ \t]+){{0,5}}(?:is|are|was|were)(?=,[^,.!?\n]*(?:[.!?\n]|$)|[ \t]+that\b))"
)
_LIST_ITEM = r"(?!(?:i|we|you|it|this|that|they|he|she)\b)[\w./-]+(?:[ \t]+[\w./-]+){0,2}"
_INLINE_LIST = re.compile(
    rf"[ \t]++{_LIST_ITEM}(?:,[ \t]*+{_LIST_ITEM})*,?[ \t]++(?:and|or)[ \t]+{_LIST_ITEM}"
    r"(?:[.!?](?=\s|$)|[ \t]*(?:\n|$))",
    re.I,
)
_ANNOUNCING_VERB = (
    r"(?:is|was|has|does|goes|says|means|matters|seems|looks|sounds|feels|appears|remains|becomes|gets|comes"
    r"|boils|turns|bears|pays|helps|follows|depends|stands|works|happens|begs|deserves|merits|warrants|makes)"
)
_PLACEHOLDER_OBJECT = (
    r"(?:this|that|these|those|it|what|here|there|so|thus|something|everything|nothing|anything"
    r"|thing|things|point|question|truth|deal|catch|twist|kicker|sense|lesson|takeaway|idea"
    r"|saying|repeating|noting|mentioning|stating|remembering|stressing|emphasizing|highlighting|considering"
    r"|know|note|say|mention|remember|repeat|consider|understand|recognize|realize|stress|emphasize|highlight)"
)
_LEAD_ADVERB = (
    r"(?:also|then|never|only|still|now|always|first|often|rarely|sometimes|perhaps|thus"
    r"|nevertheless|nonetheless|besides|[a-z]+ly)"
)
_STATED_ACTION = re.compile(
    rf"[ \t]*+it[ \t]+(?:{_LEAD_ADVERB}[ \t]+)?(?!(?:{_ANNOUNCING_VERB}|{_LEAD_ADVERB})\b)[a-z]+s"
    rf"(?:[ \t]+(?!{_PLACEHOLDER_OBJECT}\b){_LEAD_WORD}){{1,4}}:",
    re.I,
)
_MODAL = r"(?:can|could|should|must|may|might|will|would|shall|need|have)"
_READER_FRAME = _SENTENCE_START + (
    r"(?:let[ \t]+(?:me|us)[ \t]+\w+[ \t]+you[ \t]+\w+"
    rf"|you[ \t]+(?!{_MODAL}\b)(?:\w+[ \t]+){{1,3}}this,?[ \t]+but)\b"
)
_DOCUMENT_FRAME = _SENTENCE_START + (
    r"(?:(?:in|throughout)[ \t]+this[ \t]+\w+,?[ \t]+(?:we|i)(?:'ll|[ \t]+(?:will|shall))"
    r"|the[ \t]+rest[ \t]+of[ \t]+this[ \t]+(?:essay|post|article|\w+(?=[^.!?\n]*\b(?:we|i|you)\b)))\b"
)

THROAT_CLEARING_PATTERNS = (
    r"here'?s (?:the thing|what|this|that|why)\b",
    r"the uncomfortable truth is",
    r"\bit turns out\b",
    r"the real \w+ is\b",
    r"let me be clear",
    r"the truth is,",
    r"i'?ll say it again:",
    r"i'?m going to be honest",
    r"can we talk about",
)
EMPHASIS_CRUTCH_PATTERNS = (
    r"^\s*(?:full stop|period)\.",
    r"let that sink in",
    r"\bthis matters because\b",
    r"make no mistake",
    r"here'?s why that matters",
)
META_COMMENTARY_PATTERNS = (
    r"^\s*(?:hint|plot twist|spoiler):",
    r"you already know this,? but",
    r"but that'?s another (?:post|story)",
    r"\bis a feature,? not a bug\b",
    r"\bdressed up as\b",
    r"the rest of this (?:essay|post|article)",
    r"let me walk you through",
    r"in this section,? we'?ll",
    r"as we'?ll see",
    r"i want to explore",
)
TELLING_PATTERNS = (
    r"this is genuinely hard",
    r"this is what \w+ actually looks like",
    r"\bactually matters\b",
)
VAGUE_DECLARATIVE_PATTERNS = (
    r"the reasons are structural",
    r"the implications are significant",
    r"this is the deepest problem",
    r"the stakes are high",
    r"the consequences are real",
    r"the (?:challenges|issues|problems) are (?:multifaceted|complex)"
    r" and the (?:opportunities|possibilities) are (?:transformative|limitless|endless)",
)
PERFORMATIVE_PATTERNS = (
    r"\bcreeps in\b",
    r"\bthey exist,? i promise\b",
    r"\bi promise\b",
)
BANNED_ADVERB_PATTERNS = (
    r"\b(?:really|just|literally|genuinely|honestly|simply|actually|deeply|truly"
    r"|fundamentally|inherently|inevitably|interestingly|importantly|crucially"
    r"|absolutely|totally|completely|utterly|entirely)\b",
)
JARGON_PATTERNS = (
    r"\bnavigat(?:e|ed|ing|es) the\b",
    r"\b(?:explor(?:e|es|ed|ing)|examin(?:e|es|ed|ing)) (?:this|the) "
    r"(?:complicated|complex|wider|broader|evolving) (?:\w+ ){0,2}(?:environment|ecosystem|landscape)\b",
    r"\bembrac(?:e|es|ed|ing) (?:the|a|our) (?:new |evolving )?strategic (?:direction|vision|paradigm)\b",
    r"\b(?:let me |to )?unpack (?:the|this|that)\b",
    r"\blean(?:s|ing)? into\b",
    r"\b(?:competitive|market|business|digital|regulatory|technology|tech|threat|security|cybersecurity|vendor"
    r"|industry|political|media|funding|startup|investment|product|talent|economic|financial|corporate"
    r"|enterprise|software|ai|data|cloud|crypto|compliance|policy|geopolitical|entertainment|retail|healthcare"
    r"|marketing|cultural|social|educational|legal|moral|cryptocurrency|television|streaming|gaming) landscape\b",
    r"\bthe (?:current|changing|evolving|shifting|ever-changing|modern|broader|wider) landscape\b",
    r"\btoday'?s landscape\b",
    r"\bthe landscape (?:(?:has|is) (?:been )?(?:chang|shift|evolv)\w*|shifted|changed|evolved)\b",
    r"\bdoubl(?:e|ing) down on\b",
    r"\ba deep dive\b",
    r"\btake a step back\b",
    r"\bmoving forward\b",
)
EXTRA_FILLER_PATTERNS = (
    r"\bat its core\b",
    r"\bin today'?s \w+",
    r"\bwhen it comes to\b",
    r"\bthe reality is\b",
)
WEIGHTED_DENSITY_THRESHOLD = 20.0
MINIMUM_WEIGHTED_MATCHES = 3
_NO_ARTICLE = r"(?<!\ba\s)(?<!\ban\s)(?<!\bthe\s)"
_VERB_OBJECT = (
    r"(?=\s+(?:the|a|an|this|that|these|those|its|their|our|his|her|my|your"
    r"|how|why|what|whether|both|any|some)\b)"
)
_MARKER_CONTEXT = {
    "delve": ("", r"(?!\s+into\b)"),
    "underscore": (_NO_ARTICLE, _VERB_OBJECT),
    "underscores": (_NO_ARTICLE, _VERB_OBJECT),
}


def _weighted_pattern(marker: WeightedMarker) -> re.Pattern[str]:
    before, after = _MARKER_CONTEXT.get(marker.phrase, ("", ""))
    return re.compile(before + r"\b" + re.escape(marker.phrase) + r"\b" + after, re.IGNORECASE)


_WEIGHTED_PATTERNS = tuple(
    (_weighted_pattern(marker), marker)
    for marker in WEIGHTED_MARKERS
)

def _scan_text(path: str, text: str) -> ScanText:
    prose_lines = [_strip_english_hidden(line) for _number, line in _markdown_prose_lines(text)]
    visible = "\n".join(_strip_inline_code(line) for line in prose_lines)
    code_as_words = "\n".join(_name_inline_code(line) for line in prose_lines)
    return ScanText(path, text, visible, code_as_words)


def _non_overlapping_matches(matches: list[PhraseMatch]) -> tuple[PhraseMatch, ...]:
    accepted: list[PhraseMatch] = []
    last_span: tuple[int, int] | None = None
    for match in sorted(matches, key=lambda item: (item.start, -len(item.phrase))):
        if _is_overlapping(match, last_span):
            continue
        accepted.append(match)
        last_span = (match.start, match.start + len(match.phrase)) if match.phrase else last_span
    return tuple(accepted)


def _is_overlapping(match: PhraseMatch, span: tuple[int, int] | None) -> bool:
    if span is None:
        return False
    span_start, span_end = span
    return match.start < span_end and span_start < match.start + len(match.phrase)


def _weighted_matches(text: str) -> tuple[PhraseMatch, ...]:
    matches = [
        PhraseMatch(match.group(), float(marker.weight), match.start())
        for pattern, marker in _WEIGHTED_PATTERNS
        for match in pattern.finditer(text)
    ]
    return _non_overlapping_matches(matches)


def _density(matches: tuple[PhraseMatch, ...], text: str) -> float:
    word_count = max(len(text.split()), 1)
    return sum(match.weight for match in matches) * 1000.0 / word_count


def _formulaic_scope(rule: str, text: str) -> str:
    if rule == "formulaic_opener":
        return text[:300]
    return text


def _sentence_context(text: str, found: re.Match[str]) -> tuple[str, str]:
    start = max(text.rfind(mark, 0, found.start()) for mark in (".", "!", "?", "\n")) + 1
    endings = [position for mark in (".", "!", "?", "\n") if (position := text.find(mark, found.end())) >= 0]
    end = min(endings, default=len(text))
    return text[start:found.start()], text[found.end():end]


def _meaningful_adverb(text: str, found: re.Match[str]) -> bool:
    before, after = _sentence_context(text, found)
    word = found.group().lower()
    if word == "literally":
        return _literal_use(before + after) and bool(re.search(r"\b(?:not|rather than|instead of)\b", after, re.I))
    if word in {"simply", "actually"}:
        return _literal_use(after if word == "simply" else before + after)
    if word in {"absolutely", "totally", "completely", "utterly", "entirely"}:
        return _literal_use(after) and len(after.split()) > 1
    return bool(word == "just" and re.search(r"\b(?:has|have|had)\s*$", before, re.I))


def _literal_jargon(text: str, found: re.Match[str]) -> bool:
    phrase = found.group().lower()
    if not (phrase.startswith("navigat") or "unpack" in phrase):
        return False
    return _literal_use(" ".join(text[found.end():].split()[:3]))


def _grounded_assertion(text: str, found: re.Match[str]) -> bool:
    _before, after = _sentence_context(text, found)
    reason = re.search(r"(?:\bbecause\b|:\s*)(.+)", after, re.I)
    if not reason:
        return False
    words = re.findall(r"\b[a-z]+\b", reason[1].lower())
    vague = {"it", "this", "that", "is", "are", "really", "very", "important", "hard", "matters"}
    return len(set(words) - vague) >= 4


def _temporal_day(text: str, found: re.Match[str]) -> bool:
    if found.group().lower() != "at the end of the day":
        return False
    _before, after = _sentence_context(text, found)
    return bool(re.search(
        r"\b(?:complete[ds]?|finished?|closed?|shut|ended?|depart(?:s|ed)?|arriv(?:es|ed)|"
        r"sunset|midnight|\d{1,2}(?::\d{2})?\s*(?:am|pm))\b", after, re.I,
    ))


def _literal_agency(text: str, found: re.Match[str]) -> bool:
    if not re.search(r"\b(?:demands?|shifts?|moves? toward)$", found.group(), re.I):
        return False
    _before, after = _sentence_context(text, found)
    return _literal_use(after)


def _ordinary_construction(_text: str, found: re.Match[str]) -> bool:
    return _literal_use(found.group())


def _additive_properties(text: str, found: re.Match[str]) -> bool:
    halves = re.fullmatch(r"not just (.+) but also", found.group(), re.I)
    if halves is None:
        return False
    _before, after = _sentence_context(text, found)
    return _literal_use(halves[1]) and _literal_use(after)


def _literal_office_idiom(text: str, found: re.Match[str]) -> bool:
    after = text[found.end():]
    return bool(found.group().lower().startswith("circl") and re.match(r"\s+to\b", after, re.I) and _literal_use(after))


def _inline_list(text: str, found: re.Match[str]) -> bool:
    return found.group().endswith(":") and _INLINE_LIST.match(text, found.end()) is not None


def _is_announced_content(text: str, found: re.Match[str]) -> bool:
    return _inline_list(text, found) or _STATED_ACTION.fullmatch(found.group()) is not None


def phrase_family_matches(patterns: tuple[re.Pattern[str], ...], text: str, literal: LiteralCheck | None = None) -> Iterator[re.Match[str]]:
    found_matches = (found for pattern in patterns for found in pattern.finditer(text))
    return (found for found in found_matches if literal is None or not literal(text, found))


SHAPE_RESIDUES = {
    "throat_clearing_opener": "throat_clearing_idiom",
    "meta_commentary": "meta_commentary_idiom",
}
_FORMULAIC_RULES = {
    "formulaic_opener": PhraseFamily.compile(*FORMULAIC_OPENERS),
    "formulaic_filler": PhraseFamily.compile(*FILLER_PATTERNS),
    "filler_phrase": PhraseFamily.compile(*EXTRA_FILLER_PATTERNS),
    "throat_clearing_opener": PhraseFamily.compile(_LEAD_IN, literal=_is_announced_content),
    "throat_clearing_idiom": PhraseFamily.compile(*THROAT_CLEARING_PATTERNS),
    "emphasis_crutch": PhraseFamily.compile(*EMPHASIS_CRUTCH_PATTERNS),
    "meta_commentary": PhraseFamily.compile(_READER_FRAME, _DOCUMENT_FRAME),
    "meta_commentary_idiom": PhraseFamily.compile(*META_COMMENTARY_PATTERNS),
    "telling_not_showing": PhraseFamily.compile(*TELLING_PATTERNS, literal=_grounded_assertion),
    "vague_declarative": PhraseFamily.compile(*VAGUE_DECLARATIVE_PATTERNS),
    "performative_emphasis": PhraseFamily.compile(*PERFORMATIVE_PATTERNS),
    "banned_adverb": PhraseFamily.compile(*BANNED_ADVERB_PATTERNS, literal=_meaningful_adverb),
    "business_jargon": PhraseFamily.compile(*JARGON_PATTERNS, literal=_literal_jargon),
}
_FORMULAIC_PATTERNS = {name: family.patterns for name, family in _FORMULAIC_RULES.items()}
CODE_AS_WORD_RULES = frozenset({"throat_clearing_opener"})


def formulaic_filler_opener(text: str, found: re.Match[str]) -> bool:
    family = _FORMULAIC_RULES["formulaic_filler"]
    start = found.start() + len(found[0]) - len(found[0].lstrip())
    return any(
        match.start() == start
        for match in phrase_family_matches(family.patterns, text, family.literal)
    )


def _literal_reading(view: str, literal: LiteralCheck) -> LiteralCheck:
    def is_literal_in_view(_text: str, found: re.Match[str]) -> bool:
        return literal(view, found)
    return is_literal_in_view


def _formulaic_literal(rule: str, code_as_words: str) -> LiteralCheck | None:
    literal = _FORMULAIC_RULES[rule].literal
    if literal is None or rule not in CODE_AS_WORD_RULES:
        return literal
    return _literal_reading(code_as_words, literal)


def _formulaic_matches(rule: str, text: str, code_as_words: str) -> tuple[PhraseMatch, ...]:
    family = _FORMULAIC_RULES[rule]
    literal = _formulaic_literal(rule, code_as_words)
    matches = [
        PhraseMatch(text[match.start():match.end()], 0.0, match.start())
        for match in phrase_family_matches(family.patterns, _formulaic_scope(rule, text), literal)
    ]
    return _non_overlapping_matches(matches)


def _line_number(text: str, start: int) -> int:
    return _line_at(text, start)


@lru_cache(maxsize=2)
def _source_lines(source: str) -> tuple[str, ...]:
    return tuple(source.splitlines())


def _source_snippet(line: str, phrase: str) -> str:
    lowered = line.lower()
    phrase_start = lowered.find(phrase.lower())
    if phrase_start < 0:
        return line.strip()[:180]
    snippet_start = max(phrase_start - 70, 0)
    return line[snippet_start:snippet_start + 180].strip()


def _finding_detail(path: str, item: FindingMatch) -> str:
    if item.rule != "weighted_slop_marker":
        return f"Formulaic phrase {item.match.phrase!r} at offset {item.match.start} in {path}"
    assert item.density is not None
    return (
        f"Marker density is {item.density:.1f} per 1,000 words "
        f"(threshold {WEIGHTED_DENSITY_THRESHOLD:g}), and {item.match.phrase!r} at offset {item.match.start} has weight {item.match.weight:g} in {path}"
    )


def _finding(context: ScanText, item: FindingMatch) -> FindingDict:
    line_number = _line_number(context.visible, item.match.start)
    source_lines = _source_lines(context.source)
    source_line = source_lines[line_number - 1] if source_lines else ""
    finding = Finding(
        family="english",
        rule=item.rule,
        line=line_number,
        detail=_finding_detail(context.path, item),
        force=True,
        snippet=_source_snippet(source_line, item.match.phrase),
        action=action_text("slop_phrase", "any"),
        path=None,
        severity=None,
        tool_use_id=None,
    )
    return cast(FindingDict, finding.to_dict())


def _weighted_findings(context: ScanText) -> list[FindingDict]:
    matches = _weighted_matches(context.visible)
    density = _density(matches, context.visible)
    if len(matches) < MINIMUM_WEIGHTED_MATCHES or density < WEIGHTED_DENSITY_THRESHOLD:
        return []
    return [
        _finding(context, FindingMatch("weighted_slop_marker", match, density))
        for match in matches
    ]


def _record_shapes(
    shapes: dict[str, set[int]], rule: str, matches: tuple[PhraseMatch, ...],
) -> None:
    residue = SHAPE_RESIDUES.get(rule)
    if residue is not None:
        shapes[residue] = {
            offset
            for shape in matches
            for offset in range(shape.start, shape.start + len(shape.phrase))
        }


def _formulaic_findings(context: ScanText) -> Iterator[FindingDict]:
    visible = phrase_text(context.visible)
    code_as_words = phrase_text(context.code_as_words)
    shapes: dict[str, set[int]] = {}
    for rule in _FORMULAIC_RULES:
        matches = _formulaic_matches(rule, visible, code_as_words)
        _record_shapes(shapes, rule, matches)
        covered = shapes.get(rule, set())
        yield from (
            _finding(context, FindingMatch(rule, match, None))
            for match in matches if match.start not in covered
        )


def scan_slop_phrases(path: str, text: str, _config: Mapping[str, object]) -> list[FindingDict]:
    context = _scan_text(path, text)
    findings = _weighted_findings(context)
    findings.extend(_formulaic_findings(context))
    return findings
