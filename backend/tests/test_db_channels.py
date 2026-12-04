from __future__ import annotations

from app.storage import db


def test_upsert_channel_creates_row(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True)

    channel = db.get_channel("ch1")

    assert channel["channel_number"] == "4.1"
    assert channel["name"] == "WNBC"
    assert channel["is_hd"] == 1
    assert channel["is_favorite"] == 0
    assert channel["hidden"] == 0


def test_upsert_channel_preserves_user_edits_on_existing_row(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True)
    # A manual hide must also mark hidden_is_manual (as the API layer does)
    # for it to survive a resync - see test_upsert_channel_syncs_hidden_to_is_drm
    # for the auto-hide behavior this is guarding against.
    db.update_channel("ch1", is_favorite=1, hidden=1, hidden_is_manual=1, sort_order=5)

    # Simulate a subsequent guide-refresh cycle re-syncing tuner-sourced fields.
    db.upsert_channel("ch1", "4.1", "WNBC HD", True)

    channel = db.get_channel("ch1")

    assert channel["name"] == "WNBC HD"
    assert channel["is_favorite"] == 1
    assert channel["hidden"] == 1
    assert channel["sort_order"] == 5


def test_upsert_channel_persists_is_drm(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=True)

    channel = db.get_channel("ch1")

    assert channel["is_drm"] == 1


def test_upsert_channel_auto_hides_when_drm_detected(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=False)
    assert db.get_channel("ch1")["hidden"] == 0

    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=True)

    channel = db.get_channel("ch1")
    assert channel["is_drm"] == 1
    assert channel["hidden"] == 1
    assert channel["hidden_is_manual"] == 0


def test_upsert_channel_auto_unhides_when_drm_lifted(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=True)
    assert db.get_channel("ch1")["hidden"] == 1

    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=False)

    assert db.get_channel("ch1")["hidden"] == 0


def test_upsert_channel_does_not_clobber_manual_hidden_override(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=True)
    assert db.get_channel("ch1")["hidden"] == 1

    # User manually shows the channel despite the DRM flag.
    db.update_channel("ch1", hidden=0, hidden_is_manual=1)

    # A subsequent resync still reports is_drm=True but must not re-hide it.
    db.upsert_channel("ch1", "4.1", "WNBC", True, is_drm=True)

    channel = db.get_channel("ch1")
    assert channel["is_drm"] == 1
    assert channel["hidden"] == 0


def test_get_channel_by_number_returns_none_when_missing(tmp_db):
    assert db.get_channel_by_number("99.9") is None


def test_get_channel_by_number_finds_existing(tmp_db):
    db.upsert_channel("ch1", "4.1", "WNBC", True)

    channel = db.get_channel_by_number("4.1")

    assert channel["id"] == "ch1"


def _row(channel_id: str, provider: str, start_ts: float, title: str) -> dict:
    return {
        "channel_id": channel_id,
        "source_provider": provider,
        "external_program_id": None,
        "title": title,
        "episode_title": None,
        "season_number": None,
        "episode_number": None,
        "synopsis": None,
        "start_ts": start_ts,
        "end_ts": start_ts + 1800,
        "original_air_date": None,
        "image_url": None,
        "is_new": 0,
        "category": None,
    }


def test_resolve_guide_programs_prefers_pinned_provider(tmp_db):
    channels = [{"id": "ch1", "guide_provider": "hdhomerun_cloud"}]
    rows = [_row("ch1", "hdhomerun_cloud", 100, "Cloud Show"), _row("ch1", "xmltv", 100, "XMLTV Show")]

    resolved = db.resolve_guide_programs(channels, rows)

    assert [r["title"] for r in resolved["ch1"]] == ["Cloud Show"]


def test_resolve_guide_programs_falls_back_to_default_priority_when_unpinned(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]
    rows = [_row("ch1", "xmltv", 100, "XMLTV Show"), _row("ch1", "hdhomerun_cloud", 100, "Cloud Show")]

    resolved = db.resolve_guide_programs(channels, rows)

    assert [r["title"] for r in resolved["ch1"]] == ["XMLTV Show"]


def test_resolve_guide_programs_falls_back_to_hdhomerun_when_external_providers_have_no_rows(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]
    rows = [_row("ch1", "hdhomerun_cloud", 100, "Cloud Show")]

    resolved = db.resolve_guide_programs(channels, rows)

    assert [r["title"] for r in resolved["ch1"]] == ["Cloud Show"]


