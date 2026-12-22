"""Application settings."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent
# Overridable via env so a Docker deployment can point it at a volume-mounted
# directory (mounting a named volume directly onto a single file isn't
# possible) — see docker-compose.yml.
DB_PATH = Path(os.environ.get("DB_PATH", str(BACKEND_ROOT / "storage.db")))
# Symmetric key used to encrypt secret app_settings/network_integrations
# values at rest (see app.crypto). Overridable via env for the same reason
# as DB_PATH — must live in the same persistent volume as the database, or a
# redeploy that loses this file would strand every encrypted secret it holds.
SECRET_KEY_PATH = Path(os.environ.get("SECRET_KEY_PATH", str(BACKEND_ROOT / "secret.key")))
# Generated closed-caption WebVTT and scrub-bar thumbnail sprites for
# completed recordings, keyed by recording id (see app/dvr/media/).
# Overridable via env for the same reason as DB_PATH — must live in the same
# persistent volume, or every redeploy pays the ffmpeg/ffprobe cost again.
HDHOMERUN_MEDIA_CACHE_DIR = Path(
    os.environ.get("HDHOMERUN_MEDIA_CACHE_DIR", str(BACKEND_ROOT / "hdhomerun_media_cache"))
)
# Where the builtin DVR engine writes recorded MPEG-TS files. Deliberately
# separate from DB_PATH's small storage volume — ATSC OTA stream-copy runs
# roughly 2-4 GB/hour, so this typically points at a NAS mount or a big USB
# disk, not a Pi's boot media.
RECORDINGS_DIR = Path(os.environ.get("RECORDINGS_DIR", str(BACKEND_ROOT / "recordings")))
# Per-session temp directories for HLS packaging (app/hls_streaming.py) - each
# native-client playback session gets a subdirectory here holding its rolling
# window of ffmpeg-written segments + playlist. Ephemeral by design (sessions
# never need to survive a restart), but still overridable via env so a
# container without a writable BACKEND_ROOT can point it at a tmpfs/volume.
HLS_SESSION_DIR = Path(os.environ.get("HLS_SESSION_DIR", str(BACKEND_ROOT / "hls_sessions")))
HLS_SESSION_DIR.mkdir(parents=True, exist_ok=True)
# Rotating log files (see app/logging_config.py). Overridable via env for the
# same reason as DB_PATH - a redeploy that loses this directory loses the
# history of what the retention/disk-space safeguard did, which is exactly
# what you need after the fact to tell "it pruned recordings for space" from
# "something else deleted them".
LOG_DIR = Path(os.environ.get("LOG_DIR", str(BACKEND_ROOT / "logs")))
LOG_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Whether anyone who can reach the login page may create a (member)
    # profile for themselves. Off by default: an admin adds household members
    # in Settings. String-typed like the other APP_SETTINGS_KEYS below.
    allow_self_signup: str = "false"

    # IANA timezone (e.g. "America/Chicago"), used anywhere the guide/DVR
    # needs to reason about "today" (rule expansion, the guide grid's date
    # headers).
    timezone: str = "UTC"

    # Comma-separated list of allowed browser origins for the frontend, e.g.
    # "http://localhost:5173,http://192.168.1.50:3000" — lets a kiosk and a
    # phone/desktop browser reach the same backend from different origins at
    # once, and lets frontend/backend run on different hosts without the
    # backend rejecting the frontend's actual origin. Native clients bypass
    # CORS entirely (it's a browser-only mechanism).
    cors_origin: str = "http://localhost:5173"

    # Flags for the device/session cookies (app/auth.py). Default to a
    # same-host, HTTP-friendly LAN deployment (frontend/backend split only by
    # port — cookie "site" ignores port, so SameSite=Lax still crosses that
    # split). If frontend and backend are deployed on genuinely different
    # hosts, cross-site cookies require SameSite=None + Secure, which in turn
    # requires real TLS — override both once a reverse proxy terminates it.
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    # Name of the login session cookie. Browsers scope cookies by host, not
    # port, so several copies of the app on one host (e.g. per-PR previews
    # next to an edge copy) need distinct names or logging in to one logs you
    # out of the others. Restricted to cookie-token-safe characters.
    session_cookie_name: str = Field(default="hdhropen_session", pattern=r"^[A-Za-z0-9_.-]+$")

    # Root logger level (standard `logging` names: "DEBUG", "INFO", "WARNING",
    # "ERROR"). See app/logging_config.py.
    log_level: str = "INFO"

    # Global default resolution order for guide data across providers
    # (comma-separated list of: "xmltv", "schedules_direct", "hdhomerun_cloud").
    guide_provider_priority: str = "xmltv,schedules_direct,hdhomerun_cloud"

    # Global default resolution order for recording servers
    # (comma-separated list of: "builtin", "hdhomerun").
    dvr_server_priority: str = "builtin,hdhomerun"

    # Auto-extend in-progress recordings heuristically classified as sports
    # (see app.dvr.builtin.sports_extension) when the game hasn't finished by
    # its scheduled end time. String-typed like the other APP_SETTINGS_KEYS
    # above ("true"/"false", a plain integer) since runtime overrides come
    # back from app_settings as strings — parsed where consumed.
    sports_extension_enabled: str = "false"
    sports_extension_max_minutes: str = "240"

    # Global policy for the comskip sweep (see app.dvr.builtin.comskip):
    # "all" (detect commercials on every completed recording), "none" (never
    # run comskip), or "per_rule" (let each recording rule's own override
    # decide). A rule's own override always takes precedence over this value
    # when it is "always"/"never" — see resolve_comskip_mode's callers.
    comskip_mode: str = "all"

    # Permanent commercial removal after comskip (see
    # app.dvr.media.commercial_cut): "none" (only when asked, per recording),
    # "all", or "per_rule" (only rules set to "always"). Anything but "none"
    # needs commercial_cut_risk_acknowledged, since a wrong cut loses part of
    # the show once the original is gone.
    commercial_cut_mode: str = "none"
    commercial_cut_risk_acknowledged: str = "false"
    # Days the original of a trimmed or cut recording is kept; 0 is forever.
    recording_original_retention_days: str = "0"

    # Household-wide on/off switch for the Discovery tab (see
    # app.dvr.builtin.discovery) - recommends upcoming guide airings based on
    # the household's recording history, with a non-personalized fallback
    # when there's no history yet. Off by default since it's a new,
    # opinionated feature outside this app's original guide/playback/
    # recording scope.
    discovery_enabled: str = "false"

    # Household-wide on/off switch for the poster-lookup backfill that fills
    # in missing guide/discovery artwork via TMDb/TheSportsDB (see
    # app.dvr.builtin.poster_lookup). On by default, unlike discovery_enabled
    # above, since it's a quality-of-life fix for an existing feature rather
    # than new scope - but still toggleable since it adds outbound network
    # calls on every guide refresh and Discovery page load.
    poster_backfill_enabled: str = "true"

    # Household-wide on/off switch for sports auto-recording (see
    # app.dvr.builtin.sports_autorecord) - resolves favorited teams'
    # upcoming games to a local channel and creates one-time recording
    # rules for them. top25_enabled widens scope to auto-detect currently
    # AP-Top-25-ranked teams in college football/basketball (on top of any
    # explicitly favorited team).
    sports_autorecord_enabled: str = "false"
    sports_autorecord_top25_enabled: str = "false"

    # Admin opt-in for the free-HDHomeRun-account series workaround (see
    # app.integrations.hdhomerun_series_watch): SiliconDust's recurring
    # (auto-record) rules need a paid DVR subscription, so with this on a
    # free account's "series" rule is tracked locally and turned into
    # one-time rules per upcoming episode. Off by default - it's unofficial
    # behavior SiliconDust doesn't endorse and may stop working at any time.
    # Single recordings and paid accounts are unaffected either way.
    hdhomerun_free_series_workaround_enabled: str = "false"

    # Household-wide default padding, in seconds, for a new recording rule or
    # one-off recording that doesn't set its own. Applied once, when the rule
    # is created (see app.api.dvr_rules.create_recording_rule), so changing
    # it later never shifts rules that already exist. 0/0 keeps recordings
    # exactly on the guide's times.
    default_start_padding_seconds: str = "0"
    default_end_padding_seconds: str = "0"

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origin.split(",") if origin.strip()]


settings = Settings()

# Global settings a user can edit at runtime from the UI, keyed the same as
# the `Settings` fields above.
APP_SETTINGS_KEYS = (
    "timezone",
    "allow_self_signup",
    "guide_provider_priority",
    "dvr_server_priority",
    "sports_extension_enabled",
    "sports_extension_max_minutes",
    "comskip_mode",
    "commercial_cut_mode",
    "commercial_cut_risk_acknowledged",
    "recording_original_retention_days",
    "discovery_enabled",
    "poster_backfill_enabled",
    "sports_autorecord_enabled",
    "sports_autorecord_top25_enabled",
    "hdhomerun_free_series_workaround_enabled",
    "default_start_padding_seconds",
    "default_end_padding_seconds",
)

# The subset of APP_SETTINGS_KEYS that are on/off switches. Stored as
# "true"/"false", and JSON booleans in the settings API.
BOOLEAN_APP_SETTINGS_KEYS = (
    "allow_self_signup",
    "commercial_cut_risk_acknowledged",
    "sports_extension_enabled",
    "discovery_enabled",
    "poster_backfill_enabled",
    "sports_autorecord_enabled",
    "sports_autorecord_top25_enabled",
    "hdhomerun_free_series_workaround_enabled",
)

# The subset of APP_SETTINGS_KEYS that hold credentials/tokens rather than
# plain preferences — encrypted at rest by app.storage.db (see app.crypto)
# and never echoed back verbatim by the settings API. Empty for now: the
# secrets this app actually holds (Schedules Direct password, HDHomeRun DVR
# key) live in `network_integrations` instead — see app.api.network_settings.
SECRET_APP_SETTINGS_KEYS: tuple[str, ...] = ()


def effective_settings() -> dict[str, Any]:
    """`.env`-backed defaults with runtime (DB-persisted) overrides layered on top."""
    from app.storage.db import get_app_settings

    base = {key: getattr(settings, key) for key in APP_SETTINGS_KEYS}
    return {**base, **get_app_settings()}


def is_on(value: Any) -> bool:
    """Whether a switch's value, as stored or as set in the environment, means on."""
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def resolve_timezone(timezone_name: str) -> ZoneInfo:
    """A `ZoneInfo` for `timezone_name`, falling back to UTC if unrecognized."""
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def resolve_guide_provider_priority(raw_priority: str | None = None) -> tuple[str, ...]:
    """Parse comma-separated guide provider priority into a validated tuple of provider names."""
    valid_providers = ("xmltv", "schedules_direct", "hdhomerun_cloud")
    if raw_priority is None:
        raw_priority = effective_settings().get("guide_provider_priority", "xmltv,schedules_direct,hdhomerun_cloud")
    items = [p.strip() for p in raw_priority.split(",") if p.strip() in valid_providers]
    for p in valid_providers:
        if p not in items:
            items.append(p)
    return tuple(items)


