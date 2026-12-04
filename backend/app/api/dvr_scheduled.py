"""Upcoming airings of the builtin DVR's rules, and skipping a single one.
Mounted into dvr.py's router via include_router, so it inherits that router's
prefix/auth dependency.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.async_utils import run_in_background
from app.dvr.builtin import rule_expander, rule_source
from app.storage import db

router = APIRouter()

_UPCOMING_STATUSES = ("scheduled", "in_progress", "cancelled")


class UpdateScheduledRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cancelled: bool


def _list_upcoming() -> list[dict[str, Any]]:
    now = time.time()
    number_by_id = {c["id"]: c["channel_number"] for c in db.list_channels(True)}
    upcoming = [s for s in db.list_scheduled_recordings() if s["status"] in _UPCOMING_STATUSES and s["end_ts"] > now]
    rules = rule_source.describe_rules({s["rule_id"] for s in upcoming if s.get("rule_id")})
    return [
        {
            "id": s["id"],
            "rule_id": s.get("rule_id"),
            "title": s["title"],
            "episode_title": s.get("episode_title"),
            "season_number": s.get("season_number"),
            "episode_number": s.get("episode_number"),
            "channel_number": number_by_id.get(s["channel_id"]) or s["channel_id"],
            "start": s["program_start_ts"] if s.get("program_start_ts") is not None else s["start_ts"],
            "record_start": s["start_ts"],
            "record_end": s["end_ts"],
            "status": s["status"],
            "rule_title": rules.get(s.get("rule_id") or "", {}).get("rule_title"),
            "rule_source": rules.get(s.get("rule_id") or "", {}).get("rule_source"),
        }
        for s in upcoming
    ]


@router.get("/scheduled")
async def list_scheduled():
    """What the builtin DVR is going to record, plus the airings skipped."""
    return await asyncio.to_thread(_list_upcoming)


@router.patch("/scheduled/{scheduled_id}")
async def update_scheduled(scheduled_id: str, body: UpdateScheduledRequest):
    """Skip one airing, or record a skipped one after all."""
    change = rule_expander.cancel_airing if body.cancelled else rule_expander.restore_airing
    await asyncio.to_thread(change, scheduled_id)
    if body.cancelled:
        # A repeat of the episode may now be the one to record.
        run_in_background(rule_expander.expand_rules())
    return await asyncio.to_thread(_list_upcoming)
