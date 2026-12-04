"""ESPN client for favorited-team schedules, league rosters, rankings, team logos, and
whether a game is still being played.

Uses ESPN's unofficial "site API" (`site.api.espn.com/apis/site/v2/sports/...`)
- no API key, undocumented, can change or break without notice. Degrades
gracefully to None on any network error or unexpected response shape, same
philosophy as app.integrations.thesportsdb.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.integrations import health

logger = logging.getLogger(__name__)

API_BASE_URL = "https://site.api.espn.com/apis/site/v2/sports"
_TIMEOUT_SECONDS = 5.0
_TEAMS_CACHE_TTL_SECONDS = 24 * 3600  # rosters/league membership rarely change intra-season

LEAGUE_SLUGS: dict[str, str] = {
    "nfl": "football/nfl",
    "college-football": "football/college-football",
    "nba": "basketball/nba",
    "mlb": "baseball/mlb",
    "nhl": "hockey/nhl",
    "mens-college-basketball": "basketball/mens-college-basketball",
    "eng.1": "soccer/eng.1",
    "esp.1": "soccer/esp.1",
    "usa.1": "soccer/usa.1",
    "uefa.champions": "soccer/uefa.champions",
    "uefa.europa": "soccer/uefa.europa",
    "ger.1": "soccer/ger.1",
    "ita.1": "soccer/ita.1",
    "fra.1": "soccer/fra.1",
    "mex.1": "soccer/mex.1",
    "wnba": "basketball/wnba",
    "womens-college-basketball": "basketball/womens-college-basketball",
    "mens-college-hockey": "hockey/mens-college-hockey",
    "usa.nwsl": "soccer/usa.nwsl",
}

# league -> (fetched_at, teams)
_teams_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
# league -> when getting its teams last failed
_teams_failed_at: dict[str, float] = {}
_LOGO_RETRY_SECONDS = 300


def reset() -> None:
    _teams_cache.clear()
    _teams_failed_at.clear()
    _scoreboard_cache.clear()


async def list_league_teams(league: str) -> list[dict[str, Any]] | None:
    """All teams in `league` as [{"id", "display_name", "abbreviation", "logo_url"}].

    In-process cached with a long TTL since league membership rarely changes
    intra-season. Returns None on any failure (unknown league, network
    error, unexpected response shape) rather than raising.
    """
    teams = await _get_teams(league)
    if teams is None:
        return None
    return [
        {
            "id": str(team["id"]),
            "display_name": team.get("displayName") or team.get("name") or "",
            "abbreviation": team.get("abbreviation"),
            "logo_url": _logo_of(team),
        }
        for team in teams
    ]


async def _get_teams(league: str) -> list[dict[str, Any]] | None:
    slug = LEAGUE_SLUGS.get(league)
    if slug is None:
        return None

    cached = _teams_cache.get(league)
    if cached is not None and time.time() - cached[0] < _TEAMS_CACHE_TTL_SECONDS:
        return cached[1]

    url = f"{API_BASE_URL}/{slug}/teams"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(url, params={"limit": 1000})
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        logger.debug("espn.list_league_teams(%s) failed", league, exc_info=True)
        return None

    try:
        entries = data["sports"][0]["leagues"][0]["teams"]
        teams = [team for entry in entries if (team := entry.get("team") or {}).get("id")]
    except (KeyError, IndexError, TypeError, AttributeError):
        logger.debug("espn.list_league_teams(%s) got unexpected response shape", league, exc_info=True)
        return None

    _teams_cache[league] = (time.time(), teams)
    return teams


def _logo_of(team: dict[str, Any]) -> str | None:
    logos = team.get("logos") or []
    return logos[0].get("href") if logos else None


async def find_team_logo(leagues: Sequence[str], team_name: str) -> str | None:
    """The logo of the only team of that name in `leagues`, or None.

    A full name or a place counts before a nickname, which many schools share.
    """
    wanted = normalize_team(team_name)
    if not wanted:
        return None
    boards = await asyncio.gather(*(_teams_for_logos(league) for league in leagues))
    teams = [team for board in boards for team in board]
    for fields in (("displayName", "location"), ("shortDisplayName", "name", "nickname")):
        matching = [team for team in teams if wanted in {normalize_team(team.get(field)) for field in fields}]
        if matching:
            # The same school's logo is the same in each of its sports.
            logos = {logo for team in matching if (logo := _logo_of(team))}
            return logos.pop() if len(logos) == 1 else None
    return None


async def _teams_for_logos(league: str) -> list[dict[str, Any]]:
    if time.time() - _teams_failed_at.get(league, 0) < _LOGO_RETRY_SECONDS:
        return []
    teams = await _get_teams(league)
    if teams is None:
        _teams_failed_at[league] = time.time()
        return []
    _teams_failed_at.pop(league, None)
    return teams


async def get_team_schedule(league: str, team_id: str) -> list[dict[str, Any]] | None:
    """`team_id`'s upcoming (and recent) games as [{"event_id", "start_time"
    (epoch seconds), "broadcast_network" (str|None), "season_type" (int),
    "matchup_title", "team_names" (what each of the two teams is called,
    normalized)}].

    Deliberately NOT cached - broadcast network assignments and flex
    scheduling shift, so this is fetched fresh every sync tick.
    """
    slug = LEAGUE_SLUGS.get(league)
    if slug is None:
        return None

    url = f"{API_BASE_URL}/{slug}/teams/{team_id}/schedule"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        logger.debug("espn.get_team_schedule(%s, %s) failed", league, team_id, exc_info=True)
        return None

    games: list[dict[str, Any]] = []
    try:
        for event in data.get("events") or []:
            competitions = event.get("competitions") or []
            if not competitions:
                continue
            competition = competitions[0]
            date_str = event.get("date") or competition.get("date")
            if not date_str:
                continue
            try:
                start_time = datetime.fromisoformat(date_str.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue

            broadcast_network = None
            broadcasts = competition.get("broadcasts") or []
            if broadcasts:
                broadcast_network = (broadcasts[0].get("media") or {}).get("shortName")

            season_type = ((event.get("seasonType") or {}).get("type")) or ((data.get("season") or {}).get("type"))

            games.append(
                {
                    "event_id": str(event.get("id") or competition.get("id") or ""),
                    "start_time": start_time,
                    "broadcast_network": broadcast_network,
                    "season_type": season_type if isinstance(season_type, int) else None,
                    "matchup_title": event.get("name") or event.get("shortName") or "",
                    "team_names": [
                        sorted(_team_names(c.get("team") or {})) for c in competition.get("competitors") or []
                    ],
                }
            )
    except (KeyError, TypeError):
        logger.debug("espn.get_team_schedule(%s, %s) got unexpected response shape", league, team_id, exc_info=True)
        return None

    return [g for g in games if g["event_id"]]


@dataclass(frozen=True)
class Rankings:
    team_ids: list[str]
    # When the poll came out, if ESPN says.
    published_at: float | None


def _parse_timestamp(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC).timestamp()
    except ValueError:
        return None


async def get_rankings(league: str, poll: str = "ap") -> Rankings | None:
    """The current Top 25 for `league`, as ordered ESPN team ids.

    Only meaningful for "college-football" / "mens-college-basketball".
    Returns None on any failure.
    """
    slug = LEAGUE_SLUGS.get(league)
    if slug is None:
        return None

    url = f"{API_BASE_URL}/{slug}/rankings"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        logger.debug("espn.get_rankings(%s, %s) failed", league, poll, exc_info=True)
        return None

    try:
        rankings = data.get("rankings") or []
        chosen = None
        for entry in rankings:
            name = (entry.get("name") or entry.get("shortName") or "").lower()
            if poll.lower() in name:
                chosen = entry
                break
        if chosen is None and rankings:
            chosen = rankings[0]
        if chosen is None:
            return None
        team_ids = []
        for rank_entry in chosen.get("ranks") or []:
            team = rank_entry.get("team") or {}
            if team.get("id"):
                team_ids.append(str(team["id"]))
        return Rankings(team_ids, _parse_timestamp(chosen.get("date")))
    except (AttributeError, KeyError, TypeError):
        logger.debug("espn.get_rankings(%s, %s) got unexpected response shape", league, poll, exc_info=True)
        return None


# ESPN files games under the US Eastern date.
_EASTERN = ZoneInfo("America/New_York")
# A broadcast starts at or before its game; further off is another game.
_MAX_KICKOFF_BEFORE_RECORDING_SECONDS = 4 * 3600
_SCOREBOARD_CACHE_SECONDS = 60
_DIVISION_ONE_GROUPS = {"college-football": 80, "mens-college-basketball": 50, "womens-college-basketball": 50}
_NOT_PLAYED = ("POSTPONED", "CANCELED", "CANCELLED", "SUSPENDED", "FORFEIT", "ABANDONED")

# (league, date) -> (fetched_at, events)
_scoreboard_cache: dict[tuple[str, str], tuple[float, list[Any]]] = {}


async def _get_scoreboard(league: str, day: str) -> list[Any] | None:
    cached = _scoreboard_cache.get((league, day))
    if cached is not None and time.time() - cached[0] < _SCOREBOARD_CACHE_SECONDS:
        return cached[1]
    params: dict[str, str | int] = {"dates": day, "limit": 300}
    if league in _DIVISION_ONE_GROUPS:
        # Without it only games of ranked teams are listed.
        params["groups"] = _DIVISION_ONE_GROUPS[league]
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(f"{API_BASE_URL}/{LEAGUE_SLUGS[league]}/scoreboard", params=params)
        if resp.status_code != 200:
            health.record_failure("espn", health.describe_status(resp.status_code))
            return None
        events = resp.json()["events"]
        if not isinstance(events, list):
            raise ValueError("events is not a list")
    except Exception as exc:
        logger.debug("espn scoreboard %s %s failed", league, day, exc_info=True)
        health.record_failure("espn", health.describe_exception(exc))
        return None
    health.record_success("espn")
    for key in [k for k, (at, _) in _scoreboard_cache.items() if time.time() - at >= _SCOREBOARD_CACHE_SECONDS]:
        del _scoreboard_cache[key]
    _scoreboard_cache[(league, day)] = (time.time(), events)
    return events


def normalize_team(name: Any) -> str:
    """A team's name as compared: lower case, letters and digits only."""
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text.replace("'", "").replace("&", " and ")).strip()


