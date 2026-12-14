from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePath

_LICENSE_BASENAMES: frozenset[str] = frozenset({
    "license",
    "license.txt",
    "license.md",
    "copying",
    "copying.txt",
    "copying.md",
    "ofl",
    "ofl.txt",
    "ofl.md",
})


@dataclass(frozen=True, slots=True)
class CanonicalLicenseDigest:
    spdx_id: str
    variant: str
    source_url: str
    sha256: str


@dataclass(frozen=True, slots=True)
class _LicenseWindowSpec:
    end_marker: str
    start_pattern: re.Pattern[str]
    end_pattern: re.Pattern[str]
    min_end_offset: int
    max_raw_length: int
    digests: frozenset[str]


_GNU_GPL2_URL = "https://www.gnu.org/licenses/old-licenses/gpl-2.0.txt"
_SPDX_GPL2_URL = (
    "https://raw.githubusercontent.com/spdx/license-list-data/main/text/GPL-2.0-only.txt"
)
_SIL_OFL11_URL = "https://openfontlicense.org/documents/OFL.txt"
_SIL_OFL11_LEGACY_URL = "http://scripts.sil.org/OFL"
_SPDX_OFL11_URL = (
    "https://raw.githubusercontent.com/spdx/license-list-data/main/text/OFL-1.1.txt"
)

GPL2_FULL_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    CanonicalLicenseDigest(
        spdx_id="GPL-2.0-only",
        variant="gnu_official_current_full",
        source_url=_GNU_GPL2_URL,
        sha256="de124e5a899ae4074ebf5c0f790494178ab66d310606b86203d67a6f3ef45168",
    ),
)

GPL2_SPDX_FULL_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    CanonicalLicenseDigest(
        spdx_id="GPL-2.0-only",
        variant="spdx_canonical_full",
        source_url=_SPDX_GPL2_URL,
        sha256="f973475686c3343f82f1f6f535bca70713779fc4071deb8cbb326bae68f21986",
    ),
)

GPL2_TERMS_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    CanonicalLicenseDigest(
        spdx_id="GPL-2.0-only",
        variant="gnu_official_current_terms",
        source_url=_GNU_GPL2_URL,
        sha256="b87acd7bcbcbd09fe6629d18854119137a7c7812ff67c6b4815f65c8be6bbbec",
    ),
)

OFL11_NOTICE_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    CanonicalLicenseDigest(
        spdx_id="OFL-1.1",
        variant="sil_official_openfontlicense_notice_and_body",
        source_url=_SIL_OFL11_URL,
        sha256="b78167acd159f58d6c0adb7ee0c0e476e20911356aeab76c91babb227eef8b31",
    ),
    CanonicalLicenseDigest(
        spdx_id="OFL-1.1",
        variant="sil_official_scripts_http_notice_and_body",
        source_url=_SIL_OFL11_LEGACY_URL,
        sha256="d13c47302fbb16a4963614427d923224ed381e32fe65b92f3fb9222cbf19613b",
    ),
)

OFL11_DASHED_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    CanonicalLicenseDigest(
        spdx_id="OFL-1.1",
        variant="sil_official_dashed_body",
        source_url=_SIL_OFL11_URL,
        sha256="6f9807a7127177a76fae2209e11f4b90d01a50cbfdb3dfe5704c2dcb2c68a3d1",
    ),
)

OFL11_SPDX_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    CanonicalLicenseDigest(
        spdx_id="OFL-1.1",
        variant="spdx_canonical_body",
        source_url=_SPDX_OFL11_URL,
        sha256="40f693c6585940f1c5263617e2b8335451ee1279c0b399c8c3669b66fe7b2e55",
    ),
)

CANONICAL_LICENSE_DIGESTS: tuple[CanonicalLicenseDigest, ...] = (
    *GPL2_FULL_DIGESTS,
    *GPL2_SPDX_FULL_DIGESTS,
    *GPL2_TERMS_DIGESTS,
    *OFL11_NOTICE_DIGESTS,
    *OFL11_DASHED_DIGESTS,
    *OFL11_SPDX_DIGESTS,
)

_GPL2_GNU_START_RE = re.compile(
    r"(?m)^                    GNU GENERAL PUBLIC LICENSE[ \t]*\r?\n"
    r"                       Version 2, June 1991(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_GPL2_SPDX_START_RE = re.compile(
    r"(?m)^GNU GENERAL PUBLIC LICENSE[ \t]*\r?\n"
    r"Version 2, June 1991(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_GPL2_GNU_END_RE = re.compile(
    r"(?m)^Public License instead of this License\.(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_GPL2_SPDX_END_RE = re.compile(
    r"(?m)^signature of Ty Coon, 1 April 1989 Ty Coon, President of Vice"
    r"(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_GPL2_TERMS_END_RE = re.compile(
    r"(?m)^                     END OF TERMS AND CONDITIONS(?=[ \t]*(?:\r?\n|\r|\Z))"
)

