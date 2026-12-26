from __future__ import annotations

import asyncio
import os
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import dvr as dvr_api
from app.api import dvr_streaming
from app.api._errors import install_error_handlers
from app.auth import get_current_user
from app.dvr import recordings as dvr_recordings
from app.dvr import rule_engine
from app.integrations import hdhomerun_client
from app.storage import db

pytestmark = pytest.mark.usefixtures("no_poster_search", "no_dvr_rules")


@pytest.fixture
def no_dvr_rules(monkeypatch):
    """A configured HDHomeRun DVR with no rules of its own."""
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[]))


@pytest.fixture
def client():
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(dvr_api.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "role": "member"}
    return TestClient(app)


def test_get_dvr_info_builtin_fallback(client, tmp_db):
    response = client.get("/api/dvr/info")
    assert response.status_code == 200
    body = response.json()
    assert body["friendly_name"] == "HDHR Open Built-in DVR"
    assert body["version"] == "1.0"
    assert body["is_builtin"] is True


def test_list_recordings_builtin(client, tmp_db):
    now = time.time()
    db.create_recording(
        {
            "id": "rec_test_1",
            "title": "Jeopardy!",
            "episode_title": "Game 1",
            "season_number": 40,
            "episode_number": 1,
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 1800,
            "file_path": "/tmp/rec_test_1.ts",
            "duration_seconds": 1800.0,
            "status": "completed",
            "synopsis": "Night 1 of Tournament.",
            "original_air_date": "2026-08-18",
            "category": "Game Show",
            "image_url": "http://example.com/j.jpg",
            "has_captions": 1,
            "video_codec": "h264",
            "video_width": 1920,
            "video_height": 1080,
            "audio_codec": "ac3",
            "audio_channels": 6,
            "file_size_bytes": 1048576,
            "rule_id": "rule_j",
            "rule_title": "Jeopardy!",
            "rule_source": "series",
        }
    )

    response = client.get("/api/dvr/recordings")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    rec = body[0]
    assert rec["recording_id"] == "rec_test_1"
    assert rec["rule_title"] == "Jeopardy!"
    assert rec["rule_source"] == "series"
    assert rec["title"] == "Jeopardy!"
    assert rec["episode_title"] == "Game 1"
    assert rec["episode_number"] == "40.1"
    assert rec["synopsis"] == "Night 1 of Tournament."
    assert rec["channel_number"] == "4.1"
    assert rec["is_dvr_file"] is True
    assert rec["has_captions"] is True
    assert rec["video_codec"] == "h264"
    assert rec["video_width"] == 1920
    assert rec["video_height"] == 1080
    assert rec["audio_codec"] == "ac3"
    assert rec["audio_channels"] == 6
    assert rec["file_size_bytes"] == 1048576
    assert rec["original_air_date"] == "2026-08-18"
    assert rec["category"] == "Game Show"


def test_list_recordings_search_filters_by_title(client, tmp_db):
    now = time.time()
    db.create_recording(
        {
            "id": "rec_a",
            "title": "Jeopardy!",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 1800,
            "file_path": "/tmp/rec_a.ts",
            "status": "completed",
        }
    )
    db.create_recording(
        {
            "id": "rec_b",
            "title": "Wheel of Fortune",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 7200,
            "end_ts": now - 5400,
            "file_path": "/tmp/rec_b.ts",
            "status": "completed",
        }
    )

    response = client.get("/api/dvr/recordings", params={"search": "jeopardy"})
    assert response.status_code == 200
    body = response.json()
    assert [r["recording_id"] for r in body] == ["rec_a"]


def test_list_recordings_search_merges_with_official_dvr(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    now = time.time()
    db.create_recording(
        {
            "id": "rec_a",
            "title": "Jeopardy!",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 1800,
            "file_path": "/tmp/rec_a.ts",
            "status": "completed",
        }
    )
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    official_recs = [
        {"recording_id": "off_1", "title": "Jeopardy Masters", "start": now - 9000, "provider": "hdhomerun"},
        {"recording_id": "off_2", "title": "Unrelated Show", "start": now - 10000, "provider": "hdhomerun"},
    ]
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recordings", AsyncMock(return_value=official_recs))

    response = client.get("/api/dvr/recordings", params={"search": "jeopardy"})
    assert response.status_code == 200
    body = response.json()
    assert {r["recording_id"] for r in body} == {"rec_a", "off_1"}


def test_list_recordings_is_cached_between_requests(client, tmp_db, monkeypatch):
    now = time.time()
    db.create_recording(
        {
            "id": "rec_a",
            "title": "Jeopardy!",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 1800,
            "file_path": "/tmp/rec_a.ts",
            "status": "completed",
        }
    )
    search_spy = MagicMock(wraps=db.search_recordings)
    monkeypatch.setattr(db, "search_recordings", search_spy)

    first = client.get("/api/dvr/recordings")
    second = client.get("/api/dvr/recordings")
    assert first.json() == second.json()
    assert search_spy.call_count == 1


def test_list_recordings_cache_invalidated_on_write(client, tmp_db):
    now = time.time()
    db.create_recording(
        {
            "id": "rec_a",
            "title": "Jeopardy!",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 1800,
            "file_path": "/tmp/rec_a.ts",
            "status": "completed",
        }
    )
    first = client.get("/api/dvr/recordings")
    assert len(first.json()) == 1

    db.create_recording(
        {
            "id": "rec_b",
            "title": "Wheel of Fortune",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 7200,
            "end_ts": now - 5400,
            "file_path": "/tmp/rec_b.ts",
            "status": "completed",
        }
    )
    second = client.get("/api/dvr/recordings")
    assert len(second.json()) == 2


def test_get_recording_poster_fallback_and_generation(client, tmp_db, tmp_path, monkeypatch):
    dummy_ts = tmp_path / "test_rec.ts"
    dummy_ts.write_bytes(b"x" * 1000)

    dummy_jpg = tmp_path / "rec_poster.poster.jpg"
    dummy_jpg.write_bytes(b"JPEGDATA")

    from app.dvr.media import thumbnails

    monkeypatch.setattr(thumbnails, "generate_poster", AsyncMock(return_value=dummy_jpg))

    db.create_recording(
        {
            "id": "rec_poster",
            "title": "Movie Night",
            "channel_id": "5.1",
            "channel_name_snapshot": "KTLA",
            "start_ts": time.time() - 3600,
            "end_ts": time.time() - 1800,
            "file_path": str(dummy_ts),
            "status": "completed",
            "image_url": None,
        }
    )

    # Should fall back to poster endpoint URL when image_url is None
    rec_list = client.get("/api/dvr/recordings").json()
    assert rec_list[0]["image_url"] == "/api/dvr/recordings/rec_poster/poster.jpg"

    # Request the poster
    resp = client.get("/api/dvr/recordings/rec_poster/poster.jpg")
    assert resp.status_code == 200
    assert resp.content == b"JPEGDATA"


def test_create_and_delete_recording_rule_builtin(client, tmp_db, monkeypatch):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "4.1", "WNBC", True)
    now = time.time()
    airing_start = int(now + 3600)

    # Seed guide program
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP_JEOPARDY",
                "title": "Jeopardy!",
                "episode_title": "Episode 100",
                "season_number": 40,
                "episode_number": 100,
                "synopsis": "Trivia.",
                "start_ts": float(airing_start),
                "end_ts": float(airing_start + 1800),
                "original_air_date": "2026-08-18",
                "image_url": None,
                "is_new": 1,
                "category": None,
            }
        ]
    )

    # POST create series rule
    payload = {
        "series_id": "EP_JEOPARDY",
        "channel": "4.1",
        "recent_only": True,
        "start_padding": 60,
        "end_padding": 120,
        "max_episodes_to_keep": 3,
    }
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    rules = response.json()
    assert len(rules) == 1
    rule = rules[0]
    assert rule["Title"] == "Jeopardy!"
    assert rule["SeriesID"] == "EP_JEOPARDY"
    assert rule["ChannelOnly"] == "4.1"
    assert rule["StartPadding"] == 60
    assert rule["EndPadding"] == 120
    assert rule["RecentOnly"] == 1
    assert rule["MaxEpisodesToKeep"] == 3

    rule_id = rule["RecordingRuleID"]

    # GET recording-rules
    get_res = client.get("/api/dvr/recording-rules")
    assert get_res.status_code == 200
    assert len(get_res.json()) == 1

    # DELETE recording rule
    del_res = client.delete(f"/api/dvr/recording-rules/{rule_id}")
    assert del_res.status_code == 200
    assert len(del_res.json()) == 0
    assert db.get_recording_rule(rule_id) is None


def test_delete_recording_rule_hdhomerun_returns_merged_list_with_builtin_rules(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    # A builtin rule that must survive deleting an unrelated official rule.
    create_payload = {"title": "College Football", "keyword_query": "Ohio State"}
    create_res = client.post("/api/dvr/recording-rules", json=create_payload)
    builtin_rule_id = create_res.json()[0]["RecordingRuleID"]

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    official_rule_id = "off_news_1"
    mock_delete = AsyncMock(return_value=[])
    monkeypatch.setattr(hdhomerun_client, "delete_recording_rule", mock_delete)
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[]))

    del_res = client.delete(f"/api/dvr/recording-rules/{official_rule_id}")
    assert del_res.status_code == 200
    mock_delete.assert_called_once()
    assert mock_delete.call_args[0][1] == official_rule_id

    rules = del_res.json()
    assert len(rules) == 1
    assert rules[0]["RecordingRuleID"] == builtin_rule_id


def test_update_recording_rule_builtin(client, tmp_db):
    db.upsert_channel("ch_4_1", "4.1", "FOX 4", True)
    create_payload = {
        "series_id": "EP_NEWS",
        "channel": "4.1",
        "recent_only": False,
        "start_padding": 60,
        "end_padding": 120,
        "title": "Evening News",
    }
    create_res = client.post("/api/dvr/recording-rules", json=create_payload)
    assert create_res.status_code == 200
    rules = create_res.json()
    rule_id = rules[0]["RecordingRuleID"]

    update_payload = {
        "channel": "5.1",
        "recent_only": True,
        "start_padding": 300,
        "end_padding": 600,
        "max_episodes_to_keep": 5,
        "title_match_mode": "contains",
        "keyword_query": "breaking, special",
    }
    update_res = client.put(f"/api/dvr/recording-rules/{rule_id}", json=update_payload)
    assert update_res.status_code == 200
    updated_rules = update_res.json()
    assert len(updated_rules) == 1
    updated = updated_rules[0]
    assert updated["RecordingRuleID"] == rule_id
    assert updated["ChannelOnly"] == "5.1"
    assert updated["RecentOnly"] == 1
    assert updated["StartPadding"] == 300
    assert updated["EndPadding"] == 600
    assert updated["MaxEpisodesToKeep"] == 5
    assert updated["TitleMatchMode"] == "contains"
    assert updated["KeywordQuery"] == "breaking, special"

    db_rule = db.get_recording_rule(rule_id)
    assert db_rule is not None
    assert db_rule["channel_id"] == "5.1"
    assert db_rule["new_only"] == 1
    assert db_rule["start_padding_seconds"] == 300
    assert db_rule["end_padding_seconds"] == 600
    assert db_rule["max_episodes_to_keep"] == 5
    assert db_rule["title_match_mode"] == "contains"
    assert db_rule["keyword_query"] == "breaking, special"