def test_resolve_guide_programs_falls_back_when_pinned_provider_has_no_rows(tmp_db):
    channels = [{"id": "ch1", "guide_provider": "xmltv"}]
    rows = [_row("ch1", "hdhomerun_cloud", 100, "Cloud Show")]

    resolved = db.resolve_guide_programs(channels, rows)

    assert [r["title"] for r in resolved["ch1"]] == ["Cloud Show"]


def test_resolve_guide_programs_omits_channels_with_no_rows(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]

    resolved = db.resolve_guide_programs(channels, [])

    assert resolved == {}


def test_resolve_guide_programs_sorts_by_start_ts(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]
    rows = [
        _row("ch1", "hdhomerun_cloud", 200, "Later Show"),
        _row("ch1", "hdhomerun_cloud", 100, "Earlier Show"),
    ]

    resolved = db.resolve_guide_programs(channels, rows)

    assert [r["title"] for r in resolved["ch1"]] == ["Earlier Show", "Later Show"]


def test_resolve_guide_programs_enriches_series_id_from_hdhomerun_cloud(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]
    xml_row = _row("ch1", "xmltv", 100, "Jeopardy!")
    xml_row["external_program_id"] = None
    xml_row["image_url"] = None

    cloud_row = _row("ch1", "hdhomerun_cloud", 100, "Jeopardy!")
    cloud_row["external_program_id"] = "EP_JEOPARDY_123"
    cloud_row["image_url"] = "https://img.hdhomerun.com/titles/jeopardy.jpg"
    cloud_row["synopsis"] = "Contestants answer trivia questions."

    resolved = db.resolve_guide_programs(channels, [xml_row, cloud_row], default_priority=("xmltv", "hdhomerun_cloud"))

    assert len(resolved["ch1"]) == 1
    enriched = resolved["ch1"][0]
    assert enriched["title"] == "Jeopardy!"
    assert enriched["source_provider"] == "xmltv"
    assert enriched["external_program_id"] == "EP_JEOPARDY_123"
    assert enriched["image_url"] == "https://img.hdhomerun.com/titles/jeopardy.jpg"
    assert enriched["synopsis"] == "Contestants answer trivia questions."


def test_resolve_guide_programs_enriches_original_air_date_from_hdhomerun_cloud(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]
    xml_row = _row("ch1", "xmltv", 100, "The Addams Family")
    cloud_row = _row("ch1", "hdhomerun_cloud", 100, "The Addams Family")
    cloud_row["external_program_id"] = "MV_ADDAMS"
    cloud_row["original_air_date"] = "662688000"
    cloud_row["category"] = "Movie"

    resolved = db.resolve_guide_programs(channels, [xml_row, cloud_row], default_priority=("xmltv", "hdhomerun_cloud"))

    enriched = resolved["ch1"][0]
    assert enriched["source_provider"] == "xmltv"
    assert enriched["original_air_date"] == "662688000"
    assert enriched["category"] == "Movie"


def test_resolve_guide_programs_keeps_xmltv_original_air_date_when_present(tmp_db):
    channels = [{"id": "ch1", "guide_provider": None}]
    xml_row = _row("ch1", "xmltv", 100, "Show")
    xml_row["original_air_date"] = "2001-03-04"
    cloud_row = _row("ch1", "hdhomerun_cloud", 100, "Show")
    cloud_row["external_program_id"] = "EP_SHOW"
    cloud_row["original_air_date"] = "983664000"

    resolved = db.resolve_guide_programs(channels, [xml_row, cloud_row], default_priority=("xmltv", "hdhomerun_cloud"))

    assert resolved["ch1"][0]["original_air_date"] == "2001-03-04"


def test_resolve_guide_programs_fills_a_movie_release_date_from_the_cache(tmp_db):
    db.upsert_release_dates([{"cache_key": "snowbeast", "release_date": "1977-04-28", "looked_up_at": "2026-12-01"}])
    channels = [{"id": "ch1", "guide_provider": None}]
    movie = {**_row("ch1", "xmltv", 100, "Snowbeast"), "category": "Movie"}
    episode = {**_row("ch1", "xmltv", 2000, "Snowbeast"), "category": "Movie", "episode_title": "Pilot"}
    dated = {**_row("ch1", "xmltv", 4000, "Snowbeast"), "category": "Movie", "original_air_date": "1999"}

    resolved = db.resolve_guide_programs(channels, [movie, episode, dated])

    assert [r["original_air_date"] for r in resolved["ch1"]] == ["1977-04-28", None, "1999"]
