"""Rule expansion engine for the builtin DVR.

Expands recurring series and single-airing recording rules against stored
guide_programs into concrete scheduled_recordings.

Supports both:
1. HDHomeRun Cloud Schedule: Matched via SiliconDust SeriesID (external_program_id).
2. EPG / XMLTV Schedules: Matched via normalized title and episode metadata.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from datetime import UTC, date, datetime
from typing import Any

from app.config import resolve_guide_provider_priority
from app.dvr.builtin.poster_lookup import matchup_teams
from app.dvr.channel_list import split_channels
from app.errors import ConflictError, NotFoundError
from app.storage import db

logger = logging.getLogger(__name__)

DEFAULT_LOOKAHEAD_SECONDS = 14 * 24 * 3600  # 14 days
_WHITESPACE_RE = re.compile(r"\s+")

# Expansion runs on a worker thread from both the scheduler and the rules API;
# overlapping runs would each miss the other's uncommitted rows.
_expand_lock = threading.Lock()

# Fallback grace period for a "single" rule that never produced a
# scheduled_recording at all (e.g. the target airing dropped out of the
# guide before expansion ever matched it). series_match_key only records the
# airing's start time, not its duration, so this has to be generous enough
# to outlast any real program plus its end padding.
_SINGLE_RULE_FALLBACK_GRACE_SECONDS = 6 * 3600


def normalize_title(title: str) -> str:
    """Normalize a show title for robust EPG matching across feeds."""
    return _WHITESPACE_RE.sub(" ", title.strip().lower())


def _channel_lookup_maps() -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    """Return (channels_by_id, id_by_number, number_by_id)."""
    channels = db.list_channels(True)
    channels_by_id = {c["id"]: c for c in channels}
    id_by_number = {c["channel_number"]: c["id"] for c in channels if c.get("channel_number")}
    number_by_id = {c["id"]: c["channel_number"] for c in channels if c.get("channel_number")}
    return channels_by_id, id_by_number, number_by_id


_DEDUP_TOLERANCE_SECONDS = 300  # bucket width below must equal this — see _bucket()


EpisodeTitleKey = tuple[str, str, date | None]


def _bucket(ts: float) -> int:
    return int(ts // _DEDUP_TOLERANCE_SECONDS)


def _airing_start(s: dict[str, Any]) -> float:
    """The airing's unpadded start (older rows may only have the padded one)."""
    program_start = s.get("program_start_ts")
    return float(program_start if program_start is not None else s["start_ts"])


def _to_date(value: Any) -> date | None:
    """A guide's original air date: an ISO date, or midnight UTC as a timestamp."""
    text = str(value or "").strip()
    try:
        if text.isdigit():
            return datetime.fromtimestamp(int(text), UTC).date()
        return date.fromisoformat(text[:10])
    except (ValueError, OverflowError, OSError):
        return None


def _episode_title_key(program: dict[str, Any]) -> EpisodeTitleKey:
    """What identifies an episode by its title. Teams meet more than once under
    the same "A at B", so a game is also known by the day it's played."""
    title, episode_title = program.get("title") or "", program["episode_title"]
    day = None
    if matchup_teams(episode_title, program.get("category")):
        day = _to_date(program.get("original_air_date")) or datetime.fromtimestamp(_airing_start(program)).date()
    return normalize_title(title), normalize_title(episode_title), day


def _index_scheduled(
    s: dict[str, Any],
    by_channel_bucket: dict[tuple[str, int], list[dict[str, Any]]],
    by_rule_bucket: dict[tuple[str, int], list[dict[str, Any]]],
) -> None:
    b = _bucket(_airing_start(s))
    by_channel_bucket.setdefault((s["channel_id"], b), []).append(s)
    rule_id = s.get("rule_id")
    if rule_id:
        by_rule_bucket.setdefault((rule_id, b), []).append(s)


