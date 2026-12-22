from __future__ import annotations

import time
import uuid

import pytest

from app.ai.tools import guide as ai_guide
from app.ai.tools import registry
from app.storage import db

pytestmark = pytest.mark.usefixtures("no_poster_search")

ENABLED = {"enable_recording_tools": True}
DISABLED = {"enable_recording_tools": False}


def _seed_channel(number: str = "5.1", name: str = "WABC") -> str:
    channel_id = uuid.uuid4().hex
    db.upsert_channel(channel_id, number, name, True)
    return channel_id


def _seed_program(
    channel_id: str,
    *,
    title: str,
    start_ts: float,
    end_ts: float,
    synopsis: str | None = None,
    category: str | None = None,
    episode_title: str | None = None,
    provider: str = "xmltv",
    series_id: str | None = None,
) -> None:
    db.upsert_guide_programs(
        [
            {
                "channel_id": channel_id,
                "source_provider": provider,
                "external_program_id": series_id,
                "title": title,
                "episode_title": episode_title,
                "season_number": None,
                "episode_number": None,
                "synopsis": synopsis,
                "start_ts": start_ts,
                "end_ts": end_ts,
                "original_air_date": None,
                "image_url": None,
                "is_new": 0,
                "category": category,
                "audio": None,
                "has_subtitles": 1,
            }
        ]
    )


# --- guide tools ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_guide_matches_title_case_insensitively(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="The Office", start_ts=now + 3600, end_ts=now + 5400)
    _seed_program(channel_id, title="Unrelated Show", start_ts=now + 5400, end_ts=now + 7200)

    result = await ai_guide.search_guide(query="office")

    assert result["total_matches"] == 1
    assert result["results"][0]["title"] == "The Office"


