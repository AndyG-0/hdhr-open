"""Unified poster lookup and category classification for recordings.

Combines TMDb (for movies and TV series) and TheSportsDB (for sports) to find
high-quality poster/fanart artwork.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.async_utils import run_in_background
from app.config import resolve_poster_backfill_enabled
from app.integrations import league_logos, thesportsdb, tmdb
from app.integrations.sports_names import SportHint, sport_hint
from app.storage import db

logger = logging.getLogger(__name__)

# Conservative concurrency cap for batch backfill: polite to TheSportsDB's
# free shared tier and comfortably under TMDb's ~40 req/10s limit. These
# backfills run unattended on background jobs, so throughput matters less
# than not hammering a shared free API.
_BACKFILL_CONCURRENCY = 5

# Confirmed misses are retried after this long, in case a title is later
# added to TMDb/TheSportsDB. Confirmed hits are never expired.
_MISS_TTL = timedelta(days=30)

CategoryType = Literal["shows", "movies", "sports"]
CATEGORY_TYPES: tuple[str, ...] = ("shows", "movies", "sports")

SPORTS_KEYWORDS = [
    "sport",
    "sports",
    "football",
    "basketball",
    "baseball",
    "hockey",
    "soccer",
    "golf",
    "tennis",
    "racing",
    "nascar",
    "formula 1",
    "f1",
    "olympics",
    "wrestling",
    "boxing",
    "mma",
    "ufc",
    "wwe",
    "nfl",
    "nba",
    "mlb",
    "nhl",
    "pga",
    "mls",
    "premier league",
    "champions league",
    "uefa",
    "fifa",
    "ncaa",
    "college football",
    "college basketball",
]

MOVIE_KEYWORDS = ["movie", "feature film", "film", "cinema"]


def classify_category(
    title: str = "",
    episode_title: str | None = None,
    category: str | None = None,
) -> CategoryType:
    """Classify a program into 'sports', 'movies', or 'shows' based on metadata."""
    t = (title or "").lower()
    ep = (episode_title or "").lower()
    cat = (category or "").lower()

    # 1. Check explicit guide category first if present
    if any(k in cat for k in SPORTS_KEYWORDS):
        return "sports"
    if any(k in cat for k in MOVIE_KEYWORDS):
        return "movies"
    if "series" in cat or "news" in cat or "tvshow" in cat or "episode" in cat or "comedy" in cat or "drama" in cat:
        return "shows"

    # 2. Check title keywords
    if any(re.search(r"\b" + re.escape(k) + r"\b", t) for k in SPORTS_KEYWORDS):
        return "sports"
    if any(re.search(r"\b" + re.escape(k) + r"\b", t) for k in MOVIE_KEYWORDS):
        return "movies"

    # 3. Check matchup patterns in episode_title (e.g. "Cowboys at Cardinals")
    if " at " in ep or " vs " in ep or " vs. " in ep or " @ " in ep:
        return "sports"

    # 4. Default to shows (TV shows / series / news / general TV)
    return "shows"


def _is_sports_listing(title: str, category: str | None) -> bool:
    """Says it is sports, rather than only having "A vs B" for an episode title
    the way a court show does."""
    return classify_category(title, None, category) == "sports"


_MATCHUP_RE = re.compile(r" (?:at|vs\.?|@) ", re.IGNORECASE)


def matchup_teams(episode_title: str | None, category: str | None) -> tuple[str, str] | None:
    """The two teams of a game, or None for any other program.

    Only the guide's own category counts: court shows have "A vs. B" for an
    episode title too.
    """
    if not episode_title or not category or not _is_sports_listing("", category):
        return None
    if len(_MATCHUP_RE.findall(episode_title)) != 1:
        return None
    # Classic games are listed as "2013 Marquette at Arizona State".
    teams = [re.sub(r"^(?:19|20)\d\d\s+", "", team) for team in thesportsdb.extract_matchup_teams(episode_title)]
    return (teams[0], teams[1]) if len(teams) == 2 else None


def is_movie(program: dict[str, Any]) -> bool:
    """Whether the guide lists a program as a film rather than as an episode."""
    category = program.get("category")
    return (
        classify_category("", None, category) == "movies"
        and not program.get("episode_title")
        and program.get("season_number") is None
        and program.get("episode_number") is None
    )


async def find_poster_for_program(
    title: str,
    episode_title: str | None = None,
    season_number: int | None = None,
    episode_number: int | None = None,
    category: str | None = None,
    *,
    wait: bool = True,
) -> str | None:
    """Find a poster or fanart URL across TheSportsDB and TMDb.

    Raises SportsDBError if a game's artwork couldn't be looked up now.
    """
    if _is_sports_listing(title, category):
        sports_poster = await thesportsdb.search_sports_poster(title, episode_title, wait=wait)
        if sports_poster:
            return sports_poster

    try:
        kind_hint: tmdb.Kind = "movie" if classify_category(title, episode_title, category) == "movies" else "tv"
        tmdb_poster = await tmdb.search_poster(title, kind_hint)
        if tmdb_poster:
            return tmdb_poster
    except Exception:
        logger.debug("TMDb lookup failed for %s", title, exc_info=True)

    return thesportsdb.league_badge(title)


def _normalize_key_part(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def build_cache_key(
    title: str,
    episode_title: str | None = None,
    category: str | None = None,
) -> str:
    """Bucket-qualified normalized cache key, so e.g. a movie and an
    unrelated sports event that happen to share a title never collide."""
    cat_type = classify_category(title, episode_title, category)
    return f"{cat_type}:{_normalize_key_part(title)}|{_normalize_key_part(episode_title)}"


async def find_poster_cached(
    title: str,
    episode_title: str | None = None,
    season_number: int | None = None,
    episode_number: int | None = None,
    category: str | None = None,
    *,
    wait: bool = True,
    final_only: bool = False,
) -> str | None:
    """Cache-first wrapper around `find_poster_for_program`. A cache hit
    (including a confirmed miss) never re-queries TMDb/TheSportsDB; a cache
    miss resolves once and writes the result back (hit or miss) so every
    other caller - guide ingestion, discovery, recording-completion backfill -
    shares the same result going forward.

    While a game's artwork can't be looked up, its league's badge stands in
    without being saved. `final_only` leaves the stand-in out, for callers that
    keep what they get. Without `wait`, artwork that has to wait its turn counts
    as something that can't be looked up."""
    cache_key = build_cache_key(title, episode_title, category)
    cached = await asyncio.to_thread(db.get_cached_posters, [cache_key])
    if cache_key in cached:
        return cached[cache_key]["poster_url"]

    try:
        poster_url = await find_poster_for_program(
            title, episode_title, season_number, episode_number, category, wait=wait
        )
    except Exception:
        logger.debug("Artwork lookup failed for %s", title, exc_info=True)
        return None if final_only else thesportsdb.league_badge(title)
    await asyncio.to_thread(
        db.upsert_poster_cache,
        [
            {
                "cache_key": cache_key,
                "category": classify_category(title, episode_title, category),
                "poster_url": poster_url,
                "looked_up_at": datetime.now(UTC).isoformat(),
            }
        ],
    )
    return poster_url


