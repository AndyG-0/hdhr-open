from __future__ import annotations

import asyncio
import itertools
import time
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.integrations import espn, health, thesportsdb, thesportsdb_limits
from app.storage import db


@pytest.fixture(autouse=True)
def _default_key(monkeypatch, tmp_db):
    monkeypatch.setattr(thesportsdb, "_get_api_key", AsyncMock(return_value=thesportsdb.DEFAULT_API_KEY))
    thesportsdb_limits.reset()
    monkeypatch.setattr(thesportsdb_limits, "ARTWORK_INTERVAL_SECONDS", 0)
    # A lock belongs to the event loop it was first waited on in.
    monkeypatch.setattr(thesportsdb, "_artwork_lock", asyncio.Lock())
    health.reset()
    monkeypatch.setattr(espn, "find_team_logo", AsyncMock(return_value=None))
    yield
    thesportsdb_limits.reset()


def test_extract_matchup_teams():
    assert thesportsdb.extract_matchup_teams("Dallas Cowboys at Arizona Cardinals") == [
        "Dallas Cowboys",
        "Arizona Cardinals",
    ]
    assert thesportsdb.extract_matchup_teams("Arsenal vs Chelsea") == ["Arsenal", "Chelsea"]
    assert thesportsdb.extract_matchup_teams("#1 Texas vs. #5 Georgia") == ["Texas", "Georgia"]
    assert thesportsdb.extract_matchup_teams("No. 12 Utah @ Arizona") == ["Utah", "Arizona"]
    assert thesportsdb.extract_matchup_teams("SEC Championship: Texas vs. Georgia") == ["Texas", "Georgia"]
    assert thesportsdb.extract_matchup_teams("Champions Classic: #3 Michigan vs. UConn") == ["Michigan", "UConn"]
    assert thesportsdb.extract_matchup_teams("Super Bowl LVIII") == ["Super Bowl LVIII"]
    assert thesportsdb.extract_matchup_teams("") == []


@pytest.mark.asyncio
async def test_search_sports_poster_finds_team_fanart():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchteams.php?t=Dallas%20Cowboys").respond(
            200,
            json={
                "teams": [
                    {
                        "strTeam": "Dallas Cowboys",
                        "strBadge": "https://example.com/cowboys_badge.png",
                        "strFanart1": "https://example.com/cowboys_fanart.jpg",
                        "strBanner": "https://example.com/cowboys_banner.jpg",
                    }
                ]
            },
        )

        poster = await thesportsdb.search_sports_poster("NFL Football", "Dallas Cowboys at Arizona Cardinals")
        assert poster == "https://example.com/cowboys_fanart.jpg"

        # Cached on subsequent call
        poster_cached = await thesportsdb.search_sports_poster("NFL Football", "Dallas Cowboys at Arizona Cardinals")
        assert poster_cached == poster


@pytest.mark.asyncio
async def test_search_sports_poster_falls_back_to_league_badge():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchteams.php?t=Unknown%20Team").respond(200, json={"teams": None})

        poster = await thesportsdb.search_sports_poster("NBA Basketball", "Unknown Team")
        assert poster == thesportsdb.LEAGUE_LOGOS["nba"]


@pytest.mark.asyncio
async def test_search_sports_poster_degrades_gracefully_on_network_error():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get(url__startswith=thesportsdb.API_BASE_URL).mock(
            side_effect=httpx.ConnectError("Connection refused")
        )

        # For a title without a predefined league match
        with pytest.raises(thesportsdb.SportsDBError):
            await thesportsdb.search_sports_poster("Local Sports Event", "School A vs School B")


@pytest.mark.asyncio
async def test_get_event_status_finished():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Dallas_Cowboys_vs_Arizona_Cardinals"}).respond(
            200,
            json={"event": [{"strStatus": "Match Finished", "dateEvent": "2024-01-01"}]},
        )

        status = await thesportsdb.get_event_status("Dallas Cowboys", "Arizona Cardinals", date(2024, 1, 1))
        assert status == "finished"


