"""When TheSportsDB may be asked.

The free key allows 30 requests a minute to everyone behind an address. All of
the app's requests are counted together. Game status comes first: artwork has
to leave room for it.

A key the service refused isn't used for a while, longer each time. That is
saved, so that restarting the app doesn't ask again right away.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Literal

from app.storage import db

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60.0
# Below the allowed 30: one more request from elsewhere must not exceed it.
MAX_REQUESTS = 20
MAX_ARTWORK_REQUESTS = 10
# Artwork is also spread out, rather than sent at once when the window opens.
ARTWORK_INTERVAL_SECONDS = 4.0

Use = Literal["status", "artwork"]
Reason = Literal["limited", "rejected", "unavailable"]

_REFUSED_SECONDS, _MAX_REFUSED_SECONDS = 300, 3600
_UNAVAILABLE_SECONDS, _MAX_UNAVAILABLE_SECONDS = 30, 600
_MAX_RETRY_AFTER_SECONDS = 24 * 3600
_SETTING = "thesportsdb_pauses"
_KEY_ID_ITERATIONS = 210_000


class BusyError(Exception):
    """There is no room for a request now."""


@dataclass
class Pause:
    reason: Reason
    since: float
    until: float
    failures: int = 1


_sent: deque[float] = deque()
_last_artwork = -math.inf
# By a hash of the key, which is a secret. None until read from the database.
_pauses: dict[str, Pause] | None = None


def reset() -> None:
    global _last_artwork, _pauses
    _sent.clear()
    _last_artwork = -math.inf
    _pauses = None


def _delay(use: Use) -> float:
    now = time.monotonic()
    while _sent and _sent[0] <= now - WINDOW_SECONDS:
        _sent.popleft()
    limit = MAX_ARTWORK_REQUESTS if use == "artwork" else MAX_REQUESTS
    delay = _sent[-limit] + WINDOW_SECONDS - now if len(_sent) >= limit else 0.0
    if use == "artwork":
        delay = max(delay, _last_artwork + ARTWORK_INTERVAL_SECONDS - now)
    return max(0.0, delay)


async def take_slot(use: Use, *, wait: bool) -> None:
    """Wait until a request may be sent, and count it. Raises BusyError instead of waiting, unless `wait`."""
    while (delay := _delay(use)) > 0:
        if not wait:
            raise BusyError
        await asyncio.sleep(delay)
    count_request(use)


def count_request(use: Use) -> None:
    global _last_artwork
    now = time.monotonic()
    _sent.append(now)
    if use == "artwork":
        _last_artwork = now


def is_busy(use: Use) -> bool:
    return _delay(use) > 0


@lru_cache(maxsize=16)
def _key_id(key: str) -> str:
    # Saved, and keys are short enough to be guessed from a fast hash.
    return hashlib.pbkdf2_hmac("sha256", key.encode(), _SETTING.encode(), _KEY_ID_ITERATIONS).hex()[:16]


async def _load() -> dict[str, Pause]:
    global _pauses
    if _pauses is None:
        loaded: dict[str, Pause] = {}
        try:
            saved = json.loads((await asyncio.to_thread(db.get_app_settings)).get(_SETTING) or "{}")
            loaded = {key_id: Pause(**fields) for key_id, fields in saved.items()}
        except Exception:
            logger.warning("Could not read the saved TheSportsDB pauses", exc_info=True)
        if _pauses is None:
            _pauses = loaded
    return _pauses


async def _save(pauses: dict[str, Pause]) -> None:
    # One that has been over for long says nothing about the next failure.
    cutoff = time.time() - _MAX_RETRY_AFTER_SECONDS
    for key_id in [key_id for key_id, pause in pauses.items() if pause.until < cutoff]:
        del pauses[key_id]
    value = json.dumps({key_id: asdict(pause) for key_id, pause in pauses.items()}) if pauses else None
    try:
        await asyncio.to_thread(db.save_app_settings, {_SETTING: value})
    except Exception:
        logger.warning("Could not save the TheSportsDB pauses", exc_info=True)


async def current_pause(key: str) -> Pause | None:
    pause = (await _load()).get(_key_id(key))
    return pause if pause is not None and time.time() < pause.until else None


def parse_retry_after(value: str | None) -> float | None:
    """Seconds to wait, from the header's number of seconds or date."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            at = parsedate_to_datetime(value)
        except ValueError:
            return None
        seconds = (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp() - time.time()
    return min(seconds, _MAX_RETRY_AFTER_SECONDS) if seconds > 0 else None


async def note_failure(key: str, reason: Reason, retry_after: float | None = None) -> None:
    pauses = await _load()
    now = time.time()
    pause = pauses.get(_key_id(key))
    if pause is not None and now < pause.until:
        # Answers to requests sent together are one refusal.
        pause.until = max(pause.until, now + (retry_after or 0))
    else:
        failures = pause.failures + 1 if pause is not None else 1
        if reason == "unavailable":
            first, longest = _UNAVAILABLE_SECONDS, _MAX_UNAVAILABLE_SECONDS
        else:
            first, longest = _REFUSED_SECONDS, _MAX_REFUSED_SECONDS
        seconds = float(min(first * 2 ** min(failures - 1, 10), longest))
        if retry_after is not None:
            # Asked for a certain time that then wasn't enough.
            seconds = retry_after if failures == 1 else max(seconds, retry_after)
        pauses[_key_id(key)] = Pause(reason, now, now + seconds, failures)
    await _save(pauses)


async def note_success(key: str, sent_at: float) -> None:
    pauses = await _load()
    pause = pauses.get(_key_id(key))
    # The answer to a request sent before the refusal doesn't end the pause.
    if pause is not None and pause.since <= sent_at:
        del pauses[_key_id(key)]
        await _save(pauses)
