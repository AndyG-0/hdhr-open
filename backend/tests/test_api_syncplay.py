from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import config
from app.api import syncplay
from app.api.syncplay import hub
from app.main import app
from app.storage import db


def _login(client: TestClient, name: str) -> dict:
    user = {"id": name.lower(), "name": name}
    db.create_user(user["id"], name, None, None, None, None, "2026-01-01T00:00:00Z")
    client.post(f"/api/users/{user['id']}/login", json={})
    return user


def test_syncplay_rest_room_crud(tmp_db):
    hub.rooms.clear()
    with TestClient(app) as client:
        payload = {
            "content": {
                "type": "channel",
                "id": "5.1",
                "title": "NBC News",
                "channel_number": "5.1",
                "play_url": "http://example.com/stream",
            }
        }

        # Unauthenticated callers are rejected.
        assert client.post("/api/syncplay/rooms", json=payload).status_code == 401
        assert client.get("/api/syncplay/rooms").status_code == 401

        _login(client, "Alice")

        # Create room
        res = client.post("/api/syncplay/rooms", json=payload)
        assert res.status_code == 200
        data = res.json()
        room_code = data["room_code"]
        assert len(room_code) == 6
        assert data["room"]["content"]["title"] == "NBC News"
        assert data["room"]["content"]["channel_number"] == "5.1"

        # Get room
        get_res = client.get(f"/api/syncplay/rooms/{room_code}")
        assert get_res.status_code == 200
        assert get_res.json()["room_code"] == room_code

        # List rooms
        list_res = client.get("/api/syncplay/rooms")
        assert list_res.status_code == 200
        rooms = list_res.json()
        assert any(r["room_code"] == room_code for r in rooms)

        # 404 for invalid room
        res_404 = client.get("/api/syncplay/rooms/NONEXIST")
        assert res_404.status_code == 404


def test_syncplay_websocket_rejects_unauthenticated(tmp_db):
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "Alice")
        res = client.post(
            "/api/syncplay/rooms",
            json={"content": {"type": "channel", "id": "5.1", "title": "NBC News"}},
        )
        room_code = res.json()["room_code"]
        client.post("/api/users/logout")

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/syncplay/ws/{room_code}"):
                pass
        assert exc_info.value.code == 4401


def test_syncplay_websocket_reads_a_custom_session_cookie_name(tmp_db, monkeypatch):
    monkeypatch.setattr(config.settings, "session_cookie_name", "hdhropen_session_pr42")
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "Alice")
        assert "hdhropen_session_pr42" in client.cookies
        res = client.post(
            "/api/syncplay/rooms",
            json={"content": {"type": "channel", "id": "5.1", "title": "NBC News"}},
        )
        room_code = res.json()["room_code"]

        with client.websocket_connect(f"/api/syncplay/ws/{room_code}") as ws:
            assert ws.receive_json()["type"] == "room_state"


def test_syncplay_websocket_rejects_an_expired_session_cookie(tmp_db):
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "Alice")
        room_code = _create_room(client)

        # Expired rows stay in the table until the next login sweeps them.
        db.create_session("stale-cookie", "alice", "2020-01-01T00:00:00+00:00", "2020-04-01T00:00:00+00:00")
        client.cookies.clear()
        client.cookies.set(config.settings.session_cookie_name, "stale-cookie")

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/syncplay/ws/{room_code}"):
                pass
        assert exc_info.value.code == 4401


def test_syncplay_websocket_rejects_a_foreign_origin(tmp_db, monkeypatch):
    monkeypatch.setattr(config.settings, "cors_origin", "http://tv.local:3000")
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "Alice")
        room_code = _create_room(client)

        # Same host, other port: SameSite=Lax still sends the cookie, so Origin is the guard.
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/syncplay/ws/{room_code}", headers={"Origin": "http://tv.local:8080"}):
                pass
        assert exc_info.value.code == 4403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://tv.local:3000"},  # configured frontend origin (CORS_ORIGIN)
        {"Origin": "http://testserver"},  # the backend's own origin
        {},  # native client: no Origin at all
    ],
)
def test_syncplay_websocket_accepts_allowed_origins(tmp_db, monkeypatch, headers):
    monkeypatch.setattr(config.settings, "cors_origin", "http://tv.local:3000/")
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "Alice")
        room_code = _create_room(client)

        with client.websocket_connect(f"/api/syncplay/ws/{room_code}", headers=headers) as ws:
            assert ws.receive_json()["type"] == "room_state"