@pytest.mark.asyncio
async def test_get_event_status_falls_back_to_reversed_team_order():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Lakers_vs_Warriors"}).respond(200, json={"event": None})
        respx_mock.get("/searchevents.php", params={"e": "Warriors_vs_Lakers"}).respond(
            200,
            json={"event": [{"strStatus": "Q3", "dateEvent": "2024-02-02"}]},
        )

        status = await thesportsdb.get_event_status("Lakers", "Warriors", date(2024, 2, 2))
        assert status == "live"


@pytest.mark.asyncio
async def test_get_event_status_scheduled():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Arsenal_vs_Chelsea"}).respond(
            200,
            json={"event": [{"strStatus": "NS", "dateEvent": "2024-03-03"}]},
        )

        status = await thesportsdb.get_event_status("Arsenal", "Chelsea", date(2024, 3, 3))
        assert status == "scheduled"


@pytest.mark.asyncio
async def test_get_event_status_rejects_stale_match_from_prior_season():
    """A recurring rivalry (e.g. an annual college football game) can have
    last year's already-finished meeting as the only result returned by one
    name ordering. Without a close date match, that must not be treated as
    today's live game - a wrong score is worse than no score."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Boise_State_vs_Fresno_State"}).respond(
            200,
            json={"event": [{"strStatus": "Match Finished", "dateEvent": "2025-10-11"}]},
        )
        respx_mock.get("/searchevents.php", params={"e": "Fresno_State_vs_Boise_State"}).respond(
            200, json={"event": None}
        )

        status = await thesportsdb.get_event_status("Boise State", "Fresno State", date(2026, 10, 10))
        assert status is None


@pytest.mark.asyncio
async def test_get_event_status_pools_candidates_across_both_orderings():
    """This year's game may be filed under the opposite home/away ordering
    from last year's, so a close-date match in the *second* ordering must
    still be found even though the first ordering already returned results."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Boise_State_vs_Fresno_State"}).respond(
            200,
            json={"event": [{"strStatus": "Match Finished", "dateEvent": "2025-10-11"}]},
        )
        respx_mock.get("/searchevents.php", params={"e": "Fresno_State_vs_Boise_State"}).respond(
            200,
            json={"event": [{"strStatus": "Q1", "dateEvent": "2026-10-10"}]},
        )

        status = await thesportsdb.get_event_status("Boise State", "Fresno State", date(2026, 10, 10))
        assert status == "live"


@pytest.mark.asyncio
async def test_get_event_status_none_when_no_event_found():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Nobody_vs_Nowhere"}).respond(200, json={"event": None})
        respx_mock.get("/searchevents.php", params={"e": "Nowhere_vs_Nobody"}).respond(200, json={"event": None})

        status = await thesportsdb.get_event_status("Nobody", "Nowhere")
        assert status is None


@pytest.mark.asyncio
async def test_get_event_status_degrades_gracefully_on_network_error():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get(url__startswith=thesportsdb.API_BASE_URL).mock(
            side_effect=httpx.ConnectError("Connection refused")
        )

        status = await thesportsdb.get_event_status("Team A", "Team B")
        assert status is None


@pytest.mark.asyncio
async def test_get_event_details_returns_final_score_and_venue():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Dallas_Cowboys_vs_Arizona_Cardinals"}).respond(
            200,
            json={
                "event": [
                    {
                        "strStatus": "Match Finished",
                        "dateEvent": "2024-01-01",
                        "strHomeTeam": "Dallas Cowboys",
                        "strAwayTeam": "Arizona Cardinals",
                        "intHomeScore": "17",
                        "intAwayScore": "10",
                        "strVenue": "AT&T Stadium",
                        "strLeague": "NFL",
                        "strTime": "20:00:00",
                    }
                ]
            },
        )

        details = await thesportsdb.get_event_details("Dallas Cowboys", "Arizona Cardinals", date(2024, 1, 1))

        assert details == {
            "status": "finished",
            "home_team": "Dallas Cowboys",
            "away_team": "Arizona Cardinals",
            "home_score": 17,
            "away_score": 10,
            "venue": "AT&T Stadium",
            "league": "NFL",
            "date_event": "2024-01-01",
            "time": "20:00:00",
        }


