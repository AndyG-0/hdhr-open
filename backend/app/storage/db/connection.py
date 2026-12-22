"""Shared SQLite connection/schema/migration machinery for the app.storage.db
submodules. Not meant to be imported directly outside this package — see
app/storage/db/__init__.py for the public, re-exported API.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from app.config import DB_PATH
from app.tokens import hash_token

# Re-exported by __init__.py as the package's own attribute, which is what
# `monkeypatch.setattr(db, "DB_PATH", ...)` (see tests/conftest.py's tmp_db
# fixture) actually patches. `_connect()` below reads it back through the
# package rather than this module-local copy, so the patch takes effect.
DB_PATH = DB_PATH

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    avatar TEXT,
    pin_hash TEXT,
    pin_salt TEXT,
    pin_iterations INTEGER,
    created_at TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member'
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions (user_id);

-- Bearer tokens for native clients (iOS/tvOS/Android/Android TV/Fire TV),
-- issued alongside a session cookie at login. A system media pipeline
-- (AVPlayer/ExoPlayer) handed a raw stream URL doesn't reliably thread an
-- app's cookie jar the way a browser fetch does, and per-token revocation
-- ("remove this Apple TV") is a single row delete instead of hunting down a
-- shared cookie. Only `token_hash` is stored — the raw token is shown once,
-- at issuance, the same way a PIN's hash/salt work in `users` above.
CREATE TABLE IF NOT EXISTS auth_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_tokens_user_id ON auth_tokens (user_id);
CREATE INDEX IF NOT EXISTS idx_auth_tokens_token_hash ON auth_tokens (token_hash);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id TEXT PRIMARY KEY,
    preferences TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One shared, admin-edited connection config per external service: the
-- HDHomeRun tuner (+ its optional companion DVR engine), Schedules Direct,
-- or an XMLTV feed URL — one row per type, `id = type`. `settings` is a JSON
-- blob with `password`/`api_key` values Fernet-encrypted per-key (same
-- mechanism as app_settings, see app.crypto), not the whole column. See
-- app.api.network_settings.
CREATE TABLE IF NOT EXISTS network_integrations (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    settings TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_network_integrations_type ON network_integrations (type);

-- A tuner-numbered channel. Single-tuner v1: one lineup, refreshed from
-- `/lineup.json`. `guide_provider` pins this channel to one of
-- "hdhomerun_cloud" | "xmltv" | "schedules_direct", or NULL to use the
-- household's default provider priority — see app.guide.service.
CREATE TABLE IF NOT EXISTS channels (
    id TEXT PRIMARY KEY,
    channel_number TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    is_hd INTEGER NOT NULL DEFAULT 0,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    guide_provider TEXT,
    affiliate TEXT,
    is_drm INTEGER NOT NULL DEFAULT 0,
    hidden_is_manual INTEGER NOT NULL DEFAULT 0
);

-- A single airing, from whichever guide provider supplied it. Unique per
-- (channel, source_provider, start_ts) so multiple providers can coexist
-- and refresh idempotently.
CREATE TABLE IF NOT EXISTS guide_programs (
    id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    source_provider TEXT NOT NULL,
    external_program_id TEXT,
    title TEXT NOT NULL,
    episode_title TEXT,
    season_number INTEGER,
    episode_number INTEGER,
    synopsis TEXT,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    original_air_date TEXT,
    image_url TEXT,
    is_new INTEGER NOT NULL DEFAULT 0,
    category TEXT,
    audio TEXT,
    has_subtitles INTEGER NOT NULL DEFAULT 1,
    UNIQUE (channel_id, source_provider, start_ts)
);
CREATE INDEX IF NOT EXISTS idx_guide_programs_channel_start ON guide_programs (channel_id, start_ts);

-- channel_id -> XMLTV <channel id> + a display-name override, since real
-- XMLTV feeds often number channels differently than the tuner's own lineup
-- (see app.guide.xmltv).
CREATE TABLE IF NOT EXISTS xmltv_channel_map (
    channel_id TEXT PRIMARY KEY,
    xmltv_channel_id TEXT NOT NULL,
    display_name TEXT
);

-- channel_id -> Schedules Direct stationID + lineupID.
CREATE TABLE IF NOT EXISTS sd_station_map (
    channel_id TEXT PRIMARY KEY,
    station_id TEXT NOT NULL,
    lineup_id TEXT NOT NULL
);

-- Schedules Direct program metadata cache, keyed by SD's stable programID
-- (reusable across airings, unlike XMLTV which embeds full metadata
-- redundantly on every <programme>).
CREATE TABLE IF NOT EXISTS sd_program_cache (
    program_id TEXT PRIMARY KEY,
    metadata TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

-- Resolved TMDb/TheSportsDB poster lookups, keyed by a bucket-qualified
-- normalized (title, episode_title) pair so the same program is never
-- looked up twice across guide refreshes, discovery requests, or recordings.
-- poster_url IS NULL means "looked up, confirmed no artwork found" - a
-- known miss, distinct from the row being entirely absent ("never looked
-- up"). Confirmed hits are kept forever (posters don't change); only
-- confirmed misses expire, to occasionally retry newly-added titles.
CREATE TABLE IF NOT EXISTS poster_url_cache (
    cache_key TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    poster_url TEXT,
    looked_up_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_poster_url_cache_looked_up_at ON poster_url_cache (looked_up_at);

-- Bookkeeping per guide provider: last refresh time, plus a cursor/etag/md5
-- string whose meaning is provider-specific (e.g. Schedules Direct's
-- schedule-md5 diffing).
CREATE TABLE IF NOT EXISTS guide_provider_state (
    provider TEXT PRIMARY KEY,
    last_refreshed_at TEXT,
    cursor TEXT
);

-- A recurring or one-shot recording instruction. `channel_id` NULL means
-- "any channel" (series rules from Schedules Direct/XMLTV without a fixed
-- home channel). `provider` names which DVRProvider owns this rule
-- ("hdhomerun_proxy" | "builtin") — see app.dvr.base.
CREATE TABLE IF NOT EXISTS recording_rules (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    series_match_key TEXT,
    channel_id TEXT,
    start_padding_seconds INTEGER NOT NULL DEFAULT 0,
    end_padding_seconds INTEGER NOT NULL DEFAULT 0,
    new_only INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 0,
    max_episodes_to_keep INTEGER,
    fallback_reason TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recording_rules_provider ON recording_rules (provider);

-- One expanded, time-bound instance of a rule (or a manual one-off, with
-- rule_id NULL), produced by app.dvr.builtin.rule_expander against
-- guide_programs within its lookahead window.
CREATE TABLE IF NOT EXISTS scheduled_recordings (
    id TEXT PRIMARY KEY,
    rule_id TEXT,
    channel_id TEXT NOT NULL,
    guide_program_id TEXT,
    title TEXT NOT NULL,
    episode_title TEXT,
    season_number INTEGER,
    episode_number INTEGER,
    synopsis TEXT,
    image_url TEXT,
    original_air_date TEXT,
    category TEXT,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled',
    recording_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_scheduled_recordings_start ON scheduled_recordings (start_ts);
CREATE INDEX IF NOT EXISTS idx_scheduled_recordings_rule_id ON scheduled_recordings (rule_id);

-- A recorded (or in-progress) file produced by the builtin DVR engine.
CREATE TABLE IF NOT EXISTS recordings (
    id TEXT PRIMARY KEY,
    scheduled_recording_id TEXT,
    title TEXT NOT NULL,
    episode_title TEXT,
    season_number INTEGER,
    episode_number INTEGER,
    synopsis TEXT,
    channel_id TEXT NOT NULL,
    channel_name_snapshot TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL,
    original_air_date TEXT,
    category TEXT,
    file_path TEXT NOT NULL,
    file_size_bytes INTEGER,
    duration_seconds REAL,
    status TEXT NOT NULL DEFAULT 'recording',
    image_url TEXT,
    has_captions INTEGER NOT NULL DEFAULT 0,
    video_codec TEXT,
    video_width INTEGER,
    video_height INTEGER,
    audio_codec TEXT,
    audio_channels INTEGER,
    media_info TEXT
);
CREATE INDEX IF NOT EXISTS idx_recordings_start ON recordings (start_ts DESC);
CREATE INDEX IF NOT EXISTS idx_recordings_status ON recordings (status);
CREATE INDEX IF NOT EXISTS idx_recordings_status_title ON recordings (status, LOWER(TRIM(title)));
"""


