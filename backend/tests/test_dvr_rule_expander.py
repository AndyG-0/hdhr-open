from __future__ import annotations

import time
import uuid

import pytest

from app.dvr.builtin.rule_expander import (
    _SINGLE_RULE_FALLBACK_GRACE_SECONDS,
    _index_scheduled,
    _is_already_recorded_or_scheduled,
    _keyword_matches,
    _match_airing,
    _title_matches,
    cancel_airing,
    cleanup_expired_single_rules,
    expand_rules_sync,
    normalize_title,
    remove_rule,
    restore_airing,
    update_rule,
)
from app.errors import ConflictError, NotFoundError
from app.storage import db


def test_normalize_title():
    assert normalize_title("  The   Office   ") == "the office"
    assert normalize_title("Breaking Bad") == "breaking bad"


def test_dedup_catches_entries_straddling_a_bucket_boundary():
    # start_ts=299 and start_ts=549 land in different 300s-aligned buckets
    # (0 and 1) but are only 250s apart, well within the 300s tolerance.
    by_channel_bucket: dict = {}
    by_rule_bucket: dict = {}
    _index_scheduled(
        {"channel_id": "ch1", "rule_id": "rule1", "start_ts": 299.0},
        by_channel_bucket,
        by_rule_bucket,
    )

    assert _is_already_recorded_or_scheduled(
        "rule1", "ch1", 549.0, {"title": "Some Show"}, by_channel_bucket, by_rule_bucket, {}, {}
    )


def test_dedup_does_not_match_entries_exactly_300s_apart():
    by_channel_bucket: dict = {}
    by_rule_bucket: dict = {}
    _index_scheduled(
        {"channel_id": "ch1", "rule_id": "rule1", "start_ts": 0.0},
        by_channel_bucket,
        by_rule_bucket,
    )

    assert not _is_already_recorded_or_scheduled(
        "rule1", "ch1", 300.0, {"title": "Some Show"}, by_channel_bucket, by_rule_bucket, {}, {}
    )


def test_expand_rules_hdhomerun_series_rule(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "4.1", "WNBC", True)
    now = time.time()

    # Seed guide programs with SiliconDust SeriesID
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP01234567",
                "title": "Jeopardy!",
                "episode_title": "Tournament of Champions",
                "season_number": 40,
                "episode_number": 150,
                "synopsis": "Trivia game.",
                "start_ts": now + 1000,
                "end_ts": now + 2800,
                "original_air_date": "2026-08-18",
                "image_url": "http://example.com/j.jpg",
                "is_new": 1,
                "category": "Game Show",
            }
        ]
    )

    # Create HDHomeRun-style rule matching on SeriesID
    rule_id = "rule_hdhr_1"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "series",
            "title": "Jeopardy!",
            "series_match_key": "EP01234567",
            "channel_id": "4.1",
            "start_padding_seconds": 60,
            "end_padding_seconds": 120,
            "new_only": True,
            "priority": 0,
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    s = scheduled[0]
    assert s["rule_id"] == rule_id
    assert s["title"] == "Jeopardy!"
    assert s["episode_title"] == "Tournament of Champions"
    assert s["synopsis"] == "Trivia game."
    assert s["image_url"] == "http://example.com/j.jpg"
    assert s["season_number"] == 40
    assert s["episode_number"] == 150
    assert s["original_air_date"] == "2026-08-18"
    assert s["category"] == "Game Show"
    # Padded start (1000 - 60) and end (2800 + 120)
    assert s["start_ts"] == now + 1000 - 60
    assert s["end_ts"] == now + 2800 + 120

    # Running expand_rules again should not create duplicate
    scheduled_second_pass = expand_rules_sync()
    assert len(scheduled_second_pass) == 0


