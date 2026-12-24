"""DVR: recording rules and the recordings library.

Provides a unified DVR interface supporting both the self-hosted ('builtin')
DVR engine and SiliconDust's official HDHomeRun DVR engine (when configured).

Listing and deleting recordings lives in app.dvr.recordings; these routes
only translate HTTP to it. Recording rule handling lives in dvr_rules.py and
recording playback/metadata in dvr_streaming.py - both mounted below via
include_router so they inherit this module's prefix and auth dependency.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api import dvr_rules, dvr_scheduled, dvr_streaming, dvr_trim
from app.auth import get_current_user
from app.config import RECORDINGS_DIR, resolve_dvr_server_priority
from app.dvr import duplicates, recordings
from app.dvr.media import thumbnails
from app.errors import DomainError
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun_settings import get_hdhomerun_settings_or_empty
from app.storage import db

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


@router.get("/recordings")
async def list_recordings(
    search: str | None = Query(default=None, max_length=200),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    return await recordings.list_recordings(search=search, limit=limit, offset=offset)


@router.get("/recordings/duplicates")
async def list_duplicate_recordings():
    all_recordings = await recordings.gather_recordings(search=None, limit=None, offset=0)
    now = time.time()
    groups = duplicates.find_duplicate_groups(all_recordings, now=now)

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
    return duplicates.find_duplicate_groups(all_recordings, now=now)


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


@router.delete("/recordings/{recording_id}")
async def delete_recording(recording_id: str):
    await recordings.delete_recording(recording_id)
    return {"status": "deleted"}


class BulkDeleteRequest(BaseModel):
    recording_ids: list[str] = Field(min_length=1, max_length=500)


@router.post("/recordings/bulk-delete")
async def bulk_delete_recordings(body: BulkDeleteRequest):
    load_official_recs = recordings.official_recordings_loader()
    deleted: list[str] = []
    failed: list[dict[str, str]] = []
    protected_ids = await asyncio.to_thread(db.list_protected_recording_ids)
    for recording_id in dict.fromkeys(body.recording_ids):
        if recording_id in protected_ids:
            failed.append({"recording_id": recording_id, "detail": "Recording is protected"})
            continue
        try:
            await recordings.delete_recording(recording_id, load_official_recs)
        except DomainError as exc:
            failed.append({"recording_id": recording_id, "detail": exc.detail})
        else:
            deleted.append(recording_id)
    return {"deleted": deleted, "failed": failed}


# Included after this module's own routes, which keep matching first.
router.include_router(dvr_rules.router)
router.include_router(dvr_scheduled.router)
router.include_router(dvr_streaming.router)
router.include_router(dvr_trim.router)
