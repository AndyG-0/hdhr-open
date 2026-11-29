"""DVREngine: orchestrates rule expansion, tuner allocation, capture execution,
and retention jobs for the builtin DVR.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app import async_utils
from app.dvr.builtin.capture import MIN_RECORDING_BYTES, ActiveCapture, capture_pipeline
from app.dvr.builtin.retention import delete_local_recording, enforce_rule_retention_sync, run_full_retention_pass
from app.dvr.builtin.rule_expander import expand_rules
from app.dvr.builtin.tuner_allocator import tuner_allocator
from app.dvr.builtin.watch import finalize_capture_release, promote_existing_capture_for_schedule, reap_stale_watches
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db

logger = logging.getLogger(__name__)

TICK_INTERVAL_SECONDS = 10
RULE_EXPANSION_INTERVAL_SECONDS = 900  # 15 minutes
RETENTION_INTERVAL_SECONDS = 3600  # 1 hour

# recover_on_startup() runs on every FastAPI lifespan startup, which includes
# uvicorn --reload respawning the worker process (not just a genuine crash
# restart) - a live-watch capture that's only seconds old and still actively
# writing must not be mistaken for a dangling leftover just because a new
# worker process happens to be doing the check.
ORPHAN_CAPTURE_GRACE_SECONDS = 15

_WRITER_TERMINATE_TIMEOUT_SECONDS = 5

# Delay before restarting a writer that died without recording anything
# (tuner busy, no signal), doubling per consecutive failure. It keeps trying
# for as long as the show is on.
WRITER_RETRY_BASE_SECONDS = 10
WRITER_RETRY_MAX_SECONDS = 300


def capture_file_is_still_growing(file_path: str | None) -> bool:
    if not file_path:
        return False
    p = Path(file_path)
    if not p.exists():
        return False
    return (time.time() - p.stat().st_mtime) < ORPHAN_CAPTURE_GRACE_SECONDS


def _orphan_capture_is_still_alive(file_path: str | None, pid: int | None) -> bool:
    """A dangling 'recording' row is a genuinely still-running orphan (ffmpeg
    survived this backend process's restart and kept the tuner) if its persisted
    pid is alive AND either the file is still growing or the process is
    identifiably this file's writer (which may be stalled reconnecting) - a
    live pid alone can't tell a real orphan from a reused pid.
    """
    if not async_utils.pid_is_alive(pid):
        return False
    growing = capture_file_is_still_growing(file_path)
    return growing or async_utils.pid_is_writing(pid, file_path, growing=growing)


def _file_size(file_path: str | None) -> int:
    try:
        return Path(file_path).stat().st_size if file_path else 0
    except OSError:
        return 0


async def _finalize_orphan_row(row: dict[str, Any]) -> str:
    """Finalize a 'recording' row with no writer; returns its final status."""
    size = await asyncio.to_thread(_file_size, row.get("file_path"))
    status = "completed" if size >= MIN_RECORDING_BYTES else "failed"
    await asyncio.to_thread(db.update_recording, row["id"], status=status, file_size_bytes=size, pid=None)
    return status


class DVREngine:
    """Coordinates scheduled recordings, active captures, and retention."""

    def __init__(self) -> None:
        self._running = False
        self._lock = asyncio.Lock()
        # scheduled_id -> (consecutive empty attempts, earliest next attempt)
        self._writer_failures: dict[str, tuple[int, float]] = {}

    async def recover_on_startup(self) -> None:
        """Clean up dangling in-progress DB records from prior process crashes."""
        all_recs = await asyncio.to_thread(db.list_recordings)
        now = time.time()
        dangling_recs = [r for r in all_recs if r.get("status") == "recording"]
        still_alive_scheduled_ids: set[str] = set()
        for r in dangling_recs:
            rec_id = r["id"]
            if r.get("is_temporary"):
                if capture_file_is_still_growing(r.get("file_path")):
                    logger.info(
                        "Startup recovery: leaving live-watch capture [%s] alone - still actively writing", rec_id
                    )
                    continue
                # A live-watch auto-capture that was never promoted before the
                # process died - discard it like any other unpromoted watch
                # session rather than finalizing it as a permanent recording.
                logger.info("Startup recovery: discarding orphaned live-watch capture [%s]", rec_id)
                await delete_local_recording(
                    rec_id, reason="startup recovery: orphaned live-watch capture from a prior process crash"
                )
                continue

            if await asyncio.to_thread(_orphan_capture_is_still_alive, r.get("file_path"), r.get("pid")):
                # The ffmpeg writer survived this backend process's restart and
                # is still actively recording to this file - leave the DB row
                # as-is (status="recording", pid intact) rather than finalizing
                # it as if it had stopped. This is intentional: restart survival
                # is a feature, and a force-terminate (app.api.tuner) needs the
                # still-accurate pid to be able to find and kill it later.
                logger.info(
                    "Startup recovery: leaving recording [%s] alone - orphaned ffmpeg (pid=%s) still writing",
                    rec_id,
                    r.get("pid"),
                )
                if r.get("scheduled_recording_id"):
                    still_alive_scheduled_ids.add(r["scheduled_recording_id"])
                continue

            status = await _finalize_orphan_row(r)
            logger.info("Startup recovery: finalized dangling recording [%s] as %s", rec_id, status)
            if r.get("scheduled_recording_id") and (r.get("end_ts") or 0) > now:
                logger.info("Startup recovery: '%s' is still airing; recording the rest", r.get("title"))
                await asyncio.to_thread(db.requeue_scheduled_recording, r["scheduled_recording_id"], r["end_ts"])

        await asyncio.to_thread(
            db.mark_in_progress_scheduled_recordings_interrupted, still_alive_scheduled_ids
        )

    async def _finish_capture(self, capture: ActiveCapture) -> dict[str, Any] | None:
        """Stop a permanent capture, free its channel, and apply its rule's retention."""
        res = await capture_pipeline.stop_capture(capture.recording_id)
        await tuner_allocator.release_channel(capture.channel_number)
        if res and res.get("rule_id"):
            rule = await asyncio.to_thread(db.get_recording_rule, res["rule_id"])
            if rule and rule.get("max_episodes_to_keep"):
                await asyncio.to_thread(enforce_rule_retention_sync, res["rule_id"], rule["max_episodes_to_keep"])
        return res

    async def _restart_dead_capture(self, capture: ActiveCapture, now: float) -> None:
        """The writer exited before the show ended: keep what it wrote and
        queue the remainder."""
        logger.warning(
            "Writer for '%s' [%s] exited early (code %s): %s",
            capture.title,
            capture.recording_id,
            capture.process.returncode,
            bytes(capture.stderr_tail[-500:]).decode(errors="replace").strip(),
        )
        res = await self._finish_capture(capture)
        if not capture.scheduled_id:
            return
        if res and res["status"] == "failed":
            # Nothing usable was written; don't leave one empty entry per attempt.
            await delete_local_recording(capture.recording_id, reason="empty file from a failed capture attempt")
            failures = self._writer_failures.get(capture.scheduled_id, (0, 0.0))[0] + 1
            delay = min(WRITER_RETRY_BASE_SECONDS * 2 ** (failures - 1), WRITER_RETRY_MAX_SECONDS)
            self._writer_failures[capture.scheduled_id] = (failures, now + delay)
        else:
            self._writer_failures.pop(capture.scheduled_id, None)
        await asyncio.to_thread(db.requeue_scheduled_recording, capture.scheduled_id, capture.end_ts)

    async def _stop_due_captures(self, now: float) -> None:
        for capture in await capture_pipeline.list_active_captures():
            try:
                row = await asyncio.to_thread(db.get_recording, capture.recording_id)
                is_temporary = bool(row and row.get("is_temporary"))
                if now >= capture.end_ts:
                    # A still-temporary (never promoted) live-watch capture
                    # hitting its safety-cap end_ts is discarded like any other
                    # unpromoted watch session, not kept as a recording.
                    if is_temporary:
                        await finalize_capture_release(capture.recording_id, capture.channel_number)
                    else:
                        await self._finish_capture(capture)
                elif capture.process.returncode is not None and not is_temporary:
                    await self._restart_dead_capture(capture, now)
            except Exception:
                logger.exception("Could not stop capture [%s]", capture.recording_id)

    async def _stop_due_orphans(self, now: float) -> None:
        """Handle 'recording' rows this process isn't writing: ffmpeg writers
        that outlived a previous process (stopped at their end time, since
        ffmpeg itself has no duration limit), and ones that have since died."""
        rows = await asyncio.to_thread(db.list_recordings)
        for row in rows:
            if row.get("status") != "recording" or capture_pipeline.owns_recording(row["id"]):
                continue
            # A live-watch capture that's just starting is briefly unowned too;
            # only its safety-cap end is acted on here.
            end_ts = row.get("end_ts")
            if end_ts is None or (row.get("is_temporary") and now < end_ts):
                continue
            try:
                await self._stop_due_orphan(row, end_ts, now)
            except Exception:
                logger.exception("Could not clean up orphaned recording [%s]", row["id"])

    async def _stop_due_orphan(self, row: dict[str, Any], end_ts: float, now: float) -> None:
        pid, file_path = row.get("pid"), row.get("file_path")
        growing = await asyncio.to_thread(capture_file_is_still_growing, file_path)
        writing = await asyncio.to_thread(async_utils.pid_is_writing, pid, file_path, growing=growing)
        if writing and now < end_ts:
            return
        # Finalized elsewhere (e.g. force-terminated) since the list was read?
        current = await asyncio.to_thread(db.get_recording, row["id"])
        if current is None or current.get("status") != "recording":
            return
        if writing and pid:
            logger.info("Stopping orphaned writer (pid=%s) of recording [%s] at its end time", pid, row["id"])
            await async_utils.terminate_pid(pid, timeout=_WRITER_TERMINATE_TIMEOUT_SECONDS)
        if row.get("is_temporary"):
            await delete_local_recording(row["id"], reason="orphaned live-watch capture reached its end time")
            return
        status = await _finalize_orphan_row(row)
        scheduled_id = row.get("scheduled_recording_id")
        if not scheduled_id:
            return
        if now < end_ts:
            logger.warning("Orphaned writer of '%s' [%s] died early; recording the rest", row["title"], row["id"])
            await asyncio.to_thread(db.requeue_scheduled_recording, scheduled_id, end_ts)
        else:
            await asyncio.to_thread(db.update_scheduled_recording_status, scheduled_id, status)

    async def _should_wait_for(self, existing: ActiveCapture, sched: dict[str, Any], now: float) -> bool:
        """Whether a due recording must wait for another scheduled recording
        already running on its channel (their padding overlaps)."""
        program_start = sched.get("program_start_ts")
        if now < (program_start if program_start is not None else sched["start_ts"]):
            return True
        # A game running into overtime was deliberately extended past its slot.
        rows = await asyncio.to_thread(db.list_scheduled_recordings)
        current = next((s for s in rows if s["id"] == existing.scheduled_id), None)
        return current is not None and existing.end_ts > current["end_ts"] + 1

    async def tick(self) -> None:
        """Main engine tick: stops finished captures and launches ready scheduled recordings."""
        now = time.time()

        # 1. Stop whatever is done. This doesn't depend on the tuner still
        # being configured.
        await self._stop_due_captures(now)
        await self._stop_due_orphans(now)

        # 1b. Reap live-watch captures whose client stopped heartbeating
        # (crashed tab, lost network, force-closed browser).
        await reap_stale_watches()

        settings = await get_hdhomerun_settings_or_empty()
        if not hdhomerun_client.is_tuner_configured(settings):
            return

        # 2. Check scheduled recordings ready to start
        scheduled_list = await asyncio.to_thread(db.list_scheduled_recordings, "scheduled")
        if not scheduled_list:
            return
        channels = await asyncio.to_thread(db.list_channels, True)
        channel_by_id = {c["id"]: c for c in channels}
        channel_by_number = {c["channel_number"]: c for c in channels if c.get("channel_number")}
        rules = await asyncio.to_thread(db.list_recording_rules, "builtin")
        priority_by_rule = {r["id"]: r.get("priority") or 0 for r in rules}
        scheduled_list.sort(key=lambda s: (-priority_by_rule.get(s.get("rule_id"), 0), s["start_ts"]))

        for sched in scheduled_list:
            try:
                # If recording has already expired, mark missed
                if sched["end_ts"] <= now:
                    failed = self._writer_failures.pop(sched["id"], None) is not None
                    await asyncio.to_thread(
                        db.update_scheduled_recording_status, sched["id"], "failed" if failed else "missed"
                    )
                    continue
                if sched["start_ts"] > now or now < self._writer_failures.get(sched["id"], (0, 0.0))[1]:
                    continue
                channel = channel_by_id.get(sched["channel_id"]) or channel_by_number.get(sched["channel_id"])
                ch_num = channel["channel_number"] if channel else sched["channel_id"]
                await self._start_scheduled(sched, ch_num, channel["name"] if channel else ch_num, settings, now)
            except Exception:
                logger.exception("Could not start scheduled recording '%s'", sched["title"])

    async def _start_scheduled(
        self, sched: dict[str, Any], ch_num: str, ch_name: str, settings: dict[str, Any], now: float
    ) -> None:
        # Cancelled since the list was read?
        current = await asyncio.to_thread(db.get_scheduled_recording, sched["id"])
        if current is None or current["status"] != "scheduled":
            return
        existing = await capture_pipeline.get_active_capture_by_channel(ch_num)
        if existing is not None and existing.scheduled_id and existing.scheduled_id != sched["id"]:
            if await self._should_wait_for(existing, sched, now):
                return
            logger.info("Ending '%s' on ch %s: '%s' is starting", existing.title, ch_num, sched["title"])
            await self._finish_capture(existing)

        # A live-watch session may already be capturing this channel -
        # attach the schedule to it instead of double-booking a tuner.
        # Routed through get_or_start_capture (shared with
        # watch.start_watch) so a viewer tuning in at the same moment
        # this scheduled recording starts can't race it into spawning
        # a second tuner/ffmpeg for the same channel.
        recording_id = uuid.uuid4().hex
        program_fields: dict[str, Any] = {
            key: sched.get(key)
            for key in (
                "episode_title",
                "season_number",
                "episode_number",
                "synopsis",
                "original_air_date",
                "category",
                "image_url",
            )
        }

        async def _create_capture() -> ActiveCapture | None:
            if not await tuner_allocator.acquire_tuner(recording_id, ch_num, settings):
                logger.warning("Tuner busy; postponing scheduled recording '%s' on ch %s", sched["title"], ch_num)
                return None
            capture = None
            try:
                capture = await capture_pipeline.start_capture(
                    recording_id=recording_id,
                    channel_number=ch_num,
                    channel_name=ch_name,
                    title=sched["title"],
                    start_ts=sched["start_ts"],
                    end_ts=sched["end_ts"],
                    settings=settings,
                    scheduled_id=sched["id"],
                    rule_id=sched.get("rule_id"),
                    **program_fields,
                )
            finally:
                if capture is None:
                    await tuner_allocator.release_tuner(recording_id)
                    logger.error("Failed to start capture process for recording %s", recording_id)
            return capture

        capture, created = await capture_pipeline.get_or_start_capture(ch_num, _create_capture)
        if capture is None or created:
            return
        attached = await promote_existing_capture_for_schedule(
            capture,
            scheduled_id=sched["id"],
            rule_id=sched.get("rule_id"),
            title=sched["title"],
            end_ts=sched["end_ts"],
            settings=settings,
            **program_fields,
        )
        if not attached:
            logger.error(
                "Failed to attach scheduled recording '%s' to existing capture on ch %s", sched["title"], ch_num
            )


dvr_engine = DVREngine()


def register(scheduler: AsyncIOScheduler) -> None:
    """Register DVR engine background jobs with APScheduler."""
    scheduler.add_job(
        dvr_engine.tick,
        "interval",
        seconds=TICK_INTERVAL_SECONDS,
        id="builtin_dvr_engine_tick",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        expand_rules,
        "interval",
        seconds=RULE_EXPANSION_INTERVAL_SECONDS,
        id="builtin_dvr_rule_expansion",
        replace_existing=True,
        next_run_time=datetime.now(UTC),
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        run_full_retention_pass,
        "interval",
        seconds=RETENTION_INTERVAL_SECONDS,
        id="builtin_dvr_retention_pass",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
