"""Series-recording fallback for free HDHomeRun accounts.

SiliconDust's auto-record (series) recording rules require a full guide DVR
subscription — a free account's `add_recording_rule` call for a series rule
still returns 200 OK and the rule still shows up in `recording_rules.json`,
but the upstream DVR engine silently never executes it (see
`hdhomerun_client.resolve_account_tier`'s docstring for how a free account is
inferred). SiliconDust's own docs (info.hdhomerun.com/info/app:recording)
confirm single/one-time "record this airing" recordings have no subscription
requirement — only auto-record is gated.

So a free account's "series" recordings can still end up on SiliconDust's own
DVR engine (visible in the official app too, not just here) by never calling
the broken auto-record API at all: `app.api.dvr_rules` tracks each such
"series intent" locally instead (recording_rules rows with
provider="hdhomerun_series_watch", the real SiliconDust SeriesID kept in
series_match_key), and this module periodically creates a one-time
(DateTimeOnly) official recording rule for each occurrence inside the free
tier's scheduling window — which free accounts actually can record. Each one is
remembered in `hdhomerun_series_watch_airings`, so an airing the user cancels
isn't recreated, and the pending ones are withdrawn when the watch is edited or
deleted or the opt-in is turned off.

This is unofficial behavior SiliconDust doesn't endorse, so it is an admin
opt-in (`hdhomerun_free_series_workaround_enabled`, off by default). With it
off, recurring rules on a free account aren't created here (an explicit
HDHomeRun pick is rejected; a priority-order pick falls through to the next
engine), and existing watches are paused - kept, but with nothing scheduled -
until it's turned back on. Single recordings and paid accounts never go through
this module.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import resolve_hdhomerun_free_series_workaround_enabled
from app.dvr.channel_list import split_channels
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db

logger = logging.getLogger(__name__)

_JOB_ID = "hdhomerun_series_watch_sync"
# Hourly: frequent enough that a watch is normally picked up with at least a
# day of lead time before air (insufficient lead time was itself a secondary
# suspect in one of the two real-world misses that led to this module), well
# inside the free tier's scheduling ceiling below, without hammering
# SiliconDust's API.
CHECK_INTERVAL_SECONDS = 3600
# Stay safely inside the documented free-tier "up to 3 days in advance"
# scheduling ceiling (vs. 14 for full subscribers) — see
# hdhomerun_client._FREE_TIER_GUIDE_WINDOW_THRESHOLD_DAYS.
_MAX_ADVANCE_DAYS = 2.5
# Don't bother creating a one-time rule for something airing this soon;
# there's little point and it's an easy way to spam the API every hour on a
# recurring daily show instead of catching it earlier in its window.
_MIN_ADVANCE_SECONDS = 1800
_EXISTING_RULE_MATCH_TOLERANCE_SECONDS = 300
# How long a past airing is remembered, to recognize a repeat of its episode.
_AIRING_HISTORY_SECONDS = 30 * 86400

# Syncs are triggered by the scheduler and by rule edits; overlapping runs
# would each see "not scheduled yet" and create the same rule.
_sync_lock = asyncio.Lock()

# fallback_reason recorded on a builtin rule that would have been a series
# watch if the admin opt-in were on (retried by rule_engine reconciliation).
FREE_TIER_SERIES_FALLBACK_REASON = "hdhomerun_free_tier_series"
FREE_TIER_SERIES_DISABLED_DETAIL = (
    "Recurring recordings on the HDHomeRun DVR require a SiliconDust DVR subscription. "
    "Use the Built-in DVR, or ask an admin to enable the free-account series workaround in Settings."
)


def is_enabled() -> bool:
    """Whether the admin has opted in to the free-account series workaround."""
    return resolve_hdhomerun_free_series_workaround_enabled()


def register(scheduler: AsyncIOScheduler) -> None:
    scheduler.add_job(
        sync_series_watches,
        "interval",
        seconds=CHECK_INTERVAL_SECONDS,
        id=_JOB_ID,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


def _find_occurrences(watch: dict[str, Any]) -> list[dict[str, Any]]:
    """Upcoming hdhomerun_cloud-sourced airings matching this watch's SeriesID
    within the free tier's schedulable window, earliest first."""
    series_id = watch.get("series_match_key")
    if not series_id:
        return []

    now = time.time()
    earliest = now + _MIN_ADVANCE_SECONDS
    window_end = now + _MAX_ADVANCE_DAYS * 86400

    channels = db.list_channels(True)
    channel_numbers = split_channels(watch.get("channel_id"))
    # An unknown channel matches nothing: the same series on another channel is
    # not what was asked for.
    ch_ids = [c["id"] for c in channels if not channel_numbers or c.get("channel_number") in channel_numbers]

    programs = db.list_guide_programs(ch_ids, earliest, window_end)
    candidates = [
        p
        for p in programs
        if p.get("source_provider") == "hdhomerun_cloud"
        and p.get("external_program_id") == series_id
        and p["start_ts"] >= earliest
        and (not watch.get("new_only") or p.get("is_new"))
    ]
    return sorted(candidates, key=lambda p: p["start_ts"])


