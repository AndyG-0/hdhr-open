"""Shared building blocks for streaming a transcoding ffmpeg subprocess's
stdout to an HTTP client, and for turning a failed-to-start one into a 502
with a real, ffmpeg-stderr-derived explanation.

Used by both live-channel streaming (api/streaming.py) and recording-stream
transcoding (api/dvr_streaming.py). `FfmpegStream` owns the whole lifecycle
(spawn, stderr drain, optional tail-follow pump into stdin, startup check,
disconnect-polling chunk loop with a stall watchdog, teardown); each route
keeps only its own log label, failure context and failure-cache key.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shlex
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.async_utils import drain_stderr_tail, run_in_background, terminate_process
from app.dvr.builtin.tail_follow import pump_tail_follow
from app.errors import DomainError

logger = logging.getLogger(__name__)

STREAM_CHUNK_BYTES = 64 * 1024
FFMPEG_STARTUP_TIMEOUT_SECONDS = 15
STDERR_TAIL_BYTES = 4000
STDERR_FLUSH_TIMEOUT_SECONDS = 2
DETAIL_REASON_CHARS = 500
FFMPEG_TERMINATE_TIMEOUT_SECONDS = 5
DISCONNECT_POLL_INTERVAL_SECONDS = 1
# Backstop for a connection that never delivers a clean close/reset (e.g. a
# mobile client suspended without tearing down its socket): if the response
# generator hasn't made forward progress in this long, assume the peer is
# gone and release the tuner ourselves rather than waiting on it forever.
# Matches WATCH_HEARTBEAT_TIMEOUT_SECONDS/DVREngine.tick's cadence so this
# path degrades the same way the watch-session path does.
STALL_TIMEOUT_SECONDS = 60
STALL_CHECK_INTERVAL_SECONDS = 10

FFMPEG_NOT_FOUND_DETAIL = (
    "ffmpeg is not installed or not on PATH for the backend process. "
    "If running in Docker/Podman, ffmpeg must be present in the backend image itself — "
    "installing it on the container host has no effect; rebuild the backend image."
)

# The web player (mpegts.js) throws away a failed stream request's response
# body, so it can't see the 502 detail these modules build - HDHomeRunPlayer's
# only way to read it is a plain fetch() re-request of the exact same URL
# right after the error (see frontend/src/lib/mpegts-player.ts). That re-fetch
# is only "cheap" - as its comment there assumes - if the backend actually
# fails fast the second time. It doesn't: the tuner-lock-timeout wait in
# api/dvr.py and the hwaccel diagnostic re-probe in api/streaming.py both cost
# many more seconds on their own, and a naive retry pays that cost twice. This
# cache makes an immediate repeat of the same failing request return the same
# (status, detail) instantly instead of redoing the slow work, restoring the
# "well under a second" assumption. Keyed by the full request URL, since
# that's exactly what the frontend re-requests.
_RECENT_FAILURE_TTL_SECONDS = 5
_recent_stream_failures: dict[str, tuple[float, int, str]] = {}


def record_stream_failure(key: str, status_code: int, detail: str) -> None:
    _recent_stream_failures[key] = (time.monotonic() + _RECENT_FAILURE_TTL_SECONDS, status_code, detail)


def get_recent_stream_failure(key: str) -> tuple[int, str] | None:
    entry = _recent_stream_failures.get(key)
    if entry is None:
        return None
    deadline, status_code, detail = entry
    if time.monotonic() >= deadline:
        del _recent_stream_failures[key]
        return None
    return status_code, detail


async def describe_ffmpeg_startup_failure(
    process: asyncio.subprocess.Process,
    stderr_tail: bytearray,
    drain_done: asyncio.Event,
    *,
    startup_timeout: float,
    flush_timeout: float,
) -> tuple[str, str]:
    """Why ffmpeg produced nothing: a one-line cause, and its stderr output."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(drain_done.wait(), timeout=flush_timeout)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=flush_timeout)

    if process.returncode is not None:
        cause = f"ffmpeg exited with code {process.returncode} before producing any output"
    else:
        cause = f"ffmpeg produced no output within {startup_timeout}s and was still running"
    return cause, bytes(stderr_tail).decode(errors="replace").strip()