def test_syncplay_websocket_flow(tmp_db):
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "Alice")

        # Create a room
        res = client.post(
            "/api/syncplay/rooms",
            json={
                "content": {
                    "type": "recording",
                    "id": "rec_123",
                    "title": "Documentary",
                }
            },
        )
        room_code = res.json()["room_code"]

        peer_client = TestClient(app)
        # Same event loop as the first client: the room is shared between them.
        peer_client.portal = client.portal
        _login(peer_client, "Bob")

        # Connect Host via WebSocket
        with client.websocket_connect(f"/api/syncplay/ws/{room_code}") as ws_host:
            host_state = ws_host.receive_json()
            assert host_state["type"] == "room_state"
            assert host_state["room"]["room_code"] == room_code
            host_session_id = host_state["your_session_id"]
            assert host_state["room"]["host_session_id"] == host_session_id

            # Connect Peer via WebSocket
            with peer_client.websocket_connect(f"/api/syncplay/ws/{room_code}") as ws_peer:
                peer_state = ws_peer.receive_json()
                assert peer_state["type"] == "room_state"
                peer_session_id = peer_state["your_session_id"]

                # Host receives participant_joined
                joined_event = ws_host.receive_json()
                assert joined_event["type"] == "participant_joined"
                assert joined_event["participant"]["user_name"] == "Bob"

                # Peer sends ping
                ws_peer.send_json({"type": "ping", "client_time": 1234.5})
                pong_event = ws_peer.receive_json()
                assert pong_event["type"] == "pong"
                assert pong_event["client_time"] == 1234.5

                # Host issues play
                ws_host.send_json({"type": "play", "position": 10.5, "playback_rate": 1.0})
                host_play = ws_host.receive_json()
                peer_play = ws_peer.receive_json()
                assert host_play["type"] == "playback_update"
                assert host_play["action"] == "play"
                assert host_play["position"] == 10.5
                assert peer_play["type"] == "playback_update"
                assert peer_play["action"] == "play"
                assert peer_play["position"] == 10.5

                # Peer issues pause
                ws_peer.send_json({"type": "pause", "position": 25.0})
                host_pause = ws_host.receive_json()
                peer_pause = ws_peer.receive_json()
                assert host_pause["type"] == "playback_update"
                assert host_pause["action"] == "pause"
                assert host_pause["position"] == 25.0
                assert peer_pause["position"] == 25.0

                # Host issues seek
                ws_host.send_json({"type": "seek", "position": 100.0})
                host_seek = ws_host.receive_json()
                peer_seek = ws_peer.receive_json()
                assert host_seek["action"] == "seek"
                assert host_seek["position"] == 100.0
                assert peer_seek["position"] == 100.0

                # Peer sends progress
                ws_peer.send_json({"type": "progress", "position": 100.0, "is_ready": True, "ping_ms": 15.0})
                peer_updated = ws_host.receive_json()
                assert peer_updated["type"] == "participant_updated"
                assert peer_updated["participant"]["session_id"] == peer_session_id
                assert peer_updated["participant"]["ping_ms"] == 15.0

                # Host changes content
                ws_host.send_json(
                    {
                        "type": "change_content",
                        "content": {
                            "type": "channel",
                            "id": "7.1",
                            "title": "ABC World News",
                            "channel_number": "7.1",
                        },
                    }
                )
                host_content = ws_host.receive_json()
                peer_content = ws_peer.receive_json()
                assert host_content["type"] == "content_changed"
                assert host_content["content"]["title"] == "ABC World News"
                assert peer_content["content"]["title"] == "ABC World News"

            # Peer leaves, host gets participant_left
            left_event = ws_host.receive_json()
            assert left_event["type"] == "participant_left"
            assert left_event["session_id"] == peer_session_id


def test_syncplay_host_election_on_disconnect(tmp_db):
    hub.rooms.clear()
    with TestClient(app) as client:
        _login(client, "HostAlice")
        res = client.post(
            "/api/syncplay/rooms",
            json={
                "content": {
                    "type": "channel",
                    "id": "2.1",
                    "title": "CBS",
                }
            },
        )
        room_code = res.json()["room_code"]

        peer_client = TestClient(app)
        # Same event loop as the first client: the room is shared between them.
        peer_client.portal = client.portal
        _login(peer_client, "PeerBob")

        with client.websocket_connect(f"/api/syncplay/ws/{room_code}") as ws_host:
            ws_host.receive_json()

            with peer_client.websocket_connect(f"/api/syncplay/ws/{room_code}") as ws_peer:
                peer_state = ws_peer.receive_json()
                peer_session_id = peer_state["your_session_id"]
                ws_host.receive_json()  # participant_joined

                # Host transfers host to PeerBob
                ws_host.send_json({"type": "transfer_host", "target_session_id": peer_session_id})
                host_change_host = ws_host.receive_json()
                peer_change_host = ws_peer.receive_json()
                assert host_change_host["type"] == "host_changed"
                assert host_change_host["new_host_session_id"] == peer_session_id
                assert peer_change_host["new_host_session_id"] == peer_session_id


def _create_room(client: TestClient, **content) -> str:
    body = {"content": {"type": "channel", "id": "5.1", "title": "NBC", **content}}
    return client.post("/api/syncplay/rooms", json=body).json()["room_code"]


