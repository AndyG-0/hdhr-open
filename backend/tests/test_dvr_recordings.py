"""app.dvr.recordings answers failures with app.errors exceptions, not HTTP
ones, so callers outside app/api (the AI tools) can use it directly."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.dvr import recordings
from app.errors import NotFoundError, OperationFailedError, UpstreamError
from app.integrations import hdhomerun_client
from app.storage import db

pytestmark = pytest.mark.usefixtures("no_poster_search")

_SETTINGS = {"dvr_host": "192.168.1.9", "dvr_port": 50000}


@pytest.fixture
def official_dvr(monkeypatch):
    monkeypatch.setattr(recordings, "get_hdhomerun_settings_or_empty", AsyncMock(return_value=_SETTINGS))
    fetch = AsyncMock(return_value=[{"recording_id": "o1", "start": 5.0, "cmd_url": "http://dvr/cmd?id=o1"}])
    monkeypatch.setattr(hdhomerun_client, "fetch_dvr_recordings", fetch)
    return fetch


def _create_completed(rec_id: str) -> None:
    db.create_recording(
        {
            "id": rec_id,
            "title": "Local News",
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": 1.0,
            "end_ts": 2.0,
            "file_path": f"/nonexistent/{rec_id}.ts",
            "status": "completed",
            "image_url": "https://img.example.com/p.jpg",
        }
    )


@pytest.mark.asyncio
async def test_gather_merges_both_engines_newest_first_without_cmd_url(tmp_db, official_dvr):
    _create_completed("b1")

    result = await recordings.gather_recordings(search=None, limit=None, offset=0)

    assert [(r["recording_id"], r["provider"]) for r in result] == [("o1", "hdhomerun"), ("b1", "builtin")]
    assert "cmd_url" not in result[0]


@pytest.mark.asyncio
async def test_deleting_an_unknown_recording_is_not_found(tmp_db):
    with pytest.raises(NotFoundError):
        await recordings.delete_recording("nope")


@pytest.mark.asyncio
async def test_a_builtin_recording_whose_file_stays_is_an_operation_failure(tmp_db, monkeypatch):
    _create_completed("b1")
    monkeypatch.setattr(recordings.retention, "delete_local_recording", AsyncMock(return_value=False))

    with pytest.raises(OperationFailedError):
        await recordings.delete_recording("b1")


@pytest.mark.asyncio
async def test_an_official_dvr_failure_is_an_upstream_error(tmp_db, official_dvr, monkeypatch):
    monkeypatch.setattr(
        hdhomerun_client,
        "delete_dvr_recording",
        AsyncMock(side_effect=hdhomerun_client.HDHomeRunError("DVR said no")),
    )

    with pytest.raises(UpstreamError, match="DVR said no"):
        await recordings.delete_recording("o1")


@pytest.mark.asyncio
async def test_an_unreachable_official_dvr_is_an_upstream_error(tmp_db, official_dvr):
    official_dvr.side_effect = OSError("no route")

    with pytest.raises(UpstreamError, match="Could not reach official DVR"):
        await recordings.delete_recording("o1")


@pytest.mark.asyncio
async def test_one_loader_asks_the_official_dvr_once(tmp_db, official_dvr):
    load = recordings.official_recordings_loader()

    for _ in range(2):
        with pytest.raises(NotFoundError):
            await recordings.delete_recording("missing", load)

    assert official_dvr.await_count == 1