def _team_names(team: dict[str, Any]) -> set[str]:
    fields = ("displayName", "shortDisplayName", "location", "name", "nickname")
    return {normalize_team(team.get(field)) for field in fields} - {""}


def _matches(event: dict[str, Any], team_a: str, team_b: str) -> bool:
    sides = [_team_names(c["team"]) for c in event["competitions"][0]["competitors"]]
    if len(sides) != 2:
        return False
    return (team_a in sides[0] and team_b in sides[1]) or (team_a in sides[1] and team_b in sides[0])


def _status_of(event: dict[str, Any]) -> str | None:
    competition = event["competitions"][0]
    status = (competition.get("status") or event["status"])["type"]
    name = str(status.get("name") or "").upper()
    if any(word in name for word in _NOT_PLAYED):
        return "cancelled"
    if status.get("state") == "post":
        return "finished"
    # A game of this broadcast that hasn't started yet is delayed.
    return "live" if status.get("state") in ("in", "pre") else None


async def get_game_status(
    leagues: Sequence[str], team_a: str, team_b: str, start_ts: float, end_ts: float
) -> str | None:
    """ "live", "finished" or "cancelled" for the game a recording from
    `start_ts` to `end_ts` is of, or None if it can't be told.

    Both team names must match exactly (as a place, a nickname, or both), and
    two possible games mean None: a wrong "finished" would cut a recording off.
    """
    a, b = normalize_team(team_a), normalize_team(team_b)
    if not a or not b:
        return None
    day = datetime.fromtimestamp(start_ts, tz=UTC).astimezone(_EASTERN).strftime("%Y%m%d")
    boards = await asyncio.gather(*(_get_scoreboard(league, day) for league in leagues if league in LEAGUE_SLUGS))
    found: list[str | None] = []
    for event in (event for board in boards for event in board or []):
        try:
            if not _matches(event, a, b):
                continue
            kickoff = datetime.fromisoformat(event["date"].replace("Z", "+00:00")).timestamp()
            if start_ts - _MAX_KICKOFF_BEFORE_RECORDING_SECONDS <= kickoff <= end_ts:
                found.append(_status_of(event))
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            continue
    return found[0] if len(found) == 1 else None


class EspnError(Exception):
    """Carries a message that is safe to show."""


async def test_connection() -> str:
    """Fetch a scoreboard now. Raises EspnError."""
    _scoreboard_cache.clear()
    day = datetime.now(_EASTERN).strftime("%Y%m%d")
    events = await _get_scoreboard("nfl", day)
    if events is None:
        raise EspnError(health.snapshot()["espn"]["error"])
    return "ESPN"