def _is_already_recorded_or_scheduled(
    rule_id: str,
    channel_id: str,
    start_ts: float,
    program: dict[str, Any],
    by_channel_bucket: dict[tuple[str, int], list[dict[str, Any]]],
    by_rule_bucket: dict[tuple[str, int], list[dict[str, Any]]],
    by_season_episode: dict[tuple[str, int, int], dict[str, Any]],
    by_episode_title: dict[EpisodeTitleKey, dict[str, Any]],
    *,
    ignore_cancelled: bool = False,
) -> bool:
    """Check if this airing is already scheduled or recorded, via the
    prebuilt lookup structures (see expand_rules_sync)."""
    title = program["title"]
    season_number, episode_number = program.get("season_number"), program.get("episode_number")

    # Check scheduled recordings: bucket width == tolerance, so any match
    # within +/-300s falls in the same or an adjacent bucket.
    b = _bucket(start_ts)
    for offset in (-1, 0, 1):
        nearby = (*by_channel_bucket.get((channel_id, b + offset), ()), *by_rule_bucket.get((rule_id, b + offset), ()))
        for s in nearby:
            # Cancelling a show doesn't cancel what later replaces it in its slot.
            if s.get("status") == "cancelled" and (
                ignore_cancelled or normalize_title(s.get("title") or "") != normalize_title(title)
            ):
                continue
            if abs(_airing_start(s) - start_ts) < _DEDUP_TOLERANCE_SECONDS:
                return True

    # Check already completed recordings
    norm_title = normalize_title(title)
    if (
        season_number is not None
        and episode_number is not None
        and (norm_title, season_number, episode_number) in by_season_episode
    ):
        return True
    if program.get("episode_title") and _episode_title_key(program) in by_episode_title:
        return True

    return False


_KEYWORD_FIELDS = ("episode_title", "synopsis", "category", "title")


def _title_matches(rule_title: str, program_title: str, mode: str) -> bool:
    if not rule_title or not program_title:
        return False
    norm_rule = normalize_title(rule_title)
    norm_prog = normalize_title(program_title)
    if mode == "contains":
        return norm_rule in norm_prog
    return norm_rule == norm_prog


def _keyword_matches(keyword_query: str | None, program: dict[str, Any]) -> bool:
    """Inclusion filter: matches if any comma-separated term is a substring of
    the program's episode_title/synopsis/category/title. No filter -> match."""
    if not keyword_query:
        return True
    terms = [normalize_title(t) for t in keyword_query.split(",") if t.strip()]
    if not terms:
        return True
    haystacks = [normalize_title(program.get(f) or "") for f in _KEYWORD_FIELDS]
    return any(term in haystack for term in terms for haystack in haystacks)


def _match_airing(rule: dict[str, Any], program: dict[str, Any]) -> bool:
    """Determine if a guide_program matches a recording rule."""
    rule_title = rule.get("title", "")
    rule_series_key = rule.get("series_match_key")
    title_mode = rule.get("title_match_mode") or "exact"
    program_ext_id = program.get("external_program_id")
    program_title = program.get("title", "")

    # 1. HDHomeRun SeriesID matching (for rules with SiliconDust SeriesID e.g. EP..., SH...)
    # 2. Title matching (for XMLTV/EPG feeds or generic title rules) - exact or
    #    'contains' (substring), per rule.title_match_mode.
    matched = (rule_series_key and program_ext_id and program_ext_id == rule_series_key) or _title_matches(
        rule_title, program_title, title_mode
    )
    if not matched:
        return False

    # 3. Optional keyword inclusion filter (e.g. rule title "College Football",
    #    keyword_query "Ohio State") - AND'd on top of the title/series match.
    return _keyword_matches(rule.get("keyword_query"), program)


