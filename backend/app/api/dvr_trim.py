"""Trimming the ends of a finished built-in recording."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api import dvr_streaming
from app.dvr.media import trim

router = APIRouter()


class TrimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)


@router.get("/recordings/{recording_id}/trim")
async def get_trim_status(recording_id: str):
    return await trim.status(recording_id)


@router.post("/recordings/{recording_id}/trim", status_code=202)
async def start_trim(recording_id: str, body: TrimRequest):
    await trim.start(
        recording_id, body.start_seconds, body.end_seconds, dvr_streaming.invalidate_recording_cache
    )
    return await trim.status(recording_id)


@router.post("/recordings/{recording_id}/trim/restore")
async def restore_original(recording_id: str):
    await trim.restore(recording_id, dvr_streaming.invalidate_recording_cache)
    return await trim.status(recording_id)


@router.post("/recordings/{recording_id}/trim/discard")
async def discard_original(recording_id: str):
    await trim.discard(recording_id)
    return await trim.status(recording_id)
