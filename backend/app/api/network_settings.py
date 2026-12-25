"""Connection settings for the household's shared network devices/services:
the HDHomeRun tuner, its optional companion DVR engine, and the two
alternative guide providers (Schedules Direct, XMLTV). One row per type in
the `network_integrations` table (see `app.storage.db`).

Writes require admin. Any logged-in user can read, but members only get the
few fields their screens use (see `_MEMBER_FIELDS`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from app.auth import get_current_admin, get_current_user
from app.guide import xmltv
from app.integrations import espn, hdhomerun_client, health, schedules_direct, thesportsdb, tmdb
from app.storage.db import (
    NETWORK_INTEGRATION_SECRET_KEYS,
    get_network_integration,
    list_network_integrations,
    update_network_integration,
)

router = APIRouter(prefix="/api/network-settings", tags=["network-settings"], dependencies=[Depends(get_current_user)])

# Display name + starter settings for each known connection type. This app
# only ever has these four fixed connections, so a static table is enough.
KNOWN_INTEGRATION_TYPES: dict[str, dict[str, Any]] = {
    "hdhomerun": {
        "name": "HDHomeRun",
        "defaults": {
            "tuner_host": "",
            "tuner_port": 80,
            "dvr_host": "",
            "dvr_port": 50000,
            "dvr_recordings_path": "",
            "dvr_ssh_enabled": False,
            "dvr_ssh_host": "",
            "dvr_ssh_port": 22,
            "dvr_ssh_username": "",
            "dvr_ssh_key": "",
            "dvr_ssh_password": "",
        },
    },
    "schedules_direct": {
        "name": "Schedules Direct",
        "defaults": {
            "username": "",
            "password": "",
        },
    },
    "xmltv": {
        "name": "XMLTV",
        "defaults": {
            "url": "",
        },
    },
    "tmdb": {
        "name": "TMDB",
        "defaults": {
            "api_key": "",
        },
    },
    "thesportsdb": {
        "name": "TheSportsDB",
        "defaults": {
            "api_key": "",
        },
    },
    "ai": {
        "name": "AI Assistant",
        "defaults": {
            "provider": "openai",
            "api_key": "",
            "base_url": "",
            "model": "",
            "system_prompt_custom": "",
            "temperature": 0.7,
            "enable_recording_tools": False,
        },
    },
}


def _http_url_or_blank(value: str) -> str:
    if value.strip() and not value.strip().lower().startswith(("http://", "https://")):
        raise ValueError("must be an http:// or https:// URL")
    return value


Text = Annotated[str, Field(max_length=2048)]
Port = Annotated[int, Field(ge=1, le=65535)]
HttpUrl = Annotated[Text, AfterValidator(_http_url_or_blank)]


class _Update(BaseModel):
    """`extra="forbid"` is the allow-list: an unknown key is a 422, not
    something that silently ends up in the stored settings."""

    model_config = ConfigDict(extra="forbid")


class HDHomeRunUpdate(_Update):
    tuner_host: Text = ""
    tuner_port: Port | None = None
    dvr_host: Text = ""
    dvr_port: Port | None = None
    dvr_recordings_path: Text = ""
    dvr_ssh_enabled: bool = False
    dvr_ssh_host: Text = ""
    dvr_ssh_port: Port | None = None
    dvr_ssh_username: Text = ""
    dvr_ssh_key: Annotated[str, Field(max_length=32768)] = ""
    dvr_ssh_password: Text = ""
    # Recorded by the server on first connection; a client can only forget it.
    dvr_ssh_host_key: Literal[""] = ""
    playback_mode: Text = ""
    hwaccel: Text = ""
    hwaccel_device: Text = ""
    custom_ffmpeg_args: Annotated[str, Field(max_length=8192)] = ""
    ffmpeg_debug: bool = False
    thumbnails_enabled: bool = True
    max_bitrate_mbps: Annotated[float, Field(gt=0, le=1000)] = 8
    favorite_channels: Annotated[list[Annotated[str, Field(max_length=32)]], Field(max_length=5000)] = []


class SchedulesDirectUpdate(_Update):
    username: Text = ""
    password: Text = ""


class XmltvUpdate(_Update):
    url: HttpUrl = ""


class TmdbUpdate(_Update):
    api_key: Text = ""


class ThesportsdbUpdate(_Update):
    # Blank means the public free key.
    api_key: Text = ""


class EspnTest(_Update):
    """ESPN has no settings."""


class AIUpdate(_Update):
    provider: Literal["openai", "ollama", "custom", "anthropic", "gemini"] = "openai"
    api_key: Text = ""
    base_url: HttpUrl = ""
    model: Text = ""
    system_prompt_custom: Annotated[str, Field(max_length=32768)] = ""
    temperature: Annotated[float, Field(ge=0, le=2)] | None = None
    enable_recording_tools: bool = False


_UPDATE_MODELS: dict[str, type[_Update]] = {
    "hdhomerun": HDHomeRunUpdate,
    "schedules_direct": SchedulesDirectUpdate,
    "xmltv": XmltvUpdate,
    "tmdb": TmdbUpdate,
    "thesportsdb": ThesportsdbUpdate,
    "ai": AIUpdate,
}

assert set(_UPDATE_MODELS) == set(KNOWN_INTEGRATION_TYPES)
for _type, _info in KNOWN_INTEGRATION_TYPES.items():
    assert set(_info["defaults"]) <= set(_UPDATE_MODELS[_type].model_fields), f"{_type} defaults outside its schema"

# What the guide, player, recordings and assistant screens read. Everything
# else (hosts, usernames, feed URLs, prompts) is for admins.
_MEMBER_FIELDS: dict[str, frozenset[str]] = {
    "hdhomerun": frozenset({"favorite_channels", "playback_mode", "hwaccel"}),
    "ai": frozenset({"has_api_key", "model"}),
}


# Secrets that are sent to the endpoint the other fields name: (endpoint
# fields, secrets). A change to the endpoint must come with the secret again.
_SECRET_ENDPOINTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "ai": (("provider", "base_url"), ("api_key",)),
    "hdhomerun": (("dvr_ssh_host", "dvr_ssh_port"), ("dvr_ssh_password", "dvr_ssh_key")),
}


def without_stale_secrets(type_: str, saved: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """`changes`, plus a blank for each saved secret it leaves out when it
    points that secret at another endpoint. Without this, an edit of only the
    AI base URL or the SSH host would send the stored key or password to a
    host of the editor's choosing, although secrets are write-only."""
    endpoint_fields, secrets = _SECRET_ENDPOINTS.get(type_, ((), ()))
    defaults = KNOWN_INTEGRATION_TYPES[type_]["defaults"]

    def value(settings: dict[str, Any], field: str) -> str:
        found = settings.get(field)
        return str(defaults.get(field) if found in (None, "") else found).strip()

    if all(value({**saved, **changes}, f) == value(saved, f) for f in endpoint_fields):
        return changes
    return {**{s: "" for s in secrets if s not in changes}, **changes}


