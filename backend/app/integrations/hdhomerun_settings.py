"""The household's one HDHomeRun connection config, edited at
`/api/network-settings/hdhomerun` (see `app.api.network_settings`)."""

from __future__ import annotations

import asyncio
from typing import Any

from app.storage import db


async def get_hdhomerun_settings_or_empty() -> dict[str, Any]:
    """`{}` when nothing is configured, which every `tuner_allocator` and
    `hdhomerun_client` call treats as such."""
    row = await asyncio.to_thread(db.get_network_integration, "hdhomerun")
    return row["settings"] if row else {}
