from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app import async_utils
from app.dvr import recordings as dvr_recordings
from app.dvr.builtin import poster_lookup
from app.integrations import espn, league_logos, thesportsdb
from app.storage import db

ESPN = "https://a.espncdn.com/i/teamlogos"
LOGOS = {
    ("college-football", "Purdue"): f"{ESPN}/ncaa/500/2509.png",
    ("college-football", "Iowa"): f"{ESPN}/ncaa/500/2294.png",
    ("college-football", "Arizona"): f"{ESPN}/ncaa/500/12.png",
    ("college-football", "Houston"): f"{ESPN}/ncaa/500/248.png",
    ("nfl", "Arizona"): f"{ESPN}/nfl/500/ari.png",
    ("nfl", "Houston"): f"{ESPN}/nfl/500/hou.png",
}


@pytest.fixture
def find_logo(tmp_db, monkeypatch):
    async def find(leagues, team):
        return LOGOS.get((leagues[0], team)) if leagues else None

    mock = AsyncMock(side_effect=find)
    monkeypatch.setattr(espn, "find_team_logo", mock)
    monkeypatch.setattr(thesportsdb, "_get", AsyncMock(side_effect=AssertionError("asked TheSportsDB")))
    return mock


def _game(episode_title: str | None = "Purdue at Iowa", title: str = "College Football", **extra):
    return {
        "title": title,
        "episode_title": episode_title,
        "category": "Sports",
        "category_type": "sports",
        "image_url": "https://img.example.com/poster.jpg",
        **extra,
    }


async def _settle() -> None:
    while tasks := list(async_utils._background_tasks):
        await asyncio.wait_for(asyncio.gather(*tasks), 2)


async def _decorated(*items):
    """As the list looks the second time it is opened."""
    await poster_lookup.add_sports_logos([dict(item) for item in items])
    await _settle()
    result = [dict(item) for item in items]
    await poster_lookup.add_sports_logos(result)
    return result


@pytest.mark.asyncio
async def test_a_game_shows_both_teams(find_logo):
    [game] = await _decorated(_game())
    assert game["matchup_logos"] == [f"{ESPN}/ncaa/500/2509.png", f"{ESPN}/ncaa/500/2294.png"]
    assert game["image_url"] == "https://img.example.com/poster.jpg"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "game",
    [
        _game("Purdue at Nowhere State"),
        _game("Nowhere State at Purdue"),
        _game("Purdue at Purdue"),
        _game("Teams TBA"),
        _game(None),
        _game("Purdue vs. Iowa vs. Houston"),
        _game(title="Divorce Court", category="Reality", category_type="sports"),
    ],
)
async def test_anything_else_shows_what_it_did_before(find_logo, game):
    [shown] = await _decorated(game)
    assert shown["matchup_logos"] is None


@pytest.mark.asyncio
async def test_teams_of_the_same_name_in_two_leagues_are_told_apart(find_logo):
    college, pro = await _decorated(_game("Arizona at Houston"), _game("Arizona at Houston", "NFL Football"))
    assert college["matchup_logos"] == [f"{ESPN}/ncaa/500/12.png", f"{ESPN}/ncaa/500/248.png"]
    assert pro["matchup_logos"] == [f"{ESPN}/nfl/500/ari.png", f"{ESPN}/nfl/500/hou.png"]


@pytest.mark.asyncio
async def test_a_list_does_not_wait_for_espn(find_logo):
    release = asyncio.Event()
    find_logo.side_effect = lambda leagues, team: release.wait()
    game = _game()
    await asyncio.wait_for(poster_lookup.add_sports_logos([game]), 2)
    assert game["matchup_logos"] is None
    find_logo.side_effect = None
    release.set()
    await _settle()


@pytest.mark.asyncio
async def test_a_team_espn_does_not_know_is_not_asked_for_on_every_view(find_logo):
    await _decorated(_game("Purdue at Nowhere State"))
    asked = find_logo.await_count
    await _decorated(_game("Purdue at Nowhere State"))
    assert find_logo.await_count == asked