def test_expand_rules_xmltv_epg_title_rule(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "9.1", "KCAL", True)
    now = time.time()

    # Seed guide programs from XMLTV (no vendor external_program_id)
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "Local News at 6",
                "episode_title": "Evening Edition",
                "season_number": None,
                "episode_number": None,
                "synopsis": "Daily local news.",
                "start_ts": now + 3600,
                "end_ts": now + 5400,
                "original_air_date": "2026-08-18",
                "image_url": None,
                "is_new": 1,
                "category": "News",
            }
        ]
    )

    # Create EPG rule matching on normalized title
    rule_id = "rule_epg_news"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "series",
            "title": "local news at 6",
            "series_match_key": "local news at 6",
            "channel_id": "9.1",
            "start_padding_seconds": 0,
            "end_padding_seconds": 60,
            "new_only": False,
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    assert scheduled[0]["title"] == "Local News at 6"
    assert scheduled[0]["channel_id"] == channel_id


def test_expand_rules_single_airing_rule(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "7.1", "KABC", True)
    now = time.time()
    airing_start = now + 7200

    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "Movie Night: Inception",
                "episode_title": None,
                "season_number": None,
                "episode_number": None,
                "synopsis": "A thief steals secrets through dreams.",
                "start_ts": airing_start,
                "end_ts": airing_start + 9000,
                "original_air_date": "2010-07-16",
                "image_url": None,
                "is_new": 0,
                "category": "Movie",
            }
        ]
    )

    # Create single airing rule with DateTimeOnly
    rule_id = "rule_movie_single"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "single",
            "title": "Movie Night: Inception",
            "series_match_key": str(int(airing_start)),
            "channel_id": "7.1",
            "start_padding_seconds": 30,
            "end_padding_seconds": 300,
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    assert scheduled[0]["title"] == "Movie Night: Inception"
    assert scheduled[0]["start_ts"] == airing_start - 30
    assert scheduled[0]["end_ts"] == airing_start + 9000 + 300


@pytest.mark.parametrize("prior_status", ["interrupted", "failed"])
def test_expand_rules_does_not_resurrect_an_interrupted_or_failed_airing(tmp_db, prior_status):
    """A backend restart stamps a still-in-progress scheduled recording
    'interrupted' (DVREngine.recover_on_startup), and a force-terminated
    capture that landed under the min-bytes threshold stamps it 'failed'
    (app.api.tuner.terminate_tuner) - either way, the very next expand_rules
    tick (which fires immediately on every startup) must not schedule a
    duplicate for the same still-in-window airing, which would stack a new
    tuner grab on a surviving orphan or silently undo a manual
    force-terminate."""
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "7.1", "KABC", True)
    now = time.time()
    airing_start = now + 7200

    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "Movie Night: Inception",
                "episode_title": None,
                "season_number": None,
                "episode_number": None,
                "synopsis": "A thief steals secrets through dreams.",
                "start_ts": airing_start,
                "end_ts": airing_start + 9000,
                "original_air_date": "2010-07-16",
                "image_url": None,
                "is_new": 0,
                "category": "Movie",
            }
        ]
    )

    rule_id = "rule_movie_single"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "single",
            "title": "Movie Night: Inception",
            "series_match_key": str(int(airing_start)),
            "channel_id": "7.1",
            "start_padding_seconds": 30,
            "end_padding_seconds": 300,
        }
    )

    db.upsert_scheduled_recording(
        {
            "id": "sched_already_tried",
            "rule_id": rule_id,
            "channel_id": "7.1",
            "title": "Movie Night: Inception",
            "start_ts": airing_start - 30,
            "end_ts": airing_start + 9000 + 300,
            "status": prior_status,
        }
    )

    scheduled = expand_rules_sync()
    assert scheduled == []


