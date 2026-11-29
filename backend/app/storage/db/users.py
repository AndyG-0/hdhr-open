"""Users, sessions, auth tokens, and per-user preferences.

No FK constraints here (no table in `connection._SCHEMA` uses one, and
`_connect()` never sets `PRAGMA foreign_keys=ON`). Cascades on delete are
driven by the two registries below instead of a hand-written DELETE per
table.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.storage.db.connection import _connect, _upsert, _validate_update_columns
from app.tokens import hash_token


class AccountRuleError(Exception):
    """A change that would break an account invariant; the message is safe to show."""


# Allow-list for the dynamic `UPDATE ... SET {columns}` helper below
# (update_user), which builds its SQL from **fields keys. No caller passes
# attacker-controlled key names today, but update_user (via app/api/users.py)
# already builds its kwargs from a Pydantic model's `model_dump()` rather
# than literal field names — this guards against a future caller doing that
# with an unvalidated dict. `id`/`created_at` are deliberately excluded:
# update_user is never called with those.
_USER_UPDATABLE_COLUMNS = frozenset({"name", "avatar", "pin_hash", "pin_salt", "pin_iterations", "role"})

_USER_SCOPED_TABLES: tuple[tuple[str, str], ...] = (
    ("sessions", "user_id"),
    ("auth_tokens", "user_id"),
    ("user_preferences", "user_id"),
)


def create_user(
    id: str,
    name: str,
    avatar: str | None,
    pin_hash: str | None,
    pin_salt: str | None,
    pin_iterations: int | None,
    created_at: str,
    role: str = "member",
) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO users (id, name, avatar, pin_hash, pin_salt, pin_iterations, created_at, role) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (id, name, avatar, pin_hash, pin_salt, pin_iterations, created_at, role),
        )


def create_first_admin(
    id: str, name: str, avatar: str | None, pin_hash: str, pin_salt: str, pin_iterations: int, created_at: str
) -> bool:
    """Create the initial admin, or return False if any profile already exists.

    One statement, so two setup requests racing each other can't both win.
    """
    with _connect() as conn:
        cursor = conn.execute(
            "INSERT INTO users (id, name, avatar, pin_hash, pin_salt, pin_iterations, created_at, role) "
            "SELECT ?, ?, ?, ?, ?, ?, ?, 'admin' WHERE NOT EXISTS (SELECT 1 FROM users)",
            (id, name, avatar, pin_hash, pin_salt, pin_iterations, created_at),
        )
        return cursor.rowcount == 1


def get_user(user_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return None if row is None else dict(row)


def list_users() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
    return [dict(row) for row in rows]


def update_user(user_id: str, **fields: Any) -> None:
    if not fields:
        return
    _validate_update_columns("users", _USER_UPDATABLE_COLUMNS, fields)
    columns = ", ".join(f"{key} = ?" for key in fields)
    with _connect() as conn:
        conn.execute(f"UPDATE users SET {columns} WHERE id = ?", (*fields.values(), user_id))


def _require_another_admin(conn: sqlite3.Connection, user_id: str) -> None:
    other = conn.execute("SELECT 1 FROM users WHERE role = 'admin' AND id != ?", (user_id,)).fetchone()
    if other is None:
        raise AccountRuleError("Can't remove the last remaining admin")


def update_account(
    user_id: str,
    fields: dict[str, Any],
    *,
    keep_session_id: str | None = None,
    keep_token_id: str | None = None,
) -> dict[str, Any] | None:
    """Apply a profile change, enforcing the household's account rules, and
    return the updated row (None if there is no such profile).

    Checks, the update and any revocation share one write transaction, so two
    concurrent changes can't each pass a check the other invalidates.
    Changing a PIN signs the profile out everywhere except the session or
    token named by `keep_*`, which is how a PIN reset evicts a stolen login.
    """
    _validate_update_columns("users", _USER_UPDATABLE_COLUMNS, fields)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        before = dict(row)
        after = {**before, **fields}
        if before["role"] == "admin" and after["role"] != "admin":
            _require_another_admin(conn, user_id)
        # Only the transition is refused: an admin from before PINs were
        # required must still be able to edit the rest of their profile.
        had_unprotected_admin = before["role"] == "admin" and not before["pin_hash"]
        if after["role"] == "admin" and not after["pin_hash"] and not had_unprotected_admin:
            raise AccountRuleError("An admin profile must have a PIN")
        if fields:
            columns = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(f"UPDATE users SET {columns} WHERE id = ?", (*fields.values(), user_id))
        if "pin_hash" in fields:
            conn.execute("DELETE FROM sessions WHERE user_id = ? AND id IS NOT ?", (user_id, keep_session_id))
            conn.execute("DELETE FROM auth_tokens WHERE user_id = ? AND id IS NOT ?", (user_id, keep_token_id))
        return after


def delete_user(user_id: str) -> None:
    with _connect() as conn:
        _delete_user_rows(conn, user_id)


def delete_account(user_id: str) -> bool:
    """`delete_user` with the account rules enforced. False if there is no such profile."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return False
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] <= 1:
            raise AccountRuleError("Can't delete the only remaining profile")
        if row["role"] == "admin":
            _require_another_admin(conn, user_id)
        _delete_user_rows(conn, user_id)
        return True


