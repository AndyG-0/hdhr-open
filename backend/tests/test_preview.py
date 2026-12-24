"""The preview stand-in tuner/guide (app.preview.fake_hdhomerun) and the preview seed (app.preview.seed)."""

from __future__ import annotations

import shutil
import threading
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock
from xml.etree import ElementTree

import pytest

from app.auth import verify_pin
from app.guide import xmltv as xmltv_guide
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun.base import HDHomeRunError
from app.preview import fake_hdhomerun, seed
from app.storage import db

NOW = datetime(2026, 12, 18, 15, 10, tzinfo=UTC)


def _programmes(text: str) -> list[ElementTree.Element]:
    return ElementTree.fromstring(text).findall("programme")


def test_generated_guide_covers_now_for_every_channel_and_is_deterministic():
    text = fake_hdhomerun.xmltv(NOW)
    assert text == fake_hdhomerun.xmltv(NOW)
    root = ElementTree.fromstring(text)
    assert set(xmltv_guide._parse_channels(root)) == {c["GuideNumber"] for c in fake_hdhomerun.CHANNELS}
    for channel in fake_hdhomerun.CHANNELS:
        on_now = [
            p
            for p in _programmes(text)
            if p.get("channel") == channel["GuideNumber"]
            and xmltv_guide._parse_xmltv_time(p.get("start"))
            <= NOW.timestamp()
            < xmltv_guide._parse_xmltv_time(p.get("stop"))
        ]
        assert len(on_now) == 1, channel


def test_generated_guide_spans_the_window_without_gaps():
    progs = [
        p for p in _programmes(fake_hdhomerun.xmltv(NOW, hours_back=3, hours_ahead=72)) if p.get("channel") == "5.1"
    ]
    times = [
        (xmltv_guide._parse_xmltv_time(p.get("start")), xmltv_guide._parse_xmltv_time(p.get("stop"))) for p in progs
    ]
    assert times[0][0] <= (NOW - timedelta(hours=3)).timestamp()
    assert times[-1][1] >= (NOW + timedelta(hours=72)).timestamp()
    assert all(a[1] == b[0] for a, b in zip(times, times[1:], strict=False))


def test_lineup_and_discover_point_at_the_stand_in():
    lineup = fake_hdhomerun.lineup()
    assert [c["GuideNumber"] for c in lineup] == [c["GuideNumber"] for c in fake_hdhomerun.CHANNELS]
    assert lineup[0]["URL"] == f"http://{fake_hdhomerun.PUBLIC_HOST}:5004/auto/v2.1"
    discover = fake_hdhomerun.discover()
    assert discover["TunerCount"] == fake_hdhomerun.TUNER_COUNT
    assert not discover["ModelNumber"].startswith("HDTC")  # no hardware transcoding to fake
    assert all(set(t) == {"Resource"} for t in fake_hdhomerun.status())  # idle


@pytest.fixture(autouse=True)
def _short_samples(monkeypatch):
    """Two-second sample recordings: the real lengths cost seconds of ffmpeg per seed run."""
    monkeypatch.setattr(seed, "SAMPLE_RECORDINGS", tuple((*r[:-1], 2) for r in seed.SAMPLE_RECORDINGS))


@pytest.fixture
def stand_in(monkeypatch):
    """The stand-in's API on a local port, with the seed pointed at it."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake_hdhomerun._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    monkeypatch.setattr(seed, "FAKE_TUNER", {"tuner_host": "127.0.0.1", "tuner_port": port})
    monkeypatch.setattr(seed, "FAKE_GUIDE_URL", f"http://127.0.0.1:{port}/xmltv.xml")
    yield port
    server.shutdown()
    server.server_close()


LIVE_PIN = "975310"


def _live_pin(secrets_dir: Path, pin: str = LIVE_PIN) -> None:
    (secrets_dir / seed.PIN_SECRET).write_text(pin + "\n")


def _pins_of_the_admin() -> tuple[bool, bool]:
    """Whether the seed's admin accepts (the public PIN, LIVE_PIN)."""
    (admin,) = [u for u in db.list_users() if u["name"] == seed.ADMIN_NAME]
    salted = (admin["pin_hash"], admin["pin_salt"], admin["pin_iterations"])
    return verify_pin(seed.ADMIN_PIN, *salted), verify_pin(LIVE_PIN, *salted)


