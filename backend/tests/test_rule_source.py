from __future__ import annotations

from app.dvr.builtin import rule_source
from app.storage import db


def _rule(rule_id: str, **fields) -> dict:
    rule = {"id": rule_id, "provider": "builtin", "type": "single", "title": "NFL Football"}
    rule.update(fields)
    db.create_recording_rule(rule)
    return rule


def _track(rule_id: str, favorite_id: str, league: str = "nfl") -> None:
    db.upsert_tracked_event(
        {
            "espn_event_id": f"evt_{rule_id}",
            "favorite_id": favorite_id,
            "recording_rule_id": rule_id,
            "league": league,
            "start_ts": 1_700_000_000,
            "matchup_title": "Eagles at Cardinals",
        }
    )


def test_a_sports_game_is_described_by_its_team(tmp_db):
    db.create_sports_favorite({"id": "fav_1", "league": "nfl", "team_display_name": "Arizona Cardinals"})
    _rule("rule_game")
    _track("rule_game", "fav_1")

    assert rule_source.describe_rule("rule_game") == {
        "rule_id": "rule_game",
        "rule_title": "Arizona Cardinals",
        "rule_source": "sports_team",
    }


def test_a_top25_game_names_the_poll(tmp_db):
    _rule("rule_t25", title="College Basketball")
    _track("rule_t25", "top25_mens-college-basketball_356", league="mens-college-basketball")

    described = rule_source.describe_rule("rule_t25")

    assert described == {
        "rule_id": "rule_t25",
        "rule_title": "Top 25 · Men's College Basketball",
        "rule_source": "sports_top25",
    }


def test_keyword_series_and_single_rules(tmp_db):
    _rule("rule_kw", type="series", title="Cooking", title_match_mode="keyword", keyword_query="barbecue")
    _rule("rule_series", type="series", title="Jeopardy!")
    _rule("rule_single", title="The Addams Family")

    assert rule_source.describe_rule("rule_kw")["rule_title"] == "barbecue"
    assert rule_source.describe_rule("rule_kw")["rule_source"] == "keyword"
    assert rule_source.describe_rule("rule_series") == {
        "rule_id": "rule_series",
        "rule_title": "Jeopardy!",
        "rule_source": "series",
    }
    assert rule_source.describe_rule("rule_single")["rule_source"] == "single"


def test_unknown_or_missing_rule_describes_nothing(tmp_db):
    assert rule_source.describe_rule(None) == {}
    assert rule_source.describe_rule("rule_gone") == {}