def resolve_dvr_server_priority(raw_priority: str | None = None) -> tuple[str, ...]:
    """Parse comma-separated DVR server priority into a validated tuple of server names."""
    valid_servers = ("builtin", "hdhomerun")
    if raw_priority is None:
        raw_priority = effective_settings().get("dvr_server_priority", "builtin,hdhomerun")
    items = [p.strip() for p in raw_priority.split(",") if p.strip() in valid_servers]
    for p in valid_servers:
        if p not in items:
            items.append(p)
    return tuple(items)


def resolve_allow_self_signup() -> bool:
    return is_on(effective_settings().get("allow_self_signup", "false"))


def resolve_sports_extension_enabled(raw_value: str | None = None) -> bool:
    if raw_value is None:
        raw_value = effective_settings().get("sports_extension_enabled", "false")
    return is_on(raw_value)


def resolve_sports_extension_max_minutes(raw_value: str | None = None) -> int:
    if raw_value is None:
        raw_value = effective_settings().get("sports_extension_max_minutes", "240")
    try:
        return max(0, int(str(raw_value).strip()))
    except ValueError:
        return 240


def resolve_comskip_mode(raw_value: str | None = None) -> str:
    if raw_value is None:
        raw_value = effective_settings().get("comskip_mode", "all")
    value = str(raw_value).strip().lower()
    return value if value in ("all", "none", "per_rule") else "all"


