"""TheSportsDB client for looking up team fanart, badges, and league artwork,
and the status of games ESPN doesn't know.

Works without an account on the public free key; a supporter's own key can be
saved in settings. Degrades gracefully to None on any error, and reports it to
app.integrations.health.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from app.integrations import espn, health, league_logos, thesportsdb_limits
from app.integrations.sports_names import SportHint, sport_hint
from app.storage.db import get_cached_posters, get_network_integration, upsert_poster_cache

logger = logging.getLogger(__name__)

_API_ROOT = "https://www.thesportsdb.com/api/v1/json"
DEFAULT_API_KEY = "123"
API_BASE_URL = f"{_API_ROOT}/{DEFAULT_API_KEY}"
_TIMEOUT_SECONDS = 5.0

# The app used these until they stopped existing.
_OLD_LEAGUE_BADGES = "https://r2.thesportsdb.com/images/media/league/badge/"

_artwork_lock = asyncio.Lock()


def extract_matchup_teams(text: str) -> list[str]:
    """Extract candidate team names from a matchup title or episode title.

    Handles formats like:
      - 'Dallas Cowboys at Arizona Cardinals'
      - 'Arsenal vs Chelsea'
      - 'Lakers vs. Warriors'
      - 'Team A @ Team B'
      - 'SEC Championship: Team A vs. Team B'
    """
    if not text:
        return []
    for sep in (" at ", " vs. ", " vs ", " @ ", " - "):
        if sep in text:
            # The name of the event comes before the teams.
            matchup = re.sub(r"^[^:]*:\s+", "", text)
            parts = [p.strip() for p in matchup.split(sep) if p.strip()]
            cleaned = []
            for p in parts:
                # Remove rank prefixes like '#1 ', 'No. 5 '
                c = re.sub(r"^(No\.\s*\d+|#\d+)\s*", "", p)
                if c:
                    cleaned.append(c)
            return cleaned
    return [text.strip()] if text.strip() else []


class SportsDBError(Exception):
    """Carries a message that is safe to show: no URL, no key."""


async def _get_api_key() -> str:
    row = await asyncio.to_thread(get_network_integration, "thesportsdb")
    key = ((row or {}).get("settings", {}).get("api_key") or "").strip()
    return key or DEFAULT_API_KEY


# The key is part of the request's path.
_VALID_KEY = re.compile(r"[A-Za-z0-9_-]+")


async def _request(path: str, params: dict[str, str], key: str, *, record: bool = True) -> dict[str, Any]:
    sent_at = time.time()
    try:
        if not _VALID_KEY.fullmatch(key):
            raise SportsDBError("The key contains characters a key can't have")
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(f"{_API_ROOT}/{key}/{path}", params=params)
        if resp.status_code != 200:
            await _note_refusal(key, resp)
            raise SportsDBError(health.describe_status(resp.status_code))
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except SportsDBError as exc:
        if record:
            health.record_failure("thesportsdb", str(exc))
        raise
    except Exception as exc:
        if isinstance(exc, httpx.HTTPError):
            await thesportsdb_limits.note_failure(key, "unavailable")
        error = health.describe_exception(exc)
        if record:
            health.record_failure("thesportsdb", error)
        raise SportsDBError(error) from None
    await thesportsdb_limits.note_success(key, sent_at)
    if record:
        health.record_success("thesportsdb")
    return data


async def _note_refusal(key: str, resp: httpx.Response) -> None:
    retry_after = thesportsdb_limits.parse_retry_after(resp.headers.get("Retry-After"))
    if resp.status_code == 429:
        await thesportsdb_limits.note_failure(key, "limited", retry_after)
    elif resp.status_code in (401, 403):
        await thesportsdb_limits.note_failure(key, "rejected", retry_after)
    elif resp.status_code >= 500:
        await thesportsdb_limits.note_failure(key, "unavailable", retry_after)


async def _raise_if_paused(key: str) -> None:
    if await thesportsdb_limits.current_pause(key) is not None:
        raise SportsDBError("Paused after the service refused the last request")


async def _get(path: str, params: dict[str, str], *, use: thesportsdb_limits.Use, wait: bool) -> dict[str, Any]:
    key = await _get_api_key()
    await _raise_if_paused(key)
    try:
        await thesportsdb_limits.take_slot(use, wait=wait)
    except thesportsdb_limits.BusyError:
        raise SportsDBError("Other requests come first") from None
    # It may have refused another request in the meantime.
    await _raise_if_paused(key)
    return await _request(path, params, key)


async def test_connection(api_key: str | None = None) -> str:
    """Use `api_key` (the one in use if None) now, even while paused, unless
    that is for asking too often. Raises SportsDBError."""
    current = await _get_api_key()
    key = (api_key or "").strip() or current
    record = key == current
    pause = await thesportsdb_limits.current_pause(key)
    if pause is not None and pause.reason == "limited":
        minutes = math.ceil((pause.until - time.time()) / 60)
        raise SportsDBError(f"Too many requests: the service is limiting this app. Paused for {minutes} more min")
    thesportsdb_limits.count_request("status")
    data = await _request("searchteams.php", {"t": "Arsenal"}, key, record=record)
    if not data.get("teams"):
        error = "The service sent an unexpected answer"
        if record:
            health.record_failure("thesportsdb", error)
        raise SportsDBError(error)
    return "TheSportsDB"


def _team_cache_key(team_name: str, sport: str | None) -> str:
    return f"team:{sport or ''}|{' '.join(team_name.casefold().split())}"


async def _cached_team_artwork(cache_key: str) -> tuple[bool, str | None]:
    """Whether the team was looked up before, and what was found."""
    row = (await asyncio.to_thread(get_cached_posters, [cache_key])).get(cache_key)
    return (True, row["poster_url"]) if row else (False, None)


def _team_logo_cache_key(team_name: str, leagues: Sequence[str]) -> str:
    """Two leagues of the same sport may each have a team of that name."""
    return f"logo:{','.join(leagues)}|{' '.join(team_name.casefold().split())}"


def _is_team_badge(image_url: str | None) -> bool:
    return "/media/team/badge/" in (image_url or "")


def team_logo_cache_keys(team_name: str, hint: SportHint) -> list[str]:
    """Where a team's logo may have been saved, for `saved_team_logo`."""
    keys = [_team_logo_cache_key(team_name, hint.leagues)]
    # Without a sport TheSportsDB's may be of any team, or person, of that name.
    return [*keys, _team_cache_key(team_name, hint.sport)] if hint.sport else keys


