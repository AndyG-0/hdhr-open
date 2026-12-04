from __future__ import annotations

import time
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.dvr.builtin import sports_autorecord
from app.dvr.builtin.rule_expander import expand_rules_sync, remove_rule
from app.integrations import espn
from app.storage import db


def _make_game(
    *,
    event_id: str = "evt_1",
    start_time: float | None = None,
    broadcast_network: str | None = "CBS",
    season_type: int | None = 2,
    matchup_title: str = "Dallas Cowboys at Arizona Cardinals",
) -> dict:
    return {
        "event_id": event_id,
        "start_time": start_time if start_time is not None else time.time() + 7 * 86400,
        "broadcast_network": broadcast_network,
        "season_type": season_type,
        "matchup_title": matchup_title,
    }


@pytest.fixture
def favorite(tmp_db):
    fav = {
        "id": "fav_1",
        "kind": "team",
        "league": "nfl",
        "espn_team_id": "6",
        "team_display_name": "Dallas Cowboys",
        "enabled": True,
    }
    db.create_sports_favorite(fav)
    return fav


@pytest.fixture
def mapped_channel(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "7.1", "KCBS", True)
    db.save_network_channel_map_entry("CBS", channel_id)
    return channel_id


def _enable_autorecord(**overrides):
    settings = {"sports_autorecord_enabled": "true"}
    settings.update(overrides)
    db.save_app_settings(settings)


def test_register_runs_sync_immediately_on_startup():
    scheduler = MagicMock()

    sports_autorecord.register(scheduler)

    assert scheduler.add_job.called
    _, kwargs = scheduler.add_job.call_args
    assert "next_run_time" in kwargs  # don't wait a full SYNC_INTERVAL_SECONDS after a fresh restart


@pytest.mark.asyncio
async def test_noop_when_disabled(favorite, monkeypatch):
    db.save_app_settings({"sports_autorecord_enabled": "false"})
    mock_schedule = AsyncMock(return_value=[_make_game()])
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", mock_schedule)

    await sports_autorecord.sync_sports_autorecord()

    assert not mock_schedule.called
    assert db.list_tracked_events() == []


@pytest.mark.asyncio
async def test_disabled_favorite_skipped(favorite, monkeypatch):
    db.update_sports_favorite(favorite["id"], enabled=0)
    _enable_autorecord()
    mock_schedule = AsyncMock(return_value=[_make_game()])
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", mock_schedule)

    await sports_autorecord.sync_sports_autorecord()

    assert not mock_schedule.called


@pytest.mark.asyncio
async def test_unmapped_network_creates_tracking_only_row(favorite, monkeypatch):
    _enable_autorecord()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[_make_game()]))

    await sports_autorecord.sync_sports_autorecord()

    tracked = db.list_tracked_events()
    assert len(tracked) == 1
    assert tracked[0]["recording_rule_id"] is None
    assert tracked[0]["network_name"] == "CBS"
    assert db.list_recording_rules() == []


