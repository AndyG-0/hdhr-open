"""Remove the commercials comskip found from a finished built-in recording.

The parts between the breaks are copied without re-encoding and joined, so
each cut lands on a keyframe, a few seconds off, and a break comskip got
wrong takes part of the show with it. The original is kept the way a trim
keeps it (see app.dvr.media.trim): until it's discarded, restored, or the
retention job deletes it after the days the admin chose.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from app import media_probe
from app.async_utils import run_in_background, run_subprocess
from app.config import resolve_commercial_cut_mode
from app.dvr.builtin import file_locks
from app.dvr.edl_parser import parse_edl_file
from app.dvr.media import trim
from app.errors import ConflictError, DomainError, InvalidRequestError
from app.storage import db

logger = logging.getLogger(__name__)

JOB_ID = "commercial_cut"

# Show between two breaks shorter than this is cut along with them.
MIN_KEEP_SECONDS = 1.0
_JOIN_TIMEOUT_SECONDS = 4 * 3600


def resolve_commercial_cut_enabled(global_mode: str, rule_override: str) -> bool:
    """Unlike comskip, a rule can't turn this on while the admin has it off:
    the admin acknowledged the risk, not whoever made the rule."""
    if global_mode == "none" or rule_override == "never":
        return False
    return global_mode == "all" or rule_override == "always"


def keep_ranges(segments: list[dict[str, float]], duration: float) -> list[tuple[float, float]]:
    """The (start, end) seconds of `duration` outside the commercial `segments`."""
    ranges: list[tuple[float, float]] = []
    cursor = 0.0
    for segment in sorted(segments, key=lambda seg: seg["start_seconds"]):
        start, end = max(0.0, segment["start_seconds"]), min(duration, segment["end_seconds"])
        if end <= cursor:
            continue
        if start - cursor >= MIN_KEEP_SECONDS:
            ranges.append((cursor, start))
        cursor = max(cursor, end)
    if duration - cursor >= MIN_KEEP_SECONDS:
        ranges.append((cursor, duration))
    return ranges


def _part_path(path: Path, index: int) -> Path:
    tmp = trim._tmp_path(path)
    return tmp.with_name(f"{tmp.name}.{index}.ts")


def _list_path(path: Path) -> Path:
    tmp = trim._tmp_path(path)
    return tmp.with_name(f"{tmp.name}.list")


def _concat_line(part: Path) -> str:
    escaped = str(part).replace("'", "'\\''")
    return f"file '{escaped}'\n"


async def _prepare(recording_id: str, on_replaced: Callable[[str], None]) -> Coroutine[Any, Any, None]:
    """Check that the recording can be cut, and claim it. Returns the job to run."""
    trim.claim(recording_id)
    try:
        path, size = await trim.require_changeable(recording_id)
        segments = await asyncio.to_thread(parse_edl_file, trim._edl_path(path))
        if not segments:
            raise ConflictError("No commercials were found in this recording")
        probe = await media_probe.probe(str(path))
        duration = (probe or {}).get("duration_seconds")
        if probe is None or not duration:
            raise ConflictError(
                "The recording's length could not be read, so commercials can't be removed. The server log says why."
            )
        ranges = keep_ranges(segments, duration)
        length = sum(end - start for start, end in ranges)
        if length < trim.MIN_LENGTH_SECONDS:
            raise InvalidRequestError("Nothing would be left of the recording")
        if length > duration - 1:
            raise InvalidRequestError("Nothing would be cut out")
        expected_bytes = int(size * length / duration)
        # The pieces and the joined file are both on disk before the swap.
        await trim.require_free_space(path, 2 * expected_bytes, "Not enough free disk space to remove the commercials")
    except BaseException:
        file_locks.end_edit(recording_id)
        raise

    parts = [_part_path(path, index) for index in range(len(ranges))]
    return trim.launch(
        recording_id,
        JOB_ID,
        trim._Trim(trim._tmp_path(path), 2 * expected_bytes, parts, "remove_commercials"),
        lambda: _remove(recording_id, path, ranges, parts, probe, on_replaced),
        "The commercials could not be removed",
    )


async def start(recording_id: str, on_replaced: Callable[[str], None]) -> None:
    """Start removing the commercials in the background. Progress is the trim status."""
    run_in_background(await _prepare(recording_id, on_replaced))


async def _join(path: Path, parts: list[Path], tmp: Path) -> None:
    listing = _list_path(path)
    await asyncio.to_thread(listing.write_text, "".join(_concat_line(part) for part in parts))
    result = await run_subprocess(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-map",
            "0:v",
            "-map",
            "0:a?",
            "-c",
            "copy",
            "-f",
            "mpegts",
            str(tmp),
        ],
        timeout=_JOIN_TIMEOUT_SECONDS,
        capture_stdout=False,
    )
    if result.returncode != 0:
        reason = result.spawn_error or result.stderr.decode(errors="replace")[-500:].strip()
        logger.error("Joining the pieces of %s failed (timed out: %s): %s", path, result.timed_out, reason)
        raise trim._TrimFailed("The pieces of the recording could not be joined")


async def _remove(
    recording_id: str,
    path: Path,
    ranges: list[tuple[float, float]],
    parts: list[Path],
    before: dict[str, Any],
    on_replaced: Callable[[str], None],
) -> None:
    tmp = trim._tmp_path(path)
    length = sum(end - start for start, end in ranges)
    try:
        for (start, end), part in zip(ranges, parts, strict=True):
            await trim._cut(path, part, start, end - start)
        await _join(path, parts, tmp)
        after = await media_probe.probe(str(tmp))
        trim._check_cut(before, after, length, pieces=len(parts))
        assert after is not None
        # The cutlist is kept beside the original; the sweep leaves a "cut" recording alone.
        await asyncio.to_thread(trim._swap_in, recording_id, path, after, "cut")
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    finally:
        for leftover in [*parts, _list_path(path)]:
            with contextlib.suppress(OSError):
                leftover.unlink(missing_ok=True)
    on_replaced(recording_id)
    await trim._refresh_media(recording_id, path, bool(after.get("has_captions")))
    logger.info(
        "Removed %d commercial breaks from recording [%s], leaving %.1fs",
        max(0, len(ranges) - 1),
        recording_id,
        length,
    )


async def cut_after_detection(recording_id: str) -> None:
    """Remove the commercials comskip just found, when the admin has that turned on."""
    mode = resolve_commercial_cut_mode()
    if mode == "none":
        return
    override = await asyncio.to_thread(db.get_commercial_cut_override_for_recording, recording_id)
    if not resolve_commercial_cut_enabled(mode, override):
        return

    # Imported here: the API layer imports the DVR, not the other way round.
    from app.api import dvr_streaming

    try:
        job = await _prepare(recording_id, dvr_streaming.invalidate_recording_cache)
    except DomainError as exc:
        logger.info("Not removing the commercials from recording [%s]: %s", recording_id, exc)
        return
    await job
    if recording_id in trim._errors:
        logger.warning(
            "Removing the commercials from recording [%s] failed: %s", recording_id, trim._errors[recording_id]
        )
