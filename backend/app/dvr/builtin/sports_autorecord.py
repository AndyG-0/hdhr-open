"""Sports auto-recording: resolves favorited teams' (and, optionally,
currently-ranked or postseason) upcoming games to a local channel via ESPN's
broadcast-network data, and creates one-time builtin DVR recording rules for
them.

Reuses `rule_engine.create_builtin_recording_rule()`'s existing
`type="single"` handling untouched - this module only decides *which* games
to record and *which channel* to point the rule at, the shared
guide-matching engine (app.dvr.builtin.rule_expander) does the rest exactly
as it does for a manually-created single recording.

`recording_rules.channel_id` (despite the column name) stores a channel
*number* string, not a `channels.id` UUID - see `rule_engine.lookup_guide_title`.
The network->channel map (`sports_network_channel_map`) stores the UUID, for
consistency with the existing `xmltv_channel_map`/`sd_station_map`
precedent, so it's resolved to a channel number here immediately before
creating a rule.

Nothing is recorded unless the guide lists the game on that channel (see
sports_guide_match). Until the guide gets that far, or if it lists something
else, the rule keeps a placeholder title (`f"Channel {channel_number}"`), which
matches no program. Every sync looks again, and updates the rule in place.

A favorite team's whole season is scheduled. The Top 25 changes every week, so
its games are scheduled only for as long as the current poll stands.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app import jobs
from app.config import (
    resolve_default_padding_seconds,
    resolve_dvr_server_priority,
    resolve_sports_autorecord_enabled,
    resolve_sports_autorecord_top25_enabled,
)
from app.dvr.builtin import sports_guide_match
from app.dvr.builtin.network_affiliates import espn_network_token, normalize_major_network_token
from app.dvr.builtin.rule_expander import expand_rules, remove_rule, update_rule
from app.dvr.builtin.sports_guide_match import CONFIRMED, GuideMatch
from app.dvr.rule_engine import create_builtin_recording_rule
from app.integrations import espn
from app.storage import db

logger = logging.getLogger(__name__)

JOB_ID = "sports_autorecord_sync"
SYNC_INTERVAL_SECONDS = 6 * 3600  # 4x/day: broadcast assignments and flex
# scheduling shift, but not faster than this - avoids hammering ESPN's
# unofficial API.
_END_PADDING_SECONDS = 900

_RANKED_LEAGUES = ("college-football", "mens-college-basketball")
_TOP25_PREFIX = "top25_"
_POLL_PERIOD_SECONDS = 7 * 86400
# The next poll may be some hours late; Monday's games shouldn't be missed over that.
_POLL_GRACE_SECONDS = 86400

# Syncs are also started by the API, and two at once would both create a game's rule.
_sync_lock = asyncio.Lock()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def register(scheduler: AsyncIOScheduler) -> None:
    jobs.register_scheduled_job(
        scheduler,
        job_id=JOB_ID,
        name="Sports auto-record sync",
        description="Resolves favorited teams' upcoming games to channels and creates one-time recording rules.",
        func=sync_sports_autorecord,
        trigger="interval",
        seconds=SYNC_INTERVAL_SECONDS,
        # Run once immediately on startup rather than waiting a full
        # interval - otherwise a freshly-migrated/freshly-restarted backend
        # can sit for up to SYNC_INTERVAL_SECONDS with stale/NULL
        # matchup_title data on unresolved events.
        next_run_time=datetime.now(UTC),
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


def placeholder_title(channel_number: str) -> str:
    """The title of a rule that isn't to match any program yet."""
    return f"Channel {channel_number}"


def is_top25(favorite_id: str) -> bool:
    return favorite_id.startswith(_TOP25_PREFIX)


