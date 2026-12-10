"""Read-only guide tools: search, now/next, program details, and the
channel lineup with live tuner availability.

Built directly on `db.list_channels`/`db.list_guide_programs`/
`db.resolve_guide_programs` and `tuner_allocator`, deliberately *not* on
`app.api.guide`'s `get_channels()` — that route does a live, exception-
raising tuner HTTP call (404s when no tuner is configured), and a tool must
never raise.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from app.ai.tools.registry import ToolDefinition, register
from app.config import resolve_guide_provider_priority
from app.dvr.builtin.poster_lookup import CATEGORY_TYPES
from app.dvr.builtin.tuner_allocator import tuner_allocator
from app.guide.airings import row_to_airing
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db

_SEARCH_WINDOW_PAST_SECONDS = 3600
_SEARCH_WINDOW_FUTURE_SECONDS = 14 * 86400
_NOW_PLAYING_WINDOW_FUTURE_SECONDS = 3 * 3600
_DEFAULT_SEARCH_LIMIT = 20
_MAX_SEARCH_LIMIT = 50
# Per program in search results: the airings listed (the rest are counted)
# and how much synopsis is sent; get_program_details has the full text.
_MAX_AIRINGS_PER_PROGRAM = 5
_SEARCH_SYNOPSIS_CHARS = 160

# Splits a compound/paraphrased query like "Alabama vs Georgia and Ohio
# State at Michigan" into meaningful chunks ("alabama", "georgia", "ohio
# state", "michigan"). Used as a fallback when the model re-derives a search
# query from its own earlier prose (e.g. after losing track of the original
# structured results) and combines multiple matchups into one query that
# would otherwise never substring-match any single guide entry.
_QUERY_SPLIT_RE = re.compile(r"\b(?:vs\.?|at|and)\b|[,&]", re.IGNORECASE)
_MIN_FALLBACK_TOKEN_LENGTH = 3


def airing_ref(channel_number: str, start: float) -> str:
    """A stable handle for one airing: "<channel>@<unix start>". It is derived,
    not stored, so it still resolves after the chat history is rebuilt."""
    return f"{channel_number}@{int(start)}"


def parse_airing_ref(ref: str) -> tuple[str, int] | None:
    channel_number, sep, start = (ref or "").strip().rpartition("@")
    if not sep or not channel_number:
        return None
    try:
        return channel_number, int(float(start))
    except ValueError:
        return None


def _program_key(airing: dict[str, Any]) -> tuple[str, str]:
    """Airings that are the same program: a movie by title, an episode by
    its number/title, and otherwise by synopsis, so separate games or
    episodes without guide numbering stay apart."""
    show = (airing.get("series_id") or airing.get("title") or "").strip().lower()
    if airing.get("is_movie"):
        return show, ""
    episode = airing.get("episode_number") or airing.get("episode_title") or (airing.get("synopsis") or "")[:80]
    return show, str(episode).strip().lower()


def _trim_synopsis(text: str | None) -> str | None:
    if not text or len(text) <= _SEARCH_SYNOPSIS_CHARS:
        return text
    return text[: _SEARCH_SYNOPSIS_CHARS - 1].rstrip() + "…"


def _group_airings(airings: list[dict[str, Any]], channel_names: dict[str, str]) -> list[dict[str, Any]]:
    """One entry per program, its airings soonest first, programs ordered by
    their first airing; `airings` sorted by start in."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for airing in airings:
        key = _program_key(airing)
        slot = {
            "ref": airing_ref(airing["channel_number"], airing["start"]),
            "channel_number": airing["channel_number"],
            "channel_name": channel_names.get(airing["channel_number"]),
            "start": airing["start"],
            "end": airing["end"],
            "is_new": airing["is_new"],
        }
        group = groups.get(key)
        if group is None:
            groups[key] = {
                "series_id": airing["series_id"],
                "title": airing["title"],
                "episode_title": airing["episode_title"],
                "episode_number": airing["episode_number"],
                "synopsis": _trim_synopsis(airing["synopsis"]),
                "original_airdate": airing["original_airdate"],
                "category": airing["category"],
                "category_type": airing["category_type"],
                "is_movie": airing["is_movie"],
                "matchup_teams": airing["matchup_teams"],
                "airings": [slot],
                "airing_count": 1,
            }
            continue
        group["airing_count"] += 1
        if len(group["airings"]) < _MAX_AIRINGS_PER_PROGRAM:
            group["airings"].append(slot)
    return list(groups.values())


