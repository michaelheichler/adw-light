from __future__ import annotations

import copy
from functools import cache
from pathlib import Path
from typing import NamedTuple

try:
    from . import config, language_index, prose_language
    from .catalog_actions import notice_text
except ImportError:
    import config
    import language_index
    import prose_language
    from catalog_actions import notice_text

MAX_CWD_CHARS = 4096
MAX_VALUE_STRING_CHARS = 4096
MAX_LIST_ITEMS = 512
MAX_MAPPING_ITEMS = 512

EDITABLE_KEYS = (
    *config.GATE_FAMILIES,
    "max_rows",
    "list_item_cap",
    "prose_colon_limit",
    "adw_model",
    "exempt_paths",
    config.CONTRACT_STRINGS_KEY,
    "exempt_families",
    "baseline",
    "gates",
    "rule_gates",
    "kill_switches",
    "data_boundary",
    *config.OWNER_KEYS,
)
EDITABLE_KEY_SET = frozenset(EDITABLE_KEYS)
LEGACY_FAMILY_KEYS = frozenset(config.GATE_FAMILIES)
KNOWN_RULES = frozenset(config.DEFAULTS["rule_gates"]) | frozenset(config.ALWAYS_BLOCKING_RULES)
BASELINE_MODES = frozenset({"git", "report", "none"})
PROTECTED_POLICY_KEYS = frozenset({
    "state_root",
    "ledger_root",
    "protected_paths_authorized",
})
THRESHOLD_KEYS = ("max_rows", "list_item_cap", "prose_colon_limit")
MAPPING_MERGE_KEYS = frozenset({
    "gates", "rule_gates", "kill_switches", "exempt_families", "data_boundary",
})
OWNER_LIST_KEYS = ("fixture_paths", "scratch_roots", "human_authors")
MISSING = object()


class ConfigureError(ValueError):

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LoadedPolicy(NamedTuple):
    values: dict[str, object]
    dropped: dict[str, str]


def bounded_text(value: object, field: str, limit: int = MAX_VALUE_STRING_CHARS) -> str:
    if type(value) is not str:
        raise ConfigureError("invalid_value", notice_text("config_not_string", field=field))
    if not value or len(value) > limit:
        message = notice_text("config_bad_length", field=field, limit=limit)
        raise ConfigureError("invalid_value", message)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ConfigureError("invalid_value", notice_text("config_control_char", field=field))
    return value


def mapping(value: object, field: str) -> dict[str, object]:
    if type(value) is not dict:
        raise ConfigureError("invalid_value", notice_text("config_not_object", field=field))
    if len(value) > MAX_MAPPING_ITEMS:
        raise ConfigureError("invalid_value", notice_text("config_too_many", field=field))
    result: dict[str, object] = {}
    for key, item in value.items():
        if type(key) is not str:
            raise ConfigureError("invalid_value", notice_text("config_non_string_key", field=field))
        bounded_text(key, f"{field} key")
        result[key] = item
    return result


def string_list(value: object, field: str) -> list[str]:
    if type(value) is not list or len(value) > MAX_LIST_ITEMS:
        raise ConfigureError("invalid_value", notice_text("config_not_list", field=field))
    return [bounded_text(item, f"{field} entry") for item in value]


def _family_booleans(values: dict[str, object], field: str) -> None:
    for family in LEGACY_FAMILY_KEYS:
        if family in values and type(values[family]) is not bool:
            message = notice_text("config_not_boolean", field=f"{field}.{family}")
            raise ConfigureError("invalid_value", message)


def _thresholds(fields: dict[str, object]) -> None:
    for key in THRESHOLD_KEYS:
        if key not in fields:
            continue
        value = fields[key]
        minimum = 0 if key == "prose_colon_limit" else 1
        if type(value) is not int or not minimum <= value <= 10000:
            message = notice_text("config_threshold", key=key, minimum=minimum)
            raise ConfigureError("invalid_value", message)


