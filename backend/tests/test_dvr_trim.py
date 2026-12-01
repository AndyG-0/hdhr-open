"""Trimming recordings: generated samples and a temporary database only."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from collections import namedtuple

import pytest

from app import media_probe
from app.config import HDHOMERUN_MEDIA_CACHE_DIR
from app.dvr.builtin import comskip, file_locks, retention
from app.dvr.media import thumbnails, trim
from app.errors import ConflictError, InvalidRequestError, NotFoundError
from app.storage import db

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

GB = 1024**3
Usage = namedtuple("Usage", "total used free")
PROBE = {"duration_seconds": 100.0, "video": {"codec": "h264"}, "audio": [{"codec": "aac"}], "has_captions": False}


@pytest.fixture(autouse=True)
def _reset(tmp_db):
    for state in (trim._running, trim._errors, file_locks._editing, file_locks._scanning):
        state.clear()


@pytest.fixture(autouse=True)
def plenty_of_space(monkeypatch):
    monkeypatch.setattr(trim.shutil, "disk_usage", lambda path: Usage(100 * GB, 0, 100 * GB))


@pytest.fixture
def row(tmp_path):
    path = tmp_path / "game.ts"
    path.write_bytes(b"o" * 1000)
    db.create_recording(
        {
            "id": "rec",
            "title": "Game",
            "channel_id": "4.1",
            "channel_name_snapshot": "WXYZ",
            "start_ts": 1000.0,
            "end_ts": 1100.0,
            "file_path": str(path),
            "file_size_bytes": 1000,
            "duration_seconds": 100.0,
            "status": "completed",
        }
    )
    return path


@pytest.fixture
def fake_cut(monkeypatch):
    """A cut that writes 500 bytes, and probes to match."""
    probes = {"after": {**PROBE, "duration_seconds": 50.0}}

    async def cut(path, tmp, start, length):
        tmp.write_bytes(b"t" * 500)

    async def probe(url):
        from pathlib import Path

        return probes["after"] if Path(url).read_bytes().startswith(b"t") else PROBE

    monkeypatch.setattr(trim, "_cut", cut)
    monkeypatch.setattr(media_probe, "probe", probe)
    return probes


replaced: list[str] = []


async def _run(start=10.0, end=60.0):
    replaced.clear()
    await trim.start("rec", start, end, replaced.append)
    async with asyncio.timeout(30):
        while "rec" in trim._running:
            await asyncio.sleep(0.01)


def _files(path):
    return sorted(p.name for p in path.parent.iterdir() if p.name.startswith("game"))


async def test_trim_replaces_the_file_and_keeps_the_original(row, fake_cut):
    row.with_suffix(".edl").write_text("1 2 0")
    db.update_recording("rec", comskip_status="done", comskip_attempts=2)
    stale = HDHOMERUN_MEDIA_CACHE_DIR / "rec.thumbs.vtt"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("old")

    await _run()

    assert _files(row) == ["game.edl.orig", "game.ts", "game.ts.orig"]
    assert row.read_bytes() == b"t" * 500
    saved = db.get_recording("rec")
    assert saved["file_size_bytes"] == 500
    assert saved["duration_seconds"] == 50.0
    assert saved["comskip_status"] is None
    assert saved["comskip_attempts"] == 0
    assert replaced == ["rec"]
    assert not stale.exists()
    status = await trim.status("rec")
    assert status["state"] == "idle"
    assert status["has_original"] is True
    assert status["original_size_bytes"] == 1000
    assert not file_locks.is_editing("rec")


async def test_restore(row, fake_cut):
    row.with_suffix(".edl").write_text("1 2 0")
    await _run()
    row.with_suffix(".edl").write_text("from the trimmed file")

    await trim.restore("rec", replaced.append)

    assert _files(row) == ["game.edl", "game.ts"]
    assert row.read_bytes() == b"o" * 1000
    assert row.with_suffix(".edl").read_text() == "1 2 0"
    saved = db.get_recording("rec")
    assert saved["file_size_bytes"] == 1000
    assert saved["duration_seconds"] == 100.0
    assert saved["comskip_status"] == "done"
    assert saved["trim_original_path"] is None
    assert replaced == ["rec", "rec"]


async def test_restore_drops_markers_made_from_the_trimmed_file(row, fake_cut):
    await _run()
    row.with_suffix(".edl").write_text("from the trimmed file")
    await trim.restore("rec", replaced.append)
    assert _files(row) == ["game.ts"]
    assert db.get_recording("rec")["comskip_status"] is None


async def test_discard(row, fake_cut):
    row.with_suffix(".edl").write_text("1 2 0")
    db.update_recording("rec", game_final_ts=1001.0)
    await _run()
    await trim.discard("rec")
    assert _files(row) == ["game.ts"]
    saved = db.get_recording("rec")
    assert saved["trim_original_path"] is None
    assert saved["game_final_ts"] is None
    with pytest.raises(NotFoundError):
        await trim.restore("rec", replaced.append)


async def test_a_second_trim_needs_the_first_settled(row, fake_cut):
    await _run()
    with pytest.raises(ConflictError):
        await trim.start("rec", 10, 60, replaced.append)
    await trim.discard("rec")
    await _run()
    assert (await trim.status("rec"))["error"] is None


async def test_deleting_removes_the_original_too(row, fake_cut):
    row.with_suffix(".edl").write_text("1 2 0")
    await _run()
    assert await retention.delete_local_recording("rec") is True
    assert _files(row) == []


@pytest.mark.parametrize(
    "after",
    [
        None,
        {**PROBE, "duration_seconds": 10.0},
        {**PROBE, "duration_seconds": 100.0},
        {**PROBE, "duration_seconds": 50.0, "video": None},
        {**PROBE, "duration_seconds": 50.0, "audio": []},
    ],
)
async def test_a_bad_cut_leaves_the_recording_alone(row, fake_cut, after):
    fake_cut["after"] = after
    await _run()
    assert _files(row) == ["game.ts"]
    assert row.read_bytes() == b"o" * 1000
    saved = db.get_recording("rec")
    assert saved["trim_original_path"] is None
    assert saved["duration_seconds"] == 100.0
    assert replaced == []
    status = await trim.status("rec")
    assert status["state"] == "failed"
    assert status["error"]
    assert not file_locks.is_editing("rec")


@needs_ffmpeg
async def test_a_failing_ffmpeg_leaves_the_recording_alone(row, monkeypatch):
    async def probe(url):
        return PROBE

    monkeypatch.setattr(media_probe, "probe", probe)
    await _run()
    assert _files(row) == ["game.ts"]
    assert (await trim.status("rec"))["error"] == "The recording could not be cut"


@pytest.mark.parametrize("failing", ["rename", "update"])
async def test_a_failed_swap_is_rolled_back(row, fake_cut, monkeypatch, failing):
    row.with_suffix(".edl").write_text("1 2 0")
    if failing == "rename":
        real_rename = type(row).rename

        def rename(self, target):
            if self.name.endswith(".trimming"):
                raise OSError("no")
            return real_rename(self, target)

        monkeypatch.setattr(type(row), "rename", rename)
    else:
        real_update = db.update_recording

        def update(recording_id, **fields):
            if "media_info" in fields:
                raise RuntimeError("no")
            real_update(recording_id, **fields)

        monkeypatch.setattr(db, "update_recording", update)

    await _run()

    assert _files(row) == ["game.edl", "game.ts"]
    assert row.read_bytes() == b"o" * 1000
    assert db.get_recording("rec")["trim_original_path"] is None
    assert (await trim.status("rec"))["state"] == "failed"


async def test_low_disk_space_is_refused(row, fake_cut, monkeypatch):
    # Enough for the file, but not for the disk safeguard's reserve as well.
    monkeypatch.setattr(
        trim.shutil, "disk_usage", lambda path: Usage(GB, 0, retention.DEFAULT_MIN_FREE_SPACE_BYTES + 100)
    )
    with pytest.raises(trim.NotEnoughSpaceError):
        await trim.start("rec", 10, 60, replaced.append)
    assert not file_locks.is_editing("rec")


@pytest.mark.parametrize("start,end", [(60, 60), (60, 10), (0, 100), (0, 9999), (-5, 50), (50, float("nan"))])
async def test_invalid_times_are_refused(row, fake_cut, start, end):
    with pytest.raises(InvalidRequestError):
        await trim.start("rec", start, end, replaced.append)
    assert not file_locks.is_editing("rec")


async def test_what_can_not_be_trimmed(row, fake_cut, monkeypatch):
    with pytest.raises(NotFoundError):
        await trim.start("other", 10, 60, replaced.append)

    with file_locks.scan("rec"), pytest.raises(ConflictError, match="Commercial"):
        await trim.start("rec", 10, 60, replaced.append)

    file_locks.start_edit("rec")
    with pytest.raises(ConflictError, match="already"):
        await trim.start("rec", 10, 60, replaced.append)
    file_locks.end_edit("rec")

    monkeypatch.setattr(retention, "is_being_written", lambda row: True)
    with pytest.raises(ConflictError, match="finished"):
        await trim.start("rec", 10, 60, replaced.append)


async def test_a_recording_being_trimmed_is_neither_deleted_nor_scanned(row, fake_cut, monkeypatch):
    ran = []

    async def run_comskip(path):
        ran.append(path)
        return True

    monkeypatch.setattr(comskip, "run_comskip", run_comskip)
    monkeypatch.setattr(comskip, "effective_settings", lambda: {"comskip_mode": "comskip"})
    file_locks.start_edit("rec")
    assert await retention.delete_local_recording("rec") is False
    await comskip.run_comskip_sweep()
    assert ran == []
    assert row.exists()
    file_locks.end_edit("rec")
    await comskip.run_comskip_sweep()
    assert ran == [row]


async def test_suggested_end(row):
    assert (await trim.status("rec"))["suggested_end_seconds"] is None
    db.update_recording("rec", duration_seconds=5000.0, game_final_ts=3000.0)
    assert (await trim.status("rec"))["suggested_end_seconds"] == 2000 + trim.SUGGESTED_END_PADDING_SECONDS
    # Nothing to cut.
    db.update_recording("rec", duration_seconds=2100.0)
    assert (await trim.status("rec"))["suggested_end_seconds"] is None


class TestRestart:
    async def test_while_cutting(self, row, fake_cut):
        trim._tmp_path(row).write_bytes(b"t")
        await trim.recover_on_startup()
        assert _files(row) == ["game.ts"]

    async def test_before_the_first_rename(self, row, fake_cut):
        db.update_recording("rec", trim_original_path=str(trim._original_path(row)))
        trim._tmp_path(row).write_bytes(b"t" * 500)
        await trim.recover_on_startup()
        assert _files(row) == ["game.ts"]
        assert db.get_recording("rec")["trim_original_path"] is None

    async def test_between_the_renames(self, row, fake_cut):
        db.update_recording("rec", trim_original_path=str(trim._original_path(row)))
        row.rename(trim._original_path(row))
        trim._original_edl_path(row).write_text("1 2 0")
        trim._tmp_path(row).write_bytes(b"t" * 500)
        await trim.recover_on_startup()
        assert _files(row) == ["game.edl", "game.ts"]
        assert row.read_bytes() == b"o" * 1000
        assert db.get_recording("rec")["trim_original_path"] is None

    async def test_before_the_row_was_updated(self, row, fake_cut):
        db.update_recording("rec", trim_original_path=str(trim._original_path(row)))
        row.rename(trim._original_path(row))
        row.write_bytes(b"t" * 500)
        await trim.recover_on_startup()
        assert _files(row) == ["game.ts", "game.ts.orig"]
        assert db.get_recording("rec")["duration_seconds"] == 50.0

    async def test_while_restoring(self, row, fake_cut):
        row.with_suffix(".edl").write_text("1 2 0")
        await _run()
        trim._original_path(row).replace(row)
        await trim.recover_on_startup()
        assert _files(row) == ["game.edl", "game.ts"]
        assert db.get_recording("rec")["duration_seconds"] == 100.0
        assert db.get_recording("rec")["trim_original_path"] is None

    async def test_a_kept_original_is_left_alone(self, row, fake_cut):
        await _run()
        await trim.recover_on_startup()
        assert _files(row) == ["game.ts", "game.ts.orig"]
        assert (await trim.status("rec"))["has_original"] is True


@pytest.mark.parametrize("kind", ["sprite", "poster"])
async def test_images_made_from_a_file_since_replaced_are_dropped(row, monkeypatch, kind):
    async def run_ffmpeg(argv, **kwargs):
        from pathlib import Path

        Path(argv[-1]).write_bytes(b"image")
        new = row.with_name("new")
        new.write_bytes(b"t" * 500)
        new.replace(row)
        return True

    monkeypatch.setattr(thumbnails, "_run_ffmpeg", run_ffmpeg)
    if kind == "sprite":
        result = await thumbnails.generate_thumbnail_sprite(str(row), "rec", 100.0)
    else:
        result = await thumbnails.generate_poster(str(row), "rec")
    assert result is None
    assert list(HDHOMERUN_MEDIA_CACHE_DIR.glob("rec.*")) == []


async def test_a_trim_that_worked_is_not_reported_as_failed(row, fake_cut, monkeypatch):
    def clean(recording_id):
        raise OSError("no")

    monkeypatch.setattr(retention, "_clean_media_cache", clean)
    await _run()
    status = await trim.status("rec")
    assert status["state"] == "idle"
    assert status["has_original"] is True


@needs_ffmpeg
async def test_with_a_real_file(row, monkeypatch):
    subprocess.run(
        # Two audio tracks, starting late like a broadcast does.
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=60"]
        + ["-f", "lavfi", "-i", "sine=d=60", "-map", "0", "-map", "1", "-map", "1", "-c:v", "mpeg2video", "-g", "5"]
        + ["-c:a", "ac3", "-output_ts_offset", "50000", "-f", "mpegts", str(row)],
        check=True,
    )
    await _run(20.0, 50.0)
    assert (await trim.status("rec"))["error"] is None
    after = await media_probe.probe(str(row))
    assert after is not None
    assert after["duration_seconds"] == pytest.approx(30, abs=2)
    assert len(after["audio"]) == 2


def test_api(row, fake_cut, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import dvr as dvr_api
    from app.api._errors import install_error_handlers
    from app.auth import get_current_user

    app = FastAPI()
    install_error_handlers(app)
    app.include_router(dvr_api.router)
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/dvr/recordings/rec/trim").status_code == 401
        assert anonymous.post("/api/dvr/recordings/rec/trim/discard").status_code == 401
        assert (
            anonymous.post("/api/dvr/recordings/rec/trim", json={"start_seconds": 1, "end_seconds": 60}).status_code
            == 401
        )
    app.dependency_overrides[get_current_user] = lambda: {"id": "u", "role": "member"}
    url = "/api/dvr/recordings/rec/trim"
    with TestClient(app) as client:
        assert client.get("/api/dvr/recordings/nope/trim").status_code == 404
        assert client.post(url, json={"start_seconds": -1, "end_seconds": 60}).status_code == 422
        assert client.post(url, json={"start_seconds": 60, "end_seconds": 10}).status_code == 400
        assert client.post(url, json={"start_seconds": 10, "end_seconds": 60}).status_code == 202
        deadline = time.monotonic() + 10
        while client.get(url).json()["state"] == "running" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert client.get(url).json()["has_original"] is True
        assert client.post(f"{url}/restore").json()["has_original"] is False
        assert client.post(f"{url}/discard").status_code == 404
        file_locks.start_edit("rec")
        assert client.delete("/api/dvr/recordings/rec").status_code == 409
