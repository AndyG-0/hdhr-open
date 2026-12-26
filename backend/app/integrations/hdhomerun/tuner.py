"""The tuner itself: channel lineup, signal status, transcoder and control protocol."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import struct
import time
import zlib
from typing import Any

from app.integrations.hdhomerun.base import (
    HDHomeRunError,
    _get_json,
    _tuner_base_url,
    is_tuner_configured,
    normalize_host,
)
from app.storage.cache import cache

logger = logging.getLogger(__name__)

HDHOMERUN_TYPE_GETSET_REQ = 0x0004
HDHOMERUN_TYPE_GETSET_RPY = 0x0005
HDHOMERUN_TAG_GETSET_NAME = 0x03
HDHOMERUN_TAG_GETSET_VALUE = 0x04
HDHOMERUN_TAG_ERROR_MESSAGE = 0x05
HDHOMERUN_CONTROL_PORT = 65001

# discover.json has no documented "can this unit hardware-transcode" flag -
# only a `ModelNumber` string. EXTEND units are the HDTC-* family ("TC" for
# TransCode), which is enough to skip the real probe below on hardware
# that's obviously not EXTEND (Connect/Flex/Flex 4K) without ever touching
# the tuner. It's a heuristic, not a documented guarantee — a genuinely
# unsupported unit that happens to pass this prefilter still gets caught by
# the real-attempt failure path in app/dvr/builtin/capture.py, which is what
# actually proves support one way or the other.
_EXTEND_MODEL_PREFIX = "HDTC"
_TUNER_TRANSCODE_CACHE_PREFIX = "tuner_transcode_support:"

# How long a prefilter result (from discover.json alone) is trusted before
# re-checking - cheap to redo, but no reason to hit discover.json on every
# single watch-session start.
_TUNER_TRANSCODE_CACHE_TTL_SECONDS = 3600

# A *real* failed transcode attempt (the unit claimed EXTEND-like naming but
# the actual `?transcode=` request never produced data) is trusted for
# longer before retrying - avoids repeatedly wasting a tuning attempt on
# hardware that's already proven not to support this.
_TUNER_TRANSCODE_NEGATIVE_TTL_SECONDS = 6 * 3600


async def probe_tuner_transcode_support(settings: dict[str, Any]) -> bool:
    """Best-effort "can this tuner hardware-transcode" check, cached per
    tuner host. Never raises - any failure to even reach discover.json is
    treated as "no", consistent with every other HDHomeRun capability check
    in this module degrading to unavailable rather than surfacing an error
    for what's always an optional code path."""
    host = normalize_host(settings.get("tuner_host", ""))
    cache_key = f"{_TUNER_TRANSCODE_CACHE_PREFIX}{host}"
    cached = cache.get(cache_key)
    if cached is not None:
        return bool(cached)
    try:
        discover = await fetch_discover(settings)
    except HDHomeRunError:
        return False
    model = str(discover.get("ModelNumber") or "")
    supported = model.upper().startswith(_EXTEND_MODEL_PREFIX)
    cache.set(cache_key, supported, _TUNER_TRANSCODE_CACHE_TTL_SECONDS)
    return supported


def record_tuner_transcode_failure(settings: dict[str, Any]) -> None:
    """A real `?transcode=` capture attempt failed to produce data - cache a
    longer-lived negative result so the next watch-session start doesn't
    immediately retry the same losing attempt against this tuner host."""
    host = normalize_host(settings.get("tuner_host", ""))
    cache.set(f"{_TUNER_TRANSCODE_CACHE_PREFIX}{host}", False, _TUNER_TRANSCODE_NEGATIVE_TTL_SECONDS)


async def fetch_discover(settings: dict[str, Any]) -> dict[str, Any]:
    return await _get_json(f"{_tuner_base_url(settings)}/discover.json")


