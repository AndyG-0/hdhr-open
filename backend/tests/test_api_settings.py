from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import settings as settings_api
from app.auth import get_current_admin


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
        "allow_self_signup": "false",
        "guide_provider_priority": "xmltv,schedules_direct,hdhomerun_cloud",
        "dvr_server_priority": "builtin,hdhomerun",
        "sports_extension_enabled": "false",
        "sports_extension_max_minutes": "240",
        "comskip_mode": "all",
        "discovery_enabled": "false",
        "poster_backfill_enabled": "true",
        "sports_autorecord_enabled": "false",
        "sports_autorecord_top25_enabled": "false",
        "sports_autorecord_postseason_enabled": "false",
        "hdhomerun_free_series_workaround_enabled": "false",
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
