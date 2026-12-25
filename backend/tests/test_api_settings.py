from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config
from app.api import settings as settings_api
from app.auth import get_current_admin
from app.storage import db


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(settings_api.router)
    app.dependency_overrides[get_current_admin] = lambda: {"id": "admin", "role": "admin"}
    return TestClient(app)


def test_get_settings_returns_env_default(client, tmp_db):
    response = client.get("/api/settings")
    assert response.status_code == 200
    assert response.json() == {
        "timezone": "UTC",
        "allow_self_signup": False,
        "guide_provider_priority": "xmltv,schedules_direct,hdhomerun_cloud",
        "dvr_server_priority": "builtin,hdhomerun",
        "sports_extension_enabled": False,
        "sports_extension_max_minutes": "240",
        "comskip_mode": "all",
        "commercial_cut_mode": "none",
        "commercial_cut_risk_acknowledged": False,
        "recording_original_retention_days": "0",
        "discovery_enabled": False,
        "poster_backfill_enabled": True,
        "sports_autorecord_enabled": False,
        "sports_autorecord_top25_enabled": False,
        "hdhomerun_free_series_workaround_enabled": False,
        "default_start_padding_seconds": 0,
        "default_end_padding_seconds": 0,
    }


def test_patch_settings_persists_timezone_and_priority(client, tmp_db):
    response = client.patch(
        "/api/settings",
        json={
            "timezone": "America/Chicago",
            "guide_provider_priority": "hdhomerun_cloud,xmltv,schedules_direct",
            "dvr_server_priority": "hdhomerun,builtin",
        },
    )

    assert response.status_code == 200
    assert response.json()["timezone"] == "America/Chicago"
    assert response.json()["guide_provider_priority"] == "hdhomerun_cloud,xmltv,schedules_direct"
    assert response.json()["dvr_server_priority"] == "hdhomerun,builtin"
    get_res = client.get("/api/settings").json()
    assert get_res["timezone"] == "America/Chicago"
    assert get_res["guide_provider_priority"] == "hdhomerun_cloud,xmltv,schedules_direct"
    assert get_res["dvr_server_priority"] == "hdhomerun,builtin"


def test_patch_settings_empty_string_clears_override(client, tmp_db):
    client.patch(
        "/api/settings",
        json={
            "timezone": "America/Chicago",
            "guide_provider_priority": "hdhomerun_cloud,xmltv,schedules_direct",
            "dvr_server_priority": "hdhomerun,builtin",
        },
    )

    response = client.patch(
        "/api/settings",
        json={"timezone": "", "guide_provider_priority": "", "dvr_server_priority": ""},
    )

    assert response.status_code == 200
    assert response.json()["timezone"] == "UTC"
    assert response.json()["guide_provider_priority"] == "xmltv,schedules_direct,hdhomerun_cloud"
    assert response.json()["dvr_server_priority"] == "builtin,hdhomerun"


@pytest.mark.parametrize(
    "value, stored",
    [(True, "true"), (False, "false"), ("true", "true"), ("false", "false"), ("ON", "true"), ("0", "false")],
)
def test_patch_settings_takes_booleans_and_their_string_forms(client, tmp_db, value, stored):
    response = client.patch("/api/settings", json={"poster_backfill_enabled": value})

    assert response.status_code == 200
    assert response.json()["poster_backfill_enabled"] is (stored == "true")
    assert settings_api.effective_settings()["poster_backfill_enabled"] == stored


@pytest.mark.parametrize("value", ["", None])
def test_patch_settings_resets_a_switch_to_its_default(client, tmp_db, value):
    client.patch("/api/settings", json={"poster_backfill_enabled": False})

    response = client.patch("/api/settings", json={"poster_backfill_enabled": value})

    assert response.json()["poster_backfill_enabled"] is True


@pytest.mark.parametrize("value", ["maybe", 2, [True]])
def test_patch_settings_rejects_a_switch_that_is_neither_on_nor_off(client, tmp_db, value):
    assert client.patch("/api/settings", json={"discovery_enabled": value}).status_code == 422


def test_get_settings_reports_a_switch_set_in_the_environment(client, tmp_db, monkeypatch):
    monkeypatch.setattr(config.settings, "discovery_enabled", "yes")

    assert client.get("/api/settings").json()["discovery_enabled"] is True


def test_every_switch_has_a_boolean_default():
    for key in config.BOOLEAN_APP_SETTINGS_KEYS:
        assert config.Settings.model_fields[key].default in ("true", "false")


def test_patch_settings_rejects_unknown_key(client, tmp_db):
    response = client.patch("/api/settings", json={"nope": "x"})
    assert response.status_code == 422


def test_changing_the_series_workaround_syncs_watches(client, tmp_db, monkeypatch):
    sync = AsyncMock()
    monkeypatch.setattr(settings_api.hdhomerun_series_watch, "sync_series_watches", sync)

    client.patch("/api/settings", json={"timezone": "America/Phoenix"})
    sync.assert_not_called()
    client.patch("/api/settings", json={"hdhomerun_free_series_workaround_enabled": "false"})
    sync.assert_called_once()