@pytest.mark.asyncio
async def test_get_event_details_omits_score_while_live():
    """The free TheSportsDB tier's in-progress score isn't reliably
    real-time, so a 'live' event's score is suppressed rather than shown
    as if it were current."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Dallas_Cowboys_vs_Arizona_Cardinals"}).respond(
            200,
            json={
                "event": [
                    {
                        "strStatus": "Q3",
                        "dateEvent": "2024-01-01",
                        "strHomeTeam": "Dallas Cowboys",
                        "strAwayTeam": "Arizona Cardinals",
                        "intHomeScore": "17",
                        "intAwayScore": "10",
                        "strVenue": "AT&T Stadium",
                        "strLeague": "NFL",
                        "strTime": "20:00:00",
                    }
                ]
            },
        )

        details = await thesportsdb.get_event_details("Dallas Cowboys", "Arizona Cardinals", date(2024, 1, 1))

        assert details is not None
        assert details["status"] == "live"
        assert details["home_score"] is None
        assert details["away_score"] is None
        assert details["home_team"] == "Dallas Cowboys"
        assert details["venue"] == "AT&T Stadium"


@pytest.mark.asyncio
async def test_get_event_details_handles_missing_scores():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Arsenal_vs_Chelsea"}).respond(
            200,
            json={
                "event": [
                    {"strStatus": "NS", "dateEvent": "2024-03-03", "intHomeScore": None, "intAwayScore": None}
                ]
            },
        )

        details = await thesportsdb.get_event_details("Arsenal", "Chelsea", date(2024, 3, 3))

        assert details["status"] == "scheduled"
        assert details["home_score"] is None
        assert details["away_score"] is None


@pytest.mark.asyncio
async def test_get_event_details_none_when_no_event_found():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as respx_mock:
        respx_mock.get("/searchevents.php", params={"e": "Nobody_vs_Nowhere"}).respond(200, json={"event": None})
        respx_mock.get("/searchevents.php", params={"e": "Nowhere_vs_Nobody"}).respond(200, json={"event": None})

        details = await thesportsdb.get_event_details("Nobody", "Nowhere")
        assert details is None


def _requests(mock):
    return [dict(call.request.url.params) for call in mock.calls]


@pytest.mark.asyncio
async def test_uses_the_current_free_key():
    """The key every install shared, "3", has been turned off (403)."""
    assert thesportsdb.API_BASE_URL.endswith("/json/123")


@pytest.mark.asyncio
async def test_event_search_sends_the_date():
    """Without it the free tier returns one event of any sport and season."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchevents.php", params={"d": "2026-11-14"}).respond(
            json={"event": [{"strStatus": "FT", "dateEvent": "2026-11-14", "strSport": "American Football"}]}
        )
        status = await thesportsdb.get_event_status(
            "Missouri", "Georgia", date(2026, 11, 14), sport="American Football"
        )
        assert status == "finished"
        # Neighbouring days are only tried when the date itself has no match.
        assert {r["d"] for r in _requests(mock)} == {"2026-11-14"}


