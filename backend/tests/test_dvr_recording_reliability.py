"""Regression tests for recordings being lost, duplicated, or wrongly deleted
by the builtin DVR engine."""

from __future__ import annotations

import subprocess
import sys
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.dvr.builtin import engine as engine_module
from app.dvr.builtin import retention
from app.dvr.builtin.capture import capture_pipeline
from app.dvr.builtin.engine import DVREngine
from app.dvr.builtin.rule_expander import expand_rules_sync
from app.dvr.builtin.tuner_allocator import tuner_allocator
from app.storage import db

pytestmark = pytest.mark.usefixtures("no_poster_search")

CHANNEL = "0a1b2c3d4e5f60718293a4b5c6d7e8f9"


@pytest.fixture(autouse=True)
def _clean_pipeline():
    capture_pipeline._active_captures.clear()
    capture_pipeline._channel_index.clear()
    tuner_allocator._channel_owners.clear()
    tuner_allocator._token_channel.clear()
    yield
    capture_pipeline._active_captures.clear()
    capture_pipeline._channel_index.clear()
    tuner_allocator._channel_owners.clear()
    tuner_allocator._token_channel.clear()


@pytest.fixture
def channel(tmp_db):
    db.upsert_channel(CHANNEL, "4.1", "WNBC", True)
    return CHANNEL


def _configure_tuner():
    db.save_network_integration(
        "hdhomerun", "hdhomerun", "HDHomeRun", {"tuner_host": "hdhomerun.local", "tuner_port": 80}
    )


def _rule(rule_id="rule_show", **fields):
    rule = {
        "id": rule_id,
        "provider": "builtin",
        "type": "series",
        "title": "Show",
        "series_match_key": "Show",
        "channel_id": "4.1",
        "new_only": 0,
        **fields,
    }
    db.create_recording_rule(rule)
    return rule


def _airing(start_ts, channel_id=CHANNEL, **fields):
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "Show",
                "start_ts": start_ts,
                "end_ts": start_ts + 3600,
                **fields,
            }
        ]
    )


def _sched_row(sched_id):
    return next((s for s in db.list_scheduled_recordings() if s["id"] == sched_id), None)


def _recording(rec_id, tmp_path, *, size=20_000, **fields):
    f = tmp_path / f"{rec_id}.ts"
    f.write_bytes(b"X" * size)
    db.create_recording(
        {
            "id": rec_id,
            "title": "Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1000.0,
            "end_ts": 2000.0,
            "file_path": str(f),
            "status": "completed",
            **fields,
        }
    )
    return f


# --- padding / dedup ---------------------------------------------------------


@pytest.mark.parametrize("status", ["in_progress", "failed", "completed"])
@pytest.mark.parametrize("padding", [300, 600])
def test_start_padding_does_not_reset_handled_airing(channel, status, padding):
    _rule(start_padding_seconds=padding)
    _airing(time.time() + 60)
    (entry,) = expand_rules_sync()
    db.update_scheduled_recording_status(entry["id"], status)

    assert expand_rules_sync() == []
    assert _sched_row(entry["id"])["status"] == status


def test_changing_rule_padding_does_not_duplicate_airing(channel):
    _rule(start_padding_seconds=0)
    _airing(time.time() + 60)
    (entry,) = expand_rules_sync()
    db.update_scheduled_recording_status(entry["id"], "in_progress")
    db.update_recording_rule("rule_show", start_padding_seconds=900)

    assert expand_rules_sync() == []
    assert len(db.list_scheduled_recordings()) == 1


def test_upsert_never_overwrites_a_handled_row(tmp_db):
    row = {"id": "s1", "channel_id": "4.1", "title": "A", "start_ts": 1.0, "end_ts": 2.0, "status": "in_progress"}
    db.upsert_scheduled_recording({**row, "recording_id": "rec"})
    db.upsert_scheduled_recording({**row, "status": "scheduled", "recording_id": None})
    assert _sched_row("s1")["status"] == "in_progress"
    assert _sched_row("s1")["recording_id"] == "rec"