def test_expand_rules_skips_already_recorded_episodes(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "4.1", "WNBC", True)
    now = time.time()

    # Pre-record S01E01
    db.create_recording(
        {
            "id": "rec_done_1",
            "title": "Sitcom Show",
            "episode_title": "Pilot",
            "season_number": 1,
            "episode_number": 1,
            "channel_id": "4.1",
            "channel_name_snapshot": "WNBC",
            "start_ts": now - 86400,
            "end_ts": now - 84600,
            "file_path": "/tmp/test.ts",
            "status": "completed",
        }
    )

    # Guide has S01E01 rerun (is_new=0) and S01E02 (is_new=1)
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP_SITCOM",
                "title": "Sitcom Show",
                "episode_title": "Pilot",
                "season_number": 1,
                "episode_number": 1,
                "synopsis": "Rerun.",
                "start_ts": now + 1000,
                "end_ts": now + 2800,
                "original_air_date": "2020-01-01",
                "image_url": None,
                "is_new": 0,
                "category": "Comedy",
            },
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP_SITCOM",
                "title": "Sitcom Show",
                "episode_title": "Episode Two",
                "season_number": 1,
                "episode_number": 2,
                "synopsis": "New episode.",
                "start_ts": now + 3000,
                "end_ts": now + 4800,
                "original_air_date": "2026-08-18",
                "image_url": None,
                "is_new": 1,
                "category": "Comedy",
            },
        ]
    )

    db.create_recording_rule(
        {
            "id": "rule_sitcom",
            "provider": "builtin",
            "type": "series",
            "title": "Sitcom Show",
            "series_match_key": "EP_SITCOM",
            "channel_id": "4.1",
            "new_only": True,
        }
    )

    scheduled = expand_rules_sync()
    # S01E01 is skipped because it's not new and already completed; S01E02 is scheduled
    assert len(scheduled) == 1
    assert scheduled[0]["episode_title"] == "Episode Two"


def test_title_matches_exact_mode():
    assert _title_matches("College Football", "college   football", "exact")
    assert not _title_matches("College Football", "College Football: Ohio State", "exact")
    assert not _title_matches("", "College Football", "exact")
    assert not _title_matches("College Football", "", "exact")


def test_title_matches_contains_mode():
    assert _title_matches("College Football", "College Football: Ohio State at Michigan", "contains")
    assert not _title_matches("College Football", "NFL Football", "contains")


def test_keyword_matches_no_filter_matches_everything():
    assert _keyword_matches(None, {"synopsis": "anything"})
    assert _keyword_matches("", {"synopsis": "anything"})
    assert _keyword_matches("   ", {"synopsis": "anything"})


def test_keyword_matches_single_term_across_fields():
    assert _keyword_matches("Ohio State", {"synopsis": "Ohio State at Michigan", "title": "College Football"})
    assert _keyword_matches("Ohio State", {"episode_title": "Ohio State vs California"})
    assert _keyword_matches("Ohio State", {"category": "Ohio State Sports"})
    assert not _keyword_matches("Ohio State", {"synopsis": "Michigan at Penn State"})


def test_keyword_matches_is_case_and_whitespace_insensitive():
    assert _keyword_matches("ohio   state", {"synopsis": "Ohio State at Michigan"})


def test_keyword_matches_multi_term_is_or():
    query = "Ohio State, Michigan"
    assert _keyword_matches(query, {"synopsis": "Ohio State at Purdue"})
    assert _keyword_matches(query, {"synopsis": "Michigan at Purdue"})
    assert not _keyword_matches(query, {"synopsis": "Purdue at Indiana"})


def test_match_airing_legacy_rules_unaffected_by_new_fields():
    # A rule created before the migration has no title_match_mode/keyword_query
    # keys at all; a rule created after has them explicitly set to their
    # defaults ('exact', None). Both must behave identically to pre-existing
    # exact title matching.
    program = {"title": "Local News at 6", "external_program_id": None}
    legacy_rule = {"title": "Local News at 6", "series_match_key": "local news at 6"}
    modern_rule_with_defaults = {
        "title": "Local News at 6",
        "series_match_key": "local news at 6",
        "title_match_mode": "exact",
        "keyword_query": None,
    }
    assert _match_airing(legacy_rule, program)
    assert _match_airing(modern_rule_with_defaults, program)
    assert not _match_airing(legacy_rule, {"title": "Local News at 11", "external_program_id": None})


def test_match_airing_contains_mode_with_keyword_filter():
    rule = {
        "title": "College Football",
        "series_match_key": None,
        "title_match_mode": "contains",
        "keyword_query": "Ohio State",
    }
    matching = {"title": "College Football", "synopsis": "Ohio State at Michigan", "external_program_id": None}
    non_matching = {"title": "College Football", "synopsis": "Purdue at Indiana", "external_program_id": None}
    other_show = {"title": "NFL Football", "synopsis": "Ohio State at Michigan", "external_program_id": None}
    assert _match_airing(rule, matching)
    assert not _match_airing(rule, non_matching)
    assert not _match_airing(rule, other_show)