def _find_next_occurrence(watch: dict[str, Any]) -> dict[str, Any] | None:
    return next(iter(_find_occurrences(watch)), None)


def _episode_key(program: dict[str, Any]) -> str | None:
    season, episode = program.get("season_number"), program.get("episode_number")
    if season is not None and episode is not None:
        return f"s{season}e{episode}"
    title = program.get("episode_title")
    return title.strip().lower() if title else None


def _matching_rule(
    official_rules: list[dict[str, Any]], series_id: str, start_ts: float
) -> dict[str, Any] | None:
    for r in official_rules:
        if r.get("SeriesID") != series_id:
            continue
        rule_start = r.get("DateTimeOnly")
        if rule_start and abs(rule_start - start_ts) <= _EXISTING_RULE_MATCH_TOLERANCE_SECONDS:
            return r
    return None


def _already_scheduled(existing_official_rules: list[dict[str, Any]], series_id: str, start_ts: float) -> bool:
    return _matching_rule(existing_official_rules, series_id, start_ts) is not None


async def _withdraw_orphaned_airings(
    settings: dict[str, Any], watch_ids: set[str], official_rules: list[dict[str, Any]], *, paused: bool
) -> list[dict[str, Any]]:
    """Cancel pending airings whose watch is gone, changed, or paused. Returns
    the remaining official rules. One that can't be cancelled is kept on record
    for the next run."""
    now = time.time()
    for airing in await asyncio.to_thread(db.list_series_watch_airings):
        watch_exists = airing["watch_id"] in watch_ids
        if airing["start_ts"] <= now or (watch_exists and not airing["stale"] and not paused):
            continue
        rule_id = airing["official_rule_id"]
        still_there = any(r.get("RecordingRuleID") == rule_id for r in official_rules)
        if rule_id and still_there:
            try:
                await hdhomerun_client.delete_recording_rule(settings, rule_id)
            except hdhomerun_client.HDHomeRunError as exc:
                logger.warning("hdhomerun_series_watch: could not withdraw official rule %s: %s", rule_id, exc)
                continue
            logger.info("hdhomerun_series_watch: withdrew pending official rule %s", rule_id)
            official_rules = [r for r in official_rules if r.get("RecordingRuleID") != rule_id]
        elif rule_id and watch_exists:
            continue  # cancelled by the user; editing or resuming the watch doesn't bring it back
        await asyncio.to_thread(db.delete_series_watch_airing, airing["watch_id"], airing["start_ts"])
    return official_rules


