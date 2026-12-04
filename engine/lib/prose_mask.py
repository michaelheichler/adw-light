from __future__ import annotations

try:
    from . import language_index
    from .language_policy import LanguageName
    from .markup import RegionKind, _mask_markup, extract_regions, render_regions
except ImportError:
    import language_index
    from language_policy import LanguageName
    from markup import RegionKind, _mask_markup, extract_regions, render_regions

TAG_MARKUP_LANGUAGES = frozenset(
    map(LanguageName, ("HTML", "XML", "SVG", "Vue", "Svelte"))
)


def is_tag_markup(path: str) -> bool:
    return language_index.resolve(path).language in TAG_MARKUP_LANGUAGES


def prose_source(path: str, text: str) -> str:
    regions = extract_regions(path, text)
    if is_tag_markup(path):
        return render_regions(text, regions, {RegionKind.VISIBLE_PROSE})
    return _mask_markup(path, text)
