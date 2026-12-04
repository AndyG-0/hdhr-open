"""DVR: recording rules and the recordings library.

Provides a unified DVR interface supporting both the self-hosted ('builtin')
DVR engine and SiliconDust's official HDHomeRun DVR engine (when configured).

Recording rule handling lives in dvr_rules.py and recording playback/metadata
in dvr_streaming.py - both mounted below via include_router so they inherit
this module's prefix and auth dependency.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from app.async_utils import run_in_background
from app.auth import get_current_user
from app.config import RECORDINGS_DIR, resolve_dvr_server_priority
from app.dvr import duplicates
from app.dvr.builtin import capture, file_locks, poster_lookup, retention
from app.dvr.builtin.capture import capture_pipeline
from app.dvr.media import thumbnails
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db
from app.storage.cache import cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/dvr", tags=["dvr"], dependencies=[Depends(get_current_user)])


@router.get("/info")
async def get_dvr_info():
    settings = await get_hdhomerun_settings_or_empty()
    priority = resolve_dvr_server_priority()
    official_info = None
    if hdhomerun_client.is_dvr_configured(settings):
        try:
            official_info = await hdhomerun_client.fetch_dvr_info(settings)
        except Exception as exc:
            logger.warning("Could not fetch official DVR info: %s", exc)

    # Builtin DVR info
    free_space = None
    if RECORDINGS_DIR.exists():
        try:
            free_space = shutil.disk_usage(RECORDINGS_DIR).free
        except Exception:
            pass

    builtin_info = {
        "friendly_name": "HDHR Open Built-in DVR",
        "version": "1.0",
        "free_space_bytes": free_space,
        "is_builtin": True,
        "provider": "builtin",
    }

    if priority[0] == "hdhomerun" and official_info is not None:
        return {
            **official_info,
            "is_builtin": False,
            "provider": "hdhomerun",
            "server_priority": list(priority),
            "builtin_storage": builtin_info,
        }

    return {
        **builtin_info,
        "server_priority": list(priority),
        "official_dvr": official_info,
    }


def _format_builtin_recording(r: dict[str, Any]) -> dict[str, Any]:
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


_RECORDINGS_CACHE_PREFIX = "dvr_recordings:"
_RECORDINGS_CACHE_TTL_SECONDS = 60

_SEARCH_FIELDS = ("title", "episode_title", "synopsis", "category", "channel_name")


def _matches_search(rec: dict[str, Any], query: str) -> bool:
    needle = query.lower()
    return any(needle in str(rec.get(field) or "").lower() for field in _SEARCH_FIELDS)


@router.get("/recordings")
async def list_recordings(
    search: str | None = Query(default=None, max_length=200),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    cache_key = f"{_RECORDINGS_CACHE_PREFIX}{(search or '').lower()}:{limit}:{offset}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    results = await _gather_recordings(search=search, limit=limit, offset=offset)
    cache.set(cache_key, results, ttl_seconds=_RECORDINGS_CACHE_TTL_SECONDS)
    return results


async def _gather_recordings(*, search: str | None, limit: int | None, offset: int) -> list[dict[str, Any]]:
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
        results.append({**_format_builtin_recording(row), "protected": row["id"] in protected_ids})
        # Best-effort background poster backfill for existing rows lacking image_url
        if not row.get("image_url"):
            run_in_background(
                capture._backfill_poster(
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


@router.get("/recordings/duplicates")
async def list_duplicate_recordings():
    recordings = await _gather_recordings(search=None, limit=None, offset=0)
    now = time.time()
    groups = duplicates.find_duplicate_groups(recordings, now=now)

    # The official DVR's listing has no sizes; asked for here only for the
    # recordings shown, and before picking which copy to keep.
    unsized = [
        rec
        for group in groups
        for rec in group["recordings"]
        if rec.get("provider") == "hdhomerun" and rec.get("file_size_bytes") is None
    ]
    if not unsized:
        return groups
    sizes = await hdhomerun_client.fetch_recording_sizes(await get_hdhomerun_settings_or_empty(), unsized)
    for rec in unsized:
        rec["file_size_bytes"] = sizes.get(rec["recording_id"])
    return duplicates.find_duplicate_groups(recordings, now=now)


@router.get("/recordings/{recording_id}/poster.jpg")
async def get_recording_poster(recording_id: str):
    rec = await asyncio.to_thread(db.get_recording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Recording not found")

    file_path = rec.get("file_path")
    if file_path:
        p = Path(file_path)
        if p.exists() and p.is_file():
            poster = await thumbnails.generate_poster(str(p), recording_id)
            if poster and poster.exists():
                return FileResponse(poster, media_type="image/jpeg")

    image_url = rec.get("image_url")
    if image_url and image_url.startswith(("http://", "https://")):
        return RedirectResponse(image_url)

    raise HTTPException(status_code=404, detail="No poster available for this recording")


class UpdateRecordingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protected: bool


@router.patch("/recordings/{recording_id}")
async def update_recording(recording_id: str, body: UpdateRecordingRequest):
    """Protect a built-in DVR recording from automatic deletion, or stop doing so."""
    row = await asyncio.to_thread(db.get_recording, recording_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Recording not found")
    if row["is_temporary"]:
        raise HTTPException(status_code=409, detail="A live buffer can't be protected")
    changed = await asyncio.to_thread(db.set_recording_protected, recording_id, body.protected)
    return {"recording_ids": changed, "protected": body.protected}


OfficialRecordingsLoader = Callable[[], Awaitable[list[dict[str, Any]]]]


async def _delete_one(recording_id: str, load_official_recs: OfficialRecordingsLoader) -> None:
    """Delete a builtin or official HDHomeRun DVR recording.

    Raises HTTPException (409 in progress, 404 not found, 500 file error, 502 DVR error).
    """
    if capture_pipeline.is_capture_active(recording_id):
        raise HTTPException(status_code=409, detail="Recording is still in progress")

    if file_locks.is_editing(recording_id):
        raise HTTPException(status_code=409, detail="Recording is being trimmed")

    deleted = await retention.delete_local_recording(recording_id)
    if deleted:
        dvr_streaming.invalidate_recording_cache(recording_id)
        return

    row = await asyncio.to_thread(db.get_recording, recording_id)
    if row is not None:
        if await asyncio.to_thread(retention.is_being_written, row):
            raise HTTPException(status_code=409, detail="Recording is still in progress")
        raise HTTPException(status_code=500, detail="Could not delete the recording's file")

    # Not a builtin recording - check the official HDHomeRun DVR.
    official_recs = await load_official_recs()
    match = next((r for r in official_recs if r.get("recording_id") == recording_id), None)
    if match and match.get("cmd_url"):
        settings = await get_hdhomerun_settings_or_empty()
        try:
            await hdhomerun_client.delete_dvr_recording(settings, match["cmd_url"])
        except hdhomerun_client.HDHomeRunError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        dvr_streaming.invalidate_recording_cache(recording_id)
        cache.delete_prefix(_RECORDINGS_CACHE_PREFIX)
        return

    raise HTTPException(status_code=404, detail="Recording not found")


def _official_recs_loader() -> OfficialRecordingsLoader:
    """Fetches the official DVR's recordings at most once, and only if asked."""
    fetched: list[list[dict[str, Any]]] = []

    async def load() -> list[dict[str, Any]]:
        if not fetched:
            settings = await get_hdhomerun_settings_or_empty()
            recs: list[dict[str, Any]] = []
            if hdhomerun_client.is_dvr_configured(settings):
                try:
                    recs = await hdhomerun_client.fetch_dvr_recordings(settings)
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"Could not reach official DVR: {exc}") from exc
            fetched.append(recs)
        return fetched[0]

    return load


