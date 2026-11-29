from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from app.auth import (
    PIN_OR_CLEAR_PATTERN,
    PIN_PATTERN,
    SESSION_COOKIE_NAME,
    caller_credentials,
    claim_signup,
    clear_session_cookie,
    client_address,
    get_current_user,
    hash_token,
    is_locked_out,
    new_token,
    pin_fields,
    record_failed_login,
    record_successful_login,
    session_expiry,
    set_session_cookie,
    verify_pin,
)
from app.config import resolve_allow_self_signup
from app.storage.db import (
    AccountRuleError,
    create_auth_token,
    create_session,
    create_user,
    delete_account,
    delete_expired_sessions,
    delete_session,
    get_user,
    get_user_preferences,
    list_auth_tokens,
    list_users,
    revoke_auth_token,
    save_user_preferences,
    update_account,
)

router = APIRouter(prefix="/api/users", tags=["users"])

ProfileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Avatar = Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)]


class CreateUserRequest(BaseModel):
    name: ProfileName
    avatar: Avatar | None = None
    pin: str | None = Field(default=None, pattern=PIN_PATTERN)


class LoginRequest(BaseModel):
    pin: str | None = Field(default=None, max_length=64)
    # Set by native clients (iOS/tvOS/Android/Android TV) that can't rely on
    # a cookie jar to additionally mint a bearer token for this login, valid
    # until revoked via DELETE /api/users/me/tokens/{id}. The value is a
    # human-readable label for that token ("Living Room iPhone"), shown back in
    # GET /api/users/me/tokens.
    token_name: str | None = Field(default=None, max_length=100)


class UpdateUserRequest(BaseModel):
    name: ProfileName | None = None
    avatar: Avatar | None = None
    pin: str | None = Field(default=None, pattern=PIN_OR_CLEAR_PATTERN)
    # Required with `pin` once the profile has one.
    current_pin: str | None = Field(default=None, max_length=64)


class UpdatePreferencesRequest(BaseModel):
    theme: str | None = Field(default=None, max_length=64)
    locale: str | None = Field(default=None, max_length=64)


def _profile_shape(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "name": user["name"],
        "avatar": user["avatar"],
        "has_pin": bool(user["pin_hash"]),
    }


def user_shape(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "name": user["name"],
        "avatar": user["avatar"],
        "role": user["role"],
        "has_pin": bool(user["pin_hash"]),
    }


@router.get("")
async def list_profiles():
    users = await asyncio.to_thread(list_users)
    return [_profile_shape(u) for u in users]


@router.post("")
async def create_profile(payload: CreateUserRequest, request: Request, response: Response):
    """Self-signup from the login page. Admins add members via /api/admin/users."""
    if not await asyncio.to_thread(resolve_allow_self_signup):
        raise HTTPException(status_code=403, detail="Ask a household admin to add a profile for you")
    if not await asyncio.to_thread(list_users):
        # A member created first would close setup with nobody able to administer.
        raise HTTPException(status_code=409, detail="Finish setup first")
    if not claim_signup(client_address(request)):
        raise HTTPException(status_code=429, detail="Too many new profiles. Try again later.")

    pin = await pin_fields(payload.pin)
    user_id = uuid4().hex
    now = datetime.now(UTC).isoformat()
    await asyncio.to_thread(
        create_user,
        user_id,
        payload.name,
        payload.avatar,
        pin["pin_hash"],
        pin["pin_salt"],
        pin["pin_iterations"],
        now,
    )

    session_id = new_token()
    await asyncio.to_thread(create_session, session_id, user_id, now, session_expiry())
    set_session_cookie(response, session_id)

    return user_shape(
        {
            "id": user_id,
            "name": payload.name,
            "avatar": payload.avatar,
            "role": "member",
            "pin_hash": pin["pin_hash"],
        }
    )