def test_update_recording_rule_clears_channel_to_any(client, tmp_db):
    db.upsert_channel("ch_4_1", "4.1", "FOX 4", True)
    create_payload = {"series_id": "EP_NEWS", "channel": "4.1", "title": "Evening News"}
    create_res = client.post("/api/dvr/recording-rules", json=create_payload)
    rule_id = create_res.json()[0]["RecordingRuleID"]

    update_res = client.put(f"/api/dvr/recording-rules/{rule_id}", json={"channel": None})
    assert update_res.status_code == 200
    updated = update_res.json()[0]
    assert updated["RecordingRuleID"] == rule_id
    assert updated["ChannelOnly"] is None

    db_rule = db.get_recording_rule(rule_id)
    assert db_rule is not None
    assert db_rule["channel_id"] is None


def test_update_recording_rule_no_server_change_uses_in_place_update(client, tmp_db):
    db.upsert_channel("ch_4_1", "4.1", "FOX 4", True)
    create_payload = {"series_id": "EP_NEWS", "channel": "4.1", "title": "Evening News"}
    create_res = client.post("/api/dvr/recording-rules", json=create_payload)
    rule_id = create_res.json()[0]["RecordingRuleID"]

    # Explicit "builtin" while already builtin should take the in-place
    # update path (same id afterwards), not a needless migrate-and-recreate.
    response = client.put(f"/api/dvr/recording-rules/{rule_id}", json={"server": "builtin", "channel": "5.1"})
    assert response.status_code == 200

    db_rule = db.get_recording_rule(rule_id)
    assert db_rule is not None
    assert db_rule["id"] == rule_id
    assert db_rule["channel_id"] == "5.1"


def test_update_recording_rule_switches_builtin_to_hdhomerun(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.upsert_channel("ch_4_1", "4.1", "FOX 4", True)
    create_payload = {
        "series_id": "EP_NEWS",
        "channel": "4.1",
        "recent_only": False,
        "start_padding": 60,
        "end_padding": 120,
        "title": "Evening News",
    }
    create_res = client.post("/api/dvr/recording-rules", json=create_payload)
    rule_id = create_res.json()[0]["RecordingRuleID"]
    assert db.get_recording_rule(rule_id) is not None

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    mock_add = AsyncMock(return_value=[{"RecordingRuleID": "off_1", "SeriesID": "EP_NEWS", "Provider": "hdhomerun"}])
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    response = client.put(f"/api/dvr/recording-rules/{rule_id}", json={"server": "hdhomerun"})
    assert response.status_code == 200
    assert mock_add.called
    passed_rule_data = mock_add.call_args[0][1]
    assert passed_rule_data["series_id"] == "EP_NEWS"
    assert passed_rule_data["channel"] == "4.1"
    assert passed_rule_data["start_padding"] == 60
    assert passed_rule_data["end_padding"] == 120

    assert db.get_recording_rule(rule_id) is None
    assert all(sr["rule_id"] != rule_id for sr in db.list_scheduled_recordings())


def test_update_recording_rule_switches_hdhomerun_to_builtin(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    official_rule_id = "off_news_1"
    official_rule = {
        "RecordingRuleID": official_rule_id,
        "SeriesID": "EP_NEWS",
        "Title": "Evening News",
        "ChannelOnly": "4.1",
        "RecentOnly": 0,
        "StartPadding": 60,
        "EndPadding": 120,
    }
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[official_rule]))
    mock_delete = AsyncMock(return_value=[])
    monkeypatch.setattr(hdhomerun_client, "delete_recording_rule", mock_delete)

    response = client.put(f"/api/dvr/recording-rules/{official_rule_id}", json={"server": "builtin"})
    assert response.status_code == 200
    mock_delete.assert_called_once()
    assert mock_delete.call_args[0][1] == official_rule_id

    builtin_rules = db.list_recording_rules("builtin")
    assert len(builtin_rules) == 1
    new_rule = builtin_rules[0]
    assert new_rule["id"] != official_rule_id
    assert new_rule["title"] == "Evening News"
    assert new_rule["channel_id"] == "4.1"
    assert new_rule["start_padding_seconds"] == 60
    assert new_rule["end_padding_seconds"] == 120
    assert new_rule["series_match_key"] == "EP_NEWS"


def test_update_recording_rule_rejects_keyword_rule_switch_to_hdhomerun(client, tmp_db):
    payload = {"title": "College Football", "keyword_query": "Ohio State"}
    create_res = client.post("/api/dvr/recording-rules", json=payload)
    rule_id = create_res.json()[0]["RecordingRuleID"]

    response = client.put(f"/api/dvr/recording-rules/{rule_id}", json={"server": "hdhomerun"})
    assert response.status_code == 400
    assert "builtin" in response.json()["detail"].lower()

    db_rule = db.get_recording_rule(rule_id)
    assert db_rule is not None
    assert db_rule["provider"] == "builtin"
    assert db_rule["keyword_query"] == "Ohio State"


