"""Testing the outside services from settings, and reporting failing ones."""

from __future__ import annotations

import asyncio

import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ConnectError, ConnectTimeout, Response

from app.api import network_settings as network_settings_api
from app.auth import get_current_user
from app.integrations import espn, health, thesportsdb, thesportsdb_limits, tmdb
from app.storage import db

TMDB_URL = "https://api.themoviedb.org/3/configuration"
SPORTSDB_URL = "https://www.thesportsdb.com/api/v1/json/{key}/searchteams.php"
SPORTSDB_OK = {"teams": [{"strTeam": "Arsenal"}]}
ESPN_URL = f"{espn.API_BASE_URL}/football/nfl/scoreboard"
FEED = '<tv><channel id="a"/><channel id="b"/></tv>'
FEED_URL = "http://feed.example/guide.xml"


@pytest.fixture(autouse=True)
def _reset():
    health.reset()
    thesportsdb_limits.reset()
    espn._scoreboard_cache.clear()
    yield
    health.reset()
    thesportsdb_limits.reset()


def _client(role: str) -> TestClient:
    app = FastAPI()
    app.include_router(network_settings_api.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": role, "role": role}
    return TestClient(app)


@pytest.fixture
def client(tmp_db):
    return _client("admin")


def _test(client, service, **body):
    response = client.post(f"/api/network-settings/{service}/test-connection", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _health(client, service):
    return client.get("/api/network-settings/health").json().get(service)


@pytest.mark.parametrize("service", ["tmdb", "thesportsdb", "espn", "xmltv"])
def test_members_can_not_test_connections(tmp_db, service):
    assert _client("member").post(f"/api/network-settings/{service}/test-connection", json={}).status_code == 403


def test_members_can_not_read_the_health_of_services(tmp_db):
    assert _client("member").get("/api/network-settings/health").status_code == 403


@respx.mock
def test_tmdb_tests_the_key_in_the_form_over_the_saved_one(client):
    db.save_network_integration("tmdb", "tmdb", "TMDB", {"api_key": "saved"})
    respx.get(TMDB_URL, params={"api_key": "typed"}).respond(json={"images": {}})
    respx.get(TMDB_URL, params={"api_key": "saved"}).respond(401)

    assert _test(client, "tmdb", api_key="typed")["ok"] is True
    assert _health(client, "tmdb") is None

    result = _test(client, "tmdb")
    assert result["ok"] is False
    assert "401" in result["error"]
    assert "saved" not in result["error"]
    assert _health(client, "tmdb")["failing"] is True


def test_tmdb_without_a_key_says_so(client):
    result = _test(client, "tmdb")
    assert result == {"ok": False, "detail": None, "error": "Enter an API key first"}


@respx.mock
def test_thesportsdb_without_a_key_tests_the_free_one(client):
    respx.get(SPORTSDB_URL.format(key=thesportsdb.DEFAULT_API_KEY)).respond(json=SPORTSDB_OK)
    assert _test(client, "thesportsdb")["ok"] is True
    assert _health(client, "thesportsdb")["failing"] is False


@respx.mock
def test_thesportsdb_shows_a_saved_key_that_stopped_working(client):
    db.save_network_integration("thesportsdb", "thesportsdb", "TheSportsDB", {"api_key": "3"})
    respx.get(SPORTSDB_URL.format(key="3")).respond(403)

    result = _test(client, "thesportsdb")

    assert result["ok"] is False
    assert "403" in result["error"]
    assert _health(client, "thesportsdb")["failing"] is True


@respx.mock
def test_thesportsdb_test_sends_a_request_after_the_key_was_rejected(client):
    route = respx.get(SPORTSDB_URL.format(key=thesportsdb.DEFAULT_API_KEY))
    route.side_effect = [Response(403), Response(200, json=SPORTSDB_OK)]

    assert _test(client, "thesportsdb")["ok"] is False
    assert _test(client, "thesportsdb")["ok"] is True
    assert asyncio.run(thesportsdb_limits.current_pause(thesportsdb.DEFAULT_API_KEY)) is None


@respx.mock
def test_thesportsdb_test_does_not_add_to_too_many_requests(client):
    route = respx.get(SPORTSDB_URL.format(key=thesportsdb.DEFAULT_API_KEY)).respond(429)

    assert _test(client, "thesportsdb")["ok"] is False
    result = _test(client, "thesportsdb")
    assert result["ok"] is False
    assert "Paused for 5 more min" in result["error"]
    assert route.call_count == 1


@respx.mock
def test_a_rejected_unsaved_key_does_not_mark_the_service_as_failing(client):
    respx.get(SPORTSDB_URL.format(key="bad")).respond(403)
    assert _test(client, "thesportsdb", api_key="bad")["ok"] is False
    assert _health(client, "thesportsdb") is None


def test_a_key_that_would_change_the_request_is_refused(client):
    assert _test(client, "thesportsdb", api_key="../x")["ok"] is False


@respx.mock
def test_saving_a_new_key_forgets_the_old_ones_failure(client):
    health.record_failure("thesportsdb", "rejected")
    client.patch("/api/network-settings/thesportsdb", json={"api_key": "new"})
    assert _health(client, "thesportsdb") is None


def test_the_thesportsdb_key_is_never_returned(client):
    client.patch("/api/network-settings/thesportsdb", json={"api_key": "secret-key"})
    response = client.get("/api/network-settings/thesportsdb")
    assert "secret-key" not in response.text
    assert response.json()["settings"]["has_api_key"] is True


@respx.mock
def test_espn(client):
    route = respx.get(ESPN_URL)
    route.respond(json={"events": []})
    assert _test(client, "espn")["ok"] is True
    assert _health(client, "espn")["failing"] is False

    route.side_effect = ConnectTimeout("no")
    result = _test(client, "espn")
    assert result["ok"] is False
    assert "time" in result["error"]
    assert _health(client, "espn")["failing"] is True


@respx.mock
def test_xmltv(client):
    respx.get(FEED_URL).respond(text=FEED)
    assert _test(client, "xmltv", url=FEED_URL) == {"ok": True, "detail": "2 channels", "error": None}

    db.save_network_integration("xmltv", "xmltv", "XMLTV", {"url": FEED_URL})
    respx.get(FEED_URL).mock(side_effect=ConnectError("no"))
    result = _test(client, "xmltv")
    assert result["ok"] is False
    assert FEED_URL not in result["error"]
    assert _health(client, "xmltv")["failing"] is True


@respx.mock
def test_xmltv_that_is_not_a_guide(client):
    respx.get(FEED_URL).respond(text="<html>Sign in")
    assert _test(client, "xmltv", url=FEED_URL)["ok"] is False
    respx.get(FEED_URL).respond(text="<html></html>")
    assert _test(client, "xmltv", url=FEED_URL)["ok"] is False


def test_xmltv_without_a_url_says_so(client):
    assert _test(client, "xmltv")["error"] == "Enter a URL first"


@respx.mock
async def test_a_real_tmdb_lookup_records_a_rejected_key(tmp_db):
    db.save_network_integration("tmdb", "tmdb", "TMDB", {"api_key": "old"})
    respx.get(url__startswith=tmdb.API_BASE_URL).respond(401)
    await tmdb.search_poster("Cheers")
    assert health.snapshot()["tmdb"]["failing"] is True
