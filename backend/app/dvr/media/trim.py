"""Cut the ends off a finished built-in recording.

Nothing is re-encoded, so cuts land on keyframes, a few seconds off. The
original is kept beside the trimmed file until it's discarded or restored.
"""

from __future__ import annotations

import asyncio
import contextlib
import glob
import json
import logging
import math
import shutil
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import jobs, media_probe
from app.async_utils import run_in_background, run_subprocess
from app.config import resolve_original_retention_days
from app.dvr.builtin import file_locks, retention
from app.dvr.builtin.capture import CAPTION_EXTRACTION_JOB_ID
from app.dvr.edl_parser import parse_edl_file
from app.dvr.media import captions_static
from app.errors import ConflictError, DomainError, InvalidRequestError, NotFoundError
from app.storage import db

logger = logging.getLogger(__name__)

JOB_ID = "recording_trim"

MIN_LENGTH_SECONDS = 5.0
# How long after a game was first seen to be over the suggested end is.
SUGGESTED_END_PADDING_SECONDS = 600.0
_DURATION_TOLERANCE_SECONDS = 15.0
_DURATION_TOLERANCE_FRACTION = 0.01
_CUT_TIMEOUT_SECONDS = 4 * 3600


class NotEnoughSpaceError(DomainError):
    status_code = 507


class _TrimFailed(Exception):
    """Carries a message for the user."""


@dataclass
class _Trim:
    tmp_path: Path
    expected_bytes: int
    # Pieces written before tmp_path, when there are any.
    parts: list[Path] = field(default_factory=list)
    operation: str = "trim"  # or "remove_commercials"


# Trims (and commercial removals) running now, and those that failed since the last start.
_running: dict[str, _Trim] = {}
_errors: dict[str, str] = {}


def _tmp_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.trimming")


def _original_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.orig")


def _edl_path(path: Path) -> Path:
    return path.with_suffix(".edl")


def _original_edl_path(path: Path) -> Path:
    edl = _edl_path(path)
    return edl.with_name(f"{edl.name}.orig")


def _part_paths(path: Path) -> list[Path]:
    """Pieces of an unfinished commercial removal of `path`."""
    pattern = f"{glob.escape(_tmp_path(path).name)}.*"
    return sorted(path.parent.glob(pattern))


def leftover_paths(path: Path) -> list[Path]:
    """Files a trim of `path` can leave, which go when the recording goes.
    The original is last: without it the others mean nothing."""
    return [*_part_paths(path), _tmp_path(path), _original_edl_path(path), _original_path(path)]


def _size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


def _written(running: _Trim) -> int:
    return sum(_size(p) or 0 for p in [*running.parts, running.tmp_path])


async def _require_row(recording_id: str) -> dict[str, Any]:
    row = await asyncio.to_thread(db.get_recording, recording_id)
    if row is None or row.get("is_temporary") or not row.get("file_path"):
        raise NotFoundError("Recording not found")
    return row


def _suggested_end(row: dict[str, Any]) -> float | None:
    final_ts, start_ts, duration = row.get("game_final_ts"), row.get("start_ts"), row.get("duration_seconds")
    if final_ts is None or start_ts is None or not duration:
        return None
    end = final_ts + SUGGESTED_END_PADDING_SECONDS - start_ts
    return end if MIN_LENGTH_SECONDS <= end < duration else None


async def status(recording_id: str) -> dict[str, Any]:
    row = await _require_row(recording_id)
    running = _running.get(recording_id)
    original_size = None
    if row.get("trim_original_path"):
        original_size = await asyncio.to_thread(_size, Path(row["trim_original_path"]))
    progress = None
    if running is not None:
        written = await asyncio.to_thread(_written, running)
        progress = min(1.0, written / running.expected_bytes) if running.expected_bytes else 0.0
    has_commercials = False
    if original_size is None and running is None:
        has_commercials = bool(await asyncio.to_thread(parse_edl_file, _edl_path(Path(row["file_path"]))))
    kept_until = None
    created_at, days = row.get("trim_original_created_at"), resolve_original_retention_days()
    if original_size is not None and created_at and days > 0:
        kept_until = created_at + days * 86400
    return {
        "state": "running" if running is not None else "failed" if recording_id in _errors else "idle",
        "operation": running.operation if running is not None else None,
        "progress": progress,
        "error": _errors.get(recording_id),
        "has_original": original_size is not None and running is None,
        "original_size_bytes": original_size,
        "file_size_bytes": row.get("file_size_bytes"),
        "duration_seconds": row.get("duration_seconds"),
        "suggested_end_seconds": _suggested_end(row),
        "has_commercials": has_commercials,
        "original_kept_until": kept_until,
        "original_retention_days": days,
    }


async def require_changeable(recording_id: str) -> tuple[Path, int]:
    """The file of a finished recording that has no original kept, and its size."""
    row = await _require_row(recording_id)
    if row.get("status") != "completed" or await asyncio.to_thread(retention.is_being_written, row):
        raise ConflictError("The recording isn't finished")
    path = Path(row["file_path"])
    size = await asyncio.to_thread(_size, path)
    if size is None:
        raise NotFoundError("Recording file no longer exists on disk")
    if row.get("trim_original_path") or await asyncio.to_thread(_original_path(path).exists):
        raise ConflictError("Discard or restore the original first")
    return path, size


def claim(recording_id: str) -> None:
    if file_locks.start_edit(recording_id):
        return
    if file_locks.is_scanning(recording_id):
        raise ConflictError("Commercial detection is running on this recording")
    raise ConflictError("This recording is already being changed")


async def start(
    recording_id: str, start_seconds: float, end_seconds: float, on_replaced: Callable[[str], None]
) -> None:
    """Start cutting in the background. `on_replaced` is called when the file has changed."""
    claim(recording_id)
    try:
        path, size = await require_changeable(recording_id)
        probe = await media_probe.probe(str(path))
        duration = (probe or {}).get("duration_seconds")
        if probe is None or not duration:
            raise ConflictError(
                "The recording's length could not be read, so it can't be trimmed. The server log says why."
            )
        start_seconds, end_seconds = float(start_seconds), min(float(end_seconds), duration)
        if not math.isfinite(start_seconds) or not math.isfinite(end_seconds) or start_seconds < 0:
            raise InvalidRequestError("Invalid start or end")
        length = end_seconds - start_seconds
        if length < MIN_LENGTH_SECONDS:
            raise InvalidRequestError("The end must be after the start")
        if length > duration - 1:
            raise InvalidRequestError("Nothing would be cut off")

        expected_bytes = int(size * length / duration)
        await require_free_space(path, expected_bytes, "Not enough free disk space to trim this recording")
    except BaseException:
        file_locks.end_edit(recording_id)
        raise

    run_in_background(
        launch(
            recording_id,
            JOB_ID,
            _Trim(_tmp_path(path), expected_bytes),
            lambda: _trim(recording_id, path, start_seconds, length, probe, on_replaced),
            "The recording could not be trimmed",
        )
    )


async def require_free_space(path: Path, needed_bytes: int, message: str) -> None:
    free = (await asyncio.to_thread(shutil.disk_usage, path.parent)).free
    # Below the reserve, the disk space safeguard would start deleting recordings.
    if free < needed_bytes + retention.DEFAULT_MIN_FREE_SPACE_BYTES:
        raise NotEnoughSpaceError(message)


def launch(
    recording_id: str,
    job_id: str,
    entry: _Trim,
    work: Callable[[], Coroutine[Any, Any, None]],
    failure: str,
) -> Coroutine[Any, Any, None]:
    """The job that runs `work` on a recording claimed with `claim`, and lets go of it after."""
    _errors.pop(recording_id, None)
    _running[recording_id] = entry

    async def job() -> None:
        try:
            await jobs._run_tracked(job_id, work())
        except _TrimFailed as exc:
            _errors[recording_id] = str(exc)
        except Exception:
            _errors[recording_id] = failure
        finally:
            _running.pop(recording_id, None)
            file_locks.end_edit(recording_id)

    return job()


async def _cut(path: Path, tmp: Path, start_seconds: float, length: float) -> None:
    result = await run_subprocess(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            f"{start_seconds:.3f}",
            "-i",
            str(path),
            "-t",
            f"{length:.3f}",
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
        timeout=_CUT_TIMEOUT_SECONDS,
        capture_stdout=False,
    )
    if result.returncode != 0:
        reason = result.spawn_error or result.stderr.decode(errors="replace")[-500:].strip()
        logger.error("Trimming %s failed (timed out: %s): %s", path, result.timed_out, reason)
        raise _TrimFailed("The recording could not be cut")


