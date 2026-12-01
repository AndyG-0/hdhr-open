from __future__ import annotations

import httpx
import pytest
import respx

from app.integrations import espn


@pytest.mark.asyncio
async def test_list_league_teams_parses_response():
    espn._teams_cache.clear()
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get("/football/nfl/teams").respond(
            200,
            json={
                "sports": [
                    {
                        "leagues": [
                            {
                                "teams": [
                                    {
                                        "team": {
                                            "id": "6",
                                            "displayName": "Dallas Cowboys",
                                            "abbreviation": "DAL",
                                            "logos": [{"href": "https://example.com/dal.png"}],
                                        }
                                    }
                                ]
                            }
                        ]
                    }
                ]
            },
        )

        teams = await espn.list_league_teams("nfl")
        assert teams == [
            {
                "id": "6",
                "display_name": "Dallas Cowboys",
                "abbreviation": "DAL",
                "logo_url": "https://example.com/dal.png",
            }
        ]

        # Cached on subsequent call - no second HTTP call needed
        teams_cached = await espn.list_league_teams("nfl")
        assert teams_cached == teams


@pytest.mark.asyncio
async def test_list_league_teams_unknown_league():
    assert await espn.list_league_teams("not-a-real-league") is None


@pytest.mark.asyncio
async def test_list_league_teams_degrades_gracefully_on_network_error():
    espn._teams_cache.clear()
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get(url__startswith=espn.API_BASE_URL).mock(side_effect=httpx.ConnectError("Connection refused"))

        teams = await espn.list_league_teams("nfl")
        assert teams is None


@pytest.mark.asyncio
async def test_list_league_teams_degrades_on_unexpected_shape():
    espn._teams_cache.clear()
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get("/football/nfl/teams").respond(200, json={"unexpected": "shape"})

        teams = await espn.list_league_teams("nfl")
        assert teams is None


@pytest.mark.asyncio
async def test_get_team_schedule_parses_broadcast_and_start_time():
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get("/football/nfl/teams/6/schedule").respond(
            200,
            json={
                "events": [
                    {
                        "id": "401547417",
                        "date": "2026-11-27T18:00Z",
                        "name": "Dallas Cowboys at Washington Commanders",
                        "shortName": "DAL @ WSH",
                        "seasonType": {"type": 2},
                        "competitions": [
                            {
                                "date": "2026-11-27T18:00Z",
                                "broadcasts": [{"media": {"shortName": "CBS"}}],
                                "competitors": [
                                    {"team": {"displayName": "Washington Commanders", "location": "Washington"}},
                                    {"team": {"displayName": "Dallas Cowboys", "nickname": "Cowboys"}},
                                ],
                            }
                        ],
                    }
                ]
            },
        )

        schedule = await espn.get_team_schedule("nfl", "6")
        assert schedule == [
            {
                "event_id": "401547417",
                "start_time": pytest.approx(1795802400.0),
                "broadcast_network": "CBS",
                "season_type": 2,
                "matchup_title": "Dallas Cowboys at Washington Commanders",
                "team_names": [["washington", "washington commanders"], ["cowboys", "dallas cowboys"]],
            }
        ]


@pytest.mark.asyncio
async def test_get_team_schedule_missing_broadcast_is_none():
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get("/football/nfl/teams/6/schedule").respond(
            200,
            json={
                "events": [
                    {
                        "id": "401547418",
                        "date": "2026-11-28T18:00Z",
                        "name": "Game",
                        "seasonType": {"type": 2},
                        "competitions": [{"date": "2026-11-28T18:00Z", "broadcasts": []}],
                    }
                ]
            },
        )

        schedule = await espn.get_team_schedule("nfl", "6")
        assert schedule[0]["broadcast_network"] is None


@pytest.mark.asyncio
async def test_get_team_schedule_degrades_gracefully_on_network_error():
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get(url__startswith=espn.API_BASE_URL).mock(side_effect=httpx.ConnectError("Connection refused"))

        schedule = await espn.get_team_schedule("nfl", "6")
        assert schedule is None


