"""Recording rules, their expanded scheduled-recording instances, and the
recorded (or in-progress) files produced from them by the builtin DVR.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.storage.cache import cache
from app.storage.db.connection import _connect, _upsert, _validate_update_columns

_RECORDINGS_CACHE_PREFIX = "dvr_recordings:"

_RECORDING_UPDATABLE_COLUMNS = frozenset(
    {
        "scheduled_recording_id",
        "rule_id",
        "rule_title",
        "rule_source",
        "title",
        "episode_title",
        "season_number",
        "episode_number",
        "synopsis",
        "channel_id",
        "channel_name_snapshot",
        "start_ts",
        "end_ts",
        "original_air_date",
        "category",
        "file_path",
        "file_size_bytes",
        "duration_seconds",
        "status",
        "image_url",
        "has_captions",
        "video_codec",
        "video_width",
        "video_height",
        "audio_codec",
        "audio_channels",
        "media_info",
        "is_temporary",
        "last_heartbeat_at",
        "comskip_status",
        "comskip_attempts",
        "pid",
        "game_final_ts",
        "trim_original_path",
        "trim_original_created_at",
    }
)

_RECORDING_RULE_UPDATABLE_COLUMNS = frozenset(
    {
        "title",
        "series_match_key",
        "channel_id",
        "start_padding_seconds",
        "end_padding_seconds",
        "new_only",
        "priority",
        "max_episodes_to_keep",
        "title_match_mode",
        "keyword_query",
        "fallback_reason",
        "comskip_override",
        "commercial_cut_override",
    }
)


def create_recording_rule(rule: dict[str, Any]) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO recording_rules (id, provider, type, title, series_match_key, channel_id, "
            "start_padding_seconds, end_padding_seconds, new_only, priority, max_episodes_to_keep, "
            "title_match_mode, keyword_query, fallback_reason, comskip_override, commercial_cut_override, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rule["id"],
                rule["provider"],
                rule["type"],
                rule["title"],
                rule.get("series_match_key"),
                rule.get("channel_id"),
                rule.get("start_padding_seconds", 0),
                rule.get("end_padding_seconds", 0),
                int(rule.get("new_only", True)),
                rule.get("priority", 0),
                rule.get("max_episodes_to_keep"),
                rule.get("title_match_mode") or "exact",
                rule.get("keyword_query"),
                rule.get("fallback_reason"),
                rule.get("comskip_override") or "default",
                rule.get("commercial_cut_override") or "default",
                rule.get("created_at") or datetime.now(UTC).isoformat(),
            ),
        )


def list_recording_rules(provider: str | None = None) -> list[dict[str, Any]]:
    with _connect() as conn:
        if provider is None:
            rows = conn.execute("SELECT * FROM recording_rules ORDER BY created_at").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM recording_rules WHERE provider = ? ORDER BY created_at", (provider,)
            ).fetchall()
    return [dict(row) for row in rows]


def get_recording_rule(rule_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM recording_rules WHERE id = ?", (rule_id,)).fetchone()
    return None if row is None else dict(row)


def delete_recording_rule(rule_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM recording_rules WHERE id = ?", (rule_id,))


def update_recording_rule(rule_id: str, **fields: Any) -> None:
    if not fields:
        return
    _validate_update_columns("recording_rules", _RECORDING_RULE_UPDATABLE_COLUMNS, fields)
    columns = ", ".join(f"{key} = ?" for key in fields)
    with _connect() as conn:
        conn.execute(f"UPDATE recording_rules SET {columns} WHERE id = ?", (*fields.values(), rule_id))


def add_series_watch_airing(airing: dict[str, Any]) -> None:
    with _connect() as conn:
        _upsert(conn, "hdhomerun_series_watch_airings", airing, ("watch_id", "start_ts"))


def list_series_watch_airings() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM hdhomerun_series_watch_airings ORDER BY start_ts").fetchall()
    return [dict(row) for row in rows]


def mark_series_watch_airings_stale(watch_id: str) -> None:
    """The watch changed: whatever it has pending must be withdrawn."""
    with _connect() as conn:
        conn.execute("UPDATE hdhomerun_series_watch_airings SET stale = 1 WHERE watch_id = ?", (watch_id,))


def delete_series_watch_airing(watch_id: str, start_ts: float) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM hdhomerun_series_watch_airings WHERE watch_id = ? AND start_ts = ?", (watch_id, start_ts)
        )


def prune_series_watch_airings(before_ts: float) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM hdhomerun_series_watch_airings WHERE start_ts < ?", (before_ts,))


def upsert_scheduled_recording(scheduled: dict[str, Any]) -> None:
    """Insert or refresh a pending row. A row that has already been acted on
    (in progress, completed, failed, ...) is never overwritten."""
    with _connect() as conn:
        row = conn.execute("SELECT status FROM scheduled_recordings WHERE id = ?", (scheduled["id"],)).fetchone()
        if row is not None and row[0] != "scheduled":
            return
        _upsert(conn, "scheduled_recordings", scheduled, ("id",))


def requeue_scheduled_recording(scheduled_id: str, end_ts: float) -> None:
    """Put an interrupted, still-airing recording back in the queue so the
    engine records the remainder (as a second file) up to `end_ts`."""
    with _connect() as conn:
        conn.execute(
            "UPDATE scheduled_recordings SET status = 'scheduled', recording_id = NULL, end_ts = MAX(end_ts, ?) "
            "WHERE id = ?",
            (end_ts, scheduled_id),
        )


def list_scheduled_recordings(status: str | None = None) -> list[dict[str, Any]]:
    with _connect() as conn:
        if status is None:
            rows = conn.execute("SELECT * FROM scheduled_recordings ORDER BY start_ts").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM scheduled_recordings WHERE status = ? ORDER BY start_ts", (status,)
            ).fetchall()
    return [dict(row) for row in rows]


def get_scheduled_recording(scheduled_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM scheduled_recordings WHERE id = ?", (scheduled_id,)).fetchone()
    return dict(row) if row else None


def cancel_scheduled_recording(scheduled_id: str) -> bool:
    """Returns False when it is no longer pending."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE scheduled_recordings SET status = 'cancelled' WHERE id = ? AND status = 'scheduled'",
            (scheduled_id,),
        )
    return cur.rowcount > 0