@pytest.mark.asyncio
async def test_search_guide_matches_synopsis(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(
        channel_id, title="Some Show", start_ts=now + 3600, end_ts=now + 5400, synopsis="A documentary about sharks"
    )

    result = await ai_guide.search_guide(query="sharks")

    assert result["total_matches"] == 1


@pytest.mark.asyncio
async def test_search_guide_matches_compound_query_via_token_fallback(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="Alabama at Georgia", start_ts=now + 3600, end_ts=now + 7200)
    _seed_program(channel_id, title="Ohio State at Michigan", start_ts=now + 7200, end_ts=now + 10800)
    _seed_program(channel_id, title="Unrelated Show", start_ts=now + 10800, end_ts=now + 14400)

    # A plausible re-derived compound query combining both matchups — never a
    # substring of either title, so this only matches via the token fallback.
    result = await ai_guide.search_guide(query="Alabama vs Georgia and Ohio State vs Michigan")

    titles = {r["title"] for r in result["results"]}
    assert titles == {"Alabama at Georgia", "Ohio State at Michigan"}


@pytest.mark.asyncio
async def test_search_guide_short_token_does_not_cause_false_positive_match(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="Cat Show", start_ts=now + 3600, end_ts=now + 7200)

    # Splits into short 1-char tokens ("a", "b") that must not spuriously
    # match "Cat Show" (which contains "a").
    result = await ai_guide.search_guide(query="a and b")

    assert result["total_matches"] == 0


@pytest.mark.asyncio
async def test_search_guide_single_word_query_unaffected_by_fallback(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="The Office", start_ts=now + 3600, end_ts=now + 5400)
    _seed_program(channel_id, title="Unrelated Show", start_ts=now + 5400, end_ts=now + 7200)

    result = await ai_guide.search_guide(query="office")

    assert result["total_matches"] == 1
    assert result["results"][0]["title"] == "The Office"


@pytest.mark.asyncio
async def test_search_guide_requires_query_or_category_type(tmp_db):
    _seed_channel()
    result = await ai_guide.search_guide()
    assert "error" in result


@pytest.mark.asyncio
async def test_search_guide_rejects_invalid_category_type(tmp_db):
    _seed_channel()
    result = await ai_guide.search_guide(category_type="news")
    assert "error" in result


@pytest.mark.asyncio
async def test_search_guide_filters_by_category_type_without_query(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="The Matrix", category="Movie", start_ts=now + 3600, end_ts=now + 7200)
    _seed_program(channel_id, title="The Office", start_ts=now + 7200, end_ts=now + 9000)

    result = await ai_guide.search_guide(category_type="movies")

    assert result["total_matches"] == 1
    assert result["results"][0]["title"] == "The Matrix"


@pytest.mark.asyncio
async def test_search_guide_filters_by_category_type_sports(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="Sunday Night Football", start_ts=now + 3600, end_ts=now + 7200)
    _seed_program(channel_id, title="The Office", start_ts=now + 7200, end_ts=now + 9000)

    result = await ai_guide.search_guide(category_type="sports")

    assert result["total_matches"] == 1
    assert result["results"][0]["title"] == "Sunday Night Football"


@pytest.mark.asyncio
async def test_search_guide_combines_query_and_category_type(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="Sunday Night Football", start_ts=now + 3600, end_ts=now + 7200)
    _seed_program(channel_id, title="Monday Night Baseball", start_ts=now + 7200, end_ts=now + 9000)
    _seed_program(channel_id, title="Sunday Brunch Show", start_ts=now + 9000, end_ts=now + 10800)

    result = await ai_guide.search_guide(query="sunday", category_type="sports")

    assert result["total_matches"] == 1
    assert result["results"][0]["title"] == "Sunday Night Football"


@pytest.mark.asyncio
async def test_search_guide_paginates_with_offset_and_has_more(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    for i in range(5):
        _seed_program(
            channel_id,
            title=f"Game {i}",
            category="Sports",
            start_ts=now + i * 3600,
            end_ts=now + (i + 1) * 3600,
        )

    first = await ai_guide.search_guide(category_type="sports", limit=2, offset=0)
    assert len(first["results"]) == 2
    assert first["has_more"] is True
    assert first["offset"] == 0
    assert first["limit"] == 2

    second = await ai_guide.search_guide(category_type="sports", limit=2, offset=2)
    assert len(second["results"]) == 2
    assert second["has_more"] is True

    third = await ai_guide.search_guide(category_type="sports", limit=2, offset=4)
    assert len(third["results"]) == 1
    assert third["has_more"] is False


@pytest.mark.asyncio
async def test_search_guide_limit_is_capped_at_schema_maximum(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    for i in range(60):
        _seed_program(channel_id, title=f"Show {i}", start_ts=now + i * 60, end_ts=now + (i + 1) * 60)

    result = await ai_guide.search_guide(query="show", limit=500)

    assert len(result["results"]) == 50


@pytest.mark.asyncio
async def test_get_now_playing_returns_current_and_next(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_program(channel_id, title="Now Airing", start_ts=now - 300, end_ts=now + 300)
    _seed_program(channel_id, title="Up Next", start_ts=now + 300, end_ts=now + 1800)

    result = await ai_guide.get_now_playing()

    assert len(result["channels"]) == 1
    channel_result = result["channels"][0]
    assert channel_result["now"]["title"] == "Now Airing"
    assert channel_result["next"]["title"] == "Up Next"


@pytest.mark.asyncio
async def test_get_now_playing_unknown_channel_returns_error(tmp_db):
    result = await ai_guide.get_now_playing(channel_number="99.9")
    assert "error" in result


@pytest.mark.asyncio
async def test_get_program_details_finds_matching_airing(tmp_db):
    channel_id = _seed_channel(number="7.1")
    now = time.time()
    _seed_program(channel_id, title="Detailed Show", start_ts=now + 1000, end_ts=now + 2000)

    result = await ai_guide.get_program_details(channel_number="7.1", start=now + 1000)

    assert result["title"] == "Detailed Show"


@pytest.mark.asyncio
async def test_get_program_details_no_match_returns_error(tmp_db):
    _seed_channel(number="7.1")
    result = await ai_guide.get_program_details(channel_number="7.1", start=time.time() + 999999)
    assert "error" in result


@pytest.mark.asyncio
async def test_get_channel_lineup_never_raises_when_tuner_unconfigured(tmp_db):
    _seed_channel(number="2.1", name="Two")

    result = await ai_guide.get_channel_lineup()

    assert result["tuner_count"] == 0
    assert result["tuners_available"] == 0
    assert any(c["channel_number"] == "2.1" for c in result["channels"])


# --- recording tools: registry gating -------------------------------------------


def test_list_tool_specs_excludes_recording_tools_when_disabled(tmp_db):
    specs = registry.list_tool_specs(ai_settings=DISABLED)
    names = {s.name for s in specs}
    assert "search_guide" in names
    assert "schedule_recording" not in names
    assert "list_recordings" not in names


def test_list_tool_specs_includes_recording_tools_when_enabled(tmp_db):
    specs = registry.list_tool_specs(ai_settings=ENABLED)
    names = {s.name for s in specs}
    assert "schedule_recording" in names
    assert "cancel_recording_rule" in names


@pytest.mark.asyncio
async def test_dispatch_blocks_disabled_recording_tool(tmp_db):
    result = await registry.dispatch("schedule_recording", {"channel": "5.1"}, ai_settings=DISABLED)

    assert result.kind == "error"
    assert db.list_recording_rules("builtin") == []


# --- recording tools: list/search --------------------------------------------


def _seed_recording(
    title: str,
    *,
    start_ts: float,
    synopsis: str | None = None,
    category: str | None = None,
    episode_title: str | None = None,
    channel_id: str,
) -> str:
    recording_id = uuid.uuid4().hex
    db.create_recording(
        {
            "id": recording_id,
            "title": title,
            "synopsis": synopsis,
            "category": category,
            "episode_title": episode_title,
            "channel_id": channel_id,
            "channel_name_snapshot": "WABC",
            "start_ts": start_ts,
            "end_ts": start_ts + 1800,
            "file_path": f"/tmp/{recording_id}.ts",
            "status": "completed",
        }
    )
    return recording_id


@pytest.mark.asyncio
async def test_list_recordings_tool_caps_results(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    for i in range(55):
        _seed_recording(f"Show {i}", start_ts=now - i * 60, channel_id=channel_id)

    result = await registry.dispatch("list_recordings", {}, ai_settings=ENABLED)

    assert result.kind == "result"
    assert len(result.result["recordings"]) == 50
    assert result.result["has_more"] is True


@pytest.mark.asyncio
async def test_search_recordings_tool_matches_title(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_recording("Jeopardy!", start_ts=now - 3600, channel_id=channel_id)
    _seed_recording("Wheel of Fortune", start_ts=now - 7200, channel_id=channel_id)

    result = await registry.dispatch("search_recordings", {"query": "jeopardy"}, ai_settings=ENABLED)

    assert result.kind == "result"
    assert [r["title"] for r in result.result["results"]] == ["Jeopardy!"]


@pytest.mark.asyncio
async def test_search_recordings_tool_caps_limit_argument(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    for i in range(10):
        _seed_recording(f"Show {i}", start_ts=now - i * 60, channel_id=channel_id)

    result = await registry.dispatch("search_recordings", {"query": "Show", "limit": 500}, ai_settings=ENABLED)

    assert result.kind == "result"
    assert len(result.result["results"]) == 10


@pytest.mark.asyncio
async def test_search_recordings_tool_blocked_when_disabled(tmp_db):
    result = await registry.dispatch("search_recordings", {"query": "jeopardy"}, ai_settings=DISABLED)

    assert result.kind == "error"


@pytest.mark.asyncio
async def test_search_recordings_requires_query_or_category_type(tmp_db):
    result = await registry.dispatch("search_recordings", {}, ai_settings=ENABLED)

    assert result.kind == "result"
    assert "error" in result.result


@pytest.mark.asyncio
async def test_search_recordings_rejects_invalid_category_type(tmp_db):
    result = await registry.dispatch("search_recordings", {"category_type": "news"}, ai_settings=ENABLED)

    assert result.kind == "result"
    assert "error" in result.result


@pytest.mark.asyncio
async def test_list_recordings_filters_by_category_type(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_recording("Sunday Night Football", start_ts=now - 3600, channel_id=channel_id)
    _seed_recording("Jeopardy!", start_ts=now - 7200, channel_id=channel_id)

    result = await registry.dispatch("list_recordings", {"category_type": "sports"}, ai_settings=ENABLED)

    assert result.kind == "result"
    assert [r["title"] for r in result.result["recordings"]] == ["Sunday Night Football"]
    assert result.result["total_matches"] == 1
    assert result.result["has_more"] is False


@pytest.mark.asyncio
async def test_search_recordings_filters_by_category_type(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    _seed_recording("Sunday Night Football", start_ts=now - 3600, channel_id=channel_id)
    _seed_recording("Sunday Brunch Show", start_ts=now - 7200, channel_id=channel_id)

    result = await registry.dispatch(
        "search_recordings", {"query": "sunday", "category_type": "sports"}, ai_settings=ENABLED
    )

    assert result.kind == "result"
    assert [r["title"] for r in result.result["results"]] == ["Sunday Night Football"]


@pytest.mark.asyncio
async def test_list_recordings_paginates_with_offset_and_has_more(tmp_db):
    channel_id = _seed_channel()
    now = time.time()
    for i in range(5):
        _seed_recording(f"Show {i}", start_ts=now - i * 60, channel_id=channel_id)

    first = await registry.dispatch("list_recordings", {"limit": 2, "offset": 0}, ai_settings=ENABLED)
    assert len(first.result["recordings"]) == 2
    assert first.result["has_more"] is True

    second = await registry.dispatch("list_recordings", {"limit": 2, "offset": 2}, ai_settings=ENABLED)
    assert len(second.result["recordings"]) == 2
    assert second.result["has_more"] is True

    third = await registry.dispatch("list_recordings", {"limit": 2, "offset": 4}, ai_settings=ENABLED)
    assert len(third.result["recordings"]) == 1
    assert third.result["has_more"] is False


# --- recording tools: preview never mutates -------------------------------------


@pytest.mark.asyncio
async def test_schedule_recording_dispatch_only_calls_preview(tmp_db, monkeypatch):
    called = {"execute": False}

    async def spy_execute(**kwargs):
        called["execute"] = True
        return {}

    monkeypatch.setattr(registry.TOOL_REGISTRY["schedule_recording"], "execute", spy_execute)

    result = await registry.dispatch("schedule_recording", {"channel": "5.1", "series_id": "auto"}, ai_settings=ENABLED)

    assert result.kind == "action_preview"
    assert result.action_id is not None
    assert called["execute"] is False
    assert db.list_recording_rules("builtin") == []


@pytest.mark.asyncio
async def test_cancel_recording_rule_preview_does_not_delete(tmp_db):
    rule_id = f"rule_{uuid.uuid4().hex[:8]}"
    db.create_recording_rule(
        {"id": rule_id, "provider": "builtin", "type": "series", "title": "Some Show", "series_match_key": "Some Show"}
    )

    result = await registry.dispatch("cancel_recording_rule", {"rule_id": rule_id}, ai_settings=ENABLED)

    assert result.kind == "action_preview"
    assert result.preview["title"] == "Some Show"
    assert db.get_recording_rule(rule_id) is not None


@pytest.mark.asyncio
async def test_delete_recording_preview_does_not_delete(tmp_db):
    channel_id = _seed_channel()
    recording_id = uuid.uuid4().hex
    db.create_recording(
        {
            "id": recording_id,
            "title": "Some Recording",
            "channel_id": channel_id,
            "channel_name_snapshot": "WABC",
            "start_ts": time.time() - 3600,
            "file_path": "/tmp/does-not-exist-hdhr-open-test.ts",
            "status": "completed",
        }
    )

    result = await registry.dispatch("delete_recording", {"recording_id": recording_id}, ai_settings=ENABLED)

    assert result.kind == "action_preview"
    assert db.get_recording(recording_id) is not None


# --- confirm/cancel execution: consume-once + re-checked permission ------------


@pytest.mark.asyncio
async def test_execute_pending_action_creates_rule_then_consumes_entry(tmp_db):
    dispatch_result = await registry.dispatch(
        "schedule_recording", {"channel": "5.1", "series_id": "auto", "title": "Explicit Title"}, ai_settings=ENABLED
    )
    action_id = dispatch_result.action_id

    first = await registry.execute_pending_action(action_id, ai_settings=ENABLED)
    assert first.kind == "result"
    assert db.list_recording_rules("builtin")[0]["title"] == "Explicit Title"

    second = await registry.execute_pending_action(action_id, ai_settings=ENABLED)
    assert second.kind == "error"
    assert len(db.list_recording_rules("builtin")) == 1


@pytest.mark.asyncio
async def test_execute_pending_action_rechecks_permission_at_confirm_time(tmp_db):
    dispatch_result = await registry.dispatch(
        "schedule_recording", {"channel": "5.1", "series_id": "auto"}, ai_settings=ENABLED
    )
    action_id = dispatch_result.action_id

    result = await registry.execute_pending_action(action_id, ai_settings=DISABLED)

    assert result.kind == "error"
    assert db.list_recording_rules("builtin") == []
    # the pending action was consumed even though it was rejected, so a
    # later re-enable can't replay it either
    replay = await registry.execute_pending_action(action_id, ai_settings=ENABLED)
    assert replay.kind == "error"


@pytest.mark.asyncio
async def test_cancel_pending_action_prevents_execution(tmp_db):
    dispatch_result = await registry.dispatch(
        "schedule_recording", {"channel": "5.1", "series_id": "auto"}, ai_settings=ENABLED
    )
    action_id = dispatch_result.action_id

    registry.clear_pending_action(action_id)

    result = await registry.execute_pending_action(action_id, ai_settings=ENABLED)
    assert result.kind == "error"
    assert db.list_recording_rules("builtin") == []


# --- long lists: grouped airings and refs -----------------------------------------


@pytest.mark.asyncio
async def test_search_guide_collapses_repeat_airings_into_one_program(tmp_db):
    ch5 = _seed_channel("5.1", "WABC")
    ch7 = _seed_channel("7.1", "WXYZ")
    now = time.time()
    _seed_program(ch5, title="Law Abiding Citizen", category="Movie", start_ts=now + 3600, end_ts=now + 9000)
    _seed_program(ch7, title="Law Abiding Citizen", category="Movie", start_ts=now + 86400, end_ts=now + 91800)
    _seed_program(ch5, title="Heat", category="Movie", start_ts=now + 7200, end_ts=now + 14400)

    result = await ai_guide.search_guide(category_type="movies")

    assert result["total_matches"] == 2
    first, second = result["results"]
    assert (first["title"], first["item"], first["airing_count"]) == ("Law Abiding Citizen", 1, 2)
    assert [a["ref"] for a in first["airings"]] == [f"5.1@{int(now + 3600)}", f"7.1@{int(now + 86400)}"]
    assert first["airings"][1]["channel_name"] == "WXYZ"
    assert (second["title"], second["item"]) == ("Heat", 2)
    assert "image_url" not in first


@pytest.mark.asyncio
async def test_search_guide_keeps_distinct_games_and_episodes_apart(tmp_db):
    ch = _seed_channel()
    now = time.time()
    _seed_program(ch, title="College Football", synopsis="Alabama at Georgia", start_ts=now + 60, end_ts=now + 7200)
    _seed_program(
        ch, title="College Football", synopsis="Ohio State at Michigan", start_ts=now + 7200, end_ts=now + 14400
    )
    _seed_program(ch, title="The Office", episode_title="Pilot", start_ts=now + 14400, end_ts=now + 16200)
    _seed_program(ch, title="The Office", episode_title="Diversity Day", start_ts=now + 16200, end_ts=now + 18000)

    result = await ai_guide.search_guide(query="o")

    assert result["total_matches"] == 4


@pytest.mark.asyncio
async def test_search_guide_item_numbers_continue_across_pages(tmp_db):
    ch = _seed_channel()
    now = time.time()
    for i in range(5):
        _seed_program(ch, title=f"Show {i}", start_ts=now + i * 3600, end_ts=now + (i + 1) * 3600)

    second_page = await ai_guide.search_guide(query="show", limit=2, offset=2)

    assert [r["item"] for r in second_page["results"]] == [3, 4]
    assert [r["title"] for r in second_page["results"]] == ["Show 2", "Show 3"]


@pytest.mark.asyncio
async def test_search_guide_trims_long_synopsis(tmp_db):
    ch = _seed_channel()
    now = time.time()
    _seed_program(ch, title="Wordy", synopsis="x" * 500, start_ts=now + 60, end_ts=now + 3600)

    result = await ai_guide.search_guide(query="wordy")

    assert len(result["results"][0]["synopsis"]) == 160


@pytest.mark.asyncio
async def test_get_program_details_accepts_ref(tmp_db):
    ch = _seed_channel(number="7.1")
    start = float(int(time.time()) + 1000)
    _seed_program(ch, title="Detailed Show", synopsis="y" * 500, start_ts=start, end_ts=start + 1000)

    result = await ai_guide.get_program_details(ref=f"7.1@{int(start)}")

    assert result["title"] == "Detailed Show"
    assert result["ref"] == f"7.1@{int(start)}"
    assert len(result["synopsis"]) == 500


@pytest.mark.asyncio
async def test_get_program_details_rejects_malformed_ref(tmp_db):
    result = await ai_guide.get_program_details(ref="not-a-ref")
    assert "error" in result


def test_parse_airing_ref_handles_dotted_channels():
    assert ai_guide.parse_airing_ref("5.1@1765000000") == ("5.1", 1765000000)
    assert ai_guide.parse_airing_ref("@123") is None
    assert ai_guide.parse_airing_ref("5.1@soon") is None


@pytest.mark.asyncio
async def test_schedule_recording_preview_resolves_ref_to_that_airing(tmp_db):
    _seed_channel("5.1", "WABC")
    ch7 = _seed_channel("7.1", "WXYZ")
    start = int(time.time()) + 86400
    _seed_program(ch7, title="Law Abiding Citizen", category="Movie", start_ts=start, end_ts=start + 5400)

    result = await registry.dispatch("schedule_recording", {"ref": f"7.1@{start}"}, ai_settings=ENABLED)

    assert result.kind == "action_preview"
    assert result.preview["title"] == "Law Abiding Citizen"
    assert result.preview["channel"] == "7.1"
    assert result.preview["date_time"] == start
    assert result.preview["kind"] == "single airing"


@pytest.mark.asyncio
async def test_schedule_recording_ref_with_whole_series_records_the_series(tmp_db):
    ch = _seed_channel("5.1")
    start = int(time.time()) + 3600
    _seed_program(ch, title="The Office", episode_title="Pilot", series_id="SH001", start_ts=start, end_ts=start + 1800)

    result = await registry.dispatch(
        "schedule_recording", {"ref": f"5.1@{start}", "whole_series": True}, ai_settings=ENABLED
    )

    assert result.kind == "action_preview"
    assert result.preview["date_time"] is None
    assert result.preview["kind"] == "series (all episodes)"
    assert result.preview["title"] == "The Office"


@pytest.mark.asyncio
async def test_schedule_recording_unknown_ref_is_an_error_not_a_proposal(tmp_db):
    _seed_channel("5.1")

    result = await registry.dispatch("schedule_recording", {"ref": "5.1@1"}, ai_settings=ENABLED)

    assert result.kind == "error"
    assert "5.1@1" in (result.error or "")