async def test_demo_seed_sets_up_admin_tuner_channels_and_guide(tmp_db, stand_in, tmp_path):
    done = await seed.seed("demo", tmp_path)

    users = db.list_users()
    assert [(u["name"], u["role"]) for u in users] == [(seed.ADMIN_NAME, "admin")]
    assert db.get_network_integration("hdhomerun")["settings"]["tuner_host"] == "127.0.0.1"
    assert db.get_network_integration("xmltv")["settings"]["url"].endswith("/xmltv.xml")
    assert {c["channel_number"] for c in db.list_channels(True)} == {c["GuideNumber"] for c in fake_hdhomerun.CHANNELS}
    assert db.get_xmltv_guide_stats()  # the guide loaded
    assert db.get_app_settings()["poster_backfill_enabled"] == "false"
    assert db.get_network_integration("tmdb") is None and db.get_network_integration("ai") is None
    assert "guide: XMLTV loaded" in done

    # again: nothing duplicated
    await seed.seed("demo", tmp_path)
    assert len(db.list_users()) == 1
    assert len(db.list_channels(True)) == len(fake_hdhomerun.CHANNELS)


async def test_demo_ignores_secrets_even_if_present(tmp_db, stand_in, tmp_path):
    (tmp_path / "TMDB_API_KEY").write_text("tmdb-key\n")
    await seed.seed("demo", tmp_path)
    assert db.get_network_integration("tmdb") is None


async def test_demo_keeps_the_public_pin_even_with_a_pin_secret(tmp_db, stand_in, tmp_path):
    _live_pin(tmp_path)
    await seed.seed("demo", tmp_path)
    assert _pins_of_the_admin() == (True, False)


async def test_live_without_a_pin_secret_loads_no_credentials(tmp_db, stand_in, tmp_path, monkeypatch):
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    for name in ("AI_API_KEY", "SD_USERNAME", "SD_PASSWORD", "TMDB_API_KEY", "THESPORTSDB_API_KEY"):
        (tmp_path / name).write_text(f"{name.lower()}-value")
    (tmp_path / "HDHR_DVR_HOST").write_text("192.0.2.30")
    done = await seed.seed("live", tmp_path)

    assert _pins_of_the_admin() == (True, False)  # still signs in, with the public PIN
    for kind in ("ai", "schedules_direct", "tmdb", "thesportsdb"):
        assert db.get_network_integration(kind) is None, kind
    assert db.get_network_integration("hdhomerun")["settings"]["dvr_host"] == "192.0.2.30"  # not a credential
    assert any(line.startswith("credentials not loaded (AI_API_KEY, SD_PASSWORD") for line in done), done


async def test_live_moves_an_existing_admin_off_the_public_pin(tmp_db, stand_in, tmp_path, monkeypatch):
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    (tmp_path / "AI_API_KEY").write_text("ai-key")
    await seed.seed("live", tmp_path)  # made before the PIN secret existed
    (admin,) = db.list_users()
    db.create_session("signed-in-with-1234", admin["id"], "2026-01-01T00:00:00+00:00", "2099-01-01T00:00:00+00:00")
    assert db.get_network_integration("ai") is None

    _live_pin(tmp_path)
    await seed.seed("live", tmp_path)

    assert _pins_of_the_admin() == (False, True)
    assert db.get_session("signed-in-with-1234") is None  # signed out
    assert db.get_network_integration("ai")["settings"]["api_key"] == "ai-key"


async def test_live_loads_no_credentials_while_another_admin_has_the_public_pin(
    tmp_db, stand_in, tmp_path, monkeypatch
):
    from app.auth import hash_pin

    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    _live_pin(tmp_path)
    (tmp_path / "AI_API_KEY").write_text("ai-key")
    pin_hash, salt, iterations = hash_pin(seed.ADMIN_PIN)
    db.create_first_admin("someone", "Someone", None, pin_hash, salt, iterations, "2026-01-01T00:00:00+00:00")
    await seed.seed("live", tmp_path)
    assert db.get_network_integration("ai") is None


async def test_live_ignores_a_pin_secret_that_is_not_a_pin(tmp_db, stand_in, tmp_path, monkeypatch):
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    _live_pin(tmp_path, "12")
    (tmp_path / "AI_API_KEY").write_text("ai-key")
    done = await seed.seed("live", tmp_path)
    assert "PREVIEW_ADMIN_PIN: not 4-8 digits, ignored" in done
    assert _pins_of_the_admin()[0] is True
    assert db.get_network_integration("ai") is None


