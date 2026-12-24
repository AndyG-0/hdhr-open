from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError

from app.async_utils import run_in_background
from app.auth import get_auth_token_by_hash, get_current_user, get_live_session, get_user, hash_token
from app.config import settings

logger = logging.getLogger(__name__)

# Unlike dvr.py/streaming.py/watch.py, this router cannot declare `dependencies=` at the
# APIRouter level: FastAPI applies router-level dependencies to `@router.websocket(...)`
# routes too, but a websocket scope can't satisfy get_current_user's `Request` parameter
# (it errors at dependency-resolution time). So auth is applied per-route below for the
# REST endpoints, and the WebSocket endpoint authenticates itself explicitly instead.
router = APIRouter(prefix="/api/syncplay", tags=["syncplay"])

# 6-character room codes using uppercase letters and digits, omitting ambiguous characters (0, O, 1, I)
_ROOM_CODE_CHARS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_EMPTY_ROOM_GRACE_PERIOD_SECONDS = 300.0  # 5 minutes

# Everything below lives in memory, so each dimension a client controls is capped.
_MAX_ROOMS = 100
_MAX_PARTICIPANTS = 50
_MAX_NAME_CHARS = 64
_MAX_MESSAGE_CHARS = 16 * 1024
_MAX_PLAYBACK_RATE = 16.0
# A viewer that can't take a message this quickly is dropped from the broadcast
# list, so one stalled connection can't hold up the rest of the room.
_SEND_TIMEOUT_SECONDS = 5.0


class TooManyRoomsError(Exception):
    pass


class RoomFullError(Exception):
    pass


def _generate_room_code() -> str:
    return "".join(secrets.choice(_ROOM_CODE_CHARS) for _ in range(6))


