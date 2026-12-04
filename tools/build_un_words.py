from __future__ import annotations

import gzip
import hashlib
import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree

SOURCE = {
    "name": "Open English WordNet",
    "edition": "2025-edition",
    "url": "https://github.com/globalwordnet/english-wordnet/releases/download/2025-edition/english-wordnet-2025.xml.gz",
    "sha256": "9ca6d1dcb75f822fdd66617f7d9da48142ace38dd544d6ad5e2feca1674ad3fe",
}
OVERRIDES = (
    {
        "word": "unset",
        "from": "verb_forms",
        "to": "adjectives",
        "reason": "R18 lists 'The flag is unset.' as a state that gives no passive_voice finding.",
    },
)
PREFIX = "un"
VERB = "v"
ADJECTIVE_TAGS = frozenset(("a", "s"))
VOWELS = frozenset("aeiou")
ARGUMENT_COUNT = 2
USAGE = "usage: build_un_words.py <english-wordnet-2025.xml.gz> <un_words.json>\n"


class Entry(NamedTuple):
    lemma: str
    part_of_speech: str
    forms: tuple[str, ...]


class UnWords(NamedTuple):
    adjectives: frozenset[str]
    verb_forms: frozenset[str]


def _is_un_word(word: str) -> bool:
    return word.startswith(PREFIX) and word.isascii() and word.isalpha()


def _entries(xml_bytes: bytes) -> Iterator[Entry]:
    for _, element in ElementTree.iterparse(io.BytesIO(xml_bytes)):
        if element.tag != "LexicalEntry":
            continue
        lemma = element.find("Lemma")
        if lemma is not None:
            forms = tuple(form.get("writtenForm", "").lower() for form in element.iter("Form"))
            yield Entry(lemma.get("writtenForm", "").lower(), lemma.get("partOfSpeech", ""), forms)
        element.clear()


def _regular_participles(verb: str) -> set[str]:
    participles = {verb, verb + "ed", verb + verb[-1] + "ed"}
    if verb.endswith("e"):
        participles.add(verb + "d")
    if verb.endswith("y") and verb[-2:-1] not in VOWELS:
        participles.add(verb[:-1] + "ied")
    return participles


def collect(xml_bytes: bytes) -> UnWords:
    verb_forms: set[str] = set()
    adjective_lemmas: set[str] = set()
    for entry in _entries(xml_bytes):
        if not _is_un_word(entry.lemma):
            continue
        if entry.part_of_speech == VERB:
            verb_forms |= _regular_participles(entry.lemma)
            verb_forms.update(form for form in entry.forms if _is_un_word(form))
        elif entry.part_of_speech in ADJECTIVE_TAGS:
            adjective_lemmas.add(entry.lemma)
    overridden = {override["word"] for override in OVERRIDES}
    verb_forms -= overridden
    adjectives = (adjective_lemmas - verb_forms) | overridden
    return UnWords(frozenset(adjectives), frozenset(verb_forms))


def dataset(words: UnWords) -> dict[str, object]:
    return {
        "source": SOURCE,
        "overrides": list(OVERRIDES),
        "adjectives": sorted(words.adjectives),
        "verb_forms": sorted(words.verb_forms),
    }


def build(source_path: Path, output_path: Path) -> int:
    packed = source_path.read_bytes()
    digest = hashlib.sha256(packed).hexdigest()
    if digest != SOURCE["sha256"]:
        sys.stderr.write(f"{source_path} has SHA-256 {digest}, expected {SOURCE['sha256']}\n")
        return 1
    words = collect(gzip.decompress(packed))
    rendered = json.dumps(dataset(words), indent=1, sort_keys=True)
    output_path.write_text(rendered + "\n", encoding="utf-8")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != ARGUMENT_COUNT:
        sys.stderr.write(USAGE)
        return 2
    return build(Path(argv[0]), Path(argv[1]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