def cleanup_expired_single_rules(
    rules: list[dict[str, Any]], all_scheduled: list[dict[str, Any]], now: float
) -> set[str]:
    """Delete "single" (one-time) builtin rules once their airing is done.

    A single rule exists to schedule exactly one recording; once that
    recording has run its course (or, failing that, once the target airing
    is old enough that it's clearly never going to be scheduled), the rule
    no longer matches anything and keeping it around only clutters the
    scheduled-recordings list. Series rules are left alone - they keep
    matching new airings indefinitely.
    """
    statuses_by_rule: dict[str, list[str | None]] = {}
    for s in all_scheduled:
        rule_id = s.get("rule_id")
        if rule_id:
            statuses_by_rule.setdefault(rule_id, []).append(s.get("status"))

    deleted: set[str] = set()
    for rule in rules:
        if rule.get("type") != "single":
            continue
        rule_id = rule["id"]
        statuses = statuses_by_rule.get(rule_id)
        if statuses is not None:
            # Still has a pending (or currently recording) instance - not expired yet.
            if any(status in ("scheduled", "in_progress") for status in statuses):
                continue
        else:
            try:
                target_ts = float(rule["series_match_key"]) if rule.get("series_match_key") else None
            except ValueError:
                target_ts = None
            if target_ts is None or now < target_ts + _SINGLE_RULE_FALLBACK_GRACE_SECONDS:
                continue

        db.delete_recording_rule(rule_id)
        db.delete_scheduled_recordings_for_rule(rule_id)
        deleted.add(rule_id)
        logger.info("Deleted expired single-airing recording rule [%s] '%s'", rule_id, rule.get("title"))

    return deleted


def _index_episode(
    entry: dict[str, Any],
    by_season_episode: dict[tuple[str, int, int], dict[str, Any]],
    by_episode_title: dict[EpisodeTitleKey, dict[str, Any]],
) -> None:
    norm_title = normalize_title(entry.get("title") or "")
    season, episode = entry.get("season_number"), entry.get("episode_number")
    if season is not None and episode is not None:
        by_season_episode[(norm_title, season, episode)] = entry
    if entry.get("episode_title"):
        by_episode_title[_episode_title_key(entry)] = entry


def _is_still_in_guide(s: dict[str, Any], programs: list[dict[str, Any]]) -> bool:
    """Whether a pending row's airing is still listed in its slot. A show that
    moved leaves a stale row behind, which must not hide the new airing."""
    title = normalize_title(s.get("title") or "")
    return any(
        abs(p["start_ts"] - _airing_start(s)) < _DEDUP_TOLERANCE_SECONDS and normalize_title(p["title"]) == title
        for p in programs
    )


def expand_rules_sync(lookahead_seconds: float = DEFAULT_LOOKAHEAD_SECONDS) -> list[dict[str, Any]]:
    """Synchronous rule expansion run against SQLite."""
    with _expand_lock:
        return _expand_rules_locked(lookahead_seconds)


def remove_rule(rule_id: str) -> None:
    """Delete a rule and what it has pending. Waits for a running expansion,
    which could otherwise schedule the deleted rule again."""
    with _expand_lock:
        db.delete_recording_rule(rule_id)
        db.delete_scheduled_recordings_for_rule(rule_id)


def update_rule(rule_id: str, **fields: Any) -> None:
    """Change a rule and drop what it has pending, for the next expansion to redo."""
    with _expand_lock:
        db.update_recording_rule(rule_id, **fields)
        db.delete_scheduled_recordings_for_rule(rule_id, keep_cancelled=True)


def _get_airing(scheduled_id: str) -> dict[str, Any]:
    row = db.get_scheduled_recording(scheduled_id)
    if row is None:
        raise NotFoundError("Scheduled airing not found")
    return row


def cancel_airing(scheduled_id: str) -> None:
    """Skip one airing and keep it skipped. Its rule still records the others;
    a rule for this airing alone goes with it."""
    with _expand_lock:
        row = _get_airing(scheduled_id)
        if row["status"] == "cancelled":
            return
        if not db.cancel_scheduled_recording(scheduled_id):
            raise ConflictError("Only an upcoming airing can be cancelled")
        rule = db.get_recording_rule(row["rule_id"]) if row.get("rule_id") else None
        if rule and rule.get("type") == "single":
            db.delete_recording_rule(rule["id"])
            db.delete_scheduled_recordings_for_rule(rule["id"])


