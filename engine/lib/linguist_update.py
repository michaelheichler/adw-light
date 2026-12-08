from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from contextlib import closing
from http import HTTPStatus
from http.client import HTTPException, HTTPSConnection
from importlib import import_module
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from . import language_index, linguist_index_build
except ImportError:
    import language_index
    import linguist_index_build

RELEASE_URL = "https://api.github.com/repos/github-linguist/linguist/releases/latest"
SOURCE_URL = "https://raw.githubusercontent.com/github-linguist/linguist/{tag}/lib/linguist/{name}"
USER_AGENT = "adw-lite-linguist-check"
DOWNLOAD_SCHEME = "https"
DOWNLOAD_HOSTS = frozenset({"api.github.com", "raw.githubusercontent.com"})
STAMP_NAME = "checked.stamp"
CHECK_SECONDS = 24 * 60 * 60
RELEASE_SECONDS = 10.0
SOURCE_SECONDS = 30.0
RELEASE_BYTE_CAP = 1024 * 1024
SOURCE_BYTE_CAP = 4 * 1024 * 1024
TAG_CHAR_CAP = 32
TAG_RE = re.compile(r"v\d{1,4}(?:\.\d{1,4}){1,3}")
PACK = "tree_sitter_language_pack"
MANIFEST_KEY = "grammars_sha256"
COMMIT_KEY = "linguist_commit"
SOURCE_NAMES = (linguist_index_build.LANGUAGES_INPUT, linguist_index_build.HEURISTICS_INPUT)
LIST_FIELDS = ("extensions", "filenames", "interpreters", "aliases")


class LinguistUpdateError(Exception):
    pass


def stamp_path(cache: Path) -> Path:
    return cache / STAMP_NAME


def update_due(stamp: Path, now: float) -> bool:
    try:
        checked_at = stamp.stat().st_mtime
    except OSError:
        return True
    return not is_recent_check(checked_at, now)


def is_recent_check(checked_at: float, now: float) -> bool:
    return checked_at <= now < checked_at + CHECK_SECONDS


def try_mark_checked(stamp: Path, now: float) -> None:
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    os.utime(stamp, (now, now))


def try_download(url: str, timeout: float, byte_cap: int) -> bytes:
    address = urlsplit(url)
    host = address.hostname or ""
    if address.scheme != DOWNLOAD_SCHEME or host not in DOWNLOAD_HOSTS:
        raise LinguistUpdateError(f"{url} is not an allowed download address")
    try:
        with closing(HTTPSConnection(host, timeout=timeout)) as connection:
            connection.request("GET", address.path, headers={"User-Agent": USER_AGENT})
            response = connection.getresponse()
            status, body = response.status, response.read(byte_cap + 1)
    except (OSError, HTTPException) as error:
        raise LinguistUpdateError(f"download of {url} failed: {error!r}") from error
    if status != HTTPStatus.OK:
        raise LinguistUpdateError(f"download of {url} answered with status {status}")
    if len(body) > byte_cap:
        raise LinguistUpdateError(f"download of {url} is larger than {byte_cap} bytes")
    return body


def try_latest_release(timeout: float) -> str:
    body = try_download(RELEASE_URL, timeout, RELEASE_BYTE_CAP)
    try:
        release = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise LinguistUpdateError("the release reply is not JSON") from error
    tag = release.get("tag_name") if isinstance(release, dict) else None
    if not (isinstance(tag, str) and len(tag) <= TAG_CHAR_CAP and TAG_RE.fullmatch(tag)):
        raise LinguistUpdateError("the release reply holds no valid tag")
    return tag


def try_refresh_index(cache: Path, grammar_names: frozenset[str]) -> Path | None:
    tag = try_latest_release(RELEASE_SECONDS)
    manifest = manifest_fingerprint(grammar_names)
    if is_built_from(cache, tag, manifest):
        return None
    document = try_release_index(tag, grammar_names)
    document["header"][MANIFEST_KEY] = manifest
    return try_stage_index(cache, linguist_index_build.deterministic_json(document))


def manifest_fingerprint(grammar_names: frozenset[str]) -> str:
    return hashlib.sha256("\n".join(sorted(grammar_names)).encode("utf-8")).hexdigest()