@pytest.mark.asyncio
async def test_event_search_tries_the_neighbouring_days():
    """An evening game in the US is on the next day in UTC."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchevents.php", params={"d": "2026-11-28"}).respond(
            json={"event": [{"strStatus": "FT", "dateEvent": "2026-11-28"}]}
        )
        mock.get("/searchevents.php").respond(json={"event": None})
        assert await thesportsdb.get_event_status("A", "B", date(2026, 11, 29)) == "finished"


@pytest.mark.asyncio
async def test_event_of_another_sport_is_not_used():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchevents.php").respond(
            json={"event": [{"strStatus": "FT", "dateEvent": "2026-11-14", "strSport": "Basketball"}]}
        )
        status = await thesportsdb.get_event_status("A", "B", date(2026, 11, 14), sport="American Football")
        assert status is None


@pytest.mark.asyncio
async def test_yesterdays_game_of_a_series_is_not_todays():
    """Baseball teams play each other several days in a row."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchevents.php", params={"d": "2026-06-01"}).respond(
            json={"event": [{"strStatus": "FT", "dateEvent": "2026-06-01", "strTimestamp": "2026-06-01T17:00:00"}]}
        )
        mock.get("/searchevents.php").respond(json={"event": None})
        start_ts = datetime(2026, 6, 2, 17, 0, tzinfo=UTC).timestamp()
        assert await thesportsdb.get_event_status("A", "B", date(2026, 6, 2), start_ts=start_ts) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["CANC", "Cancelled", "PST", "Postponed", "ABD", "Abandoned", "SUSP"])
async def test_a_game_that_is_not_being_played_is_not_live(status):
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchevents.php").respond(json={"event": [{"strStatus": status, "dateEvent": "2026-11-14"}]})
        assert await thesportsdb.get_event_status("A", "B", date(2026, 11, 14)) == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [401, 403, 429])
async def test_a_refusal_is_reported_and_backed_off(code):
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        route = mock.get("/searchevents.php").respond(code)
        assert await thesportsdb.get_event_status("A", "B", date(2026, 11, 14)) is None
        assert await thesportsdb.get_event_status("A", "B", date(2026, 11, 14)) is None
        assert route.call_count == 1
    failing = health.snapshot()["thesportsdb"]
    assert failing["failing"] is True
    assert str(code) in failing["error"]


@pytest.mark.asyncio
async def test_failed_artwork_lookup_is_retried_later():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchteams.php").respond(403)
        with pytest.raises(thesportsdb.SportsDBError):
            await thesportsdb.search_sports_poster("Local Game", "A at B")
    await asyncio.to_thread(db.save_app_settings, {"thesportsdb_pauses": None})
    thesportsdb_limits.reset()
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchteams.php").respond(json={"teams": [{"strFanart1": "https://example.com/a.jpg"}]})
        assert await thesportsdb.search_sports_poster("Local Game", "A at B") == "https://example.com/a.jpg"


@pytest.mark.asyncio
async def test_artwork_is_not_taken_from_another_sport():
    """"Ohio State" first returns an ice hockey team."""
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchteams.php").respond(
            json={
                "teams": [
                    {"strSport": "Ice Hockey", "strFanart1": "https://example.com/hockey.jpg"},
                    {"strSport": "American Football", "strFanart1": "https://example.com/football.jpg"},
                ]
            }
        )
        poster = await thesportsdb.search_sports_poster("College Football", "Michigan at Ohio State")
    assert poster == "https://example.com/football.jpg"


@pytest.mark.asyncio
async def test_a_team_is_looked_up_once_for_all_its_games():
    def answer(request):
        art = {"Dallas Cowboys": "https://example.com/cowboys.jpg"}.get(request.url.params["t"])
        return httpx.Response(200, json={"teams": [{"strFanart1": art}] if art else None})

    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        route = mock.get("/searchteams.php").mock(side_effect=answer)
        for opponent in ("Arizona Cardinals", "New York Giants", "Dallas Cowboys"):
            poster = await thesportsdb.search_sports_poster("NFL Football", f"Dallas Cowboys at {opponent}")
            assert poster == "https://example.com/cowboys.jpg"
        # A team without artwork is remembered too.
        for _ in range(2):
            poster = await thesportsdb.search_sports_poster("NFL Football", "Nobody at Dallas Cowboys")
            assert poster == "https://example.com/cowboys.jpg"
    assert [call.request.url.params["t"] for call in route.calls] == ["Dallas Cowboys", "Nobody"]