def _validate_update_columns(table: str, allowed: frozenset[str], fields: dict[str, Any]) -> None:
    unknown = fields.keys() - allowed
    if unknown:
        raise ValueError(f"Refusing to update unknown column(s) on {table}: {sorted(unknown)}")


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    from app.storage import db as _db

    conn = sqlite3.connect(_db.DB_PATH)
    conn.row_factory = sqlite3.Row
    # WAL lets reads (the common case here) proceed without waiting on a
    # writer, and NORMAL sync skips an fsync per commit — on the slow SD-card
    # storage a Raspberry Pi typically boots from, that's the difference
    # between a write stalling the event loop for milliseconds vs tens of
    # milliseconds. Safe here since a lost "last commit" on power loss just
    # means re-fetching from the source (guide provider, tuner) on next
    # refresh, not data corruption.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")  # ms; bounds how long a writer waits on a lock
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _upsert(conn: sqlite3.Connection, table: str, row: dict[str, Any], key_columns: tuple[str, ...]) -> None:
    """`INSERT INTO table (...) VALUES (...) ON CONFLICT (key_columns) DO
    UPDATE SET ...` for `row`, generically. `table` and `key_columns` are
    always caller-supplied literals (never request data), so building SQL
    via f-string here carries no injection risk.
    """
    columns = list(row.keys())
    update_columns = [c for c in columns if c not in key_columns]
    conflict_action = (
        "DO UPDATE SET " + ", ".join(f"{c} = excluded.{c}" for c in update_columns) if update_columns else "DO NOTHING"
    )
    conn.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)}) "
        f"ON CONFLICT ({', '.join(key_columns)}) {conflict_action}",
        [row[c] for c in columns],
    )