def is_built_from(cache: Path, tag: str, manifest: str) -> bool:
    built = {COMMIT_KEY: tag, MANIFEST_KEY: manifest}
    names = (language_index.STAGED_INDEX_NAME, language_index.ACTIVE_INDEX_NAME)
    return any(index_header(cache / name) == built for name in names)


def index_header(path: Path) -> dict[str, object]:
    try:
        document = json.loads(language_index.try_read_index(path))
    except (language_index.IndexUnavailableError, ValueError, RecursionError):
        document = {}
    header = document.get("header") if isinstance(document, dict) else None
    fields = header if isinstance(header, dict) else {}
    return {key: fields.get(key) for key in (COMMIT_KEY, MANIFEST_KEY)}


def try_release_index(tag: str, grammar_names: frozenset[str]) -> dict[str, Any]:
    sources = {
        name: try_download(SOURCE_URL.format(tag=tag, name=name), SOURCE_SECONDS, SOURCE_BYTE_CAP)
        for name in SOURCE_NAMES
    }
    languages, heuristics = (try_load_yaml(sources[name]) for name in SOURCE_NAMES)
    if not (is_language_table(languages) and is_heuristics_table(heuristics)):
        raise LinguistUpdateError(f"the Linguist data of {tag} has an unknown shape")
    pins = {
        COMMIT_KEY: tag,
        "inputs": {name: hashlib.sha256(body).hexdigest() for name, body in sources.items()},
    }
    try:
        return linguist_index_build.try_index_document(languages, heuristics, pins, grammar_names)
    except linguist_index_build.IndexBuildError as error:
        raise LinguistUpdateError(str(error)) from error


def try_load_yaml(body: bytes) -> Any:
    try:
        yaml = import_module("yaml")
    except ImportError as error:
        raise LinguistUpdateError("PyYAML is not installed in the setup environment") from error
    try:
        return yaml.safe_load(body.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError, RecursionError) as error:
        raise LinguistUpdateError("the Linguist data is not valid YAML") from error


def is_language_table(languages: object) -> bool:
    return isinstance(languages, dict) and all(
        isinstance(name, str) and isinstance(entry, dict)
        and all(is_text_list(entry.get(field, [])) for field in LIST_FIELDS)
        for name, entry in languages.items()
    )


def is_heuristics_table(heuristics: object) -> bool:
    blocks = heuristics.get("disambiguations", []) if isinstance(heuristics, dict) else None
    return isinstance(blocks, list) and all(
        isinstance(block, dict) and is_text_list(block.get("extensions", []))
        and is_rule_list(block.get("rules", []))
        for block in blocks
    )


def is_rule_list(rules: object) -> bool:
    return isinstance(rules, list) and all(
        isinstance(rule, dict) and "language" in rule for rule in rules
    )


def is_text_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def try_stage_index(cache: Path, index_text: str) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    staged_index = cache / language_index.STAGED_INDEX_NAME
    draft = staged_index.with_name(f".{staged_index.name}.{os.getpid()}")
    try:
        draft.write_text(index_text, encoding="utf-8")
        language_index.try_usable_index(draft)
        draft.replace(staged_index)
    except language_index.IndexUnavailableError as error:
        problem = error.problem
        raise LinguistUpdateError(f"the rebuilt index failed validation ({problem})") from error
    finally:
        draft.unlink(missing_ok=True)
    return staged_index


def try_manifest_names() -> frozenset[str]:
    try:
        return frozenset(import_module(PACK).manifest_languages())
    except (ImportError, AttributeError) as error:
        raise LinguistUpdateError("the grammar pack has no manifest") from error


def main(argv: list[str]) -> int:
    match argv:
        case [cache_text, site]:
            sys.path.append(site)
            exit_code = refresh(Path(cache_text))
        case _:
            sys.stderr.write("usage: linguist_env.py CACHE SITE\n")
            exit_code = 2
    return exit_code


def refresh(cache: Path) -> int:
    try:
        staged_index = try_refresh_index(cache, try_manifest_names())
    except (LinguistUpdateError, OSError) as error:
        sys.stderr.write(f"ADW Lite kept the current language index: {error}\n")
        return 1
    outcome = "no newer Linguist release" if staged_index is None else f"staged {staged_index}"
    sys.stderr.write(f"ADW Lite Linguist check: {outcome}\n")
    return 0
