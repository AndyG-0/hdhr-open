from __future__ import annotations

import pytest

from app.integrations.sports_names import sport_hint


@pytest.mark.parametrize(
    ("title", "category", "leagues", "sport"),
    [
        ("College Football", "Sports", ("college-football",), "American Football"),
        ("NFL Football", None, ("nfl",), "American Football"),
        ("Monday Night Football", "Football", ("nfl", "college-football"), "American Football"),
        ("NBA Basketball", None, ("nba",), "Basketball"),
        ("College Basketball", None, ("mens-college-basketball",), "Basketball"),
        ("MLB Baseball", None, ("mlb",), "Baseball"),
        ("NHL Hockey", None, ("nhl",), "Ice Hockey"),
        ("Premier League Soccer", None, ("eng.1",), "Soccer"),
    ],
)
def test_leagues_and_sport(title, category, leagues, sport):
    hint = sport_hint(title, None, category)
    assert hint.leagues == leagues
    assert hint.sport == sport


@pytest.mark.parametrize("title", ["WNBA Basketball", "Women's College Basketball", "College Softball"])
def test_never_matched_with_the_mens_game(title):
    hint = sport_hint(title, None, "Basketball")
    assert set(hint.leagues) <= {"wnba", "womens-college-basketball"}
    assert hint.sport not in ("Basketball", "Baseball", None)


def test_unknown_sport_is_looked_for_everywhere():
    hint = sport_hint("Michigan at Ohio State", None, "Sports event")
    assert "college-football" in hint.leagues
    assert "nba" in hint.leagues
    assert hint.sport is None


@pytest.mark.parametrize(
    ("title", "leagues"),
    [
        ("WNBA Basketball", ("wnba",)),
        ("NWSL Soccer", ("usa.nwsl",)),
        ("Women's College Basketball", ("wnba", "womens-college-basketball")),
        ("College Hockey", ("mens-college-hockey",)),
        ("NCAA Men's Ice Hockey", ("mens-college-hockey",)),
        ("Serie A Soccer", ("ita.1",)),
        ("Fútbol Mexicano Primera División", ("mex.1",)),
        ("Bundesliga Soccer", ("ger.1",)),
    ],
)
def test_other_leagues(title, leagues):
    assert sport_hint(title).leagues == leagues


@pytest.mark.parametrize("title", ["PWHL Hockey", "College Softball", "Women's Hockey"])
def test_leagues_that_are_not_covered_are_not_taken_for_others(title):
    hint = sport_hint(title)
    assert hint.leagues == ()
    assert hint.sport not in ("Ice Hockey", "Baseball", None)


def test_college_baseball_is_not_major_league_baseball():
    assert sport_hint("College Baseball").leagues == ()
