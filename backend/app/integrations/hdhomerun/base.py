"""Configuration, addresses and requests shared by the HDHomeRun modules."""

from __future__ import annotations

from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.config import USER_AGENT


class HDHomeRunError(Exception):
    """Raised when an HDHomeRun device can't be reached or rejects a request."""

    def __init__(self, message: str):
        super().__init__(message)
        self.detail = message


def is_tuner_configured(settings: dict[str, Any]) -> bool:
    return bool(settings.get("tuner_host"))


def is_dvr_configured(settings: dict[str, Any]) -> bool:
    return bool(settings.get("dvr_host"))


def is_dvr_ssh_configured(settings: dict[str, Any]) -> bool:
    return bool(settings.get("dvr_ssh_enabled") and settings.get("dvr_ssh_host") and settings.get("dvr_ssh_username"))


def normalize_host(host: str) -> str:
    # Users will naturally paste a full URL (with scheme and/or a trailing
    # slash) into a "host" field — strip that down to a bare hostname/IP
    # rather than building a malformed URL out of it.
    host = host.strip()
    for prefix in ("http://", "https://"):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    host = host.rstrip("/")
    if ":" in host and not host.startswith("["):
        host = host.split(":", 1)[0]
    return host


def _tuner_base_url(settings: dict[str, Any]) -> str:
    return f"http://{normalize_host(settings['tuner_host'])}:{settings.get('tuner_port', 80)}"


def raw_stream_url(settings: dict[str, Any], channel_number: str) -> str:
    """The tuner's own raw MPEG-TS stream URL for a channel (port 5004,
    fixed by the HDHomeRun HTTP API — distinct from the discovery/JSON API
    port configured via `tuner_port`)."""
    host = normalize_host(settings["tuner_host"])
    return f"http://{host}:5004/auto/v{channel_number}"


def tuner_transcode_url(settings: dict[str, Any], channel_number: str, profile: str) -> str:
    """The tuner's *hardware-transcoded* stream URL for a channel — same
    endpoint as `raw_stream_url`, with HDHomeRun's own `?transcode=<profile>`
    appended (https://info.hdhomerun.com/info/http_api#transcode_profiles).

    Only EXTEND-model tuners have the transcoder chip behind this; see
    `probe_tuner_transcode_support`. `profile` is one of HDHomeRun's own
    profile names (`heavy`, `mobile`, `internet540`, `internet480`,
    `internet360`, `internet240`), not validated here — an unsupported
    profile string just fails the same way an unsupported device does (the
    caller's real capture attempt fails to produce data).
    """
    return f"{raw_stream_url(settings, channel_number)}?transcode={profile}"


def _dvr_base_url(settings: dict[str, Any]) -> str:
    host = settings.get("dvr_host") or settings.get("tuner_host", "")
    port = settings.get("dvr_port") or 59090
    return f"http://{normalize_host(host)}:{port}"


def _on_dvr_host(settings: dict[str, Any], url: str) -> str:
    """A URL the DVR reported about itself, on the host it is configured as.

    Devices answer over plain HTTP, so what they report is not a reason to
    contact some other host. The configured name also stays right when the
    device reports an address it can't be reached on from here.
    """
    base = _dvr_base_url(settings)
    try:
        parts = urlsplit(urljoin(f"{base}/", url))
        port = parts.port
    except ValueError as exc:
        raise HDHomeRunError(f"The DVR reported an invalid URL: {url}") from exc
    if parts.scheme not in ("http", "https"):
        raise HDHomeRunError(f"The DVR reported a URL that isn't HTTP: {url}")
    host = urlsplit(base).hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return urlunsplit((parts.scheme, f"{host}:{port}" if port else host, parts.path, parts.query, ""))


def resolve_recording_url(settings: dict[str, Any], url: str) -> str:
    """A recording/tuner-relative `play_url` resolved to a fully-qualified URL.

    Shared by every route that needs to actually reach the bytes a
    recording entry's `play_url` points at (streaming, probing, caption/
    thumbnail generation) — previously duplicated inline in
    app/api/hdhomerun.py's /recording-stream route.
    """
    if url.startswith("/"):
        if url.startswith("/auto/v"):
            tuner_host = normalize_host(settings.get("tuner_host", ""))
            return f"http://{tuner_host}:5004{url}"
        dvr_host = normalize_host(settings.get("dvr_host") or settings.get("tuner_host", ""))
        port = settings.get("dvr_port") or 59090
        return f"http://{dvr_host}:{port}{url}"
    if not url.startswith("http"):
        dvr_host = normalize_host(settings.get("dvr_host") or settings.get("tuner_host", ""))
        port = settings.get("dvr_port") or 59090
        return f"http://{dvr_host}:{port}/{url}"
    # A fully-qualified URL only ever legitimately points at one of the
    # devices this deployment is configured for (the tuner or the DVR
    # host) - it reaches an outbound fetch (recording-stream proxy) or an
    # ffmpeg/ffprobe input with no other check downstream. Since `url` is
    # client-supplied at request time (not re-derived server-side from
    # list_recordings()), trusting an arbitrary http(s) URL here would be
    # an SSRF: any authenticated household member could point the backend
    # at an internal/LAN service of their choosing.
    allowed_hosts = {
        normalize_host(settings.get("tuner_host", "")),
        normalize_host(settings.get("dvr_host", "") or settings.get("tuner_host", "")),
    }
    allowed_hosts.discard("")
    requested_host = normalize_host(urlsplit(url).hostname or "")
    if not requested_host or requested_host not in allowed_hosts:
        raise HDHomeRunError(f"Refusing to resolve recording URL with untrusted host: {requested_host or url}")
    return url


async def _get_json(url: str) -> Any:
    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        raise HDHomeRunError(f"Could not reach {url}: {exc}") from exc
    if response.status_code >= 400:
        raise HDHomeRunError(f"Request to {url} failed (HTTP {response.status_code}).")
    try:
        return response.json()
    except ValueError as exc:
        # e.g. the wrong port is configured and it's returning something
        # other than JSON (a video stream, an HTML error page, etc).
        raise HDHomeRunError(f"Unexpected (non-JSON) response from {url}: {exc}") from exc
