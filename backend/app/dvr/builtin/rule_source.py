"""Which rule recorded a recording, in words a person recognizes.

Sports and single rules are deleted once they have run, and a game's link to
its team goes with them, so this is worked out when a capture starts and
stored on the recording.
"""

from __future__ import annotations

from typing import Any

from app.dvr.builtin.sports_autorecord import is_top25
from app.storage import db

# Only college leagues have a Top 25 poll.
_TOP25_LEAGUE_NAMES = {
    "college-football": "College Football",
    "mens-college-basketball": "Men's College Basketball",
    "womens-college-basketball": "Women's College Basketball",
}


def _sports_label(event: dict[str, Any], favorite: dict[str, Any] | None) -> tuple[str, str] | None:
    favorite_id = event.get("favorite_id") or ""
    league = event.get("league") or ""
    if is_top25(favorite_id):
        return f"Top 25 · {_TOP25_LEAGUE_NAMES.get(league, league.upper())}", "sports_top25"
    team = (favorite or {}).get("team_display_name")
    if team:
        return team, "sports_team"
    return None


def describe(
    rule: dict[str, Any], event: dict[str, Any] | None = None, favorite: dict[str, Any] | None = None
) -> dict[str, Any]:
    """`rule_id`, `rule_title` and `rule_source` for a recording_rules row, given
    the sports game it was made for (if any) and that game's favorite team.

    `rule_source` is one of series, keyword, single, sports_team, sports_top25.
    """
    title: str = rule.get("title") or ""
    source = "series" if rule.get("type") == "series" else "single"
    sports = _sports_label(event, favorite) if event else None
    if sports:
        title, source = sports
    elif rule.get("keyword_query"):
        title, source = rule["keyword_query"], "keyword"
    return {"rule_id": rule["id"], "rule_title": title, "rule_source": source}


def describe_rule(rule_id: str | None) -> dict[str, Any]:
    """Looks the rule up; empty when there is none (a manual recording, or a rule since deleted)."""
    if not rule_id:
        return {}
    rule = db.get_recording_rule(rule_id)
    if rule is None:
        return {}
    event = db.get_tracked_event_for_rule(rule_id)
    favorite = db.get_sports_favorite(event["favorite_id"]) if event else None
    return describe(rule, event, favorite)


def describe_rules(rule_ids: set[str]) -> dict[str, dict[str, Any]]:
    """`describe_rule` for many rules at once, keyed by rule id."""
    if not rule_ids:
        return {}
    rules = {r["id"]: r for r in db.list_recording_rules() if r["id"] in rule_ids}
    events = {e["recording_rule_id"]: e for e in db.list_tracked_events() if e.get("recording_rule_id") in rules}
    favorites = {f["id"]: f for f in db.list_sports_favorites()} if events else {}
    return {
        rule_id: describe(rule, events.get(rule_id), favorites.get((events.get(rule_id) or {}).get("favorite_id", "")))
        for rule_id, rule in rules.items()
    }
