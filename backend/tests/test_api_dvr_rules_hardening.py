"""Rule requests: validation, moving rules between DVR engines, and deletes that can't happen."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config
from app.api import dvr as dvr_api
from app.api._errors import install_error_handlers
from app.auth import get_current_user
from app.dvr import rule_engine
from app.integrations import hdhomerun_client
from app.storage import db

RULES = "/api/dvr/recording-rules"
OFFICIAL_RULE = {"RecordingRuleID": "off_1", "SeriesID": "EP_NEWS", "Title": "Evening News", "ChannelOnly": "4.1"}


@pytest.fixture
def client(tmp_db):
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


@pytest.mark.parametrize(
    "field",
    [
        {"start_padding": -1},
        {"end_padding": 86400},
        {"server": "plex"},
        {"title_match_mode": "regex"},
        {"comskip_override": "sometimes"},
        {"commercial_cut_override": "sometimes"},
        {"title": "x" * 1000},
        {"keyword_query": "x" * 5000},
    ],
)
def test_out_of_range_rule_fields_are_rejected(client, field):
    body = {"series_id": "EP_NEWS", "channel": "4.1", "title": "Evening News"}
    assert client.post(RULES, json={**body, **field}).status_code == 422
    rule_id = client.post(RULES, json={**body, "server": "builtin"}).json()[0]["RecordingRuleID"]
    assert client.put(f"{RULES}/{rule_id}", json=field).status_code == 422


def test_fallback_reason_is_a_code_not_the_upstream_error(client, hdhr):
    hdhr.side_effect = hdhomerun_client.HDHomeRunError("boom\r\nX-Injected: 1 – <html>")

    response = client.post(RULES, json={"series_id": "EP1", "channel": "4.1", "server": "hdhomerun", "title": "Show"})

    assert response.headers["X-DVR-Fallback-Reason"] == "hdhomerun_rejected"
    assert response.json()[0]["fallback_reason"] == "hdhomerun_rejected"


def test_failed_removal_from_the_official_dvr_rolls_the_move_back(client, hdhr, monkeypatch):
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[OFFICIAL_RULE]))
    error = hdhomerun_client.HDHomeRunError("offline")
    monkeypatch.setattr(hdhomerun_client, "delete_recording_rule", AsyncMock(side_effect=error))

    response = client.put(f"{RULES}/off_1", json={"server": "builtin"})

    # Both engines recording every episode would be worse than reporting the failure.
    assert response.status_code == 502
    assert db.list_recording_rules("builtin") == []


def test_moving_an_official_rule_reports_an_unreachable_dvr(client, hdhr, monkeypatch):
    async def fail(_settings, *, strict=False):
        if strict:
            raise hdhomerun_client.HDHomeRunError("offline")
        return []

    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", fail)

    assert client.put(f"{RULES}/off_1", json={"server": "builtin"}).status_code == 502


def test_moving_to_a_series_watch_keeps_builtin_only_options(client, hdhr, monkeypatch):
    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "true")
    monkeypatch.setattr(hdhomerun_client, "resolve_account_tier", lambda: "free")
    body = {"series_id": "EP_NEWS", "channel": "4.1", "title": "Evening News", "server": "builtin"}
    options = {"max_episodes_to_keep": 5, "comskip_override": "never", "commercial_cut_override": "always"}
    rule_id = client.post(RULES, json={**body, **options}).json()[0]["RecordingRuleID"]

    (watch,) = client.put(f"{RULES}/{rule_id}", json={"server": "hdhomerun"}).json()
    assert watch["provider"] == "hdhomerun_series_watch"

    (moved_back,) = client.put(f"{RULES}/{watch['RecordingRuleID']}", json={"server": "builtin"}).json()
    assert moved_back["provider"] == "builtin"
    assert moved_back["MaxEpisodesToKeep"] == 5
    assert moved_back["ComskipOverride"] == "never"
    assert moved_back["CommercialCutOverride"] == "always"


async def test_reconciliation_keeps_builtin_only_options(hdhr, monkeypatch):
    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "true")
    monkeypatch.setattr(hdhomerun_client, "resolve_account_tier", lambda: "free")
    rule = {
        "id": "rule_1",
        "provider": "builtin",
        "type": "series",
        "title": "Evening News",
        "series_match_key": "EP_NEWS",
        "channel_id": "4.1",
        "max_episodes_to_keep": 5,
        "comskip_override": "never",
        "commercial_cut_override": "always",
        "fallback_reason": "guide_series_id_missing",
    }
    db.create_recording_rule(rule)

    await rule_engine.reconcile_hdhomerun_fallback_rules()

    (watch,) = db.list_recording_rules("hdhomerun_series_watch")
    assert (watch["max_episodes_to_keep"], watch["comskip_override"], watch["commercial_cut_override"]) == (
        5,
        "never",
        "always",
    )


@pytest.mark.parametrize(("title", "expected"), [("News", None), (" evening  NEWS ", "EP_NEWS")])
def test_series_id_lookup_needs_the_whole_title(tmp_db, title, expected):
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    airing = {
        "id": "p1",
        "channel_id": "ch_41",
        "source_provider": "hdhomerun_cloud",
        "external_program_id": "EP_NEWS",
        "title": "Evening News",
        "start_ts": time.time() + 3600,
        "end_ts": time.time() + 5400,
    }
    db.upsert_guide_programs([airing])

    assert rule_engine.lookup_hdhomerun_series_id("4.1", None, title) == expected
    assert rule_engine.lookup_hdhomerun_series_id("4.1|9.1", None, title) == expected


def _recording(file_path: Path, **fields) -> None:
    row = {
        "id": "rec_1",
        "title": "Evening News",
        "channel_id": "4.1",
        "channel_name_snapshot": "KTVK",
        "start_ts": 1000.0,
        "end_ts": 2000.0,
        "file_path": str(file_path),
        "status": "completed",
        **fields,
    }
    db.create_recording(row)


def test_deleting_a_file_that_cannot_be_removed_says_so(client, tmp_path, monkeypatch):
    video = tmp_path / "rec_1.ts"
    video.write_bytes(b"x")
    _recording(video)
    monkeypatch.setattr(Path, "unlink", lambda *_args, **_kwargs: (_ for _ in ()).throw(PermissionError("no")))

    assert client.delete("/api/dvr/recordings/rec_1").status_code == 500
    assert db.get_recording("rec_1") is not None


def test_deleting_a_recording_an_orphaned_writer_is_still_writing_is_refused(client, tmp_path, monkeypatch):
    video = tmp_path / "rec_1.ts"
    video.write_bytes(b"x")
    _recording(video, status="recording", pid=4242)
    monkeypatch.setattr("app.async_utils.pid_is_writing", lambda *_args, **_kwargs: True)

    assert client.delete("/api/dvr/recordings/rec_1").status_code == 409
    assert video.exists()


def test_the_commercial_removal_override_can_be_changed(client):
    body = {"series_id": "EP_NEWS", "channel": "4.1", "title": "Evening News", "server": "builtin"}
    (rule,) = client.post(RULES, json=body).json()
    assert rule["CommercialCutOverride"] == "default"

    (rule,) = client.put(f"{RULES}/{rule['RecordingRuleID']}", json={"commercial_cut_override": "never"}).json()
    assert rule["CommercialCutOverride"] == "never"
    (rule,) = client.put(f"{RULES}/{rule['RecordingRuleID']}", json={"commercial_cut_override": None}).json()
    assert rule["CommercialCutOverride"] == "default"