def test_update_recording_rule_switch_to_hdhomerun_fails_leaves_builtin_rule_intact(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.upsert_channel("ch_4_1", "4.1", "FOX 4", True)
    create_payload = {"series_id": "EP_NEWS", "channel": "4.1", "title": "Evening News"}
    create_res = client.post("/api/dvr/recording-rules", json=create_payload)
    rule_id = create_res.json()[0]["RecordingRuleID"]

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    add_error = hdhomerun_client.HDHomeRunError("Add recording rule failed (HTTP 400): Invalid SeriesID")
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", AsyncMock(side_effect=add_error))

    response = client.put(f"/api/dvr/recording-rules/{rule_id}", json={"server": "hdhomerun"})
    assert response.status_code == 400
    assert "Invalid SeriesID" in response.json()["detail"]

    db_rule = db.get_recording_rule(rule_id)
    assert db_rule is not None
    assert db_rule["id"] == rule_id


def test_create_recording_rule_max_episodes_to_keep_omitted(client, tmp_db):
    payload = {"series_id": "auto", "channel": "4.1"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    rule = response.json()[0]
    assert rule["MaxEpisodesToKeep"] is None


def test_create_recording_rule_max_episodes_to_keep_rejects_zero(client, tmp_db):
    payload = {"series_id": "auto", "channel": "4.1", "max_episodes_to_keep": 0}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 422


def test_delete_recording_builtin(client, tmp_db, tmp_path, monkeypatch):
    from app.dvr.builtin import retention

    monkeypatch.setattr(retention, "RECORDINGS_DIR", tmp_path)
    monkeypatch.setattr(retention, "HDHOMERUN_MEDIA_CACHE_DIR", tmp_path / "cache")

    video_file = tmp_path / "test_del.ts"
    video_file.write_bytes(b"DATA")

    db.create_recording(
        {
            "id": "rec_to_delete",
            "title": "Old Episode",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    del_res = client.delete("/api/dvr/recordings/rec_to_delete")
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "deleted"}
    assert not video_file.exists()
    assert db.get_recording("rec_to_delete") is None


def test_delete_recording_invalidates_probe_and_edl_cache(client, tmp_db, tmp_path, monkeypatch):
    from app.dvr.builtin import retention

    monkeypatch.setattr(retention, "RECORDINGS_DIR", tmp_path)
    monkeypatch.setattr(retention, "HDHOMERUN_MEDIA_CACHE_DIR", tmp_path / "cache")

    video_file = tmp_path / "test_del_cache.ts"
    video_file.write_bytes(b"DATA")

    db.create_recording(
        {
            "id": "rec_cached",
            "title": "Cached Episode",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    dvr_streaming._probe_cache["rec_cached"] = {"duration": 1234.0}
    dvr_streaming._probe_cache_in_progress["rec_cached"] = {}
    dvr_streaming._edl_cache["rec_cached"] = (0.0, [])

    del_res = client.delete("/api/dvr/recordings/rec_cached")
    assert del_res.status_code == 200

    assert "rec_cached" not in dvr_streaming._probe_cache
    assert "rec_cached" not in dvr_streaming._probe_cache_in_progress
    assert "rec_cached" not in dvr_streaming._edl_cache


def test_delete_recording_not_found(client, tmp_db):
    res = client.delete("/api/dvr/recordings/non_existent_rec")
    assert res.status_code == 404


def test_delete_recording_rejects_in_progress(client, tmp_db, tmp_path, monkeypatch):
    from app.dvr.builtin import retention
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    monkeypatch.setattr(retention, "RECORDINGS_DIR", tmp_path)
    monkeypatch.setattr(retention, "HDHOMERUN_MEDIA_CACHE_DIR", tmp_path / "cache")

    video_file = tmp_path / "rec_live.ts"
    video_file.write_bytes(b"DATA")

    db.create_recording(
        {
            "id": "rec_live",
            "title": "Live Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "recording",
        }
    )

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_live",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_live"] = active_capture

    try:
        res = client.delete("/api/dvr/recordings/rec_live")
        assert res.status_code == 409
        assert video_file.exists()
        assert db.get_recording("rec_live") is not None
    finally:
        capture_pipeline._active_captures.pop("rec_live", None)


def test_create_recording_rule_respects_dvr_server_priority(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_app_settings({"dvr_server_priority": "hdhomerun,builtin"})
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    mock_add = AsyncMock(return_value=[{"RecordingRuleID": "off_1", "SeriesID": "auto", "Provider": "hdhomerun"}])
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    payload = {"series_id": "auto", "channel": "4.1"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    assert mock_add.called


def test_create_recording_rule_explicit_server_override(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    # Default priority is hdhomerun, but request specifies server="builtin"
    db.save_app_settings({"dvr_server_priority": "hdhomerun,builtin"})
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    mock_add = AsyncMock(return_value=[])
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    payload = {"series_id": "auto", "channel": "4.1", "server": "builtin"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    # Official DVR add should NOT have been called
    assert not mock_add.called
    rules = response.json()
    assert len(rules) == 1
    assert rules[0]["provider"] == "builtin"


def test_create_recording_rule_explicit_hdhomerun_unconfigured_fails(client, tmp_db):
    payload = {"series_id": "auto", "channel": "4.1", "server": "hdhomerun"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 400
    assert "not configured" in response.json()["detail"]


def test_create_recording_rule_hdhomerun_fallback_when_series_id_missing(client, tmp_db):

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    payload = {"series_id": "auto", "channel": "4.1", "server": "hdhomerun", "title": "Local News"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    assert response.headers.get("X-DVR-Fallback") == "true"
    assert response.headers.get("X-DVR-Fallback-Reason") == "guide_series_id_missing"

    rules = response.json()
    assert len(rules) == 1
    assert rules[0]["provider"] == "builtin"
    assert rules[0]["fallback_reason"] == "guide_series_id_missing"
    assert rules[0]["FallbackReason"] == "guide_series_id_missing"


def test_create_recording_rule_hdhomerun_auto_resolves_series_id_from_cloud_guide(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_jeop",
                "channel_id": "ch_41",
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP_JEOP_999",
                "title": "Jeopardy!",
                "episode_title": "Tournament",
                "start_ts": 1725465600,
                "end_ts": 1725467400,
            }
        ]
    )

    mock_add = AsyncMock(
        return_value=[{"RecordingRuleID": "rule_off_jeop", "SeriesID": "EP_JEOP_999", "Provider": "hdhomerun"}]
    )
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    payload = {
        "series_id": "auto",
        "channel": "4.1",
        "date_time": 1725465600,
        "title": "Jeopardy!",
        "server": "hdhomerun",
    }
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    assert mock_add.called
    passed_rule_data = mock_add.call_args[0][1]
    assert passed_rule_data["series_id"] == "EP_JEOP_999"


def test_create_recording_rule_hdhomerun_fallback_on_client_error(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    mock_add = AsyncMock(
        side_effect=hdhomerun_client.HDHomeRunError("Add recording rule failed (HTTP 400): Airing not found")
    )
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    payload = {
        "series_id": "EP123",
        "channel": "4.1",
        "server": "hdhomerun",
        "title": "Problematic Show",
    }
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    assert response.headers.get("X-DVR-Fallback") == "true"

    rules = response.json()
    assert len(rules) == 1
    assert rules[0]["provider"] == "builtin"
    assert rules[0]["fallback_reason"] == "hdhomerun_rejected"


@pytest.mark.asyncio
async def test_reconcile_hdhomerun_fallback_rules_migrates_once_series_id_appears(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    # Series rule created when no cloud-guide SeriesID could be resolved yet -
    # falls back to builtin, same as test_create_recording_rule_hdhomerun_fallback_when_series_id_missing.
    payload = {"series_id": "auto", "channel": "4.1", "server": "hdhomerun", "title": "Jeopardy!"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.json()[0]["fallback_reason"] == "guide_series_id_missing"

    # More cloud-guide data has since arrived, covering this show's SeriesID.
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_jeop",
                "channel_id": "ch_41",
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP_JEOP_999",
                "title": "Jeopardy!",
                "start_ts": time.time() + 3600,
                "end_ts": time.time() + 5400,
            }
        ]
    )

    mock_add = AsyncMock(
        return_value=[{"RecordingRuleID": "rule_off_jeop", "SeriesID": "EP_JEOP_999", "Provider": "hdhomerun"}]
    )
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)
    # This test is about a paid account's migration path specifically; the
    # free-tier redirect to hdhomerun_series_watch is covered separately below.
    monkeypatch.setattr(hdhomerun_client, "resolve_account_tier", lambda: "paid")

    await rule_engine.reconcile_hdhomerun_fallback_rules()

    assert mock_add.called
    passed_rule_data = mock_add.call_args[0][1]
    assert passed_rule_data["series_id"] == "EP_JEOP_999"

    rules = db.list_recording_rules(provider="builtin")
    assert rules == []


@pytest.mark.asyncio
async def test_reconcile_hdhomerun_fallback_rules_redirects_to_series_watch_on_free_account(
    client, tmp_db, monkeypatch
):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    payload = {"series_id": "auto", "channel": "4.1", "server": "hdhomerun", "title": "Jeopardy!"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.json()[0]["fallback_reason"] == "guide_series_id_missing"

    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_jeop",
                "channel_id": "ch_41",
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP_JEOP_999",
                "title": "Jeopardy!",
                "start_ts": time.time() + 3600,
                "end_ts": time.time() + 5400,
            }
        ]
    )

    mock_add = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)
    monkeypatch.setattr(hdhomerun_client, "resolve_account_tier", lambda: "free")
    from app import config

    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "true")

    await rule_engine.reconcile_hdhomerun_fallback_rules()

    # A free account's auto-record API would silently accept-but-never-execute
    # this, so reconciliation must not call it directly - it should instead
    # hand off to a local hdhomerun_series_watch row, which schedules single
    # airings (in the background, so maybe not yet).
    assert all(call.args[1].get("date_time") for call in mock_add.call_args_list)

    assert db.list_recording_rules(provider="builtin") == []
    watch_rules = db.list_recording_rules(provider="hdhomerun_series_watch")
    assert len(watch_rules) == 1
    assert watch_rules[0]["series_match_key"] == "EP_JEOP_999"


@pytest.mark.asyncio
async def test_reconcile_hdhomerun_fallback_rules_leaves_rule_in_place_when_still_unresolved(
    client, tmp_db, monkeypatch
):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    payload = {"series_id": "auto", "channel": "4.1", "server": "hdhomerun", "title": "Jeopardy!"}
    client.post("/api/dvr/recording-rules", json=payload)

    mock_add = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    await rule_engine.reconcile_hdhomerun_fallback_rules()

    assert not mock_add.called
    rules = db.list_recording_rules(provider="builtin")
    assert len(rules) == 1
    assert rules[0]["fallback_reason"] == "guide_series_id_missing"


def test_create_keyword_recording_rule_with_no_series_id_or_date_time(client, tmp_db):
    payload = {
        "title": "College Football",
        "title_match_mode": "exact",
        "keyword_query": "Ohio State",
    }
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    rules = response.json()
    assert len(rules) == 1
    rule = rules[0]
    assert rule["Title"] == "College Football"
    assert rule["TitleMatchMode"] == "exact"
    assert rule["KeywordQuery"] == "Ohio State"
    assert rule["provider"] == "builtin"

    # Round-trip via GET
    get_res = client.get("/api/dvr/recording-rules")
    assert get_res.status_code == 200
    fetched = get_res.json()[0]
    assert fetched["TitleMatchMode"] == "exact"
    assert fetched["KeywordQuery"] == "Ohio State"


def test_create_keyword_recording_rule_rejects_explicit_hdhomerun_server(client, tmp_db):
    payload = {
        "title": "College Football",
        "keyword_query": "Ohio State",
        "server": "hdhomerun",
    }
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 400
    assert "builtin" in response.json()["detail"].lower()


def test_create_contains_mode_recording_rule_rejects_explicit_hdhomerun_server(client, tmp_db):
    payload = {
        "title": "College Football",
        "title_match_mode": "contains",
        "server": "hdhomerun",
    }
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 400
    assert "builtin" in response.json()["detail"].lower()


def test_create_keyword_recording_rule_falls_through_to_builtin_despite_hdhomerun_priority(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_app_settings({"dvr_server_priority": "hdhomerun,builtin"})
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})

    mock_add = AsyncMock(return_value=[])
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    payload = {"title": "College Football", "keyword_query": "Ohio State"}
    response = client.post("/api/dvr/recording-rules", json=payload)
    assert response.status_code == 200
    assert not mock_add.called
    rules = response.json()
    assert len(rules) == 1
    assert rules[0]["provider"] == "builtin"


def test_recording_detail_probes_in_progress_recording_once_enough_data(client, tmp_db, tmp_path, monkeypatch):
    """An in-progress recording should surface real video/audio metadata
    (needed for the live audio-track/SAP menu and the playback-info panel)
    once media_probe.probe_in_progress finds enough data on disk, instead of
    the old hardcoded empty stub."""
    from app import media_probe as media_probe_module

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "in_progress.ts"
    video_file.write_bytes(b"MPEG-TS data" * 10000)

    now = time.time()
    db.create_recording(
        {
            "id": "rec_live",
            "title": "Live Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 60,
            "end_ts": now + 600,
            "file_path": str(video_file),
            "status": "recording",
        }
    )

    probe_result = {
        "video": {"codec": "mpeg2video", "width": 1280, "height": 720, "fps": 59.94},
        "audio": [{"index": 0, "codec": "ac3", "channels": 6, "language": "eng"}],
        "has_captions": True,
    }
    mock_probe = AsyncMock(return_value=probe_result)
    monkeypatch.setattr(media_probe_module, "probe_in_progress", mock_probe)

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_live", "start": now - 60},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["is_in_progress"] is True
    assert body["video"] == probe_result["video"]
    assert body["audio"] == probe_result["audio"]
    assert body["has_captions"] is True
    mock_probe.assert_awaited_once()

    # A second poll while still in-progress reuses the cached result rather
    # than probing again.
    response2 = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_live", "start": now - 60},
    )
    assert response2.status_code == 200
    assert response2.json()["video"] == probe_result["video"]
    mock_probe.assert_awaited_once()


def test_recording_detail_surfaces_transcode_preset_for_completed_recording(client, tmp_db, tmp_path):
    """The playback-info panel needs to know whether the server transcodes
    at all, and if so via which preset, to show "Direct passthrough" vs
    "Transcoding via {preset_label}"."""
    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local", "hwaccel": "software"}
    )

    video_file = tmp_path / "done.ts"
    video_file.write_bytes(b"MPEG-TS data")

    db.create_recording(
        {
            "id": "rec_done",
            "title": "Finished Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_done", "start": 1000.0, "record_end": 2000.0},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["is_in_progress"] is False
    assert body["transcode"] == {
        "transcoding": True,
        "preset": "software",
        "preset_label": "Software (libx264)",
        "hardware": False,
    }


def test_recording_detail_surfaces_direct_passthrough_when_transcoding_disabled(client, tmp_db, tmp_path):
    # Even with playback_mode="external" (direct passthrough for
    # /recording-stream), preset/hardware are still resolved: native clients'
    # /recording-stream-hls path always transcodes regardless of this
    # setting, so they need real preset info even when "transcoding" is False.
    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local", "playback_mode": "external"}
    )

    video_file = tmp_path / "in_progress.ts"
    video_file.write_bytes(b"MPEG-TS data")

    now = time.time()
    db.create_recording(
        {
            "id": "rec_live_passthrough",
            "title": "Live Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 60,
            "end_ts": now + 600,
            "file_path": str(video_file),
            "status": "recording",
        }
    )

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_live_passthrough", "start": now - 60},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["is_in_progress"] is True
    assert body["transcode"] == {
        "transcoding": False,
        "preset": "software",
        "preset_label": "Software (libx264)",
        "hardware": False,
    }


def test_recording_detail_surfaces_commercial_segments_from_edl_sidecar(client, tmp_db, tmp_path):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "with_edl.ts"
    video_file.write_bytes(b"MPEG-TS data")
    edl_file = video_file.with_suffix(".edl")
    edl_file.write_text("10 20 0\n50 65 0\n")

    db.create_recording(
        {
            "id": "rec_with_edl",
            "title": "Finished Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_with_edl", "start": 1000.0, "record_end": 2000.0},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["commercial_segments"] == [
        {"start_seconds": 10.0, "end_seconds": 20.0},
        {"start_seconds": 50.0, "end_seconds": 65.0},
    ]


def test_recording_detail_commercial_segments_empty_without_edl_sidecar(client, tmp_db, tmp_path):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "no_edl.ts"
    video_file.write_bytes(b"MPEG-TS data")

    db.create_recording(
        {
            "id": "rec_no_edl",
            "title": "Finished Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_no_edl", "start": 1000.0, "record_end": 2000.0},
    )
    assert response.status_code == 200
    assert response.json()["commercial_segments"] == []


def test_recording_detail_commercial_segments_empty_for_in_progress_without_filesystem_access(
    client, tmp_db, tmp_path, monkeypatch
):
    from app.dvr import edl_parser as edl_parser_module

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "in_progress_edl.ts"
    video_file.write_bytes(b"MPEG-TS data" * 10000)

    now = time.time()
    db.create_recording(
        {
            "id": "rec_live_edl",
            "title": "Live Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 60,
            "end_ts": now + 600,
            "file_path": str(video_file),
            "status": "recording",
        }
    )

    mock_parse = MagicMock(side_effect=AssertionError("comskip parsing must not run for in-progress recordings"))
    monkeypatch.setattr(edl_parser_module, "parse_edl_file", mock_parse)

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_live_edl", "start": now - 60},
    )
    assert response.status_code == 200
    assert response.json()["commercial_segments"] == []
    mock_parse.assert_not_called()


def test_recording_detail_commercial_segments_invalidate_on_edl_mtime_change(client, tmp_db, tmp_path):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "growing_edl.ts"
    video_file.write_bytes(b"MPEG-TS data")
    edl_file = video_file.with_suffix(".edl")
    edl_file.write_text("10 20 0\n")

    db.create_recording(
        {
            "id": "rec_growing_edl",
            "title": "Finished Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    params = {"url": str(video_file), "recording_id": "rec_growing_edl", "start": 1000.0, "record_end": 2000.0}

    first = client.get("/api/dvr/recording-detail", params=params)
    assert first.json()["commercial_segments"] == [{"start_seconds": 10.0, "end_seconds": 20.0}]

    # comskip finishes writing a fuller cutlist sometime after the recording
    # completed and was first probed; bump the mtime so the cache notices.
    edl_file.write_text("10 20 0\n30 45 0\n")
    new_mtime = edl_file.stat().st_mtime + 5
    os.utime(edl_file, (new_mtime, new_mtime))

    second = client.get("/api/dvr/recording-detail", params=params)
    assert second.json()["commercial_segments"] == [
        {"start_seconds": 10.0, "end_seconds": 20.0},
        {"start_seconds": 30.0, "end_seconds": 45.0},
    ]


def test_recording_detail_surfaces_commercial_segments_for_hdhomerun_recording_with_local_mount(
    client, tmp_db, tmp_path, monkeypatch
):
    """Once the comskip sweep (app.dvr.builtin.comskip) has tracked a
    HDHomeRun-DVR recording's local-mount filename and written its `.edl`
    sidecar, recording-detail must resolve and read it back - closing the
    loop described in the plan's step 5 (generating markers nobody can see
    isn't a complete fix)."""
    from app import media_probe as media_probe_module

    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_recordings_path": str(tmp_path)}
    )
    monkeypatch.setattr(media_probe_module, "probe", AsyncMock(return_value=None))

    video_file = tmp_path / "Show" / "Episode.mpg"
    video_file.parent.mkdir(parents=True)
    video_file.write_bytes(b"MPEG data")
    video_file.with_suffix(".edl").write_text("10 20 0\n")

    db.upsert_hdhomerun_comskip_status("hdhr_rec_1", "Show/Episode.mpg", "done", 1)

    response = client.get(
        "/api/dvr/recording-detail",
        params={
            "url": "/recorded/hdhr_rec_1",
            "recording_id": "hdhr_rec_1",
            "start": 1000.0,
            "record_end": 2000.0,
            "provider": "hdhomerun",
        },
    )
    assert response.status_code == 200
    assert response.json()["commercial_segments"] == [{"start_seconds": 10.0, "end_seconds": 20.0}]


def test_recording_detail_commercial_segments_empty_for_hdhomerun_without_recordings_path(
    client, tmp_db, tmp_path, monkeypatch
):
    """No `dvr_recordings_path` configured -> today's unchanged behavior:
    nothing to read, regardless of whether comskip ever ran."""
    from app import media_probe as media_probe_module

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local"})
    monkeypatch.setattr(media_probe_module, "probe", AsyncMock(return_value=None))

    db.upsert_hdhomerun_comskip_status("hdhr_rec_2", "Show/Episode.mpg", "done", 1)

    response = client.get(
        "/api/dvr/recording-detail",
        params={
            "url": "/recorded/hdhr_rec_2",
            "recording_id": "hdhr_rec_2",
            "start": 1000.0,
            "record_end": 2000.0,
            "provider": "hdhomerun",
        },
    )
    assert response.status_code == 200
    assert response.json()["commercial_segments"] == []


def test_recording_detail_commercial_segments_empty_for_hdhomerun_before_comskip_has_run(
    client, tmp_db, tmp_path, monkeypatch
):
    """`dvr_recordings_path` is configured, but neither this app's comskip
    sweep nor the DVR engine's own recordings list has a filename for this
    recording_id -> no way to locate a sidecar, same as the builtin "no .edl
    sidecar" case."""
    from app import media_probe as media_probe_module

    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_recordings_path": str(tmp_path)}
    )
    monkeypatch.setattr(media_probe_module, "probe", AsyncMock(return_value=None))
    monkeypatch.setattr(dvr_streaming.hdhomerun_client, "fetch_dvr_recordings", AsyncMock(return_value=[]))

    response = client.get(
        "/api/dvr/recording-detail",
        params={
            "url": "/recorded/hdhr_rec_3",
            "recording_id": "hdhr_rec_3",
            "start": 1000.0,
            "record_end": 2000.0,
            "provider": "hdhomerun",
        },
    )
    assert response.status_code == 200
    assert response.json()["commercial_segments"] == []


def test_recording_detail_surfaces_commercial_segments_for_hdhomerun_recording_not_yet_tracked_by_sweep(
    client, tmp_db, tmp_path, monkeypatch
):
    """A `.edl` can already exist next to a HDHomeRun-DVR recording that
    this app's own comskip sweep has never touched - e.g. a just-finished
    recording ahead of the sweep's next run, or one the DVR engine's own
    comskip support (or some other external process) already scanned.
    recording-detail must still find it by asking the DVR engine for this
    recording's filename directly, instead of only trusting its own
    `hdhomerun_comskip_status` tracking table."""
    from app import media_probe as media_probe_module

    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_recordings_path": str(tmp_path)}
    )
    monkeypatch.setattr(media_probe_module, "probe", AsyncMock(return_value=None))

    video_file = tmp_path / "Show" / "Episode.mpg"
    video_file.parent.mkdir(parents=True)
    video_file.write_bytes(b"MPEG data")
    video_file.with_suffix(".edl").write_text("10 20 0\n")

    monkeypatch.setattr(
        dvr_streaming.hdhomerun_client,
        "fetch_dvr_recordings",
        AsyncMock(return_value=[{"recording_id": "hdhr_rec_4", "filename": "Show/Episode.mpg"}]),
    )

    response = client.get(
        "/api/dvr/recording-detail",
        params={
            "url": "/recorded/hdhr_rec_4",
            "recording_id": "hdhr_rec_4",
            "start": 1000.0,
            "record_end": 2000.0,
            "provider": "hdhomerun",
        },
    )
    assert response.status_code == 200
    assert response.json()["commercial_segments"] == [{"start_seconds": 10.0, "end_seconds": 20.0}]


def test_recording_captions_serves_live_vtt_for_in_progress_recording(client, tmp_db, tmp_path, monkeypatch):
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline
    from app.dvr.media import captions_live

    video_file = tmp_path / "in_progress.ts"
    video_file.write_bytes(b"MPEG-TS data")

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_live",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_live"] = active_capture

    def fake_ensure_live_captions(recording_id, file_path, is_source_alive, capture_start_ts=None, channel=1):
        captions_live.live_captions_path(recording_id, channel).write_text(
            "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n"
        )

    monkeypatch.setattr(captions_live, "ensure_live_captions", fake_ensure_live_captions)

    try:
        response = client.get(
            "/api/dvr/recording-captions.vtt",
            params={"url": str(video_file), "recording_id": "rec_live", "record_end": now + 600},
        )
        assert response.status_code == 200
        assert "Hi" in response.text
    finally:
        capture_pipeline._active_captures.pop("rec_live", None)
        captions_live.live_captions_path("rec_live").unlink(missing_ok=True)


def test_recording_captions_404_when_capture_gone(client, tmp_db, tmp_path):
    response = client.get(
        "/api/dvr/recording-captions.vtt",
        params={"url": str(tmp_path / "gone.ts"), "recording_id": "rec_gone", "record_end": time.time() + 600},
    )
    assert response.status_code == 404


def test_recording_captions_track2_routes_to_channel2_path(client, tmp_db, tmp_path, monkeypatch):
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline
    from app.dvr.media import captions_live

    video_file = tmp_path / "in_progress.ts"
    video_file.write_bytes(b"MPEG-TS data")

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_live",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_live"] = active_capture

    received_channels: list[int] = []

    def fake_ensure_live_captions(recording_id, file_path, is_source_alive, capture_start_ts=None, channel=1):
        received_channels.append(channel)
        captions_live.live_captions_path(recording_id, channel).write_text(
            "WEBVTT\n\n00:00:05.000 --> 00:00:06.000\nSegunda\n"
        )

    monkeypatch.setattr(captions_live, "ensure_live_captions", fake_ensure_live_captions)

    try:
        response = client.get(
            "/api/dvr/recording-captions.vtt",
            params={"url": str(video_file), "recording_id": "rec_live", "record_end": now + 600, "track": 2},
        )
        assert response.status_code == 200
        assert "Segunda" in response.text
        assert received_channels == [2]
    finally:
        capture_pipeline._active_captures.pop("rec_live", None)
        captions_live.live_captions_path("rec_live", channel=2).unlink(missing_ok=True)


def test_recording_captions_invalid_track_returns_400(client, tmp_db, tmp_path):
    response = client.get(
        "/api/dvr/recording-captions.vtt",
        params={
            "url": str(tmp_path / "whatever.ts"),
            "recording_id": "rec_x",
            "record_end": time.time() + 600,
            "track": 3,
        },
    )
    assert response.status_code == 400