@pytest.mark.asyncio
async def test_a_team_is_remembered_per_sport():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        route = mock.get("/searchteams.php").respond(json={"teams": [{"strFanart1": "https://example.com/a.jpg"}]})
        await thesportsdb.search_sports_poster("College Football", "Duke at Yale")
        await thesportsdb.search_sports_poster("College Basketball", "Duke at Yale")
    assert route.call_count == 2


@pytest.mark.asyncio
async def test_games_looked_up_together_ask_for_a_shared_team_once():
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        route = mock.get("/searchteams.php").respond(json={"teams": [{"strFanart1": "https://example.com/a.jpg"}]})
        await asyncio.gather(
            *(thesportsdb.search_sports_poster("NFL Football", f"Duke at Team {n}") for n in range(5))
        )
    assert route.call_count == 1


@pytest.mark.asyncio
async def test_artwork_requests_are_spaced_out(monkeypatch):
    monkeypatch.setattr(thesportsdb_limits, "ARTWORK_INTERVAL_SECONDS", 0.2)
    times = []

    def answer(request):
        times.append(time.monotonic())
        return httpx.Response(200, json={"teams": None})

    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchteams.php").mock(side_effect=answer)
        await asyncio.gather(
            *(thesportsdb.search_sports_poster("NFL Football", f"Team {n}") for n in range(3))
        )
    assert len(times) == 3
    assert all(later - earlier >= 0.19 for earlier, later in itertools.pairwise(times))


@pytest.mark.asyncio
async def test_a_caller_that_cannot_wait_is_told_instead_of_held_up(monkeypatch):
    monkeypatch.setattr(thesportsdb_limits, "ARTWORK_INTERVAL_SECONDS", 60)
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        route = mock.get("/searchteams.php").respond(json={"teams": None})
        await thesportsdb.search_sports_poster("NFL Football", "Team 1")
        with pytest.raises(thesportsdb.SportsDBError):
            await thesportsdb.search_sports_poster("NFL Football", "Team 2", wait=False)
        # Nothing to wait for.
        await thesportsdb.search_sports_poster("NFL Football", "Team 1", wait=False)
    assert route.call_count == 1
    assert health.is_failing("thesportsdb") is False


@pytest.mark.asyncio
async def test_espn_logos_come_first(monkeypatch):
    logos = {"Missouri": "https://example.com/missouri.png"}
    find = AsyncMock(side_effect=lambda leagues, team: logos.get(team))
    monkeypatch.setattr(espn, "find_team_logo", find)
    with respx.mock(base_url=thesportsdb.API_BASE_URL):
        poster = await thesportsdb.search_sports_poster("College Football", "Missouri at Georgia", wait=False)
    assert poster == "https://example.com/missouri.png"
    assert find.call_args.args == (("college-football",), "Missouri")


@pytest.mark.asyncio
async def test_a_logo_replaces_a_team_known_to_have_no_artwork(monkeypatch):
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchteams.php").respond(json={"teams": None})
        assert await thesportsdb.search_sports_poster("College Hockey", "Yale at Brown") is None
    monkeypatch.setattr(espn, "find_team_logo", AsyncMock(return_value="https://example.com/yale.png"))
    assert await thesportsdb.search_sports_poster("College Hockey", "Yale at Brown") == "https://example.com/yale.png"


@pytest.mark.asyncio
async def test_saved_artwork_is_kept_over_a_logo(monkeypatch):
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchteams.php").respond(json={"teams": [{"strFanart1": "https://example.com/a.jpg"}]})
        await thesportsdb.search_sports_poster("NFL Football", "Dallas Cowboys at Chicago Bears")
    monkeypatch.setattr(espn, "find_team_logo", AsyncMock(return_value="https://example.com/logo.png"))
    poster = await thesportsdb.search_sports_poster("NFL Football", "Dallas Cowboys at New York Giants")
    assert poster == "https://example.com/a.jpg"