@pytest.mark.asyncio
async def test_mapped_network_creates_rule_and_tracked_row(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    game = _make_game()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    rules = db.list_recording_rules(provider="builtin")
    assert len(rules) == 1
    rule = rules[0]
    assert rule["type"] == "single"
    assert rule["channel_id"] == "7.1"  # the channel NUMBER, not the mapped UUID
    # Built-in is the default (first-priority) engine, so this isn't a
    # fallback - the UI shouldn't badge it as one.
    assert rule["fallback_reason"] is None

    tracked = db.list_tracked_events()
    assert len(tracked) == 1
    assert tracked[0]["recording_rule_id"] == rule["id"]
    # No guide listing exists yet, so the title falls back and isn't "resolved".
    assert tracked[0]["title_resolved"] == 0
    assert tracked[0]["matchup_title"] == game["matchup_title"]


@pytest.mark.asyncio
async def test_hdhomerun_preferred_still_lands_on_builtin_but_flagged(favorite, mapped_channel, monkeypatch):
    # Sports auto-record always creates on Built-in regardless of priority -
    # when the user actually prefers hdhomerun, that's a genuine deviation
    # and should still be badged as a fallback.
    _enable_autorecord(dvr_server_priority="hdhomerun,builtin")
    game = _make_game()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    rules = db.list_recording_rules(provider="builtin")
    assert len(rules) == 1
    assert rules[0]["fallback_reason"] == "sports_autorecord"


@pytest.mark.asyncio
async def test_rescheduled_game_moves_rule(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    game = _make_game()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))
    await sports_autorecord.sync_sports_autorecord()
    original_rule_id = db.list_tracked_events()[0]["recording_rule_id"]

    rescheduled = dict(game, start_time=game["start_time"] + 3600)
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[rescheduled]))
    await sports_autorecord.sync_sports_autorecord()

    rules = db.list_recording_rules()
    assert [(r["id"], r["series_match_key"]) for r in rules] == [
        (original_rule_id, str(int(rescheduled["start_time"])))
    ]
    tracked = db.list_tracked_events()
    assert len(tracked) == 1
    assert tracked[0]["recording_rule_id"] == original_rule_id
    assert tracked[0]["start_ts"] == rescheduled["start_time"]


@pytest.mark.asyncio
async def test_ota_network_auto_resolves_to_single_affiliate_match(favorite, monkeypatch):
    _enable_autorecord()
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "7.1", "KCBS", True, affiliate="CBS")
    game = _make_game()  # broadcast_network="CBS", no manual mapping exists
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    rules = db.list_recording_rules(provider="builtin")
    assert len(rules) == 1
    assert rules[0]["channel_id"] == "7.1"

    network_map = {row["network_name"]: row for row in db.list_network_channel_map()}
    assert network_map["CBS"]["channel_id"] == channel_id
    assert network_map["CBS"]["source"] == "auto"


@pytest.mark.asyncio
async def test_ota_network_with_no_local_affiliate_stays_unresolved(favorite, monkeypatch):
    _enable_autorecord()
    game = _make_game()  # broadcast_network="CBS", no channel has a CBS affiliate
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    assert db.list_recording_rules() == []
    tracked = db.list_tracked_events()
    assert len(tracked) == 1
    assert tracked[0]["network_name"] == "CBS"
    assert tracked[0]["matchup_title"] == game["matchup_title"]
    assert db.list_network_channel_map() == []


@pytest.mark.asyncio
async def test_ota_network_with_ambiguous_affiliate_match_stays_unresolved(favorite, monkeypatch):
    _enable_autorecord()
    db.upsert_channel(uuid.uuid4().hex, "7.1", "KCBS", True, affiliate="CBS")
    db.upsert_channel(uuid.uuid4().hex, "7.2", "KCBS-2", True, affiliate="CBS")
    game = _make_game()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    assert db.list_recording_rules() == []
    assert db.list_network_channel_map() == []
    tracked = db.list_tracked_events()
    assert len(tracked) == 1
    assert tracked[0]["network_name"] == "CBS"


@pytest.mark.asyncio
async def test_manual_mapping_takes_precedence_over_ota_auto_resolution(favorite, monkeypatch):
    _enable_autorecord()
    auto_channel_id = uuid.uuid4().hex
    db.upsert_channel(auto_channel_id, "7.1", "KCBS", True, affiliate="CBS")
    manual_channel_id = uuid.uuid4().hex
    db.upsert_channel(manual_channel_id, "9.1", "KCBS Alt", True)
    db.save_network_channel_map_entry("CBS", manual_channel_id)
    game = _make_game()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    rules = db.list_recording_rules(provider="builtin")
    assert len(rules) == 1
    assert rules[0]["channel_id"] == "9.1"
    assert db.list_network_channel_map()[0]["source"] == "manual"


@pytest.mark.asyncio
async def test_cable_network_never_auto_resolves(favorite, monkeypatch):
    _enable_autorecord()
    db.upsert_channel(uuid.uuid4().hex, "7.1", "KCBS", True, affiliate="CBS")
    game = _make_game(broadcast_network="ESPN")
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))

    await sports_autorecord.sync_sports_autorecord()

    assert db.list_recording_rules() == []
    assert db.list_network_channel_map() == []
    tracked = db.list_tracked_events()
    assert tracked[0]["network_name"] == "ESPN"


