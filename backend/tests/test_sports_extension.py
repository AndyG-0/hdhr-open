from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.dvr.builtin import sports_extension
from app.dvr.builtin.capture import ActiveCapture, capture_pipeline
from app.storage import db


def _make_active_capture(
    recording_id: str,
    *,
    end_ts: float,
    title: str = "Dallas Cowboys at Arizona Cardinals",
    episode_title: str | None = None,
    category: str | None = "NFL Football",
    start_ts: float | None = None,
) -> ActiveCapture:
    return ActiveCapture(
        recording_id=recording_id,
        scheduled_id=None,
        rule_id=None,
        channel_number="4.1",
        channel_name="WNBC",
        title=title,
        episode_title=episode_title,
        season_number=None,
        episode_number=None,
        start_ts=start_ts if start_ts is not None else end_ts - 3600,
        end_ts=end_ts,
        file_path=Path("/tmp/rec.ts"),
        image_url=None,
        process=None,
        category=category,
    )


@pytest.fixture(autouse=True)
def _clear_extension_state():
    sports_extension._tracked.clear()
    yield
    sports_extension._tracked.clear()


def _schedule(id_: str, *, start_ts: float, end_ts: float, status: str, channel: str = "4.1") -> None:
    db.upsert_scheduled_recording(
        {
            "id": id_,
            "rule_id": None,
            "channel_id": channel,
            "title": id_,
            "start_ts": start_ts,
            "end_ts": end_ts,
            "status": status,
        }
    )


@pytest.fixture
def active_capture(tmp_db):
    now = time.time()
    capture = _make_active_capture("rec_sports", end_ts=now + 120)
    db.create_recording(
        {
            "id": capture.recording_id,
            "title": capture.title,
            "channel_id": capture.channel_number,
            "channel_name_snapshot": capture.channel_name,
            "start_ts": capture.start_ts,
            "end_ts": capture.end_ts,
            "file_path": str(capture.file_path),
            "status": "recording",
        }
    )
    capture_pipeline._active_captures[capture.recording_id] = capture
    try:
        yield capture
    finally:
        capture_pipeline._active_captures.pop(capture.recording_id, None)


@pytest.mark.asyncio
async def test_noop_when_disabled(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "false"})
    mock_status = AsyncMock(return_value="live")
    monkeypatch.setattr(sports_extension, "lookup_game_status", mock_status)

    await sports_extension.check_and_extend_sports_recordings()

    assert not mock_status.called
    assert capture_pipeline._active_captures["rec_sports"].end_ts == active_capture.end_ts


@pytest.mark.asyncio
async def test_extends_when_status_is_live(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true", "sports_extension_max_minutes": "60"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="live"))

    original_end = active_capture.end_ts
    await sports_extension.check_and_extend_sports_recordings()

    updated = capture_pipeline._active_captures["rec_sports"]
    assert updated.end_ts == original_end + sports_extension.EXTENSION_SECONDS
    assert db.get_recording("rec_sports")["end_ts"] == updated.end_ts


@pytest.mark.asyncio
async def test_unknown_status_extends_at_most_an_hour(active_capture, monkeypatch):
    """The whole 240 minutes used to be added to every game nobody could look up."""
    db.save_app_settings({"sports_extension_enabled": "true", "sports_extension_max_minutes": "240"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value=None))
    monkeypatch.setattr(sports_extension, "LOOKAHEAD_SECONDS", 24 * 3600)

    original_end = active_capture.end_ts
    await sports_extension.check_and_extend_sports_recordings()
    assert active_capture.end_ts == original_end + sports_extension.EXTENSION_SECONDS

    for _ in range(40):
        await sports_extension.check_and_extend_sports_recordings()
    assert active_capture.end_ts == original_end + 3600


@pytest.mark.asyncio
async def test_unknown_status_respects_a_smaller_limit(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true", "sports_extension_max_minutes": "20"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value=None))
    monkeypatch.setattr(sports_extension, "LOOKAHEAD_SECONDS", 24 * 3600)

    original_end = active_capture.end_ts
    for _ in range(10):
        await sports_extension.check_and_extend_sports_recordings()
    assert active_capture.end_ts == original_end + 20 * 60


@pytest.mark.asyncio
async def test_unknown_status_stops_at_the_next_program_on_the_channel(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value=None))
    original_end = active_capture.end_ts
    _schedule("other", start_ts=original_end + 60, end_ts=original_end + 3600, status="scheduled", channel="5.1")
    _schedule("next", start_ts=original_end + 300, end_ts=original_end + 3600, status="scheduled")

    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end + 300


@pytest.mark.asyncio
async def test_live_game_runs_over_the_next_program(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="live"))
    original_end = active_capture.end_ts
    _schedule("next", start_ts=original_end + 300, end_ts=original_end + 3600, status="scheduled")

    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end + sports_extension.EXTENSION_SECONDS


@pytest.mark.asyncio
async def test_failed_lookup_does_not_cut_off_a_game_just_seen_live(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    original_end = active_capture.end_ts
    _schedule("next", start_ts=original_end + 300, end_ts=original_end + 3600, status="scheduled")
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(side_effect=["live", None]))
    monkeypatch.setattr(sports_extension, "LOOKAHEAD_SECONDS", 24 * 3600)

    await sports_extension.check_and_extend_sports_recordings()
    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end + 2 * sports_extension.EXTENSION_SECONDS