def test_expand_rules_keyword_rule_matches_only_synopsis_containing_keyword(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "5.1", "KTLA", True)
    now = time.time()

    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "College Football",
                "episode_title": None,
                "season_number": None,
                "episode_number": None,
                "synopsis": "Ohio State at Michigan.",
                "start_ts": now + 1000,
                "end_ts": now + 5000,
                "original_air_date": None,
                "image_url": None,
                "is_new": 1,
                "category": "Sports",
            },
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "College Football",
                "episode_title": None,
                "season_number": None,
                "episode_number": None,
                "synopsis": "Purdue at Indiana.",
                "start_ts": now + 10000,
                "end_ts": now + 14000,
                "original_air_date": None,
                "image_url": None,
                "is_new": 1,
                "category": "Sports",
            },
        ]
    )

    rule_id = "rule_cfb_ohio_state"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "series",
            "title": "College Football",
            "series_match_key": "college football",
            "channel_id": "5.1",
            "new_only": False,
            "title_match_mode": "exact",
            "keyword_query": "Ohio State",
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    assert scheduled[0]["synopsis"] == "Ohio State at Michigan."


def test_expand_rules_keyword_rule_matches_episode_title_subtitle(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "5.1", "KTLA", True)
    now = time.time()

    # Episode title (XMLTV <sub-title>) has the keyword, while synopsis does not
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "College Football",
                "episode_title": "Ohio State vs Oregon",
                "season_number": None,
                "episode_number": None,
                "synopsis": "Big Ten matchup.",
                "start_ts": now + 1000,
                "end_ts": now + 5000,
                "original_air_date": None,
                "image_url": None,
                "is_new": 1,
                "category": "Sports",
            },
            {
                "channel_id": channel_id,
                "source_provider": "xmltv",
                "external_program_id": None,
                "title": "College Football",
                "episode_title": "Penn State vs Wisconsin",
                "season_number": None,
                "episode_number": None,
                "synopsis": "Big Ten matchup.",
                "start_ts": now + 10000,
                "end_ts": now + 14000,
                "original_air_date": None,
                "image_url": None,
                "is_new": 1,
                "category": "Sports",
            },
        ]
    )

    rule_id = "rule_cfb_subtitle_ohio"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "series",
            "title": "College Football",
            "series_match_key": "college football",
            "channel_id": "5.1",
            "new_only": False,
            "title_match_mode": "exact",
            "keyword_query": "Ohio State",
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    assert scheduled[0]["episode_title"] == "Ohio State vs Oregon"


def test_expand_rules_hdhomerun_series_id_with_keyword_filter(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "7.1", "KABC", True)
    now = time.time()

    # Two airings under the same SeriesID, only one matching the keyword filter
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "SH00012345",
                "title": "College Football",
                "episode_title": "Ohio State at Penn State",
                "season_number": None,
                "episode_number": None,
                "synopsis": "Live football.",
                "start_ts": now + 1000,
                "end_ts": now + 5000,
                "original_air_date": "2026-09-01",
                "image_url": None,
                "is_new": 1,
                "category": "Sports, Football",
            },
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "SH00012345",
                "title": "College Football",
                "episode_title": "Michigan at Iowa",
                "season_number": None,
                "episode_number": None,
                "synopsis": "Live football.",
                "start_ts": now + 10000,
                "end_ts": now + 14000,
                "original_air_date": "2026-09-01",
                "image_url": None,
                "is_new": 1,
                "category": "Sports, Football",
            },
        ]
    )

    rule_id = "rule_hdhr_series_keyword"
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "series",
            "title": "College Football",
            "series_match_key": "SH00012345",
            "channel_id": "7.1",
            "new_only": False,
            "keyword_query": "Ohio State",
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    assert scheduled[0]["episode_title"] == "Ohio State at Penn State"


def _make_single_rule(rule_id: str, target_ts: float, **overrides) -> dict:
    rule = {
        "id": rule_id,
        "provider": "builtin",
        "type": "single",
        "title": "Movie Night",
        "series_match_key": str(int(target_ts)),
        "channel_id": "7.1",
    }
    rule.update(overrides)
    db.create_recording_rule(rule)
    return rule


