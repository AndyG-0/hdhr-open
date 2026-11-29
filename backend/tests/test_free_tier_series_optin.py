"""Admin opt-in gate for the free-HDHomeRun-account series workaround (see
app.integrations.hdhomerun_series_watch). With it off (the default), single
recordings still go to the official DVR, recurring rules don't become series
watches, and paid accounts are unaffected."""

from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config
from app.api import dvr as dvr_api
from app.api._errors import install_error_handlers
from app.auth import get_current_user
from app.dvr import rule_engine
from app.integrations import hdhomerun_client, hdhomerun_series_watch
from app.storage import db

SERIES_ID = "EP_JEOP_999"


@pytest.fixture
def client():
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(dvr_api.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "role": "member"}
    return TestClient(app)


@pytest.fixture
def hdhr(tmp_db, monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[]))
    mock_add = AsyncMock(return_value=[])
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)
    return mock_add


def _set_tier(monkeypatch, tier: str) -> None:
    monkeypatch.setattr(hdhomerun_client, "resolve_account_tier", lambda: tier)


def _enable_workaround(monkeypatch) -> None:
    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "true")


def _series_payload(**overrides):
    return {"series_id": SERIES_ID, "channel": "4.1", "title": "Jeopardy!", **overrides}


def test_free_series_explicit_hdhomerun_rejected_when_disabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")

    response = client.post("/api/dvr/recording-rules", json=_series_payload(server="hdhomerun"))

    assert response.status_code == 400
    assert response.json()["detail"] == hdhomerun_series_watch.FREE_TIER_SERIES_DISABLED_DETAIL
    assert not hdhr.called
    assert db.list_recording_rules("hdhomerun_series_watch") == []
    assert db.list_recording_rules("builtin") == []


def test_free_series_by_priority_falls_back_when_disabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    db.save_app_settings({"dvr_server_priority": "hdhomerun,builtin"})

    response = client.post("/api/dvr/recording-rules", json=_series_payload())

    assert response.status_code == 200
    assert response.headers.get("X-DVR-Fallback-Reason") == hdhomerun_series_watch.FREE_TIER_SERIES_FALLBACK_REASON
    assert not hdhr.called
    builtin = db.list_recording_rules("builtin")
    assert len(builtin) == 1
    assert builtin[0]["fallback_reason"] == hdhomerun_series_watch.FREE_TIER_SERIES_FALLBACK_REASON


def test_free_single_recording_still_goes_to_hdhomerun_when_disabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    date_time = int(time.time()) + 3600

    response = client.post(
        "/api/dvr/recording-rules", json=_series_payload(server="hdhomerun", date_time=date_time)
    )

    assert response.status_code == 200
    assert hdhr.called
    rule_data = hdhr.call_args[0][1]
    assert rule_data["series_id"] == SERIES_ID
    assert rule_data["date_time"] == date_time


def test_free_series_creates_watch_when_enabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    _enable_workaround(monkeypatch)

    response = client.post("/api/dvr/recording-rules", json=_series_payload(server="hdhomerun"))

    assert response.status_code == 200
    assert not hdhr.called
    watches = db.list_recording_rules("hdhomerun_series_watch")
    assert len(watches) == 1
    assert watches[0]["series_match_key"] == SERIES_ID


@pytest.mark.parametrize("tier", ["paid", "unknown"])
def test_non_free_series_uses_native_rule_regardless_of_optin(client, hdhr, monkeypatch, tier):
    _set_tier(monkeypatch, tier)

    response = client.post("/api/dvr/recording-rules", json=_series_payload(server="hdhomerun"))

    assert response.status_code == 200
    assert hdhr.called
    rule_data = hdhr.call_args[0][1]
    assert rule_data["series_id"] == SERIES_ID
    assert rule_data.get("date_time") is None
    assert db.list_recording_rules("hdhomerun_series_watch") == []


def test_converting_builtin_rule_to_watch_rejected_when_disabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    created = client.post("/api/dvr/recording-rules", json=_series_payload(server="builtin"))
    rule_id = created.json()[0]["RecordingRuleID"]

    response = client.put(f"/api/dvr/recording-rules/{rule_id}", json={"server": "hdhomerun"})

    assert response.status_code == 400
    assert response.json()["detail"] == hdhomerun_series_watch.FREE_TIER_SERIES_DISABLED_DETAIL
    assert len(db.list_recording_rules("builtin")) == 1


def test_rules_list_marks_watches_paused_only_when_disabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    _enable_workaround(monkeypatch)
    client.post("/api/dvr/recording-rules", json=_series_payload(server="hdhomerun"))

    def _watch_row():
        rules = client.get("/api/dvr/recording-rules").json()
        return next(r for r in rules if r.get("provider") == "hdhomerun_series_watch")

    assert _watch_row()["paused"] is False

    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "false")
    row = _watch_row()
    assert row["paused"] is True
    assert row["Paused"] is True


@pytest.mark.asyncio
async def test_reconciliation_keeps_builtin_rule_when_disabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    db.save_app_settings({"dvr_server_priority": "hdhomerun,builtin"})
    client.post("/api/dvr/recording-rules", json=_series_payload())
    assert len(db.list_recording_rules("builtin")) == 1

    await rule_engine.reconcile_hdhomerun_fallback_rules()

    assert len(db.list_recording_rules("builtin")) == 1
    assert db.list_recording_rules("hdhomerun_series_watch") == []
    assert not hdhr.called


@pytest.mark.asyncio
async def test_reconciliation_migrates_free_tier_fallback_once_enabled(client, hdhr, monkeypatch):
    _set_tier(monkeypatch, "free")
    db.save_app_settings({"dvr_server_priority": "hdhomerun,builtin"})
    client.post("/api/dvr/recording-rules", json=_series_payload())
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_jeop",
                "channel_id": "ch_41",
                "source_provider": "hdhomerun_cloud",
                "external_program_id": SERIES_ID,
                "title": "Jeopardy!",
                "start_ts": time.time() + 3600,
                "end_ts": time.time() + 5400,
            }
        ]
    )

    _enable_workaround(monkeypatch)
    await rule_engine.reconcile_hdhomerun_fallback_rules()

    assert db.list_recording_rules("builtin") == []
    assert len(db.list_recording_rules("hdhomerun_series_watch")) == 1