def test_scheduled_ids_do_not_collide_on_shared_rule_prefix(channel):
    # Real rule ids are "rule_<12 hex>", so the first 8 characters only hold 3
    # distinguishing digits.
    other = CHANNEL[:8] + "ffffffffffffffffffffffff"
    db.upsert_channel(other, "5.1", "WNYW", True)
    start = time.time() + 3600
    _rule("rule_abc111111111", title="Show", channel_id="4.1")
    _rule("rule_abc222222222", title="Other", series_match_key="Other", channel_id="5.1")
    _airing(start)
    _airing(start, channel_id=other, title="Other")

    expand_rules_sync()
    assert {s["title"] for s in db.list_scheduled_recordings()} == {"Show", "Other"}


def test_reairing_of_same_episode_in_window_scheduled_once(channel):
    start = time.time() + 3600
    _rule()
    _airing(start, episode_title="Pilot", season_number=1, episode_number=1)
    _airing(start + 7200, episode_title="Pilot", season_number=1, episode_number=1)
    _airing(start + 14400, episode_title="Second", season_number=1, episode_number=2)

    assert [s["start_ts"] for s in expand_rules_sync()] == [start, start + 14400]


def test_explicit_single_recording_not_suppressed_by_existing_episode(channel, tmp_path):
    start = time.time() + 3600
    _recording("old", tmp_path, episode_title="Pilot", season_number=1, episode_number=1)
    _rule(type="single", series_match_key=str(int(start)))
    _airing(start, episode_title="Pilot", season_number=1, episode_number=1)

    assert len(expand_rules_sync()) == 1


def test_unknown_rule_channel_does_not_widen_to_all_channels(channel):
    _rule(channel_id="99.9")
    _airing(time.time() + 3600)
    assert expand_rules_sync() == []


# --- restart -----------------------------------------------------------------


def _interrupted_show(tmp_path, *, start, end, **rec_fields):
    f = _recording(
        "rec_part1",
        tmp_path,
        status="recording",
        scheduled_recording_id="sched_1",
        start_ts=start,
        end_ts=end,
        **rec_fields,
    )
    db.upsert_scheduled_recording(
        {
            "id": "sched_1",
            "rule_id": "rule_show",
            "channel_id": CHANNEL,
            "title": "Show",
            "start_ts": start,
            "end_ts": end,
            "status": "in_progress",
            "recording_id": "rec_part1",
        }
    )
    return f


@pytest.mark.asyncio
async def test_restart_resumes_a_still_airing_recording(channel, tmp_path):
    now = time.time()
    _interrupted_show(tmp_path, start=now - 600, end=now + 1800)

    await DVREngine().recover_on_startup()

    assert db.get_recording("rec_part1")["status"] == "completed"
    row = _sched_row("sched_1")
    assert row["status"] == "scheduled"
    assert row["recording_id"] is None


@pytest.mark.asyncio
async def test_restart_resumes_up_to_an_extended_end(channel, tmp_path):
    now = time.time()
    _interrupted_show(tmp_path, start=now - 3600, end=now - 60)
    db.update_recording("rec_part1", end_ts=now + 900)  # sports overrun extension

    await DVREngine().recover_on_startup()

    row = _sched_row("sched_1")
    assert row["status"] == "scheduled"
    assert row["end_ts"] == pytest.approx(now + 900)