@pytest.mark.asyncio
async def test_deleting_favorite_leaves_sync_to_clean_up_orphaned_tracking(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    game = _make_game()
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[game]))
    await sports_autorecord.sync_sports_autorecord()
    rule_id = db.list_tracked_events()[0]["recording_rule_id"]

    db.delete_recording_rule(rule_id)
    db.delete_sports_favorite(favorite["id"])
    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", AsyncMock(return_value=[]))

    await sports_autorecord.sync_sports_autorecord()

    assert db.list_tracked_events() == []


def _list(channel_id, start, title, episode_title=None, synopsis=None, hours=3.0):
    db.upsert_guide_programs(
        [
            {
                "id": uuid.uuid4().hex,
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "title": title,
                "episode_title": episode_title,
                "synopsis": synopsis,
                "start_ts": start,
                "end_ts": start + hours * 3600,
            }
        ]
    )


def _schedules(monkeypatch, by_team):
    """`by_team`: team id -> its games, or None if they can't be fetched."""

    async def get_team_schedule(league, team_id):
        return by_team.get(team_id, [])

    monkeypatch.setattr(sports_autorecord.espn, "get_team_schedule", get_team_schedule)


def _poll(monkeypatch, team_ids, published_at=None):
    """The football poll; there's none for basketball."""

    async def get_rankings(league, poll="ap"):
        if league != "college-football" or team_ids is None:
            return None
        return espn.Rankings(team_ids, published_at)

    monkeypatch.setattr(sports_autorecord.espn, "get_rankings", get_rankings)


async def _sync_and_expand():
    await sports_autorecord.sync_sports_autorecord()
    expand_rules_sync()


NEXT_DAY = 26 * 3600


@pytest.mark.asyncio
async def test_listed_game_is_scheduled_at_the_guides_start(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    start = float(int(time.time()) + NEXT_DAY)
    _list(mapped_channel, start - 300, "NFL Football", "Dallas Cowboys at Arizona Cardinals")
    _schedules(monkeypatch, {"6": [_make_game(start_time=start)]})

    await _sync_and_expand()

    assert db.list_recording_rules()[0]["title"] == "NFL Football"
    scheduled = db.list_scheduled_recordings()
    assert [s["program_start_ts"] for s in scheduled] == [start - 300]
    assert db.list_tracked_events()[0]["guide_state"] == "confirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "episode_title", "synopsis", "state"),
    [
        ("NFL Football", None, None, "confirmed"),
        ("NFL Football", "Cardinals vs. Cowboys", None, "confirmed"),
        ("Sports Special", None, "The Dallas Cowboys visit the Arizona Cardinals.", "confirmed"),
        ("NFL Football", "Philadelphia Eagles at New York Giants", None, "not_on_channel"),
        ("NFL Football", "2013 Dallas Cowboys at Arizona Cardinals", None, "not_on_channel"),
        ("College Football", "Dallas Cowboys at Arizona Cardinals", None, "not_on_channel"),
        ("FOX NFL Pregame", None, None, "not_on_channel"),
        ("The Big Bang Theory", "The Cowboys Are Coming", None, "not_on_channel"),
        ("To Be Announced", None, None, "waiting_for_guide"),
    ],
)
async def test_only_the_game_itself_is_recorded(
    favorite, mapped_channel, monkeypatch, title, episode_title, synopsis, state
):
    _enable_autorecord()
    start = float(int(time.time()) + NEXT_DAY)
    _list(mapped_channel, start, title, episode_title, synopsis)
    names = [["dallas", "cowboys", "dallas cowboys"], ["arizona", "cardinals", "arizona cardinals"]]
    _schedules(monkeypatch, {"6": [{**_make_game(start_time=start), "team_names": names}]})

    await _sync_and_expand()

    assert db.list_tracked_events()[0]["guide_state"] == state
    assert bool(db.list_scheduled_recordings()) is (state == "confirmed")


