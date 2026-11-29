from __future__ import annotations

import asyncio
import time
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config
from app.api import dvr as dvr_api
from app.api._errors import install_error_handlers
from app.auth import get_current_user
from app.integrations import hdhomerun_client, hdhomerun_series_watch
from app.storage import db


@pytest.fixture(autouse=True)
def _workaround_enabled(monkeypatch):
    """These tests exercise the workaround itself, so opt in by default;
    tests of the disabled (paused) path flip it back off."""
    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "true")


def _make_watch(
    *,
    series_id: str = "EP_JEOP_999",
    channel: str | None = "4.1",
    new_only: bool = False,
    start_padding: int = 0,
    end_padding: int = 0,
) -> dict:
    rule = {
        "id": f"rule_{uuid.uuid4().hex[:12]}",
        "provider": "hdhomerun_series_watch",
        "type": "series",
        "title": "Jeopardy!",
        "series_match_key": series_id,
        "channel_id": channel,
        "start_padding_seconds": start_padding,
        "end_padding_seconds": end_padding,
        "new_only": int(new_only),
        "priority": 0,
    }
    db.create_recording_rule(rule)
    return rule


def _make_airing(
    *,
    prog_id: str = "prog_jeop",
    channel_id: str = "ch_41",
    series_id: str = "EP_JEOP_999",
    start_ts: float,
    is_new: bool | None = None,
    source_provider: str = "hdhomerun_cloud",
    episode_title: str | None = None,
) -> dict:
    airing = {
        "id": prog_id,
        "channel_id": channel_id,
        "source_provider": source_provider,
        "external_program_id": series_id,
        "title": "Jeopardy!",
        "start_ts": start_ts,
        "end_ts": start_ts + 1800,
        "episode_title": episode_title,
    }
    if is_new is not None:
        airing["is_new"] = is_new
    db.upsert_guide_programs([airing])
    return airing


@pytest.fixture(autouse=True)
def _channel(tmp_db):
    db.upsert_channel("ch_41", "4.1", "KTVK", True)


def test_find_next_occurrence_picks_earliest_within_window():
    watch = _make_watch()
    now = time.time()
    _make_airing(prog_id="prog_far", start_ts=now + 2 * 86400)
    _make_airing(prog_id="prog_near", start_ts=now + 6 * 3600)

    occurrence = hdhomerun_series_watch._find_next_occurrence(watch)

    assert occurrence is not None
    assert occurrence["id"] == "prog_near"


def test_find_next_occurrence_excludes_too_soon_and_too_far():
    watch = _make_watch()
    now = time.time()
    _make_airing(prog_id="prog_too_soon", start_ts=now + 60)
    _make_airing(prog_id="prog_too_far", start_ts=now + 5 * 86400)

    assert hdhomerun_series_watch._find_next_occurrence(watch) is None


def test_find_next_occurrence_ignores_other_series_and_providers():
    watch = _make_watch()
    now = time.time()
    _make_airing(prog_id="prog_other_series", series_id="EP_OTHER", start_ts=now + 6 * 3600)
    _make_airing(prog_id="prog_other_provider", start_ts=now + 6 * 3600, source_provider="xmltv")

    assert hdhomerun_series_watch._find_next_occurrence(watch) is None


def test_find_next_occurrence_respects_new_only():
    watch = _make_watch(new_only=True)
    now = time.time()
    _make_airing(prog_id="prog_rerun", start_ts=now + 6 * 3600, is_new=False)

    assert hdhomerun_series_watch._find_next_occurrence(watch) is None

    _make_airing(prog_id="prog_new", start_ts=now + 12 * 3600, is_new=True)

    occurrence = hdhomerun_series_watch._find_next_occurrence(watch)
    assert occurrence is not None
    assert occurrence["id"] == "prog_new"


def test_find_next_occurrence_restricts_to_watch_channel():
    db.upsert_channel("ch_71", "7.1", "WABC", True)
    watch = _make_watch(channel="7.1")
    _make_airing(start_ts=time.time() + 6 * 3600)

    assert hdhomerun_series_watch._find_next_occurrence(watch) is None