@pytest.mark.asyncio
async def test_orphaned_writer_is_stopped_at_end_ts(channel, tmp_path):
    _configure_tuner()
    now = time.time()
    f = _interrupted_show(tmp_path, start=now - 3600, end=now - 5)
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(f)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        db.update_recording("rec_part1", pid=proc.pid)
        await DVREngine().tick()
        assert proc.wait(timeout=10) is not None
        assert db.get_recording("rec_part1")["status"] == "completed"
        assert _sched_row("sched_1")["status"] == "completed"
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.asyncio
async def test_orphan_stop_never_signals_an_unrelated_reused_pid(channel, tmp_path):
    now = time.time()
    _interrupted_show(tmp_path, start=now - 3600, end=now - 5)
    proc = subprocess.Popen(["sleep", "60"])
    try:
        db.update_recording("rec_part1", pid=proc.pid)
        await DVREngine().tick()
        assert proc.poll() is None
        assert db.get_recording("rec_part1")["status"] == "completed"
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.asyncio
async def test_orphan_that_dies_mid_show_is_requeued(channel, tmp_path):
    now = time.time()
    _interrupted_show(tmp_path, start=now - 600, end=now + 1800)
    proc = subprocess.Popen(["true"])
    proc.wait()
    db.update_recording("rec_part1", pid=proc.pid)

    await DVREngine().tick()  # tuner unconfigured, so it can't restart right away

    assert db.get_recording("rec_part1")["status"] == "completed"
    assert _sched_row("sched_1")["status"] == "scheduled"


# --- retention ---------------------------------------------------------------


def _schedule_for_rule(sched_id, rule_id):
    db.upsert_scheduled_recording(
        {
            "id": sched_id,
            "rule_id": rule_id,
            "channel_id": CHANNEL,
            "title": "Show",
            "start_ts": 1.0,
            "end_ts": 2.0,
            "status": "completed",
        }
    )


def test_retention_leaves_other_rules_and_manual_recordings_alone(channel, tmp_path, monkeypatch):
    monkeypatch.setattr(retention, "HDHOMERUN_MEDIA_CACHE_DIR", tmp_path / "cache")
    _rule("rule_a", max_episodes_to_keep=1)
    _rule("rule_b")
    for i in range(3):
        _schedule_for_rule(f"sa{i}", "rule_a")
        _recording(f"a{i}", tmp_path, scheduled_recording_id=f"sa{i}", start_ts=float(i))
    _schedule_for_rule("sb", "rule_b")
    _recording("b", tmp_path, scheduled_recording_id="sb", start_ts=0.0)
    _recording("manual", tmp_path, start_ts=0.0)

    assert retention.enforce_rule_retention_sync("rule_a", 1) == 2
    assert {r["id"] for r in db.list_recordings()} == {"a2", "b", "manual"}


def test_retention_counts_a_resumed_recordings_parts_as_one_episode(channel, tmp_path, monkeypatch):
    monkeypatch.setattr(retention, "HDHOMERUN_MEDIA_CACHE_DIR", tmp_path / "cache")
    _rule("rule_a", max_episodes_to_keep=1)
    _schedule_for_rule("s_old", "rule_a")
    _schedule_for_rule("s_new", "rule_a")
    _recording("old", tmp_path, scheduled_recording_id="s_old", start_ts=1.0)
    _recording("new_part1", tmp_path, scheduled_recording_id="s_new", start_ts=2.0)
    _recording("new_part2", tmp_path, scheduled_recording_id="s_new", start_ts=3.0)

    assert retention.enforce_rule_retention_sync("rule_a", 1) == 1
    assert {r["id"] for r in db.list_recordings()} == {"new_part1", "new_part2"}


def test_failed_unlink_keeps_the_database_row(tmp_db, tmp_path, monkeypatch):
    f = _recording("rec", tmp_path)

    def _fail(self, *a, **k):
        raise PermissionError("read-only")

    monkeypatch.setattr(type(f), "unlink", _fail)
    assert retention.delete_local_recording_sync("rec") is False
    assert db.get_recording("rec") is not None


# --- tick resilience ---------------------------------------------------------


def _due(sched_id, channel_number, rule_id=None, **fields):
    now = time.time()
    db.upsert_scheduled_recording(
        {
            "id": sched_id,
            "rule_id": rule_id,
            "channel_id": channel_number,
            "title": sched_id,
            "start_ts": now - 10,
            "end_ts": now + 600,
            "status": "scheduled",
            **fields,
        }
    )