@pytest.mark.asyncio
async def test_a_start_too_far_off_is_not_the_game(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    start = float(int(time.time()) + NEXT_DAY)
    _list(mapped_channel, start - 3600, "NFL Football", "Dallas Cowboys at Arizona Cardinals")
    _schedules(monkeypatch, {"6": [_make_game(start_time=start)]})
    await _sync_and_expand()
    assert db.list_scheduled_recordings() == []


@pytest.mark.asyncio
async def test_a_similarly_named_school_is_not_the_team(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    start = float(int(time.time()) + NEXT_DAY)
    _list(mapped_channel, start, "NFL Football", "Dallas State at Arizona Cardinals")
    _schedules(monkeypatch, {"6": [_make_game(start_time=start)]})
    await _sync_and_expand()
    assert db.list_scheduled_recordings() == []


@pytest.mark.asyncio
async def test_rule_follows_the_guide(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    start = float(int(time.time()) + NEXT_DAY)
    _schedules(monkeypatch, {"6": [_make_game(start_time=start)]})
    await _sync_and_expand()
    assert db.list_tracked_events()[0]["guide_state"] == "waiting_for_guide"
    rule_id = db.list_recording_rules()[0]["id"]

    _list(mapped_channel, start, "NFL Football")
    await _sync_and_expand()
    assert [s["rule_id"] for s in db.list_scheduled_recordings()] == [rule_id]

    # The listing turns out to be another game.
    db.delete_future_guide_programs(mapped_channel, "xmltv", 0)
    _list(mapped_channel, start, "NFL Football", "Philadelphia Eagles at New York Giants")
    await _sync_and_expand()
    assert db.list_scheduled_recordings() == []
    assert db.list_recording_rules()[0]["title"] == "Channel 7.1"


@pytest.mark.asyncio
async def test_removed_rule_stays_removed(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    _schedules(monkeypatch, {"6": [_make_game()]})
    await _sync_and_expand()
    remove_rule(db.list_recording_rules()[0]["id"])

    _schedules(monkeypatch, {"6": None})
    await _sync_and_expand()
    _schedules(monkeypatch, {"6": [_make_game()]})
    await _sync_and_expand()

    assert db.list_recording_rules() == []


@pytest.mark.asyncio
async def test_game_moving_to_cable_loses_its_rule(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    game = _make_game()
    _schedules(monkeypatch, {"6": [game]})
    await _sync_and_expand()
    _schedules(monkeypatch, {"6": [{**game, "broadcast_network": "ESPN"}]})
    await _sync_and_expand()
    assert db.list_recording_rules() == []
    assert db.list_unresolved_tracked_events()[0]["network_name"] == "ESPN"


@pytest.mark.asyncio
async def test_changed_mapping_moves_the_rule(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    _schedules(monkeypatch, {"6": [_make_game()]})
    await _sync_and_expand()
    other = uuid.uuid4().hex
    db.upsert_channel(other, "5.1", "KPHO", True)
    db.save_network_channel_map_entry("CBS", other)
    await _sync_and_expand()
    rule = db.list_recording_rules()[0]
    assert (rule["channel_id"], rule["title"]) == ("5.1", "Channel 5.1")


@pytest.mark.asyncio
async def test_rule_on_any_channel_is_left_alone(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    _schedules(monkeypatch, {"6": [_make_game()]})
    await _sync_and_expand()
    rule_id = db.list_recording_rules()[0]["id"]
    db.update_recording_rule(rule_id, channel_id=None, title="My game")
    before = db.get_recording_rule(rule_id)
    await _sync_and_expand()
    assert db.get_recording_rule(rule_id) == before


@pytest.mark.asyncio
async def test_cable_lookalike_is_not_auto_resolved(favorite, monkeypatch):
    _enable_autorecord()
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "7.1", "KCBS", True, affiliate="CBS")
    db.auto_assign_network_channel_map_entry("CBS Sports Network", channel_id)
    _schedules(monkeypatch, {"6": [_make_game(broadcast_network="CBS Sports Network")]})
    await _sync_and_expand()
    assert db.list_recording_rules() == []
    assert db.list_network_channel_map() == []


@pytest.mark.asyncio
async def test_simulcast_uses_the_networks_mapping(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    _schedules(monkeypatch, {"6": [_make_game(broadcast_network="CBS/Paramount+")]})
    await _sync_and_expand()
    assert db.list_recording_rules()[0]["channel_id"] == "7.1"


@pytest.mark.asyncio
async def test_matchup_is_backfilled(favorite, mapped_channel, monkeypatch):
    _enable_autorecord()
    game = _make_game()
    _schedules(monkeypatch, {"6": [{**game, "matchup_title": ""}]})
    await _sync_and_expand()
    _schedules(monkeypatch, {"6": [game]})
    await _sync_and_expand()
    assert db.list_tracked_events()[0]["matchup_title"] == game["matchup_title"]


@pytest.mark.asyncio
async def test_game_of_two_followed_teams_gets_one_rule(favorite, mapped_channel, monkeypatch):
    _enable_autorecord(sports_autorecord_top25_enabled="true")
    db.create_sports_favorite({"id": "fav_cfb", "league": "college-football", "espn_team_id": "1", "enabled": True})
    soon = time.time() + 2 * 86400
    shared = _make_game(event_id="shared", start_time=soon)
    _schedules(monkeypatch, {"1": [shared], "2": [shared], "3": [shared]})
    _poll(monkeypatch, ["1", "2", "3"], time.time())
    await _sync_and_expand()
    assert len(db.list_recording_rules()) == 1
    assert [e["favorite_id"] for e in db.list_tracked_events()] == ["fav_cfb"]

    # Losing sight of the favorite's schedule doesn't hand the game over.
    _schedules(monkeypatch, {"1": None, "2": [shared], "3": [shared]})
    await _sync_and_expand()
    assert [e["favorite_id"] for e in db.list_tracked_events()] == ["fav_cfb"]
    assert len(db.list_recording_rules()) == 1


DAY = 86400


@pytest.mark.parametrize(
    ("published", "now", "end"),
    [
        (0, 1 * DAY, 8 * DAY),
        (0, 7.5 * DAY, 8 * DAY),  # the grace day
        (0, 8 * DAY, 15 * DAY),  # a late poll
        (0, 23 * DAY, 29 * DAY),
        (5 * DAY, 1 * DAY, 9 * DAY),  # dated in the future
        (None, 1 * DAY, 9 * DAY),
    ],
)
def test_top25_window(published, now, end):
    assert sports_autorecord._top25_window_end(published, now) == end


def _top25_games():
    now = time.time()
    return {
        "2": [
            _make_game(event_id="near", start_time=now + 2 * DAY),
            _make_game(event_id="far", start_time=now + 9 * DAY),
        ]
    }


def _tracked_ids():
    return {e["espn_event_id"] for e in db.list_tracked_events()}


@pytest.mark.asyncio
async def test_top25_is_scheduled_for_the_current_poll_only(tmp_db, mapped_channel, monkeypatch):
    _enable_autorecord(sports_autorecord_top25_enabled="true")
    _schedules(monkeypatch, _top25_games())
    _poll(monkeypatch, ["2"], time.time())
    await _sync_and_expand()
    assert _tracked_ids() == {"near"}


@pytest.mark.asyncio
async def test_unranked_teams_game_is_withdrawn(tmp_db, mapped_channel, monkeypatch):
    _enable_autorecord(sports_autorecord_top25_enabled="true")
    games = _top25_games()
    games["3"] = [_make_game(event_id="other", start_time=time.time() + 3 * DAY)]
    _schedules(monkeypatch, games)
    _poll(monkeypatch, ["2"], time.time())
    await _sync_and_expand()
    _poll(monkeypatch, ["3"], time.time())
    await _sync_and_expand()
    assert _tracked_ids() == {"other"}
    assert len(db.list_recording_rules()) == 1


@pytest.mark.asyncio
async def test_turning_top25_off_withdraws_its_games_only(favorite, mapped_channel, monkeypatch):
    _enable_autorecord(sports_autorecord_top25_enabled="true")
    _schedules(monkeypatch, {**_top25_games(), "6": [_make_game(event_id="fav", start_time=time.time() + 60 * DAY)]})
    _poll(monkeypatch, ["2"], time.time())
    await _sync_and_expand()
    assert _tracked_ids() == {"near", "fav"}
    _enable_autorecord(sports_autorecord_top25_enabled="false")
    await _sync_and_expand()
    assert _tracked_ids() == {"fav"}
    assert len(db.list_recording_rules()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["poll", "empty poll", "schedule", "empty schedule"])
async def test_nothing_is_withdrawn_when_espn_fails(tmp_db, mapped_channel, monkeypatch, failure):
    _enable_autorecord(sports_autorecord_top25_enabled="true")
    games = _top25_games()
    games["3"] = [_make_game(event_id="other", start_time=time.time() + 3 * DAY)]
    _schedules(monkeypatch, games)
    _poll(monkeypatch, ["2", "3"], time.time())
    await _sync_and_expand()

    _poll(monkeypatch, {"poll": None, "empty poll": []}.get(failure, ["2", "3"]), time.time())
    _schedules(monkeypatch, {**games, "3": None if failure == "schedule" else []})
    await _sync_and_expand()

    assert _tracked_ids() == {"near", "other"}
    assert len(db.list_recording_rules()) == 2


@pytest.mark.asyncio
async def test_started_game_is_left_alone(tmp_db, mapped_channel, monkeypatch):
    _enable_autorecord(sports_autorecord_top25_enabled="true")
    start = float(int(time.time()) + 600)
    _list(mapped_channel, start - 840, "NFL Football", "Dallas Cowboys at Arizona Cardinals")
    _schedules(monkeypatch, {"2": [_make_game(event_id="on", start_time=start)]})
    _poll(monkeypatch, ["2"], time.time())
    db.create_recording_rule(
        {
            "id": "rule_on",
            "provider": "builtin",
            "type": "single",
            "title": "NFL Football",
            "series_match_key": str(int(start - 840)),
            "channel_id": "7.1",
        }
    )
    db.upsert_tracked_event(
        {
            "espn_event_id": "on",
            "favorite_id": "top25_college-football_2",
            "recording_rule_id": "rule_on",
            "league": "college-football",
            "start_ts": start,
        }
    )
    before = db.get_recording_rule("rule_on")
    await sports_autorecord.sync_sports_autorecord()
    assert db.get_recording_rule("rule_on") == before
    _enable_autorecord(sports_autorecord_top25_enabled="false")
    await sports_autorecord.sync_sports_autorecord()
    assert db.get_recording_rule("rule_on") == before


@pytest.mark.asyncio
async def test_rules_are_listed_with_their_game(favorite, mapped_channel, monkeypatch):
    from app.api import dvr_rules

    _enable_autorecord()
    monkeypatch.setattr(dvr_rules, "get_hdhomerun_settings_or_empty", AsyncMock(return_value={}))
    start = float(int(time.time()) + NEXT_DAY)
    game = _make_game(start_time=start)
    _schedules(monkeypatch, {"6": [game]})
    await _sync_and_expand()
    rule = (await dvr_rules.list_recording_rules())[0]
    assert (rule["Title"], rule["DisplayTitle"]) == ("Channel 7.1", game["matchup_title"])
    assert rule["SportsGuideState"] == "waiting_for_guide"
    assert rule["SportsTeam"] == favorite["team_display_name"]

    _list(mapped_channel, start, "NFL Football", game["matchup_title"])
    await _sync_and_expand()
    rule = (await dvr_rules.list_recording_rules())[0]
    assert (rule["Title"], rule["DisplayTitle"]) == ("NFL Football", game["matchup_title"])
    assert "SportsGuideState" not in rule

    # A name the user gave it is kept.
    db.update_recording_rule(rule["RecordingRuleID"], title="The big game")
    assert "DisplayTitle" not in (await dvr_rules.list_recording_rules())[0]