async def _check_pin(user: dict[str, Any], pin: str | None, request: Request, *, wrong_pin_status: int) -> None:
    client_ip = client_address(request)
    if is_locked_out(user["id"], client_ip):
        raise HTTPException(status_code=429, detail="Too many incorrect attempts. Try again shortly.")
    # Counted before the (slow, off-loop) check, so a burst of parallel
    # guesses can't all slip in under the limit.
    record_failed_login(user["id"], client_ip)
    if not pin or not await asyncio.to_thread(
        verify_pin, pin, user["pin_hash"], user["pin_salt"], user["pin_iterations"]
    ):
        raise HTTPException(status_code=wrong_pin_status, detail="Incorrect PIN")
    record_successful_login(user["id"], client_ip)


@router.post("/{user_id}/login")
async def login(user_id: str, payload: LoginRequest, request: Request, response: Response):
    user = await asyncio.to_thread(get_user, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail=f"Unknown profile '{user_id}'")

    if user["pin_hash"]:
        await _check_pin(user, payload.pin, request, wrong_pin_status=401)

    session_id = new_token()
    now = datetime.now(UTC).isoformat()
    # Login (profile switch) is the natural, frequent moment to reap sessions
    # that expired since they were created — nothing else ever purges them.
    await asyncio.to_thread(delete_expired_sessions, now)
    await asyncio.to_thread(create_session, session_id, user["id"], now, session_expiry())
    set_session_cookie(response, session_id)

    result = user_shape(user)
    if payload.token_name:
        token = new_token()
        await asyncio.to_thread(create_auth_token, uuid4().hex, user["id"], hash_token(token), payload.token_name, now)
        # The raw token is returned exactly once, here — only its hash is
        # ever persisted, the same convention as a PIN.
        result["token"] = token
    return result


@router.post("/logout")
async def logout(request: Request, response: Response):
    # Reads the cookie directly (rather than depending on get_current_user)
    # so logging out an already-expired/invalid session still clears the
    # cookie instead of 401ing.
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    if session_id:
        await asyncio.to_thread(delete_session, session_id)
    clear_session_cookie(response)
    return {"status": "ok"}


@router.get("/me")
async def current_profile(user: dict[str, Any] = Depends(get_current_user)):
    return user_shape(user)


@router.patch("/me")
async def update_profile(
    payload: UpdateUserRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
):
    fields = payload.model_dump(exclude_unset=True, exclude={"pin", "current_pin"})
    if fields.get("name", "") is None:
        raise HTTPException(status_code=422, detail="Name cannot be empty")
    if payload.pin is not None:
        if user["pin_hash"]:
            # 403, since clients take a 401 to mean the session is gone.
            await _check_pin(user, payload.current_pin, request, wrong_pin_status=403)
        fields.update(await pin_fields(payload.pin))
    try:
        updated = await asyncio.to_thread(update_account, user["id"], fields, **caller_credentials(request))
    except AccountRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return user_shape(updated)


@router.delete("/me")
async def delete_profile(user: dict[str, Any] = Depends(get_current_user)):
    try:
        await asyncio.to_thread(delete_account, user["id"])
    except AccountRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok"}


def _token_shape(token: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": token["id"],
        "name": token["name"],
        "created_at": token["created_at"],
        "last_used_at": token["last_used_at"],
    }


@router.get("/me/tokens")
async def list_my_tokens(user: dict[str, Any] = Depends(get_current_user)):
    tokens = await asyncio.to_thread(list_auth_tokens, user["id"])
    return [_token_shape(t) for t in tokens]


@router.delete("/me/tokens/{token_id}")
async def revoke_my_token(token_id: str, user: dict[str, Any] = Depends(get_current_user)):
    tokens = await asyncio.to_thread(list_auth_tokens, user["id"])
    if not any(t["id"] == token_id for t in tokens):
        raise HTTPException(status_code=404, detail=f"Unknown token '{token_id}'")
    await asyncio.to_thread(revoke_auth_token, token_id, datetime.now(UTC).isoformat())
    return {"status": "ok"}


@router.get("/me/preferences")
async def get_preferences(user: dict[str, Any] = Depends(get_current_user)):
    return await asyncio.to_thread(get_user_preferences, user["id"])


@router.patch("/me/preferences")
async def update_preferences(payload: UpdatePreferencesRequest, user: dict[str, Any] = Depends(get_current_user)):
    overrides = payload.model_dump(exclude_unset=True)
    return await asyncio.to_thread(save_user_preferences, user["id"], overrides)