COMMERCIAL_CUT_MODES = ("none", "all", "per_rule")


def resolve_commercial_cut_mode(raw_value: str | None = None) -> str:
    """The automatic commercial removal policy; "none" unless the risk was acknowledged."""
    current = effective_settings()
    if raw_value is None:
        raw_value = current.get("commercial_cut_mode", "none")
    value = str(raw_value).strip().lower()
    if value not in COMMERCIAL_CUT_MODES or not is_on(current.get("commercial_cut_risk_acknowledged", "false")):
        return "none"
    return value


def resolve_original_retention_days(raw_value: str | None = None) -> int:
    if raw_value is None:
        raw_value = effective_settings().get("recording_original_retention_days", "0")
    try:
        return max(0, int(str(raw_value).strip()))
    except ValueError:
        return 0


def resolve_default_padding_seconds() -> tuple[int, int]:
    """The household's default (start, end) padding in seconds, each clamped
    to 0..6h; an unparseable value counts as 0."""
    current = effective_settings()

    def parse(key: str) -> int:
        try:
            return min(max(0, int(str(current.get(key, "0")).strip())), 6 * 60 * 60)
        except ValueError:
            return 0

    return parse("default_start_padding_seconds"), parse("default_end_padding_seconds")


def resolve_discovery_enabled(raw_value: str | None = None) -> bool:
    if raw_value is None:
        raw_value = effective_settings().get("discovery_enabled", "false")
    return is_on(raw_value)


