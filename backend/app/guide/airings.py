from __future__ import annotations

from typing import Any

from app.dvr.builtin.poster_lookup import classify_category, is_movie, matchup_teams


def row_to_airing(row: dict[str, Any], channel_number: str) -> dict[str, Any]:
    episode_number = row["episode_number"]
    if row["season_number"] is not None and episode_number is not None:
        episode_number_str = f"{row['season_number']}.{episode_number}"
    elif episode_number is not None:
        episode_number_str = str(episode_number)
    else:
        episode_number_str = None
    return {
        "series_id": row["external_program_id"],
        "title": row["title"],
        "episode_title": row["episode_title"],
        "episode_number": episode_number_str,
        "season_number": row.get("season_number"),
        "synopsis": row["synopsis"],
        "start": row["start_ts"],
        "end": row["end_ts"],
        "original_airdate": row["original_air_date"],
        "image_url": row["image_url"],
        "channel_number": channel_number,
        "category": row.get("category"),
        "category_type": classify_category(
            title=row.get("title") or "", episode_title=row.get("episode_title"), category=row.get("category")
        ),
        "is_movie": is_movie(row),
        "matchup_teams": matchup_teams(row.get("episode_title"), row.get("category")),
        "is_new": bool(row.get("is_new", 0)),
        "audio": row.get("audio"),
        "has_cc": bool(row.get("has_subtitles", 1)) if row.get("has_subtitles") is not None else True,
    }
