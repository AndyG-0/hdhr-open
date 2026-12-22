"""Removing commercials for good, and deleting kept originals after a while."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from collections import namedtuple
from pathlib import Path

import pytest

from app import media_probe
from app.dvr.builtin import comskip, file_locks
from app.dvr.media import commercial_cut, original_retention, trim
from app.errors import ConflictError, InvalidRequestError
from app.storage import db
from app.storage.db import save_app_settings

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
    path = tmp_path / "show.ts"
    path.write_bytes(b"o" * 1000)
    db.create_recording(
        {
            "id": "rec",
            "title": "Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WXYZ",
            "start_ts": 1000.0,
            "end_ts": 1100.0,
            "file_path": str(path),
            "file_size_bytes": 1000,
            "duration_seconds": 100.0,
            "status": "completed",
            "comskip_status": "done",
        }
    )
    path.with_suffix(".edl").write_text("20 30 0\n60 70 0\n")
    return path


@pytest.fixture
def fake_ffmpeg(monkeypatch):
    """Pieces and joins that write bytes, and a probe that matches 80 seconds."""
    cuts: list[tuple[float, float]] = []
    joined: list[str] = []

    async def cut(path, part, start, length):
        cuts.append((start, length))
        part.write_bytes(b"p" * 100)

    async def join(path, parts, tmp):
        joined.extend(part.name for part in parts)
        tmp.write_bytes(b"c" * 800)

    async def probe(url):
        return {**PROBE, "duration_seconds": 80.0} if Path(url).read_bytes().startswith(b"c") else PROBE

    monkeypatch.setattr(trim, "_cut", cut)
    monkeypatch.setattr(commercial_cut, "_join", join)
    monkeypatch.setattr(media_probe, "probe", probe)
    return cuts, joined


replaced: list[str] = []


async def _wait():
    async with asyncio.timeout(30):
        while "rec" in trim._running:
            await asyncio.sleep(0.01)


async def _run():
    replaced.clear()
    await commercial_cut.start("rec", replaced.append)
    assert (await trim.status("rec"))["operation"] == "remove_commercials"
    await _wait()


def _files(path):
    return sorted(p.name for p in path.parent.iterdir() if p.name.startswith("show"))


def _acknowledge(mode: str) -> None:
    save_app_settings({"commercial_cut_mode": mode, "commercial_cut_risk_acknowledged": "true"})


@pytest.mark.parametrize(
    "segments, expected",
    [
        ([], [(0.0, 100.0)]),
        ([{"start_seconds": 20, "end_seconds": 30}], [(0.0, 20.0), (30.0, 100.0)]),
        # Breaks at the very start and end, overlapping, and a sliver of show between two.
        (
            [
                {"start_seconds": 0, "end_seconds": 10},
                {"start_seconds": 40, "end_seconds": 50},
                {"start_seconds": 45, "end_seconds": 55},
                {"start_seconds": 55.5, "end_seconds": 60},
                {"start_seconds": 95, "end_seconds": 120},
            ],
            [(10.0, 40.0), (60.0, 95.0)],
        ),
    ],
)
def test_keep_ranges(segments, expected):
    assert commercial_cut.keep_ranges(segments, 100.0) == expected


@pytest.mark.parametrize(
    "mode, override, expected",
    [
        ("none", "always", False),
        ("all", "default", True),
        ("all", "never", False),
        ("per_rule", "default", False),
        ("per_rule", "always", True),
    ],
)
def test_resolve_commercial_cut_enabled(mode, override, expected):
    assert commercial_cut.resolve_commercial_cut_enabled(mode, override) is expected


async def test_removes_the_commercials_and_keeps_the_original(row, fake_ffmpeg):
    cuts, joined = fake_ffmpeg
    before = time.time()

    await _run()

    assert cuts == [(0.0, 20.0), (30.0, 30.0), (70.0, 30.0)]
    assert joined == ["show.ts.trimming.0.ts", "show.ts.trimming.1.ts", "show.ts.trimming.2.ts"]
    # The pieces are gone, the cutlist is kept with the original.
    assert _files(row) == ["show.edl.orig", "show.ts", "show.ts.orig"]
    assert row.read_bytes() == b"c" * 800
    saved = db.get_recording("rec")
    assert saved["comskip_status"] == "cut"
    assert saved["duration_seconds"] == 80.0
    assert saved["trim_original_created_at"] >= before
    assert replaced == ["rec"]
    status = await trim.status("rec")
    assert status["has_original"] is True
    assert status["has_commercials"] is False
    assert not file_locks.is_editing("rec")


async def test_restoring_puts_the_commercials_back(row, fake_ffmpeg):
    await _run()

    await trim.restore("rec", replaced.append)

    assert _files(row) == ["show.edl", "show.ts"]
    saved = db.get_recording("rec")
    assert saved["comskip_status"] == "done"
    assert saved["trim_original_path"] is None
    assert saved["trim_original_created_at"] is None
    assert (await trim.status("rec"))["has_commercials"] is True


async def test_refuses_while_an_original_is_kept(row, fake_ffmpeg):
    await _run()
    with pytest.raises(ConflictError):
        await commercial_cut.start("rec", replaced.append)
    assert not file_locks.is_editing("rec")


async def test_refuses_without_commercials(row, fake_ffmpeg):
    row.with_suffix(".edl").unlink()
    assert (await trim.status("rec"))["has_commercials"] is False
    with pytest.raises(ConflictError):
        await commercial_cut.start("rec", replaced.append)
    assert not file_locks.is_editing("rec")


async def test_refuses_when_it_would_cut_everything(row, fake_ffmpeg):
    row.with_suffix(".edl").write_text("0 98 0\n")
    with pytest.raises(InvalidRequestError):
        await commercial_cut.start("rec", replaced.append)


async def test_refuses_an_unfinished_recording(row, fake_ffmpeg):
    db.update_recording("rec", status="recording")
    with pytest.raises(ConflictError):
        await commercial_cut.start("rec", replaced.append)


async def test_a_join_that_comes_out_wrong_leaves_the_recording_alone(row, fake_ffmpeg, monkeypatch):
    async def probe(url):
        return {**PROBE, "duration_seconds": 30.0} if Path(url).read_bytes().startswith(b"c") else PROBE

    monkeypatch.setattr(media_probe, "probe", probe)

    await _run()

    assert _files(row) == ["show.edl", "show.ts"]
    assert row.read_bytes() == b"o" * 1000
    assert "wrong length" in (await trim.status("rec"))["error"]
    assert db.get_recording("rec")["comskip_status"] == "done"


async def test_leftover_pieces_are_removed_at_startup(row):
    piece = row.with_name("show.ts.trimming.0.ts")
    piece.write_bytes(b"p")
    assert piece in trim.leftover_paths(row)

    await trim.recover_on_startup()

    assert _files(row) == ["show.edl", "show.ts"]


async def test_the_sweep_cuts_after_detection_when_turned_on(row, fake_ffmpeg, monkeypatch):
    db.update_recording("rec", comskip_status=None)

    async def run_comskip(path):
        return True

    monkeypatch.setattr(comskip, "run_comskip", run_comskip)

    await comskip.run_comskip_sweep()
    assert db.get_recording("rec")["comskip_status"] == "done"

    db.update_recording("rec", comskip_status=None)
    _acknowledge("all")
    await comskip.run_comskip_sweep()
    assert db.get_recording("rec")["comskip_status"] == "cut"
    assert _files(row) == ["show.edl.orig", "show.ts", "show.ts.orig"]


async def test_per_rule_mode_only_cuts_rules_set_to_always(row, fake_ffmpeg, monkeypatch):
    _acknowledge("per_rule")
    await commercial_cut.cut_after_detection("rec")
    assert db.get_recording("rec")["comskip_status"] == "done"

    monkeypatch.setattr(db, "get_commercial_cut_override_for_recording", lambda recording_id: "always")
    await commercial_cut.cut_after_detection("rec")
    assert db.get_recording("rec")["comskip_status"] == "cut"


async def test_automatic_mode_is_off_without_the_acknowledgment(row, fake_ffmpeg):
    save_app_settings({"commercial_cut_mode": "all"})
    await commercial_cut.cut_after_detection("rec")
    assert db.get_recording("rec")["comskip_status"] == "done"


async def test_automatic_mode_skips_what_it_cannot_cut(row, fake_ffmpeg):
    _acknowledge("all")
    row.with_suffix(".edl").write_text("")
    await commercial_cut.cut_after_detection("rec")
    assert not file_locks.is_editing("rec")
    assert _files(row) == ["show.edl", "show.ts"]


def test_the_override_comes_from_the_rule(tmp_db):
    db.create_recording_rule(
        {"id": "rule", "provider": "builtin", "type": "series", "title": "Show", "commercial_cut_override": "never"}
    )
    with db._connect() as conn:
        conn.execute(
            "INSERT INTO scheduled_recordings (id, rule_id, title, channel_id, start_ts, end_ts, status) "
            "VALUES ('sched', 'rule', 'Show', '4.1', 0, 1, 'completed')"
        )
    db.create_recording(
        {
            "id": "ruled",
            "scheduled_recording_id": "sched",
            "title": "Show",
            "channel_id": "4.1",
            "channel_name_snapshot": "WXYZ",
            "start_ts": 0.0,
            "file_path": "/tmp/ruled.ts",
            "status": "completed",
        }
    )
    assert db.get_commercial_cut_override_for_recording("ruled") == "never"
    assert db.get_commercial_cut_override_for_recording("nope") == "default"


async def test_retention_keeps_originals_forever_by_default(row, fake_ffmpeg):
    await _run()
    db.update_recording("rec", trim_original_created_at=0.0)

    await original_retention.discard_expired_originals()

    assert (await trim.status("rec"))["has_original"] is True


async def test_retention_deletes_only_expired_originals(row, fake_ffmpeg):
    await _run()
    save_app_settings({"recording_original_retention_days": "7"})
    created_at = time.time() - 6 * 86400
    db.update_recording("rec", trim_original_created_at=created_at)

    status = await trim.status("rec")
    assert status["original_kept_until"] == pytest.approx(created_at + 7 * 86400)
    await original_retention.discard_expired_originals()
    assert (await trim.status("rec"))["has_original"] is True

    db.update_recording("rec", trim_original_created_at=time.time() - 8 * 86400)
    await original_retention.discard_expired_originals()

    assert _files(row) == ["show.ts"]
    saved = db.get_recording("rec")
    assert saved["trim_original_path"] is None
    assert saved["trim_original_created_at"] is None
    assert saved["comskip_status"] == "cut"


async def test_retention_forgets_an_original_already_gone(row, fake_ffmpeg):
    await _run()
    save_app_settings({"recording_original_retention_days": "1"})
    db.update_recording("rec", trim_original_created_at=0.0)
    row.with_name("show.ts.orig").unlink()

    await original_retention.discard_expired_originals()

    assert db.get_recording("rec")["trim_original_path"] is None


async def test_retention_leaves_a_recording_being_changed(row, fake_ffmpeg):
    await _run()
    save_app_settings({"recording_original_retention_days": "1"})
    db.update_recording("rec", trim_original_created_at=0.0)
    file_locks.start_edit("rec")

    await original_retention.discard_expired_originals()

    assert db.get_recording("rec")["trim_original_path"] is not None


def test_api(row, fake_ffmpeg):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import dvr as dvr_api
    from app.api._errors import install_error_handlers
    from app.auth import get_current_user

    app = FastAPI()
    install_error_handlers(app)
    app.include_router(dvr_api.router)
    url = "/api/dvr/recordings/rec/remove-commercials"
    with TestClient(app) as anonymous:
        assert anonymous.post(url, json={"acknowledge_risk": True}).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: {"id": "u", "role": "member"}
    with TestClient(app) as client:
        assert client.get("/api/dvr/recordings/rec/trim").json()["has_commercials"] is True
        assert client.post(url, json={}).status_code == 400
        assert client.post(url, json={"acknowledge_risk": False}).status_code == 400
        assert client.post(url, json={"acknowledge_risk": True, "extra": 1}).status_code == 422
        assert client.post(url, json={"acknowledge_risk": True}).status_code == 202
        deadline = time.monotonic() + 10
        while client.get("/api/dvr/recordings/rec/trim").json()["state"] == "running":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert client.get("/api/dvr/recordings/rec/trim").json()["has_original"] is True
        assert client.post(url, json={"acknowledge_risk": True}).status_code == 409


@needs_ffmpeg
async def test_with_a_real_file(row):
    subprocess.run(
        # Two audio tracks, starting late like a broadcast does.
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=60"]
        + ["-f", "lavfi", "-i", "sine=d=60", "-map", "0", "-map", "1", "-map", "1", "-c:v", "mpeg2video", "-g", "5"]
        + ["-c:a", "ac3", "-output_ts_offset", "50000", "-f", "mpegts", str(row)],
        check=True,
    )
    row.with_suffix(".edl").write_text("10 20 0\n40 45 0\n")

    await _run()

    assert (await trim.status("rec"))["error"] is None
    after = await media_probe.probe(str(row))
    assert after is not None
    assert after["duration_seconds"] == pytest.approx(45, abs=2)
    assert len(after["audio"]) == 2
    assert _files(row) == ["show.edl.orig", "show.ts", "show.ts.orig"]