async def build_ffmpeg_failure_detail(
    context: str,
    cause: str,
    reason: str,
    *,
    reason_chars: int,
    probe_hook: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
) -> str:
    """The 502 detail text for a failed-to-start ffmpeg.

    `probe_hook`, when given, is awaited to run a hardware-acceleration
    diagnostic re-transcode of the same settings against a synthetic clip -
    separating "the GPU can't do this" from "the tuner was busy / the
    channel is dead", which the tuner-fed failure alone cannot distinguish.
    Only worth the extra latency for a hardware preset's failure, so callers
    pass None to skip it entirely.
    """
    detail = f"Could not start {context}: {cause}"
    if reason:
        detail += f". ffmpeg said: {reason[-reason_chars:]}"
        if "503" in reason or "All Tuners In Use" in reason or "Resource temporarily unavailable" in reason:
            detail += " (All hardware tuners appear to be in use on the HDHomeRun device)."

    if probe_hook is None:
        return detail

    probe = await probe_hook()
    if probe is None:
        return detail

    logger.error(
        "Diagnostic test transcode with the same settings %s\ncommand: %s\n%s",
        "succeeded (so the tuner or channel is the likely problem, not the GPU)" if probe["ok"] else "also failed",
        probe.get("command"),
        probe.get("output") or "(no output)",
    )
    if not probe["ok"] and probe.get("output"):
        detail += (
            " A test transcode with these same settings also failed, so this is a hardware-acceleration "
            "problem rather than a tuner problem. Run the hardware acceleration diagnostics for details."
        )
    elif probe["ok"]:
        detail += (
            " A test transcode with these same settings succeeded, so hardware acceleration is working — "
            "the tuner or this channel is the more likely problem."
        )
    return detail


async def describe_mid_stream_exit(
    process: asyncio.subprocess.Process,
    stderr_tail: bytearray,
    drain_done: asyncio.Event,
    label: str,
) -> None:
    """Log a stream that started successfully and then died on its own."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=STDERR_FLUSH_TIMEOUT_SECONDS)
    if process.returncode in (None, 0):
        return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(drain_done.wait(), timeout=STDERR_FLUSH_TIMEOUT_SECONDS)
    logger.warning(
        "%s: ffmpeg exited with code %s mid-stream\nffmpeg output:\n%s",
        label,
        process.returncode,
        bytes(stderr_tail).decode(errors="replace").strip() or "(none)",
    )


async def stall_watchdog(
    process: asyncio.subprocess.Process,
    last_activity: list[float],
    label: str,
    on_stall: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """Release `process` if the response loop stops making progress for too long.

    `request.is_disconnected()` depends on the ASGI server actually noticing
    the socket is gone, which requires a clean close/reset - a connection
    that's silently gone (app suspended without tearing down its socket, a
    send that blocks forever on a dead peer) can otherwise hold the tuner
    indefinitely. This runs as an independent task specifically because a
    stalled `yield` inside the response generator would block that generator
    itself from ever reaching its own disconnect check again.

    `on_stall` defaults to terminating `process`.
    """
    while True:
        await asyncio.sleep(STALL_CHECK_INTERVAL_SECONDS)
        if process.returncode is not None:
            return
        if time.monotonic() - last_activity[0] > STALL_TIMEOUT_SECONDS:
            logger.warning(
                "%s: stream stalled (no activity for %ss); releasing tuner",
                label,
                STALL_TIMEOUT_SECONDS,
            )
            if on_stall is None:
                await terminate_process(process, timeout=FFMPEG_TERMINATE_TIMEOUT_SECONDS)
            else:
                await on_stall()
            return


class FfmpegStartupError(DomainError):
    """ffmpeg is missing (503) or produced no output in time (502)."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code


@dataclass(frozen=True)
class TailFollowSource:
    """A still-growing capture file to pump into ffmpeg's stdin (`pipe:0`)."""

    file_path: Path
    is_active: Callable[[], bool]
    start_offset_bytes: int | None = None


class DisconnectAware(Protocol):
    async def is_disconnected(self) -> bool: ...


