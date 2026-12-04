"""Persistent cache of TMDB movie release dates (see app.dvr.builtin.release_dates),
so each movie title is looked up once rather than on every guide refresh."""

from __future__ import annotations

from typing import Any

from app.storage.db.connection import _connect, _upsert


def get_cached_release_dates(cache_keys: list[str]) -> dict[str, dict[str, Any]]:
    """Keys that have been looked up (a date, or a confirmed miss as None).
    A key absent from the result has never been looked up."""
    keys = list(dict.fromkeys(cache_keys))
    if not keys:
        return {}
    result: dict[str, dict[str, Any]] = {}
    with _connect() as conn:
        for i in range(0, len(keys), 500):
            chunk = keys[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT cache_key, release_date, looked_up_at FROM movie_release_cache "
                f"WHERE cache_key IN ({placeholders})",
                chunk,
            ).fetchall()
            for r in rows:
                result[r["cache_key"]] = dict(r)
    return result


def upsert_release_dates(entries: list[dict[str, Any]]) -> None:
    """Each entry: {cache_key, release_date (nullable), looked_up_at}."""
    if not entries:
        return
    with _connect() as conn:
        for entry in entries:
            _upsert(conn, "movie_release_cache", entry, ("cache_key",))


def delete_expired_release_misses(before_iso: str) -> None:
    """Only purges confirmed misses; a found release date never expires."""
    with _connect() as conn:
        conn.execute(
            "DELETE FROM movie_release_cache WHERE release_date IS NULL AND looked_up_at < ?",
            (before_iso,),
        )