@pytest.mark.asyncio
async def test_cap_is_measured_from_the_schedule_after_a_restart(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true", "sports_extension_max_minutes": "60"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="live"))
    scheduled_end = active_capture.end_ts - 3600
    _schedule("sched", start_ts=scheduled_end - 3600, end_ts=scheduled_end, status="scheduled")
    active_capture.scheduled_id = "sched"  # already extended by an hour before the restart

    original_end = active_capture.end_ts
    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end


@pytest.mark.asyncio
async def test_live_watch_capture_is_not_extended(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="live"))
    active_capture.is_temporary = True

    original_end = active_capture.end_ts
    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end


@pytest.mark.asyncio
async def test_cancelled_game_is_not_extended(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="cancelled"))

    original_end = active_capture.end_ts
    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end


@pytest.mark.asyncio
async def test_records_when_the_game_turned_final(active_capture, monkeypatch):
    """Seen well before the slot ends too, where nothing is extended."""
    db.save_app_settings({"sports_extension_enabled": "true"})
    active_capture.end_ts = time.time() + 2 * 3600
    active_capture.start_ts = time.time() - 3 * 3600
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(side_effect=["live", "finished", "finished"]))

    await sports_extension.check_and_extend_sports_recordings()
    assert db.get_recording("rec_sports")["game_final_ts"] is None
    await sports_extension.check_and_extend_sports_recordings()
    final_ts = db.get_recording("rec_sports")["game_final_ts"]
    assert final_ts == pytest.approx(time.time(), abs=5)
    await sports_extension.check_and_extend_sports_recordings()
    assert db.get_recording("rec_sports")["game_final_ts"] == final_ts


@pytest.mark.asyncio
async def test_game_already_final_when_first_seen_has_no_final_time(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="finished"))

    await sports_extension.check_and_extend_sports_recordings()

    assert db.get_recording("rec_sports")["game_final_ts"] is None


@pytest.mark.asyncio
async def test_espn_answer_is_used_before_thesportsdb(active_capture, monkeypatch):
    fallback = AsyncMock(return_value="live")
    monkeypatch.setattr(sports_extension.espn, "get_game_status", AsyncMock(return_value="finished"))
    monkeypatch.setattr(sports_extension.thesportsdb, "get_event_status", fallback)

    status = await sports_extension.lookup_game_status(active_capture, use_fallback=True)

    assert status == "finished"
    assert not fallback.called


@pytest.mark.asyncio
@pytest.mark.parametrize(("fallback", "expected"), [("finished", "finished"), ("live", "live"), ("scheduled", None)])
async def test_thesportsdb_is_the_fallback(active_capture, monkeypatch, fallback, expected):
    monkeypatch.setattr(sports_extension.espn, "get_game_status", AsyncMock(return_value=None))
    monkeypatch.setattr(sports_extension.thesportsdb, "get_event_status", AsyncMock(return_value=fallback))

    assert await sports_extension.lookup_game_status(active_capture, use_fallback=True) == expected


@pytest.mark.asyncio
async def test_no_extension_when_finished(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true", "sports_extension_max_minutes": "60"})
    mock_status = AsyncMock(return_value="finished")
    monkeypatch.setattr(sports_extension, "lookup_game_status", mock_status)

    original_end = active_capture.end_ts
    await sports_extension.check_and_extend_sports_recordings()

    assert mock_status.called
    assert capture_pipeline._active_captures["rec_sports"].end_ts == original_end


@pytest.mark.asyncio
async def test_non_sports_recording_skipped(tmp_db, monkeypatch):
    now = time.time()
    capture = _make_active_capture("rec_show", end_ts=now + 120, title="Local Evening News", category="News")
    capture_pipeline._active_captures[capture.recording_id] = capture
    db.save_app_settings({"sports_extension_enabled": "true"})
    mock_status = AsyncMock(return_value="live")
    monkeypatch.setattr(sports_extension, "lookup_game_status", mock_status)

    try:
        await sports_extension.check_and_extend_sports_recordings()
    finally:
        capture_pipeline._active_captures.pop(capture.recording_id, None)

    assert not mock_status.called


@pytest.mark.asyncio
async def test_extension_capped_at_max_minutes(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true", "sports_extension_max_minutes": "10"})
    monkeypatch.setattr(sports_extension, "lookup_game_status", AsyncMock(return_value="live"))

    original_end = active_capture.end_ts
    cap_end = original_end + 10 * 60

    # First tick extends toward the cap.
    await sports_extension.check_and_extend_sports_recordings()
    updated = capture_pipeline._active_captures["rec_sports"]
    assert updated.end_ts == min(original_end + sports_extension.EXTENSION_SECONDS, cap_end)

    # Repeated ticks never push it past the cap.
    for _ in range(5):
        await sports_extension.check_and_extend_sports_recordings()
    assert capture_pipeline._active_captures["rec_sports"].end_ts <= cap_end


@pytest.mark.asyncio
async def test_nothing_is_extended_well_before_the_end(active_capture, monkeypatch):
    db.save_app_settings({"sports_extension_enabled": "true"})
    active_capture.end_ts = original_end = time.time() + sports_extension.LOOKAHEAD_SECONDS + 3600
    mock_status = AsyncMock(return_value="live")
    monkeypatch.setattr(sports_extension, "lookup_game_status", mock_status)

    await sports_extension.check_and_extend_sports_recordings()

    assert active_capture.end_ts == original_end
    # Only ESPN is asked this early: TheSportsDB's free tier is rate limited.
    assert mock_status.call_args.kwargs["use_fallback"] is False
