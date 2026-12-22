"""How well known and how well rated each movie and show in the guide is, from
TMDB, so Discovery can put well-regarded titles ahead of obscure ones.

Each title is looked up once and cached: a hit is refreshed after `_HIT_TTL`
(ratings drift slowly), a miss retried after `_MISS_TTL`. Guide refreshes
prefetch the titles airing in Discovery's window in the background, and
`cached_ratings` then reads them without any network call.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.dvr.builtin import release_dates
from app.dvr.builtin.poster_lookup import classify_category, normalize_key_part
from app.dvr.builtin.rule_expander import DEFAULT_LOOKAHEAD_SECONDS
from app.integrations import tmdb
from app.storage import db

logger = logging.getLogger(__name__)

# TMDB allows about 40 requests in 10 seconds; stay well under it.
_CONCURRENCY = 5

_MISS_TTL = timedelta(days=30)
_HIT_TTL = timedelta(days=90)

# Fewer votes than this and a rating says little: a 9.0 from a dozen
# viewers mustn't outrank a 7.8 from thousands.
_MIN_TRUSTED_VOTES = 50

# Guide filler that TMDB can't rate and Discovery never needs.
_SKIP_TITLES = {"paidprogramming", "toberannounced", "offair", "signoff"}

Rating = dict[str, Any]


def kind_of(title: str | None, episode_title: str | None, category: str | None) -> tmdb.Kind | None:
    """TMDB kind to look a listing up as; None for sports, which TMDB doesn't rate."""
    bucket = classify_category(title=title or "", episode_title=episode_title, category=category)
    if bucket == "sports":
        return None
    return "movie" if bucket == "movies" else "tv"


def rating_key(kind: str, title: str | None) -> tuple[str, str]:
    return (kind, normalize_key_part(title))


def movie_quality(rating: Rating | None) -> float:
    """Rating weighted by how many people gave it, plus a little popularity.
    About 40 for a classic, under 1 for a film hardly anyone rated."""
    if not rating or rating.get("vote_count") is None:
        return 0.0
    votes = rating["vote_count"] or 0
    score = (rating.get("vote_average") or 0.0) * math.log10(votes + 1)
    if votes < _MIN_TRUSTED_VOTES:
        score *= 0.1
    return score + 2 * math.log10((rating.get("popularity") or 0.0) + 1)


def show_quality(rating: Rating | None) -> float:
    """Popularity counts for more than for movies: a show on the air now is
    popular because people are watching it."""
    if not rating or rating.get("vote_count") is None:
        return 0.0
    votes = rating["vote_count"] or 0
    score = 0.5 * (rating.get("vote_average") or 0.0) * math.log10(votes + 1)
    if votes < _MIN_TRUSTED_VOTES:
        score *= 0.1
    return score + 3 * math.log10((rating.get("popularity") or 0.0) + 1)


def is_top_movie(rating: Rating | None) -> bool:
    return bool(rating and (rating.get("vote_count") or 0) >= 200 and (rating.get("vote_average") or 0) >= 6.5)


def is_top_show(rating: Rating | None) -> bool:
    if not rating or rating.get("vote_count") is None:
        return False
    well_rated = (rating.get("vote_count") or 0) >= 100 and (rating.get("vote_average") or 0) >= 7.0
    return well_rated or (rating.get("popularity") or 0) >= 100


def cached_ratings(programs: Iterable[dict[str, Any]]) -> dict[tuple[str, str], Rating]:
    """(kind, key) -> cached rating for guide rows. No network."""
    keys = []
    for prog in programs:
        kind = kind_of(prog.get("title"), prog.get("episode_title"), prog.get("category"))
        if kind:
            keys.append(rating_key(kind, prog.get("title")))
    return db.get_cached_title_ratings(keys)


def _titles_to_rate(rows: Iterable[dict[str, Any]], now: float) -> dict[tuple[str, str], str]:
    horizon = now + DEFAULT_LOOKAHEAD_SECONDS
    titles: dict[tuple[str, str], str] = {}
    for row in rows:
        start = row.get("start_ts") or 0
        if start < now - 6 * 3600 or start > horizon:
            continue
        kind = kind_of(row.get("title"), row.get("episode_title"), row.get("category"))
        if not kind:
            continue
        key = rating_key(kind, row.get("title"))
        if key[1] and key[1] not in _SKIP_TITLES:
            titles.setdefault(key, row["title"])
    return titles


async def prefetch_title_ratings(rows: Iterable[dict[str, Any]], now: float | None = None) -> int:
    """Look up (and cache) the rating of every uncached title airing soon.
    Returns how many were looked up."""
    titles = _titles_to_rate(rows, now if now is not None else time.time())
    if not titles:
        return 0
    cached = await asyncio.to_thread(db.get_cached_title_ratings, list(titles))
    missing = {key: title for key, title in titles.items() if key not in cached}
    if not missing or not await tmdb.is_configured():
        return 0

    semaphore = asyncio.Semaphore(_CONCURRENCY)
    looked_up_at = datetime.now(UTC).isoformat()

    async def _lookup(key: tuple[str, str], title: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        kind, cache_key = key
        async with semaphore:
            found = await tmdb.search_title_rating(title, "movie" if kind == "movie" else "tv")
        entry = {
            "kind": kind,
            "cache_key": cache_key,
            "popularity": found["popularity"] if found else None,
            "vote_average": found["vote_average"] if found else None,
            "vote_count": found["vote_count"] if found else None,
            "looked_up_at": looked_up_at,
        }
        release = None
        if kind == "movie" and found and found.get("release_date"):
            release = {
                "cache_key": release_dates.cache_key(title),
                "release_date": found["release_date"],
                "looked_up_at": looked_up_at,
            }
        return entry, release

    results = await asyncio.gather(*(_lookup(key, title) for key, title in missing.items()))
    entries = [entry for entry, _ in results]
    # The same search gave the movie's release date: save the release-date
    # prefetch that follows a second call for it.
    releases = [release for _, release in results if release]
    await asyncio.to_thread(db.upsert_title_ratings, entries)
    await asyncio.to_thread(db.upsert_release_dates, releases)
    logger.info(
        "Looked up %d title ratings on TMDB (%d found)",
        len(entries),
        sum(e["vote_count"] is not None for e in entries),
    )
    return len(entries)


async def prefetch_guide_metadata(rows: Iterable[dict[str, Any]]) -> None:
    """Background task after a guide refresh: ratings first, then the release
    dates of movies still undated (most already filled by the ratings pass)."""
    rows = list(rows)
    try:
        await prefetch_title_ratings(rows)
    except Exception:
        logger.exception("Title rating prefetch failed")
    await release_dates.prefetch_release_dates(rows)


async def cleanup_expired_title_ratings() -> None:
    now = datetime.now(UTC)
    await asyncio.to_thread(
        db.delete_expired_title_ratings, (now - _MISS_TTL).isoformat(), (now - _HIT_TTL).isoformat()
    )
