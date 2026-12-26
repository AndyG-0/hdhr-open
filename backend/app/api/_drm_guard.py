"""Shared guard for the live-streaming routers: refuse broadcaster-encrypted
(ATSC 3.0 DRM) channels up front with an explicit reason.

The tuner won't hand an encrypted channel to a third-party client: the plain
`/auto/v<n>` stream answers `503` with `X-HDHomeRun-Error: 811 Content
Protection Required`, and on firmware 20261223+ the only stream offered is
SiliconDust's own `?format=dashstream`, which is undocumented and needs
on-device decryption. Without this guard the transcode/HLS paths fail with a
generic ffmpeg error, and the direct path used to report every 503 as "all
tuners in use".
"""

from __future__ import annotations

import asyncio

from fastapi import HTTPException

from app.storage import db

DRM_CHANNEL_DETAIL = (
    "This channel is encrypted by the broadcaster (ATSC 3.0 DRM), so it can't be played here. "
    "It can currently only be watched in SiliconDust's HDHomeRun app on a supported device."
)

_NO_VIDEO_DATA_DETAIL = (
    "The tuner is receiving no video for this channel (bad reception, the station is off the air, "
    "or this service isn't being broadcast right now)."
)
_TUNERS_IN_USE_DETAIL = (
    "All hardware tuners on the HDHomeRun device are currently in use by other streams or recordings."
)


async def ensure_channel_not_drm(channel_number: str) -> None:
    channel = await asyncio.to_thread(db.get_channel_by_number, channel_number)
    if channel and channel.get("is_drm"):
        raise HTTPException(status_code=409, detail=DRM_CHANNEL_DETAIL)


def tuner_error_detail(status_code: int, hdhomerun_error: str | None) -> str:
    """Human-readable reason for a tuner's refusal, from its
    `X-HDHomeRun-Error` header (e.g. `811 Content Protection Required`)."""
    code = (hdhomerun_error or "").strip().split(" ", 1)[0]
    if code == "811":
        return DRM_CHANNEL_DETAIL
    if code == "807":
        return _NO_VIDEO_DATA_DETAIL
    if code == "805" or (status_code == 503 and not code):
        return _TUNERS_IN_USE_DETAIL
    if hdhomerun_error:
        return f"Tuner rejected stream request: {hdhomerun_error.strip()}"
    return f"Tuner rejected stream request (HTTP {status_code})"