def _top25_window_end(published_at: float | None, now: float) -> float:
    """Until when the current poll stands."""
    length = _POLL_PERIOD_SECONDS + _POLL_GRACE_SECONDS
    if published_at is None:
        return now + length
    end = published_at + length
    if end <= now:
        # No new poll yet (bowl season, say): assume the old one for another week.
        end += ((now - end) // _POLL_PERIOD_SECONDS + 1) * _POLL_PERIOD_SECONDS
    return min(end, now + length)


@dataclass
class _Plan:
    """The games to record, each once."""

    games: dict[str, tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=dict)  # event id -> (fav, game)
    # Leagues for which all there is to know about the Top 25's games is known.
    complete_top25_leagues: set[str] = field(default_factory=set)
    any_schedule_failed: bool = False

    def add(self, fav: dict[str, Any], schedule: list[dict[str, Any]], now: float, until: float | None = None) -> None:
        for game in schedule:
            if game["start_time"] > now and (until is None or game["start_time"] <= until):
                # The first to claim a game two of them play in owns it.
                self.games.setdefault(game["event_id"], (fav, game))


async def _plan_favorites(plan: _Plan, favorites: list[dict[str, Any]], now: float) -> None:
    for fav in favorites:
        if not fav.get("espn_team_id"):
            continue
        schedule = await espn.get_team_schedule(fav["league"], fav["espn_team_id"])
        if schedule is None:
            plan.any_schedule_failed = True  # degrade: retry next tick
            continue
        plan.add(fav, schedule, now)


async def _plan_top25(plan: _Plan, favorites: list[dict[str, Any]], now: float) -> None:
    already_favorited = {(f["league"], f["espn_team_id"]) for f in favorites if f.get("espn_team_id")}
    for league in _RANKED_LEAGUES:
        rankings = await espn.get_rankings(league)
        if rankings is None or not rankings.team_ids:
            plan.any_schedule_failed = True
            continue
        until = _top25_window_end(rankings.published_at, now)
        complete = True
        for team_id in rankings.team_ids:
            if (league, team_id) in already_favorited:
                continue
            fav = {"id": f"{_TOP25_PREFIX}{league}_{team_id}", "league": league, "espn_team_id": team_id}
            schedule = await espn.get_team_schedule(league, team_id)
            if not schedule:
                complete = False
                continue
            plan.add(fav, schedule, now, until)
        if complete:
            plan.complete_top25_leagues.add(league)
        else:
            plan.any_schedule_failed = True


class _NetworkChannels:
    """Which local channel an ESPN network name means."""

    def __init__(self, mapped: dict[str, str], by_affiliate: dict[str, list[str]]) -> None:
        self._mapped = mapped
        self._by_affiliate = by_affiliate

    @classmethod
    def load(cls) -> _NetworkChannels:
        """Blocking."""
        mapped: dict[str, str] = {}
        for row in db.list_network_channel_map():
            name = row["network_name"]
            if row["source"] == "auto" and espn_network_token(name) is None:
                # Assigned when "CBS Sports Network" still passed for CBS.
                db.delete_network_channel_map_entry(name)
                continue
            mapped[name] = row["channel_id"]
        by_affiliate: dict[str, list[str]] = {}
        for channel in db.list_channels(True):
            token = normalize_major_network_token(channel.get("affiliate"))
            if token:
                by_affiliate.setdefault(token, []).append(channel["id"])
        return cls(mapped, by_affiliate)

    def resolve(self, network: str | None) -> str | None:
        """Blocking. A mapping of the network (manual ones always win), else
        of the OTA network it is a name of, else the one local channel with
        that affiliate. None or several are left for the user to map;
        cable/streaming networks always are."""
        if not network:
            return None
        if network in self._mapped:
            return self._mapped[network]
        token = espn_network_token(network)
        if token is None:
            return None
        if token in self._mapped:
            return self._mapped[token]
        candidates = self._by_affiliate.get(token, [])
        if len(candidates) == 1:
            db.auto_assign_network_channel_map_entry(network, candidates[0])
            self._mapped[network] = candidates[0]
            return candidates[0]
        if candidates:
            logger.warning(
                "sports_autorecord: ambiguous OTA affiliate match for %r (%d candidate channels)",
                network,
                len(candidates),
            )
        return None


def _has_started(rule: dict[str, Any], recording_rule_ids: set[str | None], now: float) -> bool:
    if rule["id"] in recording_rule_ids:
        return True
    try:
        return float(rule["series_match_key"]) <= now
    except (TypeError, ValueError):
        return False


async def sync_sports_autorecord() -> None:
    async with _sync_lock:
        if resolve_sports_autorecord_enabled():
            await _sync()


async def _sync() -> None:
    now = time.time()
    favorites = [f for f in await asyncio.to_thread(db.list_sports_favorites) if f["enabled"]]
    explicit_ids = {f["id"] for f in favorites}
    top25_enabled = resolve_sports_autorecord_top25_enabled()

    plan = _Plan()
    await _plan_favorites(plan, favorites, now)
    if top25_enabled:
        await _plan_top25(plan, favorites, now)

    channels = await asyncio.to_thread(_NetworkChannels.load)
    tracked = {row["espn_event_id"]: row for row in await asyncio.to_thread(db.list_tracked_events)}
    in_progress = await asyncio.to_thread(db.list_scheduled_recordings, "in_progress")
    recording_rule_ids = {s["rule_id"] for s in in_progress}
    priority = resolve_dvr_server_priority()

    changed = False
    for event_id, (fav, game) in plan.games.items():
        existing = tracked.get(event_id)
        owner = fav["id"]
        if existing is not None and existing["favorite_id"] in explicit_ids:
            # Its schedule may just have failed to load, leaving the game to the Top 25.
            owner = existing["favorite_id"] if is_top25(owner) else owner
        changed |= await _sync_one_event(owner, fav["league"], game, channels, existing, priority, recording_rule_ids)

    await _clean_up(plan, tracked, top25_enabled, recording_rule_ids, now)
    if changed:
        await expand_rules()


async def _clean_up(
    plan: _Plan,
    tracked: dict[str, dict[str, Any]],
    top25_enabled: bool,
    recording_rule_ids: set[str | None],
    now: float,
) -> None:
    for event_id, row in tracked.items():
        if event_id in plan.games:
            continue
        rule = None
        if row["recording_rule_id"]:
            rule = await asyncio.to_thread(db.get_recording_rule, row["recording_rule_id"])

        if row["start_ts"] > now and is_top25(row["favorite_id"]):
            # Past the poll, or of a team that isn't ranked any more.
            if top25_enabled and row["league"] not in plan.complete_top25_leagues:
                continue
            if rule and _has_started(rule, recording_rule_ids, now):
                continue
            if rule:
                await asyncio.to_thread(remove_rule, rule["id"])
            await asyncio.to_thread(db.delete_tracked_event, event_id)
            continue

        # Favorite deletion cleans up synchronously (see app.api.sports); this
        # only mops up events that fell out of the schedule on their own. A
        # schedule that failed to load says nothing: the row of a game the
        # user cancelled is what keeps it cancelled.
        if rule or (row["start_ts"] > now and plan.any_schedule_failed):
            continue
        await asyncio.to_thread(db.delete_tracked_event, event_id)


async def _sync_one_event(
    owner: str,
    league: str,
    game: dict[str, Any],
    channels: _NetworkChannels,
    existing: dict[str, Any] | None,
    priority: Sequence[str],
    recording_rule_ids: set[str | None],
) -> bool:
    """Returns whether a rule was changed that must be expanded anew."""
    now = time.time()
    network = game["broadcast_network"]
    event: dict[str, Any] = {
        "espn_event_id": game["event_id"],
        "favorite_id": owner,
        "recording_rule_id": existing["recording_rule_id"] if existing else None,
        "league": league,
        "start_ts": game["start_time"],
        "network_name": network,
        "matchup_title": game.get("matchup_title"),
        "title_resolved": bool(existing and existing["title_resolved"]),
        "guide_state": existing.get("guide_state") if existing else None,
        "updated_at": _now_iso(),
    }

    rule = None
    if existing and existing["recording_rule_id"]:
        rule = await asyncio.to_thread(db.get_recording_rule, existing["recording_rule_id"])
        if rule is None and existing["start_ts"] > now:
            # The user removed it, so it isn't made again.
            await asyncio.to_thread(db.upsert_tracked_event, {**event, "guide_state": None})
            return False
        if rule is not None and _has_started(rule, recording_rule_ids, now):
            return False

    channel_id = await asyncio.to_thread(channels.resolve, network)
    if channel_id is None:
        if network is None:
            if rule is not None:
                # No network announced (any more): keep what there is.
                await asyncio.to_thread(db.upsert_tracked_event, event)
            return False
        if rule is not None:
            await asyncio.to_thread(remove_rule, rule["id"])
        # Surfaced as unresolved, for the user to map.
        unresolved = {**event, "recording_rule_id": None, "title_resolved": False, "guide_state": None}
        await asyncio.to_thread(db.upsert_tracked_event, unresolved)
        return False

    channel = await asyncio.to_thread(db.get_channel, channel_id)
    if channel is None:
        logger.warning("sports_autorecord: mapped channel_id %r no longer exists, skipping", channel_id)
        return False
    if rule is not None and rule["channel_id"] != channel["channel_number"]:
        # Moved by the user (or the mapping changed); right if the guide says so.
        own_channel = await asyncio.to_thread(_channel_by_number, rule["channel_id"])
        if own_channel is None:
            # The user's own choice, such as any channel.
            await asyncio.to_thread(db.upsert_tracked_event, {**event, "guide_state": None})
            return False
        own_match = await asyncio.to_thread(sports_guide_match.find_game, own_channel, game, league)
        if own_match.names_teams:
            channel = own_channel

    match = await asyncio.to_thread(sports_guide_match.find_game, channel, game, league)
    number = channel["channel_number"]  # critical: the NUMBER, not the UUID - see module docstring
    wanted = _rule_fields(match, number, game)
    event |= {"title_resolved": match.state == CONFIRMED, "guide_state": match.state}

    changed = False
    if rule is None:
        rule = await _create_rule(wanted, priority)
    elif any(rule[key] != value for key, value in wanted.items()):
        await asyncio.to_thread(update_rule, rule["id"], **wanted)
        changed = True
    await asyncio.to_thread(db.upsert_tracked_event, {**event, "recording_rule_id": rule["id"]})
    return changed


def _channel_by_number(number: str | None) -> dict[str, Any] | None:
    return next((c for c in db.list_channels(True) if c["channel_number"] == number), None)


def _rule_fields(match: GuideMatch, channel_number: str, game: dict[str, Any]) -> dict[str, Any]:
    start = match.start_ts if match.state == CONFIRMED and match.start_ts is not None else game["start_time"]
    return {
        "title": match.title if match.state == CONFIRMED else placeholder_title(channel_number),
        "series_match_key": str(int(start)),
        "channel_id": channel_number,
        "title_match_mode": "exact",
    }


async def _create_rule(fields: dict[str, Any], priority: Sequence[str]) -> dict[str, Any]:
    # Sports auto-record always creates on the Built-in engine (see module
    # docstring) regardless of `priority`, so this is only a genuine
    # "fallback" - worth badging in the UI - when the user has actually
    # configured a different engine (hdhomerun) as their preferred default.
    fallback_reason = None if priority and priority[0] == "builtin" else "sports_autorecord"
    default_start, default_end = await asyncio.to_thread(resolve_default_padding_seconds)
    return await create_builtin_recording_rule(
        series_id=None,
        date_time=int(fields["series_match_key"]),
        channel=fields["channel_id"],
        recent_only=False,
        start_padding=default_start,
        end_padding=max(_END_PADDING_SECONDS, default_end),
        max_episodes_to_keep=None,
        title=fields["title"],
        title_match_mode=fields["title_match_mode"],
        keyword_query=None,
        fallback_reason=fallback_reason,
    )
