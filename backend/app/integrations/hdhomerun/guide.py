"""SiliconDust's cloud program guide."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from app.config import USER_AGENT
from app.integrations.hdhomerun.base import HDHomeRunError
from app.integrations.hdhomerun.tuner import fetch_discover
from app.storage.cache import cache

logger = logging.getLogger(__name__)

_GUIDE_URL = "https://api.hdhomerun.com/api/guide.php"
_DISCOVER_CACHE_TTL_SECONDS = 3600
_FULL_GUIDE_CACHE_TTL_SECONDS = 3600

# guide.php's "Duration" param caps a single request at 24 hours of programs
# per channel (default is 4 if omitted). Getting more days requires repeated
# requests, walking "Start" forward by _FULL_GUIDE_PAGE_HOURS each time. These
# bound how far/long we'll page — 14 days matches SiliconDust's documented
# DVR-subscriber ceiling; free accounts simply stop returning new data around
# 3 days and the loop below ends naturally at that point.
_FULL_GUIDE_PAGE_HOURS = 24
_FULL_GUIDE_MAX_DAYS = 14
_FULL_GUIDE_MAX_REQUESTS = 20

# Per SiliconDust's own docs (info.hdhomerun.com/info/app:recording), a free
# account can schedule single/one-time recordings but not auto-record (series)
# rules — those require a full guide/DVR subscription. A free-tier series
# rule is accepted by the recording_rules API (200 OK, appears in the rules
# list) and then silently never executes upstream, with no error anywhere
# this client can see. There is likewise no API field that reports account
# tier directly. The cloud guide window is the one observable side effect of
# tier (free accounts' guide.php stops returning new data ~3 days out; DVR
# subscribers get the full 14 — see _FULL_GUIDE_MAX_DAYS above), so
# resolve_account_tier uses it as a proxy. The threshold sits well above the
# free ceiling and well below the paid one so ordinary day-boundary jitter on
# either side doesn't misclassify.
_FREE_TIER_GUIDE_WINDOW_THRESHOLD_DAYS = 7


def _guide_entry_dict(entry: dict[str, Any], channel_number: str = "") -> dict[str, Any]:
    filters = entry.get("Filter")
    category: str | None
    if isinstance(filters, list):
        category = ", ".join(str(f) for f in filters if f)
    else:
        category = entry.get("Category")

    audio_props = entry.get("AudioProperties") or entry.get("Audio")
    if isinstance(audio_props, list):
        audio_str = ", ".join(str(a) for a in audio_props if a)
    elif audio_props:
        audio_str = str(audio_props)
    else:
        audio_str = None

    # A first airing has its original airdate the same as today's. Both must
    # be present: two missing dates are equal too, which made every program
    # without dates "new".
    original_airdate = entry.get("OriginalAirdate")
    is_new = bool(
        entry.get("First")
        or entry.get("New")
        or entry.get("IsNew")
        or (original_airdate and original_airdate == entry.get("Airdate"))
    )
    has_cc = bool(entry.get("CC") or entry.get("ClosedCaption") or True)

    return {
        "series_id": entry.get("SeriesID"),
        "title": entry.get("Title", ""),
        "episode_title": entry.get("EpisodeTitle"),
        "episode_number": entry.get("EpisodeNumber"),
        "synopsis": entry.get("Synopsis"),
        "start": entry.get("StartTime"),
        "end": entry.get("EndTime"),
        "original_airdate": entry.get("OriginalAirdate"),
        "image_url": entry.get("ImageURL"),
        "channel_number": channel_number or entry.get("ChannelNumber", ""),
        "category": category,
        "audio": audio_str,
        "is_new": is_new,
        "has_cc": has_cc,
    }


def resolve_account_tier() -> str:
    """Best-effort "free" | "paid" | "unknown" classification of the
    configured HDHomeRun account's DVR subscription tier — see
    _FREE_TIER_GUIDE_WINDOW_THRESHOLD_DAYS above for why/how. "unknown" means
    no hdhomerun_cloud guide data is cached yet (e.g. right after setup,
    before the first guide refresh has run); callers should treat that the
    same as "paid" (don't block anything) rather than guess from no data.
    """
    from app.storage import db

    max_start_ts = db.get_max_guide_start_ts("hdhomerun_cloud")
    if max_start_ts is None:
        return "unknown"
    days_out = (max_start_ts - time.time()) / 86400
    return "free" if days_out < _FREE_TIER_GUIDE_WINDOW_THRESHOLD_DAYS else "paid"


async def fetch_full_guide(settings: dict[str, Any], widget_id: str) -> list[dict[str, Any]] | None:
    guide_cache_key = f"hdhomerun_full_guide:{widget_id}"
    cached = cache.get(guide_cache_key)
    if cached is not None:
        return cached

    discover_cache_key = f"hdhomerun_discover:{widget_id}"
    discover = cache.get(discover_cache_key)
    if discover is None:
        try:
            discover = await fetch_discover(settings)
        except HDHomeRunError:
            logger.debug("Could not fetch discover.json for cloud guide lookup", exc_info=True)
            return None
        cache.set(discover_cache_key, discover, _DISCOVER_CACHE_TTL_SECONDS)

    device_auth = discover.get("DeviceAuth")
    if not device_auth:
        return None

    channels_by_number: dict[str, dict[str, Any]] = {}
    seen_starts_by_channel: dict[str, set[Any]] = {}
    any_page_succeeded = False
    # Look back 4 hours so airings currently in progress are included in the response.
    page_start = int(time.time()) - 4 * 3600
    num_pages = _FULL_GUIDE_MAX_DAYS * 24 // _FULL_GUIDE_PAGE_HOURS

    async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(min(num_pages, _FULL_GUIDE_MAX_REQUESTS)):
            params: dict[str, Any] = {
                "DeviceAuth": device_auth,
                "Start": page_start,
                "Duration": _FULL_GUIDE_PAGE_HOURS,
            }
            try:
                response = await client.get(_GUIDE_URL, params=params)
                if response.status_code >= 400:
                    break
                data = response.json()
            except (httpx.HTTPError, ValueError):
                logger.debug("Could not fetch cloud program guide", exc_info=True)
                break

            if not isinstance(data, list):
                break
            any_page_succeeded = True
            if not data:
                break  # No more data — past the free/subscribed guide window.

            got_new_entries = False
            for channel in data:
                ch_num = channel.get("GuideNumber", "")
                ch_name = channel.get("GuideName", "")
                guide_entries = channel.get("Guide") or []
                entry = channels_by_number.setdefault(
                    ch_num, {"channel_number": ch_num, "channel_name": ch_name, "airings": []}
                )
                seen_starts = seen_starts_by_channel.setdefault(ch_num, set())

                for e in guide_entries:
                    if not isinstance(e, dict):
                        continue
                    start = e.get("StartTime")
                    if start in seen_starts:
                        continue
                    seen_starts.add(start)
                    entry["airings"].append(_guide_entry_dict(e, ch_num))
                    got_new_entries = True

            if not got_new_entries:
                break  # No channel had anything for this page — reached the end.

            page_start += _FULL_GUIDE_PAGE_HOURS * 3600

    if not any_page_succeeded:
        return None

    result = list(channels_by_number.values())
    cache.set(guide_cache_key, result, _FULL_GUIDE_CACHE_TTL_SECONDS)
    return result
