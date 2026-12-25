from __future__ import annotations

import pytest

from app import app_settings, config
from app.app_settings import BY_KEY, parse, validate


@pytest.mark.parametrize("setting", app_settings.APP_SETTINGS, ids=lambda s: s.key)
def test_env_default_matches_the_table(setting):
    # The .env-backed Settings field is the default effective_settings() uses;
    # the table's default is what parse() falls back to. They must agree.
    assert config.Settings.model_fields[setting.key].default == setting.default


@pytest.mark.parametrize("setting", app_settings.APP_SETTINGS, ids=lambda s: s.key)
def test_default_is_itself_a_valid_value(setting):
    assert validate(setting, setting.default) == setting.default


@pytest.mark.parametrize(
    "key, raw, expected",
    [
        ("sports_extension_max_minutes", "90", 90),
        ("sports_extension_max_minutes", " 90 ", 90),
        ("sports_extension_max_minutes", "-5", 0),
        ("sports_extension_max_minutes", "soon", 240),
        ("default_start_padding_seconds", "999999", 6 * 60 * 60),
        ("recording_original_retention_days", "x", 0),
        ("comskip_mode", "PER_RULE", "per_rule"),
        ("comskip_mode", "comskip", "all"),
        ("commercial_cut_mode", "bogus", "none"),
        (
            "guide_provider_priority",
            "nope,hdhomerun_cloud,hdhomerun_cloud",
            ("hdhomerun_cloud", "xmltv", "schedules_direct"),
        ),
        ("dvr_server_priority", "", ("builtin", "hdhomerun")),
        ("discovery_enabled", "Yes", True),
        ("discovery_enabled", "maybe", False),
        ("timezone", "America/Chicago", "America/Chicago"),
    ],
)
def test_parse_falls_back_and_clamps(key, raw, expected):
    assert parse(BY_KEY[key], raw) == expected


def test_resolve_reads_the_stored_override(tmp_db):
    from app.storage import db

    db.save_app_settings({"sports_extension_max_minutes": "45", "comskip_mode": "weird"})

    assert config.resolve_sports_extension_max_minutes() == 45
    assert config.resolve_comskip_mode() == "all"


def test_commercial_cut_mode_needs_the_risk_acknowledged(tmp_db):
    from app.storage import db

    db.save_app_settings({"commercial_cut_mode": "all"})
    assert config.resolve_commercial_cut_mode() == "none"

    db.save_app_settings({"commercial_cut_risk_acknowledged": "true"})
    assert config.resolve_commercial_cut_mode() == "all"
    assert config.resolve_commercial_cut_mode("per_rule") == "per_rule"
