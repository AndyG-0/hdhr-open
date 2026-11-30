from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.integrations import health, thesportsdb, thesportsdb_limits
from app.storage import db

KEY = thesportsdb.DEFAULT_API_KEY
DAY = date(2026, 11, 14)


class _Clock:
    """Time that only passes by sleeping."""

    def __init__(self, monkeypatch):
        self.now = 1_000_000.0
        monkeypatch.setattr(thesportsdb_limits.time, "time", lambda: self.now)
        monkeypatch.setattr(thesportsdb_limits.time, "monotonic", lambda: self.now)
        self.real_sleep = asyncio.sleep

    async def sleep(self, seconds):
        self.now += seconds
        await self.real_sleep(0)


@pytest.fixture
def clock(monkeypatch, tmp_db):
    thesportsdb_limits.reset()
    health.reset()
    clock = _Clock(monkeypatch)
    monkeypatch.setattr(thesportsdb_limits.asyncio, "sleep", clock.sleep)
    monkeypatch.setattr(thesportsdb, "_get_api_key", AsyncMock(return_value=KEY))
    monkeypatch.setattr(thesportsdb, "_artwork_lock", asyncio.Lock())
    yield clock
    thesportsdb_limits.reset()


def _most_in_a_minute(times: list[float]) -> int:
    return max(sum(1 for t in times if start <= t < start + 60) for start in times)


@pytest.mark.asyncio
async def test_status_requests_are_kept_below_the_limit(clock):
    times = []

    def answer(request):
        times.append(clock.now)
        return httpx.Response(200, json={"event": None})

    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/searchevents.php").mock(side_effect=answer)
        for _ in range(10):
            await thesportsdb.get_event_status("A", "B", DAY)
    assert len(times) == 60
    assert _most_in_a_minute(times) <= thesportsdb_limits.MAX_REQUESTS


@pytest.mark.asyncio
async def test_artwork_leaves_room_for_status(clock):
    start = clock.now
    for _ in range(30):
        await thesportsdb_limits.take_slot("artwork", wait=True)
    assert clock.now - start >= 120
    before = clock.now
    for _ in range(thesportsdb_limits.MAX_REQUESTS - thesportsdb_limits.MAX_ARTWORK_REQUESTS):
        await thesportsdb_limits.take_slot("status", wait=False)
    assert clock.now == before
    with pytest.raises(thesportsdb_limits.BusyError):
        await thesportsdb_limits.take_slot("artwork", wait=False)


@pytest.mark.asyncio
async def test_a_status_that_cannot_wait_is_unknown(clock):
    for _ in range(thesportsdb_limits.MAX_REQUESTS):
        await thesportsdb_limits.take_slot("status", wait=False)
    with respx.mock(base_url=thesportsdb.API_BASE_URL):
        assert await thesportsdb.get_event_details("A", "B", DAY, wait=False) is None
    assert health.is_failing("thesportsdb") is False


async def _fail(code=429, headers=None):
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/x.php").respond(code, headers=headers)
        with pytest.raises(thesportsdb.SportsDBError):
            await thesportsdb._request("x.php", {}, KEY)


async def _pause_seconds(clock) -> float:
    pause = await thesportsdb_limits.current_pause(KEY)
    return pause.until - clock.now if pause else 0


@pytest.mark.asyncio
async def test_pauses_grow_up_to_an_hour_and_start_over_after_a_success(clock):
    seconds = []
    for _ in range(6):
        await _fail()
        seconds.append(await _pause_seconds(clock))
        clock.now += seconds[-1]
    assert seconds == [300, 600, 1200, 2400, 3600, 3600]

    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/x.php").respond(json={})
        await thesportsdb._request("x.php", {}, KEY)
    await _fail()
    assert await _pause_seconds(clock) == 300


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "expected"), [(401, 300), (403, 300), (500, 30), (503, 30), (404, 0)])
async def test_pause_by_answer(clock, code, expected):
    await _fail(code)
    assert await _pause_seconds(clock) == expected


@pytest.mark.asyncio
async def test_an_unreachable_service_is_paused_briefly(clock):
    with respx.mock(base_url=thesportsdb.API_BASE_URL) as mock:
        mock.get("/x.php").mock(side_effect=httpx.ConnectError("down"))
        with pytest.raises(thesportsdb.SportsDBError):
            await thesportsdb._request("x.php", {}, KEY)
    assert await _pause_seconds(clock) == 30


@pytest.mark.asyncio
async def test_retry_after_is_honored(clock):
    await _fail(headers={"Retry-After": "1800"})
    assert await _pause_seconds(clock) == 1800
    clock.now += 1800
    # It wasn't enough.
    await _fail(headers={"Retry-After": "60"})
    assert await _pause_seconds(clock) == 600


def test_retry_after_formats():
    parse = thesportsdb_limits.parse_retry_after
    assert parse("90") == 90
    assert parse(format_datetime(datetime.now(UTC) + timedelta(seconds=90), usegmt=True)) == pytest.approx(90, abs=2)
    assert parse(format_datetime(datetime.now(UTC) - timedelta(seconds=90), usegmt=True)) is None
    assert parse("999999999") == 24 * 3600
    for value in (None, "", "0", "-5", "soon", "nan"):
        assert parse(value) is None


@pytest.mark.asyncio
async def test_refusals_of_requests_sent_together_count_once(clock):
    for _ in range(4):
        await _fail()
    assert await _pause_seconds(clock) == 300


@pytest.mark.asyncio
async def test_a_request_sent_before_the_refusal_does_not_end_the_pause(clock):
    sent_at = clock.now
    clock.now += 1
    await _fail()
    await thesportsdb_limits.note_success(KEY, sent_at)
    assert await _pause_seconds(clock) == 300


@pytest.mark.asyncio
async def test_a_pause_survives_a_restart(clock):
    await _fail()
    clock.now += 100
    thesportsdb_limits.reset()
    assert await _pause_seconds(clock) == 200
    with respx.mock(base_url=thesportsdb.API_BASE_URL):
        assert await thesportsdb.get_event_status("A", "B", DAY) is None
    # The next one is still the second in a row.
    thesportsdb_limits.reset()
    clock.now += 200
    await _fail()
    assert await _pause_seconds(clock) == 600


@pytest.mark.asyncio
async def test_the_key_is_not_stored_with_the_pause(clock):
    await thesportsdb_limits.note_failure("a-secret-key", "limited")
    saved = await asyncio.to_thread(db.get_app_settings)
    assert "a-secret-key" not in str(saved)
    assert await thesportsdb_limits.current_pause(KEY) is None


@pytest.mark.asyncio
async def test_an_unreadable_saved_pause_is_ignored(clock):
    await asyncio.to_thread(db.save_app_settings, {"thesportsdb_pauses": "broken"})
    assert await _pause_seconds(clock) == 0