@pytest.mark.asyncio
async def test_a_miss_does_not_count_as_thesportsdb_not_knowing_the_team(find_logo):
    await _decorated(_game("Purdue at Nowhere State"))
    assert db.get_cached_posters(["team:American Football|nowhere state"]) == {}


@pytest.mark.asyncio
async def test_nothing_is_looked_up_when_artwork_lookups_are_off(find_logo):
    db.save_app_settings({"poster_backfill_enabled": "false"})
    [game] = await _decorated(_game())
    assert game["matchup_logos"] is None
    find_logo.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_badge_from_thesportsdb_counts_but_a_photo_does_not(find_logo):
    images = "https://r2.thesportsdb.com/images/media/team"
    rows = [
        ("team:American Football|north", f"{images}/badge/n.png"),
        ("team:American Football|south", f"{images}/badge/s.png"),
        ("team:American Football|west", f"{images}/fanart/w.jpg"),
    ]
    db.upsert_poster_cache(
        [{"cache_key": k, "category": "sports", "poster_url": u, "looked_up_at": "2026-11-01"} for k, u in rows]
    )
    both, photo = await _decorated(_game("North at South"), _game("North at West"))
    assert both["matchup_logos"] == [f"{images}/badge/n.png", f"{images}/badge/s.png"]
    assert photo["matchup_logos"] is None


@pytest.mark.asyncio
async def test_a_refreshed_guide_looks_the_teams_up(find_logo, monkeypatch):
    monkeypatch.setattr(thesportsdb, "search_sports_poster", AsyncMock(return_value=None))
    await poster_lookup.backfill_missing_images([_game()], write_back=AsyncMock())
    await _settle()
    game = _game()
    await poster_lookup.add_sports_logos([game])
    assert game["matchup_logos"] is not None


@pytest.mark.asyncio
async def test_a_saved_league_logo_is_offered(find_logo):
    league_logos.LOGO_DIR.mkdir(parents=True)
    (league_logos.LOGO_DIR / "college-football.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    college, pro, show = await _decorated(
        _game("Teams TBA"),
        _game("Teams TBA", "NFL Football"),
        _game(None, "Cheers", category="Comedy", category_type="shows"),
    )
    assert college["league_logo_url"] == "/api/artwork/leagues/college-football.png"
    assert pro["league_logo_url"] is None
    assert show["league_logo_url"] is None


@pytest.mark.asyncio
async def test_recordings_of_both_engines_show_both_teams(find_logo, monkeypatch):
    official = {"recording_id": "o1", "start": 2.0, **_game()}
    monkeypatch.setattr(dvr_recordings, "get_hdhomerun_settings_or_empty", AsyncMock(return_value={}))
    monkeypatch.setattr(dvr_recordings.hdhomerun_client, "is_dvr_configured", lambda settings: True)
    monkeypatch.setattr(dvr_recordings.hdhomerun_client, "fetch_dvr_recordings", AsyncMock(return_value=[official]))
    db.create_recording(
        {
            "id": "b1",
            "title": "College Football",
            "episode_title": "Purdue at Iowa",
            "category": "Sports",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1.0,
            "file_path": "/r.ts",
            "status": "completed",
            "image_url": "https://img.example.com/poster.jpg",
        }
    )
    await dvr_recordings.gather_recordings(search=None, limit=None, offset=0)
    await _settle()
    recordings = await dvr_recordings.gather_recordings(search=None, limit=None, offset=0)
    assert [r["recording_id"] for r in recordings] == ["o1", "b1"]
    assert all(len(r["matchup_logos"]) == 2 for r in recordings)
    assert "matchup_logos" not in official


@pytest.mark.asyncio
async def test_a_photo_saved_for_a_team_gives_way_to_its_logo(find_logo):
    db.upsert_poster_cache(
        [
            {
                "cache_key": "team:American Football|purdue",
                "category": "sports",
                "poster_url": "https://r2.thesportsdb.com/images/media/team/fanart/p.jpg",
                "looked_up_at": "2026-11-01",
            }
        ]
    )
    poster = await thesportsdb.search_sports_poster("College Football", "Purdue at Iowa")
    assert poster == f"{ESPN}/ncaa/500/2509.png"