async def test_live_without_a_tuner_uses_the_stand_in_and_sets_keys(tmp_db, stand_in, tmp_path, monkeypatch):
    # live keeps poster lookups on (they'd use the real TMDB key on the server); not here
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    _live_pin(tmp_path)
    (tmp_path / "TMDB_API_KEY").write_text("tmdb-key\n")
    (tmp_path / "AI_API_KEY").write_text("ai-key")
    (tmp_path / "AI_PROVIDER").write_text("anthropic")
    done = await seed.seed("live", tmp_path)

    assert _pins_of_the_admin() == (False, True)
    assert "admin: created (Preview Admin, PIN from PREVIEW_ADMIN_PIN)" in done
    assert not any(LIVE_PIN in line for line in done)
    assert db.get_network_integration("tmdb")["settings"]["api_key"] == "tmdb-key"
    ai = db.get_network_integration("ai")["settings"]
    assert (ai["api_key"], ai["provider"], ai["enable_recording_tools"]) == ("ai-key", "anthropic", False)
    assert db.get_network_integration("hdhomerun")["settings"]["tuner_host"] == "127.0.0.1"
    assert "guide: XMLTV loaded" in done
    assert "poster_backfill_enabled" not in db.get_app_settings()  # live keeps the app's default (on)
    assert not any("tmdb-key" in line or "ai-key" in line for line in done)


async def test_live_with_a_real_tuner_keeps_the_apps_own_guide(tmp_db, tmp_path, monkeypatch):
    (tmp_path / "HDHR_TUNER_HOST").write_text("192.0.2.10")
    monkeypatch.setattr(hdhomerun_client, "fetch_lineup", AsyncMock(side_effect=HDHomeRunError("unreachable")))
    done = await seed.seed("live", tmp_path)

    settings = db.get_network_integration("hdhomerun")["settings"]
    assert (settings["tuner_host"], settings["tuner_port"]) == ("192.0.2.10", 80)
    assert db.get_network_integration("xmltv")["settings"]["url"] == ""
    assert any(line.startswith("channels: tuner not reachable") for line in done)


async def test_unknown_profile_is_refused(tmp_db, tmp_path):
    with pytest.raises(SystemExit):
        await seed.seed("prod", tmp_path)


def test_main_refuses_outside_a_preview(monkeypatch, capsys):
    monkeypatch.delenv("PREVIEW_PROFILE", raising=False)
    assert seed.main() == 2
    assert "only runs in a preview stack" in capsys.readouterr().err


async def test_rerun_keeps_settings_changed_in_the_app_and_applies_rotated_keys(
    tmp_db, stand_in, tmp_path, monkeypatch
):
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    _live_pin(tmp_path)
    (tmp_path / "TMDB_API_KEY").write_text("key-one")
    (tmp_path / "AI_API_KEY").write_text("ai-one")
    await seed.seed("live", tmp_path)

    # by hand, in the app: a different guide feed and AI model
    db.update_network_integration("xmltv", "XMLTV", {"url": "http://feeds.example/guide.xml"})
    db.update_network_integration("ai", "AI Assistant", {"model": "picked-in-the-app"})
    # on the server: the TMDB key is rotated
    (tmp_path / "TMDB_API_KEY").write_text("key-two")
    monkeypatch.setattr(xmltv_guide, "reload_xmltv_guide", AsyncMock(return_value={}))  # the hand-set feed isn't real
    done = await seed.seed("live", tmp_path)

    assert db.get_network_integration("tmdb")["settings"]["api_key"] == "key-two"
    assert db.get_network_integration("xmltv")["settings"]["url"] == "http://feeds.example/guide.xml"
    assert db.get_network_integration("ai")["settings"]["model"] == "picked-in-the-app"
    assert any(line == "kept, changed in the app: xmltv.url" for line in done), done
    memory = (tmp_db.parent / "preview-seed.json").read_text()
    assert "key-two" not in memory and "ai-one" not in memory  # fingerprints only


async def test_live_guide_feed_from_the_server_with_a_real_tuner(tmp_db, tmp_path, monkeypatch):
    (tmp_path / "HDHR_TUNER_HOST").write_text("192.0.2.10")
    (tmp_path / "XMLTV_URL").write_text("http://192.0.2.20:9999/guide.xml\n")
    monkeypatch.setattr(hdhomerun_client, "fetch_lineup", AsyncMock(return_value=fake_hdhomerun.lineup()[:0]))
    reload = AsyncMock(side_effect=xmltv_guide.XMLTVError("Could not fetch"))
    monkeypatch.setattr(xmltv_guide, "reload_xmltv_guide", reload)
    done = await seed.seed("live", tmp_path)

    assert db.get_network_integration("xmltv")["settings"]["url"] == "http://192.0.2.20:9999/guide.xml"
    reload.assert_awaited_once()
    assert "guide feed: XMLTV_URL" in done
    assert any(line.startswith("guide: XMLTV feed not loaded") for line in done), done
    assert not any("192.0.2" in line for line in done)


