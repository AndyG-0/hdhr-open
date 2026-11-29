from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.users import Avatar
from app.auth import PIN_OR_CLEAR_PATTERN, PIN_PATTERN, caller_credentials, get_current_admin, pin_fields
from app.storage.db import (
    AccountRuleError,
    create_user,
    delete_account,
    get_user,
    list_users,
    update_account,
)

router = APIRouter(prefix="/api/admin/users", tags=["admin"])


class CreateHouseholdUserRequest(BaseModel):
    name: str = Field(max_length=80)
    avatar: Avatar | None = None
    pin: str | None = Field(default=None, pattern=PIN_PATTERN)
    role: Literal["admin", "member"] = "member"


class UpdateHouseholdUserRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    avatar: Avatar | None = None
    role: Literal["admin", "member"] | None = None
    pin: str | None = Field(default=None, pattern=PIN_OR_CLEAR_PATTERN)


class UpdateRoleRequest(BaseModel):
    role: Literal["admin", "member"]


def _admin_user_shape(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "name": user["name"],
        "avatar": user["avatar"],
        "has_pin": bool(user["pin_hash"]),
        "role": user["role"],
        "created_at": user["created_at"],
    }


@router.get("")
async def list_household_users(_: dict[str, Any] = Depends(get_current_admin)):
    users = await asyncio.to_thread(list_users)
    return [_admin_user_shape(u) for u in users]


@router.post("")
async def create_household_user(
    payload: CreateHouseholdUserRequest,
    _: dict[str, Any] = Depends(get_current_admin),
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be empty")

    if payload.role == "admin" and not payload.pin:
        raise HTTPException(status_code=400, detail="An admin profile must have a PIN")
    pin = await pin_fields(payload.pin)

    user_id = uuid4().hex
    now = datetime.now(UTC).isoformat()

    await asyncio.to_thread(
        create_user,
        user_id,
        name,
        payload.avatar or None,
        pin["pin_hash"],
        pin["pin_salt"],
        pin["pin_iterations"],
        now,
        role=payload.role,
    )
    user = await asyncio.to_thread(get_user, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return _admin_user_shape(user)


async def _update(user_id: str, fields: dict[str, Any], request: Request) -> dict[str, Any]:
    try:
        # `keep_*` only ever match rows of the caller's own profile, so a PIN
        # reset on someone else's still signs them out everywhere.
        updated = await asyncio.to_thread(update_account, user_id, fields, **caller_credentials(request))
    except AccountRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Unknown profile '{user_id}'")
    return _admin_user_shape(updated)


@router.patch("/{user_id}")
async def update_household_user(
    user_id: str,
    payload: UpdateHouseholdUserRequest,
    request: Request,
    _: dict[str, Any] = Depends(get_current_admin),
):
    fields: dict[str, Any] = {}
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Name cannot be empty")
        fields["name"] = name
    if payload.avatar is not None:
        fields["avatar"] = payload.avatar or None
    if payload.role is not None:
        fields["role"] = payload.role
    if payload.pin is not None:
        fields.update(await pin_fields(payload.pin))
    return await _update(user_id, fields, request)


@router.patch("/{user_id}/role")
async def update_role(
    user_id: str,
    payload: UpdateRoleRequest,
    request: Request,
    _: dict[str, Any] = Depends(get_current_admin),
):
    return await _update(user_id, {"role": payload.role}, request)


@router.delete("/{user_id}")
async def remove_user(user_id: str, admin: dict[str, Any] = Depends(get_current_admin)):
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Use DELETE /api/users/me to remove your own profile")
    try:
        deleted = await asyncio.to_thread(delete_account, user_id)
    except AccountRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Unknown profile '{user_id}'")
    return {"status": "ok"}
