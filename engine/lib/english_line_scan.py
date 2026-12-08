from __future__ import annotations

try:
    from .catalog_actions import action_text
    from .comment_rules import READABILITY_RULES
    from .findings import finding_row
    from .markup import _strip_inline_code
    from .scan_lines import _SourceLine
    from .slop_phrase import (
        EnglishRule,
        PhraseFamily,
        _temporal_day,
        phrase_family_matches,
        phrase_text,
    )
except ImportError:
    from catalog_actions import action_text
    from comment_rules import READABILITY_RULES
    from findings import finding_row
    from markup import _strip_inline_code
    from scan_lines import _SourceLine
    from slop_phrase import (
        EnglishRule,
        PhraseFamily,
        _temporal_day,
        phrase_family_matches,
        phrase_text,
    )


ENGLISH_RULES = (
    EnglishRule(PhraseFamily.compile(r"\bsmoking gun\b"), "dead_metaphor", action_text("dead_metaphor")),
    EnglishRule(PhraseFamily.compile(r"\bat the end of the day\b", literal=_temporal_day), "filler", action_text("filler")),
    EnglishRule(PhraseFamily.compile(r"\b(it'?s worth noting|it'?s important to note|it should be noted)\b"), "throat_clearing", action_text("throat_clearing")),
    EnglishRule(PhraseFamily.compile(r"\bneedless to say\b"), "filler", action_text("filler", "needless_to_say")),
    EnglishRule(PhraseFamily.compile(r"\bin today'?s (fast-paced|digital|modern|ever-changing)\b"), "filler_opener", action_text("filler_opener")),
    EnglishRule(PhraseFamily.compile(r"\bdelve into\b"), "ai_tell", action_text("ai_tell")),
    EnglishRule(PhraseFamily.compile(r"\b(tapestry|rich tapestry)\b"), "dead_metaphor", action_text("dead_metaphor", "tapestry")),
    EnglishRule(PhraseFamily.compile(r"\b(a )?testament to\b"), "inflated_diction", action_text("inflated_diction")),
    EnglishRule(PhraseFamily.compile(r"\bnavigat(e|ing) the (complexities|landscape|challenges)\b"), "dead_metaphor", action_text("dead_metaphor", "navigate")),
    EnglishRule(PhraseFamily.compile(r"\butili[sz](?:e|es|ed|ing|ation|ations)\b"), "utilize", action_text("utilize")),
    EnglishRule(PhraseFamily.compile(r"\bleverag(e|es|ed|ing)\b"), "inflated_diction", action_text("inflated_diction", "leverage")),
    EnglishRule(PhraseFamily.compile(r"\bin order to\b"), "wordiness", action_text("wordiness")),
    EnglishRule(
        PhraseFamily.compile(r"\bdue to the fact that\b"), "wordiness",
        action_text("wordiness", "due_to"),
    ),
    EnglishRule(PhraseFamily.compile(r"\b(a )?(wide )?(variety|plethora|myriad) of\b"), "vague_quantity", action_text("vague_quantity")),
    EnglishRule(PhraseFamily.compile(r"\bThere (is|are)\s+\w[\w\s,]{0,40}?\s+that\b"), "expletive_there", action_text("expletive_there")),
    EnglishRule(PhraseFamily.compile(r"\b(very|really|quite|extremely)\s+\w+"), "empty_intensifier", action_text("empty_intensifier")),
    EnglishRule(PhraseFamily.compile(r"\bgame[- ]chang(er|ing)\b"), "dead_metaphor", action_text("dead_metaphor", "game_changer")),
) + READABILITY_RULES


def _scan_english(source_line: _SourceLine, scan_line: str) -> list[dict]:
    rows = []
    if source_line.text.lstrip().startswith(">"):
        return rows
    scan_line = phrase_text(_strip_inline_code(scan_line))
    for family, rule, action in ENGLISH_RULES:
        found = next(phrase_family_matches(family.patterns, scan_line, family.literal), None)
        if found:
            rows.append(finding_row(
                "english",
                rule,
                source_line.number,
                "Plain English rule in " + source_line.path,
                source_line.text,
                action,
                match=scan_line[found.start():found.end()],
            ))
    return rows