def restore_airing(scheduled_id: str) -> None:
    """Record a cancelled airing after all."""
    with _expand_lock:
        row = _get_airing(scheduled_id)
        if row["status"] == "scheduled":
            return
        if row["status"] != "cancelled" or row["end_ts"] <= time.time():
            raise ConflictError("Only an upcoming airing can be restored")
        for other in db.list_scheduled_recordings():
            if (
                other["status"] in ("scheduled", "in_progress")
                and other["channel_id"] == row["channel_id"]
                and abs(_airing_start(other) - _airing_start(row)) < _DEDUP_TOLERANCE_SECONDS
            ):
                raise ConflictError("This airing is already scheduled by another rule")
        # Redo what the rule has pending: a repeat may have taken this one's place.
        if row.get("rule_id"):
            db.delete_scheduled_recordings_for_rule(row["rule_id"], keep_cancelled=True)
        db.update_scheduled_recording_status(scheduled_id, "scheduled")
        _expand_rules_locked(DEFAULT_LOOKAHEAD_SECONDS)


def _expand_rules_locked(lookahead_seconds: float) -> list[dict[str, Any]]:
    now = time.time()
    end_window = now + lookahead_seconds

    rules = db.list_recording_rules(provider="builtin")
    if not rules:
        return []

    existing_scheduled_raw = db.list_scheduled_recordings()
    deleted_rule_ids = cleanup_expired_single_rules(rules, existing_scheduled_raw, now)
    if deleted_rule_ids:
        rules = [r for r in rules if r["id"] not in deleted_rule_ids]
        if not rules:
            return []

    channels_by_id, id_by_number, number_by_id = _channel_lookup_maps()
    all_channel_ids = list(channels_by_id.keys())
    if not all_channel_ids:
        return []

    # Fetch guide programs in window
    raw_programs = db.list_guide_programs(all_channel_ids, now - 3600, end_window)
    priority = resolve_guide_provider_priority()
    resolved_programs_by_channel = db.resolve_guide_programs(list(channels_by_id.values()), raw_programs, priority)

    # "interrupted" is what DVREngine.recover_on_startup() stamps a scheduled
    # row with after a crash/restart, and "failed" is what CapturePipeline.
    # stop_capture() stamps a recording with when a (force-)terminated file
    # landed under the minimum-bytes threshold - both have to count as "this
    # airing instance already has a row" or the very next expand_rules tick
    # (which fires immediately on every startup, per engine.py's scheduler
    # registration) schedules a duplicate for the same still-airing episode,
    # stacking a second tuner grab on a surviving orphan, or silently
    # undoing a manual force-terminate. "cancelled" is an airing the user
    # skipped.
    existing_scheduled = [
        s
        for s in existing_scheduled_raw
        if s.get("status") in ("scheduled", "in_progress", "completed", "interrupted", "failed", "cancelled")
    ]
    existing_recordings = db.list_completed_recordings()

    by_season_episode: dict[tuple[str, int, int], dict[str, Any]] = {}
    by_episode_title: dict[EpisodeTitleKey, dict[str, Any]] = {}
    for r in existing_recordings:
        _index_episode(r, by_season_episode, by_episode_title)

    by_channel_bucket: dict[tuple[str, int], list[dict[str, Any]]] = {}
    by_rule_bucket: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for s in existing_scheduled:
        _index_scheduled(s, by_channel_bucket, by_rule_bucket)
        # A later airing of an episode that's already on its way is a repeat.
        if s["status"] == "in_progress" or (
            s["status"] == "scheduled"
            and _is_still_in_guide(s, resolved_programs_by_channel.get(s["channel_id"], []))
        ):
            _index_episode(s, by_season_episode, by_episode_title)

    newly_scheduled: list[dict[str, Any]] = []

    for rule in rules:
        rule_id = rule["id"]
        rule_type = rule.get("type", "series")
        rule_channels = split_channels(rule.get("channel_id"))  # channel_id UUIDs or channel_numbers
        start_padding = rule.get("start_padding_seconds", 0)
        end_padding = rule.get("end_padding_seconds", 0)

        # Target channels to inspect for this rule
        if rule_channels:
            # A channel that's gone from the lineup matches nothing; widening to
            # every channel would record something the user never asked for.
            candidate_ids = (id_by_number.get(c, c) for c in rule_channels)
            target_channels = [c for c in candidate_ids if c in channels_by_id]
        else:
            target_channels = all_channel_ids

        for ch_id in target_channels:
            programs = resolved_programs_by_channel.get(ch_id, [])
            for prog in programs:
                start_ts = prog["start_ts"]
                end_ts = prog["end_ts"]

                # Must not have already ended
                if end_ts <= now:
                    continue

                # Single airing rule check (match specific start timestamp if given)
                if rule_type == "single" and rule.get("series_match_key"):
                    try:
                        rule_ts = float(rule["series_match_key"])
                        if abs(start_ts - rule_ts) > 300:
                            continue
                    except ValueError:
                        pass

                # Check if program matches rule
                if not _match_airing(rule, prog):
                    continue

                # For series rules with new_only set, skip reruns / non-new airings
                if rule_type == "series" and rule.get("new_only") and not prog.get("is_new"):
                    continue

                # Check deduplication (also covers the new-only "already
                # recorded this episode" check for series rules, since this
                # runs unconditionally regardless of new_only/is_new)
                if _is_already_recorded_or_scheduled(
                    rule_id,
                    ch_id,
                    start_ts,
                    prog,
                    by_channel_bucket,
                    by_rule_bucket,
                    # The user picked this exact airing, so an earlier copy of
                    # the episode must not suppress it.
                    {} if rule_type == "single" else by_season_episode,
                    {} if rule_type == "single" else by_episode_title,
                    ignore_cancelled=rule_type == "single",
                ):
                    continue

                padded_start = max(0.0, start_ts - start_padding)
                padded_end = end_ts + end_padding
                scheduled_id = f"sched_{rule_id}_{ch_id}_{int(start_ts)}"

                scheduled_entry = {
                    "id": scheduled_id,
                    "rule_id": rule_id,
                    "channel_id": ch_id,
                    "guide_program_id": prog.get("external_program_id"),
                    "title": prog.get("title") or rule.get("title", ""),
                    "episode_title": prog.get("episode_title"),
                    "season_number": prog.get("season_number"),
                    "episode_number": prog.get("episode_number"),
                    "synopsis": prog.get("synopsis"),
                    "image_url": prog.get("image_url"),
                    "original_air_date": prog.get("original_air_date"),
                    "category": prog.get("category"),
                    "program_start_ts": start_ts,
                    "start_ts": padded_start,
                    "end_ts": padded_end,
                    "status": "scheduled",
                    "recording_id": None,
                }

                db.upsert_scheduled_recording(scheduled_entry)
                newly_scheduled.append(scheduled_entry)
                _index_scheduled(scheduled_entry, by_channel_bucket, by_rule_bucket)
                _index_episode(scheduled_entry, by_season_episode, by_episode_title)

    logger.info("Rule expansion completed (%d new airings scheduled)", len(newly_scheduled))
    return newly_scheduled


async def expand_rules(lookahead_seconds: float = DEFAULT_LOOKAHEAD_SECONDS) -> list[dict[str, Any]]:
    """Asynchronous wrapper for expand_rules_sync."""
    return await asyncio.to_thread(expand_rules_sync, lookahead_seconds)
