"""Auto-extend in-progress recordings that look like live sports.

A scheduled program's `end_ts` is a guess (the broadcast's advertised
runtime); a close or rain-delayed game routinely runs long. This module
periodically checks active captures that are heuristically sports, asks ESPN
(then TheSportsDB) whether the game is still being played, and pushes `end_ts`
out by a few minutes so DVREngine.tick() doesn't cut the recording off
mid-game.

A game known to be on runs up to the configured limit. One nobody can identify
(a local broadcast, a service that is down) gets at most an hour and never the
next recording's slot: treating "unknown" as "still playing" filled the whole
limit for every such game.

The limit counts from the schedule's own end, so a restart doesn't start it
over. What's kept in memory is only for manual recordings and for telling when
a game turned final.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import resolve_sports_extension_enabled, resolve_sports_extension_max_minutes
from app.dvr.builtin.capture import ActiveCapture, capture_pipeline
from app.dvr.builtin.poster_lookup import classify_category
from app.integrations import espn, thesportsdb
from app.integrations.sports_names import sport_hint
from app.integrations.thesportsdb import extract_matchup_teams
from app.storage import db

logger = logging.getLogger(__name__)

_JOB_ID = "sports_extension_check"
CHECK_INTERVAL_SECONDS = 300  # 5 minutes
LOOKAHEAD_SECONDS = 600  # only consider captures ending within 10 minutes
EXTENSION_SECONDS = 900  # extend by 15 minutes per tick
UNKNOWN_MAX_EXTENSION_SECONDS = 3600
# A lookup that fails just after the game was seen live doesn't end it.
LIVE_MEMORY_SECONDS = 1800


@dataclass
class _Tracked:
    original_end: float
    last_live_at: float | None = None
    seen_unfinished: bool = False


_tracked: dict[str, _Tracked] = {}


def register(scheduler: AsyncIOScheduler) -> None:
    scheduler.add_job(
        check_and_extend_sports_recordings,
        "interval",
        seconds=CHECK_INTERVAL_SECONDS,
        id=_JOB_ID,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


async def lookup_game_status(capture: ActiveCapture, *, use_fallback: bool) -> str | None:
    """ "live", "finished" or "cancelled", or None if that can't be told."""
    teams = extract_matchup_teams(capture.episode_title or capture.title)
    if len(teams) != 2:
        return None
    hint = sport_hint(capture.title, capture.episode_title, capture.category)
    status = await espn.get_game_status(hint.leagues, teams[0], teams[1], capture.start_ts, capture.end_ts)
    if status is not None or not use_fallback:
        return status
    status = await thesportsdb.get_event_status(
        teams[0],
        teams[1],
        datetime.fromtimestamp(capture.start_ts, tz=UTC).date(),
        sport=hint.sport,
        start_ts=capture.start_ts,
    )
    # Its free tier can say "not started" well into a game.
    return None if status == "scheduled" else status


async def _scheduled_end(capture: ActiveCapture, tracked: _Tracked) -> float:
    if capture.scheduled_id:
        row = await asyncio.to_thread(db.get_scheduled_recording, capture.scheduled_id)
        if row is not None:
            return row["end_ts"]
    return tracked.original_end


def _next_program_start(capture: ActiveCapture, now: float) -> float | None:
    """When the next recording scheduled on this channel begins."""
    channel_numbers = {c["id"]: c.get("channel_number") for c in db.list_channels(True)}
    starts = [
        sched["program_start_ts"] if sched.get("program_start_ts") is not None else sched["start_ts"]
        for sched in db.list_scheduled_recordings("scheduled")
        if sched["end_ts"] > now
        and sched["id"] != capture.scheduled_id
        and capture.channel_number in (sched["channel_id"], channel_numbers.get(sched["channel_id"]))
    ]
    return min(starts, default=None)


async def _note_status(capture: ActiveCapture, tracked: _Tracked, status: str | None, now: float) -> None:
    if status == "live":
        tracked.last_live_at = now
        tracked.seen_unfinished = True
    elif status == "finished" and tracked.seen_unfinished:
        # Only a change seen happening says when the game ended.
        tracked.seen_unfinished = False
        await asyncio.to_thread(db.update_recording, capture.recording_id, game_final_ts=now)


async def check_and_extend_sports_recordings() -> None:
    if not resolve_sports_extension_enabled():
        return

    max_extension_seconds = resolve_sports_extension_max_minutes() * 60
    active_captures = await capture_pipeline.list_active_captures()
    active_ids = {c.recording_id for c in active_captures}

    for recording_id in list(_tracked):
        if recording_id not in active_ids:
            del _tracked[recording_id]

    # A status may have to wait its turn.
    for capture in sorted(active_captures, key=lambda c: c.end_ts):
        try:
            await _check_capture(capture, max_extension_seconds)
        except Exception:
            logger.exception("Could not check sports recording %s", capture.recording_id)


async def _check_capture(capture: ActiveCapture, max_extension_seconds: float) -> None:
    now = time.time()
    if capture.is_temporary or capture.end_ts <= now:
        return
    if classify_category(capture.title, capture.episode_title, capture.category) != "sports":
        return
    if len(extract_matchup_teams(capture.episode_title or capture.title)) != 2:
        return

    tracked = _tracked.setdefault(capture.recording_id, _Tracked(original_end=capture.end_ts))
    ending = capture.end_ts - now <= LOOKAHEAD_SECONDS

    try:
        status = await lookup_game_status(capture, use_fallback=ending)
    except Exception:
        logger.debug("Sports status lookup failed for recording %s", capture.recording_id, exc_info=True)
        status = None
    await _note_status(capture, tracked, status, now)

    if not ending or status in ("finished", "cancelled"):
        return
    if status is None and tracked.last_live_at is not None and now - tracked.last_live_at <= LIVE_MEMORY_SECONDS:
        status = "live"

    original_end = await _scheduled_end(capture, tracked)
    limit = original_end + max_extension_seconds
    if status is None:
        limit = min(limit, original_end + UNKNOWN_MAX_EXTENSION_SECONDS)
        next_start = await asyncio.to_thread(_next_program_start, capture, now)
        if next_start is not None:
            limit = min(limit, next_start)

    new_end = min(capture.end_ts + EXTENSION_SECONDS, limit)
    if new_end <= capture.end_ts:
        return

    fields: dict[str, Any] = {"end_ts": new_end}
    await capture_pipeline.update_active_capture(capture.recording_id, **fields)
    await asyncio.to_thread(db.update_recording, capture.recording_id, **fields)
    logger.info(
        "Extended sports recording %s (%s) to %s (status=%s)",
        capture.recording_id,
        capture.title,
        datetime.fromtimestamp(new_end, tz=UTC).isoformat(),
        status or "unknown",
    )