_OFL11_NOTICE_START_RE = re.compile(
    r"(?m)^This Font Software is licensed under the SIL Open Font License, Version 1\.1\."
    r"(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_OFL11_DASHED_START_RE = re.compile(
    r"(?m)^-{59}[ \t]*\r?\n"
    r"SIL OPEN FONT LICENSE Version 1\.1 - 26 February 2007[ \t]*\r?\n"
    r"-{59}(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_OFL11_SPDX_START_RE = re.compile(
    r"(?m)^SIL OPEN FONT LICENSE[ \t]*\r?\n[ \t]*\r?\n"
    r"Version 1\.1 - 26 February 2007(?=[ \t]*(?:\r?\n|\r|\Z))"
)
_OFL11_END_RE = re.compile(
    r"OTHER DEALINGS IN THE FONT SOFTWARE\.(?=[ \t]*(?:\r?\n|\r|\Z))"
)


def _digest_set(entries: tuple[CanonicalLicenseDigest, ...]) -> frozenset[str]:
    return frozenset(entry.sha256 for entry in entries)


_LICENSE_SPECS: tuple[_LicenseWindowSpec, ...] = (
    _LicenseWindowSpec(
        end_marker="OTHER DEALINGS IN THE FONT SOFTWARE.",
        start_pattern=_OFL11_NOTICE_START_RE,
        end_pattern=_OFL11_END_RE,
        min_end_offset=4200,
        max_raw_length=4550,
        digests=_digest_set(OFL11_NOTICE_DIGESTS),
    ),
    _LicenseWindowSpec(
        end_marker="OTHER DEALINGS IN THE FONT SOFTWARE.",
        start_pattern=_OFL11_DASHED_START_RE,
        end_pattern=_OFL11_END_RE,
        min_end_offset=4050,
        max_raw_length=4380,
        digests=_digest_set(OFL11_DASHED_DIGESTS),
    ),
    _LicenseWindowSpec(
        end_marker="OTHER DEALINGS IN THE FONT SOFTWARE.",
        start_pattern=_OFL11_SPDX_START_RE,
        end_pattern=_OFL11_END_RE,
        min_end_offset=3900,
        max_raw_length=4200,
        digests=_digest_set(OFL11_SPDX_DIGESTS),
    ),
    _LicenseWindowSpec(
        end_marker="Public License instead of this License.",
        start_pattern=_GPL2_GNU_START_RE,
        end_pattern=_GPL2_GNU_END_RE,
        min_end_offset=17800,
        max_raw_length=18600,
        digests=_digest_set(GPL2_FULL_DIGESTS),
    ),
    _LicenseWindowSpec(
        end_marker="Ty Coon, President of Vice",
        start_pattern=_GPL2_SPDX_START_RE,
        end_pattern=_GPL2_SPDX_END_RE,
        min_end_offset=17150,
        max_raw_length=17800,
        digests=_digest_set(GPL2_SPDX_FULL_DIGESTS),
    ),
    _LicenseWindowSpec(
        end_marker="END OF TERMS AND CONDITIONS",
        start_pattern=_GPL2_GNU_START_RE,
        end_pattern=_GPL2_TERMS_END_RE,
        min_end_offset=15000,
        max_raw_length=15700,
        digests=_digest_set(GPL2_TERMS_DIGESTS),
    ),
)


def is_license_file_path(path: str) -> bool:
    return PurePath(path).name.lower() in _LICENSE_BASENAMES


def canonical_license_digest(segment: str) -> str:
    normalized_lines = (
        line.rstrip(" \t")
        for line in segment.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    )
    normalized_text = "\n".join(normalized_lines)
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()


def _has_overlapping_range(
    candidate_range: tuple[int, int],
    verified_ranges: list[tuple[int, int]],
) -> bool:
    candidate_start, candidate_end = candidate_range
    return any(
        candidate_start < verified_end and verified_start < candidate_end
        for verified_start, verified_end in verified_ranges
    )


def _verified_span(
    text: str,
    start_offset: int,
    window_limit: int,
    spec: _LicenseWindowSpec,
) -> tuple[int, int] | None:
    search_start = start_offset + spec.min_end_offset
    search_limit = min(window_limit, start_offset + spec.max_raw_length)
    if search_start >= search_limit:
        return None
    end_match = spec.end_pattern.search(text, search_start, search_limit)
    if end_match is None:
        return None
    end_offset = end_match.end()
    candidate_digest = canonical_license_digest(text[start_offset:end_offset])
    return (start_offset, end_offset) if candidate_digest in spec.digests else None


def _spec_ranges(
    text: str,
    spec: _LicenseWindowSpec,
    verified_ranges: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    if spec.end_marker not in text:
        return []
    start_offsets = [match.start() for match in spec.start_pattern.finditer(text)]
    matched_ranges: list[tuple[int, int]] = []
    text_length = len(text)
    for position, start_offset in enumerate(start_offsets):
        has_next = position + 1 < len(start_offsets)
        next_start = start_offsets[position + 1] if has_next else text_length
        verified = _verified_span(text, start_offset, next_start, spec)
        if verified is not None and not _has_overlapping_range(verified, verified_ranges):
            matched_ranges.append(verified)
    return matched_ranges


def canonical_license_ranges(path: str, text: str) -> tuple[tuple[int, int], ...]:
    if not is_license_file_path(path):
        return ()
    verified_ranges: list[tuple[int, int]] = []
    for spec in _LICENSE_SPECS:
        verified_ranges.extend(_spec_ranges(text, spec, verified_ranges))
    verified_ranges.sort()
    return tuple(verified_ranges)