def test_room_codes_come_from_the_secure_generator(monkeypatch):
    monkeypatch.setattr(syncplay.secrets, "choice", lambda chars: "Z")
    assert syncplay._generate_room_code() == "ZZZZZZ"


async def test_a_room_nobody_joins_is_reaped(monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    room = await hub.create_room(syncplay.SyncPlayContent(type="channel", id="5.1"))
    assert room.room_code in hub.rooms

    room.created_at -= 10_000
    room.empty_since = room.created_at
    hub.reap_stale_rooms()

    assert hub.rooms == {}


def test_room_creation_is_capped(tmp_db, monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    monkeypatch.setattr(syncplay, "_MAX_ROOMS", 2)
    with TestClient(app) as client:
        _login(client, "Alice")
        body = {"content": {"type": "channel", "id": "5.1"}}
        assert client.post("/api/syncplay/rooms", json=body).status_code == 200
        assert client.post("/api/syncplay/rooms", json=body).status_code == 200
        assert client.post("/api/syncplay/rooms", json=body).status_code == 429


def test_oversized_content_is_rejected(tmp_db, monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    with TestClient(app) as client:
        _login(client, "Alice")
        body = {"content": {"type": "channel", "id": "5.1", "title": "x" * 5000}}
        assert client.post("/api/syncplay/rooms", json=body).status_code == 422


def test_participants_are_capped(tmp_db, monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    monkeypatch.setattr(syncplay, "_MAX_PARTICIPANTS", 1)
    with TestClient(app) as client:
        _login(client, "Alice")
        code = _create_room(client)
        with client.websocket_connect(f"/api/syncplay/ws/{code}") as ws:
            ws.receive_json()
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with client.websocket_connect(f"/api/syncplay/ws/{code}") as second:
                    second.receive_json()
            assert exc_info.value.code == 4008


def test_long_display_name_is_cut(tmp_db, monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    with TestClient(app) as client:
        _login(client, "Alice")
        code = _create_room(client)
        with client.websocket_connect(f"/api/syncplay/ws/{code}?user_name={'n' * 500}") as ws:
            state = ws.receive_json()
            assert len(state["room"]["participants"][0]["user_name"]) == 64


@pytest.mark.parametrize(
    "message",
    [
        '{"type": "play", "position": NaN}',
        '{"type": "play", "position": 1, "playback_rate": Infinity}',
        '{"type": "play", "position": 1, "playback_rate": 0}',
        '{"type": "seek", "position": -5}',
        '{"type": "seek", "position": "abc"}',
        '{"type": "seek", "position": true}',
        '{"type": "progress", "position": NaN}',
        '{"type": "ping", "client_time": NaN}',
        '{"type": "change_content", "content": {"type": "channel"}}',
        '{"type": "change_content", "content": 4}',
        '{"type": "transfer_host", "target_session_id": ["a"]}',
        "[]",
        "not json",
    ],
)
def test_bad_messages_are_ignored_without_dropping_the_viewer(tmp_db, monkeypatch, message):
    monkeypatch.setattr(hub, "rooms", {})
    with TestClient(app) as client:
        _login(client, "Alice")
        code = _create_room(client)
        with client.websocket_connect(f"/api/syncplay/ws/{code}") as ws:
            ws.receive_json()
            ws.send_text(message)
            ws.send_json({"type": "ping", "client_time": 7})
            reply = ws.receive_json()
            assert reply["type"] == "pong"
            assert reply["client_time"] == 7
            assert hub.rooms[code].playback_state.is_playing is False


def test_oversized_message_closes_the_connection(tmp_db, monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    with TestClient(app) as client:
        _login(client, "Alice")
        code = _create_room(client)
        with client.websocket_connect(f"/api/syncplay/ws/{code}") as ws:
            ws.receive_json()
            ws.send_text(json.dumps({"type": "ping", "pad": "x" * 100_000}))
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_json()
            assert exc_info.value.code == 1009


async def test_a_stalled_viewer_does_not_block_the_room(monkeypatch):
    monkeypatch.setattr(syncplay, "_SEND_TIMEOUT_SECONDS", 0.05)
    room = syncplay.SyncPlayRoom("ABCDEF", syncplay.SyncPlayContent(type="channel", id="5.1"))
    received = []

    class Stalled:
        async def send_json(self, message):
            await asyncio.sleep(60)

    class Healthy:
        async def send_json(self, message):
            received.append(message)

    await room.add_participant("slow", "Slow", None, None, Stalled())
    await room.add_participant("ok", "Ok", None, None, Healthy())

    broadcast = asyncio.create_task(room.broadcast({"type": "x"}))
    await asyncio.sleep(0)
    # The room stays usable while the send is still pending.
    await asyncio.wait_for(room.update_playback("play", position=1.0), timeout=0.04)
    await asyncio.wait_for(broadcast, timeout=1)

    assert received == [{"type": "x"}]
    assert "slow" not in room.connections