def test_cleanup_deletes_single_rule_once_its_recording_is_done(tmp_db):
    now = time.time()
    rule = _make_single_rule("rule_single_done", now - 7200)
    db.upsert_scheduled_recording(
        {
            "id": "sched_1",
            "rule_id": rule["id"],
            "channel_id": "ch1",
            "title": "Movie Night",
            "start_ts": now - 7200,
            "end_ts": now - 3600,
            "status": "completed",
        }
    )

    deleted = cleanup_expired_single_rules([rule], db.list_scheduled_recordings(), now)

    assert deleted == {rule["id"]}
    assert db.get_recording_rule(rule["id"]) is None


def test_cleanup_keeps_single_rule_with_pending_scheduled_recording(tmp_db):
    now = time.time()
    rule = _make_single_rule("rule_single_pending", now + 3600)
    db.upsert_scheduled_recording(
        {
            "id": "sched_2",
            "rule_id": rule["id"],
            "channel_id": "ch1",
            "title": "Movie Night",
            "start_ts": now + 3600,
            "end_ts": now + 7200,
            "status": "scheduled",
        }
    )

    deleted = cleanup_expired_single_rules([rule], db.list_scheduled_recordings(), now)

    assert deleted == set()
    assert db.get_recording_rule(rule["id"]) is not None


def test_cleanup_leaves_series_rules_alone(tmp_db):
    now = time.time()
    rule = {
        "id": "rule_series",
        "provider": "builtin",
        "type": "series",
        "title": "Nightly News",
        "series_match_key": "nightly news",
        "channel_id": "4.1",
    }
    db.create_recording_rule(rule)
    db.upsert_scheduled_recording(
        {
            "id": "sched_3",
            "rule_id": rule["id"],
            "channel_id": "ch1",
            "title": "Nightly News",
            "start_ts": now - 7200,
            "end_ts": now - 3600,
            "status": "completed",
        }
    )

    deleted = cleanup_expired_single_rules([rule], db.list_scheduled_recordings(), now)

    assert deleted == set()
    assert db.get_recording_rule(rule["id"]) is not None


def test_cleanup_deletes_single_rule_never_scheduled_after_grace_period(tmp_db):
    now = time.time()
    rule = _make_single_rule(
        "rule_single_never_scheduled", now - _SINGLE_RULE_FALLBACK_GRACE_SECONDS - 1
    )

    deleted = cleanup_expired_single_rules([rule], [], now)

    assert deleted == {rule["id"]}
    assert db.get_recording_rule(rule["id"]) is None


def test_cleanup_keeps_single_rule_never_scheduled_within_grace_period(tmp_db):
    now = time.time()
    rule = _make_single_rule("rule_single_recent", now - 60)

    deleted = cleanup_expired_single_rules([rule], [], now)

    assert deleted == set()
    assert db.get_recording_rule(rule["id"]) is not None


def test_expand_rules_sync_cleans_up_expired_single_rule(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "4.1", "WNBC", True)
    now = time.time()

    rule = _make_single_rule("rule_single_stale", now - 7200)
    db.upsert_scheduled_recording(
        {
            "id": "sched_stale",
            "rule_id": rule["id"],
            "channel_id": channel_id,
            "title": "Movie Night",
            "start_ts": now - 7200,
            "end_ts": now - 3600,
            "status": "completed",
        }
    )

    expand_rules_sync()

    assert db.get_recording_rule(rule["id"]) is None


