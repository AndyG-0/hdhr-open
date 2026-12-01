from __future__ import annotations

import os
import socket
import tempfile
from unittest.mock import AsyncMock

import pytest

# Importing the app opens its log files, so this has to be set before that.
_log_dir = tempfile.TemporaryDirectory(prefix="hdhr-open-test-logs-", ignore_cleanup_errors=True)
os.environ["LOG_DIR"] = _log_dir.name

from app import auth, config, crypto, hls_streaming, subprocess_streaming
from app.dvr.builtin import poster_lookup
from app.integrations import espn, league_logos, thesportsdb, thesportsdb_limits
from app.storage import db
from app.storage.cache import cache

_LOCAL_HOSTS = {None, "", "localhost", "127.0.0.1", "::1", "0.0.0.0", "testserver"}  # noqa: S104
_network_attempts: list[str] = []


def _refuse_network(host: object) -> None:
    if isinstance(host, bytes):
        host = host.decode()
    if host not in _LOCAL_HOSTS:
        _network_attempts.append(str(host))
        raise OSError(f"Tests must not use the network (tried to reach {host})")


def _block_network() -> None:
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect

    def getaddrinfo(host, *args, **kwargs):
        _refuse_network(host)
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):
        if isinstance(address, tuple):
            _refuse_network(address[0])
        return real_connect(self, address)

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect


_block_network()


@pytest.fixture(autouse=True)
def _fail_on_network_use():
    """The app treats a failed lookup as "nothing found", so a test that forgets
    to stub one would still pass. Not a patch per test: a background task may
    outlive the one that started it."""
    _network_attempts.clear()
    yield
    assert not _network_attempts, f"Not stubbed: {', '.join(_network_attempts)}"


@pytest.fixture
def no_poster_search(monkeypatch):
    """Finds no poster online, for tests that aren't about posters."""
    monkeypatch.setattr(thesportsdb, "search_sports_poster", AsyncMock(return_value=None))


@pytest.fixture(autouse=True)
def _reset_shared_state():
    """The TTL cache, PIN-login lockout tracker, and recent-stream-failure
    cache are process-wide singletons; tests must not leak cached values
    into each other."""
    cache._store.clear()
    auth._failed_attempts.clear()
    auth._profile_failed_attempts.clear()
    auth._signups.clear()
    auth._ip_failed_attempts.clear()
    auth._last_sweep_at = 0.0
    subprocess_streaming._recent_stream_failures.clear()
    thesportsdb_limits.reset()
    espn.reset()
    poster_lookup._logo_asked_at.clear()
    yield
    cache._store.clear()
    auth._failed_attempts.clear()
    auth._profile_failed_attempts.clear()
    auth._signups.clear()
    auth._ip_failed_attempts.clear()
    auth._last_sweep_at = 0.0
    subprocess_streaming._recent_stream_failures.clear()
    thesportsdb_limits.reset()
    espn.reset()
    poster_lookup._logo_asked_at.clear()


@pytest.fixture(autouse=True)
def _reset_ambient_settings(monkeypatch):
    """`app.config.settings` is a process-wide singleton loaded once from
    `.env` at import time. A developer's local `.env` commonly carries real
    provider API keys for manual testing, so tests must not see them —
    otherwise results (e.g. `has_<key>` flags) depend on whichever secrets
    happen to be configured on the machine running the suite."""
    for key in config.APP_SETTINGS_KEYS:
        monkeypatch.setattr(config.settings, key, config.Settings.model_fields[key].default, raising=False)


@pytest.fixture(autouse=True)
def _isolate_hls_session_dir(tmp_path, monkeypatch):
    """app.hls_streaming imports HLS_SESSION_DIR as a bound name (`from
    app.config import HLS_SESSION_DIR`), so isolating it requires patching
    hls_streaming.HLS_SESSION_DIR directly - patching config.HLS_SESSION_DIR
    would not be visible here. Autouse because a test that forgets to mock
    hls_streaming.allocate_session_dir() (this already happened once, see
    test_api_dvr_builtin.py's HLS tests) would otherwise create real
    directories under the real backend/hls_sessions/ on every run."""
    session_dir = tmp_path / "hls_sessions"
    session_dir.mkdir()
    monkeypatch.setattr(hls_streaming, "HLS_SESSION_DIR", session_dir)


@pytest.fixture(autouse=True)
def _isolate_league_logos(tmp_path, monkeypatch):
    monkeypatch.setattr(league_logos, "LOGO_DIR", tmp_path / "league_logos")


@pytest.fixture(autouse=True)
def _isolate_recordings_dir(tmp_path, monkeypatch):
    """app.api.dvr_streaming constrains a client-supplied recording `url` to
    resolve inside RECORDINGS_DIR before treating it as a local file path
    (see _resolve_target_media_url) - tests that build a fake recording file
    under tmp_path need RECORDINGS_DIR pointed there too, or that
    containment check would reject them the same way it rejects a real
    attacker-supplied path outside the real recordings directory. dvr_streaming
    reads config.RECORDINGS_DIR as a module attribute at call time (not a
    bound import), so patching it here is enough - no per-module patching
    needed the way HLS_SESSION_DIR above requires."""
    monkeypatch.setattr(config, "RECORDINGS_DIR", tmp_path)


@pytest.fixture
def open_signup(tmp_db):
    """A household past setup whose admin allows self-signup, for tests that
    create their profiles through `POST /api/users`."""
    db.create_user("admin", "Admin", None, "hash", "00", 1, "2026-01-01T00:00:00Z", role="admin")
    db.save_app_settings({"allow_self_signup": "true"})


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Point app.storage.db at an isolated sqlite file for this test.

    Also isolates the secret-encryption key (app.crypto) to the same tmp
    dir — otherwise every test process would share (and create on disk) the
    real backend/secret.key file, and a key generated by one test run would
    silently make ciphertext from a previous run undecryptable.
    """
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(crypto, "SECRET_KEY_PATH", tmp_path / "secret.key")
    crypto.reset_key_cache()
    db.init_db()
    return db_path
