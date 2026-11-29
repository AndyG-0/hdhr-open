"""The DVR host's SSH key is remembered on first use and checked afterwards,
against a real asyncssh server."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import asyncssh
import pytest

from app.integrations import hdhomerun_client
from app.storage import db


class _Server(asyncssh.SSHServer):
    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        _Server.passwords.append(password)
        return True

    passwords: list[str] = []


@contextlib.asynccontextmanager
async def _ssh_server(key: asyncssh.SSHKey, port: int = 0) -> AsyncIterator[int]:
    _Server.passwords = []
    server = await asyncssh.create_server(
        _Server, "127.0.0.1", port, server_host_keys=[key], process_factory=lambda process: process.exit(0)
    )
    try:
        yield server.get_port()
    finally:
        server.close()
        await server.wait_closed()


def _save(port: int, **extra: Any) -> dict[str, Any]:
    settings = {
        "dvr_ssh_enabled": True,
        "dvr_ssh_host": "127.0.0.1",
        "dvr_ssh_port": port,
        "dvr_ssh_username": "root",
        "dvr_ssh_password": "hunter2",
        **extra,
    }
    db.save_network_integration("hdhomerun", "hdhomerun", "HDHomeRun", settings)
    return settings


def _stored() -> dict[str, Any]:
    row = db.get_network_integration("hdhomerun")
    assert row is not None
    return row["settings"]


async def test_first_connection_remembers_the_host_key(tmp_db):
    key = asyncssh.generate_private_key("ssh-ed25519")
    async with _ssh_server(key) as port:
        await hdhomerun_client.test_dvr_ssh_connection(_save(port))

        public = key.export_public_key().decode().split()[:2]
        assert _stored()["dvr_ssh_host_key"] == f"127.0.0.1:{port} {' '.join(public)}"
        # And the remembered key is accepted from then on.
        await hdhomerun_client.test_dvr_ssh_connection(_stored())


async def test_a_changed_host_key_is_refused_before_the_password_is_sent(tmp_db):
    async with _ssh_server(asyncssh.generate_private_key("ssh-ed25519")) as port:
        await hdhomerun_client.test_dvr_ssh_connection(_save(port))

    async with _ssh_server(asyncssh.generate_private_key("ssh-ed25519"), port):
        with pytest.raises(hdhomerun_client.HDHomeRunError, match="host key"):
            await hdhomerun_client.test_dvr_ssh_connection(_stored())
        assert _Server.passwords == []


async def test_a_key_remembered_for_another_host_is_not_applied(tmp_db):
    other = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode().strip()
    async with _ssh_server(asyncssh.generate_private_key("ssh-ed25519")) as port:
        settings = _save(port, dvr_ssh_host_key=f"old.local:22 {other}")
        await hdhomerun_client.test_dvr_ssh_connection(settings)
        assert _stored()["dvr_ssh_host_key"].startswith(f"127.0.0.1:{port} ")


async def test_testing_an_unsaved_host_remembers_nothing(tmp_db):
    async with _ssh_server(asyncssh.generate_private_key("ssh-ed25519")) as port:
        settings = _save(port)
        _save(1)
        await hdhomerun_client.test_dvr_ssh_connection(settings)
        assert "dvr_ssh_host_key" not in _stored()