def test_changing_top25_syncs_right_away(client, tmp_db, monkeypatch):
    sync = AsyncMock()
    monkeypatch.setattr(settings_api, "sync_sports_autorecord", sync)
    client.patch("/api/settings", json={"timezone": "UTC"})
    assert not sync.called
    client.patch("/api/settings", json={"sports_autorecord_top25_enabled": False})
    assert sync.called


def test_automatic_commercial_removal_needs_the_risk_acknowledged(client, tmp_db):
    assert client.patch("/api/settings", json={"commercial_cut_mode": "all"}).status_code == 400

    response = client.patch(
        "/api/settings", json={"commercial_cut_mode": "per_rule", "commercial_cut_risk_acknowledged": True}
    )
    assert response.status_code == 200
    assert response.json()["commercial_cut_mode"] == "per_rule"

    # Taking the acknowledgment back while it's on isn't allowed either.
    assert client.patch("/api/settings", json={"commercial_cut_risk_acknowledged": False}).status_code == 400
    assert (
        client.patch(
            "/api/settings", json={"commercial_cut_mode": "none", "commercial_cut_risk_acknowledged": False}
        ).json()["commercial_cut_mode"]
        == "none"
    )


def test_commercial_removal_mode_must_be_known(client, tmp_db):
    assert client.patch("/api/settings", json={"commercial_cut_mode": "sometimes"}).status_code == 422


@pytest.mark.parametrize("value, stored", [(0, "0"), ("30", "30"), (7, "7")])
def test_original_retention_days(client, tmp_db, value, stored):
    response = client.patch("/api/settings", json={"recording_original_retention_days": value})
    assert response.status_code == 200
    assert response.json()["recording_original_retention_days"] == stored
    assert config.resolve_original_retention_days() == int(stored)


@pytest.mark.parametrize("value", [-1, "soon", 1.5, True, 100000])
def test_original_retention_days_rejects_what_is_not_a_number_of_days(client, tmp_db, value):
    assert client.patch("/api/settings", json={"recording_original_retention_days": value}).status_code == 422


def test_patch_settings_persists_default_padding_seconds(client, tmp_db):
    response = client.patch(
        "/api/settings", json={"default_start_padding_seconds": 30, "default_end_padding_seconds": "120"}
    )

    assert response.status_code == 200
    assert response.json()["default_start_padding_seconds"] == 30
    assert response.json()["default_end_padding_seconds"] == 120
    assert config.resolve_default_padding_seconds() == (30, 120)


@pytest.mark.parametrize("value", [-1, 6 * 60 * 60 + 1, "abc", True, 1.5])
def test_patch_settings_rejects_invalid_default_padding(client, tmp_db, value):
    response = client.patch("/api/settings", json={"default_start_padding_seconds": value})

    assert response.status_code == 422


@pytest.mark.parametrize(
    "key, value",
    [
        ("comskip_mode", "sometimes"),
        ("comskip_mode", 1),
        ("sports_extension_max_minutes", "soon"),
        ("sports_extension_max_minutes", -5),
        ("sports_extension_max_minutes", True),
        ("guide_provider_priority", "xmltv,tvguide"),
        ("guide_provider_priority", "xmltv,xmltv"),
        ("dvr_server_priority", "builtin,plex"),
        ("timezone", 5),
    ],
)
def test_patch_settings_rejects_values_the_app_would_ignore(client, tmp_db, key, value):
    assert client.patch("/api/settings", json={key: value}).status_code == 422
    assert key not in db.get_app_settings()


@pytest.mark.parametrize(
    "key, value, shown",
    [
        ("comskip_mode", "PER_RULE", "per_rule"),
        ("sports_extension_max_minutes", 90, "90"),
        ("sports_extension_max_minutes", " 30 ", "30"),
        ("guide_provider_priority", "schedules_direct", "schedules_direct,xmltv,hdhomerun_cloud"),
        ("dvr_server_priority", " hdhomerun ", "hdhomerun,builtin"),
    ],
)
def test_patch_settings_stores_the_normalized_value(client, tmp_db, key, value, shown):
    response = client.patch("/api/settings", json={key: value})

    assert response.status_code == 200
    assert response.json()[key] == shown
    assert db.get_app_settings()[key] == shown


def test_get_settings_shows_the_value_in_effect_not_an_unusable_stored_one(client, tmp_db):
    # Stored before PATCH validated these, or set by hand in the database.
    db.save_app_settings(
        {
            "comskip_mode": "comskip",
            "sports_extension_max_minutes": "soon",
            "guide_provider_priority": "tvguide,hdhomerun_cloud",
            "recording_original_retention_days": "-3",
        }
    )

    shape = client.get("/api/settings").json()

    assert shape["comskip_mode"] == "all"
    assert shape["sports_extension_max_minutes"] == "240"
    assert shape["guide_provider_priority"] == "hdhomerun_cloud,xmltv,schedules_direct"
    assert shape["recording_original_retention_days"] == "0"


def test_patch_settings_empty_default_padding_resets_to_zero(client, tmp_db):
    client.patch("/api/settings", json={"default_end_padding_seconds": 90})
    response = client.patch("/api/settings", json={"default_end_padding_seconds": ""})

    assert response.status_code == 200
    assert response.json()["default_end_padding_seconds"] == 0