def _query_tokens(query: str) -> list[str]:
    return [chunk.strip() for chunk in _QUERY_SPLIT_RE.split(query) if chunk.strip()]


async def _channels_and_resolved_airings(
    start_ts: float, end_ts: float
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    channels = await asyncio.to_thread(db.list_channels, False)
    channel_ids = [c["id"] for c in channels]
    rows = await asyncio.to_thread(db.list_guide_programs, channel_ids, start_ts, end_ts)
    priority = resolve_guide_provider_priority()
    resolved = db.resolve_guide_programs(channels, rows, priority)
    return channels, resolved


async def search_guide(
    query: str | None = None,
    category_type: str | None = None,
    limit: int = _DEFAULT_SEARCH_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """Search upcoming (and just-aired) guide listings by title/synopsis
    substring match, a category_type filter ('shows'/'movies'/'sports'), or
    both — at least one of query/category_type is required. Falls back to
    matching individual tokens of a compound query (e.g. several team names
    combined into one string) when the whole query isn't a substring of
    anything — see `_query_tokens`. Repeat airings of one program are
    collapsed into one result whose `airings` each carry a `ref`; `item` is
    the result's 1-based position across pages. Paginated over programs via
    offset/limit; see `has_more` in the result."""
    if not query and not category_type:
        return {"error": "Provide a query, a category_type filter ('shows', 'movies', or 'sports'), or both."}
    if category_type is not None and category_type not in CATEGORY_TYPES:
        return {"error": f"category_type must be one of {CATEGORY_TYPES} (got {category_type!r})"}

    capped_limit = max(1, min(limit, _MAX_SEARCH_LIMIT))
    offset = max(0, offset)

    now = time.time()
    channels, resolved = await _channels_and_resolved_airings(
        now - _SEARCH_WINDOW_PAST_SECONDS, now + _SEARCH_WINDOW_FUTURE_SECONDS
    )
    channels_by_id = {c["id"]: c for c in channels}
    query_lower = (query or "").strip().lower()
    tokens = _query_tokens(query_lower) if query_lower else []

    matches: list[dict[str, Any]] = []
    for channel_id, rows in resolved.items():
        channel = channels_by_id[channel_id]
        for row in rows:
            if query_lower:
                title = (row.get("title") or "").lower()
                synopsis = (row.get("synopsis") or "").lower()
                haystack = f"{title} {synopsis}"
                hit = query_lower in haystack
                if not hit and len(tokens) > 1:
                    hit = any(token in haystack for token in tokens if len(token) >= _MIN_FALLBACK_TOKEN_LENGTH)
                if not hit:
                    continue
            airing = row_to_airing(row, channel["channel_number"])
            if category_type and airing["category_type"] != category_type:
                continue
            matches.append(airing)

    matches.sort(key=lambda a: a["start"])
    channel_names = {c["channel_number"]: c["name"] for c in channels}
    programs = _group_airings(matches, channel_names)
    total_matches = len(programs)
    page = programs[offset : offset + capped_limit]
    for index, program in enumerate(page, start=offset + 1):
        program["item"] = index
    return {
        "results": page,
        "total_matches": total_matches,
        "offset": offset,
        "limit": capped_limit,
        "has_more": offset + len(page) < total_matches,
    }


def _with_ref(airing: dict[str, Any]) -> dict[str, Any]:
    return {"ref": airing_ref(airing["channel_number"], airing["start"]), **airing}


async def get_now_playing(channel_number: str | None = None) -> dict[str, Any]:
    """What's currently airing (and up next) on one channel, or all
    channels when `channel_number` is omitted."""
    now = time.time()
    channels, resolved = await _channels_and_resolved_airings(now, now + _NOW_PLAYING_WINDOW_FUTURE_SECONDS)
    if channel_number:
        channels = [c for c in channels if c["channel_number"] == channel_number]
        if not channels:
            return {"error": f"No channel numbered '{channel_number}'"}

    results = []
    for channel in channels:
        rows = resolved.get(channel["id"], [])
        current = next_up = None
        for row in rows:
            if row["start_ts"] <= now < row["end_ts"]:
                current = _with_ref(row_to_airing(row, channel["channel_number"]))
            elif row["start_ts"] > now and next_up is None:
                next_up = _with_ref(row_to_airing(row, channel["channel_number"]))
        results.append(
            {
                "channel_number": channel["channel_number"],
                "channel_name": channel["name"],
                "now": current,
                "next": next_up,
            }
        )
    return {"channels": results}


async def get_program_details(
    channel_number: str | None = None, start: float | None = None, ref: str | None = None
) -> dict[str, Any]:
    """Full details for one specific airing, identified by its `ref` or by
    the channel and its guide `start` timestamp (as returned by
    `search_guide`/`get_now_playing`)."""
    if ref:
        parsed = parse_airing_ref(ref)
        if parsed is None:
            return {"error": f"'{ref}' is not an airing ref (expected channel@start)"}
        channel_number, start = parsed[0], float(parsed[1])
    if not channel_number or start is None:
        return {"error": "Give the airing's ref, or its channel_number and start."}
    channel = await asyncio.to_thread(db.get_channel_by_number, channel_number)
    if channel is None:
        return {"error": f"No channel numbered '{channel_number}'"}

    rows = await asyncio.to_thread(db.list_guide_programs, [channel["id"]], start - 60, start + 60)
    priority = resolve_guide_provider_priority()
    resolved = db.resolve_guide_programs([channel], rows, priority)
    for row in resolved.get(channel["id"], []):
        if abs(row["start_ts"] - start) < 60:
            return _with_ref(row_to_airing(row, channel_number))
    return {"error": "No airing found on that channel at that time"}


async def get_channel_lineup() -> dict[str, Any]:
    """The household's channel lineup plus live tuner availability — how
    many tuners exist and how many are currently free, so the assistant can
    tell whether a new recording would actually be able to start."""
    channels = await asyncio.to_thread(db.list_channels, False)
    settings = await get_hdhomerun_settings_or_empty()
    tuner_count = await tuner_allocator.get_tuner_count(settings)
    in_use_count = await tuner_allocator.get_hardware_in_use_count(settings)
    return {
        "channels": [
            {"channel_number": c["channel_number"], "name": c["name"], "is_hd": bool(c.get("is_hd", 0))}
            for c in channels
        ],
        "tuner_count": tuner_count,
        "tuners_in_use": in_use_count,
        "tuners_available": max(0, tuner_count - in_use_count),
    }


register(
    ToolDefinition(
        name="search_guide",
        description=(
            "Search TV guide listings (upcoming and recently-aired) by title/synopsis substring match, "
            "a category_type filter ('shows', 'movies', or 'sports'), or both — provide at least one. "
            "Each result is one program; repeat airings of it are listed in its `airings`, each with a "
            "`ref` to pass to schedule_recording/get_program_details. `item` is the number to show the "
            "user for that result. Results are paginated: when has_more is true, call again with offset "
            "advanced by the number of results already returned (same query/category_type/limit) to see more."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Text to search for in program titles/synopses. Omit to browse purely by "
                    "category_type.",
                },
                "category_type": {
                    "type": "string",
                    "enum": ["shows", "movies", "sports"],
                    "description": "Restrict results to one category — the same vocabulary used throughout the app.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results to return in this page.",
                    "minimum": 1,
                    "maximum": _MAX_SEARCH_LIMIT,
                    "default": _DEFAULT_SEARCH_LIMIT,
                },
                "offset": {
                    "type": "integer",
                    "description": "Number of matching results to skip, for paging past a prior page.",
                    "minimum": 0,
                    "default": 0,
                },
            },
        },
        handler=search_guide,
    )
)

register(
    ToolDefinition(
        name="get_now_playing",
        description="What's currently airing (and up next) on one channel, or every channel if none is given.",
        parameters={
            "type": "object",
            "properties": {
                "channel_number": {
                    "type": "string",
                    "description": "A specific channel number, or omit for all channels.",
                },
            },
        },
        handler=get_now_playing,
    )
)

register(
    ToolDefinition(
        name="get_program_details",
        description=(
            "Full details for one specific airing: give its ref from a prior search_guide/"
            "get_now_playing result, or its channel number and start timestamp (unix seconds)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "The airing's ref, e.g. '5.1@1765000000'."},
                "channel_number": {"type": "string"},
                "start": {"type": "number", "description": "The airing's start time, unix seconds."},
            },
        },
        handler=get_program_details,
    )
)

register(
    ToolDefinition(
        name="get_channel_lineup",
        description="The household's channel lineup, plus how many tuners exist and how many are currently free.",
        parameters={"type": "object", "properties": {}},
        handler=get_channel_lineup,
    )
)