def saved_team_logo(team_name: str, hint: SportHint, cached: dict[str, dict[str, Any]]) -> str | None:
    """The team's logo among `cached` (what was found of its cache keys)."""
    espn_key, *thesportsdb_key = team_logo_cache_keys(team_name, hint)
    if espn_key in cached:
        return cached[espn_key]["poster_url"]
    badge = cached[thesportsdb_key[0]]["poster_url"] if thesportsdb_key and thesportsdb_key[0] in cached else None
    return badge if _is_team_badge(badge) else None


async def find_espn_logo(team_name: str, hint: SportHint) -> str | None:
    """Doesn't count toward the limit, and has teams TheSportsDB doesn't."""
    cache_key = _team_logo_cache_key(team_name, hint.leagues)
    _, logo = await _cached_team_artwork(cache_key)
    if logo:
        return logo
    logo = await espn.find_team_logo(hint.leagues, team_name)
    if logo:
        await _cache_team_artwork(cache_key, logo)
    return logo


async def _find_team_artwork(team_name: str, hint: SportHint, *, wait: bool) -> str | None:
    logo = await find_espn_logo(team_name, hint)
    if logo:
        return logo
    cache_key = _team_cache_key(team_name, hint.sport)
    known, poster = await _cached_team_artwork(cache_key)
    if known:
        return poster
    if not wait and (_artwork_lock.locked() or thesportsdb_limits.is_busy("artwork")):
        raise SportsDBError("Other artwork is being looked up")
    async with _artwork_lock:
        # Whoever held the lock may have looked up the same team.
        known, poster = await _cached_team_artwork(cache_key)
        if known:
            return poster
        poster = await _request_team_artwork(team_name, hint.sport, wait=wait)
        await _cache_team_artwork(cache_key, poster)
        return poster