_MIGRATION_1 = """
CREATE TABLE IF NOT EXISTS guide_programs_new (
    id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    source_provider TEXT NOT NULL,
    external_program_id TEXT,
    title TEXT NOT NULL,
    episode_title TEXT,
    season_number INTEGER,
    episode_number INTEGER,
    synopsis TEXT,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    original_air_date TEXT,
    image_url TEXT,
    is_new INTEGER NOT NULL DEFAULT 0,
    category TEXT,
    UNIQUE (channel_id, source_provider, start_ts)
);
INSERT OR IGNORE INTO guide_programs_new (
    id, channel_id, source_provider, external_program_id, title,
    episode_title, season_number, episode_number, synopsis,
    start_ts, end_ts, original_air_date, image_url, is_new, category
)
SELECT id, channel_id, source_provider, external_program_id, title,
    episode_title, season_number, episode_number, synopsis,
    start_ts, end_ts, original_air_date, image_url, is_new, category
FROM guide_programs;
DROP TABLE guide_programs;
ALTER TABLE guide_programs_new RENAME TO guide_programs;
CREATE INDEX IF NOT EXISTS idx_guide_programs_channel_start ON guide_programs (channel_id, start_ts);
"""

_MIGRATION_2 = """
ALTER TABLE recordings ADD COLUMN is_temporary INTEGER NOT NULL DEFAULT 0;
ALTER TABLE recordings ADD COLUMN last_heartbeat_at REAL;
"""