def test_media_made_from_a_recording_is_checked_for_changes(client, tmp_db, tmp_path, monkeypatch):
    from app.api import dvr_streaming

    made = tmp_path / "made"
    made.write_text("WEBVTT\n")

    async def fake_captions(*_args):
        return made

    async def fake_sprite(*_args):
        return made, made

    async def fake_settings():
        return {}

    monkeypatch.setattr(dvr_streaming, "get_hdhomerun_settings", fake_settings)
    monkeypatch.setattr(dvr_streaming, "_resolve_target_media_url", lambda *_args: "x.ts")
    monkeypatch.setattr(dvr_streaming, "_resolved_thumbnail_sprite", fake_sprite)
    monkeypatch.setattr(dvr_streaming.captions_static, "generate_captions_vtt", fake_captions)

    params = {"url": "x.ts", "recording_id": "rec_done", "record_end": time.time() - 10}
    for path in ("recording-captions.vtt", "recording-thumbnails/rec_done.vtt", "recording-thumbnails/rec_done.jpg"):
        response = client.get(f"/api/dvr/{path}", params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"


def test_recording_captions_track2_404_for_finished_recording(client, tmp_db, tmp_path):
    video_file = tmp_path / "done.ts"
    video_file.write_bytes(b"MPEG-TS data")

    response = client.get(
        "/api/dvr/recording-captions.vtt",
        params={
            "url": str(video_file),
            "recording_id": "rec_done",
            "record_end": time.time() - 10,
            "track": 2,
        },
    )
    assert response.status_code == 404


def test_recording_detail_secondary_captions_reflects_track2_status(client, tmp_db, tmp_path, monkeypatch):
    from app import media_probe as media_probe_module
    from app.dvr.media import captions_live

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "in_progress.ts"
    video_file.write_bytes(b"MPEG-TS data" * 10000)

    now = time.time()
    probe_result = {"video": None, "audio": [], "has_captions": False}
    monkeypatch.setattr(media_probe_module, "probe_in_progress", AsyncMock(return_value=probe_result))
    monkeypatch.setattr(captions_live, "live_caption_track2_status", lambda recording_id: "unknown")

    response = client.get(
        "/api/dvr/recording-detail",
        params={"url": str(video_file), "recording_id": "rec_live_secondary", "start": now - 60},
    )
    assert response.status_code == 200
    assert response.json()["secondary_captions"] == "unknown"

    # Finished recordings never report a secondary track, regardless of
    # captions_live state - only live recordings run the channel-2 pipeline.
    db.create_recording(
        {
            "id": "rec_done_secondary",
            "title": "Finished Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(video_file),
            "status": "completed",
        }
    )
    response2 = client.get(
        "/api/dvr/recording-detail",
        params={
            "url": str(video_file),
            "recording_id": "rec_done_secondary",
            "start": 1000.0,
            "record_end": 2000.0,
        },
    )
    assert response2.status_code == 200
    assert response2.json()["secondary_captions"] is None


def _fake_transcode_process() -> MagicMock:
    proc = MagicMock()
    proc.returncode = None
    proc.terminate = MagicMock()
    proc.wait = AsyncMock(return_value=0)
    proc.stdin = MagicMock()
    proc.stdin.write = MagicMock()
    proc.stdin.drain = AsyncMock()
    proc.stdin.close = MagicMock()
    proc.stdout = MagicMock()
    proc.stdout.read = AsyncMock(side_effect=[b"chunk", b""])
    proc.stderr = MagicMock()
    proc.stderr.read = AsyncMock(return_value=b"")
    return proc


def test_resolve_target_media_url_trusts_path_inside_recordings_dir(tmp_db, tmp_path):
    video_file = tmp_path / "trusted_recording.ts"
    video_file.write_bytes(b"video-bytes")

    resolved = dvr_streaming._resolve_target_media_url({"tuner_host": "", "dvr_host": ""}, str(video_file))

    assert resolved == str(video_file)


def test_resolve_target_media_url_does_not_trust_path_outside_recordings_dir(tmp_db, tmp_path_factory):
    """Regression test for an arbitrary local file read: a client-supplied
    `url` pointing at a real file outside RECORDINGS_DIR (e.g.
    `url=/app/backend/secret.key`) must never be returned as the resolved
    local path, even though the file genuinely exists on disk - see
    _resolve_target_media_url's containment check against RECORDINGS_DIR."""
    outside_dir = tmp_path_factory.mktemp("outside_recordings_dir")
    secret_like_file = outside_dir / "secret.key"
    secret_like_file.write_bytes(b"super-secret-key-material")

    resolved = dvr_streaming._resolve_target_media_url({"tuner_host": "", "dvr_host": ""}, str(secret_like_file))

    assert resolved != str(secret_like_file.resolve())


def test_recording_stream_proceeds_immediately_once_capture_has_data(client, tmp_db, tmp_path, monkeypatch):
    """A viewer attaching to a capture that's already been writing for a
    while (the common case) shouldn't be slowed down at all by the new
    pre-flight readiness check - the file is already well past the ready
    threshold, so it should pass on the very first check."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "live.ts"
    video_file.write_bytes(b"x" * (dvr_streaming._LIVE_CAPTURE_READY_MIN_BYTES + 1))

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_ready",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_ready"] = active_capture

    spawn_mock = AsyncMock(side_effect=lambda *a, **kw: _fake_transcode_process())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_mock)

    try:
        response = client.get(
            "/api/dvr/recording-stream",
            params={"url": str(video_file), "recording_id": "rec_ready"},
        )
        assert response.status_code == 200
    finally:
        capture_pipeline._active_captures.pop("rec_ready", None)


@pytest.mark.asyncio
async def test_recording_stream_spawn_failure_502s_stops_pump_and_skips_hwaccel_probe(tmp_db, tmp_path, monkeypatch):
    """Reproduces a tail-follow (live) recording-stream whose downstream
    transcode ffmpeg fails to produce any output: the 502 detail should carry
    the real ffmpeg-stderr-derived reason, the tail-follow pump feeding that
    ffmpeg's stdin must be torn down (stop_pump), and - since this is the
    recording-stream path, not live-channel streaming - the hwaccel
    diagnostic probe must never run (see the 3d scope decision: recording
    failures aren't hardware-preset-enriched).

    Calls the route function directly rather than through TestClient: the
    background tasks under test (drain/terminate/stop_pump, all fired via
    run_in_background) need to be awaited deterministically afterward, which
    only works reliably when they're scheduled on this test's own event
    loop rather than on TestClient's separate portal loop/thread.
    """
    from fastapi import HTTPException

    from app import hwaccel, subprocess_streaming
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "live_failing.ts"
    video_file.write_bytes(b"x" * (dvr_streaming._LIVE_CAPTURE_READY_MIN_BYTES + 1))

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_spawn_fail",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_spawn_fail"] = active_capture

    proc = MagicMock()
    proc.returncode = 1
    proc.terminate = MagicMock()
    proc.wait = AsyncMock(return_value=1)
    proc.stdin = MagicMock()
    proc.stdin.close = MagicMock()
    proc.stdout = MagicMock()
    proc.stdout.read = AsyncMock(return_value=b"")
    proc.stderr = MagicMock()
    proc.stderr.read = AsyncMock(side_effect=[b"downstream ffmpeg exploded", b""])
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))

    async def fake_pump_tail_follow(file_path, writer, stop_event, is_alive, *, start_offset_bytes=None):
        await stop_event.wait()

    monkeypatch.setattr(subprocess_streaming, "pump_tail_follow", fake_pump_tail_follow)

    background_tasks: list[asyncio.Task] = []

    def tracking_run_in_background(coro):
        task = asyncio.ensure_future(coro)
        background_tasks.append(task)
        return task

    monkeypatch.setattr(subprocess_streaming, "run_in_background", tracking_run_in_background)

    mock_probe = AsyncMock()
    monkeypatch.setattr(hwaccel, "probe_transcode", mock_probe)

    try:
        fake_request = SimpleNamespace(url=f"/api/dvr/recording-stream?url={video_file}&recording_id=rec_spawn_fail")
        with pytest.raises(HTTPException) as exc_info:
            await dvr_streaming.stream_recording(fake_request, url=str(video_file), recording_id="rec_spawn_fail")

        assert exc_info.value.status_code == 502
        detail = exc_info.value.detail
        assert "Could not start streaming recording" in detail
        assert "downstream ffmpeg exploded" in detail

        assert len(background_tasks) == 3  # drain_stderr_tail, terminate_process, stop_pump
        await asyncio.gather(*background_tasks)

        assert proc.stdin.close.called, "stop_pump should have closed the transcode ffmpeg's stdin"
        mock_probe.assert_not_awaited()
    finally:
        capture_pipeline._active_captures.pop("rec_spawn_fail", None)


async def _wait_until(condition, *, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.01)
    return condition()


@pytest.mark.asyncio
async def test_recording_stream_terminates_stalled_ffmpeg_when_viewer_disconnects(tmp_db, tmp_path):
    """A viewer that drops off an in-progress recording must not leave its
    transcode ffmpeg (and the tail-follow pump on the shared capture) running.
    The fake ffmpeg writes one chunk and then stalls, as a transcoder waiting
    on more live input does, so a blocking stdout read would never return:
    the stream has to notice the disconnect on its own and tear down."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "live_disconnect.ts"
    video_file.write_bytes(b"x" * (dvr_streaming._LIVE_CAPTURE_READY_MIN_BYTES + 1))

    now = time.time()
    capture_pipeline._active_captures["rec_disconnect"] = ActiveCapture(
        recording_id="rec_disconnect",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )

    stalled = asyncio.Event()

    async def stdout_read(_n):
        if not stalled.is_set():
            stalled.set()
            return b"first"
        await asyncio.Event().wait()  # ffmpeg waiting on more input, forever

    proc = _fake_transcode_process()
    proc.stdout.read = AsyncMock(side_effect=stdout_read)

    def _terminate():
        proc.returncode = -15

    proc.terminate = MagicMock(side_effect=_terminate)

    request = SimpleNamespace(
        url="/api/dvr/recording-stream?url=x&recording_id=rec_disconnect",
        is_disconnected=AsyncMock(return_value=True),
    )
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
            response = await dvr_streaming.stream_recording(request, url=str(video_file), recording_id="rec_disconnect")
        body = response.body_iterator
        assert await asyncio.wait_for(anext(body), timeout=2) == b"first"
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(body), timeout=5)

        assert await _wait_until(lambda: proc.terminate.called), "ffmpeg was left running after the disconnect"
        assert await _wait_until(lambda: proc.stdin.close.called), "the tail-follow pump was left running"
    finally:
        capture_pipeline._active_captures.pop("rec_disconnect", None)


def test_recording_stream_502s_without_spawning_ffmpeg_when_capture_stays_empty(client, tmp_db, tmp_path, monkeypatch):
    """Reproduces the real-world race: a viewer requests a stream for a
    recording_id whose capture was just registered (see
    CapturePipeline.start_capture, which adds the ActiveCapture the instant
    the writer ffmpeg is spawned - before it has locked the tuner or written
    a single byte). The pre-flight wait should time out and fail fast with a
    clear cause, and - critically - should never spawn the downstream
    transcode ffmpeg at all, since there's nothing yet for it to read."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "just_started.ts"
    video_file.write_bytes(b"")  # writer hasn't flushed anything yet

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_empty",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_empty"] = active_capture

    monkeypatch.setattr(dvr_streaming, "_LIVE_CAPTURE_READY_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(dvr_streaming, "_LIVE_CAPTURE_READY_POLL_SECONDS", 0.01)
    spawn_mock = AsyncMock(side_effect=lambda *a, **kw: _fake_transcode_process())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_mock)

    try:
        response = client.get(
            "/api/dvr/recording-stream",
            params={"url": str(video_file), "recording_id": "rec_empty"},
        )
        assert response.status_code == 502
        assert "tuner did not produce any data" in response.json()["detail"]
        spawn_mock.assert_not_awaited()
    finally:
        capture_pipeline._active_captures.pop("rec_empty", None)


def test_recording_stream_fails_fast_with_real_reason_when_writer_ffmpeg_already_exited(
    client, tmp_db, tmp_path, monkeypatch
):
    """A writer ffmpeg that dies immediately (bad channel, tuner refused the
    connection, network unreachable, etc.) should fail the request right
    away with its real stderr in the 502 detail, not sit through the full
    pre-flight timeout only to report a generic 'no data' message - see
    CapturePipeline.start_capture, which never notices its own writer
    process has exited (only stop_capture() removes an ActiveCapture)."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "writer_died.ts"
    video_file.write_bytes(b"")  # writer exited before writing anything

    writer_process = MagicMock()
    writer_process.returncode = 1
    writer_process.wait = AsyncMock(return_value=1)

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_writer_died",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=writer_process,
        stderr_tail=bytearray(b"Connection refused - could not connect to tuner"),
    )
    active_capture.stderr_drain_done.set()
    capture_pipeline._active_captures["rec_writer_died"] = active_capture

    spawn_mock = AsyncMock(side_effect=lambda *a, **kw: _fake_transcode_process())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_mock)

    try:
        start = time.monotonic()
        response = client.get(
            "/api/dvr/recording-stream",
            params={"url": str(video_file), "recording_id": "rec_writer_died"},
        )
        elapsed = time.monotonic() - start

        assert response.status_code == 502
        detail = response.json()["detail"]
        assert "tuner did not produce any data" in detail
        assert "Connection refused" in detail
        # Should fail on the very first poll, nowhere near the 20s timeout.
        assert elapsed < 5
        spawn_mock.assert_not_awaited()
    finally:
        capture_pipeline._active_captures.pop("rec_writer_died", None)


