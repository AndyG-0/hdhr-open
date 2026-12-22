"""Persistent cache of TMDB ratings of movie and show titles (see
app.dvr.builtin.title_ratings), so each title is looked up once rather than on
every guide refresh."""

from __future__ import annotations

from typing import Any

from app.storage.db.connection import _connect, _upsert


def get_cached_title_ratings(keys: list[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
    """(kind, cache_key) pairs that have been looked up, a hit or a confirmed
    miss (vote_count None). A pair absent from the result was never looked up."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return {}
    result: dict[tuple[str, str], dict[str, Any]] = {}
    with _connect() as conn:
        for kind in {k for k, _ in wanted}:
            cache_keys = [key for k, key in wanted if k == kind]
            for i in range(0, len(cache_keys), 500):
                chunk = cache_keys[i : i + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT kind, cache_key, popularity, vote_average, vote_count, looked_up_at "
                    f"FROM title_rating_cache WHERE kind = ? AND cache_key IN ({placeholders})",
                    [kind, *chunk],
                ).fetchall()
                for r in rows:
                    result[(r["kind"], r["cache_key"])] = dict(r)
    return result


def upsert_title_ratings(entries: list[dict[str, Any]]) -> None:
    """Each entry: {kind, cache_key, popularity, vote_average, vote_count, looked_up_at}."""
    if not entries:
        return
    with _connect() as conn:
        for entry in entries:
            _upsert(conn, "title_rating_cache", entry, ("kind", "cache_key"))


def delete_expired_title_ratings(misses_before_iso: str, hits_before_iso: str) -> None:
    """Misses are retried sooner than hits, whose ratings only drift."""
    with _connect() as conn:
        conn.execute(
            "DELETE FROM title_rating_cache WHERE "
            "(vote_count IS NULL AND looked_up_at < ?) OR (vote_count IS NOT NULL AND looked_up_at < ?)",
            (misses_before_iso, hits_before_iso),
        )
