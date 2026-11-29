from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import crypto
from app.api import network_settings as network_settings_api
from app.auth import get_current_user
from app.integrations import hdhomerun_client
from app.storage import db


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(network_settings_api.router)
    return app


@pytest.fixture
def admin_client():
    app = _app()
    app.dependency_overrides[get_current_user] = lambda: {"id": "admin", "role": "admin"}
    return TestClient(app)


@pytest.fixture
def member_client():
    app = _app()
    app.dependency_overrides[get_current_user] = lambda: {"id": "member", "role": "member"}
    return TestClient(app)


@pytest.fixture
def unauthenticated_client():
    return TestClient(_app())


# --- GET /api/network-settings ---------------------------------------------


def test_list_requires_login(unauthenticated_client, tmp_db):
    response = unauthenticated_client.get("/api/network-settings")
    assert response.status_code == 401


def test_list_masks_secrets(admin_client, tmp_db):
    db.save_network_integration(
        "schedules_direct", "schedules_direct", "Schedules Direct", {"username": "alice", "password": "secret"}
    )

    response = admin_client.get("/api/network-settings")

    assert response.status_code == 200
    row = next(r for r in response.json() if r["id"] == "schedules_direct")
    assert row["settings"]["username"] == "alice"
    assert row["settings"]["has_password"] is True
    assert "password" not in row["settings"]


def test_members_see_only_what_their_screens_use(member_client, tmp_db):
    db.save_network_integration(
        "hdhomerun",
        "hdhomerun",
        "HDHomeRun",
        {
            "tuner_host": "hdhr.local",
            "dvr_ssh_host": "nas.local",
            "dvr_ssh_username": "root",
            "dvr_ssh_key": "k",
            "custom_ffmpeg_args": "-x",
            "favorite_channels": ["4.1"],
            "playback_mode": "raw",
            "hwaccel": "software",
        },
    )
    db.save_network_integration("xmltv", "xmltv", "XMLTV", {"url": "http://user:pw@feed.local/epg.xml"})
    db.save_network_integration(
        "ai", "ai", "AI", {"api_key": "k", "model": "m", "base_url": "http://llm.local", "system_prompt_custom": "p"}
    )

    hdhomerun = {"favorite_channels": ["4.1"], "playback_mode": "raw", "hwaccel": "software"}
    assert member_client.get("/api/network-settings/hdhomerun").json()["settings"] == hdhomerun
    assert member_client.get("/api/network-settings/xmltv").json()["settings"] == {}
    assert member_client.get("/api/network-settings/ai").json()["settings"] == {"has_api_key": True, "model": "m"}
    rows = {r["id"]: r["settings"] for r in member_client.get("/api/network-settings").json()}
    assert rows == {"hdhomerun": hdhomerun, "xmltv": {}, "ai": {"has_api_key": True, "model": "m"}}


# --- GET /api/network-settings/{type} ---------------------------------------


def test_get_singleton_type_returns_defaults_when_unconfigured(admin_client, tmp_db):
    response = admin_client.get("/api/network-settings/xmltv")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "xmltv"
    assert body["settings"]["url"] == ""


def test_get_singleton_type_returns_stored_row(admin_client, tmp_db):
    db.save_network_integration(
        "hdhomerun",
        "hdhomerun",
        "HDHomeRun",
        {"tuner_host": "hdhr.local", "tuner_port": 80, "dvr_host": "", "dvr_port": 50000, "epg_url": ""},
    )

    response = admin_client.get("/api/network-settings/hdhomerun")

    assert response.status_code == 200
    assert response.json()["settings"]["tuner_host"] == "hdhr.local"


def test_get_unknown_type_returns_404(admin_client, tmp_db):
    response = admin_client.get("/api/network-settings/nope")
    assert response.status_code == 404


# --- PATCH /api/network-settings/{type} -------------------------------------


def test_patch_requires_login(unauthenticated_client, tmp_db):
    response = unauthenticated_client.patch("/api/network-settings/xmltv", json={"url": "http://example.com/epg.xml"})
    assert response.status_code == 401


def test_patch_rejects_member(member_client, tmp_db):
    response = member_client.patch("/api/network-settings/xmltv", json={"url": "http://example.com/epg.xml"})
    assert response.status_code == 403


def test_patch_unknown_type_returns_404(admin_client, tmp_db):
    response = admin_client.patch("/api/network-settings/nope", json={})
    assert response.status_code == 404