@pytest.mark.asyncio
async def test_get_rankings_parses_team_ids_in_order():
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get("/football/college-football/rankings").respond(
            200,
            json={
                "rankings": [
                    {
                        "name": "AP Top 25",
                        "date": "2026-11-30T08:00Z",
                        "ranks": [
                            {"team": {"id": "333"}},
                            {"team": {"id": "61"}},
                        ],
                    }
                ]
            },
        )

        ranked = await espn.get_rankings("college-football", "ap")
        assert ranked == espn.Rankings(["333", "61"], 1796025600.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("date", [None, "soon"])
async def test_get_rankings_without_a_usable_date(date):
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get("/football/college-football/rankings").respond(
            200, json={"rankings": [{"name": "AP Top 25", "date": date, "ranks": [{"team": {"id": "333"}}]}]}
        )
        assert await espn.get_rankings("college-football") == espn.Rankings(["333"], None)


@pytest.mark.asyncio
async def test_get_rankings_degrades_gracefully_on_network_error():
    with respx.mock(base_url=espn.API_BASE_URL) as respx_mock:
        respx_mock.get(url__startswith=espn.API_BASE_URL).mock(side_effect=httpx.ConnectError("Connection refused"))

        ranked = await espn.get_rankings("college-football")
        assert ranked is None


# 2026-11-28 17:00 UTC
KICKOFF = 1795885200.0


def _event(home, away, state="post", name="STATUS_FINAL", date="2026-11-28T17:00Z"):
    def side(team, where):
        location, nickname = team
        return {
            "homeAway": where,
            "team": {"location": location, "name": nickname, "displayName": f"{location} {nickname}"},
        }

    return {
        "date": date,
        "competitions": [
            {
                "competitors": [side(home, "home"), side(away, "away")],
                "status": {"type": {"name": name, "state": state, "completed": state == "post"}},
            }
        ],
    }


OSU, MICH = ("Ohio State", "Buckeyes"), ("Michigan", "Wolverines")


async def _status(events, *, teams=("Michigan", "Ohio State"), start=KICKOFF - 600, end=KICKOFF + 4 * 3600, **kwargs):
    espn._scoreboard_cache.clear()
    with respx.mock(base_url=espn.API_BASE_URL) as mock:
        route = mock.get("/football/college-football/scoreboard").respond(200, json={"events": events})
        status = await espn.get_game_status(["college-football"], *teams, start, end)
    return status, route


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "name", "expected"),
    [
        ("post", "STATUS_FINAL", "finished"),
        ("in", "STATUS_IN_PROGRESS", "live"),
        ("in", "STATUS_HALFTIME", "live"),
        ("pre", "STATUS_RAIN_DELAY", "live"),
        ("pre", "STATUS_SCHEDULED", "live"),
        ("post", "STATUS_POSTPONED", "cancelled"),
        ("post", "STATUS_CANCELED", "cancelled"),
    ],
)
async def test_game_status(state, name, expected):
    status, route = await _status([_event(OSU, MICH, state, name)])
    assert status == expected
    params = route.calls[0].request.url.params
    assert params["dates"] == "20261128"
    # Otherwise only ranked teams are listed, and only the first 50 games.
    assert params["groups"] == "80"
    assert params["limit"] == "300"


@pytest.mark.asyncio
async def test_game_status_uses_the_eastern_date():
    """A 9 PM Eastern game is the next day in UTC."""
    start = KICKOFF + 9 * 3600  # 2026-11-29 02:00 UTC
    status, route = await _status([_event(OSU, MICH, date="2026-11-29T02:00Z")], start=start, end=start + 4 * 3600)
    assert status == "finished"
    assert route.calls[0].request.url.params["dates"] == "20261128"


@pytest.mark.asyncio
async def test_game_status_needs_both_teams_exactly():
    assert (await _status([_event(OSU, ("Michigan State", "Spartans"))]))[0] is None
    assert (await _status([_event(OSU, MICH)], teams=("Michigan Wolverines", "Ohio State Buckeyes")))[0] == "finished"


@pytest.mark.asyncio
async def test_game_status_is_unknown_when_ambiguous():
    """E.g. a doubleheader: both games could be the one on air."""
    events = [_event(OSU, MICH), _event(OSU, MICH, "in", "STATUS_IN_PROGRESS", "2026-11-28T18:00Z")]
    assert (await _status(events))[0] is None


