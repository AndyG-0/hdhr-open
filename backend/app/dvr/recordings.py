"""The recordings library: builtin and official HDHomeRun DVR recordings,
listed together and deleted by id.

Knows nothing of HTTP: failures raise `app.errors` exceptions, which
`app.api._errors` turns into responses. Used by `app.api.dvr` and the routes
that show one builtin recording (`app.api.streaming`, `app.api.watch`).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.async_utils import run_in_background
from app.dvr.builtin import capture, file_locks, poster_lookup, retention
from app.dvr.builtin.capture import capture_pipeline
from app.errors import ConflictError, NotFoundError, OperationFailedError, UpstreamError
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db
from app.storage.cache import cache

logger = logging.getLogger(__name__)

_RECORDINGS_CACHE_PREFIX = "dvr_recordings:"
_RECORDINGS_CACHE_TTL_SECONDS = 60

_SEARCH_FIELDS = ("title", "episode_title", "synopsis", "category", "channel_name")


def format_builtin_recording(r: dict[str, Any]) -> dict[str, Any]:
    """A builtin recording's db row in the shape every recordings client reads."""
    season_num = r.get("season_number")
    episode_num = r.get("episode_number")
    if season_num is not None and episode_num is not None:
        ep_str = f"{season_num}.{episode_num}"
    elif episode_num is not None:
        ep_str = str(episode_num)
    else:
        ep_str = None

    start_ts = r.get("start_ts")
    end_ts = r.get("end_ts")
    duration = r.get("duration_seconds")
    if duration is None:
        if start_ts is not None and end_ts is not None:
            duration = end_ts - start_ts
        elif start_ts is not None:
            duration = max(0.0, time.time() - start_ts)

    image_url = r.get("image_url")
    if not image_url and r.get("status") == "completed" and r.get("file_path"):
        image_url = f"/api/dvr/recordings/{r['id']}/poster.jpg"

    return {
        "recording_id": r["id"],
        "series_id": None,
        "title": r.get("title", ""),
        "episode_title": r.get("episode_title"),
        "season_number": season_num,
        "episode_number": ep_str,
        "synopsis": r.get("synopsis"),
        "channel_number": r.get("channel_id"),
        "channel_name": r.get("channel_name_snapshot"),
        "start": start_ts,
        "record_end": end_ts,
        "duration_seconds": duration,
        "file_size_bytes": r.get("file_size_bytes"),
        "play_url": f"/recorded/{r['id']}",
        "image_url": image_url,
        "has_captions": bool(r.get("has_captions")),
        "video_codec": r.get("video_codec"),
        "video_width": r.get("video_width"),
        "video_height": r.get("video_height"),
        "audio_codec": r.get("audio_codec"),
        "audio_channels": r.get("audio_channels"),
        "original_air_date": r.get("original_air_date"),
        "category": r.get("category"),
        "category_type": poster_lookup.classify_category(
            title=r.get("title", ""),
            episode_title=r.get("episode_title"),
            category=r.get("category"),
        ),
        "is_dvr_file": True,
        "status": r.get("status", "completed"),
        "provider": "builtin",
        "protected": bool(r.get("protected")),
        "rule_title": r.get("rule_title"),
        "rule_source": r.get("rule_source"),
    }


def _matches_search(rec: dict[str, Any], query: str) -> bool:
    needle = query.lower()
    return any(needle in str(rec.get(field) or "").lower() for field in _SEARCH_FIELDS)


async def list_recordings(*, search: str | None, limit: int | None, offset: int) -> list[dict[str, Any]]:
    """`gather_recordings`, cached for a minute per (search, limit, offset)."""
    cache_key = f"{_RECORDINGS_CACHE_PREFIX}{(search or '').lower()}:{limit}:{offset}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    results = await gather_recordings(search=search, limit=limit, offset=offset)
    cache.set(cache_key, results, ttl_seconds=_RECORDINGS_CACHE_TTL_SECONDS)
    return results