def test_a_watch_can_name_several_channels():
    db.upsert_channel("ch_71", "7.1", "WABC", True)
    start = time.time() + 6 * 3600
    _make_airing(start_ts=start)

    own_channel = db.list_channels(True)[0]["channel_number"]
    watch = _make_watch(channel=f"99.9|{own_channel}")
    assert hdhomerun_series_watch._find_next_occurrence(watch) is not None
    assert hdhomerun_series_watch._find_next_occurrence({**watch, "channel_id": "7.1"}) is None


def test_unknown_channel_matches_nothing():
    watch = _make_watch(channel="7.1")  # not a known channel_number
    _make_airing(start_ts=time.time() + 6 * 3600)

    assert hdhomerun_series_watch._find_next_occurrence(watch) is None


def test_already_scheduled_within_tolerance():
    start_ts = time.time() + 86400
    existing = [{"SeriesID": "EP_JEOP_999", "DateTimeOnly": int(start_ts) + 60}]
    assert hdhomerun_series_watch._already_scheduled(existing, "EP_JEOP_999", start_ts)


def test_already_scheduled_false_for_different_series_or_time():
    start_ts = time.time() + 86400
    existing = [{"SeriesID": "EP_OTHER", "DateTimeOnly": int(start_ts)}]
    assert not hdhomerun_series_watch._already_scheduled(existing, "EP_JEOP_999", start_ts)

    existing = [{"SeriesID": "EP_JEOP_999", "DateTimeOnly": int(start_ts) + 3600}]
    assert not hdhomerun_series_watch._already_scheduled(existing, "EP_JEOP_999", start_ts)


@pytest.mark.asyncio
async def test_sync_series_watches_creates_rule_for_next_occurrence(monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    _make_watch()
    now = time.time()
    _make_airing(start_ts=now + 6 * 3600)

    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[]))
    mock_add = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    await hdhomerun_series_watch.sync_series_watches()

    assert mock_add.called
    _settings, rule_data = mock_add.call_args[0]
    assert rule_data["series_id"] == "EP_JEOP_999"
    assert rule_data["channel"] == "4.1"


@pytest.mark.asyncio
async def test_sync_series_watches_skips_when_already_scheduled(monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    _make_watch()
    now = time.time()
    _make_airing(start_ts=now + 6 * 3600)

    existing = [{"SeriesID": "EP_JEOP_999", "DateTimeOnly": int(now + 6 * 3600)}]
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=existing))
    mock_add = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    await hdhomerun_series_watch.sync_series_watches()

    assert not mock_add.called


@pytest.mark.asyncio
async def test_sync_series_watches_noop_without_watches(monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    mock_fetch = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", mock_fetch)

    await hdhomerun_series_watch.sync_series_watches()

    assert not mock_fetch.called


@pytest.mark.asyncio
async def test_sync_series_watches_noop_when_dvr_not_configured(monkeypatch):
    _make_watch()
    mock_fetch = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", mock_fetch)

    # No network integration saved at all - is_dvr_configured/is_tuner_configured are both false.
    await hdhomerun_series_watch.sync_series_watches()

    assert not mock_fetch.called


@pytest.mark.asyncio
async def test_sync_series_watches_continues_after_one_failure(monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    _make_watch(series_id="EP_FAIL")
    _make_watch(series_id="EP_OK")
    now = time.time()
    _make_airing(prog_id="prog_fail", series_id="EP_FAIL", start_ts=now + 6 * 3600)
    _make_airing(prog_id="prog_ok", series_id="EP_OK", start_ts=now + 6 * 3600)

    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", AsyncMock(return_value=[]))

    async def fake_add(_settings, rule_data):
        if rule_data["series_id"] == "EP_FAIL":
            raise hdhomerun_client.HDHomeRunError("boom")
        return [{"RecordingRuleID": "rule_ok"}]

    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", AsyncMock(side_effect=fake_add))

    # Should not raise despite one watch's add_recording_rule failing.
    await hdhomerun_series_watch.sync_series_watches()


def test_is_enabled_defaults_off(monkeypatch):
    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "false")
    assert hdhomerun_series_watch.is_enabled() is False


@pytest.mark.asyncio
async def test_sync_series_watches_paused_when_workaround_disabled(monkeypatch):
    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "false")
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    _make_watch()
    _make_airing(start_ts=time.time() + 6 * 3600)

    mock_fetch = AsyncMock(return_value=[])
    mock_add = AsyncMock()
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", mock_fetch)
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)

    await hdhomerun_series_watch.sync_series_watches()

    assert not mock_fetch.called
    assert not mock_add.called
    # Paused, not deleted: the watch survives so re-enabling resumes it.
    assert len(db.list_recording_rules("hdhomerun_series_watch")) == 1