def _migration_3(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scheduled_recordings (
            id TEXT PRIMARY KEY,
            rule_id TEXT,
            channel_id TEXT NOT NULL,
            guide_program_id TEXT,
            title TEXT NOT NULL,
            episode_title TEXT,
            start_ts REAL NOT NULL,
            end_ts REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            recording_id TEXT
        )
    """)
    existing_sched_cols = {row[1] for row in conn.execute("PRAGMA table_info(scheduled_recordings)").fetchall()}
    sched_cols = [
        ("season_number", "INTEGER"),
        ("episode_number", "INTEGER"),
        ("synopsis", "TEXT"),
        ("image_url", "TEXT"),
        ("original_air_date", "TEXT"),
        ("category", "TEXT"),
    ]
    for col_name, col_type in sched_cols:
        if col_name not in existing_sched_cols:
            conn.execute(f"ALTER TABLE scheduled_recordings ADD COLUMN {col_name} {col_type}")

    existing_rec_cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
    rec_cols = [
        ("synopsis", "TEXT"),
        ("original_air_date", "TEXT"),
        ("category", "TEXT"),
        ("video_codec", "TEXT"),
        ("video_width", "INTEGER"),
        ("video_height", "INTEGER"),
        ("audio_codec", "TEXT"),
        ("audio_channels", "INTEGER"),
        ("media_info", "TEXT"),
    ]
    for col_name, col_type in rec_cols:
        if col_name not in existing_rec_cols:
            conn.execute(f"ALTER TABLE recordings ADD COLUMN {col_name} {col_type}")


_MIGRATION_4 = """
CREATE INDEX IF NOT EXISTS idx_recordings_status_title ON recordings (status, LOWER(TRIM(title)));
"""


_MIGRATION_5 = """
CREATE TABLE IF NOT EXISTS job_runs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_runs_job_id_started_at ON job_runs (job_id, started_at);
"""


_MIGRATION_6 = """
ALTER TABLE recording_rules ADD COLUMN title_match_mode TEXT NOT NULL DEFAULT 'exact';
ALTER TABLE recording_rules ADD COLUMN keyword_query TEXT;
"""


# Removes the `devices` entity: sessions and auth_tokens were only ever
# grouped under a device for bulk ("forget this browser") revocation, which
# turned out not to be worth the extra entity/cookie/registration round-trip
# — see app.auth and app.api.users for the per-session/per-token model this
# leaves behind. Guarded column checks because a fresh install's _SCHEMA
# above never had `device_id` in the first place — only a pre-existing DB
# upgrading through this migration does.
def _migration_7(conn: sqlite3.Connection) -> None:
    session_cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "device_id" in session_cols:
        conn.execute("DROP INDEX IF EXISTS idx_sessions_device_id")
        conn.execute("ALTER TABLE sessions DROP COLUMN device_id")

    token_cols = {row[1] for row in conn.execute("PRAGMA table_info(auth_tokens)").fetchall()}
    if "device_id" in token_cols:
        conn.execute("ALTER TABLE auth_tokens DROP COLUMN device_id")

    conn.execute("DROP TABLE IF EXISTS devices")


def _migration_8(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "guide_programs" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(guide_programs)").fetchall()}
        if "audio" not in cols:
            conn.execute("ALTER TABLE guide_programs ADD COLUMN audio TEXT")
        if "has_subtitles" not in cols:
            conn.execute("ALTER TABLE guide_programs ADD COLUMN has_subtitles INTEGER NOT NULL DEFAULT 1")


def _migration_9(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "recording_rules" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recording_rules)").fetchall()}
        if "fallback_reason" not in cols:
            conn.execute("ALTER TABLE recording_rules ADD COLUMN fallback_reason TEXT")


def _migration_10(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "recording_rules" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recording_rules)").fetchall()}
        if "comskip_override" not in cols:
            conn.execute("ALTER TABLE recording_rules ADD COLUMN comskip_override TEXT NOT NULL DEFAULT 'default'")
    if "recordings" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        if "comskip_status" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN comskip_status TEXT")


def _migration_11(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "recordings" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        if "comskip_attempts" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN comskip_attempts INTEGER NOT NULL DEFAULT 0")


# Comskip status/attempt tracking for HDHomeRun-DVR recordings, which have
# no row of their own in `recordings` (that table is scoped to builtin-DVR
# files only - see its own comment). Keyed by the HDHomeRun engine's
# recording ID rather than embedded in `recordings`, since these recordings
# are never persisted there at all.
_MIGRATION_12 = """
CREATE TABLE IF NOT EXISTS hdhomerun_comskip_status (
    recording_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    status TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT
);
"""


# Sports auto-recording (see app.dvr.builtin.sports_autorecord): favorited
# teams/leagues, the broadcast-network-to-local-channel map that resolves
# their games to a recordable channel, and the ESPN-event-to-recording-rule
# tracking needed to dedupe and detect reschedules.
_MIGRATION_13 = """
CREATE TABLE IF NOT EXISTS sports_favorites (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'team',
    league TEXT NOT NULL,
    espn_team_id TEXT,
    team_display_name TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sports_favorites_league ON sports_favorites (league);

CREATE TABLE IF NOT EXISTS sports_network_channel_map (
    network_name TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sports_tracked_events (
    espn_event_id TEXT PRIMARY KEY,
    favorite_id TEXT NOT NULL,
    recording_rule_id TEXT,
    league TEXT NOT NULL,
    start_ts REAL NOT NULL,
    network_name TEXT,
    title_resolved INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sports_tracked_events_favorite ON sports_tracked_events (favorite_id);
"""


def _migration_14(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "channels" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(channels)").fetchall()}
        if "affiliate" not in cols:
            conn.execute("ALTER TABLE channels ADD COLUMN affiliate TEXT")


def _migration_15(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "channels" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(channels)").fetchall()}
        if "is_drm" not in cols:
            conn.execute("ALTER TABLE channels ADD COLUMN is_drm INTEGER NOT NULL DEFAULT 0")
        if "hidden_is_manual" not in cols:
            conn.execute("ALTER TABLE channels ADD COLUMN hidden_is_manual INTEGER NOT NULL DEFAULT 0")


# Lets sports auto-recording auto-resolve OTA broadcast networks (CBS/NBC/
# etc.) to a local channel via channels.affiliate, distinguish an
# auto-detected mapping from an explicit admin one, and show per-game detail
# (not just a network-name count) for events still unresolved.
def _migration_16(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "sports_network_channel_map" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(sports_network_channel_map)").fetchall()}
        if "source" not in cols:
            conn.execute("ALTER TABLE sports_network_channel_map ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
    if "sports_tracked_events" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(sports_tracked_events)").fetchall()}
        if "matchup_title" not in cols:
            conn.execute("ALTER TABLE sports_tracked_events ADD COLUMN matchup_title TEXT")


# Lets the user save a custom "watch" URL for a cable/streaming broadcast
# network (ESPN, TNT, ...) that has no local tunable channel, separate from
# sports_network_channel_map's channel_id - a network can have one, both, or
# neither, so this is its own table rather than a new nullable column there.
def _migration_17(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sports_network_watch_link_map (
            network_name TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )


# Persists the ffmpeg writer's PID for an in-progress recording so a force
# "terminate tuner" (app.api.tuner) or startup recovery (DVREngine.
# recover_on_startup) can still find and kill it after a backend process
# restart orphans it - in-memory tracking in CapturePipeline is wiped on
# every restart, but the orphaned ffmpeg keeps running and holding the tuner.
def _migration_18(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "recordings" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        if "pid" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN pid INTEGER")


# The airing's own (unpadded) start. start_ts includes the rule's start padding,
# so it can't identify an airing: comparing it with guide times breaks as soon
# as padding reaches the dedup tolerance, or the rule's padding is edited.
# Rows created before this column existed carry the unpadded start as their id's
# last segment.
def _migration_19(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "scheduled_recordings" not in tables:
        return
    cols = {row[1] for row in conn.execute("PRAGMA table_info(scheduled_recordings)").fetchall()}
    if "program_start_ts" not in cols:
        conn.execute("ALTER TABLE scheduled_recordings ADD COLUMN program_start_ts REAL")
    rows = conn.execute("SELECT id FROM scheduled_recordings WHERE program_start_ts IS NULL").fetchall()
    for (scheduled_id,) in rows:
        suffix = scheduled_id.rsplit("_", 1)[-1]
        if scheduled_id.startswith("sched_") and suffix.isdecimal():
            conn.execute(
                "UPDATE scheduled_recordings SET program_start_ts = ? WHERE id = ?", (float(suffix), scheduled_id)
            )


# One-time official rules materialized by hdhomerun_series_watch, so a later run
# can tell "never scheduled" from "the user cancelled it", and can withdraw the
# ones it created. official_rule_id is NULL for a rule the user made themselves.
def _migration_20(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hdhomerun_series_watch_airings (
            watch_id TEXT NOT NULL,
            start_ts REAL NOT NULL,
            series_id TEXT NOT NULL,
            episode_key TEXT,
            official_rule_id TEXT,
            stale INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (watch_id, start_ts)
        )
        """
    )


# Session ids used to be stored as is, so a copy of the database held working
# cookies. Hashing the existing rows keeps everyone signed in.
def _migration_21(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "sessions" not in tables:
        return
    for (session_id,) in conn.execute("SELECT id FROM sessions").fetchall():
        conn.execute("UPDATE sessions SET id = ? WHERE id = ?", (hash_token(session_id), session_id))


def _migration_22(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "recordings" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        if "protected" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN protected INTEGER NOT NULL DEFAULT 0")


# game_final_ts: when a recorded game was first seen to be over, to suggest
# where to trim. trim_original_path: the untrimmed file while it is kept.
def _migration_23(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "recordings" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        if "game_final_ts" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN game_final_ts REAL")
        if "trim_original_path" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN trim_original_path TEXT")


# TheSportsDB stopped accepting the app's key in October 2026, and before that it
# didn't know many teams ESPN has a logo of. What was saved in place of a team's
# artwork is forgotten, so that it is looked up again.
# Guide rows take theirs from the cache at every refresh.
def _migration_24(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "poster_url_cache" in tables:
        conn.execute(
            "DELETE FROM poster_url_cache WHERE category = 'sports' "
            "AND (poster_url IS NULL OR poster_url NOT LIKE 'https://r2.thesportsdb.com/images/media/team/%')"
        )
    if "recordings" in tables:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        if "image_url" in cols:
            conn.execute(
                "UPDATE recordings SET image_url = NULL "
                "WHERE image_url LIKE 'https://r2.thesportsdb.com/images/media/league/badge/%'"
            )


# The league badges the app used until then no longer exist.
def _migration_25(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    badges = "LIKE 'https://r2.thesportsdb.com/images/media/league/badge/%'"
    if "poster_url_cache" in tables:
        conn.execute(f"DELETE FROM poster_url_cache WHERE poster_url {badges}")
    for table in ("recordings", "guide_programs"):
        if table in tables and "image_url" in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"UPDATE {table} SET image_url = NULL WHERE image_url {badges}")


# Whether the guide lists a game on the channel it would be recorded from (see
# app.dvr.builtin.sports_guide_match).
def _migration_26(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sports_tracked_events)")}
    if cols and "guide_state" not in cols:
        conn.execute("ALTER TABLE sports_tracked_events ADD COLUMN guide_state TEXT")


# Which rule recorded each recording. Sports and single rules are deleted once
# they have run, so the rule's label is kept on the recording (see
# app.dvr.builtin.rule_source). Recordings whose rule still exists are filled in.
def _migration_27(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)")}
    if not cols:
        return
    for col in ("rule_id", "rule_title", "rule_source"):
        if col not in cols:
            conn.execute(f"ALTER TABLE recordings ADD COLUMN {col} TEXT")

    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"scheduled_recordings", "recording_rules", "sports_tracked_events", "sports_favorites"} <= tables:
        return

    from app.dvr.builtin import rule_source

    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT rec.id AS recording_id, rule.* FROM recordings rec "
        "JOIN scheduled_recordings s ON s.id = rec.scheduled_recording_id "
        "JOIN recording_rules rule ON rule.id = s.rule_id "
        "WHERE rec.rule_id IS NULL"
    ).fetchall()
    for row in rows:
        rule = dict(row)
        event = conn.execute(
            "SELECT * FROM sports_tracked_events WHERE recording_rule_id = ?", (rule["id"],)
        ).fetchone()
        favorite = (
            conn.execute("SELECT * FROM sports_favorites WHERE id = ?", (event["favorite_id"],)).fetchone()
            if event
            else None
        )
        described = rule_source.describe(rule, dict(event) if event else None, dict(favorite) if favorite else None)
        conn.execute(
            "UPDATE recordings SET rule_id = ?, rule_title = ?, rule_source = ? WHERE id = ?",
            (described["rule_id"], described["rule_title"], described["rule_source"], rule["recording_id"]),
        )


# TMDB release dates of movies, keyed by normalized title (see
# app.dvr.builtin.release_dates). release_date IS NULL is a confirmed miss,
# retried after a while; a found date is kept forever.
_migration_28 = """
CREATE TABLE IF NOT EXISTS movie_release_cache (
    cache_key TEXT PRIMARY KEY,
    release_date TEXT,
    looked_up_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_movie_release_cache_looked_up_at ON movie_release_cache (looked_up_at);
"""

# How well known and rated each movie/show title is on TMDB (see
# app.dvr.builtin.title_ratings), for ranking Discovery. vote_count IS NULL
# is a confirmed miss.
_migration_29 = """
CREATE TABLE IF NOT EXISTS title_rating_cache (
    kind TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    popularity REAL,
    vote_average REAL,
    vote_count INTEGER,
    looked_up_at TEXT NOT NULL,
    PRIMARY KEY (kind, cache_key)
);
CREATE INDEX IF NOT EXISTS idx_title_rating_cache_looked_up_at ON title_rating_cache (looked_up_at);
"""


# Permanent commercial removal: a per-rule override like comskip_override (see
# app.dvr.media.commercial_cut), and when each kept original was made, so that
# it can be deleted after the days the admin chose. Originals kept from before
# count from now.
def _migration_30(conn: sqlite3.Connection) -> None:
    rule_cols = {row[1] for row in conn.execute("PRAGMA table_info(recording_rules)")}
    if rule_cols and "commercial_cut_override" not in rule_cols:
        conn.execute("ALTER TABLE recording_rules ADD COLUMN commercial_cut_override TEXT NOT NULL DEFAULT 'default'")
    recording_cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)")}
    if recording_cols and "trim_original_created_at" not in recording_cols:
        conn.execute("ALTER TABLE recordings ADD COLUMN trim_original_created_at REAL")
        conn.execute(
            "UPDATE recordings SET trim_original_created_at = CAST(strftime('%s', 'now') AS REAL) "
            "WHERE trim_original_path IS NOT NULL"
        )


_MIGRATIONS: tuple[str | Callable[[sqlite3.Connection], None], ...] = (
    _MIGRATION_1,
    _MIGRATION_2,
    _migration_3,
    _MIGRATION_4,
    _MIGRATION_5,
    _MIGRATION_6,
    _migration_7,
    _migration_8,
    _migration_9,
    _migration_10,
    _migration_11,
    _MIGRATION_12,
    _MIGRATION_13,
    _migration_14,
    _migration_15,
    _migration_16,
    _migration_17,
    _migration_18,
    _migration_19,
    _migration_20,
    _migration_21,
    _migration_22,
    _migration_23,
    _migration_24,
    _migration_25,
    _migration_26,
    _migration_27,
    _migration_28,
    _migration_29,
    _migration_30,
)


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Applies each un-run migration as its own atomic unit: that migration's
    writes and its `PRAGMA user_version` bump commit (or roll back) together,
    so a crash mid-migration leaves `user_version` pointing at the last
    migration that actually completed.
    """
    conn.isolation_level = None
    current_version = conn.execute("PRAGMA user_version").fetchone()[0]
    for offset, migration in enumerate(_MIGRATIONS[current_version:]):
        version = current_version + offset + 1
        if callable(migration):
            conn.execute("BEGIN")
            try:
                migration(conn)
                conn.execute(f"PRAGMA user_version = {version}")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        else:
            conn.executescript(f"BEGIN;\n{migration}\nPRAGMA user_version = {version};\nCOMMIT;")


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(_SCHEMA)
        _apply_migrations(conn)