async def _cache_team_artwork(cache_key: str, poster: str | None) -> None:
    await asyncio.to_thread(
        upsert_poster_cache,
        [
            {
                "cache_key": cache_key,
                "category": "sports",
                "poster_url": poster,
                "looked_up_at": datetime.now(UTC).isoformat(),
            }
        ],
    )


async def _request_team_artwork(team_name: str, sport: str | None, *, wait: bool) -> str | None:
    data = await _get("searchteams.php", {"t": team_name}, use="artwork", wait=wait)
    for team in data.get("teams") or []:
        if sport and team.get("strSport") and team["strSport"] != sport:
            continue
        poster = team.get("strBadge") or team.get("strFanart1") or team.get("strBanner")
        if poster:
            return poster
    return None


def league_badge(title: str) -> str | None:
    """The badge of a league named in the title, without asking the service."""
    return league_logos.league_logo(title)


def is_league_badge(image_url: str | None) -> bool:
    return league_logos.is_source_url(image_url) or (image_url or "").startswith(_OLD_LEAGUE_BADGES)


async def search_sports_poster(title: str, episode_title: str | None = None, *, wait: bool = True) -> str | None:
    """Search for team artwork or league logos for a sports event.

    Raises SportsDBError if a team's artwork couldn't be looked up: the result
    would be a stand-in. That includes having to wait for other lookups, unless `wait`.
    """
    hint = sport_hint(title, episode_title)

    # 1. Try extracting teams from episode_title if it has a matchup pattern
    for team_name in extract_matchup_teams(episode_title or ""):
        poster = await _find_team_artwork(team_name, hint, wait=wait)
        if poster:
            return poster

    # 2. Check predefined league badges from title, then try it as a team
    return league_badge(title) or await _find_team_artwork(title, hint, wait=wait)


_FINISHED_STATUSES = {"MATCH FINISHED", "FINISHED", "FT", "AOT", "AET"}
_SCHEDULED_STATUSES = {"NS", "NOT STARTED"}
_NOT_PLAYED_STATUSES = {"CANC", "PST", "POST", "ABD", "AWD", "WO", "SUSP", "INT"}
_NOT_PLAYED_WORDS = ("CANCEL", "POSTPONE", "ABANDON", "SUSPEND", "FORFEIT")
# How far a game's start may be from the broadcast's.
_MAX_START_DIFFERENCE_SECONDS = 6 * 3600


_EVENT_DATE_TOLERANCE_DAYS = 1


def _event_start(event: dict[str, Any]) -> float | None:
    try:
        parsed = datetime.fromisoformat(event["strTimestamp"])
    except (KeyError, TypeError, ValueError):
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


def _best_event(
    candidates: list[dict[str, Any]], event_date: date, sport: str | None, start_ts: float | None
) -> dict[str, Any] | None:
    best_event = None
    best_delta = None
    for candidate in candidates:
        if sport and candidate.get("strSport") and candidate["strSport"] != sport:
            continue
        event_start = _event_start(candidate)
        if (
            start_ts is not None
            and event_start is not None
            and abs(event_start - start_ts) > _MAX_START_DIFFERENCE_SECONDS
        ):
            continue
        try:
            parsed = datetime.strptime(candidate.get("dateEvent") or "", "%Y-%m-%d").date()
        except ValueError:
            continue
        delta = abs((parsed - event_date).days)
        if best_delta is None or delta < best_delta:
            best_event, best_delta = candidate, delta
    if best_delta is not None and best_delta <= _EVENT_DATE_TOLERANCE_DAYS:
        return best_event
    return None