class FakeOfficialDvr:
    """SiliconDust's rules API: holds one-time rules and hands out ids."""

    def __init__(self) -> None:
        self.rules: list[dict] = []
        self.deleted: list[str] = []
        self.fail_delete = False

    async def fetch(self, _settings, **_kwargs) -> list[dict]:
        return list(self.rules)

    async def add(self, _settings, data) -> list[dict]:
        self.rules.append(
            {
                "RecordingRuleID": f"off_{uuid.uuid4().hex[:8]}",
                "SeriesID": data["series_id"],
                "DateTimeOnly": data["date_time"],
                "ChannelOnly": data["channel"],
            }
        )
        return list(self.rules)

    async def delete(self, _settings, rule_id) -> list[dict]:
        if self.fail_delete:
            raise hdhomerun_client.HDHomeRunError("offline")
        self.deleted.append(rule_id)
        self.rules = [r for r in self.rules if r["RecordingRuleID"] != rule_id]
        return list(self.rules)

    def starts(self) -> list[int]:
        return sorted(r["DateTimeOnly"] for r in self.rules)


@pytest.fixture
def dvr(monkeypatch):
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", {"dvr_host": "dvr.local", "dvr_port": 50000})
    fake = FakeOfficialDvr()
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", fake.fetch)
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", fake.add)
    monkeypatch.setattr(hdhomerun_client, "delete_recording_rule", fake.delete)
    return fake


@pytest.fixture
def client(dvr):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(dvr_api.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "role": "member"}
    with TestClient(app) as test_client:
        yield test_client


async def test_sync_schedules_back_to_back_airings(dvr):
    _make_watch()
    now = time.time()
    _make_airing(prog_id="p1", start_ts=now + 6 * 3600)
    _make_airing(prog_id="p2", start_ts=now + 6 * 3600 + 1800)

    await hdhomerun_series_watch.sync_series_watches()

    assert dvr.starts() == [int(now + 6 * 3600), int(now + 6 * 3600 + 1800)]


async def test_sync_skips_a_repeat_of_the_same_episode(dvr):
    _make_watch()
    now = time.time()
    _make_airing(prog_id="p1", start_ts=now + 6 * 3600, episode_title="Finals")
    _make_airing(prog_id="p2", start_ts=now + 12 * 3600, episode_title="Finals")

    await hdhomerun_series_watch.sync_series_watches()

    assert dvr.starts() == [int(now + 6 * 3600)]


async def test_sync_does_not_recreate_an_airing_the_user_cancelled(dvr):
    _make_watch()
    _make_airing(start_ts=time.time() + 6 * 3600)
    await hdhomerun_series_watch.sync_series_watches()
    dvr.rules.clear()  # cancelled in the official app

    await hdhomerun_series_watch.sync_series_watches()

    assert dvr.rules == []


async def test_sync_does_not_duplicate_when_official_rules_cannot_be_fetched(dvr, monkeypatch):
    _make_watch()
    _make_airing(start_ts=time.time() + 6 * 3600)

    async def fail(_settings, *, strict=False):
        if strict:
            raise hdhomerun_client.HDHomeRunError("offline")
        return []

    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recording_rules", fail)
    await hdhomerun_series_watch.sync_series_watches()

    assert dvr.rules == []