async def backfill_missing_images(
    rows: list[dict[str, Any]],
    *,
    write_back: Callable[[dict[str, Any], str], Awaitable[None]] | None = None,
) -> int:
    """Resolve posters for any row missing `image_url`, bounded by a
    concurrency cap. Mutates `row["image_url"]` in place for resolved rows;
    if `write_back` is given, it's awaited for each resolved row so the
    caller can persist the result elsewhere (e.g. `guide_programs`). Returns
    the count of rows backfilled.

    Sports artwork is looked up slowly. With `write_back` that goes on in the
    background after this returns; without it, what would have to wait is left
    for next time."""
    targets = [row for row in rows if not row.get("image_url")]
    if write_back is None:
        return await _resolve_images(targets, wait=False)
    sports = [row for row in targets if _is_sports_listing(row.get("title") or "", row.get("category"))]
    if sports:
        run_in_background(_resolve_images(sports, write_back=write_back))
    _look_up_logos(_matchups(rows))
    others = [row for row in targets if not _is_sports_listing(row.get("title") or "", row.get("category"))]
    return await _resolve_images(others, write_back=write_back)


async def _resolve_images(
    targets: list[dict[str, Any]],
    *,
    write_back: Callable[[dict[str, Any], str], Awaitable[None]] | None = None,
    wait: bool = True,
) -> int:
    semaphore = asyncio.Semaphore(_BACKFILL_CONCURRENCY)

    async def _resolve(row: dict[str, Any]) -> bool:
        async with semaphore:
            poster_url = await find_poster_cached(
                row.get("title") or "",
                row.get("episode_title"),
                row.get("season_number"),
                row.get("episode_number"),
                row.get("category"),
                wait=wait,
            )
        if not poster_url:
            return False
        row["image_url"] = poster_url
        if write_back is not None:
            await write_back(row, poster_url)
        return True

    resolved = await asyncio.gather(*(_resolve(row) for row in targets))
    return sum(1 for was_resolved in resolved if was_resolved)


