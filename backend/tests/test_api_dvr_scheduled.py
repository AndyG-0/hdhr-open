from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import dvr as dvr_api
from app.api._errors import install_error_handlers
from app.auth import get_current_user
from app.storage import db

SCHEDULED = "/api/dvr/scheduled"


@pytest.fixture
def client(tmp_db):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(dvr_api.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "role": "member"}
    db.upsert_channel("ch7", "7.1", "KABC", True)
    db.create_recording_rule(
        {"id": "rule_1", "provider": "builtin", "type": "series", "title": "Nightly Show", "channel_id": "7.1"}
    )
    return TestClient(app)


def _airing(scheduled_id: str, offset: float = 7200, **overrides) -> None:
    start = time.time() + offset
    db.upsert_scheduled_recording(
        {
            "id": scheduled_id,
            "rule_id": "rule_1",
            "channel_id": "ch7",
            "title": "Nightly Show",
            "episode_title": "Episode A",
            "program_start_ts": start,
            "start_ts": start - 30,
            "end_ts": start + 3600,
            "status": "scheduled",
            **overrides,
        }
    )


def test_lists_what_is_still_to_come(client):
    _airing("upcoming")
    _airing("over", offset=-7200)
    _airing("done", status="completed")
    [airing] = client.get(SCHEDULED).json()
    assert airing["id"] == "upcoming"
    assert airing["channel_number"] == "7.1"
    assert airing["status"] == "scheduled"
    assert airing["start"] - airing["record_start"] == pytest.approx(30)


def test_skips_an_airing_and_brings_it_back(client):
    _airing("upcoming")
    [airing] = client.patch(f"{SCHEDULED}/upcoming", json={"cancelled": True}).json()
    assert airing["status"] == "cancelled"
    [airing] = client.patch(f"{SCHEDULED}/upcoming", json={"cancelled": False}).json()
    assert airing["status"] == "scheduled"


def test_an_airing_already_recording_cannot_be_skipped(client):
    _airing("now", offset=-60, status="in_progress")
    response = client.patch(f"{SCHEDULED}/now", json={"cancelled": True})
    assert response.status_code == 409


def test_unknown_airing_is_not_found(client):
    assert client.patch(f"{SCHEDULED}/nope", json={"cancelled": True}).status_code == 404


def test_an_airing_says_which_rule_scheduled_it(client):
    db.create_recording_rule({"id": "rule_game", "provider": "builtin", "type": "single", "title": "NFL Football"})
    db.create_sports_favorite({"id": "fav_1", "league": "nfl", "team_display_name": "Arizona Cardinals"})
    db.upsert_tracked_event(
        {
            "espn_event_id": "e1",
            "favorite_id": "fav_1",
            "recording_rule_id": "rule_game",
            "league": "nfl",
            "start_ts": 1,
        }
    )
    _airing("series")
    _airing("game", offset=9000, rule_id="rule_game", title="NFL Football")

    by_id = {a["id"]: a for a in client.get(SCHEDULED).json()}

    assert (by_id["series"]["rule_title"], by_id["series"]["rule_source"]) == ("Nightly Show", "series")
    assert (by_id["game"]["rule_title"], by_id["game"]["rule_source"]) == ("Arizona Cardinals", "sports_team")