def _first_present(entry: dict[str, Any], *keys: str) -> Any:
    """Case-insensitive lookup of the first non-empty field in `entry`.

    Firmware additions to lineup.json aren't guaranteed to use a consistent
    casing (e.g. `DrmScheme` vs `DRMScheme` vs `drm_scheme`), so accept all
    variants without failing on unknown fields.
    """
    lowered = {str(k).lower(): v for k, v in entry.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return value
    return None


_DRM_SCHEMES = frozenset({"widevine", "playready", "fairplay", "clearkey"})


def _drm_dict(entry: dict[str, Any], is_drm: bool = False) -> dict[str, Any] | None:
    """Extract optional client-side DRM metadata advertised by newer firmware.

    The tuner never decrypts broadcaster DRM itself - it hands an encrypted
    stream (and, on firmware that supports it, the scheme/license details) to
    the client, which performs license acquisition and decryption through its
    own CDM (Android MediaDrm, Apple FairPlay, browser EME). Returns None when
    the lineup entry carries no usable descriptor, so older firmware behaves
    exactly as before.
    """
    # Firmware may attach DRM metadata as a nested `drm` object or as flat
    # keys on the lineup entry - read both shapes.
    nested = entry.get("drm") or entry.get("DRM")
    source = nested if isinstance(nested, dict) else entry

    scheme = _first_present(source, "DrmScheme", "DRMScheme", "drm_scheme", "DRMType", "drm_type", "scheme")
    license_url = _first_present(source, "LicenseURL", "LicenseUrl", "license_url", "DrmLicenseURL")
    manifest_url = _first_present(source, "ManifestURL", "ManifestUrl", "manifest_url", "DrmManifestURL")
    if not manifest_url and is_drm:
        # Firmware 20261223+ advertises a top-level `DashStreamURL`
        # (`?format=dashstream`) on ATSC 3.0 channels. Clear ATSC 3.0
        # channels carry it too, so it only counts as the DRM stream on a
        # channel the tuner flags as DRM.
        manifest_url = _first_present(entry, "DashStreamURL")
    init_data = _first_present(source, "InitData", "init_data", "PSSH", "pssh")
    key_system = _first_present(source, "KeySystem", "key_system")
    headers = _first_present(source, "DrmHeaders", "drm_headers", "headers")
    # FairPlay needs the deployment's application certificate (DER, base64 or
    # URL) to generate an SPC via AVContentKeyRequest.
    certificate = _first_present(source, "Certificate", "DrmCertificate", "certificate")
    certificate_url = _first_present(source, "CertificateURL", "CertificateUrl", "certificate_url")

    normalized_scheme = str(scheme).strip().lower().replace("-", "") if scheme else None
    if normalized_scheme not in _DRM_SCHEMES and not (license_url or manifest_url or key_system):
        return None

    result: dict[str, Any] = {
        "scheme": normalized_scheme if normalized_scheme in _DRM_SCHEMES else None,
        "license_url": str(license_url) if license_url else None,
        "manifest_url": str(manifest_url) if manifest_url else None,
        "init_data": str(init_data) if init_data else None,
        "key_system": str(key_system) if key_system else None,
        "certificate": str(certificate) if certificate else None,
        "certificate_url": str(certificate_url) if certificate_url else None,
    }
    if isinstance(headers, dict):
        result["headers"] = {str(k): str(v) for k, v in headers.items()}
    return result


def _channel_dict(entry: dict[str, Any]) -> dict[str, Any]:
    tags = entry.get("Tags", "")
    is_drm = bool(entry.get("DRM")) or "drm" in tags
    result = {
        "channel_number": entry.get("GuideNumber", ""),
        "name": entry.get("GuideName", ""),
        "is_hd": bool(entry.get("HD")) or "hd" in tags,
        "is_drm": is_drm,
        "stream_url": entry.get("URL", ""),
        "affiliate": entry.get("Affiliate"),
    }
    drm = _drm_dict(entry, is_drm)
    if drm is not None:
        result["drm"] = drm
    return result


async def fetch_lineup(settings: dict[str, Any]) -> list[dict[str, Any]]:
    data = await _get_json(f"{_tuner_base_url(settings)}/lineup.json")
    return [_channel_dict(entry) for entry in data or []]


def _tuner_status_dict(entry: dict[str, Any], index: int) -> dict[str, Any]:
    # Field names vary by firmware/model and aren't fully documented — read
    # everything defensively so an unexpected shape degrades to missing
    # fields rather than raising.
    target_ip = entry.get("TargetIP")
    if target_ip == "none":
        target_ip = None
    return {
        "index": index,
        "resource": entry.get("Resource") or f"tuner{index}",
        "in_use": bool(entry.get("VctNumber") or target_ip),
        "channel_number": entry.get("VctNumber"),
        "channel_name": entry.get("VctName"),
        "target_ip": target_ip,
        "signal_strength_percent": entry.get("SignalStrengthPercent"),
        "signal_quality_percent": entry.get("SignalQualityPercent"),
        "symbol_quality_percent": entry.get("SymbolQualityPercent"),
        "network_rate_bps": entry.get("NetworkRate") or entry.get("NetworkRateBps"),
    }


async def fetch_tuner_status(settings: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        data = await _get_json(f"{_tuner_base_url(settings)}/status.json")
    except HDHomeRunError:
        logger.debug("Could not fetch tuner status.json", exc_info=True)
        return []
    if not isinstance(data, list):
        return []
    return [_tuner_status_dict(entry, index) for index, entry in enumerate(data)]


def _encode_tlv(tag: int, value: bytes) -> bytes:
    length = len(value)
    if length < 0x80:
        len_bytes = bytes([length])
    else:
        len_bytes = bytes([0x80 | (length & 0x7F), length >> 7])
    return bytes([tag]) + len_bytes + value


def _parse_tlv_dict(payload: bytes) -> dict[int, bytes]:
    result: dict[int, bytes] = {}
    idx = 0
    while idx < len(payload):
        tag = payload[idx]
        idx += 1
        if idx >= len(payload):
            break
        length = payload[idx]
        idx += 1
        if length & 0x80:
            if idx >= len(payload):
                break
            length = (length & 0x7F) | (payload[idx] << 7)
            idx += 1
        if idx + length > len(payload):
            break
        value = payload[idx : idx + length]
        idx += length
        result[tag] = value
    return result


def _build_getset_req_packet(name: str, value: str | None = None) -> bytes:
    payload = _encode_tlv(HDHOMERUN_TAG_GETSET_NAME, name.encode("ascii") + b"\x00")
    if value is not None:
        payload += _encode_tlv(HDHOMERUN_TAG_GETSET_VALUE, value.encode("ascii") + b"\x00")
    header = struct.pack(">HH", HDHOMERUN_TYPE_GETSET_REQ, len(payload))
    packet_without_crc = header + payload
    crc = zlib.crc32(packet_without_crc) & 0xFFFFFFFF
    return packet_without_crc + struct.pack("<I", crc)


async def set_tuner_variable(settings: dict[str, Any], variable: str, value: str, timeout: float = 3.0) -> bool:
    """Send a native GETSET command to the HDHomeRun hardware over TCP port 65001,
    with fallback to hdhomerun_config CLI if available."""
    if not is_tuner_configured(settings):
        return False
    host = normalize_host(settings["tuner_host"])
    port = HDHOMERUN_CONTROL_PORT
    req_pkt = _build_getset_req_packet(variable, value)

    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        try:
            writer.write(req_pkt)
            await writer.drain()
            header = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
            pkt_type, payload_len = struct.unpack(">HH", header)
            payload = await asyncio.wait_for(reader.readexactly(payload_len), timeout=timeout)
            _crc_bytes = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
            if pkt_type == HDHOMERUN_TYPE_GETSET_RPY:
                tlvs = _parse_tlv_dict(payload)
                if HDHOMERUN_TAG_ERROR_MESSAGE in tlvs:
                    err_msg = tlvs[HDHOMERUN_TAG_ERROR_MESSAGE].decode("ascii", errors="replace").rstrip("\x00")
                    logger.warning("HDHomeRun command (%s = %s) rejected by %s: %s", variable, value, host, err_msg)
                    return False
                val_msg = tlvs.get(HDHOMERUN_TAG_GETSET_VALUE, b"").decode("ascii", errors="replace").rstrip("\x00")
                logger.info(
                    "Successfully set HDHomeRun variable %s = %s on %s (reply: %s)", variable, value, host, val_msg
                )
                return True
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
    except Exception as exc:
        logger.debug("Native control command (%s = %s) to %s:%s failed: %s", variable, value, host, port, exc)

    # Fallback to hdhomerun_config CLI if installed
    try:
        proc = await asyncio.create_subprocess_exec(
            "hdhomerun_config",
            host,
            "set",
            variable,
            value,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(proc.communicate(), timeout=timeout)
        if proc.returncode == 0:
            logger.info("Successfully set HDHomeRun variable %s = %s via hdhomerun_config on %s", variable, value, host)
            return True
    except (FileNotFoundError, OSError, TimeoutError):
        pass

    return False


async def release_hardware_tuner(settings: dict[str, Any], tuner_index: int) -> bool:
    """Clear lock, channel, and target on a physical HDHomeRun tuner unit, releasing any lock or stream."""
    # 1. Force-release any lockkey held by a client/DVR engine
    lock_ok = await set_tuner_variable(settings, f"/tuner{tuner_index}/lockkey", "force")
    # 2. Stop network streaming target
    target_ok = await set_tuner_variable(settings, f"/tuner{tuner_index}/target", "none")
    # 3. Clear physical channel frequency
    channel_ok = await set_tuner_variable(settings, f"/tuner{tuner_index}/channel", "none")
    # 4. Clear virtual channel number
    vchannel_ok = await set_tuner_variable(settings, f"/tuner{tuner_index}/vchannel", "none")
    return lock_ok or target_ok or channel_ok or vchannel_ok


_DNS_CACHE: dict[str, tuple[str | None, float]] = {}
_DNS_CACHE_TTL = 300.0  # 5 minutes


async def resolve_hostname(ip: str | None) -> str | None:
    """Asynchronously resolve IP address to hostname with a 1-second timeout and caching."""
    if not ip or ip in ("127.0.0.1", "::1", "none"):
        return None

    clean_ip = ip
    if "://" in clean_ip:
        clean_ip = clean_ip.split("://", 1)[1]
    if ":" in clean_ip and not clean_ip.startswith("["):
        clean_ip = clean_ip.split(":", 1)[0]
    clean_ip = clean_ip.strip("[]")

    now = time.time()
    cached = _DNS_CACHE.get(clean_ip)
    if cached and now < cached[1]:
        return cached[0]

    def _lookup() -> str | None:
        try:
            name, _, _ = socket.gethostbyaddr(clean_ip)
            return name
        except (socket.herror, socket.gaierror, OSError):
            return None

    try:
        hostname = await asyncio.wait_for(asyncio.to_thread(_lookup), timeout=1.0)
    except Exception:
        hostname = None

    _DNS_CACHE[clean_ip] = (hostname, now + _DNS_CACHE_TTL)
    return hostname


async def test_tuner_connection(settings: dict[str, Any]) -> str:
    discover = await fetch_discover(settings)
    return discover.get("FriendlyName", "HDHomeRun")