def _check_cut(before: dict[str, Any], after: dict[str, Any] | None, length: float, pieces: int = 1) -> None:
    duration = (after or {}).get("duration_seconds")
    # Each piece can start a little early, at the keyframe before its start.
    tolerance = max(_DURATION_TOLERANCE_SECONDS * pieces, length * _DURATION_TOLERANCE_FRACTION)
    if after is None or not duration or abs(duration - length) > tolerance:
        logger.error("A trim should have been %.1fs long but is %s", length, duration)
        raise _TrimFailed("The trimmed recording has the wrong length; the recording was not changed")
    if not after.get("video") or len(after.get("audio") or []) < len(before.get("audio") or []):
        raise _TrimFailed("The trimmed recording is missing video or audio; the recording was not changed")


def _media_fields(path: Path, probe: dict[str, Any]) -> dict[str, Any]:
    video = probe.get("video") or {}
    audio = (probe.get("audio") or [{}])[0]
    return {
        "file_size_bytes": path.stat().st_size,
        "duration_seconds": probe.get("duration_seconds"),
        "has_captions": int(bool(probe.get("has_captions"))),
        "video_codec": video.get("codec"),
        "video_width": video.get("width"),
        "video_height": video.get("height"),
        "audio_codec": audio.get("codec"),
        "audio_channels": audio.get("channels"),
        "media_info": json.dumps(probe),
    }


def _swap_in(recording_id: str, path: Path, probe: dict[str, Any], comskip_status: str | None = None) -> None:
    """Put the trimmed file in place. Each step can be undone by `_put_back`,
    here or at the next startup."""
    tmp, original = _tmp_path(path), _original_path(path)
    if db.get_recording(recording_id) is None:
        raise _TrimFailed("The recording was deleted")
    # First, so that a crash at any point is found at startup.
    db.update_recording(recording_id, trim_original_path=str(original), trim_original_created_at=time.time())
    try:
        path.rename(original)
        edl = _edl_path(path)
        if edl.exists():
            edl.rename(_original_edl_path(path))
        tmp.rename(path)
        db.update_recording(
            recording_id, **_media_fields(path, probe), comskip_status=comskip_status, comskip_attempts=0
        )
    except Exception:
        _put_back(recording_id, path)
        raise


def _put_back(recording_id: str, path: Path) -> None:
    original, original_edl = _original_path(path), _original_edl_path(path)
    if original.exists():
        original.replace(path)
    if original_edl.exists():
        original_edl.replace(_edl_path(path))
    _tmp_path(path).unlink(missing_ok=True)
    db.update_recording(recording_id, trim_original_path=None, trim_original_created_at=None)


async def _refresh_media(recording_id: str, path: Path, has_captions: bool) -> None:
    """Drop what was made from the old file."""
    await captions_static.wait_for_generation(recording_id)
    try:
        await asyncio.to_thread(retention._clean_media_cache, recording_id)
    except OSError:
        logger.exception("Could not clear the cached media of recording [%s]", recording_id)
    if has_captions:
        jobs.run_tracked_in_background(
            CAPTION_EXTRACTION_JOB_ID, captions_static.generate_captions_vtt(str(path), recording_id)
        )


async def _trim(
    recording_id: str,
    path: Path,
    start_seconds: float,
    length: float,
    before: dict[str, Any],
    on_replaced: Callable[[str], None],
) -> None:
    tmp = _tmp_path(path)
    try:
        await _cut(path, tmp, start_seconds, length)
        after = await media_probe.probe(str(tmp))
        _check_cut(before, after, length)
        assert after is not None
        await asyncio.to_thread(_swap_in, recording_id, path, after)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    on_replaced(recording_id)
    await _refresh_media(recording_id, path, bool(after.get("has_captions")))
    logger.info("Trimmed recording [%s] to %.1fs from %.1fs in", recording_id, length, start_seconds)


async def _require_original(recording_id: str) -> tuple[dict[str, Any], Path]:
    row = await _require_row(recording_id)
    original = row.get("trim_original_path")
    if not original or not await asyncio.to_thread(Path(original).exists):
        raise NotFoundError("The original was not kept")
    return row, Path(row["file_path"])


