from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.auth import get_current_user
from app.integrations import league_logos

router = APIRouter(prefix="/api/artwork", tags=["artwork"], dependencies=[Depends(get_current_user)])


@router.get("/leagues/{key}.png")
async def get_league_logo(key: str):
    path = await asyncio.to_thread(league_logos.path_of, key)
    if path is None:
        raise HTTPException(status_code=404, detail="No such logo")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})