def _number(value: Any, *, minimum: float = 0.0, maximum: float = math.inf) -> float | None:
    """`value` as a finite float within range, or None. JSON from a client can
    hold NaN and Infinity, which Python would happily broadcast to peers whose
    JSON parsers reject the whole message."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and minimum <= number <= maximum else None


class SyncPlayContent(BaseModel):
    type: Annotated[str, Field(max_length=32, description="'channel' or 'recording'")]
    id: Annotated[str, Field(max_length=256, description="Channel number or recording ID")]
    title: str = Field(default="", max_length=512, description="Media title")
    channel_number: str | None = Field(default=None, max_length=32, description="Optional channel number")
    play_url: str | None = Field(default=None, max_length=2048, description="Optional playback or stream URL")


class SyncPlayPlaybackState(BaseModel):
    is_playing: bool = False
    position: float = 0.0
    playback_rate: float = 1.0
    updated_at: float = Field(default_factory=time.time)


class SyncPlayParticipant(BaseModel):
    session_id: str
    user_id: str | None = None
    user_name: str = "Viewer"
    avatar: str | None = None
    is_host: bool = False
    is_ready: bool = True
    ping_ms: float = 0.0
    position: float = 0.0
    last_seen: float = Field(default_factory=time.time)


class SyncPlayRoomSummary(BaseModel):
    room_code: str
    created_at: float
    host_session_id: str | None
    content: SyncPlayContent
    playback_state: SyncPlayPlaybackState
    participants: list[SyncPlayParticipant]


class CreateRoomRequest(BaseModel):
    content: SyncPlayContent
    user_name: str | None = None


class CreateRoomResponse(BaseModel):
    room_code: str
    room: SyncPlayRoomSummary


class SyncPlayRoom:
    def __init__(self, room_code: str, content: SyncPlayContent, host_session_id: str | None = None):
        self.room_code = room_code
        self.created_at = time.time()
        self.content = content
        self.host_session_id = host_session_id
        self.playback_state = SyncPlayPlaybackState(
            is_playing=False, position=0.0, playback_rate=1.0, updated_at=time.time()
        )
        self.participants: dict[str, SyncPlayParticipant] = {}
        self.connections: dict[str, WebSocket] = {}
        # Counts as empty until someone joins, so a room nobody joins is reaped too.
        self.empty_since: float | None = self.created_at
        self._lock = asyncio.Lock()

    def get_authoritative_position(self) -> float:
        now = time.time()
        if self.playback_state.is_playing:
            elapsed = (now - self.playback_state.updated_at) * self.playback_state.playback_rate
            return max(0.0, self.playback_state.position + elapsed)
        return self.playback_state.position

    async def add_participant(
        self,
        session_id: str,
        user_name: str,
        user_id: str | None,
        avatar: str | None,
        websocket: WebSocket,
    ) -> SyncPlayParticipant:
        async with self._lock:
            if len(self.participants) >= _MAX_PARTICIPANTS:
                raise RoomFullError
            self.empty_since = None
            is_host = self.host_session_id is None or self.host_session_id == session_id
            if is_host:
                self.host_session_id = session_id

            participant = SyncPlayParticipant(
                session_id=session_id,
                user_id=user_id,
                user_name=user_name,
                avatar=avatar,
                is_host=is_host,
                is_ready=True,
                ping_ms=0.0,
                position=self.get_authoritative_position(),
                last_seen=time.time(),
            )
            self.participants[session_id] = participant
            self.connections[session_id] = websocket
            return participant

    async def remove_participant(self, session_id: str) -> str | None:
        """Removes participant and elects new host if host left. Returns new host_session_id if changed."""
        async with self._lock:
            self.participants.pop(session_id, None)
            self.connections.pop(session_id, None)

            if not self.participants:
                self.empty_since = time.time()
                self.host_session_id = None
                return None

            new_host_id = None
            if self.host_session_id == session_id:
                # Elect the first remaining participant as host
                next_host_session_id = next(iter(self.participants))
                self.host_session_id = next_host_session_id
                self.participants[next_host_session_id].is_host = True
                new_host_id = next_host_session_id

            return new_host_id

    async def set_host(self, target_session_id: str) -> bool:
        async with self._lock:
            if target_session_id not in self.participants:
                return False
            for sid, p in self.participants.items():
                p.is_host = sid == target_session_id
            self.host_session_id = target_session_id
            return True

    async def update_playback(
        self,
        action: str,
        position: float | None = None,
        playback_rate: float | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            now = time.time()
            if action == "play":
                pos = position if position is not None else self.get_authoritative_position()
                rate = playback_rate if playback_rate is not None else self.playback_state.playback_rate
                self.playback_state = SyncPlayPlaybackState(
                    is_playing=True,
                    position=pos,
                    playback_rate=rate,
                    updated_at=now,
                )
            elif action == "pause":
                pos = position if position is not None else self.get_authoritative_position()
                self.playback_state = SyncPlayPlaybackState(
                    is_playing=False,
                    position=pos,
                    playback_rate=1.0,
                    updated_at=now,
                )
            elif action == "seek":
                pos = position if position is not None else 0.0
                self.playback_state = SyncPlayPlaybackState(
                    is_playing=self.playback_state.is_playing,
                    position=pos,
                    playback_rate=self.playback_state.playback_rate,
                    updated_at=now,
                )

            return {
                "type": "playback_update",
                "action": action,
                "position": self.playback_state.position,
                "is_playing": self.playback_state.is_playing,
                "playback_rate": self.playback_state.playback_rate,
                "server_time": now,
            }

    async def update_content(self, content: SyncPlayContent) -> None:
        async with self._lock:
            self.content = content
            self.playback_state = SyncPlayPlaybackState(
                is_playing=False,
                position=0.0,
                playback_rate=1.0,
                updated_at=time.time(),
            )

    async def broadcast(self, message: dict[str, Any], exclude_session_id: str | None = None) -> None:
        async with self._lock:
            targets = [(sid, ws) for sid, ws in self.connections.items() if sid != exclude_session_id]

        async def send(sid: str, ws: WebSocket) -> str | None:
            try:
                await asyncio.wait_for(ws.send_json(message), timeout=_SEND_TIMEOUT_SECONDS)
            except Exception as e:
                logger.debug("Failed to send message to session %s: %s", sid, e)
                return sid
            return None

        # Sent without holding the lock: a slow viewer must not freeze the room.
        results = await asyncio.gather(*(send(sid, ws) for sid, ws in targets))
        dead = [sid for sid in results if sid is not None]
        if dead:
            async with self._lock:
                for sid in dead:
                    self.connections.pop(sid, None)

    @property
    def is_listed(self) -> bool:
        """Listed while someone is in it, and while its creator is still joining."""
        return self.empty_since is None or self.empty_since == self.created_at

    def to_summary(self) -> SyncPlayRoomSummary:
        return SyncPlayRoomSummary(
            room_code=self.room_code,
            created_at=self.created_at,
            host_session_id=self.host_session_id,
            content=self.content,
            playback_state=SyncPlayPlaybackState(
                is_playing=self.playback_state.is_playing,
                position=self.get_authoritative_position(),
                playback_rate=self.playback_state.playback_rate,
                updated_at=self.playback_state.updated_at,
            ),
            participants=list(self.participants.values()),
        )


class SyncPlayHub:
    """Room state is in-memory only, by design — consistent with the rest of
    the engine's crash-recovery model (see `dvr/builtin/watch.py`'s session
    registry for the same rationale): on a process restart there's no
    meaningful state to persist for viewers who are no longer connected
    anyway. A client reconnecting with a stale room code after a restart
    gets the same `4004` close it would get for a simply-invalid code — that
    is the intended recovery signal, not a bug to be papered over with
    silent reconnection.
    """

    def __init__(self):
        self.rooms: dict[str, SyncPlayRoom] = {}
        self._lock = asyncio.Lock()

    async def create_room(self, content: SyncPlayContent, host_session_id: str | None = None) -> SyncPlayRoom:
        async with self._lock:
            self.reap_stale_rooms()
            if len(self.rooms) >= _MAX_ROOMS:
                raise TooManyRoomsError
            code = _generate_room_code()
            while code in self.rooms:
                code = _generate_room_code()
            room = SyncPlayRoom(code, content, host_session_id)
            self.rooms[code] = room
            return room

    def get_room(self, room_code: str) -> SyncPlayRoom | None:
        code = room_code.strip().upper()
        return self.rooms.get(code)

    def reap_stale_rooms(self) -> None:
        now = time.time()
        to_delete = []
        for code, room in self.rooms.items():
            if room.empty_since is not None and (now - room.empty_since > _EMPTY_ROOM_GRACE_PERIOD_SECONDS):
                to_delete.append(code)
        for code in to_delete:
            self.rooms.pop(code, None)


hub = SyncPlayHub()


async def _resolve_ws_identity(websocket: WebSocket, token: str | None = None) -> tuple[str, str, str | None] | None:
    """Resolves (user_id, display_name, avatar) for an authenticated caller from an
    `Authorization: Bearer <token>` header, a WebSocket `token` query parameter, or
    cookies - or None if none of those resolves to a real user.

    Router-level `dependencies` (used for the REST routes in this module) do not apply to
    `@router.websocket(...)` routes, so this WebSocket endpoint must authenticate explicitly.
    """
    # 1. Authorization header - native clients are moving to this instead of the `token`
    # query param, since a query param can leak into proxy/access logs. Checked first so a
    # client sending both is unambiguously honored by the header.
    header_token: str | None = None
    auth_header = websocket.headers.get("authorization")
    if auth_header:
        scheme, _, value = auth_header.partition(" ")
        if scheme.lower() == "bearer" and value:
            header_token = value

    # 2. Bearer / Query Token (backward compat for clients still sending it via URL)
    for candidate in (header_token, token):
        if not candidate:
            continue
        token_hash = hash_token(candidate)
        token_row = await asyncio.to_thread(get_auth_token_by_hash, token_hash)
        if token_row:
            user = await asyncio.to_thread(get_user, token_row["user_id"])
            if user:
                return user["id"], user.get("name", "Viewer"), user.get("avatar")

    # 3. Session cookie (expired sessions are rejected, same as get_current_session)
    session = await get_live_session(websocket)
    if session:
        user = await asyncio.to_thread(get_user, session["user_id"])
        if user:
            return user["id"], user.get("name", "Viewer"), user.get("avatar")

    return None


def _origin_allowed(websocket: WebSocket) -> bool:
    """CORS doesn't cover WebSockets, and the session cookie is SameSite=Lax, which
    ignores the port - so a page on another port of the same host would otherwise ride
    the user's cookie into a room. Browsers always send Origin on a WebSocket handshake;
    native clients send none and authenticate with a bearer token, so a missing Origin
    is allowed. A present one must be a configured frontend origin (CORS_ORIGIN) or the
    backend's own origin (frontend served from the same host and port)."""
    origin = websocket.headers.get("origin")
    if origin is None:
        return True
    if origin in (allowed.rstrip("/") for allowed in settings.cors_origins):
        return True
    host = websocket.headers.get("host")
    if not host:
        return False
    scheme = "https" if websocket.url.scheme == "wss" else "http"
    return origin == f"{scheme}://{host}"


