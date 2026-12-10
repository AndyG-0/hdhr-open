"""Deletes the originals that trimming or commercial removal kept, once they
are older than the days the admin chose (recording_original_retention_days;
0 keeps them until someone discards or restores them)."""

from __future__ import annotations

import asyncio
import logging
import time

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app import jobs
from app.config import resolve_original_retention_days
from app.dvr.media import trim
from app.errors import ConflictError, NotFoundError
from app.storage import db

logger = logging.getLogger(__name__)

JOB_ID = "recording_original_cleanup"
SWEEP_INTERVAL_SECONDS = 24 * 3600


async def discard_expired_originals() -> None:
    days = resolve_original_retention_days()
    if days <= 0:
        return
    cutoff = time.time() - days * 86400
    for row in await asyncio.to_thread(db.list_recordings):
        created_at = row.get("trim_original_created_at")
        if not row.get("trim_original_path") or created_at is None or created_at > cutoff:
            continue
        try:
            await trim.discard(row["id"])
        except ConflictError:
            continue  # being changed; next time
        except NotFoundError:
            # Already gone from disk.
            await asyncio.to_thread(
                db.update_recording, row["id"], trim_original_path=None, trim_original_created_at=None
            )
        else:
            logger.info("Deleted the original of recording [%s], kept for %d days", row["id"], days)


def register(scheduler: AsyncIOScheduler) -> None:
    jobs.register_scheduled_job(
        scheduler,
        job_id=JOB_ID,
        name="Delete old recording originals",
        description="Deletes the originals kept after trimming or removing commercials, once past the days set.",
        func=discard_expired_originals,
        trigger="interval",
        seconds=SWEEP_INTERVAL_SECONDS,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
