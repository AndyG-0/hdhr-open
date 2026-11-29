"""Which clients are streaming from the DVR host, read over SSH."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from typing import Any

import asyncssh

from app.integrations.hdhomerun.base import HDHomeRunError, is_dvr_ssh_configured, normalize_host
from app.integrations.hdhomerun.tuner import resolve_hostname
from app.storage import db
from app.storage.cache import cache

logger = logging.getLogger(__name__)


def _dvr_ssh_endpoint(settings: dict[str, Any]) -> str:
    return f"{normalize_host(settings.get('dvr_ssh_host') or '')}:{int(settings.get('dvr_ssh_port') or 22)}"


def _remembered_host_key(settings: dict[str, Any]) -> asyncssh.SSHKey | None:
    """The key seen the first time this host was connected to. Stored as
    "host:port algorithm key" so pointing at another host starts over."""
    endpoint, _, public_key = (settings.get("dvr_ssh_host_key") or "").partition(" ")
    if endpoint != _dvr_ssh_endpoint(settings) or not public_key:
        return None
    return asyncssh.import_public_key(public_key)


def _remember_host_key(endpoint: str, public_key: str) -> None:
    row = db.get_network_integration("hdhomerun")
    # A connection test can be for a host that was never saved.
    if row is None or _dvr_ssh_endpoint(row["settings"]) != endpoint:
        return
    if (row["settings"].get("dvr_ssh_host_key") or "").startswith(f"{endpoint} "):
        return
    db.update_network_integration("hdhomerun", row["name"], {"dvr_ssh_host_key": f"{endpoint} {public_key}"})


async def _dvr_ssh_connect(settings: dict[str, Any]) -> asyncssh.SSHClientConnection:
    """Trust on first use: the host's key is remembered the first time and any
    other key is refused after that, before any credential is sent."""
    key = settings.get("dvr_ssh_key") or None
    host_key = _remembered_host_key(settings)
    conn = await asyncssh.connect(
        normalize_host(settings["dvr_ssh_host"]),
        port=int(settings.get("dvr_ssh_port") or 22),
        username=settings.get("dvr_ssh_username") or None,
        password=settings.get("dvr_ssh_password") or None,
        client_keys=[asyncssh.import_private_key(key)] if key else None,
        known_hosts=([host_key], [], []) if host_key is not None else None,
    )
    if host_key is None:
        seen = conn.get_server_host_key()
        if seen is not None:
            public_key = " ".join(seen.export_public_key().decode().split()[:2])
            await asyncio.to_thread(_remember_host_key, _dvr_ssh_endpoint(settings), public_key)
    return conn


async def test_dvr_ssh_connection(settings: dict[str, Any]) -> str:
    if not is_dvr_ssh_configured(settings):
        raise HDHomeRunError("DVR SSH monitoring is not configured")
    try:
        conn = await asyncio.wait_for(_dvr_ssh_connect(settings), timeout=5.0)
    except asyncssh.HostKeyNotVerifiable as exc:
        raise HDHomeRunError(
            f"{settings.get('dvr_ssh_host')} presented a different SSH host key than before. "
            "If you reinstalled it, forget the saved host key and try again."
        ) from exc
    except (OSError, asyncssh.Error, ValueError, TimeoutError) as exc:
        raise HDHomeRunError(f"Could not SSH to {settings.get('dvr_ssh_host')}: {exc}") from exc
    try:
        await asyncio.wait_for(conn.run("true", check=True), timeout=5.0)
    except (asyncssh.Error, TimeoutError) as exc:
        raise HDHomeRunError(f"SSH connected but command failed: {exc}") from exc
    finally:
        conn.close()
        with contextlib.suppress(Exception):
            await conn.wait_closed()
    return f"Connected to {settings.get('dvr_ssh_host')} via SSH"


# Socket-inspection commands to try, in order, against the DVR host's
# streaming port — ss (modern Linux), lsof (BSD/macOS-style NAS OSes), then
# netstat (oldest/most portable fallback). Each is tried only if the
# previous one wasn't found or errored, not merely because it reported zero
# current connections (that's a legitimate "nobody's watching" result).
_SSH_SOCKET_COMMANDS = (
    "ss -tnp '( sport = :{port} )'",
    "lsof -n -P -i :{port}",
    "netstat -tnp | grep :{port}",
)
_SSH_CLIENTS_CACHE_TTL_SECONDS = 10  # live connection state, not the stable


# DNS-hostname data resolve_hostname() caches for 300s — a longer TTL here
# would show stale viewers after they've disconnected.


def _parse_ssh_socket_clients(output: str, port: int) -> list[str]:
    """Extract distinct peer IPs from ss/lsof/netstat output for connections
    on `port`, tolerating the three tools' differing column layouts by just
    reading off the two IP:PORT pairs present on each matching line."""
    port_str = str(port)
    ips: list[str] = []
    for line in output.splitlines():
        pairs = re.findall(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d+)", line)
        if len(pairs) != 2:
            continue
        (ip_a, port_a), (ip_b, port_b) = pairs
        peer_ip = ip_b if port_a == port_str else ip_a if port_b == port_str else None
        if peer_ip and peer_ip not in ips:
            ips.append(peer_ip)
    return ips


async def fetch_dvr_ssh_clients(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """SSH into the DVR host and inspect who's connected to its RECORD-engine
    streaming port, to attribute an otherwise-anonymous `dvr_proxy` tuner
    client to the actual device(s) watching through it. Never raises —
    every failure (unconfigured, unreachable, no usable inspection command)
    degrades to an empty list so callers can fall back to the plain
    "HDHomeRun RECORD (<ip>)" display.
    """
    if not is_dvr_ssh_configured(settings):
        return []

    port = settings.get("dvr_port") or 50000
    cache_key = f"hdhomerun_dvr_ssh_clients:{settings.get('dvr_ssh_host')}:{port}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    result: list[dict[str, Any]] = []
    try:
        conn = await asyncio.wait_for(_dvr_ssh_connect(settings), timeout=2.0)
    except asyncssh.HostKeyNotVerifiable:
        logger.warning("DVR host %s presented a different SSH host key than before", settings.get("dvr_ssh_host"))
        cache.set(cache_key, result, _SSH_CLIENTS_CACHE_TTL_SECONDS)
        return result
    except (OSError, asyncssh.Error, ValueError, TimeoutError):
        logger.debug("Could not SSH to DVR host for client inspection", exc_info=True)
        cache.set(cache_key, result, _SSH_CLIENTS_CACHE_TTL_SECONDS)
        return result

    try:
        ips: list[str] = []
        for command_template in _SSH_SOCKET_COMMANDS:
            try:
                proc = await asyncio.wait_for(conn.run(command_template.format(port=port), check=False), timeout=2.0)
            except (asyncssh.Error, TimeoutError):
                continue
            if proc.exit_status != 0:
                continue
            stdout = proc.stdout or ""
            ips = _parse_ssh_socket_clients(stdout if isinstance(stdout, str) else stdout.decode(), port)
            break
    finally:
        conn.close()
        with contextlib.suppress(Exception):
            await conn.wait_closed()

    for ip in ips:
        result.append({"ip": ip, "hostname": await resolve_hostname(ip)})

    cache.set(cache_key, result, _SSH_CLIENTS_CACHE_TTL_SECONDS)
    return result