@router.post("/rooms", response_model=CreateRoomResponse, dependencies=[Depends(get_current_user)])
async def create_room(payload: CreateRoomRequest, request: Request):
    """Creates a new watch room with the provided content metadata."""
    try:
        room = await hub.create_room(payload.content)
    except TooManyRoomsError as exc:
        raise HTTPException(status_code=429, detail="Too many watch rooms are open") from exc
    return CreateRoomResponse(room_code=room.room_code, room=room.to_summary())


@router.get("/rooms/{room_code}", response_model=SyncPlayRoomSummary, dependencies=[Depends(get_current_user)])
async def get_room(room_code: str):
    """Fetches watch room details and active participant status."""
    room = hub.get_room(room_code)
    if not room:
        raise HTTPException(status_code=404, detail="Watch room not found")
    return room.to_summary()


@router.get("/rooms", response_model=list[SyncPlayRoomSummary], dependencies=[Depends(get_current_user)])
async def list_rooms():
    """Lists active watch rooms."""
    hub.reap_stale_rooms()
    return [room.to_summary() for room in hub.rooms.values() if room.is_listed]


@router.websocket("/ws/{room_code}")
async def syncplay_websocket_endpoint(
    websocket: WebSocket,
    room_code: str,
    token: str | None = Query(default=None),
    user_name: str | None = Query(default=None),
):
    """WebSocket endpoint for real-time SyncPlay synchronization."""
    if not _origin_allowed(websocket):
        # 4403: custom close code for "Forbidden", same family as 4401/4004 below.
        await websocket.close(code=4403, reason="Origin not allowed")
        return

    identity = await _resolve_ws_identity(websocket, token=token)
    if identity is None:
        # 4401: custom close code for "Unauthorized" (mirrors the 4004 "Watch room not
        # found" convention below). Checked before the room lookup so an unauthenticated
        # caller can't use this endpoint to probe whether a room code exists.
        await websocket.close(code=4401, reason="Unauthorized")
        return

    room = hub.get_room(room_code)
    if not room:
        await websocket.close(code=4004, reason="Watch room not found")
        return

    await websocket.accept()

    user_id, display_name, avatar = identity
    if user_name:
        display_name = user_name[:_MAX_NAME_CHARS]

    session_id = uuid.uuid4().hex[:8]
    try:
        participant = await room.add_participant(
            session_id=session_id,
            user_name=display_name,
            user_id=user_id,
            avatar=avatar,
            websocket=websocket,
        )
    except RoomFullError:
        # 4008: custom close code, same family as the 4004/4401 above.
        await websocket.close(code=4008, reason="Watch room is full")
        return

    logger.info("SyncPlay session %s (%s) joined room %s", session_id, display_name, room.room_code)

    try:
        # Send initial room state to new participant
        await websocket.send_json(
            {
                "type": "room_state",
                "room": room.to_summary().model_dump(),
                "your_session_id": session_id,
            }
        )

        # Notify all other participants
        await room.broadcast(
            {
                "type": "participant_joined",
                "participant": participant.model_dump(),
            },
            exclude_session_id=session_id,
        )

        while True:
            raw = await websocket.receive_text()
            if len(raw) > _MAX_MESSAGE_CHARS:
                await websocket.close(code=1009, reason="Message too large")
                break
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if not isinstance(data, dict):
                continue
            # Anything malformed below is skipped rather than ending the session.
            msg_type = data.get("type")

            if msg_type == "ping":
                client_time = _number(data.get("client_time", 0.0))
                if client_time is None:
                    continue
                await websocket.send_json(
                    {
                        "type": "pong",
                        "client_time": client_time,
                        "server_time": time.time(),
                    }
                )

            elif msg_type == "progress":
                pos = _number(data.get("position", 0.0))
                ping_ms = _number(data.get("ping_ms", 0.0))
                if pos is None or ping_ms is None:
                    continue
                p = room.participants.get(session_id)
                if p is not None:
                    p.position = pos
                    p.is_ready = bool(data.get("is_ready", True))
                    p.ping_ms = ping_ms
                    p.last_seen = time.time()
                    # Broadcast presence updates to peers when progress is received
                    await room.broadcast(
                        {
                            "type": "participant_updated",
                            "participant": p.model_dump(),
                        },
                        exclude_session_id=session_id,
                    )

            elif msg_type in ("play", "pause", "seek"):
                position = None
                if data.get("position") is not None:
                    position = _number(data["position"])
                    if position is None:
                        continue
                rate = _number(data.get("playback_rate", 1.0), minimum=0.0625, maximum=_MAX_PLAYBACK_RATE)
                if rate is None:
                    continue
                update_msg = await room.update_playback(msg_type, position=position, playback_rate=rate)
                update_msg["triggered_by"] = session_id
                # Broadcast update to all participants (including sender to calibrate server_time)
                await room.broadcast(update_msg)

            elif msg_type == "change_content":
                if room.host_session_id == session_id:
                    try:
                        new_content = SyncPlayContent.model_validate(data.get("content"))
                    except ValidationError:
                        continue
                    await room.update_content(new_content)
                    await room.broadcast(
                        {
                            "type": "content_changed",
                            "content": new_content.model_dump(),
                            "room": room.to_summary().model_dump(),
                        }
                    )

            elif msg_type == "transfer_host":
                if room.host_session_id == session_id:
                    target_id = data.get("target_session_id")
                    if isinstance(target_id, str) and await room.set_host(target_id):
                        await room.broadcast(
                            {
                                "type": "host_changed",
                                "new_host_session_id": target_id,
                                "room": room.to_summary().model_dump(),
                            }
                        )

            elif msg_type == "leave":
                break

    except WebSocketDisconnect:
        logger.info("SyncPlay session %s disconnected from room %s", session_id, room.room_code)
    except Exception as e:
        logger.warning("SyncPlay WebSocket error for session %s: %s", session_id, e)
    finally:
        new_host_id = await room.remove_participant(session_id)
        logger.info("SyncPlay session %s left room %s", session_id, room.room_code)

        # In the background so it still goes out if this handler is being cancelled.
        run_in_background(
            room.broadcast(
                {
                    "type": "participant_left",
                    "session_id": session_id,
                    "new_host_session_id": new_host_id,
                }
            )
        )