@pytest.mark.asyncio
async def test_tick_without_hdhomerun_configured_does_not_raise(tmp_db):
    await DVREngine().tick()


@pytest.mark.asyncio
async def test_one_failing_schedule_does_not_block_the_others(tmp_db, monkeypatch):
    _configure_tuner()
    _due("bad", "4.1", start_ts=time.time() - 20)
    _due("good", "5.1")
    monkeypatch.setattr(tuner_allocator, "acquire_tuner", AsyncMock(return_value=True))
    started = []

    async def fake_start(**kwargs):
        if kwargs["title"] == "bad":
            raise RuntimeError("boom")
        started.append(kwargs["title"])
        return MagicMock()

    monkeypatch.setattr(capture_pipeline, "start_capture", fake_start)
    await DVREngine().tick()
    assert started == ["good"]
    assert await tuner_allocator.channel_ref_count("4.1") == 0


@pytest.mark.asyncio
async def test_contended_starts_follow_rule_priority(tmp_db, monkeypatch):
    _configure_tuner()
    _rule("rule_low", priority=0)
    _rule("rule_high", priority=5)
    _due("low", "4.1", "rule_low", start_ts=time.time() - 60)
    _due("high", "5.1", "rule_high")
    order = []

    async def fake_acquire(token, channel_number, settings):
        order.append(channel_number)
        return False

    monkeypatch.setattr(tuner_allocator, "acquire_tuner", fake_acquire)
    await DVREngine().tick()
    assert order == ["5.1", "4.1"]


def _fake_capture(rec_id, *, tmp_path, returncode=None, **fields):
    from app.dvr.builtin.capture import ActiveCapture

    process = MagicMock(returncode=returncode, pid=None)
    process.wait = AsyncMock(return_value=returncode)

    def _terminate():
        process.returncode = -15

    process.terminate = _terminate
    now = time.time()
    defaults = {
        "scheduled_id": None,
        "rule_id": None,
        "channel_number": "4.1",
        "channel_name": "WNBC",
        "title": "Show",
        "episode_title": None,
        "season_number": None,
        "episode_number": None,
        "start_ts": now - 600,
        "end_ts": now + 600,
        "image_url": None,
    }
    cap = ActiveCapture(
        recording_id=rec_id, file_path=tmp_path / f"{rec_id}.ts", process=process, **{**defaults, **fields}
    )
    capture_pipeline._active_captures[rec_id] = cap
    capture_pipeline._channel_index[cap.channel_number] = rec_id
    return cap


@pytest.mark.asyncio
async def test_writer_that_dies_mid_show_is_finalized_and_retried(channel, tmp_path):
    now = time.time()
    _interrupted_show(tmp_path, start=now - 600, end=now + 1800)
    _fake_capture("rec_part1", tmp_path=tmp_path, returncode=1, scheduled_id="sched_1", end_ts=now + 1800)

    await DVREngine().tick()

    assert db.get_recording("rec_part1")["status"] == "completed"
    assert _sched_row("sched_1")["status"] == "scheduled"


@pytest.mark.asyncio
async def test_writer_that_never_works_backs_off_without_clutter(channel, tmp_path):
    now = time.time()
    _interrupted_show(tmp_path, start=now - 600, end=now + 1800)
    engine = DVREngine()
    for attempt in range(1, 4):
        db.update_scheduled_recording_status("sched_1", "in_progress")
        _recording("rec_part1", tmp_path, size=0, status="recording", scheduled_recording_id="sched_1")
        _fake_capture("rec_part1", tmp_path=tmp_path, returncode=1, scheduled_id="sched_1", end_ts=now + 1800)
        await engine.tick()
        failures, retry_at = engine._writer_failures["sched_1"]
        assert failures == attempt
        assert retry_at - now >= engine_module.WRITER_RETRY_BASE_SECONDS * 2 ** (attempt - 1)
        assert db.get_recording("rec_part1") is None
    assert _sched_row("sched_1")["status"] == "scheduled"


