"""Logos of leagues and sports, for games whose own artwork can't be shown.

ESPN's are downloaded once and kept beside the database, so that they are still
there when the internet isn't. They are trademarks, so they don't come with the app.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app import jobs
from app.config import DB_PATH, resolve_poster_backfill_enabled

logger = logging.getLogger(__name__)

JOB_ID = "league_logos_download"
LOGO_DIR = DB_PATH.parent / "league_logos"
MAX_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 10.0
_RETRY_INTERVAL_SECONDS = 24 * 3600
_STARTUP_DELAY = timedelta(seconds=30)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_ESPN = "https://a.espncdn.com"
_LEAGUES = f"{_ESPN}/i/teamlogos/leagues/500"
_SOCCER_LEAGUES = f"{_ESPN}/i/leaguelogos/soccer/500"
_ICONS = f"{_ESPN}/redesign/assets/img/icons"


@dataclass(frozen=True)
class Logo:
    source_url: str
    pattern: str
    # Whether the pattern names a league, rather than only a sport.
    league: bool = True
    womens: bool = False


# First match wins, so leagues come before sports.
LOGOS: dict[str, Logo] = {
    "wnba": Logo(f"{_LEAGUES}/wnba.png", r"\bwnba\b", womens=True),
    "nwsl": Logo(f"{_SOCCER_LEAGUES}/2323.png", r"\bnwsl\b", womens=True),
    "womens-college-basketball": Logo(
        f"{_ICONS}/NCAASports_WomensBasketball.png",
        r"\b(women's (college|ncaa)|(college|ncaa) women's) basketball\b",
        womens=True,
    ),
    "nfl": Logo(f"{_LEAGUES}/nfl.png", r"\bnfl\b"),
    "college-football": Logo(f"{_ICONS}/NCAASports_Football.png", r"\b(college|ncaa) football\b"),
    "nba": Logo(f"{_LEAGUES}/nba.png", r"\bnba\b(?! g[ -]league)"),
    "mens-college-basketball": Logo(
        f"{_ICONS}/NCAASports_MensBasketball.png", r"\b(college|ncaa) (men's )?basketball\b"
    ),
    "mlb": Logo(f"{_LEAGUES}/mlb.png", r"\bmlb\b"),
    "nhl": Logo(f"{_LEAGUES}/nhl.png", r"\bnhl\b"),
    "mls": Logo(f"{_SOCCER_LEAGUES}/19.png", r"\bmls\b"),
    "premier-league": Logo(
        f"{_SOCCER_LEAGUES}/23.png", r"(?<!indian )(?<!caribbean )(?<!canadian )(?<!scottish )\bpremier league\b"
    ),
    "la-liga": Logo(f"{_SOCCER_LEAGUES}/15.png", r"\bla ?liga\b"),
    "bundesliga": Logo(f"{_SOCCER_LEAGUES}/10.png", r"\bbundesliga\b"),
    "serie-a": Logo(f"{_SOCCER_LEAGUES}/12.png", r"^(?!.*(bra[sz]il|ecuador)).*\bserie a\b"),
    "ligue-1": Logo(f"{_SOCCER_LEAGUES}/9.png", r"\bligue 1\b"),
    "liga-mx": Logo(f"{_SOCCER_LEAGUES}/22.png", r"\bliga mx\b|\bf[uú]tbol mexicano\b"),
    "champions-league": Logo(f"{_SOCCER_LEAGUES}/2.png", r"(?<!caf )(?<!afc )(?<!cev )\bchampions league\b"),
    "europa-league": Logo(f"{_SOCCER_LEAGUES}/2310.png", r"\beuropa league\b"),
    "pga": Logo(f"{_LEAGUES}/pgatour.png", r"\bpga\b"),
    "nascar": Logo(f"{_ICONS}/ESPN-icon-NASCAR.png", r"\bnascar\b"),
    "f1": Logo(f"{_LEAGUES}/f1.png", r"\bf1\b(?! academy)|\bf[oó]rmula (1|one|uno)\b"),
    "ufc": Logo(f"{_LEAGUES}/ufc.png", r"\bufc\b"),
    "olympics": Logo(f"{_ICONS}/ESPN-icon-olympics.png", r"\bolympics?\b|\bol[ií]mpic[oa]s\b", league=False),
    "softball": Logo(f"{_ICONS}/ESPN-icon-softball.png", r"\bsoftball\b", league=False),
    "basketball": Logo(
        f"{_ICONS}/ESPN-icon-basketball.png", r"\bbasketball\b|\bb[aá]squetbol\b|\bbaloncesto\b", league=False
    ),
    "baseball": Logo(f"{_ICONS}/ESPN-icon-baseball.png", r"\bbaseball\b|\bb[eé]isbol\b", league=False),
    "hockey": Logo(f"{_ICONS}/ESPN-icon-hockey.png", r"(?<!field )\bhockey\b", league=False),
    "football": Logo(
        f"{_ICONS}/ESPN-icon-football.png",
        r"(?<!rules )(?<!gaelic )\bfootball\b|\bf[uú]tbol americano\b",
        league=False,
    ),
    "soccer": Logo(
        f"{_ICONS}/ESPN-icon-soccer.png", r"\bsoccer\b|\bf[uú]tbol\b|\b(uefa|fifa|concacaf)\b", league=False
    ),
    "golf": Logo(f"{_ICONS}/ESPN-icon-golf.png", r"\bgolf\b", league=False),
    "tennis": Logo(f"{_ICONS}/ESPN-icon-tennis.png", r"(?<!table )\btennis\b|\btenis\b(?! de mesa)", league=False),
    "mma": Logo(f"{_ICONS}/ESPN-icon-mma.png", r"\bmma\b|\bmixed martial arts\b", league=False),
    "boxing": Logo(f"{_ICONS}/ESPN-icon-boxing.png", r"\bboxing\b|\bboxeo\b", league=False),
    "wrestling": Logo(
        f"{_ICONS}/ESPN-icon-wrestling.png", r"\bwrestling\b|\bwwe\b|\baew\b|\blucha libre\b", league=False
    ),
}
_WOMENS = re.compile(r"\bwom[ae]n('?s)?\b|\bfemenin[oa]\b")


def _text(*parts: str | None) -> str:
    return " ".join(part for part in parts if part).lower().replace("’", "'")


@lru_cache(maxsize=4096)
def _find(title: str, everything: str, sports: bool) -> str | None:
    """The league is told from the title alone: an episode of something else may
    well be named after one."""
    womens = _WOMENS.search(everything) is not None
    for key, logo in LOGOS.items():
        # A men's league on a women's game would be wrong.
        wanted = (logo.womens or not womens) if logo.league else sports
        if wanted and re.search(logo.pattern, title):
            return key
    return None


def logo_key(title: str | None, episode_title: str | None = None, category: str | None = None) -> str | None:
    """Which logo can stand for a program. A sport's, if no league is named, only
    for what the guide files under sports."""
    return _find(_text(title), _text(title, episode_title, category), "sport" in _text(category))


def league_logo(title: str | None) -> str | None:
    """Where ESPN has the logo of the league named in the title."""
    key = _find(_text(title), _text(title), False)
    return LOGOS[key].source_url if key else None


_SOURCE_URLS = frozenset(logo.source_url for logo in LOGOS.values())


def is_source_url(url: str | None) -> bool:
    return url in _SOURCE_URLS


def saved_keys() -> set[str]:
    """Blocking."""
    try:
        saved = {path.stem for path in LOGO_DIR.iterdir() if path.suffix == ".png"}
    except OSError:
        return set()
    return saved & LOGOS.keys()


def path_of(key: str) -> Path | None:
    """The saved copy, if `key` is a known logo that was saved. Blocking."""
    return LOGO_DIR / f"{key}.png" if key in saved_keys() else None


def url_path(key: str) -> str:
    return f"/api/artwork/leagues/{key}.png"


async def download_missing() -> None:
    if not await asyncio.to_thread(resolve_poster_backfill_enabled):
        return
    missing = LOGOS.keys() - await asyncio.to_thread(saved_keys)
    if not missing:
        return
    failed = []
    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        for key in sorted(missing):
            try:
                content = await _download(client, LOGOS[key].source_url)
                await asyncio.to_thread(_save, key, content)
            except (httpx.HTTPError, OSError, ValueError):
                logger.debug("Could not download the %s logo", key, exc_info=True)
                failed.append(key)
    logger.info("Downloaded %d league logo(s), %d failed", len(missing) - len(failed), len(failed))


async def _download(client: httpx.AsyncClient, url: str) -> bytes:
    content = bytearray()
    async with client.stream("GET", url) as response:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        async for chunk in response.aiter_bytes():
            content += chunk
            if len(content) > MAX_BYTES:
                raise ValueError("too large")
    if not content.startswith(_PNG_SIGNATURE):
        raise ValueError("not a PNG")
    return bytes(content)


def _save(key: str, content: bytes) -> None:
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=LOGO_DIR, suffix=".part")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        Path(name).replace(LOGO_DIR / f"{key}.png")
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def register(scheduler: AsyncIOScheduler) -> None:
    jobs.register_scheduled_job(
        scheduler,
        job_id=JOB_ID,
        name="League logos",
        description="Downloads the league and sport logos that are still missing.",
        func=download_missing,
        trigger="interval",
        seconds=_RETRY_INTERVAL_SECONDS,
        next_run_time=datetime.now(UTC) + _STARTUP_DELAY,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
