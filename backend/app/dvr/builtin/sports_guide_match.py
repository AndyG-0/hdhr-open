"""Is a game ESPN says is on a channel really listed there in the guide?

ESPN only knows the network. The local station may show another game (regional
NFL coverage) or something else entirely (a wrong channel mapping), so nothing is
recorded unless the guide agrees.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.config import resolve_guide_provider_priority
from app.integrations.espn import normalize_team
from app.integrations.sports_names import sport_hint
from app.integrations.thesportsdb import extract_matchup_teams
from app.storage import db

CONFIRMED = "confirmed"
WAITING_FOR_GUIDE = "waiting_for_guide"
NOT_ON_CHANNEL = "not_on_channel"

# A broadcast may be listed a little before or after the kickoff ESPN gives.
START_TOLERANCE_SECONDS = 15 * 60
# Enough around the game for the guide providers to be merged as they are elsewhere.
_GUIDE_MARGIN_SECONDS = 6 * 3600

_NOT_YET_LISTED = {"to be announced", "tba", "tbd", "no data", "no information", "not available"}

# What a guide calls a game whose teams it doesn't name. Listed in full: "NFL Pregame"
# and "College Football Scoreboard" must not pass for a game.
_GENERIC_GAME_TITLES: dict[str, set[str]] = {
    "nfl": {
        "nfl football",
        "nfl on cbs",
        "nfl on fox",
        "sunday night football",
        "monday night football",
        "thursday night football",
        "nbc sunday night football",
    },
    "college-football": {"college football", "ncaa football", "ncaa college football"},
    "mens-college-basketball": {
        "college basketball",
        "mens college basketball",
        "ncaa basketball",
        "ncaa mens basketball",
    },
    "womens-college-basketball": {"womens college basketball", "ncaa womens basketball"},
    "nba": {"nba basketball", "nba on abc", "nba on nbc"},
    "wnba": {"wnba basketball"},
    "mlb": {"mlb baseball", "major league baseball"},
    "nhl": {"nhl hockey", "nhl on abc"},
    "mens-college-hockey": {"college hockey", "ncaa hockey"},
    "usa.1": {"mls soccer"},
    "usa.nwsl": {"nwsl soccer"},
    "eng.1": {"premier league soccer", "english premier league soccer"},
}


@dataclass(frozen=True)
class GuideMatch:
    state: str
    title: str | None = None
    start_ts: float | None = None
    # The listing names both teams, rather than being a game of any two.
    names_teams: bool = False


def is_generic_game_title(league: str, title: str | None) -> bool:
    return normalize_team(title) in _GENERIC_GAME_TITLES.get(league, set())


def _side_names(game: dict[str, Any]) -> list[set[str]]:
    names = game.get("team_names")
    if names and len(names) == 2 and all(names):
        return [set(side) for side in names]
    teams = extract_matchup_teams(game.get("matchup_title") or "")
    return [{normalize_team(team)} for team in teams] if len(teams) == 2 else []


def _listed_teams(program: dict[str, Any]) -> list[str]:
    for text in (program.get("episode_title"), program.get("title")):
        teams = [normalize_team(team) for team in extract_matchup_teams(text or "")]
        if len(teams) == 2:
            return teams
    return []


def _is_another_sport(league: str, program: dict[str, Any]) -> bool:
    """The same two schools may meet in another sport on the same day."""
    hint = sport_hint(program.get("title"), program.get("episode_title"))
    return hint.sport is not None and league not in hint.leagues


def _names_both_teams(program: dict[str, Any], sides: list[set[str]], matchup_title: str) -> bool:
    if len(sides) != 2:
        return False
    listed = _listed_teams(program)
    if listed:
        a, b = listed
        return (a in sides[0] and b in sides[1]) or (a in sides[1] and b in sides[0])
    # In a sentence only a full name is sure to be the team: "Miami" may be another school.
    synopsis = f" {normalize_team(program.get('synopsis'))} "
    full_names = [normalize_team(team) for team in extract_matchup_teams(matchup_title)]
    return len(full_names) == 2 and all(f" {name} " in synopsis for name in full_names)


def _match_listing(program: dict[str, Any], game: dict[str, Any], league: str, sides: list[set[str]]) -> str | None:
    if _is_another_sport(league, program):
        return None
    if _names_both_teams(program, sides, game.get("matchup_title") or ""):
        return "teams"
    if not _listed_teams(program) and is_generic_game_title(league, program.get("title")):
        return "generic"
    return None


def match_game(programs: Sequence[dict[str, Any]], game: dict[str, Any], league: str) -> GuideMatch:
    """Find `game` among one channel's guide `programs`."""
    start = game["start_time"]
    nearby = [p for p in programs if abs(p["start_ts"] - start) <= START_TOLERANCE_SECONDS]
    sides = _side_names(game)
    found = [(kind, p) for p in nearby if (kind := _match_listing(p, game, league, sides)) is not None]
    if found:
        kind, program = min(found, key=lambda f: (f[0] != "teams", abs(f[1]["start_ts"] - start)))
        return GuideMatch(CONFIRMED, program["title"], program["start_ts"], names_teams=kind == "teams")

    on_air = [p for p in programs if p["start_ts"] <= start < p["end_ts"]]
    if not on_air or any(normalize_team(p.get("title")) in _NOT_YET_LISTED for p in (*on_air, *nearby)):
        return GuideMatch(WAITING_FOR_GUIDE)
    return GuideMatch(NOT_ON_CHANNEL)


def find_game(channel: dict[str, Any], game: dict[str, Any], league: str) -> GuideMatch:
    """Blocking."""
    start = game["start_time"]
    rows = db.list_guide_programs([channel["id"]], start - _GUIDE_MARGIN_SECONDS, start + _GUIDE_MARGIN_SECONDS)
    resolved = db.resolve_guide_programs([channel], rows, resolve_guide_provider_priority())
    return match_game(resolved.get(channel["id"], []), game, league)
