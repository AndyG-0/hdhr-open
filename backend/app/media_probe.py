"""`ffprobe` metadata for a finished HDHomeRun DVR recording.

Recordings have no Jellyfin-style sidecar metadata — everything the player
needs (duration, video/audio stream layout, whether ATSC closed captions
are embedded) has to come from actually probing the file. Only ever run
this against a *completed* recording: probing a still-growing DVR file
gives an unreliable/partial duration and stream list.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.async_utils import SubprocessResult, run_subprocess

logger = logging.getLogger(__name__)

_PROBE_TIMEOUT_SECONDS = 20

# Enough on-disk data for ffprobe to see full stream headers/PMT tables for
# an OTA capture; tiny relative to how large a recording will eventually get.
_MIN_IN_PROGRESS_PROBE_BYTES = 512 * 1024


async def probe(url: str) -> dict[str, Any] | None:
    """Duration/video/audio/caption metadata for `url`, or None on any failure.

    Never raises — a probe failure (ffprobe missing, the DVR/tuner
    unreachable, a malformed file) just means the player falls back to no
    duration/scrubbing/captions rather than a broken detail request.
    """
    global _decode_flag
    result = await _run_probe(url, _decode_flag)
    if _decode_flag == _ANALYZE_FRAMES and _rejects_option(result, _ANALYZE_FRAMES):
        # An ffprobe from before -analyze_frames - the Docker image's
        # Debian 5.1 and jellyfin-ffmpeg 7.1 both are - refuses to run at
        # all with it. Theirs fills in closed_captions from -count_frames.
        logger.info("ffprobe has no %s; probing with %s instead", _ANALYZE_FRAMES, _COUNT_FRAMES)
        _decode_flag = _COUNT_FRAMES
        result = await _run_probe(url, _decode_flag)

    if result.spawn_error is not None:
        logger.warning("Could not run ffprobe on %s: %s", url, result.spawn_error)
        return None
    if result.timed_out:
        logger.warning("ffprobe on %s took longer than %ss", url, _PROBE_TIMEOUT_SECONDS)
        return None
    if result.returncode != 0 or not result.stdout:
        logger.warning("ffprobe on %s failed (exit %s): %s", url, result.returncode, _stderr_text(result))
        return None

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        logger.warning("ffprobe on %s gave output that isn't JSON", url)
        return None

    return _parse(payload)


# closed_captions is only populated when frames are actually decoded. ffprobe
# 7.1 and older do that for -count_frames; newer ones only for -analyze_frames
# (and no longer for -count_frames). probe() starts with the newer one and
# switches for good the first time ffprobe says it doesn't know it.
_ANALYZE_FRAMES = "-analyze_frames"
_COUNT_FRAMES = "-count_frames"
_decode_flag = _ANALYZE_FRAMES


async def _run_probe(url: str, decode_flag: str) -> SubprocessResult:
    argv = [
        "ffprobe",
        "-v",
        "error",
        decode_flag,
        # Caps the decode to the first 30s of video — ATSC CC data is
        # embedded consistently throughout a broadcast, so that's enough to
        # detect it without paying for a full-file decode (~30s+ for an
        # hour-long recording vs ~1s for a capped probe). The duration still
        # covers the whole file.
        "-read_intervals",
        "%+30",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        url,
    ]
    return await run_subprocess(argv, timeout=_PROBE_TIMEOUT_SECONDS)


def _stderr_text(result: SubprocessResult) -> str:
    return result.stderr.decode("utf-8", errors="replace").strip()[-500:]


def _rejects_option(result: SubprocessResult, option: str) -> bool:
    if result.spawn_error is not None or result.timed_out or result.returncode == 0:
        return False
    text = _stderr_text(result)
    return option.lstrip("-") in text and ("Option not found" in text or "Unrecognized option" in text)


async def probe_in_progress(url: str, min_bytes: int = _MIN_IN_PROGRESS_PROBE_BYTES) -> dict[str, Any] | None:
    """Like probe(), but for a still-growing capture file.

    Refuses to probe until there's a minimum amount of data on disk - a
    fresh/near-empty file gives ffprobe nothing to look at, and drops
    duration_seconds from the result since it's meaningless against a
    partial file (callers should keep computing duration from wall-clock
    elapsed time instead, as they already do). Returns None if there isn't
    enough data yet or the underlying probe failed.
    """
    try:
        size = Path(url).stat().st_size
    except OSError:
        size = 0
    if size < min_bytes:
        return None

    result = await probe(url)
    if result is None:
        return None

    result = dict(result)
    result.pop("duration_seconds", None)
    return result


_LANGUAGE_NAMES: dict[str, str] = {
    "eng": "English",
    "en": "English",
    "spa": "Spanish",
    "es": "Spanish",
    "fre": "French",
    "fra": "French",
    "fr": "French",
    "ger": "German",
    "deu": "German",
    "de": "German",
    "ita": "Italian",
    "it": "Italian",
    "por": "Portuguese",
    "pt": "Portuguese",
    "jpn": "Japanese",
    "ja": "Japanese",
    "kor": "Korean",
    "ko": "Korean",
    "zho": "Chinese",
    "chi": "Chinese",
    "zh": "Chinese",
    "rus": "Russian",
    "ru": "Russian",
    "ara": "Arabic",
    "ar": "Arabic",
    "hin": "Hindi",
    "hi": "Hindi",
}


def _resolve_audio_title(stream: dict[str, Any], index: int) -> str:
    tags = stream.get("tags") or {}
    disposition = stream.get("disposition") or {}

    raw_title = tags.get("title") or tags.get("handler_name")
    if raw_title and raw_title.strip() and not raw_title.strip().lower().startswith("soundhandler"):
        return raw_title.strip()

    is_dvs = bool(disposition.get("visual_impaired") or disposition.get("descriptions"))
    is_hi = bool(disposition.get("hearing_impaired"))
    is_comment = bool(disposition.get("comment"))

    lang_code = (tags.get("language") or "").strip().lower()
    lang_name = _LANGUAGE_NAMES.get(lang_code, lang_code.upper() if lang_code else "")

    if is_dvs:
        # In North American ATSC broadcasts, secondary audio streams with visual_impaired
        # disposition contain English Descriptive Video Service (DVS), even if the stream's
        # language tag was nominally set to 'spa' by the broadcast station.
        return "Descriptive Audio" if not lang_name or lang_code == "spa" else f"Descriptive Audio ({lang_name})"
    if is_hi:
        return f"{lang_name} (Hearing Impaired)" if lang_name else "Hearing Impaired"
    if is_comment:
        return f"{lang_name} (Commentary)" if lang_name else "Commentary"

    if lang_name:
        return lang_name

    return f"Track {index + 1}"


def _parse(payload: dict[str, Any]) -> dict[str, Any] | None:
    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

    duration_raw = fmt.get("duration") or (video_stream or {}).get("duration")
    try:
        duration_seconds = float(duration_raw) if duration_raw is not None else None
    except (TypeError, ValueError):
        duration_seconds = None

    video = None
    if video_stream is not None:
        video = {
            "codec": video_stream.get("codec_name"),
            "width": video_stream.get("width"),
            "height": video_stream.get("height"),
            "fps": _parse_frame_rate(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")),
        }

    audio = [
        {
            "index": index,
            "codec": stream.get("codec_name"),
            "channels": stream.get("channels"),
            "language": (stream.get("tags") or {}).get("language"),
            "title": _resolve_audio_title(stream, index),
            "is_descriptive": bool(
                (stream.get("disposition") or {}).get("visual_impaired")
                or (stream.get("disposition") or {}).get("descriptions")
            ),
            "is_hearing_impaired": bool((stream.get("disposition") or {}).get("hearing_impaired")),
            "is_commentary": bool((stream.get("disposition") or {}).get("comment")),
            "is_default": bool((stream.get("disposition") or {}).get("default")),
        }
        for index, stream in enumerate(audio_streams)
    ]

    side_data = (video_stream or {}).get("side_data_list") or []
    has_side_data_cc = any(
        any(kw in str(sd.get("side_data_type", "")).lower() for kw in ("caption", "608", "708", "a53"))
        for sd in side_data
    )
    has_subtitle_stream = any(
        s.get("codec_type") == "subtitle"
        or s.get("codec_name") in ("eia_608", "cea_708", "subcc")
        or (s.get("disposition") or {}).get("captions") == 1
        for s in streams
    )
    has_captions = (
        bool((video_stream or {}).get("closed_captions"))
        or bool(((video_stream or {}).get("disposition") or {}).get("captions"))
        or has_side_data_cc
        or has_subtitle_stream
    )

    return {
        "duration_seconds": duration_seconds,
        "video": video,
        "audio": audio,
        "has_captions": has_captions,
    }


def _parse_frame_rate(raw: str | None) -> float | None:
    """ffprobe reports frame rate as a "num/den" fraction string, e.g. "30000/1001"."""
    if not raw:
        return None
    try:
        num, _, den = raw.partition("/")
        num_f = float(num)
        den_f = float(den) if den else 1.0
        if den_f == 0:
            return None
        return round(num_f / den_f, 3)
    except ValueError:
        return None
