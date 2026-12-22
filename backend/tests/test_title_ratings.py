from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest

from app.dvr.builtin import title_ratings
from app.integrations.hdhomerun.guide import _guide_entry_dict
from app.storage import db

_RATINGS = {
    "The Classic": {"popularity": 40.0, "vote_average": 8.2, "vote_count": 9000, "release_date": "1974-03-01"},
    "Cheers": {"popularity": 80.0, "vote_average": 8.1, "vote_count": 1200, "release_date": None},
}


def _row(title: str, category: str, **extra) -> dict:
    return {"title": title, "category": category, "episode_title": None, "start_ts": time.time() + 3600, **extra}


@pytest.fixture
def lookup(monkeypatch):
    mock = AsyncMock(side_effect=lambda title, kind: _RATINGS.get(title))
    monkeypatch.setattr(title_ratings.tmdb, "search_title_rating", mock)
    monkeypatch.setattr(title_ratings.tmdb, "is_configured", AsyncMock(return_value=True))
    return mock


@pytest.mark.asyncio
async def test_prefetch_caches_hits_and_misses_and_skips_sports(tmp_db, lookup):
    rows = [
        _row("The Classic", "Movie"),
        _row("Cheers", "Sitcom"),
        _row("Unknown Local Show", "Talk"),
        _row("NFL Football", "Sports event, Football", episode_title="Chiefs at Bills"),
    ]

    assert await title_ratings.prefetch_title_ratings(rows) == 3

    kinds = sorted(call.args for call in lookup.call_args_list)
    assert kinds == [("Cheers", "tv"), ("The Classic", "movie"), ("Unknown Local Show", "tv")]
    cached = db.get_cached_title_ratings([("movie", "theclassic"), ("tv", "cheers"), ("tv", "unknownlocalshow")])
    assert cached[("movie", "theclassic")]["vote_count"] == 9000
    assert cached[("tv", "unknownlocalshow")]["vote_count"] is None


@pytest.mark.asyncio
async def test_prefetch_looks_each_title_up_once(tmp_db, lookup):
    await title_ratings.prefetch_title_ratings([_row("Cheers", "Sitcom")])
    await title_ratings.prefetch_title_ratings([_row("Cheers", "Sitcom")])

    assert lookup.await_count == 1


@pytest.mark.asyncio
async def test_prefetch_saves_a_movies_release_date_for_the_guide(tmp_db, lookup):
    await title_ratings.prefetch_title_ratings([_row("The Classic", "Movie")])

    assert db.get_cached_release_dates(["theclassic"])["theclassic"]["release_date"] == "1974-03-01"


@pytest.mark.asyncio
async def test_prefetch_skips_titles_outside_discoverys_window(tmp_db, lookup):
    far = time.time() + title_ratings.DEFAULT_LOOKAHEAD_SECONDS + 3600

    assert await title_ratings.prefetch_title_ratings([_row("Cheers", "Sitcom", start_ts=far)]) == 0
    lookup.assert_not_awaited()


def test_a_heavily_rated_movie_outscores_one_few_people_rated():
    classic = {"popularity": 40.0, "vote_average": 8.2, "vote_count": 9000}
    obscure = {"popularity": 1.0, "vote_average": 9.5, "vote_count": 8}

    assert title_ratings.movie_quality(classic) > 10 * title_ratings.movie_quality(obscure)
    assert title_ratings.is_top_movie(classic)
    assert not title_ratings.is_top_movie(obscure)
    assert title_ratings.movie_quality(None) == 0.0


@pytest.mark.asyncio
async def test_cleanup_drops_expired_ratings_and_keeps_fresh_ones(tmp_db):
    db.upsert_title_ratings(
        [
            {
                "kind": "tv",
                "cache_key": "miss",
                "popularity": None,
                "vote_average": None,
                "vote_count": None,
                "looked_up_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "kind": "tv",
                "cache_key": "hit",
                "popularity": 1.0,
                "vote_average": 7.0,
                "vote_count": 100,
                "looked_up_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "kind": "tv",
                "cache_key": "fresh",
                "popularity": 1.0,
                "vote_average": 7.0,
                "vote_count": 100,
                "looked_up_at": "2999-01-01T00:00:00+00:00",
            },
        ]
    )

    await title_ratings.cleanup_expired_title_ratings()

    remaining = db.get_cached_title_ratings([("tv", "miss"), ("tv", "hit"), ("tv", "fresh")])
    assert list(remaining) == [("tv", "fresh")]


def test_a_listing_without_airdates_is_not_new():
    entry = {"Title": "Rerun", "StartTime": 1, "EndTime": 2}

    assert _guide_entry_dict(entry)["is_new"] is False


def test_a_listing_first_airing_today_is_new():
    entry = {"Title": "Premiere", "StartTime": 1, "EndTime": 2, "OriginalAirdate": 1765000000, "Airdate": 1765000000}

    assert _guide_entry_dict(entry)["is_new"] is True