@pytest.mark.asyncio
async def test_game_status_ignores_a_game_outside_the_recording():
    """A morning replay of last night's game."""
    assert (await _status([_event(OSU, MICH, date="2026-11-28T06:00Z")]))[0] is None


@pytest.mark.asyncio
async def test_game_status_degrades_gracefully():
    espn._scoreboard_cache.clear()
    with respx.mock(base_url=espn.API_BASE_URL) as mock:
        mock.get("/football/college-football/scoreboard").mock(side_effect=httpx.ConnectError("no"))
        assert await espn.get_game_status(["college-football"], "A", "B", KICKOFF, KICKOFF + 1) is None
    assert (await _status([{"nonsense": True}, None, {"competitions": [{}]}]))[0] is None


def _teams_payload(*teams):
    return {"sports": [{"leagues": [{"teams": [{"team": team} for team in teams]}]}]}


def _team(id, location, name, logo=True):
    return {
        "id": id,
        "displayName": f"{location} {name}",
        "shortDisplayName": location,
        "location": location,
        "name": name,
        "logos": [{"href": f"https://example.com/{id}.png"}] if logo else [],
    }


async def _logo(team, *, football=(), basketball=()):
    with respx.mock(base_url=espn.API_BASE_URL) as mock:
        mock.get("/football/college-football/teams").respond(json=_teams_payload(*football))
        mock.get("/basketball/mens-college-basketball/teams").respond(json=_teams_payload(*basketball))
        return await espn.find_team_logo(("college-football", "mens-college-basketball"), team)


MISSOURI = _team("142", "Missouri", "Tigers")
LSU = _team("99", "LSU", "Tigers")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "logo"),
    [
        ("Missouri", "https://example.com/142.png"),
        ("Missouri Tigers", "https://example.com/142.png"),
        ("missouri state", None),
        # Two teams' nickname.
        ("Tigers", None),
        ("", None),
    ],
)
async def test_team_logo(name, logo):
    espn.reset()
    if name:
        assert await _logo(name, football=[MISSOURI, LSU], basketball=[MISSOURI]) == logo
    else:
        assert await espn.find_team_logo(("nfl",), name) is None


@pytest.mark.asyncio
async def test_team_logo_ignores_apostrophes():
    hawaii = _team("62", "Hawai'i", "Rainbow Warriors")
    assert await _logo("Hawaii", football=[hawaii]) == "https://example.com/62.png"


@pytest.mark.asyncio
async def test_team_logo_prefers_a_place_over_a_nickname():
    other = _team("7", "Elsewhere", "Missouri")
    assert await _logo("Missouri", football=[other, MISSOURI]) == "https://example.com/142.png"


@pytest.mark.asyncio
async def test_team_logo_is_unknown_for_two_teams_of_one_place():
    teams = [_team("19", "New York", "Giants"), _team("20", "New York", "Jets")]
    assert await _logo("New York", football=teams) is None


@pytest.mark.asyncio
async def test_team_logo_without_one():
    assert await _logo("LSU", football=[_team("99", "LSU", "Tigers", logo=False)]) is None


@pytest.mark.asyncio
async def test_team_lists_are_not_asked_for_again_right_after_failing():
    with respx.mock(base_url=espn.API_BASE_URL) as mock:
        route = mock.get("/football/nfl/teams").respond(503)
        for _ in range(3):
            assert await espn.find_team_logo(("nfl",), "Dallas") is None
        assert route.call_count == 1
        # A person looking at the list may try again.
        assert await espn.list_league_teams("nfl") is None
        assert route.call_count == 2


@pytest.mark.asyncio
async def test_all_teams_of_a_large_league_are_asked_for():
    with respx.mock(base_url=espn.API_BASE_URL) as mock:
        route = mock.get("/football/college-football/teams").respond(json=_teams_payload(LSU))
        await espn.list_league_teams("college-football")
    # 763 of them in 2026.
    assert int(route.calls[0].request.url.params["limit"]) >= 1000
