"""The household settings an admin can change at runtime, declared once.

Each entry says how a setting's stored string is read (`parse`) and what the
settings API accepts for it (`validate`). `app.config` builds
`APP_SETTINGS_KEYS` and its `resolve_*` helpers from this table, and
`app.api.settings` builds its request model and response from it, so adding a
setting means one entry here plus its `.env` default on `app.config.Settings`
(tests/test_app_settings.py checks that the two defaults agree).

Values are stored as strings in `app_settings` and in the environment:
"true"/"false" for switches, a plain integer for numbers, a comma-separated
list for priorities.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Kind = Literal["bool", "int", "enum", "priority", "str"]

MAX_PADDING_SECONDS = 6 * 60 * 60
MAX_ORIGINAL_RETENTION_DAYS = 3650

GUIDE_PROVIDERS = ("xmltv", "schedules_direct", "hdhomerun_cloud")
DVR_SERVERS = ("builtin", "hdhomerun")
COMSKIP_MODES = ("all", "none", "per_rule")
COMMERCIAL_CUT_MODES = ("none", "all", "per_rule")

_ON = ("true", "1", "yes", "on")
_OFF = ("false", "0", "no", "off")


@dataclass(frozen=True)
class AppSetting:
    key: str
    kind: Kind
    # The default as it is stored, e.g. "240" or "true"; the same value as the
    # matching `app.config.Settings` field.
    default: str
    # enum: the allowed values. priority: every name, in default order.
    choices: tuple[str, ...] = ()
    # int: the accepted range. A stored value outside it is clamped.
    min: int = 0
    max: int | None = None
    # int: whether GET /api/settings sends it as a string. The web UI's
    # `AppSettings` type has always read these two as strings.
    api_as_string: bool = False
    # What `validate` calls an int in its error message.
    unit: str = ""


APP_SETTINGS: tuple[AppSetting, ...] = (
    AppSetting("timezone", "str", "UTC"),
    AppSetting("allow_self_signup", "bool", "false"),
    AppSetting("guide_provider_priority", "priority", ",".join(GUIDE_PROVIDERS), choices=GUIDE_PROVIDERS),
    AppSetting("dvr_server_priority", "priority", ",".join(DVR_SERVERS), choices=DVR_SERVERS),
    AppSetting("sports_extension_enabled", "bool", "false"),
    AppSetting("sports_extension_max_minutes", "int", "240", api_as_string=True, unit="minutes"),
    AppSetting("comskip_mode", "enum", "all", choices=COMSKIP_MODES),
    AppSetting("commercial_cut_mode", "enum", "none", choices=COMMERCIAL_CUT_MODES),
    AppSetting("commercial_cut_risk_acknowledged", "bool", "false"),
    AppSetting(
        "recording_original_retention_days",
        "int",
        "0",
        max=MAX_ORIGINAL_RETENTION_DAYS,
        api_as_string=True,
        unit="days",
    ),
    AppSetting("discovery_enabled", "bool", "false"),
    AppSetting("poster_backfill_enabled", "bool", "true"),
    AppSetting("sports_autorecord_enabled", "bool", "false"),
    AppSetting("sports_autorecord_top25_enabled", "bool", "false"),
    AppSetting("hdhomerun_free_series_workaround_enabled", "bool", "false"),
    AppSetting("default_start_padding_seconds", "int", "0", max=MAX_PADDING_SECONDS, unit="seconds"),
    AppSetting("default_end_padding_seconds", "int", "0", max=MAX_PADDING_SECONDS, unit="seconds"),
)

BY_KEY: dict[str, AppSetting] = {setting.key: setting for setting in APP_SETTINGS}


def is_on(value: Any) -> bool:
    """Whether a switch's value, as stored or as set in the environment, means on."""
    return str(value).strip().lower() in _ON


def _parse_int(raw: Any) -> int | None:
    """`raw` as a whole number, or None if it isn't one. JSON booleans are not numbers."""
    if isinstance(raw, bool):
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def _priority_items(raw: Any) -> list[str]:
    return [item.strip() for item in str(raw).split(",") if item.strip()]


def _full_priority(items: list[str], choices: tuple[str, ...]) -> tuple[str, ...]:
    """The known names in `items`, first occurrence first, then the rest of `choices`."""
    ordered: list[str] = []
    for item in items:
        if item in choices and item not in ordered:
            ordered.append(item)
    return tuple(ordered + [name for name in choices if name not in ordered])


def parse(setting: AppSetting, raw: Any) -> bool | int | str | tuple[str, ...]:
    """A stored value read as its kind. Never raises: anything unusable falls
    back to the default, numbers are clamped into range, and a priority list
    drops unknown names and appends the ones it leaves out."""
    if setting.kind == "bool":
        return is_on(raw)
    if setting.kind == "int":
        number = _parse_int(raw)
        if number is None:
            number = int(setting.default)
        number = max(setting.min, number)
        return number if setting.max is None else min(number, setting.max)
    if setting.kind == "enum":
        value = str(raw).strip().lower()
        return value if value in setting.choices else setting.default
    if setting.kind == "priority":
        return _full_priority(_priority_items(raw), setting.choices)
    return str(raw)


def validate(setting: AppSetting, value: Any) -> str | None:
    """What the settings API stores for `value`: its canonical string, or None
    (for null or "") to clear the override. Raises ValueError, which pydantic
    turns into a 422, for anything `parse` would have to fall back on."""
    if value is None or value == "":
        return None
    if setting.kind == "bool":
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, str) and value.strip().lower() in _ON:
            return "true"
        if isinstance(value, str) and value.strip().lower() in _OFF:
            return "false"
        raise ValueError("must be true or false")
    if setting.kind == "int":
        number = _parse_int(value) if isinstance(value, int | str) else None
        if number is None:
            raise ValueError(f"must be a whole number of {setting.unit}")
        if number < setting.min or (setting.max is not None and number > setting.max):
            upper = "" if setting.max is None else f" and at most {setting.max}"
            raise ValueError(f"must be at least {setting.min}{upper}")
        return str(number)
    if not isinstance(value, str):
        raise ValueError("must be a string")
    if setting.kind == "enum":
        choice = value.strip().lower()
        if choice not in setting.choices:
            raise ValueError(f"must be one of: {', '.join(setting.choices)}")
        return choice
    if setting.kind == "priority":
        items = _priority_items(value)
        if any(item not in setting.choices for item in items) or len(set(items)) != len(items):
            raise ValueError(f"must be a comma-separated list of distinct names from: {', '.join(setting.choices)}")
        return ",".join(_full_priority(items, setting.choices))
    return value


def resolve(key: str, raw: Any = None) -> bool | int | str | tuple[str, ...]:
    """The current value of setting `key` (or of `raw`, when given) read as its kind."""
    if raw is None:
        from app.config import effective_settings

        raw = effective_settings()[key]
    return parse(BY_KEY[key], raw)


# Typed shortcuts for callers that know a setting's kind.


def resolve_bool(key: str, raw: Any = None) -> bool:
    value = resolve(key, raw)
    assert isinstance(value, bool), key
    return value


def resolve_int(key: str, raw: Any = None) -> int:
    value = resolve(key, raw)
    assert isinstance(value, int) and not isinstance(value, bool), key
    return value


def resolve_str(key: str, raw: Any = None) -> str:
    value = resolve(key, raw)
    assert isinstance(value, str), key
    return value


def resolve_priority(key: str, raw: Any = None) -> tuple[str, ...]:
    value = resolve(key, raw)
    assert isinstance(value, tuple), key
    return value