async def _schedule_watch(
    settings: dict[str, Any], watch: dict[str, Any], official_rules: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Schedule the watch's upcoming airings; returns the updated official rules."""
    series_id = watch["series_match_key"]
    for occurrence in await asyncio.to_thread(_find_occurrences, watch):
        start_ts = occurrence["start_ts"]
        episode_key = _episode_key(occurrence)
        airings = await asyncio.to_thread(db.list_series_watch_airings)
        mine = [a for a in airings if a["watch_id"] == watch["id"]]
        if any(
            abs(a["start_ts"] - start_ts) <= _EXISTING_RULE_MATCH_TOLERANCE_SECONDS
            or (episode_key and a["episode_key"] == episode_key)
            for a in mine
        ):
            continue

        record = {
            "watch_id": watch["id"],
            "start_ts": start_ts,
            "series_id": series_id,
            "episode_key": episode_key,
            "official_rule_id": None,
            "stale": 0,
        }
        existing = _matching_rule(official_rules, series_id, start_ts)
        if existing is not None:
            # Another watch's airing is left to that watch, so that this one
            # takes over if it's removed; anything else is the user's own rule.
            if all(a["official_rule_id"] != existing.get("RecordingRuleID") for a in airings):
                await asyncio.to_thread(db.add_series_watch_airing, record)
            continue

        channel = await asyncio.to_thread(db.get_channel, occurrence["channel_id"])
        channel_number = channel.get("channel_number") if channel else watch.get("channel_id")
        try:
            response = await hdhomerun_client.add_recording_rule(
                settings,
                {
                    "series_id": series_id,
                    "channel": channel_number,
                    "date_time": int(start_ts),
                    "start_padding": watch.get("start_padding_seconds"),
                    "end_padding": watch.get("end_padding_seconds"),
                },
            )
        except hdhomerun_client.HDHomeRunError as exc:
            logger.warning(
                "hdhomerun_series_watch: could not schedule an occurrence of %r: %s", watch.get("title"), exc
            )
            continue
        created = _matching_rule(response or [], series_id, start_ts)
        rule_id = created.get("RecordingRuleID") if created else None
        await asyncio.to_thread(db.add_series_watch_airing, {**record, "official_rule_id": rule_id})
        if created:
            official_rules = [*official_rules, created]
        logger.info(
            "hdhomerun_series_watch: scheduled %r (SeriesID %s) at %s on channel %s",
            watch.get("title"),
            series_id,
            int(start_ts),
            channel_number,
        )
    return official_rules


async def sync_series_watches() -> None:
    async with _sync_lock:
        await _sync_locked()


async def resync_changed_watch(watch_id: str) -> None:
    """Redo a watch's pending airings after an edit - including any that a sync
    already in progress is still scheduling from the old version."""
    async with _sync_lock:
        await asyncio.to_thread(db.mark_series_watch_airings_stale, watch_id)
        await _sync_locked()


async def _sync_locked() -> None:
    enabled = is_enabled()
    await asyncio.to_thread(db.prune_series_watch_airings, time.time() - _AIRING_HISTORY_SECONDS)
    watches = await asyncio.to_thread(db.list_recording_rules, "hdhomerun_series_watch")
    airings = await asyncio.to_thread(db.list_series_watch_airings)
    if not (enabled and watches) and not any(a["start_ts"] > time.time() for a in airings):
        return

    settings = await get_hdhomerun_settings_or_empty()
    if not (hdhomerun_client.is_dvr_configured(settings) or hdhomerun_client.is_tuner_configured(settings)):
        return

    try:
        official_rules = await hdhomerun_client.fetch_dvr_recording_rules(settings, strict=True)
    except Exception as exc:
        logger.warning("hdhomerun_series_watch: could not fetch official rules, skipping this run: %s", exc)
        return

    official_rules = await _withdraw_orphaned_airings(
        settings, {w["id"] for w in watches}, official_rules, paused=not enabled
    )
    for watch in watches if enabled else []:
        if watch.get("series_match_key"):
            official_rules = await _schedule_watch(settings, watch, official_rules)