def test_recording_stream_repeat_request_after_502_fails_fast_without_respawning(client, tmp_db, tmp_path, monkeypatch):
    """The web player re-requests the exact same URL right after a failed
    stream to read the 502 detail its player library discarded (see
    frontend/src/lib/mpegts-player.ts). That only works as intended if the
    repeat request doesn't redo the slow tuner-readiness wait. Proven here by
    removing the ActiveCapture between the two requests - without the cache,
    the second request would take a completely different code path (and
    would spawn the transcode ffmpeg) instead of reproducing the same 502."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "just_started.ts"
    video_file.write_bytes(b"")

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_empty",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_empty"] = active_capture

    monkeypatch.setattr(dvr_streaming, "_LIVE_CAPTURE_READY_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(dvr_streaming, "_LIVE_CAPTURE_READY_POLL_SECONDS", 0.01)
    spawn_mock = AsyncMock(side_effect=lambda *a, **kw: _fake_transcode_process())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_mock)

    try:
        params = {"url": str(video_file), "recording_id": "rec_empty"}
        first = client.get("/api/dvr/recording-stream", params=params)
        assert first.status_code == 502

        capture_pipeline._active_captures.pop("rec_empty", None)

        second = client.get("/api/dvr/recording-stream", params=params)
        assert second.status_code == 502
        assert second.json()["detail"] == first.json()["detail"]
        spawn_mock.assert_not_awaited()
    finally:
        capture_pipeline._active_captures.pop("rec_empty", None)


def test_recording_stream_waits_for_readiness_when_capture_file_not_yet_created(client, tmp_db, tmp_path, monkeypatch):
    """Reproduces the live-TV-from-the-guide regression: start_watch registers
    the ActiveCapture and DB row (see CapturePipeline.start_capture) before
    the writer ffmpeg has even created the file on disk - not merely before
    it's flushed any bytes. _resolve_target_media_url must not treat a
    not-yet-created file on an active capture as a deleted recording; it
    should fall through to the normal readiness wait and time out with the
    usual "tuner did not produce any data" 502, not an immediate 404."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "not_created_yet.ts"  # writer hasn't even created this file yet

    now = time.time()
    db.create_recording(
        {
            "id": "rec_not_created",
            "title": "Live Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now,
            "end_ts": now + 600,
            "file_path": str(video_file),
            "status": "recording",
        }
    )
    active_capture = ActiveCapture(
        recording_id="rec_not_created",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_not_created"] = active_capture

    monkeypatch.setattr(dvr_streaming, "_LIVE_CAPTURE_READY_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(dvr_streaming, "_LIVE_CAPTURE_READY_POLL_SECONDS", 0.01)
    spawn_mock = AsyncMock(side_effect=lambda *a, **kw: _fake_transcode_process())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_mock)

    try:
        response = client.get(
            "/api/dvr/recording-stream",
            params={"url": str(video_file), "recording_id": "rec_not_created"},
        )
        assert response.status_code == 502
        assert "tuner did not produce any data" in response.json()["detail"]
        spawn_mock.assert_not_awaited()
    finally:
        capture_pipeline._active_captures.pop("rec_not_created", None)


def test_recording_stream_404s_when_inactive_recording_file_missing(client, tmp_db, tmp_path):
    """A completed (non-active) recording whose file has been deleted off
    disk should still get the clear 404, not the live-capture pass-through -
    guards the original fix this regression test's siblings were narrowing."""
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "deleted.ts"  # never created

    now = time.time()
    db.create_recording(
        {
            "id": "rec_deleted",
            "title": "Old Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 3000,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    response = client.get(
        "/api/dvr/recording-stream",
        params={"url": str(video_file), "recording_id": "rec_deleted"},
    )
    assert response.status_code == 404
    assert "no longer exists on disk" in response.json()["detail"]


def test_resolve_target_media_url_404s_for_unknown_recording_id_without_official_dvr(tmp_db):
    """A recording_id with no matching builtin-DVR row (deleted, stale client
    cache, or bogus) must not be treated as an official HDHomeRun DVR
    recording id when no official DVR is even configured - that used to fall
    through to hdhomerun_client.resolve_recording_url and build a URL against
    the tuner host on dvr_port's default (50000), producing an opaque 404
    from a device that was never the intended target."""
    from app.errors import NotFoundError

    settings = {"tuner_host": "hdhomerun.local"}  # tuner only, no dvr_host
    with pytest.raises(NotFoundError) as exc_info:
        dvr_streaming._resolve_target_media_url(settings, "/recorded/rec_missing", "rec_missing")
    assert exc_info.value.status_code == 404


def test_resolve_target_media_url_still_falls_through_when_official_dvr_configured(tmp_db, monkeypatch):
    """The same 'no local row' case must still resolve normally against the
    official HDHomeRun DVR when one is actually configured - this really is
    an official-DVR recording id, not a builtin one, and this path must not
    regress."""
    settings = {"tuner_host": "hdhomerun.local", "dvr_host": "dvr.local", "dvr_port": 50000}
    mock_resolve = MagicMock(return_value="http://dvr.local:50000/recorded/off_1")
    monkeypatch.setattr(dvr_api.hdhomerun_client, "resolve_recording_url", mock_resolve)

    result = dvr_streaming._resolve_target_media_url(settings, "/recorded/off_1", "off_1")

    assert result == "http://dvr.local:50000/recorded/off_1"
    mock_resolve.assert_called_once_with(settings, "/recorded/off_1")


def test_resolve_target_media_url_404s_for_builtin_provider_even_with_official_dvr_configured(tmp_db, monkeypatch):
    """A client-tagged builtin recording whose row is missing locally (e.g. a
    stale client cache) must 404 with a clear local error - never fall
    through to the official DVR - even when one is configured. Regression
    test for the reported bug: a builtin recording was silently routed to
    the HDHomeRun DVR server (a 404 from port 50000) because the old
    fallthrough was only gated on whether an official DVR was configured at
    all, not on which server the recording actually belonged to."""
    from app.errors import NotFoundError

    settings = {"tuner_host": "hdhomerun.local", "dvr_host": "dvr.local", "dvr_port": 50000}
    mock_resolve = MagicMock(return_value="http://dvr.local:50000/recorded/rec_missing")
    monkeypatch.setattr(dvr_api.hdhomerun_client, "resolve_recording_url", mock_resolve)

    with pytest.raises(NotFoundError) as exc_info:
        dvr_streaming._resolve_target_media_url(settings, "/recorded/rec_missing", "rec_missing", provider="builtin")

    assert exc_info.value.status_code == 404
    mock_resolve.assert_not_called()


def test_resolve_target_media_url_falls_through_for_hdhomerun_provider(tmp_db, monkeypatch):
    """A client-tagged official-DVR recording must resolve against the
    official DVR as normal."""
    settings = {"tuner_host": "hdhomerun.local", "dvr_host": "dvr.local", "dvr_port": 50000}
    mock_resolve = MagicMock(return_value="http://dvr.local:50000/recorded/off_1")
    monkeypatch.setattr(dvr_api.hdhomerun_client, "resolve_recording_url", mock_resolve)

    result = dvr_streaming._resolve_target_media_url(settings, "/recorded/off_1", "off_1", provider="hdhomerun")

    assert result == "http://dvr.local:50000/recorded/off_1"
    mock_resolve.assert_called_once_with(settings, "/recorded/off_1")


def test_resolve_target_media_url_rejects_relative_traversal_string(tmp_db, tmp_path, monkeypatch):
    """A classic `../../etc/passwd`-style *relative* traversal string must
    be rejected the same way an absolute path outside RECORDINGS_DIR is -
    the containment check must not be foolable just because the input has
    no leading slash. RECORDINGS_DIR is tmp_path (see conftest's
    _isolate_recordings_dir); the traversal string below is a real relative
    path, from tmp_path, up and back down into a sibling directory outside
    it."""
    outside_dir = tmp_path.parent / "outside_traversal"
    outside_dir.mkdir(exist_ok=True)
    secret_file = outside_dir / "passwd"
    secret_file.write_bytes(b"root:x:0:0:root:/root:/bin/bash")

    traversal_url = os.path.relpath(secret_file, tmp_path)
    assert traversal_url.startswith("..")

    monkeypatch.chdir(tmp_path)
    resolved = dvr_streaming._resolve_target_media_url({"tuner_host": "", "dvr_host": ""}, traversal_url)

    assert resolved != str(secret_file.resolve())


def test_resolve_local_media_path_for_edl_returns_local_path_when_file_exists(tmp_db, tmp_path):
    """For a builtin (non-hdhomerun) recording, `target_url` itself is the
    local comskip-adjacent file path - it must be returned as-is when that
    file exists."""
    video_file = tmp_path / "recording.ts"
    video_file.write_bytes(b"video-bytes")

    result = dvr_streaming._resolve_local_media_path_for_edl(str(video_file), "rec_1", "builtin", {}, None)

    assert result == video_file


def test_resolve_local_media_path_for_edl_returns_none_when_file_missing(tmp_db, tmp_path):
    missing_file = tmp_path / "does_not_exist.ts"

    result = dvr_streaming._resolve_local_media_path_for_edl(str(missing_file), "rec_1", "builtin", {}, None)

    assert result is None


def test_resolve_local_media_path_for_edl_returns_none_without_dvr_recordings_path(tmp_db):
    """A hdhomerun-provider recording with no configured local DVR mount
    can't be resolved to a local path at all - must return None rather than
    raise or guess a path."""
    result = dvr_streaming._resolve_local_media_path_for_edl(
        "http://dvr.local:50000/recorded/off_1", "off_1", "hdhomerun", {}, "off_1.ts"
    )

    assert result is None


def test_resolve_local_media_path_for_edl_resolves_hdhomerun_mount(tmp_db, tmp_path):
    """A hdhomerun-provider recording with a configured local DVR mount
    resolves via the filename reported by the DVR engine, joined onto that
    mount - mirroring app.dvr.builtin.comskip.resolve_hdhomerun_local_path's
    own containment guard (which this function delegates to)."""
    recordings_path = tmp_path / "dvr_mount"
    recordings_path.mkdir()
    recorded_file = recordings_path / "Show Name 2024-01-01.ts"
    recorded_file.write_bytes(b"video-bytes")

    result = dvr_streaming._resolve_local_media_path_for_edl(
        "http://dvr.local:50000/recorded/off_1",
        "off_1",
        "hdhomerun",
        {"dvr_recordings_path": str(recordings_path)},
        "Show Name 2024-01-01.ts",
    )

    assert result == recorded_file


def _spy_on_build_ffmpeg_args(monkeypatch, captured_kwargs: dict):
    real_build = dvr_streaming.transcoding.build_ffmpeg_args

    def _spy(*args, **kwargs):
        captured_kwargs.update(kwargs)
        return real_build(*args, **kwargs)

    monkeypatch.setattr(dvr_streaming.transcoding, "build_ffmpeg_args", _spy)


def test_recording_stream_hls_uses_vod_packaging_for_completed_recording(client, tmp_db, tmp_path, monkeypatch):
    """A finished recording (no active capture) must be packaged with a real
    VOD playlist covering the whole file - not the live-style rolling window
    - so AVPlayer can scrub past the first ~24s. See transcoding.HLS_FLAGS_VOD."""
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "finished.ts"
    video_file.write_bytes(b"x" * 1024)

    now = time.time()
    db.create_recording(
        {
            "id": "rec_finished",
            "title": "Finished Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 3000,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    captured_kwargs: dict = {}
    _spy_on_build_ffmpeg_args(monkeypatch, captured_kwargs)

    fake_session = MagicMock()
    fake_session.session_id = "sess_vod"
    monkeypatch.setattr(dvr_streaming.hls_streaming, "create_session", AsyncMock(return_value=fake_session))

    response = client.post(
        "/api/dvr/recording-stream-hls",
        json={"url": str(video_file), "recording_id": "rec_finished"},
    )
    assert response.status_code == 200
    assert captured_kwargs["hls_vod"] is True


def test_recording_stream_hls_uses_live_style_packaging_for_active_capture(client, tmp_db, tmp_path, monkeypatch):
    """An in-progress recording/live watch (an active capture exists) must
    keep the existing rolling live-style HLS window - only a completed
    recording gets VOD packaging (regression guard for Fix 1)."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "live.ts"
    video_file.write_bytes(b"x" * (dvr_streaming._LIVE_CAPTURE_READY_MIN_BYTES + 1))

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_live_hls",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 60,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_live_hls"] = active_capture

    captured_kwargs: dict = {}
    _spy_on_build_ffmpeg_args(monkeypatch, captured_kwargs)

    fake_session = MagicMock()
    fake_session.session_id = "sess_live"

    async def _fake_create_session(*args, **kwargs):
        on_process_spawned = kwargs["on_process_spawned"]
        on_process_spawned(_fake_transcode_process())
        return fake_session

    monkeypatch.setattr(dvr_streaming.hls_streaming, "create_session", _fake_create_session)
    monkeypatch.setattr(dvr_streaming, "pump_tail_follow", AsyncMock(return_value=None))

    try:
        response = client.post(
            "/api/dvr/recording-stream-hls",
            json={"url": str(video_file), "recording_id": "rec_live_hls"},
        )
        assert response.status_code == 200
        assert captured_kwargs["hls_vod"] is False
    finally:
        capture_pipeline._active_captures.pop("rec_live_hls", None)


def test_recording_stream_hls_for_cast_returns_token_scoped_playlist_url(client, tmp_db, tmp_path, monkeypatch):
    """A Google Cast sender passes for_cast=true on the DVR HLS entry point
    too - same cast-token scoping as api/streaming.py's stream_channel_hls."""
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "finished.ts"
    video_file.write_bytes(b"x" * 1024)

    now = time.time()
    db.create_recording(
        {
            "id": "rec_cast",
            "title": "Cast Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 3000,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    fake_session = MagicMock()
    fake_session.session_id = "sess_dvr_cast"
    create_session_mock = AsyncMock(return_value=fake_session)
    monkeypatch.setattr(dvr_streaming.hls_streaming, "create_session", create_session_mock)

    response = client.post(
        "/api/dvr/recording-stream-hls",
        json={"url": str(video_file), "recording_id": "rec_cast", "for_cast": True},
    )

    assert response.status_code == 200
    body = response.json()
    cast_token = create_session_mock.await_args.kwargs["cast_token"]
    assert cast_token is not None
    assert body["playlist_url"] == f"/api/hls/sess_dvr_cast/{cast_token}/playlist.m3u8"


def test_recording_stream_hls_without_for_cast_omits_cast_token(client, tmp_db, tmp_path, monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "finished.ts"
    video_file.write_bytes(b"x" * 1024)

    now = time.time()
    db.create_recording(
        {
            "id": "rec_no_cast",
            "title": "No Cast Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 3600,
            "end_ts": now - 3000,
            "file_path": str(video_file),
            "status": "completed",
        }
    )

    fake_session = MagicMock()
    fake_session.session_id = "sess_dvr_native"
    create_session_mock = AsyncMock(return_value=fake_session)
    monkeypatch.setattr(dvr_streaming.hls_streaming, "create_session", create_session_mock)

    response = client.post(
        "/api/dvr/recording-stream-hls",
        json={"url": str(video_file), "recording_id": "rec_no_cast"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["playlist_url"] == "/api/hls/sess_dvr_native/playlist.m3u8"
    assert create_session_mock.await_args.kwargs["cast_token"] is None


def test_estimate_byte_offset_aligns_to_ts_packet_boundary(tmp_path, monkeypatch):
    """`_estimate_byte_offset`'s raw seconds->bytes arithmetic almost never
    lands on a 188-byte MPEG-TS packet boundary; feeding pump_tail_follow an
    unaligned offset desyncs every subsequent packet it reads and corrupts
    the downstream ffmpeg's parse (regression guard for the 502-on-resume
    bug: 'Invalid frame dimensions 0x0' / 'PES packet size mismatch')."""
    video_file = tmp_path / "cap.ts"
    video_file.write_bytes(b"x" * 10_000)

    fixed_now = 1_700_000_000.0
    monkeypatch.setattr(dvr_api.time, "time", lambda: fixed_now)

    capture = MagicMock()
    capture.file_path = video_file
    capture.start_ts = fixed_now - 10  # elapsed=10s, file_size=10000 -> 1000 B/s

    # target_start_seconds=1.0 -> raw arithmetic offset is 1000, which is NOT
    # a multiple of 188 (1000 / 188 = 5.319...) - this is exactly the case
    # that previously corrupted playback.
    offset = dvr_streaming._estimate_byte_offset(capture, 1.0)
    assert offset == 940  # (1000 // 188) * 188
    assert offset % dvr_streaming._TS_PACKET_SIZE == 0
    assert offset <= 1000


def test_recording_stream_hls_aligns_resume_offset_to_ts_packet_boundary(client, tmp_db, tmp_path, monkeypatch):
    """Resuming/scrubbing into a still-recording capture must hand
    pump_tail_follow a 188-byte-aligned start_offset_bytes - an unaligned
    offset is what caused 'PES packet size mismatch' / 'Packet corrupt'
    ffmpeg errors and a 502 on recording resume (regression guard)."""
    from app.dvr.builtin.capture import ActiveCapture, capture_pipeline

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local"})

    video_file = tmp_path / "live.ts"
    video_file.write_bytes(b"x" * (dvr_streaming._LIVE_CAPTURE_READY_MIN_BYTES + 1_000))

    now = time.time()
    active_capture = ActiveCapture(
        recording_id="rec_resume",
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title="Live Show",
        episode_title=None,
        season_number=None,
        episode_number=None,
        start_ts=now - 10,
        end_ts=now + 600,
        file_path=video_file,
        image_url=None,
        process=None,
    )
    capture_pipeline._active_captures["rec_resume"] = active_capture

    captured_kwargs: dict = {}
    _spy_on_build_ffmpeg_args(monkeypatch, captured_kwargs)

    fake_session = MagicMock()
    fake_session.session_id = "sess_resume"

    async def _fake_create_session(*args, **kwargs):
        on_process_spawned = kwargs["on_process_spawned"]
        on_process_spawned(_fake_transcode_process())
        return fake_session

    monkeypatch.setattr(dvr_streaming.hls_streaming, "create_session", _fake_create_session)

    pump_kwargs: dict = {}

    async def _fake_pump_tail_follow(*args, **kwargs):
        pump_kwargs.update(kwargs)
        return None

    monkeypatch.setattr(dvr_streaming, "pump_tail_follow", _fake_pump_tail_follow)

    try:
        response = client.post(
            "/api/dvr/recording-stream-hls",
            json={"url": str(video_file), "recording_id": "rec_resume", "start": 1.0},
        )
        assert response.status_code == 200
        offset = pump_kwargs.get("start_offset_bytes")
        assert offset is not None
        assert offset % dvr_streaming._TS_PACKET_SIZE == 0
    finally:
        capture_pipeline._active_captures.pop("rec_resume", None)


def test_recording_stream_direct_mode_forces_transcode_when_audio_index_provided(client, tmp_db, tmp_path, monkeypatch):
    """When playback_mode is external/direct, requesting audio_index must route
    through ffmpeg transcoding so the stream mapping actually occurs."""
    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local", "playback_mode": "external"}
    )
    video_file = tmp_path / "finished_direct.ts"
    video_file.write_bytes(b"MPEG-TS data" * 100)

    spawn_mock = AsyncMock(side_effect=lambda *a, **kw: _fake_transcode_process())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_mock)

    response = client.get(
        "/api/dvr/recording-stream",
        params={"url": str(video_file), "audio_index": 1},
    )
    assert response.status_code == 200
    assert spawn_mock.called
    args = list(spawn_mock.call_args[0])
    assert "-map" in args
    assert "0:v:0" in args
    assert "0:a:1" in args


def _seed_duplicate(rec_id: str, file_path: str, *, size: int = 100, status: str = "completed"):
    db.create_recording(
        {
            "id": rec_id,
            "title": "Jeopardy!",
            "episode_title": "Game 1",
            "season_number": 40,
            "episode_number": 1,
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": file_path,
            "file_size_bytes": size,
            "status": status,
        }
    )


def test_list_duplicate_recordings(client, tmp_db):
    _seed_duplicate("dup_a", "/tmp/dup_a.ts", size=100)
    _seed_duplicate("dup_b", "/tmp/dup_b.ts", size=900)
    _seed_duplicate("dup_live", "/tmp/dup_live.ts", status="recording")

    response = client.get("/api/dvr/recordings/duplicates")
    assert response.status_code == 200
    groups = response.json()
    assert len(groups) == 1
    assert groups[0]["suggested_keep_id"] == "dup_b"
    assert {r["recording_id"] for r in groups[0]["recordings"]} == {"dup_a", "dup_b"}


def test_bulk_delete_recordings(client, tmp_db, tmp_path, monkeypatch):
    from app.dvr.builtin import retention
    from app.dvr.builtin.capture import capture_pipeline

    monkeypatch.setattr(retention, "RECORDINGS_DIR", tmp_path)
    monkeypatch.setattr(retention, "HDHOMERUN_MEDIA_CACHE_DIR", tmp_path / "cache")
    for rec_id in ("dup_a", "dup_b", "dup_live"):
        (tmp_path / f"{rec_id}.ts").write_bytes(b"DATA")
        _seed_duplicate(rec_id, str(tmp_path / f"{rec_id}.ts"))
    monkeypatch.setattr(capture_pipeline, "is_capture_active", lambda rec_id: rec_id == "dup_live")

    # Prime the list cache so we can check the delete clears it.
    assert len(client.get("/api/dvr/recordings").json()) == 3

    response = client.post(
        "/api/dvr/recordings/bulk-delete",
        json={"recording_ids": ["dup_a", "dup_b", "missing", "dup_live", "dup_a"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] == ["dup_a", "dup_b"]
    assert {f["recording_id"] for f in body["failed"]} == {"missing", "dup_live"}
    assert not (tmp_path / "dup_a.ts").exists()
    assert (tmp_path / "dup_live.ts").exists()
    assert [r["recording_id"] for r in client.get("/api/dvr/recordings").json()] == ["dup_live"]


def test_bulk_delete_official_recording(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    fetch = AsyncMock(
        return_value=[
            {"recording_id": "off_1", "cmd_url": "http://dvr/cmd?id=1"},
            {"recording_id": "off_2", "cmd_url": "http://dvr/cmd?id=2"},
        ]
    )
    delete = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recordings", fetch)
    monkeypatch.setattr(hdhomerun_client, "delete_dvr_recording", delete)

    response = client.post("/api/dvr/recordings/bulk-delete", json={"recording_ids": ["off_1", "off_2"]})
    assert response.status_code == 200
    assert response.json() == {"deleted": ["off_1", "off_2"], "failed": []}
    fetch.assert_awaited_once()
    assert delete.await_count == 2


def test_bulk_delete_rejects_empty_list(client, tmp_db):
    assert client.post("/api/dvr/recordings/bulk-delete", json={"recording_ids": []}).status_code == 422


# --- nothing server-side leaks into responses ---------------------------------


def test_recordings_do_not_expose_server_paths(client, tmp_db, tmp_path):
    video = tmp_path / "hidden.ts"
    video.write_bytes(b"video")
    db.create_recording(
        {
            "id": "rec_hidden",
            "title": "Hidden",
            "channel_id": "4.1",
            "channel_name_snapshot": "NBC",
            "file_path": str(video),
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "status": "completed",
        }
    )

    response = client.get("/api/dvr/recordings")

    assert str(tmp_path) not in response.text
    play_url = response.json()[0]["play_url"]
    assert play_url == "/recorded/rec_hidden"
    # Clients send play_url back on its own, without the recording id.
    settings = {"tuner_host": "hdhomerun.local", "dvr_host": "dvr.local"}
    assert dvr_streaming._resolve_target_media_url(settings, play_url) == str(video)
    assert dvr_streaming._resolve_target_media_url(settings, play_url, provider="builtin") == str(video)


def test_recordings_do_not_expose_the_device_delete_url(client, tmp_db, monkeypatch):
    from app.integrations import hdhomerun_client

    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    monkeypatch.setattr(
        hdhomerun_client,
        "fetch_dvr_recordings",
        AsyncMock(return_value=[{"recording_id": "off_1", "title": "T", "cmd_url": "http://dvr/cmd?id=1"}]),
    )

    recordings = client.get("/api/dvr/recordings").json()

    assert [r["recording_id"] for r in recordings] == ["off_1"]
    assert "cmd_url" not in recordings[0]


@pytest.mark.parametrize("image_url", ["javascript:alert(1)", "//evil.example/x.jpg", "file:///etc/passwd"])
def test_poster_only_redirects_to_web_urls(client, tmp_db, image_url):
    db.create_recording(
        {
            "id": "rec_img",
            "title": "T",
            "channel_id": "4.1",
            "channel_name_snapshot": "NBC",
            "start_ts": 1.0,
            "file_path": "/nonexistent/rec_img.ts",
            "status": "failed",
            "image_url": image_url,
        }
    )
    response = client.get("/api/dvr/recordings/rec_img/poster.jpg", follow_redirects=False)
    assert response.status_code == 404


def test_promote_drops_non_web_artwork():
    from app.api.watch import PromoteWatchRequest

    assert PromoteWatchRequest(image_url="javascript:alert(1)").image_url is None
    assert PromoteWatchRequest(image_url="https://img.example/x.jpg").image_url == "https://img.example/x.jpg"


def _create_completed(rec_id: str, **fields):
    db.create_recording(
        {
            "id": rec_id,
            "title": "Local News",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": f"/nonexistent/{rec_id}.ts",
            "status": "completed",
            **fields,
        }
    )


def test_protecting_a_recording_shows_in_the_list(client, tmp_db):
    _create_completed("rec-1")
    assert client.get("/api/dvr/recordings").json()[0]["protected"] is False

    response = client.patch("/api/dvr/recordings/rec-1", json={"protected": True})

    assert response.status_code == 200
    assert response.json() == {"recording_ids": ["rec-1"], "protected": True}
    assert client.get("/api/dvr/recordings").json()[0]["protected"] is True

    client.patch("/api/dvr/recordings/rec-1", json={"protected": False})
    assert client.get("/api/dvr/recordings").json()[0]["protected"] is False


def test_protecting_an_unknown_recording_is_not_found(client, tmp_db):
    assert client.patch("/api/dvr/recordings/nope", json={"protected": True}).status_code == 404


def test_a_live_watch_buffer_cannot_be_protected(client, tmp_db):
    _create_completed("rec-1", is_temporary=1)
    assert client.patch("/api/dvr/recordings/rec-1", json={"protected": True}).status_code == 409


@pytest.mark.parametrize("body", [{}, {"protected": None}, {"protected": True, "title": "x"}])
def test_protecting_rejects_anything_but_the_flag(client, tmp_db, body):
    _create_completed("rec-1")
    assert client.patch("/api/dvr/recordings/rec-1", json=body).status_code == 422


def test_bulk_delete_leaves_protected_recordings(client, tmp_db):
    _create_completed("rec-1")
    _create_completed("rec-2")
    client.patch("/api/dvr/recordings/rec-1", json={"protected": True})

    response = client.post("/api/dvr/recordings/bulk-delete", json={"recording_ids": ["rec-1", "rec-2"]})

    assert response.json() == {
        "deleted": ["rec-2"],
        "failed": [{"recording_id": "rec-1", "detail": "Recording is protected"}],
    }
    assert client.delete("/api/dvr/recordings/rec-1").status_code == 200


@respx.mock
def test_duplicate_official_recordings_get_their_sizes_from_the_dvr(client, tmp_db, monkeypatch):
    settings = {"dvr_host": "192.168.1.9", "dvr_port": 50000}
    monkeypatch.setattr(dvr_api, "get_hdhomerun_settings_or_empty", AsyncMock(return_value=settings))
    monkeypatch.setattr(dvr_recordings, "get_hdhomerun_settings_or_empty", AsyncMock(return_value=settings))
    respx.get("http://192.168.1.9:50000/discover.json").respond(
        json={"StorageURL": "http://192.168.1.9:50000/recorded_files.json"}
    )

    def entry(rec_id, title="Key & Peele", start=1000):
        return {
            "Title": title,
            "EpisodeTitle": "Airplane",
            "EpisodeNumber": "S01E01",
            "StartTime": start,
            "RecordEndTime": start + 100,
            "CmdURL": f"http://10.9.9.9:50000/recorded/cmd?id={rec_id}",
            "PlayURL": f"http://10.9.9.9:50000/recorded/play?id={rec_id}",
        }

    respx.get("http://192.168.1.9:50000/recorded_files.json").respond(
        json=[entry("big"), entry("small", start=5000), entry("gone", start=3000), entry("other", title="Other")]
    )
    play = "http://192.168.1.9:50000/recorded/play"
    respx.head(play, params={"id": "big"}).respond(headers={"Content-Length": "9000"})
    respx.head(play, params={"id": "small"}).respond(headers={"Content-Length": "100"})
    respx.head(play, params={"id": "gone"}).respond(404)

    [group] = client.get("/api/dvr/recordings/duplicates").json()

    assert {r["recording_id"]: r.get("file_size_bytes") for r in group["recordings"]} == {
        "big": 9000,
        "small": 100,
        "gone": None,
    }
    assert group["suggested_keep_id"] == "big"
