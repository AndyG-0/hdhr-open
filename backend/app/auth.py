"""User identity: PIN hashing, session cookies, and the FastAPI
dependencies that resolve "who is asking" for each request.

Deliberately lightweight — this is a profile picker for a shared household
screen, not an internet-facing account system. See PIN handling below for
the threat model this is sized for.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, HTTPException, Request, Response
from starlette.requests import HTTPConnection

from app.config import settings
from app.storage.db import get_auth_token_by_hash, get_session, get_user, touch_auth_token
from app.tokens import hash_token

# [0-9], not \d: pydantic's regex engine matches any Unicode digit with \d.
PIN_PATTERN = r"^[0-9]{4,8}$"
# "" clears an existing PIN, the same convention as settings' secrets.
PIN_OR_CLEAR_PATTERN = r"^$|^[0-9]{4,8}$"

SESSION_COOKIE_MAX_AGE = 60 * 60 * 24 * 90  # 90 days — long enough a kiosk screen doesn't re-prompt often

# PBKDF2-HMAC-SHA256 with 210k iterations (OWASP's current baseline for that
# combination) protects a short PIN behind a self-hosted, LAN-scoped app —
# no argon2/bcrypt dependency is justified for this threat model, and this
# stays stdlib-only like the rest of the backend.
_PBKDF2_ITERATIONS = 210_000


def hash_pin(pin: str) -> tuple[str, str, int]:
    """Returns (hash_hex, salt_hex, iterations) for storage."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return digest.hex(), salt.hex(), _PBKDF2_ITERATIONS


def verify_pin(pin: str, pin_hash: str, pin_salt: str, iterations: int) -> bool:
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(pin_salt), iterations)
    return hmac.compare_digest(digest.hex(), pin_hash)


# In-memory sliding-window lockout for PIN login. A household kiosk doesn't
# need a durable/DB-backed counter (a backend restart clearing it is fine).
# Two limits: a tight one per profile *and* client address, so one device
# guessing doesn't lock the owner out of their own profile elsewhere, and a
# looser, longer one per profile so spreading guesses over many addresses
# doesn't get around the first.
_MAX_FAILED_ATTEMPTS = 5
_LOCKOUT_WINDOW_SECONDS = 60.0
_failed_attempts: dict[str, list[float]] = {}
_MAX_FAILED_ATTEMPTS_PER_PROFILE = 20
_PROFILE_LOCKOUT_WINDOW_SECONDS = 900.0
_profile_failed_attempts: dict[str, list[float]] = {}

# Self-signups per client address, when an admin has opened them.
_MAX_SIGNUPS = 10
_SIGNUP_WINDOW_SECONDS = 3600.0
_signups: dict[str, list[float]] = {}

# Same in-memory sliding-window shape, keyed by client IP instead of user_id,
# guarding get_current_user's bearer-token/session-cookie resolution against
# a scripted credential-stuffing loop. Much higher threshold and shared
# window since this guards a per-request path, not a manual PIN pad.
_IP_MAX_FAILED_ATTEMPTS = 200
_ip_failed_attempts: dict[str, list[float]] = {}

# _recent_failures only prunes the one key it's asked about, so a key that
# fails once and is never retried would otherwise sit in the dict forever.
# This bounds that growth (e.g. a scripted probe cycling through many
# distinct bogus user_ids or source IPs) by sweeping every key on a timer
# instead of only the one currently being read/written.
_SWEEP_INTERVAL_SECONDS = 300.0
_last_sweep_at = 0.0


def _recent_failures(store: dict[str, list[float]], key: str, window_seconds: float) -> list[float]:
    attempts = store.get(key)
    if not attempts:
        return []
    cutoff = time.monotonic() - window_seconds
    fresh = [t for t in attempts if t >= cutoff]
    if fresh:
        store[key] = fresh
    else:
        store.pop(key, None)
    return fresh


def _record_failure(store: dict[str, list[float]], key: str, window_seconds: float) -> None:
    _recent_failures(store, key, window_seconds)
    store.setdefault(key, []).append(time.monotonic())
    _sweep_stale_entries_if_due()


def _sweep_stale_entries_if_due() -> None:
    global _last_sweep_at
    now = time.monotonic()
    if now - _last_sweep_at < _SWEEP_INTERVAL_SECONDS:
        return
    _last_sweep_at = now
    for store, window_seconds in (
        (_failed_attempts, _LOCKOUT_WINDOW_SECONDS),
        (_profile_failed_attempts, _PROFILE_LOCKOUT_WINDOW_SECONDS),
        (_signups, _SIGNUP_WINDOW_SECONDS),
        (_ip_failed_attempts, _LOCKOUT_WINDOW_SECONDS),
    ):
        cutoff = now - window_seconds
        for key in [k for k, attempts in store.items() if not any(t >= cutoff for t in attempts)]:
            store.pop(key, None)


def client_address(request: Request) -> str:
    """The caller's address. Behind a reverse proxy this is the proxy's unless
    uvicorn is told to trust its forwarded headers (FORWARDED_ALLOW_IPS)."""
    return request.client.host if request.client else "unknown"


def _login_key(user_id: str, client_ip: str) -> str:
    return f"{user_id}|{client_ip}"


def is_locked_out(user_id: str, client_ip: str) -> bool:
    here = _recent_failures(_failed_attempts, _login_key(user_id, client_ip), _LOCKOUT_WINDOW_SECONDS)
    anywhere = _recent_failures(_profile_failed_attempts, user_id, _PROFILE_LOCKOUT_WINDOW_SECONDS)
    return len(here) >= _MAX_FAILED_ATTEMPTS or len(anywhere) >= _MAX_FAILED_ATTEMPTS_PER_PROFILE


