"""Which sport and league a guide listing is about, for looking its game up.

The same two schools meet in several sports, so a lookup by team names alone
can land on the wrong game.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SportHint:
    # Leagues of app.integrations.espn.LEAGUE_SLUGS to search.
    leagues: tuple[str, ...]
    # TheSportsDB's name for the sport; None when the listing doesn't say.
    sport: str | None


_SOCCER = ("eng.1", "esp.1", "usa.1", "uefa.champions", "uefa.europa", "ger.1", "ita.1", "fra.1", "mex.1")
_WOMENS_BASKETBALL = ("wnba", "womens-college-basketball")

# First match wins. A women's game must not be answered with the men's game of the
# same teams: TheSportsDB doesn't tell the two apart, so there they name a sport that
# nothing matches. Nor may a league that isn't covered be answered with one that is.
_WOMENS = "Women's"
_NOT_COVERED = SportHint((), "Not covered")
_HINTS: tuple[tuple[str, SportHint], ...] = (
    (r"\bwnba\b", SportHint(("wnba",), _WOMENS)),
    (r"\bnwsl\b", SportHint(("usa.nwsl",), _WOMENS)),
    (r"\bsoftball\b|\bpwhl\b", _NOT_COVERED),
    (r"\bwom[ae]n'?s (college )?basketball\b", SportHint(_WOMENS_BASKETBALL, _WOMENS)),
    (r"\bwomen'?s\b|\bwomen\b", SportHint((), _WOMENS)),
    (r"\bnfl\b", SportHint(("nfl",), "American Football")),
    (r"\b(college|ncaa) football\b", SportHint(("college-football",), "American Football")),
    (r"\b(college|ncaa) (men'?s )?basketball\b", SportHint(("mens-college-basketball",), "Basketball")),
    (r"\b(college|ncaa) (men'?s )?(ice )?hockey\b", SportHint(("mens-college-hockey",), "Ice Hockey")),
    (r"\b(college|ncaa) (men'?s )?baseball\b", SportHint((), "Baseball")),
    (r"\b(college|ncaa) (men'?s )?soccer\b", SportHint((), "Soccer")),
    (r"\bnba\b", SportHint(("nba",), "Basketball")),
    (r"\bmlb\b", SportHint(("mlb",), "Baseball")),
    (r"\bnhl\b", SportHint(("nhl",), "Ice Hockey")),
    (r"\bpremier league\b", SportHint(("eng.1",), "Soccer")),
    (r"\bla ?liga\b", SportHint(("esp.1",), "Soccer")),
    (r"\bmls\b", SportHint(("usa.1",), "Soccer")),
    (r"\bchampions league\b", SportHint(("uefa.champions",), "Soccer")),
    (r"\beuropa league\b", SportHint(("uefa.europa",), "Soccer")),
    (r"\bbundesliga\b", SportHint(("ger.1",), "Soccer")),
    (r"\bserie a\b", SportHint(("ita.1",), "Soccer")),
    (r"\bligue 1\b", SportHint(("fra.1",), "Soccer")),
    (r"\bliga mx\b|\bf[uú]tbol mexicano\b", SportHint(("mex.1",), "Soccer")),
    (r"\bsoccer\b|\bf[uú]tbol\b", SportHint(_SOCCER, "Soccer")),
    (r"\bbasketball\b", SportHint(("nba", "mens-college-basketball"), "Basketball")),
    (r"\bhockey\b", SportHint(("nhl", "mens-college-hockey"), "Ice Hockey")),
    (r"\bbaseball\b", SportHint(("mlb",), "Baseball")),
    (r"\bfootball\b", SportHint(("nfl", "college-football"), "American Football")),
)
_UNKNOWN = SportHint(
    ("nfl", "college-football", "nba", "mlb", "nhl", "mens-college-basketball", "mens-college-hockey", *_SOCCER),
    None,
)


def sport_hint(title: str | None, episode_title: str | None = None, category: str | None = None) -> SportHint:
    text = " ".join(part for part in (title, episode_title, category) if part).lower().replace("’", "'")
    for pattern, hint in _HINTS:
        if re.search(pattern, text):
            return hint
    return _UNKNOWN