@router.delete("/recordings/{recording_id}")
async def delete_recording(recording_id: str):
    await _delete_one(recording_id, _official_recs_loader())
    return {"status": "deleted"}


class BulkDeleteRequest(BaseModel):
    recording_ids: list[str] = Field(min_length=1, max_length=500)


@router.post("/recordings/bulk-delete")
async def bulk_delete_recordings(body: BulkDeleteRequest):
    load_official_recs = _official_recs_loader()
    deleted: list[str] = []
    failed: list[dict[str, str]] = []
    protected_ids = await asyncio.to_thread(db.list_protected_recording_ids)
    for recording_id in dict.fromkeys(body.recording_ids):
        if recording_id in protected_ids:
            failed.append({"recording_id": recording_id, "detail": "Recording is protected"})
            continue
        try:
            await _delete_one(recording_id, load_official_recs)
        except HTTPException as exc:
            failed.append({"recording_id": recording_id, "detail": str(exc.detail)})
        else:
            deleted.append(recording_id)
    return {"deleted": deleted, "failed": failed}


from app.api import dvr_rules, dvr_scheduled, dvr_streaming, dvr_trim  # noqa: E402

router.include_router(dvr_rules.router)
router.include_router(dvr_scheduled.router)
router.include_router(dvr_streaming.router)
router.include_router(dvr_trim.router)
