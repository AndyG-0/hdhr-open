"""The HDHomeRun DVR recording engine and its recordings."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from app.config import USER_AGENT
from app.integrations.hdhomerun.base import HDHomeRunError, _dvr_base_url, _get_json, _on_dvr_host
from app.integrations.hdhomerun.rules import _extract_http_error

logger = logging.getLogger(__name__)

_SIZE_REQUESTS_AT_ONCE = 4
_SIZES_TIMEOUT_SECONDS = 20


async def test_dvr_connection(settings: dict[str, Any]) -> str:
    discover = await _get_json(f"{_dvr_base_url(settings)}/discover.json")
    return discover.get("FriendlyName", "HDHomeRun DVR")


async def fetch_dvr_info(settings: dict[str, Any]) -> dict[str, Any]:
    discover = await _get_json(f"{_dvr_base_url(settings)}/discover.json")
    return {
        "friendly_name": discover.get("FriendlyName", "HDHomeRun DVR"),
        "version": discover.get("Version"),
        "free_space_bytes": discover.get("FreeSpace"),
    }


def _recording_id(entry: dict[str, Any]) -> str | None:
    """A per-file ID for a HDHomeRun DVR recording.

    `ProgramID` is the guide's program ID, not a file ID: it repeats when the
    same episode/movie is recorded twice (reruns, generic sports/news
    listings), so it's only the last fallback. The DVR's own per-file `id`
    in `CmdURL`, or the file's `Filename`, come first.
    """
    if entry.get("RecordingID"):
        return str(entry["RecordingID"])
    cmd_url = entry.get("CmdURL") or entry.get("CmdUrl")
    if cmd_url:
        cmd_id = parse_qs(urlsplit(cmd_url).query).get("id")
        if cmd_id and cmd_id[0]:
            return cmd_id[0]
    if entry.get("Filename"):
        # Hashed: a filename has slashes/spaces, and this ID goes in URL paths.
        return "f-" + hashlib.sha1(str(entry["Filename"]).encode()).hexdigest()[:16]
    rec_id = entry.get("ProgramID") or entry.get("ID")
    return str(rec_id) if rec_id else None


def _recording_dict(entry: dict[str, Any]) -> dict[str, Any]:
    cmd_url = entry.get("CmdURL") or entry.get("CmdUrl")
    play_url = (
        entry.get("PlayURL")
        or entry.get("PlayUrl")
        or cmd_url
        or entry.get("URL")
        or entry.get("Url")
        or entry.get("RecordURL")
        or entry.get("RecordUrl")
    )
    rec_id = _recording_id(entry)
    program_id = entry.get("RecordingID") or entry.get("ProgramID") or entry.get("ID")
    if not play_url and program_id:
        play_url = f"/recorded/{program_id}"
    elif not play_url and entry.get("Filename"):
        play_url = entry.get("Filename")

    start = entry.get("StartTime") or entry.get("RecordStartTime")
    record_end = entry.get("RecordEndTime") or entry.get("EndTime")

    return {
        "recording_id": rec_id,
        "series_id": entry.get("SeriesID"),
        "title": entry.get("Title", ""),
        "episode_title": entry.get("EpisodeTitle"),
        "episode_number": entry.get("EpisodeNumber"),
        "synopsis": entry.get("Synopsis"),
        "channel_number": entry.get("ChannelNumber"),
        "channel_name": entry.get("ChannelAffiliate") or entry.get("ChannelName"),
        "start": start,
        "record_end": record_end,
        # Cheap/approximate — the exact duration for a completed recording
        # comes from ffprobe instead (see app/media_probe.py), which the
        # player prefers once it's fetched. This is what's shown before
        # that request lands, and the only duration available at all for a
        # still-recording (record_end in the future) entry.
        "duration_seconds": (record_end - start) if (start is not None and record_end is not None) else None,
        "play_url": play_url,
        # The HDHomeRun DVR engine's own filename, relative to its storage
        # root - lets a locally-mounted copy of that storage (see
        # `dvr_recordings_path`) resolve this recording to a real file on
        # disk for comskip, since `play_url` above is always a remote URL.
        "filename": entry.get("Filename"),
        "image_url": entry.get("ImageURL"),
        "category": entry.get("Category"),
        "category_type": _classify_hdhomerun_category(entry),
        # Marks this as a real DVR file entry (as opposed to the
        # synthesized "currently airing, no file yet" placeholders
        # added from recording rules) — only
        # these are seekable, since seeking needs an actual file/URL on the
        # DVR to -ss into, not a bare live tuner stream.
        "is_dvr_file": True,
        # This recording's own device-side command endpoint - not exposed to
        # the frontend, used server-side to delete it (see
        # delete_dvr_recording below).
        "cmd_url": cmd_url,
    }


def _classify_hdhomerun_category(entry: dict[str, Any]) -> str:
    from app.dvr.builtin.poster_lookup import classify_category

    return classify_category(
        title=entry.get("Title", ""),
        episode_title=entry.get("EpisodeTitle"),
        category=entry.get("Category"),
    )


async def fetch_dvr_recordings(settings: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        discover = await _get_json(f"{_dvr_base_url(settings)}/discover.json")
        storage_url = discover.get("StorageURL")
        if not storage_url:
            return []
        data = await _get_json(_on_dvr_host(settings, storage_url))
    except HDHomeRunError as exc:
        logger.warning("Could not fetch DVR recordings: %s", exc)
        return []
    if not isinstance(data, list):
        return []

    episodes = []
    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            for entry in data:
                episodes_url = entry.get("EpisodesURL")
                if episodes_url:
                    try:
                        episodes_url = _on_dvr_host(settings, episodes_url)
                    except HDHomeRunError as exc:
                        logger.warning("Skipping DVR recordings: %s", exc)
                        continue
                    resp = await client.get(episodes_url)
                    if resp.status_code < 400:
                        episodes.extend(resp.json())
                else:
                    episodes.append(entry)
    except (httpx.HTTPError, ValueError):
        logger.debug("Could not fetch DVR episodes", exc_info=True)

    return [_recording_dict(entry) for entry in episodes]


async def fetch_recording_sizes(settings: dict[str, Any], recordings: list[dict[str, Any]]) -> dict[str, int]:
    """File sizes by recording ID, asked of the DVR one file at a time.

    A recording whose size can't be had is left out.
    """
    sizes: dict[str, int] = {}
    slots = asyncio.Semaphore(_SIZE_REQUESTS_AT_ONCE)

    async with httpx.AsyncClient(timeout=5, headers={"User-Agent": USER_AGENT}) as client:

        async def fetch(rec: dict[str, Any]) -> None:
            play_url = rec.get("play_url")
            if not rec.get("recording_id") or not play_url:
                return
            try:
                url = _on_dvr_host(settings, play_url)
                async with slots:
                    resp = await client.head(url)
                size = int(resp.headers.get("Content-Length", 0)) if resp.status_code == 200 else 0
            except (HDHomeRunError, httpx.HTTPError, ValueError):
                logger.debug("Could not get a recording's size", exc_info=True)
                return
            if size > 0:
                sizes[rec["recording_id"]] = size

        try:
            async with asyncio.timeout(_SIZES_TIMEOUT_SECONDS):
                await asyncio.gather(*(fetch(rec) for rec in recordings))
        except TimeoutError:
            logger.warning("The DVR took too long to report the recordings' sizes")
    return sizes


async def delete_dvr_recording(settings: dict[str, Any], cmd_url: str) -> None:
    """Delete a single recording from the official HDHomeRun DVR.

    Unlike delete_recording_rule above (which talks to SiliconDust's cloud
    recording-rules API with a DeviceAuth token), this hits the recording's
    own device-local CmdURL - the DVR engine's command endpoint for that
    specific file - with cmd=delete. rerecord=0 matches the semantics of a
    local delete: permanently gone, not just skipped-and-will-re-record.
    Per SiliconDust's documented DVR API this must be a POST (a GET is
    rejected outright with 400) - but, verified against a real device, the
    body must stay empty: cmd/rerecord go in the query string, merged onto
    whatever query CmdURL already has (its own `id=...`) rather than
    replacing it - passing `params=` straight to client.post() would
    silently *replace* CmdURL's existing query string instead of merging
    with it, dropping `id` and making every delete target nothing. A POST
    with cmd/rerecord in the body gets the same generic 400 as a GET.
    """
    url = httpx.URL(_on_dvr_host(settings, cmd_url)).copy_merge_params({"cmd": "delete", "rerecord": "0"})
    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.post(url)
        if response.status_code >= 400:
            err_msg = _extract_http_error(response, "Delete DVR recording")
            logger.warning("HDHomeRun DVR delete error: %s", err_msg)
            raise HDHomeRunError(err_msg)
    except httpx.HTTPError as exc:
        raise HDHomeRunError(f"Could not delete DVR recording: {exc}") from exc
