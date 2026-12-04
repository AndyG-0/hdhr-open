"""Release dates of movies from TMDB, for guides (like the XMLTV feed) that
list a movie without one.

Each title is looked up once: a found date is cached forever, a miss is
retried after `_MISS_TTL`. Guide refreshes prefetch every undated movie in the
background, and `fill_from_cache` then fills guide rows without any network call.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.dvr.builtin.poster_lookup import is_movie, normalize_key_part
from app.integrations import tmdb
from app.storage import db

logger = logging.getLogger(__name__)

# TMDB allows about 40 requests in 10 seconds; stay well under it.
_CONCURRENCY = 5

_MISS_TTL = timedelta(days=30)


def cache_key(title: str | None) -> str:
    return normalize_key_part(title)


def _undated_movie_titles(rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Cache key -> title, for guide rows that are movies without a date."""
    titles: dict[str, str] = {}
    for row in rows:
        if row.get("original_air_date") or not is_movie(row):
            continue
        key = cache_key(row.get("title"))
        if key:
            titles.setdefault(key, row["title"])
    return titles


async def _resolve(titles: dict[str, str]) -> dict[str, str]:
    """Cache key -> release date for `titles`, looking up the uncached ones."""
    if not titles:
        return {}
    cached = await asyncio.to_thread(db.get_cached_release_dates, list(titles))
    found = {key: entry["release_date"] for key, entry in cached.items() if entry["release_date"]}
    missing = {key: title for key, title in titles.items() if key not in cached}
    if not missing or not await tmdb.is_configured():
        return found

    semaphore = asyncio.Semaphore(_CONCURRENCY)

    async def _lookup(key: str, title: str) -> dict[str, Any]:
        async with semaphore:
            release_date = await tmdb.search_movie_release(title)
        return {"cache_key": key, "release_date": release_date, "looked_up_at": datetime.now(UTC).isoformat()}

    entries = await asyncio.gather(*(_lookup(key, title) for key, title in missing.items()))
    await asyncio.to_thread(db.upsert_release_dates, list(entries))
    found.update({e["cache_key"]: e["release_date"] for e in entries if e["release_date"]})
    logger.info(
        "Looked up %d movie release dates on TMDB (%d found)",
        len(entries),
        sum(bool(e["release_date"]) for e in entries),
    )
    return found


async def prefetch_release_dates(rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Look up (and cache) the release date of every undated movie in `rows`."""
    try:
        return await _resolve(_undated_movie_titles(rows))
    except Exception:
        logger.exception("Movie release date prefetch failed")
        return {}


async def fill_movie_items(items: list[dict[str, Any]]) -> None:
    """Set `original_airdate` on airing dicts (see app.guide.airings) for movies without one."""
    undated = [item for item in items if item.get("is_movie") and not item.get("original_airdate")]
    titles: dict[str, str] = {}
    for item in undated:
        key = cache_key(item.get("title"))
        if key:
            titles.setdefault(key, item["title"])
    try:
        found = await _resolve(titles)
    except Exception:
        logger.exception("Movie release date lookup failed")
        return
    for item in undated:
        release_date = found.get(cache_key(item.get("title")))
        if release_date:
            item["original_airdate"] = release_date


def fill_from_cache(rows: Iterable[dict[str, Any]]) -> None:
    """Set `original_air_date` on guide rows for movies whose date is cached. No network."""
    undated = [row for row in rows if not row.get("original_air_date") and is_movie(row)]
    if not undated:
        return
    cached = db.get_cached_release_dates([cache_key(row.get("title")) for row in undated])
    for row in undated:
        entry = cached.get(cache_key(row.get("title")))
        if entry and entry["release_date"]:
            row["original_air_date"] = entry["release_date"]


async def cleanup_expired_release_misses() -> None:
    cutoff = (datetime.now(UTC) - _MISS_TTL).isoformat()
    await asyncio.to_thread(db.delete_expired_release_misses, cutoff)