async def gather_recordings(*, search: str | None, limit: int | None, offset: int) -> list[dict[str, Any]]:
    """Builtin + official HDHomeRun DVR recordings, newest first."""
    settings = await get_hdhomerun_settings_or_empty()
    official_dvr_configured = hdhomerun_client.is_dvr_configured(settings)
    results: list[dict[str, Any]] = []

    # 1. Builtin DVR recordings from SQLite
    if official_dvr_configured and limit is not None:
        # The official-DVR source below is fetched whole over HTTP and
        # filtered in Python regardless, so the builtin side only needs to
        # out-fetch as far as this page goes, not the whole table.
        builtin_rows = await asyncio.to_thread(db.search_recordings, search=search, limit=offset + limit, offset=0)
    elif limit is not None:
        builtin_rows = await asyncio.to_thread(db.search_recordings, search=search, limit=limit, offset=offset)
    else:
        builtin_rows = await asyncio.to_thread(db.search_recordings, search=search)
    protected_ids = await asyncio.to_thread(db.list_protected_recording_ids)
    for row in builtin_rows:
        results.append({**format_builtin_recording(row), "protected": row["id"] in protected_ids})
        # Best-effort background poster backfill for existing rows lacking image_url
        if not row.get("image_url"):
            run_in_background(
                capture.backfill_poster(
                    row["id"],
                    row.get("title", ""),
                    row.get("episode_title"),
                    row.get("season_number"),
                    row.get("episode_number"),
                    row.get("category"),
                )
            )

    # 2. Official HDHomeRun DVR recordings (if configured)
    if official_dvr_configured:
        try:
            official_recs = await hdhomerun_client.fetch_dvr_recordings(settings)
            for rec in official_recs:
                if search and not _matches_search(rec, search):
                    continue
                # cmd_url is the device-side delete endpoint; no client needs it.
                rec_copy = {k: v for k, v in rec.items() if k != "cmd_url"}
                rec_copy.setdefault("provider", "hdhomerun")
                results.append(rec_copy)
        except Exception:
            logger.debug("Could not fetch official DVR recordings", exc_info=True)

    results.sort(key=lambda r: r.get("start") or 0, reverse=True)
    if limit is not None and official_dvr_configured:
        # Sliced in Python, post-merge: the official-DVR fetch above is
        # always unbounded with no pagination API of its own, so a page
        # boundary can only be applied after both sources are merged. When
        # there's no official DVR, the builtin fetch above already applied
        # offset/limit at the SQL level — slicing again here would apply
        # offset twice.
        results = results[offset : offset + limit]
    await poster_lookup.add_sports_logos(results)
    return results


OfficialRecordingsLoader = Callable[[], Awaitable[list[dict[str, Any]]]]


def official_recordings_loader() -> OfficialRecordingsLoader:
    """Fetches the official DVR's recordings at most once, and only if asked,
    so deleting many recordings asks the device once."""
    fetched: list[list[dict[str, Any]]] = []

    async def load() -> list[dict[str, Any]]:
        if not fetched:
            settings = await get_hdhomerun_settings_or_empty()
            recs: list[dict[str, Any]] = []
            if hdhomerun_client.is_dvr_configured(settings):
                try:
                    recs = await hdhomerun_client.fetch_dvr_recordings(settings)
                except Exception as exc:
                    raise UpstreamError(f"Could not reach official DVR: {exc}") from exc
            fetched.append(recs)
        return fetched[0]

    return load


def _invalidate_recording_cache(recording_id: str) -> None:
    # Imported here: the API layer imports the DVR, not the other way round.
    from app.api import dvr_streaming

    dvr_streaming.invalidate_recording_cache(recording_id)


async def delete_recording(recording_id: str, load_official_recs: OfficialRecordingsLoader | None = None) -> None:
    """Delete a builtin or official HDHomeRun DVR recording.

    Raises ConflictError (in progress or being trimmed), NotFoundError,
    OperationFailedError (file couldn't be removed) or UpstreamError (DVR error).
    """
    if load_official_recs is None:
        load_official_recs = official_recordings_loader()

    if capture_pipeline.is_capture_active(recording_id):
        raise ConflictError("Recording is still in progress")

    if file_locks.is_editing(recording_id):
        raise ConflictError("Recording is being trimmed")

    deleted = await retention.delete_local_recording(recording_id)
    if deleted:
        _invalidate_recording_cache(recording_id)
        return

    row = await asyncio.to_thread(db.get_recording, recording_id)
    if row is not None:
        if await asyncio.to_thread(retention.is_being_written, row):
            raise ConflictError("Recording is still in progress")
        raise OperationFailedError("Could not delete the recording's file")

    # Not a builtin recording - check the official HDHomeRun DVR.
    official_recs = await load_official_recs()
    match = next((r for r in official_recs if r.get("recording_id") == recording_id), None)
    if match and match.get("cmd_url"):
        settings = await get_hdhomerun_settings_or_empty()
        try:
            await hdhomerun_client.delete_dvr_recording(settings, match["cmd_url"])
        except hdhomerun_client.HDHomeRunError as exc:
            raise UpstreamError(str(exc)) from exc
        _invalidate_recording_cache(recording_id)
        cache.delete_prefix(_RECORDINGS_CACHE_PREFIX)
        return

    raise NotFoundError("Recording not found")
