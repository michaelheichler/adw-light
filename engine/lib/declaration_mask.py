from __future__ import annotations

import re
from functools import lru_cache

try:
    from . import language_index
    from .brace_functions import JAVASCRIPT_LANGUAGES, _masked_end
    from .language_policy import LanguageName
except ImportError:
    import language_index
    from brace_functions import JAVASCRIPT_LANGUAGES, _masked_end
    from language_policy import LanguageName

CSHARP = LanguageName("C#")
GO = LanguageName("Go")
LUA = LanguageName("Lua")
RUST = LanguageName("Rust")
HASH_COMMENT_LANGUAGES = frozenset(map(LanguageName, ("Ruby", "Shell", "Elixir", "PHP")))
NESTED_BLOCK_LANGUAGES = frozenset(map(LanguageName, ("Kotlin", "Scala", "Rust", "Swift")))
TEXT_BLOCK_LANGUAGES = frozenset(map(LanguageName, ("Kotlin", "Java", "Scala", "Swift")))


BLOCK_DELIMITERS = re.compile(r"/\*|\*/")
RUST_LIFETIME = re.compile(r"'[a-zA-Z_]\w*\b(?!')")


RUST_RAW = re.compile(r'r(#*)"')
CS_VERBATIM = re.compile(r'(?:\$@|@\$?)"(?:[^"]|"")*"')


def _block_end(text: str, start: int) -> int:
    depth = 1
    for marker in BLOCK_DELIMITERS.finditer(text, start + 2):
        depth += 1 if marker[0] == "/*" else -1
        if not depth:
            return marker.end()
    return len(text)


@lru_cache(maxsize=64)
def suffix_language(suffix: str) -> LanguageName:
    return language_index.resolve(suffix).language


def _literal_end(text: str, index: int, suffix: str) -> int | None:
    return _language_literal_end(text, index, suffix_language(suffix))


def _language_literal_end(text: str, index: int, language: LanguageName) -> int | None:
    if language == CSHARP and (literal := CS_VERBATIM.match(text, index)):
        return literal.end()
    if language == RUST and (literal := RUST_RAW.match(text, index)):
        closing = '"' + literal[1]
        end = text.find(closing, literal.end())
        return len(text) if end < 0 else end + len(closing)
    if language == RUST and RUST_LIFETIME.match(text, index):
        return None
    if language in NESTED_BLOCK_LANGUAGES and text.startswith("/*", index):
        return _block_end(text, index)
    hash_comment = language in HASH_COMMENT_LANGUAGES and text[index] == "#"
    if hash_comment or (language == LUA and text.startswith("--", index)):
        end = text.find("\n", index)
        return len(text) if end < 0 else end
    if language in TEXT_BLOCK_LANGUAGES and text.startswith('"""', index):
        end = text.find('"""', index + 3)
        return len(text) if end < 0 else end + 3
    end = _masked_end(text, index, language in JAVASCRIPT_LANGUAGES)
    if end is not None and text[index] in {'"', "'"}:
        newline = text.find("\n", index, end)
        if newline >= 0:
            end = newline
    return end


def declaration_view(text: str, suffix: str) -> str:
    language = suffix_language(suffix)
    code, index = list(text), 0
    while index < len(text):
        end = _language_literal_end(text, index, language)
        if end is None:
            index += 1
            continue
        start = index + (language == GO and text[index] == '"')
        code[start:end] = ["\n" if char == "\n" else " " for char in text[start:end]]
        index = end
    return "".join(code)
