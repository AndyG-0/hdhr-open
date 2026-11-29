from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.users import Avatar, ProfileName, user_shape
from app.auth import PIN_PATTERN, hash_pin, new_token, session_expiry, set_session_cookie
from app.config import resolve_allow_self_signup
from app.storage.db import create_first_admin, create_session, list_users

router = APIRouter(prefix="/api/setup", tags=["setup"])


class CreateAdminRequest(BaseModel):
    name: ProfileName
    avatar: Avatar | None = None
    pin: str = Field(pattern=PIN_PATTERN)


@router.get("/status")
async def setup_status():
    users = await asyncio.to_thread(list_users)
    return {
        "needs_setup": len(users) == 0,
        "allow_self_signup": await asyncio.to_thread(resolve_allow_self_signup),
    }


@router.post("/admin")
async def create_admin(payload: CreateAdminRequest, response: Response):
    if await asyncio.to_thread(list_users):
        raise HTTPException(status_code=409, detail="Setup has already been completed")

    pin_hash, pin_salt, pin_iterations = await asyncio.to_thread(hash_pin, payload.pin)
    user_id = uuid4().hex
    now = datetime.now(UTC).isoformat()
    # The only thing standing between this and a standing "grant myself
    # admin" backdoor: the insert itself refuses once any profile exists.
    created = await asyncio.to_thread(
        create_first_admin, user_id, payload.name, payload.avatar, pin_hash, pin_salt, pin_iterations, now
    )
    if not created:
        raise HTTPException(status_code=409, detail="Setup has already been completed")

    session_id = new_token()
    await asyncio.to_thread(create_session, session_id, user_id, now, session_expiry())
    set_session_cookie(response, session_id)

    return user_shape(
        {
            "id": user_id,
            "name": payload.name,
            "avatar": payload.avatar,
            "role": "admin",
            "pin_hash": pin_hash,
        }
    )