def resolve_poster_backfill_enabled(raw_value: str | None = None) -> bool:
    if raw_value is None:
        raw_value = effective_settings().get("poster_backfill_enabled", "true")
    return is_on(raw_value)


def resolve_sports_autorecord_enabled(raw_value: str | None = None) -> bool:
    if raw_value is None:
        raw_value = effective_settings().get("sports_autorecord_enabled", "false")
    return is_on(raw_value)


def resolve_sports_autorecord_top25_enabled(raw_value: str | None = None) -> bool:
    if raw_value is None:
        raw_value = effective_settings().get("sports_autorecord_top25_enabled", "false")
    return is_on(raw_value)


def resolve_hdhomerun_free_series_workaround_enabled(raw_value: str | None = None) -> bool:
    if raw_value is None:
        raw_value = effective_settings().get("hdhomerun_free_series_workaround_enabled", "false")
    return is_on(raw_value)


def _read_app_version() -> str:
    # pyproject.toml ships next to app/ in both the Docker image and the
    # barebones install; the backend isn't pip-installed, so there's no
    # package metadata to read instead.
    try:
        with (Path(__file__).resolve().parent.parent / "pyproject.toml").open("rb") as fh:
            return str(tomllib.load(fh)["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "dev"


APP_VERSION = _read_app_version()
# Identifying User-Agent for outbound API calls - SiliconDust in particular
# asks third-party clients to name themselves and their version.
USER_AGENT = f"HDHR-Open/{APP_VERSION} (+https://github.com/AndyG-0/hdhr-open)"
