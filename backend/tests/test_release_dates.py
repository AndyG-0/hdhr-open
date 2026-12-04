from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.dvr.builtin import release_dates
from app.storage import db


def _movie(title: str, **extra) -> dict:
    return {"title": title, "category": "Movie", "episode_title": None, "original_air_date": None, **extra}


@pytest.fixture
def lookup(monkeypatch):
    mock = AsyncMock(side_effect=lambda title: {"Snowbeast": "1977-04-28"}.get(title))
    monkeypatch.setattr(release_dates.tmdb, "search_movie_release", mock)
    monkeypatch.setattr(release_dates.tmdb, "is_configured", AsyncMock(return_value=True))
    return mock


@pytest.mark.asyncio
async def test_a_cached_release_date_makes_no_lookup(tmp_db, lookup):
    db.upsert_release_dates(
        [{"cache_key": "spacetruckers", "release_date": "1996-04-26", "looked_up_at": "2026-01-01"}]
    )

    found = await release_dates.prefetch_release_dates([_movie("Space Truckers")])

    assert found == {"spacetruckers": "1996-04-26"}
    lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_miss_is_stored_and_not_looked_up_again(tmp_db, lookup):
    await release_dates.prefetch_release_dates([_movie("Nothing Like It")])
    found = await release_dates.prefetch_release_dates([_movie("Nothing Like It")])

    assert found == {}
    assert lookup.await_count == 1
    assert db.get_cached_release_dates(["nothinglikeit"])["nothinglikeit"]["release_date"] is None


@pytest.mark.asyncio
async def test_misses_are_retried_after_thirty_days(tmp_db, lookup):
    old = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    recent = datetime.now(UTC).isoformat()
    db.upsert_release_dates(
        [
            {"cache_key": "oldmiss", "release_date": None, "looked_up_at": old},
            {"cache_key": "newmiss", "release_date": None, "looked_up_at": recent},
            {"cache_key": "oldhit", "release_date": "1980-01-01", "looked_up_at": old},
        ]
    )

    await release_dates.cleanup_expired_release_misses()

    assert set(db.get_cached_release_dates(["oldmiss", "newmiss", "oldhit"])) == {"newmiss", "oldhit"}


@pytest.mark.asyncio
async def test_prefetch_looks_up_each_undated_movie_once(tmp_db, lookup):
    rows = [
        _movie("Snowbeast"),
        _movie("Snowbeast"),
        _movie("Already Dated", original_air_date="1990"),
        _movie("A Show", episode_title="Pilot"),
        {"title": "News", "category": "News", "episode_title": None, "original_air_date": None},
    ]

    found = await release_dates.prefetch_release_dates(rows)

    assert found == {"snowbeast": "1977-04-28"}
    lookup.assert_awaited_once_with("Snowbeast")


@pytest.mark.asyncio
async def test_prefetch_does_nothing_without_tmdb(tmp_db, lookup, monkeypatch):
    monkeypatch.setattr(release_dates.tmdb, "is_configured", AsyncMock(return_value=False))

    assert await release_dates.prefetch_release_dates([_movie("Snowbeast")]) == {}
    lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_fill_movie_items_sets_the_release_date_on_discovery_items(tmp_db, lookup):
    items = [
        {"title": "Snowbeast", "is_movie": True, "original_airdate": None},
        {"title": "Snowbeast", "is_movie": False, "original_airdate": None},
        {"title": "Dated", "is_movie": True, "original_airdate": "1990"},
    ]

    await release_dates.fill_movie_items(items)

    assert [i["original_airdate"] for i in items] == ["1977-04-28", None, "1990"]
