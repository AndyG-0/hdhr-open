"""Recording tools: browsing existing rules/recordings, and scheduling/
cancelling — the latter as preview+execute pairs so nothing actually
mutates the DVR until a human confirms (see `app.ai.tools.registry`).

Every tool here (read and write) is gated behind `enable_recording_tools` —
a single settings checkbox controls the whole DVR tool surface, so the
model either has full guide+DVR read access plus propose-only write access,
or none of it at all.

Calls the route handlers in `app.api.dvr` and `app.api.dvr_rules` on purpose,
rather than duplicating their dual-engine (builtin/HDHomeRun) logic — they're
plain async functions with no FastAPI `Depends` parameters, since dvr.py
enforces auth at the router level, not per-function. Pass every argument
explicitly: a parameter left out gets its `Query(...)` object, not its default.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.ai.tools.guide import get_program_details
from app.ai.tools.registry import ToolDefinition, register
from app.api import dvr as dvr_api
from app.api import dvr_rules
from app.dvr.builtin.poster_lookup import CATEGORY_TYPES
from app.dvr.builtin.tuner_allocator import tuner_allocator
from app.dvr.rule_engine import lookup_guide_title
from app.dvr.rule_models import RecordingRuleCreateRequest
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db

_PERMISSION = "enable_recording_tools"


# --- read-only ----------------------------------------------------------------


async def list_recording_rules() -> dict[str, Any]:
    rules = await dvr_rules.list_recording_rules()
    return {"rules": rules}


_LIST_RECORDINGS_LIMIT = 50
_SEARCH_RECORDINGS_LIMIT = 50


def _validate_category_type(category_type: str | None) -> dict[str, Any] | None:
    if category_type is not None and category_type not in CATEGORY_TYPES:
        return {"error": f"category_type must be one of {CATEGORY_TYPES} (got {category_type!r})"}
    return None


async def _paginated_recordings(
    *, query: str | None, category_type: str | None, limit: int, offset: int
) -> dict[str, Any]:
    """Shared paging logic for list_recordings/search_recordings. When
    category_type is given the full search-matched set must be fetched and
    filtered in Python (category_type isn't a SQL column), so total_matches
    is exact in that case; otherwise paging stays cheap at the SQL level via
    a limit+1 probe, and total_matches is omitted (has_more is still exact)."""
    offset = max(0, offset)
    if category_type:
        all_matches = await dvr_api.list_recordings(search=query, limit=None, offset=0)
        filtered = [r for r in all_matches if r.get("category_type") == category_type]
        total_matches = len(filtered)
        page = filtered[offset : offset + limit]
        return {
            "page": page,
            "total_matches": total_matches,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(page) < total_matches,
        }

    probe = await dvr_api.list_recordings(search=query, limit=limit + 1, offset=offset)
    return {
        "page": probe[:limit],
        "offset": offset,
        "limit": limit,
        "has_more": len(probe) > limit,
    }


async def list_recordings(
    category_type: str | None = None, limit: int = _LIST_RECORDINGS_LIMIT, offset: int = 0
) -> dict[str, Any]:
    error = _validate_category_type(category_type)
    if error is not None:
        return error
    capped_limit = max(1, min(limit, _LIST_RECORDINGS_LIMIT))
    result = await _paginated_recordings(query=None, category_type=category_type, limit=capped_limit, offset=offset)
    return {"recordings": result.pop("page"), **result}


async def search_recordings(
    query: str | None = None, category_type: str | None = None, limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    if not query and not category_type:
        return {"error": "Provide a query, a category_type filter ('shows', 'movies', or 'sports'), or both."}
    error = _validate_category_type(category_type)
    if error is not None:
        return error
    capped_limit = max(1, min(limit, _SEARCH_RECORDINGS_LIMIT))
    result = await _paginated_recordings(query=query, category_type=category_type, limit=capped_limit, offset=offset)
    return {"results": result.pop("page"), **result}


async def check_recording_conflicts(channel_number: str) -> dict[str, Any]:
    """Whether a new recording on `channel_number` right now would actually
    get a free hardware tuner."""
    settings = await get_hdhomerun_settings_or_empty()
    available = await tuner_allocator.is_tuner_available(settings, channel_number=channel_number)
    tuner_count = await tuner_allocator.get_tuner_count(settings)
    in_use_count = await tuner_allocator.get_hardware_in_use_count(settings)
    return {
        "channel_number": channel_number,
        "tuner_available": available,
        "tuner_count": tuner_count,
        "tuners_in_use": in_use_count,
    }


# --- schedule_recording (mutating) ---------------------------------------------


def _describe_schedule_kind(
    *, date_time: int | None, recent_only: bool | None, keyword_query: str | None, title_match_mode: str | None
) -> str:
    if date_time:
        return "single airing"
    if keyword_query or title_match_mode == "contains":
        return "keyword/contains match"
    return "series (new episodes only)" if recent_only else "series (all episodes)"


async def _resolve_airing_ref(
    ref: str | None,
    whole_series: bool | None,
    *,
    series_id: str | None,
    channel: str | None,
    date_time: int | None,
    title: str | None,
) -> tuple[str | None, str | None, int | None, str | None]:
    """Turns a search result's `ref` into (series_id, channel, date_time,
    title): that one airing, or with `whole_series` its series on that
    channel. Raises ValueError for a ref that names no airing, so the model
    is told instead of a wrong recording being proposed."""
    if not ref:
        return series_id, channel, date_time, title
    airing = await get_program_details(ref=ref)
    if "error" in airing:
        raise ValueError(f"{airing['error']} (ref '{ref}')")
    resolved_title = title or airing["title"]
    if whole_series and not airing.get("is_movie"):
        return series_id or airing.get("series_id") or "auto", airing["channel_number"], None, resolved_title
    return series_id or airing.get("series_id"), airing["channel_number"], int(airing["start"]), resolved_title


async def _preview_schedule_recording(
    *,
    ref: str | None = None,
    whole_series: bool | None = None,
    series_id: str | None = None,
    channel: str | None = None,
    date_time: int | None = None,
    recent_only: bool | None = None,
    start_padding: int | None = None,
    end_padding: int | None = None,
    max_episodes_to_keep: int | None = None,
    server: str | None = None,
    title: str | None = None,
    title_match_mode: str | None = None,
    keyword_query: str | None = None,
) -> dict[str, Any]:
    series_id, channel, date_time, title = await _resolve_airing_ref(
        ref, whole_series, series_id=series_id, channel=channel, date_time=date_time, title=title
    )
    resolved_title = title or await asyncio.to_thread(lookup_guide_title, series_id, channel, date_time)
    channel_row = await asyncio.to_thread(db.get_channel_by_number, channel) if channel else None
    return {
        "title": resolved_title,
        "channel": channel,
        "channel_name": channel_row["name"] if channel_row else None,
        "date_time": date_time,
        "kind": _describe_schedule_kind(
            date_time=date_time, recent_only=recent_only, keyword_query=keyword_query, title_match_mode=title_match_mode
        ),
        "recent_only": bool(recent_only),
        "start_padding_seconds": start_padding or 0,
        "end_padding_seconds": end_padding or 0,
        "max_episodes_to_keep": max_episodes_to_keep,
        "keyword_query": keyword_query,
    }


async def _execute_schedule_recording(
    *,
    ref: str | None = None,
    whole_series: bool | None = None,
    series_id: str | None = None,
    channel: str | None = None,
    date_time: int | None = None,
    recent_only: bool | None = None,
    start_padding: int | None = None,
    end_padding: int | None = None,
    max_episodes_to_keep: int | None = None,
    server: str | None = None,
    title: str | None = None,
    title_match_mode: str | None = None,
    keyword_query: str | None = None,
) -> dict[str, Any]:
    series_id, channel, date_time, title = await _resolve_airing_ref(
        ref, whole_series, series_id=series_id, channel=channel, date_time=date_time, title=title
    )
    # The arguments come from a model: let the request validate them.
    payload = RecordingRuleCreateRequest.model_validate(
        {
            "series_id": series_id,
            "channel": channel,
            "date_time": date_time,
            "recent_only": recent_only,
            "start_padding": start_padding,
            "end_padding": end_padding,
            "max_episodes_to_keep": max_episodes_to_keep,
            "server": server,
            "title": title,
            "title_match_mode": title_match_mode,
            "keyword_query": keyword_query,
        }
    )
    rules = await dvr_rules.create_recording_rule(payload)
    return {"status": "scheduled", "rules": rules}


# --- cancel_recording_rule (mutating) -------------------------------------------


async def _preview_cancel_recording_rule(rule_id: str) -> dict[str, Any]:
    builtin = await asyncio.to_thread(db.get_recording_rule, rule_id)
    if builtin:
        return {"rule_id": rule_id, "title": builtin.get("title"), "provider": "builtin"}
    rules = await dvr_rules.list_recording_rules()
    match = next((r for r in rules if r.get("RecordingRuleID") == rule_id), None)
    if match is None:
        return {"error": f"No recording rule with id '{rule_id}'"}
    return {"rule_id": rule_id, "title": match.get("Title"), "provider": match.get("provider", "hdhomerun")}


async def _execute_cancel_recording_rule(rule_id: str) -> dict[str, Any]:
    rules = await dvr_rules.delete_recording_rule(rule_id)
    return {"status": "cancelled", "rules": rules}


# --- delete_recording (mutating) ------------------------------------------------


async def _preview_delete_recording(recording_id: str) -> dict[str, Any]:
    recording = await asyncio.to_thread(db.get_recording, recording_id)
    if recording is None:
        return {"error": f"No recording with id '{recording_id}'"}
    return {
        "recording_id": recording_id,
        "title": recording.get("title"),
        "episode_title": recording.get("episode_title"),
    }


async def _execute_delete_recording(recording_id: str) -> dict[str, Any]:
    result = await dvr_api.delete_recording(recording_id)
    return dict(result)


# --- registration ----------------------------------------------------------------

register(
    ToolDefinition(
        name="list_recording_rules",
        description="List all active recording rules (builtin and, if configured, official HDHomeRun DVR).",
        parameters={"type": "object", "properties": {}},
        handler=list_recording_rules,
        requires_permission=_PERMISSION,
    )
)

register(
    ToolDefinition(
        name="list_recordings",
        description=(
            "Browse completed/in-progress recordings in the DVR library, most recent first, optionally "
            "filtered by category_type ('shows', 'movies', 'sports'). Paginated via offset/limit — see "
            "has_more. Use search_recordings instead to find something specific by title/synopsis text."
        ),
        parameters={
            "type": "object",
            "properties": {
                "category_type": {
                    "type": "string",
                    "enum": ["shows", "movies", "sports"],
                    "description": "Restrict results to one category — the same vocabulary used throughout the app.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _LIST_RECORDINGS_LIMIT,
                    "default": _LIST_RECORDINGS_LIMIT,
                },
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
        handler=list_recordings,
        requires_permission=_PERMISSION,
    )
)

register(
    ToolDefinition(
        name="search_recordings",
        description=(
            "Search recordings in the DVR library by text matched against title, episode title, synopsis, "
            "category, and channel name, and/or a category_type filter ('shows', 'movies', 'sports') — "
            "provide at least one. Paginated via offset/limit — see has_more. total_matches is only exact "
            "when category_type is given; otherwise rely on has_more rather than total_matches."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search text to match against the recording library. Omit to browse purely "
                    "by category_type.",
                },
                "category_type": {
                    "type": "string",
                    "enum": ["shows", "movies", "sports"],
                    "description": "Restrict results to one category — the same vocabulary used throughout the app.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": _SEARCH_RECORDINGS_LIMIT, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
        handler=search_recordings,
        requires_permission=_PERMISSION,
    )
)

register(
    ToolDefinition(
        name="check_recording_conflicts",
        description="Check whether a given channel currently has a free hardware tuner available for a new recording.",
        parameters={
            "type": "object",
            "properties": {"channel_number": {"type": "string"}},
            "required": ["channel_number"],
        },
        handler=check_recording_conflicts,
        requires_permission=_PERMISSION,
    )
)

register(
    ToolDefinition(
        name="schedule_recording",
        description=(
            "Propose scheduling a recording (a single airing, or a recurring series/keyword rule). "
            "A movie (is_movie in guide results) has no series: always give its date_time. "
            "A game's series is its whole league: for one team, also give the team as keyword_query. "
            "For an airing from search_guide/get_now_playing, pass its ref instead of channel/date_time. "
            "This only proposes the action for the user to confirm — it never schedules anything by itself."
        ),
        parameters={
            "type": "object",
            "properties": {
                "ref": {
                    "type": "string",
                    "description": (
                        "An airing's ref from search_guide/get_now_playing: records exactly that airing "
                        "(sets channel, date_time and series_id)."
                    ),
                },
                "whole_series": {
                    "type": "boolean",
                    "description": (
                        "With ref: record the airing's whole series on that channel instead of the one airing."
                    ),
                },
                "series_id": {"type": "string", "description": "Guide series id, if known, for a series rule."},
                "channel": {"type": "string", "description": "Channel number to record on."},
                "date_time": {
                    "type": "integer",
                    "description": (
                        "Unix timestamp of a specific airing's start, for a single (non-recurring) recording."
                    ),
                },
                "recent_only": {
                    "type": "boolean",
                    "description": "For series rules: only record new (non-repeat) episodes.",
                },
                "start_padding": {"type": "integer", "description": "Seconds to start early."},
                "end_padding": {"type": "integer", "description": "Seconds to end late."},
                "max_episodes_to_keep": {"type": "integer", "minimum": 1},
                "title": {"type": "string", "description": "Explicit title, if not resolvable from the guide."},
                "title_match_mode": {"type": "string", "enum": ["exact", "contains"]},
                "keyword_query": {
                    "type": "string",
                    "description": "Keyword filter checked against episode synopsis/category.",
                },
            },
        },
        mutating=True,
        preview=_preview_schedule_recording,
        execute=_execute_schedule_recording,
        requires_permission=_PERMISSION,
    )
)

register(
    ToolDefinition(
        name="cancel_recording_rule",
        description=(
            "Propose cancelling a recording rule. This only proposes the action for the user to confirm — "
            "it never cancels anything by itself."
        ),
        parameters={
            "type": "object",
            "properties": {"rule_id": {"type": "string"}},
            "required": ["rule_id"],
        },
        mutating=True,
        preview=_preview_cancel_recording_rule,
        execute=_execute_cancel_recording_rule,
        requires_permission=_PERMISSION,
    )
)

register(
    ToolDefinition(
        name="delete_recording",
        description=(
            "Propose deleting a completed recording from the library. This only proposes the action for the "
            "user to confirm — it never deletes anything by itself."
        ),
        parameters={
            "type": "object",
            "properties": {"recording_id": {"type": "string"}},
            "required": ["recording_id"],
        },
        mutating=True,
        preview=_preview_delete_recording,
        execute=_execute_delete_recording,
        requires_permission=_PERMISSION,
    )
)