def record_failed_login(user_id: str, client_ip: str) -> None:
    _record_failure(_failed_attempts, _login_key(user_id, client_ip), _LOCKOUT_WINDOW_SECONDS)
    _record_failure(_profile_failed_attempts, user_id, _PROFILE_LOCKOUT_WINDOW_SECONDS)


def record_successful_login(user_id: str, client_ip: str) -> None:
    _failed_attempts.pop(_login_key(user_id, client_ip), None)
    # Only this attempt comes off the profile-wide count: the owner logging in
    # must not hand someone guessing elsewhere a fresh allowance.
    attempts = _profile_failed_attempts.get(user_id)
    if attempts:
        attempts.pop()


def claim_signup(client_ip: str) -> bool:
    """Count a self-signup attempt; False once this address has used its allowance."""
    if len(_recent_failures(_signups, client_ip, _SIGNUP_WINDOW_SECONDS)) >= _MAX_SIGNUPS:
        return False
    _record_failure(_signups, client_ip, _SIGNUP_WINDOW_SECONDS)
    return True


def _is_ip_locked_out(client_ip: str) -> bool:
    return len(_recent_failures(_ip_failed_attempts, client_ip, _LOCKOUT_WINDOW_SECONDS)) >= _IP_MAX_FAILED_ATTEMPTS


def _record_ip_failure(client_ip: str) -> None:
    _record_failure(_ip_failed_attempts, client_ip, _LOCKOUT_WINDOW_SECONDS)


async def pin_fields(pin: str | None) -> dict[str, Any]:
    """The user columns for `pin` (empty or None: no PIN). Hashing runs off
    the event loop, since PBKDF2 is slow on purpose."""
    if not pin:
        return {"pin_hash": None, "pin_salt": None, "pin_iterations": None}
    pin_hash, pin_salt, pin_iterations = await asyncio.to_thread(hash_pin, pin)
    return {"pin_hash": pin_hash, "pin_salt": pin_salt, "pin_iterations": pin_iterations}


def caller_credentials(request: Request) -> dict[str, str | None]:
    """The session or token this request authenticated with, as the `keep_*`
    arguments of `update_account`."""
    return {
        "keep_session_id": getattr(request.state, "session_id", None),
        "keep_token_id": getattr(request.state, "auth_token_id", None),
    }


def new_token() -> str:
    """A random, unguessable credential: a bearer token or a session cookie's
    value. Only its hash is stored.
    """
    return secrets.token_urlsafe(32)


def session_cookie(conn: HTTPConnection) -> str | None:
    """The session cookie's value on a request or WebSocket, if any. The
    cookie's name comes from `settings.session_cookie_name`."""
    return conn.cookies.get(settings.session_cookie_name)


def set_session_cookie(response: Response, session_id: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        session_id,
        max_age=SESSION_COOKIE_MAX_AGE,
        httponly=True,
        samesite=settings.cookie_samesite,
        secure=settings.cookie_secure,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        settings.session_cookie_name,
        httponly=True,
        samesite=settings.cookie_samesite,
        secure=settings.cookie_secure,
    )


async def get_live_session(conn: HTTPConnection) -> dict[str, Any] | None:
    """The unexpired session row for the session cookie on a request or
    WebSocket, or None. Expired rows stay in the table until the next login
    sweeps them, so every cookie check must go through here."""
    session_id = session_cookie(conn)
    session = await asyncio.to_thread(get_session, session_id) if session_id else None
    if session is None or session["expires_at"] < datetime.now(UTC).isoformat():
        return None
    return session


async def get_current_session(request: Request) -> dict[str, Any]:
    session = await get_live_session(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return session


_BEARER_PREFIX = "bearer "


async def _resolve_bearer_token(request: Request) -> dict[str, Any] | None:
    """Resolves an `Authorization: Bearer ...` header to its auth_tokens row.

    Returns None (falls through to cookie auth) when the header is absent —
    a native client that authenticates this way never has to also carry the
    session/device cookies. An invalid or revoked token raises rather than
    falling through, so a stale token fails loudly instead of silently
    downgrading to an unrelated cookie session.
    """
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith(_BEARER_PREFIX):
        return None
    token = header[len(_BEARER_PREFIX) :].strip()
    token_row = await asyncio.to_thread(get_auth_token_by_hash, hash_token(token)) if token else None
    if token_row is None:
        raise HTTPException(status_code=401, detail="Invalid or revoked token")
    await asyncio.to_thread(touch_auth_token, token_row["id"], datetime.now(UTC).isoformat())
    return token_row


async def get_current_user(request: Request) -> dict[str, Any]:
    client_ip = client_address(request)
    if _is_ip_locked_out(client_ip):
        raise HTTPException(status_code=429, detail="Too many failed auth attempts, try again shortly")
    try:
        token_row = await _resolve_bearer_token(request)
        if token_row is not None:
            user_id = token_row["user_id"]
            request.state.auth_token_id = token_row["id"]
        else:
            session = await get_current_session(request)
            user_id = session["user_id"]
            request.state.session_id = session["id"]
        user = await asyncio.to_thread(get_user, user_id)
        if user is None:
            raise HTTPException(status_code=401, detail="Not logged in")
    except HTTPException as exc:
        if exc.status_code != 429:
            _record_ip_failure(client_ip)
        raise
    return user


async def get_current_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def session_expiry() -> str:
    return (datetime.now(UTC) + timedelta(seconds=SESSION_COOKIE_MAX_AGE)).isoformat()


def may_control(owner_id: str | None, user: dict[str, Any]) -> bool:
    """Whether `user` may act on a session started by `owner_id`. Admins may
    act on anyone's, so a stuck tuner can be freed."""
    return owner_id is None or owner_id == user["id"] or user["role"] == "admin"