def _delete_user_rows(conn: sqlite3.Connection, user_id: str) -> None:
    for table, column in _USER_SCOPED_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (user_id,))
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


# Like a bearer token, a session id is stored only as its hash: these take the
# raw cookie value, and the `id` of a returned row is the hash.


def create_session(id: str, user_id: str, created_at: str, expires_at: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO sessions (id, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (hash_token(id), user_id, created_at, expires_at),
        )


def get_session(session_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (hash_token(session_id),)).fetchone()
    return None if row is None else dict(row)


def delete_session(session_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (hash_token(session_id),))


def delete_sessions_for_user(user_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def delete_expired_sessions(now: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))


# Bearer tokens for native clients — see the auth_tokens table comment in
# connection.py. The raw token is generated by the caller
# (app.auth.new_token()) and shown to the user exactly once, at issuance;
# only its hash is ever persisted.


def create_auth_token(id: str, user_id: str, token_hash: str, name: str, created_at: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO auth_tokens (id, user_id, token_hash, name, created_at) VALUES (?, ?, ?, ?, ?)",
            (id, user_id, token_hash, name, created_at),
        )


def get_auth_token_by_hash(token_hash: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auth_tokens WHERE token_hash = ? AND revoked_at IS NULL", (token_hash,)
        ).fetchone()
    return None if row is None else dict(row)


def touch_auth_token(token_id: str, last_used_at: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE auth_tokens SET last_used_at = ? WHERE id = ?", (last_used_at, token_id))


def list_auth_tokens(user_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM auth_tokens WHERE user_id = ? AND revoked_at IS NULL ORDER BY created_at DESC", (user_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def revoke_auth_token(token_id: str, revoked_at: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE auth_tokens SET revoked_at = ? WHERE id = ?", (revoked_at, token_id))


_DEFAULT_PREFERENCES: dict[str, Any] = {
    "theme": "dark",
    "locale": "en",
}


def get_user_preferences(user_id: str) -> dict[str, Any]:
    with _connect() as conn:
        row = conn.execute("SELECT preferences FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
    overrides = json.loads(row["preferences"]) if row else {}
    return {**_DEFAULT_PREFERENCES, **overrides}


def save_user_preferences(user_id: str, overrides: dict[str, Any]) -> dict[str, Any]:
    """Merge `overrides` onto the user's stored preferences and persist the result."""
    merged = {**get_user_preferences(user_id), **overrides}
    with _connect() as conn:
        _upsert(conn, "user_preferences", {"user_id": user_id, "preferences": json.dumps(merged)}, ("user_id",))
    return merged