def _visible(type_: str, settings: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    masked = _mask(settings)
    if user["role"] == "admin":
        return masked
    allowed = _MEMBER_FIELDS.get(type_, frozenset())
    return {k: v for k, v in masked.items() if k in allowed}


def _mask(settings: dict[str, Any]) -> dict[str, Any]:
    # Secrets are write-only in every API response — callers get a boolean
    # "is it set", never the raw value.
    masked: dict[str, Any] = {}
    for key, value in settings.items():
        if key in NETWORK_INTEGRATION_SECRET_KEYS:
            masked[f"has_{key}"] = bool(value)
        else:
            masked[key] = value
    return masked


@router.get("")
async def list_all_network_settings(user: dict[str, Any] = Depends(get_current_user)):
    rows = await asyncio.to_thread(list_network_integrations)
    return [
        {"id": r["id"], "type": r["type"], "name": r["name"], "settings": _visible(r["type"], r["settings"], user)}
        for r in rows
    ]


@router.get("/health")
async def get_services_health(admin: dict[str, Any] = Depends(get_current_admin)):
    """Which outside services answered when they were last used."""
    return health.snapshot()


@router.get("/{type}")
async def get_network_settings(type: str, user: dict[str, Any] = Depends(get_current_user)):
    info = KNOWN_INTEGRATION_TYPES.get(type)
    if info is None:
        raise HTTPException(status_code=404, detail=f"Unknown network integration type '{type}'")
    row = await asyncio.to_thread(get_network_integration, type)
    if row is None:
        row = {"id": type, "type": type, "name": info["name"], "settings": dict(info["defaults"])}
    return {**row, "settings": _visible(row["type"], row["settings"], user)}


@router.patch("/{type}")
async def update_network_settings(
    type: str, payload: dict[str, Any], admin: dict[str, Any] = Depends(get_current_admin)
):
    info = KNOWN_INTEGRATION_TYPES.get(type)
    if info is None:
        raise HTTPException(status_code=404, detail=f"Unknown network integration type '{type}'")
    try:
        changes = _UPDATE_MODELS[type].model_validate(payload).model_dump(exclude_unset=True)
    except ValidationError as exc:
        # Reported the way FastAPI reports a typed body, without echoing the
        # submitted values: some of them are credentials.
        errors = exc.errors(include_input=False, include_url=False, include_context=False)
        raise RequestValidationError([{**error, "loc": ("body", *error["loc"])} for error in errors]) from exc
    existing = await asyncio.to_thread(get_network_integration, type)
    changes = without_stale_secrets(type, existing["settings"] if existing else {}, changes)
    merged = await asyncio.to_thread(update_network_integration, type, info["name"], changes, defaults=info["defaults"])
    health.forget(type)
    return {"id": type, "type": type, "name": info["name"], "settings": _mask(merged)}


async def _hdhomerun_candidate(payload: HDHomeRunUpdate) -> dict[str, Any]:
    """The saved settings with the form's unsaved edits on top (without the
    saved SSH credentials if the edits point them at another host)."""
    existing = await asyncio.to_thread(get_network_integration, "hdhomerun")
    saved = existing["settings"] if existing else {}
    return {**saved, **without_stale_secrets("hdhomerun", saved, payload.model_dump(exclude_unset=True))}


@router.post("/hdhomerun/test-tuner-connection")
async def test_hdhomerun_tuner_connection(payload: HDHomeRunUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    candidate = await _hdhomerun_candidate(payload)
    try:
        name = await hdhomerun_client.test_tuner_connection(candidate)
    except hdhomerun_client.HDHomeRunError as exc:
        return {"ok": False, "detail": None, "error": exc.detail}
    return {"ok": True, "detail": name, "error": None}


@router.post("/hdhomerun/test-dvr-connection")
async def test_hdhomerun_dvr_connection(payload: HDHomeRunUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    candidate = await _hdhomerun_candidate(payload)
    try:
        name = await hdhomerun_client.test_dvr_connection(candidate)
    except hdhomerun_client.HDHomeRunError as exc:
        return {"ok": False, "detail": None, "error": exc.detail}
    return {"ok": True, "detail": name, "error": None}


@router.post("/hdhomerun/test-ssh-connection")
async def test_hdhomerun_ssh_connection(payload: HDHomeRunUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    candidate = await _hdhomerun_candidate(payload)
    try:
        name = await hdhomerun_client.test_dvr_ssh_connection(candidate)
    except hdhomerun_client.HDHomeRunError as exc:
        return {"ok": False, "detail": None, "error": exc.detail}
    return {"ok": True, "detail": name, "error": None}


@router.post("/hdhomerun/test-recordings-mount")
async def test_hdhomerun_recordings_mount(payload: HDHomeRunUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    from app.dvr.builtin.comskip import check_hdhomerun_recordings_mount

    candidate = await _hdhomerun_candidate(payload)
    try:
        detail = await check_hdhomerun_recordings_mount(candidate)
    except hdhomerun_client.HDHomeRunError as exc:
        return {"ok": False, "detail": None, "error": exc.detail}
    return {"ok": True, "detail": detail, "error": None}


async def _test_result(test: Awaitable[str], *errors: type[Exception]) -> dict[str, Any]:
    try:
        detail = await test
    except errors as exc:
        return {"ok": False, "detail": None, "error": str(exc)}
    return {"ok": True, "detail": detail, "error": None}


@router.post("/tmdb/test-connection")
async def test_tmdb_connection(payload: TmdbUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    return await _test_result(tmdb.test_connection(payload.api_key), tmdb.TMDBError)


@router.post("/thesportsdb/test-connection")
async def test_thesportsdb_connection(payload: ThesportsdbUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    return await _test_result(thesportsdb.test_connection(payload.api_key), thesportsdb.SportsDBError)


@router.post("/espn/test-connection")
async def test_espn_connection(payload: EspnTest, admin: dict[str, Any] = Depends(get_current_admin)):
    return await _test_result(espn.test_connection(), espn.EspnError)


@router.post("/xmltv/test-connection")
async def test_xmltv_connection(payload: XmltvUpdate, admin: dict[str, Any] = Depends(get_current_admin)):
    url = payload.url if "url" in payload.model_fields_set else None
    return await _test_result(xmltv.test_connection(url), xmltv.XMLTVError)


async def _get_schedules_direct_token(candidate_payload: dict[str, Any] | None = None) -> str:
    existing = await asyncio.to_thread(get_network_integration, "schedules_direct")
    settings = {**(existing["settings"] if existing else {}), **(candidate_payload or {})}
    username = settings.get("username", "").strip()
    password = settings.get("password", "").strip()
    if not username or not password:
        raise schedules_direct.SchedulesDirectError("Username and password are required")
    auth = await schedules_direct.authenticate(username, password)
    return auth["token"]


@router.post("/schedules-direct/test-connection")
async def test_schedules_direct_connection(
    payload: SchedulesDirectUpdate, admin: dict[str, Any] = Depends(get_current_admin)
):
    try:
        token = await _get_schedules_direct_token(payload.model_dump(exclude_unset=True))
        status = await schedules_direct.get_status(token)
        account = status.get("account", {})
        lineups = status.get("lineups", [])
        return {
            "ok": True,
            "detail": {
                "expires": account.get("expires"),
                "max_lineups": account.get("maxLineups"),
                "lineups": lineups,
            },
            "error": None,
        }
    except schedules_direct.SchedulesDirectError as exc:
        return {"ok": False, "detail": None, "error": exc.detail}


@router.get("/schedules-direct/lineups")
async def list_schedules_direct_lineups(admin: dict[str, Any] = Depends(get_current_admin)):
    try:
        token = await _get_schedules_direct_token()
        status = await schedules_direct.get_status(token)
        return status.get("lineups", [])
    except schedules_direct.SchedulesDirectError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc


@router.get("/schedules-direct/headends")
async def list_schedules_direct_headends(
    country: str = "USA", postal_code: str = "", admin: dict[str, Any] = Depends(get_current_admin)
):
    if not postal_code:
        raise HTTPException(status_code=400, detail="postal_code parameter is required")
    try:
        token = await _get_schedules_direct_token()
        return await schedules_direct.get_headends(token, country, postal_code)
    except schedules_direct.SchedulesDirectError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc


@router.post("/schedules-direct/lineups/{lineup_id}")
async def add_schedules_direct_lineup(lineup_id: str, admin: dict[str, Any] = Depends(get_current_admin)):
    try:
        token = await _get_schedules_direct_token()
        res = await schedules_direct.add_lineup(token, lineup_id)
        return res
    except schedules_direct.SchedulesDirectError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc


@router.delete("/schedules-direct/lineups/{lineup_id}")
async def delete_schedules_direct_lineup(lineup_id: str, admin: dict[str, Any] = Depends(get_current_admin)):
    try:
        token = await _get_schedules_direct_token()
        res = await schedules_direct.delete_lineup(token, lineup_id)
        return res
    except schedules_direct.SchedulesDirectError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc
