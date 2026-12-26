from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app import subprocess_streaming
from app.subprocess_streaming import FFMPEG_NOT_FOUND_DETAIL, FfmpegStartupError, FfmpegStream, TailFollowSource


def _fake_process(stdout_chunks: list[bytes]) -> MagicMock:
    proc = MagicMock()
    proc.returncode = None

    def _terminate():
        proc.returncode = -15

    proc.terminate = MagicMock(side_effect=_terminate)
    proc.wait = AsyncMock(return_value=0)
    proc.stdin = MagicMock()
    proc.stdout = MagicMock()
    proc.stdout.read = AsyncMock(side_effect=stdout_chunks)
    proc.stderr = MagicMock()
    proc.stderr.read = AsyncMock(return_value=b"")
    return proc


def _connected_request() -> SimpleNamespace:
    return SimpleNamespace(is_disconnected=AsyncMock(return_value=False))


async def _wait_until(condition, *, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.01)
    return condition()


async def test_start_raises_503_when_ffmpeg_is_missing(monkeypatch):
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=FileNotFoundError()))

    with pytest.raises(FfmpegStartupError) as exc_info:
        await FfmpegStream.start(["-i", "x"], label="test", failure_context="streaming test")

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == FFMPEG_NOT_FOUND_DETAIL


async def test_iter_chunks_streams_until_eof_then_terminates(monkeypatch):
    proc = _fake_process([b"one", b"two", b""])
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))

    stream = await FfmpegStream.start(["-i", "x"], label="test", failure_context="streaming test")
    chunks = [chunk async for chunk in stream.iter_chunks(_connected_request())]

    assert chunks == [b"one", b"two"]
    assert await _wait_until(lambda: proc.terminate.called)


async def test_stall_watchdog_releases_a_stream_whose_client_stopped_reading(monkeypatch):
    """A silently dead peer: the response generator sits on a `yield` that
    never returns, so it can't reach its own disconnect check. The watchdog
    must terminate ffmpeg and stop the tail-follow pump anyway."""
    monkeypatch.setattr(subprocess_streaming, "STALL_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(subprocess_streaming, "STALL_CHECK_INTERVAL_SECONDS", 0.01)
    proc = _fake_process([b"one", b"two", b""])
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    pump_stopped = asyncio.Event()

    async def fake_pump(file_path, writer, stop_event, is_alive, *, start_offset_bytes=None):
        await stop_event.wait()
        pump_stopped.set()

    monkeypatch.setattr(subprocess_streaming, "pump_tail_follow", fake_pump)

    stream = await FfmpegStream.start(
        ["-i", "pipe:0"],
        label="test",
        failure_context="streaming test",
        tail_follow=TailFollowSource(file_path=MagicMock(), is_active=lambda: True),
    )
    body = stream.iter_chunks(_connected_request())
    assert await anext(body) == b"one"
    # ...and the client never asks for the next chunk.

    assert await _wait_until(lambda: proc.terminate.called), "stalled stream was not released"
    assert await _wait_until(pump_stopped.is_set)
    await body.aclose()


async def test_close_is_idempotent(monkeypatch):
    proc = _fake_process([b"one", b""])
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    stream = await FfmpegStream.start(["-i", "x"], label="test", failure_context="streaming test")

    stream.close()
    stream.close()

    assert await _wait_until(lambda: proc.stdin.close.called)
    await asyncio.sleep(0.05)
    proc.terminate.assert_called_once()
    proc.stdin.close.assert_called_once()