def test_patch_creates_row_from_defaults_when_none_exists(admin_client, tmp_db):
    response = admin_client.patch(
        "/api/network-settings/schedules_direct", json={"username": "alice", "password": "secret"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["settings"]["username"] == "alice"
    assert body["settings"]["has_password"] is True
    stored = db.get_network_integration("schedules_direct")
    assert stored["settings"]["password"] == "secret"


def test_patch_merges_onto_existing_row(admin_client, tmp_db):
    db.save_network_integration(
        "schedules_direct", "schedules_direct", "Schedules Direct", {"username": "old", "password": "secret"}
    )

    response = admin_client.patch("/api/network-settings/schedules_direct", json={"username": "new"})

    assert response.status_code == 200
    stored = db.get_network_integration("schedules_direct")
    assert stored["settings"]["username"] == "new"
    assert stored["settings"]["password"] == "secret"


def test_get_tmdb_returns_defaults_when_unconfigured(admin_client, tmp_db):
    response = admin_client.get("/api/network-settings/tmdb")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "tmdb"
    assert body["settings"] == {"has_api_key": False}


def test_patch_tmdb_stores_and_masks_api_key(admin_client, tmp_db):
    response = admin_client.patch("/api/network-settings/tmdb", json={"api_key": "shh-secret"})

    assert response.status_code == 200
    body = response.json()
    assert body["settings"] == {"has_api_key": True}
    stored = db.get_network_integration("tmdb")
    assert stored["settings"]["api_key"] == "shh-secret"


def test_get_ai_returns_defaults_when_unconfigured(admin_client, tmp_db):
    response = admin_client.get("/api/network-settings/ai")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "ai"
    assert body["settings"]["provider"] == "openai"
    assert body["settings"]["has_api_key"] is False
    assert body["settings"]["enable_recording_tools"] is False


def test_patch_ai_stores_and_masks_api_key(admin_client, tmp_db):
    response = admin_client.patch(
        "/api/network-settings/ai", json={"provider": "anthropic", "api_key": "shh-secret", "model": "claude-sonnet-5"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["settings"]["has_api_key"] is True
    assert "api_key" not in body["settings"]
    stored = db.get_network_integration("ai")
    assert stored["settings"]["api_key"] == "shh-secret"
    assert stored["settings"]["provider"] == "anthropic"


@pytest.mark.parametrize(
    ("type_", "payload"),
    [
        ("hdhomerun", {"made_up": 1}),
        ("hdhomerun", {"tuner_port": 70000}),
        ("hdhomerun", {"tuner_host": {"a": 1}}),
        ("hdhomerun", {"favorite_channels": "4.1"}),
        ("hdhomerun", {"max_bitrate_mbps": 0}),
        ("hdhomerun", {"dvr_ssh_host_key": "nas.local:22 ssh-ed25519 AAAA"}),
        ("schedules_direct", {"tuner_host": "x"}),
        ("xmltv", {"url": "file:///etc/passwd"}),
        ("ai", {"provider": "nope"}),
        ("ai", {"base_url": "ftp://x"}),
        ("ai", {"temperature": 9}),
    ],
)
def test_patch_rejects_anything_outside_the_schema(admin_client, tmp_db, type_, payload):
    assert admin_client.patch(f"/api/network-settings/{type_}", json=payload).status_code == 422
    assert db.get_network_integration(type_) is None


def test_patch_accepts_everything_the_clients_send(admin_client, tmp_db):
    payloads = {
        "hdhomerun": [
            {"tuner_host": "h", "tuner_port": None, "dvr_host": "", "dvr_port": 50000, "dvr_recordings_path": "/r"},
            {"dvr_ssh_enabled": True, "dvr_ssh_host": "n", "dvr_ssh_port": 22, "dvr_ssh_username": "u"},
            {"dvr_ssh_key": "k", "dvr_ssh_password": "p", "dvr_ssh_host_key": ""},
            {"playback_mode": "raw", "hwaccel": "vaapi", "custom_ffmpeg_args": "", "hwaccel_device": "/dev/dri/x"},
            {"ffmpeg_debug": True, "thumbnails_enabled": False, "max_bitrate_mbps": 8.5},
            {"favorite_channels": ["4.1"]},
        ],
        "xmltv": [{"url": ""}, {"url": "https://feed.local/epg.xml"}],
        "tmdb": [{}],
        "ai": [
            {"provider": "custom", "base_url": "http://llm.local/v1", "model": "m", "temperature": 0.7},
            {"temperature": None},
        ],
    }
    for type_, bodies in payloads.items():
        for body in bodies:
            response = admin_client.patch(f"/api/network-settings/{type_}", json=body)
            assert response.status_code == 200, (type_, body, response.json())
    assert db.get_network_integration("hdhomerun")["settings"]["favorite_channels"] == ["4.1"]


def test_patch_keeps_a_secret_it_cannot_decrypt(admin_client, tmp_db, tmp_path, monkeypatch):
    db.save_network_integration("tmdb", "tmdb", "TMDB", {"api_key": "secret"})
    with db._connect() as conn:
        before = conn.execute("SELECT settings FROM network_integrations WHERE id = 'tmdb'").fetchone()["settings"]

    def unreadable(value):
        raise crypto.DecryptionError("wrong key")

    monkeypatch.setattr("app.storage.db.settings.decrypt", unreadable)
    assert admin_client.patch("/api/network-settings/tmdb", json={}).status_code == 200

    with db._connect() as conn:
        after = conn.execute("SELECT settings FROM network_integrations WHERE id = 'tmdb'").fetchone()["settings"]
    assert after == before


# --- POST /api/network-settings/hdhomerun/test-{tuner,dvr}-connection -------


def test_hdhomerun_tuner_test_connection_requires_login(unauthenticated_client, tmp_db):
    response = unauthenticated_client.post("/api/network-settings/hdhomerun/test-tuner-connection", json={})
    assert response.status_code == 401


def test_hdhomerun_tuner_test_connection_requires_admin(member_client, tmp_db):
    response = member_client.post("/api/network-settings/hdhomerun/test-tuner-connection", json={})
    assert response.status_code == 403


def test_hdhomerun_tuner_test_connection_ok(admin_client, tmp_db, monkeypatch):
    db.save_network_integration(
        "hdhomerun",
        "hdhomerun",
        "HDHomeRun",
        {"tuner_host": "hdhr.local", "tuner_port": 80, "dvr_host": "", "dvr_port": 50000, "epg_url": ""},
    )

    async def fake(settings):
        assert settings["tuner_host"] == "hdhr.local"
        return "HDHomeRun FLEX"

    monkeypatch.setattr(hdhomerun_client, "test_tuner_connection", fake)

    response = admin_client.post("/api/network-settings/hdhomerun/test-tuner-connection", json={})

    assert response.json() == {"ok": True, "detail": "HDHomeRun FLEX", "error": None}


def test_hdhomerun_tuner_test_connection_reports_failure(admin_client, tmp_db, monkeypatch):
    async def fake(settings):
        raise hdhomerun_client.HDHomeRunError("unreachable")

    monkeypatch.setattr(hdhomerun_client, "test_tuner_connection", fake)

    response = admin_client.post("/api/network-settings/hdhomerun/test-tuner-connection", json={})

    assert response.status_code == 200
    assert response.json() == {"ok": False, "detail": None, "error": "unreachable"}


def test_hdhomerun_tuner_test_connection_uses_payload_override_onto_saved_settings(admin_client, tmp_db, monkeypatch):
    db.save_network_integration(
        "hdhomerun",
        "hdhomerun",
        "HDHomeRun",
        {"tuner_host": "old.local", "tuner_port": 80, "dvr_host": "", "dvr_port": 50000, "epg_url": ""},
    )
    captured: dict[str, object] = {}

    async def fake(settings):
        captured.update(settings)
        return "ok"

    monkeypatch.setattr(hdhomerun_client, "test_tuner_connection", fake)

    response = admin_client.post(
        "/api/network-settings/hdhomerun/test-tuner-connection", json={"tuner_host": "candidate.local"}
    )

    assert response.status_code == 200
    assert captured["tuner_host"] == "candidate.local"
    assert captured["tuner_port"] == 80


def test_hdhomerun_dvr_test_connection_requires_admin(member_client, tmp_db):
    response = member_client.post("/api/network-settings/hdhomerun/test-dvr-connection", json={})
    assert response.status_code == 403


def test_hdhomerun_dvr_test_connection_ok(admin_client, tmp_db, monkeypatch):
    async def fake(settings):
        return "DVR v1.2.3"

    monkeypatch.setattr(hdhomerun_client, "test_dvr_connection", fake)

    response = admin_client.post("/api/network-settings/hdhomerun/test-dvr-connection", json={})

    assert response.json() == {"ok": True, "detail": "DVR v1.2.3", "error": None}


def test_hdhomerun_dvr_test_connection_reports_failure(admin_client, tmp_db, monkeypatch):
    async def fake(settings):
        raise hdhomerun_client.HDHomeRunError("unreachable")

    monkeypatch.setattr(hdhomerun_client, "test_dvr_connection", fake)

    response = admin_client.post("/api/network-settings/hdhomerun/test-dvr-connection", json={})

    assert response.status_code == 200
    assert response.json() == {"ok": False, "detail": None, "error": "unreachable"}