async def _find_event(
    team_a: str,
    team_b: str,
    event_date: date | None = None,
    *,
    sport: str | None = None,
    start_ts: float | None = None,
    wait: bool = True,
) -> dict[str, Any] | None:
    """Find the TheSportsDB event dict for a matchup between two teams, or `None`.

    Tries both name orderings ("A vs B" and "B vs A") since broadcast titles
    don't reliably put the home team first. A rivalry between the same two
    teams recurs every season, and which ordering returns results can vary
    by year (home/away alternates), so both orderings are always searched
    and their results pooled rather than stopping at the first non-empty one
    - otherwise a season's game can be missed entirely because the *other*
    year's game matched first.

    When `event_date` is given it is part of the search (the free tier returns
    one event, of any sport and season, without it) and only a candidate within
    `_EVENT_DATE_TOLERANCE_DAYS` of it is returned - a wrong-year score is
    worse than no score, so an unconfirmed match yields `None` instead of
    silently falling back to an unrelated past meeting. The days next to it are
    only searched if it has no match: an evening game in the US is on the next
    day in UTC. Without an `event_date` there's nothing to disambiguate with,
    so the first result found is returned.

    A known `sport` rules out the same two schools' games in other sports, and
    `start_ts` yesterday's game of the same series.
    """
    days = [event_date + timedelta(days=d) for d in (0, -1, 1)] if event_date is not None else [None]
    for day in days:
        candidates: list[dict[str, Any]] = []
        failed = False
        for first, second in ((team_a, team_b), (team_b, team_a)):
            params = {"e": f"{first}_vs_{second}".replace(" ", "_")}
            if day is not None:
                params["d"] = day.isoformat()
            try:
                events = (await _get("searchevents.php", params, use="status", wait=wait)).get("event")
            except SportsDBError:
                failed = True
                continue
            if not events or not isinstance(events, list):
                continue
            if event_date is None:
                return events[0]
            candidates.extend(events)
        if event_date is not None:
            event = _best_event(candidates, event_date, sport, start_ts)
            if event is not None:
                return event
        if failed:
            return None
    return None


def _status_from_event(event: dict[str, Any]) -> str | None:
    status = (event.get("strStatus") or "").strip()
    if not status:
        return None
    status_upper = status.upper()
    if status_upper in _FINISHED_STATUSES:
        return "finished"
    if status_upper in _SCHEDULED_STATUSES:
        return "scheduled"
    if status_upper in _NOT_PLAYED_STATUSES or any(word in status_upper for word in _NOT_PLAYED_WORDS):
        return "cancelled"
    return "live"


async def get_event_status(
    team_a: str,
    team_b: str,
    event_date: date | None = None,
    *,
    sport: str | None = None,
    start_ts: float | None = None,
    wait: bool = True,
) -> str | None:
    """Best-effort live status lookup for a matchup between two teams.

    Returns "scheduled", "live", "finished" or "cancelled", or None if the event can't be
    confidently identified. Deliberately not cached (unlike poster art) since
    status changes over the lifetime of a broadcast and a stale cached value
    could permanently hide a "finished" or "live" transition.
    """
    event = await _find_event(team_a, team_b, event_date, sport=sport, start_ts=start_ts, wait=wait)
    if event is None:
        return None
    return _status_from_event(event)


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def get_event_details(
    team_a: str,
    team_b: str,
    event_date: date | None = None,
    *,
    sport: str | None = None,
    start_ts: float | None = None,
    wait: bool = True,
) -> dict[str, Any] | None:
    """Fuller best-effort event data for Insights: status + score + venue +
    teams, or `None` if no matchup could be identified.

    Deliberately never cached, for the same reason as `get_event_status`: a
    cached "finished" status or stale score would be wrong the next time the
    modal opens mid-broadcast.

    The free TheSportsDB tier doesn't push in-progress scores in real time -
    its event record for a live game can lag the actual broadcast by many
    minutes, which is worse than showing nothing (a wrong "live" score reads
    as more authoritative than it is). So while `status == "live"`, scores
    are deliberately omitted; a `"finished"` score is a stable fact by the
    time it's reported and is shown as-is.
    """
    event = await _find_event(team_a, team_b, event_date, sport=sport, start_ts=start_ts, wait=wait)
    if event is None:
        return None
    status = _status_from_event(event)
    home_score = _int_or_none(event.get("intHomeScore"))
    away_score = _int_or_none(event.get("intAwayScore"))
    if status == "live":
        home_score = None
        away_score = None
    return {
        "status": status,
        "home_team": event.get("strHomeTeam"),
        "away_team": event.get("strAwayTeam"),
        "home_score": home_score,
        "away_score": away_score,
        "venue": event.get("strVenue"),
        "league": event.get("strLeague"),
        "date_event": event.get("dateEvent"),
        "time": event.get("strTime"),
    }