def test_expand_rules_series_new_only_skips_reruns(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "4.1", "WNBC", True)
    now = time.time()

    # Two airings of the same show: one new, one rerun
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP100",
                "title": "The Late Show",
                "episode_title": "Guest A",
                "season_number": 10,
                "episode_number": 1,
                "start_ts": now + 1000,
                "end_ts": now + 2000,
                "is_new": 1,
            },
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP101",
                "title": "The Late Show",
                "episode_title": "Guest B (Rerun)",
                "season_number": 9,
                "episode_number": 50,
                "start_ts": now + 3000,
                "end_ts": now + 4000,
                "is_new": 0,
            },
        ]
    )

    db.create_recording_rule(
        {
            "id": "rule_late_show_new_only",
            "provider": "builtin",
            "type": "series",
            "title": "The Late Show",
            "channel_id": "4.1",
            "new_only": True,
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 1
    assert scheduled[0]["episode_title"] == "Guest A"


def test_expand_rules_series_not_new_only_records_reruns(tmp_db):
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, "4.1", "WNBC", True)
    now = time.time()

    # Two airings of the same show: one new, one rerun
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP200",
                "title": "Scrubs",
                "episode_title": "My First Day",
                "season_number": 1,
                "episode_number": 1,
                "start_ts": now + 1000,
                "end_ts": now + 2000,
                "is_new": 0,
            },
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP201",
                "title": "Scrubs",
                "episode_title": "My Mentor",
                "season_number": 1,
                "episode_number": 2,
                "start_ts": now + 3000,
                "end_ts": now + 4000,
                "is_new": 0,
            },
        ]
    )

    db.create_recording_rule(
        {
            "id": "rule_scrubs_all",
            "provider": "builtin",
            "type": "series",
            "title": "Scrubs",
            "channel_id": "4.1",
            "new_only": False,
        }
    )

    scheduled = expand_rules_sync()
    assert len(scheduled) == 2
    assert {s["episode_title"] for s in scheduled} == {"My First Day", "My Mentor"}



def _series_airing(channel_id: str, start_ts: float, **overrides) -> dict:
    return {
        "channel_id": channel_id,
        "source_provider": "xmltv",
        "external_program_id": None,
        "title": "Nightly Show",
        "episode_title": "Episode A",
        "season_number": 1,
        "episode_number": 1,
        "synopsis": None,
        "start_ts": start_ts,
        "end_ts": start_ts + 3600,
        "original_air_date": None,
        "image_url": None,
        "is_new": 1,
        "category": "Series",
        **overrides,
    }


def _nightly_rule(rule_id: str = "rule_nightly", **overrides) -> None:
    db.create_recording_rule(
        {
            "id": rule_id,
            "provider": "builtin",
            "type": "series",
            "title": "Nightly Show",
            "series_match_key": None,
            "channel_id": "7.1",
            **overrides,
        }
    )


@pytest.fixture
def cancelled_airing(tmp_db):
    """A series rule whose one upcoming airing was cancelled."""
    db.upsert_channel("ch7", "7.1", "KABC", True)
    start = time.time() + 7200
    db.upsert_guide_programs([_series_airing("ch7", start)])
    _nightly_rule()
    [row] = expand_rules_sync()
    cancel_airing(row["id"])
    return row


def _by_status(status: str) -> list[dict]:
    return db.list_scheduled_recordings(status)


def test_a_cancelled_airing_is_not_scheduled_again(cancelled_airing):
    assert expand_rules_sync() == []
    assert [s["id"] for s in _by_status("cancelled")] == [cancelled_airing["id"]]
    assert _by_status("scheduled") == []


def test_another_rule_does_not_schedule_a_cancelled_airing(cancelled_airing):
    _nightly_rule("rule_other", channel_id=None)
    assert expand_rules_sync() == []


def test_a_later_airing_of_a_cancelled_episode_still_records(cancelled_airing):
    repeat = cancelled_airing["program_start_ts"] + 86400
    db.upsert_guide_programs([_series_airing("ch7", repeat)])
    assert [s["program_start_ts"] for s in expand_rules_sync()] == [repeat]


def test_a_different_show_in_a_cancelled_slot_still_records(cancelled_airing):
    _nightly_rule("rule_other", title="Special Report")
    db.upsert_guide_programs(
        [_series_airing("ch7", cancelled_airing["program_start_ts"] + 60, title="Special Report")]
    )
    assert "Special Report" in [s["title"] for s in expand_rules_sync()]


def test_recording_just_a_cancelled_airing_overrides_the_cancellation(cancelled_airing):
    start = cancelled_airing["program_start_ts"]
    _nightly_rule("rule_single", type="single", series_match_key=str(int(start)))
    assert [s["rule_id"] for s in expand_rules_sync()] == ["rule_single"]
    with pytest.raises(ConflictError):
        restore_airing(cancelled_airing["id"])


def test_editing_a_rule_keeps_its_cancelled_airings(cancelled_airing):
    update_rule("rule_nightly", end_padding_seconds=600)
    assert expand_rules_sync() == []
    assert _by_status("cancelled") != []