async def restore(recording_id: str, on_replaced: Callable[[str], None]) -> None:
    """Put the original back in place of the trimmed file."""
    claim(recording_id)
    try:
        _, path = await _require_original(recording_id)
        had_edl = await asyncio.to_thread(_restore_files, recording_id, path)
        on_replaced(recording_id)
        await _record_restored(recording_id, path, had_edl)
    finally:
        file_locks.end_edit(recording_id)
    logger.info("Restored the original of recording [%s]", recording_id)


def _restore_files(recording_id: str, path: Path) -> bool:
    _original_path(path).replace(path)
    original_edl = _original_edl_path(path)
    had_edl = original_edl.exists()
    if had_edl:
        original_edl.replace(_edl_path(path))
    else:
        # It was made from the trimmed file.
        _edl_path(path).unlink(missing_ok=True)
    return had_edl


async def _record_restored(recording_id: str, path: Path, had_edl: bool) -> None:
    probe = await media_probe.probe(str(path))
    fields: dict[str, Any] = (
        await asyncio.to_thread(_media_fields, path, probe)
        if probe is not None
        else {"file_size_bytes": await asyncio.to_thread(_size, path)}
    )
    await asyncio.to_thread(
        db.update_recording,
        recording_id,
        **fields,
        comskip_status="done" if had_edl else None,
        comskip_attempts=0,
        trim_original_path=None,
        trim_original_created_at=None,
    )
    await _refresh_media(recording_id, path, bool((probe or {}).get("has_captions")))


async def discard(recording_id: str) -> None:
    """Delete the kept original."""
    claim(recording_id)
    try:
        _, path = await _require_original(recording_id)

        def delete() -> None:
            for leftover in leftover_paths(path):
                leftover.unlink(missing_ok=True)
            # The suggestion counted from the start of the original.
            db.update_recording(
                recording_id, trim_original_path=None, trim_original_created_at=None, game_final_ts=None
            )

        await asyncio.to_thread(delete)
    finally:
        file_locks.end_edit(recording_id)
    logger.info("Discarded the original of recording [%s]", recording_id)


async def recover_on_startup() -> None:
    """Finish or undo what a crash interrupted."""
    for row in await asyncio.to_thread(db.list_recordings):
        if not row.get("file_path") or row.get("status") != "completed":
            continue
        try:
            await _recover(row, Path(row["file_path"]))
        except Exception:
            logger.exception("Could not recover the trim of recording [%s]", row["id"])


async def _recover(row: dict[str, Any], path: Path) -> None:
    tmp = _tmp_path(path)
    for part in await asyncio.to_thread(_part_paths, path):
        await asyncio.to_thread(part.unlink, missing_ok=True)
    if await asyncio.to_thread(tmp.exists):
        logger.info("Startup recovery: removing the unfinished trim of recording [%s]", row["id"])
        await asyncio.to_thread(tmp.unlink, missing_ok=True)
    if not row.get("trim_original_path"):
        return

    original_exists = await asyncio.to_thread(_original_path(path).exists)
    size = await asyncio.to_thread(_size, path)
    if original_exists and size is None:
        logger.info("Startup recovery: putting back the original of recording [%s]", row["id"])
        await asyncio.to_thread(_put_back, row["id"], path)
    elif original_exists:
        if size == row.get("file_size_bytes"):
            return
        logger.info("Startup recovery: finishing the trim of recording [%s]", row["id"])
        probe = await media_probe.probe(str(path))
        if probe is None:
            await asyncio.to_thread(_put_back, row["id"], path)
            return
        fields = await asyncio.to_thread(_media_fields, path, probe)
        await asyncio.to_thread(db.update_recording, row["id"], **fields, comskip_status=None, comskip_attempts=0)
        await _refresh_media(row["id"], path, bool(probe.get("has_captions")))
    elif size is not None:
        original_edl = _original_edl_path(path)
        if size == row.get("file_size_bytes") and not await asyncio.to_thread(original_edl.exists):
            await asyncio.to_thread(
                db.update_recording, row["id"], trim_original_path=None, trim_original_created_at=None
            )
            return
        logger.info("Startup recovery: finishing the restore of recording [%s]", row["id"])
        had_edl = await asyncio.to_thread(original_edl.exists)
        if had_edl:
            await asyncio.to_thread(original_edl.replace, _edl_path(path))
        await _record_restored(row["id"], path, had_edl)