def _judge_model(fields: dict[str, object]) -> None:
    if "adw_model" not in fields:
        return
    model = fields["adw_model"]
    if type(model) is not str or len(model) > 256 or any(ord(char) < 32 or ord(char) == 127 for char in model):
        raise ConfigureError("invalid_value", notice_text("config_bad_model"))


def _editable_keys(fields: dict[str, object]) -> None:
    for key in fields:
        if key in PROTECTED_POLICY_KEYS:
            raise ConfigureError("protected_field", notice_text("config_protected_key", key=key))
        if key not in EDITABLE_KEY_SET and key != "checks":
            raise ConfigureError("unknown_field", notice_text("config_unknown_key", key=key))


def _checks(fields: dict[str, object]) -> None:
    if "checks" not in fields:
        return
    checks = mapping(fields["checks"], "values.checks")
    if set(checks) - LEGACY_FAMILY_KEYS:
        raise ConfigureError("unknown_field", notice_text("config_unknown_check_family"))
    _family_booleans(checks, "values.checks")
    fields["checks"] = checks


def _baseline(fields: dict[str, object]) -> None:
    if "baseline" not in fields:
        return
    if bounded_text(fields["baseline"], "values.baseline", 32) not in BASELINE_MODES:
        raise ConfigureError("invalid_value", notice_text("config_baseline"))


def _gates(fields: dict[str, object]) -> None:
    if "gates" not in fields:
        return
    gates = mapping(fields["gates"], "values.gates")
    if set(gates) - set(config.GATE_FAMILIES):
        raise ConfigureError("unknown_field", notice_text("config_unknown_gate_family"))
    if any(type(state) is not str or state not in config.GATE_STATES for state in gates.values()):
        raise ConfigureError("invalid_value", notice_text("config_gate_value"))
    fields["gates"] = gates


def _kill_switches(fields: dict[str, object]) -> None:
    if "kill_switches" not in fields:
        return
    switches = mapping(fields["kill_switches"], "values.kill_switches")
    if set(switches) - set(config.GATE_FAMILIES):
        raise ConfigureError("unknown_field", notice_text("config_kill_family"))
    if any(type(enabled) is not bool for enabled in switches.values()):
        raise ConfigureError("invalid_value", notice_text("config_kill_value"))
    fields["kill_switches"] = switches


def _rule_gates(fields: dict[str, object]) -> None:
    if "rule_gates" not in fields:
        return
    rule_gates = {
        rule: state for rule, state in mapping(fields["rule_gates"], "values.rule_gates").items()
        if rule not in config.RETIRED_RULES
    }
    if set(rule_gates) - KNOWN_RULES:
        raise ConfigureError("unknown_field", notice_text("config_unknown_rule"))
    for rule, state in rule_gates.items():
        _rule_gate_value(rule, state)
    fields["rule_gates"] = rule_gates


def _rule_gate_state(rule: str, state: object) -> None:
    if rule in config.ALWAYS_BLOCKING_RULES and state != "enforce":
        raise ConfigureError("protected_rule", notice_text("config_locked_rule", rule=rule))
    if type(state) is not str or state not in config.RULE_GATE_STATES:
        raise ConfigureError("invalid_value", notice_text("config_rule_gate_value"))


def _rule_gate_value(rule: str, value: object) -> None:
    if type(value) is not dict:
        _rule_gate_state(rule, value)
        return
    if not value:
        raise ConfigureError("invalid_value", notice_text("config_rule_gate_empty"))
    allowed = set(config.SURFACES) | {config.SURFACE_ALL}
    for surface, state in value.items():
        if type(surface) is not str or surface not in allowed:
            raise ConfigureError("invalid_value", notice_text("config_rule_gate_surface"))
        _rule_gate_state(rule, state)


def _exempt_families(fields: dict[str, object]) -> None:
    if "exempt_families" not in fields:
        return
    exemptions = mapping(fields["exempt_families"], "values.exempt_families")
    for pattern, families in exemptions.items():
        family_list = string_list(families, f"values.exempt_families.{pattern}")
        if set(family_list) - set(config.GATE_FAMILIES):
            raise ConfigureError("unknown_field", notice_text("config_exempt_family"))
        exemptions[pattern] = family_list
    fields["exempt_families"] = exemptions