async def test_overlapping_watches_schedule_an_airing_once(dvr):
    _make_watch(channel="4.1")
    _make_watch(channel=None)
    _make_airing(start_ts=time.time() + 6 * 3600)

    await hdhomerun_series_watch.sync_series_watches()

    assert len(dvr.rules) == 1


async def test_concurrent_syncs_schedule_an_airing_once(dvr, monkeypatch):
    _make_watch()
    _make_airing(start_ts=time.time() + 6 * 3600)
    add = dvr.add

    async def slow_add(settings, data):
        await asyncio.sleep(0.01)
        return await add(settings, data)

    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", slow_add)
    await asyncio.gather(
        hdhomerun_series_watch.sync_series_watches(), hdhomerun_series_watch.sync_series_watches()
    )

    assert len(dvr.rules) == 1


async def test_disabling_the_workaround_withdraws_pending_airings_but_keeps_the_watch(dvr, monkeypatch):
    _make_watch()
    _make_airing(start_ts=time.time() + 6 * 3600)
    await hdhomerun_series_watch.sync_series_watches()
    assert len(dvr.rules) == 1

    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "false")
    await hdhomerun_series_watch.sync_series_watches()
    assert dvr.rules == []
    assert len(db.list_recording_rules("hdhomerun_series_watch")) == 1

    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "true")
    await hdhomerun_series_watch.sync_series_watches()
    assert len(dvr.rules) == 1


async def test_withdrawing_leaves_a_rule_the_user_made_themselves(dvr, monkeypatch):
    _make_watch()
    start_ts = time.time() + 6 * 3600
    _make_airing(start_ts=start_ts)
    dvr.rules.append({"RecordingRuleID": "mine", "SeriesID": "EP_JEOP_999", "DateTimeOnly": int(start_ts)})
    await hdhomerun_series_watch.sync_series_watches()

    monkeypatch.setattr(config.settings, "hdhomerun_free_series_workaround_enabled", "false")
    await hdhomerun_series_watch.sync_series_watches()

    assert [r["RecordingRuleID"] for r in dvr.rules] == ["mine"]


def _synced_watch(client) -> dict:
    watch = _make_watch()
    _make_airing(start_ts=time.time() + 6 * 3600)
    client.portal.call(hdhomerun_series_watch.sync_series_watches)
    return watch


def test_deleting_a_watch_withdraws_its_pending_airing(client, dvr):
    watch = _synced_watch(client)
    assert len(dvr.rules) == 1

    assert client.delete(f"/api/dvr/recording-rules/{watch['id']}").status_code == 200

    assert dvr.rules == []


def test_a_failed_withdrawal_is_retried_by_the_next_sync(client, dvr):
    watch = _synced_watch(client)
    dvr.fail_delete = True
    assert client.delete(f"/api/dvr/recording-rules/{watch['id']}").status_code == 200
    assert len(dvr.rules) == 1

    dvr.fail_delete = False
    client.portal.call(hdhomerun_series_watch.sync_series_watches)

    assert dvr.rules == []


def test_editing_a_watch_replaces_its_pending_airing(client, dvr):
    db.upsert_channel("ch_71", "7.1", "WABC", True)
    watch = _synced_watch(client)
    _make_airing(prog_id="p71", channel_id="ch_71", start_ts=time.time() + 8 * 3600)

    response = client.put(f"/api/dvr/recording-rules/{watch['id']}", json={"channel": "7.1"})

    assert response.status_code == 200
    assert [r["ChannelOnly"] for r in dvr.rules] == ["7.1"]


def test_moving_a_watch_to_the_builtin_dvr(client, dvr):
    watch = _synced_watch(client)

    response = client.put(f"/api/dvr/recording-rules/{watch['id']}", json={"server": "builtin"})

    assert response.status_code == 200
    assert db.list_recording_rules("hdhomerun_series_watch") == []
    (rule,) = db.list_recording_rules("builtin")
    assert rule["title"] == "Jeopardy!"
    assert rule["series_match_key"] == "EP_JEOP_999"
    assert rule["channel_id"] == "4.1"
    assert dvr.rules == []