class FfmpegStream:
    """One transcoding ffmpeg whose stdout is streamed to a single client.

    Use `await FfmpegStream.start(...)` before building the response, so a
    startup failure can still become an error status (a StreamingResponse
    commits its 200 as soon as it starts), then hand `iter_chunks(request)` to
    the StreamingResponse. `iter_chunks` closes the stream when it ends for
    any reason; `close()` is idempotent and safe to call from anywhere.
    """

    def __init__(self, process: asyncio.subprocess.Process, label: str) -> None:
        self._process = process
        self._label = label
        self._stderr_tail = bytearray()
        self._drain_done = asyncio.Event()
        self._pump_stop_event = asyncio.Event()
        self._pump_task: asyncio.Task[None] | None = None
        self._first_chunk = b""
        self._closed = False

    @property
    def process(self) -> asyncio.subprocess.Process:
        return self._process

    @classmethod
    async def start(
        cls,
        ffmpeg_args: list[str],
        *,
        label: str,
        failure_context: str,
        tail_follow: TailFollowSource | None = None,
        probe_hook: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> FfmpegStream:
        """Spawn ffmpeg and wait for its first chunk of output.

        `label` prefixes log lines; `failure_context` completes the 502 detail
        "Could not start <failure_context>: ...". `probe_hook` is passed to
        build_ffmpeg_failure_detail. Raises FfmpegStartupError after cleaning
        up everything it started.
        """
        try:
            process = await asyncio.create_subprocess_exec(
                "ffmpeg",
                *ffmpeg_args,
                stdin=asyncio.subprocess.PIPE if tail_follow is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise FfmpegStartupError(503, FFMPEG_NOT_FOUND_DETAIL) from exc
        assert process.stdout is not None
        assert process.stderr is not None

        stream = cls(process, label)
        if tail_follow is not None:
            assert process.stdin is not None
            stream._pump_task = asyncio.create_task(
                pump_tail_follow(
                    tail_follow.file_path,
                    process.stdin,
                    stream._pump_stop_event,
                    tail_follow.is_active,
                    start_offset_bytes=tail_follow.start_offset_bytes,
                )
            )
        run_in_background(
            drain_stderr_tail(process.stderr, stream._stderr_tail, stream._drain_done, tail_bytes=STDERR_TAIL_BYTES)
        )

        try:
            first_chunk = await asyncio.wait_for(
                process.stdout.read(STREAM_CHUNK_BYTES), timeout=FFMPEG_STARTUP_TIMEOUT_SECONDS
            )
        except TimeoutError:
            first_chunk = b""

        if not first_chunk:
            cause, reason = await describe_ffmpeg_startup_failure(
                process,
                stream._stderr_tail,
                stream._drain_done,
                startup_timeout=FFMPEG_STARTUP_TIMEOUT_SECONDS,
                flush_timeout=STDERR_FLUSH_TIMEOUT_SECONDS,
            )
            stream.close()
            logger.error(
                "%s: %s\ncommand: %s\nffmpeg output:\n%s",
                label,
                cause,
                shlex.join(["ffmpeg", *ffmpeg_args]),
                reason or "(none)",
            )
            detail = await build_ffmpeg_failure_detail(
                failure_context, cause, reason, reason_chars=DETAIL_REASON_CHARS, probe_hook=probe_hook
            )
            raise FfmpegStartupError(502, detail)

        stream._first_chunk = first_chunk
        return stream

    async def iter_chunks(self, request: DisconnectAware) -> AsyncIterator[bytes]:
        """Yield ffmpeg's output until it ends, the client disconnects or the
        stream stalls, then close the stream."""
        stdout = self._process.stdout
        assert stdout is not None
        last_activity = [time.monotonic()]

        async def release_on_stall() -> None:
            self.close()

        watchdog_task = asyncio.create_task(
            stall_watchdog(self._process, last_activity, self._label, on_stall=release_on_stall)
        )
        try:
            first_chunk, self._first_chunk = self._first_chunk, b""
            yield first_chunk
            while True:
                # Mark progress once per loop iteration (not tied to a
                # successful read/yield) so a `yield` that never returns
                # control here - because the send it's waiting on is stuck -
                # is exactly what makes this go stale for the watchdog.
                last_activity[0] = time.monotonic()
                # Actively re-check for disconnect on a bounded read timeout
                # instead of relying solely on Starlette to cancel this
                # generator when the client goes away - that cancellation
                # has proven unreliable in practice.
                if await request.is_disconnected():
                    break
                try:
                    chunk = await asyncio.wait_for(
                        stdout.read(STREAM_CHUNK_BYTES), timeout=DISCONNECT_POLL_INTERVAL_SECONDS
                    )
                except TimeoutError:
                    continue
                if not chunk:
                    # EOF on stdout: ffmpeg is done. A clean exit is just the
                    # source ending, but a non-zero code here is a stream
                    # that started fine and then broke.
                    await describe_mid_stream_exit(self._process, self._stderr_tail, self._drain_done, self._label)
                    break
                yield chunk
        finally:
            watchdog_task.cancel()
            self.close()

    def close(self) -> None:
        """Terminate ffmpeg and stop the tail-follow pump, once.

        Both run on independent tasks rather than being awaited: if the
        caller is a response generator being torn down because its own task
        was cancelled (the client-disconnect case), anything awaited inline
        would be cancelled too, before ffmpeg is reaped and the pump stopped.
        """
        if self._closed:
            return
        self._closed = True
        run_in_background(terminate_process(self._process, timeout=FFMPEG_TERMINATE_TIMEOUT_SECONDS))
        run_in_background(self._stop_pump())

    async def _stop_pump(self) -> None:
        self._pump_stop_event.set()
        if self._pump_task is not None:
            with contextlib.suppress(Exception):
                await self._pump_task
        if self._process.stdin is not None:
            with contextlib.suppress(Exception):
                self._process.stdin.close()