def _data_boundary(fields: dict[str, object]) -> None:
    if "data_boundary" not in fields:
        return
    boundary = mapping(fields["data_boundary"], "values.data_boundary")
    if set(boundary) - {"enabled"}:
        raise ConfigureError("unknown_field", notice_text("config_boundary_field"))
    if "enabled" in boundary and type(boundary["enabled"]) is not bool:
        raise ConfigureError("invalid_value", notice_text("config_boundary_enabled"))
    fields["data_boundary"] = boundary


@cache
def linguist_names() -> frozenset[str]:
    index = language_index.load_index(language_index.INDEX_PATH)
    tables = (index.extensions, index.filenames, index.interpreters)
    rows = (candidates for table in tables for candidates in table.values())
    listed = {candidate.language for candidates in rows for candidate in candidates}
    return frozenset(listed | set(index.defaults.values()) | set(index.grammars))


def _language_overrides(fields: dict[str, object]) -> None:
    if "language_overrides" not in fields:
        return
    overrides = mapping(fields["language_overrides"], "values.language_overrides")
    names = linguist_names()
    for pattern, language in overrides.items():
        if type(language) is not str or language not in names:
            message = notice_text("config_override_language", pattern=pattern)
            raise ConfigureError("invalid_value", message)
    fields["language_overrides"] = overrides


def _owner_lists(fields: dict[str, object]) -> None:
    for key in OWNER_LIST_KEYS:
        if key in fields:
            fields[key] = string_list(fields[key], f"values.{key}")
    if "scratch_roots" in fields:
        _expandable_roots(fields["scratch_roots"])


def _expandable_roots(roots: object) -> None:
    for root in roots if type(roots) is list else ():
        try:
            Path(root).expanduser()
        except RuntimeError as error:
            message = notice_text("config_scratch_root", root=root)
            raise ConfigureError("invalid_value", message) from error


def _prose_language_list(fields: dict[str, object]) -> None:
    if "prose_languages" not in fields:
        return
    listed = string_list(fields["prose_languages"], "values.prose_languages")
    if set(listed) - set(prose_language.LANGUAGES) or len(set(listed)) != len(listed):
        raise ConfigureError("invalid_value", notice_text("config_prose_list"))
    fields["prose_languages"] = listed


_OWNER_VALIDATORS = (_language_overrides, _owner_lists, _prose_language_list)
_VALIDATORS = (
    _checks, _thresholds, _judge_model, _baseline,
    _gates, _kill_switches, _rule_gates, _exempt_families, _data_boundary,
    *_OWNER_VALIDATORS,
)


def validate_policy_values(values: object) -> dict[str, object]:
    fields = {key: value for key, value in mapping(values, "values").items() if key not in config.RETIRED_SETTINGS}
    _editable_keys(fields)
    _family_booleans(fields, "values")
    for validator in _VALIDATORS:
        validator(fields)
    for key in ("exempt_paths", config.CONTRACT_STRINGS_KEY):
        if key in fields:
            fields[key] = string_list(fields[key], f"values.{key}")
    return fields


def validate_tests_policy(value: object) -> dict[str, object]:
    if type(value) is not str or value not in config.TESTS_POLICIES:
        raise ConfigureError("invalid_value", notice_text("config_tests_policy"))
    return {"tests": value}


def validate_prose_languages(text: str) -> dict[str, object]:
    listed = [part.strip() for part in text.split(",")]
    if set(listed) - set(prose_language.LANGUAGES) or len(set(listed)) != len(listed):
        raise ConfigureError("invalid_value", notice_text("config_prose_argument"))
    return {"prose_languages": [language for language in prose_language.LANGUAGES if language in listed]}


def _family_filtered(value: object) -> object:
    if type(value) is not dict:
        return copy.deepcopy(value)
    return {family: item for family, item in value.items() if family in LEGACY_FAMILY_KEYS}


def _rule_filtered(value: object) -> object:
    if type(value) is not dict:
        return copy.deepcopy(value)
    return {rule: item for rule, item in value.items() if rule in KNOWN_RULES}