async def test_removing_the_tuner_key_goes_back_to_the_stand_in(tmp_db, stand_in, tmp_path, monkeypatch):
    (tmp_path / "HDHR_TUNER_HOST").write_text("192.0.2.10")
    real_fetch = hdhomerun_client.fetch_lineup
    monkeypatch.setattr(hdhomerun_client, "fetch_lineup", AsyncMock(side_effect=HDHomeRunError("unreachable")))
    await seed.seed("live", tmp_path)
    (tmp_path / "HDHR_TUNER_HOST").unlink()
    monkeypatch.setattr(hdhomerun_client, "fetch_lineup", real_fetch)
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    await seed.seed("live", tmp_path)
    assert db.get_network_integration("hdhomerun")["settings"]["tuner_host"] == "127.0.0.1"
    assert db.get_network_integration("xmltv")["settings"]["url"].endswith("/xmltv.xml")


def test_live_names_match_the_preview_contract():
    import tomllib
    from pathlib import Path

    contract = tomllib.loads((Path(__file__).resolve().parents[2] / ".preview" / "preview.toml").read_text())
    assert tuple(contract["secrets"]["backend"]) == seed.LIVE_NAMES
    assert f"PIN {seed.ADMIN_PIN}" in contract["login"]


def test_settings_file_only_names_what_the_app_knows():
    assert seed.settings_problems() == []
    bad = """
[app]
nope = 1
[integrations.tmdb]
api_key = "never in the repo"
[integrations.hdhomerun]
not_a_field = 1
[integrations.made_up]
x = 1
"""
    assert seed.settings_problems(bad) == [
        "[app] nope: not a Settings key",
        "[integrations.hdhomerun] not_a_field: no such field",
        "[integrations.made_up]: no such connection",
        "[integrations.tmdb] api_key: secret; it comes from the server",
    ]


def test_profile_settings_merge_and_format():
    app, integrations = seed.profile_settings(
        "demo",
        "[app]\na = true\nb = 5\n[integrations.ai]\ntemperature = 0.2\n[demo.app]\na = false\n"
        "[demo.integrations.ai]\nmodel = 'm'\n[live.app]\nc = 'x'\n",
    )
    assert app == {"a": "false", "b": "5"}
    assert integrations == {"ai": {"temperature": 0.2, "model": "m"}}


async def test_more_server_keys_and_discovery_on(tmp_db, stand_in, tmp_path, monkeypatch):
    monkeypatch.setattr(xmltv_guide, "resolve_poster_backfill_enabled", lambda: False)
    _live_pin(tmp_path)
    for name, value in {
        "HDHR_DVR_HOST": "192.0.2.30",
        "THESPORTSDB_API_KEY": "sportsdb-key-x",
        "SD_USERNAME": "sd-user-x",
        "SD_PASSWORD": "sd-pass-x",
    }.items():
        (tmp_path / name).write_text(value)
    done = await seed.seed("live", tmp_path)

    assert db.get_network_integration("hdhomerun")["settings"]["dvr_host"] == "192.0.2.30"
    assert db.get_network_integration("thesportsdb")["settings"]["api_key"] == "sportsdb-key-x"
    sd = db.get_network_integration("schedules_direct")["settings"]
    assert (sd["username"], sd["password"]) == ("sd-user-x", "sd-pass-x")
    assert db.get_app_settings()["discovery_enabled"] == "true"
    assert "schedules_direct: password, username set" in done
    assert not any(v in line for v in ("192.0.2.30", "sportsdb-key-x", "sd-user-x", "sd-pass-x") for line in done)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
async def test_sample_recordings_are_made_once_and_stay_deleted(tmp_db, stand_in, tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    await seed.seed("demo", secrets)
    recs = {r["id"]: r for r in db.list_completed_recordings()}
    assert set(recs) == {r[0] for r in seed.SAMPLE_RECORDINGS}
    one = recs["preview-sample-2"]
    assert one["video_codec"] == "mpeg2video" and 1 <= one["duration_seconds"] <= 3
    assert Path(one["file_path"]).stat().st_size == one["file_size_bytes"] > 0

    db.delete_recording("preview-sample-2")  # the user deletes one in the app
    done = await seed.seed("demo", secrets)
    assert "preview-sample-2" not in {r["id"] for r in db.list_completed_recordings()}
    assert "sample recordings: already there" in done


async def test_no_ffmpeg_means_no_samples_but_the_rest_works(tmp_db, stand_in, tmp_path, monkeypatch):
    monkeypatch.setattr(seed.shutil, "which", lambda name: None)
    done = await seed.seed("demo", tmp_path)
    assert db.list_completed_recordings() == []
    assert "guide: XMLTV loaded" in done