def test_removing_a_rule_forgets_its_cancelled_airings(cancelled_airing):
    remove_rule("rule_nightly")
    assert db.list_scheduled_recordings() == []


def test_restoring_an_airing_replaces_the_repeat_scheduled_instead(cancelled_airing):
    repeat = cancelled_airing["program_start_ts"] + 86400
    db.upsert_guide_programs([_series_airing("ch7", repeat)])
    expand_rules_sync()
    restore_airing(cancelled_airing["id"])
    assert [s["id"] for s in _by_status("scheduled")] == [cancelled_airing["id"]]


def test_cancelling_the_airing_of_a_single_rule_removes_the_rule(tmp_db):
    db.upsert_channel("ch7", "7.1", "KABC", True)
    start = time.time() + 7200
    db.upsert_guide_programs([_series_airing("ch7", start)])
    _nightly_rule(type="single", series_match_key=str(int(start)))
    [row] = expand_rules_sync()
    cancel_airing(row["id"])
    assert db.get_recording_rule("rule_nightly") is None
    assert db.list_scheduled_recordings() == []


@pytest.mark.parametrize("status", ["in_progress", "completed", "missed"])
def test_only_a_pending_airing_can_be_cancelled(cancelled_airing, status):
    db.update_scheduled_recording_status(cancelled_airing["id"], status)
    with pytest.raises(ConflictError):
        cancel_airing(cancelled_airing["id"])
    with pytest.raises(ConflictError):
        restore_airing(cancelled_airing["id"])


def test_an_airing_that_has_ended_cannot_be_restored(cancelled_airing):
    with db.connection._connect() as conn:
        conn.execute("UPDATE scheduled_recordings SET end_ts = ?", (time.time() - 1,))
    with pytest.raises(ConflictError):
        restore_airing(cancelled_airing["id"])


def test_cancelling_an_unknown_airing_is_not_found(tmp_db):
    with pytest.raises(NotFoundError):
        cancel_airing("nope")


def _seed_games(days_and_channels, *, original_air_dates=None):
    base = time.time() + 86400
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "C_HOCKEY",
                "title": "College Hockey",
                "episode_title": "Colorado College at Arizona State",
                "season_number": None,
                "episode_number": None,
                "synopsis": "",
                "start_ts": base + offset,
                "end_ts": base + offset + 9000,
                "original_air_date": original_air_dates[i] if original_air_dates else None,
                "image_url": None,
                "is_new": 1,
                "category": "Sports",
            }
            for i, (offset, channel_id) in enumerate(days_and_channels)
        ]
    )


def _hockey_rule():
    db.create_recording_rule(
        {
            "id": "rule_hockey",
            "provider": "builtin",
            "type": "series",
            "series_match_key": "C_HOCKEY",
            "title": "College Hockey",
        }
    )


def test_series_rule_records_both_games_of_a_rematch(tmp_db):
    db.upsert_channel("ch1", "4.1", "ONE", True)
    _seed_games([(0, "ch1"), (86400, "ch1")])
    _hockey_rule()
    assert len(expand_rules_sync()) == 2


def test_series_rule_skips_a_games_repeat(tmp_db):
    db.upsert_channel("ch1", "4.1", "ONE", True)
    # Midnight UTC, the way the cloud guide dates a game.
    _seed_games([(0, "ch1"), (86400, "ch1")], original_air_dates=["1796342400", "1796342400"])
    _hockey_rule()
    assert len(expand_rules_sync()) == 1


def test_series_rule_tells_games_apart_by_their_original_air_date(tmp_db):
    db.upsert_channel("ch1", "4.1", "ONE", True)
    _seed_games([(0, "ch1"), (10000, "ch1")], original_air_dates=["2026-12-04", "2026-12-05"])
    _hockey_rule()
    assert len(expand_rules_sync()) == 2


def test_series_rule_records_a_simulcast_once(tmp_db):
    db.upsert_channel("ch1", "4.1", "ONE", True)
    db.upsert_channel("ch2", "5.1", "TWO", True)
    _seed_games([(0, "ch1"), (0, "ch2")])
    _hockey_rule()
    assert len(expand_rules_sync()) == 1