def _boundary_filtered(value: object) -> object:
    if type(value) is not dict:
        return copy.deepcopy(value)
    return {"enabled": value["enabled"]} if "enabled" in value else {}


def _exemption_filtered(value: object) -> object:
    if type(value) is not dict:
        return copy.deepcopy(value)
    filtered: dict[str, object] = {}
    for pattern, families in value.items():
        if type(families) is list:
            filtered[pattern] = [family for family in families if family in LEGACY_FAMILY_KEYS]
        else:
            filtered[pattern] = copy.deepcopy(families)
    return filtered


_PROJECTORS = {
    "gates": _family_filtered,
    "kill_switches": _family_filtered,
    "rule_gates": _rule_filtered,
    "data_boundary": _boundary_filtered,
    "exempt_families": _exemption_filtered,
}


def _source_fields(settings: object) -> dict[str, object]:
    fields = config.exact_string_dict(settings) if hasattr(config, "exact_string_dict") else {}
    if not fields and type(settings) is dict:
        fields = {key: value for key, value in settings.items() if type(key) is str}
    return fields


def known_values(settings: object) -> dict[str, object]:
    fields = _source_fields(settings)
    result: dict[str, object] = {}
    for key in EDITABLE_KEYS:
        if key not in fields:
            continue
        projector = _PROJECTORS.get(key)
        result[key] = projector(fields[key]) if projector else copy.deepcopy(fields[key])
    return validate_policy_values(result)


def owner_key_errors(values: dict[str, object]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for key in config.OWNER_KEYS:
        if key not in values:
            continue
        try:
            for validator in _OWNER_VALIDATORS:
                validator({key: copy.deepcopy(values[key])})
        except ConfigureError as error:
            errors[key] = str(error)
    return errors


def owner_value(key: str, value: object) -> object:
    if key not in config.OWNER_KEYS:
        raise ConfigureError("unknown_field", notice_text("config_owner_key", key=key))
    fields = {key: copy.deepcopy(value)}
    for validator in _OWNER_VALIDATORS:
        validator(fields)
    return fields[key]


def try_loaded_values(settings: object) -> LoadedPolicy:
    fields = _source_fields(settings)
    try:
        return LoadedPolicy(known_values(fields), {})
    except ConfigureError:
        dropped = owner_key_errors(fields)
    kept = {key: value for key, value in fields.items() if key not in dropped}
    return LoadedPolicy(known_values(kept), dropped)


def _merged_mapping(previous: object, value: object) -> dict[str, object]:
    entry = dict(previous) if type(previous) is dict else {}
    entry.update(copy.deepcopy(value))
    return entry


def _apply_legacy_family(merged: dict, checks: dict, item: tuple[str, object]) -> None:
    key, value = item
    if key in merged or type(merged.get("checks")) is not dict:
        merged[key] = value
        return
    checks[key] = value
    merged["checks"] = checks


def _merge_checks(merged: dict, checks: dict, item: tuple[str, object]) -> None:
    checks.update(copy.deepcopy(item[1]))
    merged["checks"] = checks


def _merge_mapping_key(merged: dict, _checks: dict, item: tuple[str, object]) -> None:
    key, value = item
    merged[key] = _merged_mapping(merged.get(key), value)


def _merge_plain(merged: dict, _checks: dict, item: tuple[str, object]) -> None:
    key, value = item
    merged[key] = copy.deepcopy(value)


def _merge_handler(key: str):
    if key == "checks":
        return _merge_checks
    if key in LEGACY_FAMILY_KEYS:
        return _apply_legacy_family
    if key in MAPPING_MERGE_KEYS:
        return _merge_mapping_key
    return _merge_plain


def merge_values(current: dict[str, object], values: dict[str, object]) -> dict[str, object]:
    merged = copy.deepcopy(current)
    existing = merged.get("checks")
    checks = dict(existing) if type(existing) is dict else {}
    for item in values.items():
        _merge_handler(item[0])(merged, checks, item)
    return merged
