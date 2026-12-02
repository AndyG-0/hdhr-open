from __future__ import annotations

import pytest

from app.dvr.builtin.poster_lookup import is_movie, matchup_teams


@pytest.mark.parametrize(
    ("episode_title", "category", "teams"),
    [
        ("Houston Texans at Pittsburgh Steelers", "Sports", ("Houston Texans", "Pittsburgh Steelers")),
        ("Bayern Munich vs. SC Paderborn", "sports", ("Bayern Munich", "SC Paderborn")),
        ("ACC Championship: Wake Forest vs. Miami", "Sports", ("Wake Forest", "Miami")),
        ("2013 Marquette at Arizona State", "Sports", ("Marquette", "Arizona State")),
        ("Duke vs. UConn at Barclays Center", "Sports", None),
        ("Week 5 - Preview", "Sports", None),
        ("Golf Life", "Sports", None),
        ("Smith vs. Smith", None, None),
        ("Smith vs. Smith", "Series", None),
        (None, "Sports", None),
    ],
)
def test_matchup_teams(episode_title, category, teams):
    assert matchup_teams(episode_title, category) == teams


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ({"title": "Bad Press", "category": "Movies"}, True),
        ({"title": "The Addams Family", "category": "movie"}, True),
        ({"title": "Movie Talk", "category": None}, False),
        ({"title": "Film School", "category": "Movies", "episode_title": "Lenses"}, False),
        ({"title": "Film School", "category": "Movies", "season_number": 1, "episode_number": 2}, False),
        ({"title": "NFL Football", "category": "Sports"}, False),
    ],
)
def test_is_movie(program, expected):
    assert is_movie(program) is expected