async def cleanup_expired_poster_cache() -> None:
    """Purge confirmed misses older than the retry TTL. Confirmed hits are
    never expired - posters don't change once found."""
    cutoff = (datetime.now(UTC) - _MISS_TTL).isoformat()
    await asyncio.to_thread(db.delete_expired_poster_cache, cutoff)


Team = tuple[str, SportHint]
# When ESPN was last asked for a team's logo. A team it doesn't have isn't saved
# as such, as TheSportsDB may have it.
_logo_asked_at: dict[Team, float] = {}
_LOGO_RETRY_SECONDS = 3600


def _matchup(item: dict[str, Any]) -> tuple[Team, Team] | None:
    """The two teams a program is a game of."""
    title, category = item.get("title") or "", item.get("category")
    if not _is_sports_listing(title, category):
        return None
    for text in (item.get("episode_title"), title):
        teams = thesportsdb.extract_matchup_teams(text or "")
        if len(teams) == 2:
            hint = sport_hint(title, item.get("episode_title"), category)
            return (teams[0], hint), (teams[1], hint)
    return None


def _matchups(items: list[dict[str, Any]]) -> list[tuple[Team, Team]]:
    return [matchup for item in items if (matchup := _matchup(item))]


def _look_up_logos(matchups: list[tuple[Team, Team]]) -> None:
    """Look up in the background the teams that weren't recently, for
    `add_sports_logos` to find."""
    now = time.monotonic()
    for team in [team for team, asked_at in _logo_asked_at.items() if now - asked_at >= _LOGO_RETRY_SECONDS]:
        del _logo_asked_at[team]
    teams = {team for matchup in matchups for team in matchup} - _logo_asked_at.keys()
    if teams:
        _logo_asked_at.update(dict.fromkeys(teams, now))
        run_in_background(_find_logos(teams))


async def _find_logos(teams: set[Team]) -> None:
    try:
        for team in teams:
            await thesportsdb.find_espn_logo(*team)
    except Exception:
        logger.debug("Team logo lookup failed", exc_info=True)


async def add_sports_logos(items: list[dict[str, Any]]) -> None:
    """Add to what a list shows: `matchup_logos`, the logos of both teams of a
    game if both are known, and `league_logo_url`, the saved copy of a league's or
    sport's logo. Only what is known already: the rest is looked up meanwhile."""
    saved_leagues = await asyncio.to_thread(league_logos.saved_keys)
    matchups: list[tuple[dict[str, Any], tuple[Team, Team]]] = []
    for item in items:
        key = league_logos.logo_key(item.get("title"), item.get("episode_title"), item.get("category"))
        item["matchup_logos"] = None
        item["league_logo_url"] = league_logos.url_path(key) if key in saved_leagues else None
        # A program that isn't sports by its episode isn't by its title either.
        if item.get("category_type") == "sports" and (matchup := _matchup(item)):
            matchups.append((item, matchup))
    if not matchups:
        return

    teams = {team for _, matchup in matchups for team in matchup}
    cache_keys = {key for team in teams for key in thesportsdb.team_logo_cache_keys(*team)}
    cached = await asyncio.to_thread(db.get_cached_posters, list(cache_keys))
    logos = {team: thesportsdb.saved_team_logo(*team, cached) for team in teams}
    for item, (first, second) in matchups:
        pair = [logos[first], logos[second]]
        if all(pair) and pair[0] != pair[1]:
            item["matchup_logos"] = pair

    missing = [matchup for _, matchup in matchups if not (logos[matchup[0]] and logos[matchup[1]])]
    if not missing:
        return
    if await asyncio.to_thread(resolve_poster_backfill_enabled):
        _look_up_logos(missing)