def delete_scheduled_recordings_for_rule(rule_id: str, *, keep_cancelled: bool = False) -> None:
    """Delete what a rule has pending and, unless `keep_cancelled`, what was
    cancelled for it."""
    with _connect() as conn:
        conn.execute("DELETE FROM scheduled_recordings WHERE rule_id = ? AND status = 'scheduled'", (rule_id,))
        if not keep_cancelled:
            conn.execute("DELETE FROM scheduled_recordings WHERE rule_id = ? AND status = 'cancelled'", (rule_id,))


def mark_scheduled_recording_in_progress(scheduled_id: str, recording_id: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE scheduled_recordings SET status = 'in_progress', recording_id = ? WHERE id = ?",
            (recording_id, scheduled_id),
        )


def update_scheduled_recording_status(scheduled_id: str, status: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE scheduled_recordings SET status = ? WHERE id = ?", (status, scheduled_id))


def mark_in_progress_scheduled_recordings_interrupted(exclude_ids: set[str] | None = None) -> None:
    """Marks every dangling 'in_progress' scheduled recording 'interrupted', except
    `exclude_ids` - used by DVREngine.recover_on_startup() to skip recordings whose
    orphaned ffmpeg writer was found to still be alive and still recording, which
    are genuinely still in progress rather than interrupted.
    """
    with _connect() as conn:
        if not exclude_ids:
            conn.execute("UPDATE scheduled_recordings SET status = 'interrupted' WHERE status = 'in_progress'")
        else:
            placeholders = ", ".join("?" * len(exclude_ids))
            conn.execute(
                "UPDATE scheduled_recordings SET status = 'interrupted' "
                f"WHERE status = 'in_progress' AND id NOT IN ({placeholders})",
                tuple(exclude_ids),
            )


def create_recording(recording: dict[str, Any]) -> None:
    with _connect() as conn:
        _upsert(conn, "recordings", recording, ("id",))
    cache.delete_prefix(_RECORDINGS_CACHE_PREFIX)


def update_recording(recording_id: str, **fields: Any) -> None:
    if not fields:
        return
    _validate_update_columns("recordings", _RECORDING_UPDATABLE_COLUMNS, fields)
    columns = ", ".join(f"{key} = ?" for key in fields)
    with _connect() as conn:
        conn.execute(f"UPDATE recordings SET {columns} WHERE id = ?", (*fields.values(), recording_id))
    # Watch-session heartbeats update only this field on every tick (see
    # app/dvr/builtin/watch.py), and it never affects search/listing output,
    # so invalidating on it would thrash the cache for anyone else browsing
    # recordings while a recording is being actively watched.
    if set(fields.keys()) != {"last_heartbeat_at"}:
        cache.delete_prefix(_RECORDINGS_CACHE_PREFIX)


def set_recording_protected(recording_id: str, protected: bool) -> list[str]:
    """Keep a recording, and every other part of a resumed airing, from being
    deleted automatically - or stop doing so. Returns the ids of those parts."""
    with _connect() as conn:
        rows = conn.execute(
            "UPDATE recordings SET protected = ? WHERE id = ? OR scheduled_recording_id = "
            "(SELECT scheduled_recording_id FROM recordings WHERE id = ?) RETURNING id",
            (int(protected), recording_id, recording_id),
        ).fetchall()
    cache.delete_prefix(_RECORDINGS_CACHE_PREFIX)
    return [row["id"] for row in rows]


def list_protected_recording_ids() -> set[str]:
    """Includes parts of a protected airing recorded after it was protected."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id FROM recordings WHERE protected = 1 OR scheduled_recording_id IN "
            "(SELECT scheduled_recording_id FROM recordings WHERE protected = 1)"
        ).fetchall()
    return {row["id"] for row in rows}


def _escape_like(term: str) -> str:
    """Escape SQLite LIKE wildcards so a literal '%'/'_' in user input can't
    act as one; paired with `ESCAPE '\\'` in the calling query.
    """
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_recordings(*, search: str | None = None, limit: int | None = None, offset: int = 0) -> list[dict[str, Any]]:
    """Like `list_recordings()`, optionally filtered by a case-insensitive
    substring match against title/episode_title/synopsis/category/channel
    name, with true SQL-level LIMIT/OFFSET pagination.
    """
    query = "SELECT * FROM recordings"
    params: list[Any] = []
    if search:
        pattern = f"%{_escape_like(search)}%"
        query += (
            " WHERE title LIKE ? ESCAPE '\\'"
            " OR episode_title LIKE ? ESCAPE '\\'"
            " OR synopsis LIKE ? ESCAPE '\\'"
            " OR category LIKE ? ESCAPE '\\'"
            " OR channel_name_snapshot LIKE ? ESCAPE '\\'"
        )
        params.extend([pattern] * 5)
    query += " ORDER BY start_ts DESC"
    if limit is not None:
        query += " LIMIT ? OFFSET ?"
        params.extend([limit, offset])
    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def list_recordings() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM recordings ORDER BY start_ts DESC").fetchall()
    return [dict(row) for row in rows]


def list_completed_recordings() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM recordings WHERE status = 'completed' ORDER BY start_ts ASC").fetchall()
    return [dict(row) for row in rows]


def list_completed_recordings_for_rule(rule_id: str) -> list[dict[str, Any]]:
    """Completed recordings produced by this rule, oldest first. Manual
    recordings and other rules' recordings of the same show are excluded."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT r.* FROM recordings r JOIN scheduled_recordings sr ON sr.id = r.scheduled_recording_id "
            "WHERE r.status = 'completed' AND sr.rule_id = ? ORDER BY r.start_ts ASC",
            (rule_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_recording(recording_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM recordings WHERE id = ?", (recording_id,)).fetchone()
    return None if row is None else dict(row)


def get_comskip_override_for_recording(recording_id: str) -> str:
    """'default'|'always'|'never' from the recording_rule that produced
    recording_id, or 'default' for a manual/one-off recording.
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT rr.comskip_override FROM recordings r "
            "JOIN scheduled_recordings sr ON sr.id = r.scheduled_recording_id "
            "JOIN recording_rules rr ON rr.id = sr.rule_id "
            "WHERE r.id = ?",
            (recording_id,),
        ).fetchone()
    return row[0] if row else "default"


def get_commercial_cut_override_for_recording(recording_id: str) -> str:
    """Like `get_comskip_override_for_recording`, for commercial removal."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT rr.commercial_cut_override FROM recordings r "
            "JOIN scheduled_recordings sr ON sr.id = r.scheduled_recording_id "
            "JOIN recording_rules rr ON rr.id = sr.rule_id "
            "WHERE r.id = ?",
            (recording_id,),
        ).fetchone()
    return row[0] if row else "default"


def delete_recording(recording_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))
    cache.delete_prefix(_RECORDINGS_CACHE_PREFIX)


def get_hdhomerun_comskip_status(recording_id: str) -> dict[str, Any] | None:
    """Comskip status/attempts tracked for a HDHomeRun-DVR recording - these
    have no row in `recordings` (see `hdhomerun_comskip_status`'s own
    comment in the schema), so they're tracked in this separate table
    instead, keyed by the HDHomeRun engine's own recording ID.
    """
    with _connect() as conn:
        row = conn.execute("SELECT * FROM hdhomerun_comskip_status WHERE recording_id = ?", (recording_id,)).fetchone()
    return None if row is None else dict(row)


def get_hdhomerun_comskip_status_by_filename(filename: str) -> dict[str, Any] | None:
    """Same as `get_hdhomerun_comskip_status`, matched on the DVR filename -
    finds rows written under an older recording-ID scheme (see
    `hdhomerun.recordings._recording_id`) so the sweep can re-key them.
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM hdhomerun_comskip_status WHERE filename = ? ORDER BY updated_at DESC LIMIT 1",
            (filename,),
        ).fetchone()
    return None if row is None else dict(row)


def upsert_hdhomerun_comskip_status(recording_id: str, filename: str, status: str, attempts: int) -> None:
    with _connect() as conn:
        _upsert(
            conn,
            "hdhomerun_comskip_status",
            {
                "recording_id": recording_id,
                "filename": filename,
                "status": status,
                "attempts": attempts,
                "updated_at": datetime.now(UTC).isoformat(),
            },
            key_columns=("recording_id",),
        )