def test_active_recording_is_not_deleted(tmp_db, tmp_path):
    f = _recording("rec", tmp_path, status="recording")
    _fake_capture("rec", tmp_path=tmp_path)
    assert retention.delete_local_recording_sync("rec") is False
    assert f.exists()


# --- back-to-back on one channel --------------------------------------------


@pytest.mark.asyncio
async def test_back_to_back_shows_stay_separate_recordings(channel, tmp_path, monkeypatch):
    """Show A's end padding overlaps show B's start on the same channel; B
    must not take over (and rename) A's recording."""
    _configure_tuner()
    now = time.time()
    _interrupted_show(tmp_path, start=now - 3600, end=now + 120)  # A, in its end padding
    _fake_capture("rec_part1", tmp_path=tmp_path, scheduled_id="sched_1", end_ts=now + 120)
    _due("B", CHANNEL, start_ts=now - 5, program_start_ts=now - 5, end_ts=now + 3600)
    monkeypatch.setattr(tuner_allocator, "acquire_tuner", AsyncMock(return_value=True))
    start = AsyncMock(return_value=MagicMock())
    monkeypatch.setattr(capture_pipeline, "start_capture", start)

    await DVREngine().tick()

    rec = db.get_recording("rec_part1")
    assert (rec["title"], rec["status"], rec["scheduled_recording_id"]) == ("Show", "completed", "sched_1")
    assert _sched_row("sched_1")["status"] == "completed"
    assert start.call_args.kwargs["scheduled_id"] == "B"


@pytest.mark.asyncio
async def test_next_shows_start_padding_does_not_cut_the_current_show(channel, tmp_path, monkeypatch):
    _configure_tuner()
    now = time.time()
    _interrupted_show(tmp_path, start=now - 3600, end=now + 120)
    _fake_capture("rec_part1", tmp_path=tmp_path, scheduled_id="sched_1", end_ts=now + 120)
    _due("B", CHANNEL, start_ts=now - 5, program_start_ts=now + 60, end_ts=now + 3600)

    await DVREngine().tick()

    assert db.get_recording("rec_part1")["status"] == "recording"
    assert _sched_row("B")["status"] == "scheduled"


@pytest.mark.asyncio
async def test_last_tuner_is_not_allocated_twice(monkeypatch):
    """Two different channels racing for the last tuner: only one may win."""
    import asyncio

    from app.dvr.builtin.tuner_allocator import TunerAllocator
    from app.integrations import hdhomerun_client

    async def fake_discover(settings):
        await asyncio.sleep(0)
        return {"TunerCount": 1}

    async def fake_status(settings):
        await asyncio.sleep(0)
        return []

    monkeypatch.setattr(hdhomerun_client, "fetch_discover", fake_discover)
    monkeypatch.setattr(hdhomerun_client, "fetch_tuner_status", fake_status)
    monkeypatch.setattr(hdhomerun_client, "is_tuner_configured", lambda s: True)
    allocator = TunerAllocator()
    results = await asyncio.gather(allocator.acquire_tuner("t1", "4.1", {}), allocator.acquire_tuner("t2", "5.1", {}))
    assert sorted(results) == [False, True]


def test_a_rule_for_several_channels_records_only_those(tmp_db):
    for number in ("7.1", "9.1"):
        db.upsert_channel(f"ch_{number}", number, f"K{number}", True)
    start = time.time() + 7200
    _rule(channel_id="7.1|9.1|99.9")
    _airing(start, episode_title="One")
    _airing(start + 86400, channel_id="ch_7.1", episode_title="Two")
    _airing(start + 2 * 86400, channel_id="ch_9.1", episode_title="Three")

    expand_rules_sync()

    assert {s["channel_id"] for s in db.list_scheduled_recordings()} == {"ch_7.1", "ch_9.1"}
