from __future__ import annotations

from urllib.parse import urlparse

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import auth
from app.integrations import league_logos, thesportsdb
from app.main import app
from app.storage import db

PNG = b"\x89PNG\r\n\x1a\n" + b"logo"


@pytest.fixture
def client(tmp_db):
    app.dependency_overrides[auth.get_current_user] = lambda: {"id": "u", "role": "member"}
    yield TestClient(app)
    app.dependency_overrides.clear()


def _save(key: str, content: bytes = PNG) -> None:
    league_logos.LOGO_DIR.mkdir(parents=True, exist_ok=True)
    (league_logos.LOGO_DIR / f"{key}.png").write_bytes(content)


def test_every_logo_comes_from_espn():
    for logo in league_logos.LOGOS.values():
        url = urlparse(logo.source_url)
        assert (url.scheme, url.hostname) == ("https", "a.espncdn.com")


@pytest.mark.parametrize(
    ("title", "key"),
    [
        ("NFL Football", "nfl"),
        ("Fútbol Americano NFL", "nfl"),
        ("College Football", "college-football"),
        ("NBA Basketball", "nba"),
        ("WNBA Basketball", "wnba"),
        ("NBA G League Basketball", "basketball"),
        ("College Basketball", "mens-college-basketball"),
        ("Women's College Basketball", "womens-college-basketball"),
        ("Women’s College Basketball", "womens-college-basketball"),
        ("Béisbol MLB", "mlb"),
        ("Béisbol", "baseball"),
        ("College Hockey", "hockey"),
        ("PWHL Hockey", "hockey"),
        ("NWSL Soccer", "nwsl"),
        ("Women's College Soccer", "soccer"),
        ("UEFA Women's Champions League", "soccer"),
        ("Fútbol UEFA Champions League", "champions-league"),
        ("Fútbol Premier League", "premier-league"),
        ("Indian Premier League Cricket", None),
        ("Fútbol Serie A", "serie-a"),
        ("Campeonato Brasileiro Serie A", None),
        ("Fútbol Mexicano Primera División", "liga-mx"),
        ("Fútbol estelar", "soccer"),
        ("PGA Tour Golf", "pga"),
        ("LPGA Tour Golf", "golf"),
        ("KPMG Women's PGA Championship", None),
        ("Formula 1 Racing", "f1"),
        ("WWE NXT", "wrestling"),
        ("College Softball", "softball"),
        ("Women's College Volleyball", None),
        ("Breaking Par", None),
    ],
)
def test_the_logo_of_a_sports_listing(title, key):
    assert league_logos.logo_key(title, None, "Sports") == key


def test_a_sport_is_only_told_for_sports_listings():
    assert league_logos.logo_key("Friday Night Football Moms", None, "Drama") is None
    assert league_logos.logo_key("The NFL Today", None, "series") == "nfl"


def test_college_football_does_not_stand_behind_the_nfls_badge():
    badge = thesportsdb.league_badge("College Football")
    assert badge is not None and badge != thesportsdb.league_badge("NFL Football")


def test_badges_the_app_used_before_are_still_known_as_badges():
    old = "https://r2.thesportsdb.com/images/media/league/badge/71542f1784717145.png"
    assert thesportsdb.is_league_badge(old)
    assert thesportsdb.is_league_badge(thesportsdb.league_badge("NFL Football"))
    assert not thesportsdb.is_league_badge("https://a.espncdn.com/i/teamlogos/ncaa/500/228.png")
    assert not thesportsdb.is_league_badge(None)


@pytest.mark.asyncio
async def test_missing_logos_are_downloaded_once(tmp_db):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(host="a.espncdn.com").respond(200, content=PNG)
        await league_logos.download_missing()
        assert route.call_count == len(league_logos.LOGOS)
        await league_logos.download_missing()
        assert route.call_count == len(league_logos.LOGOS)
    assert league_logos.saved_keys() == set(league_logos.LOGOS)
    assert (league_logos.LOGO_DIR / "nfl.png").read_bytes() == PNG


@pytest.mark.asyncio
async def test_nothing_is_downloaded_when_artwork_lookups_are_off(tmp_db):
    db.save_app_settings({"poster_backfill_enabled": "false"})
    with respx.mock:
        await league_logos.download_missing()
    assert league_logos.saved_keys() == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        {"status_code": 200, "content": b"<html>not a logo</html>"},
        {"status_code": 200, "content": PNG + b"x" * league_logos.MAX_BYTES},
        {"status_code": 404, "content": PNG},
        {"status_code": 302, "headers": {"Location": "https://elsewhere.example/nfl.png"}},
    ],
)
async def test_only_a_logo_is_saved(tmp_db, answer):
    with respx.mock(assert_all_called=False) as mock:
        mock.get(host="a.espncdn.com").respond(**answer)
        await league_logos.download_missing()
    assert league_logos.saved_keys() == set()
    assert not league_logos.LOGO_DIR.exists() or list(league_logos.LOGO_DIR.iterdir()) == []


@pytest.mark.asyncio
async def test_one_failure_does_not_stop_the_others_or_replace_a_saved_logo(tmp_db):
    _save("nfl")
    with respx.mock(assert_all_called=False) as mock:
        mock.get(league_logos.LOGOS["nba"].source_url).mock(side_effect=httpx.ConnectError("down"))
        mock.get(host="a.espncdn.com").respond(200, content=PNG + b"new")
        await league_logos.download_missing()
    assert league_logos.saved_keys() == set(league_logos.LOGOS) - {"nba"}
    assert (league_logos.LOGO_DIR / "nfl.png").read_bytes() == PNG


def test_a_saved_logo_is_served(client):
    _save("nfl")
    response = client.get("/api/artwork/leagues/nfl.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert "max-age" in response.headers["cache-control"]
    assert response.content == PNG


@pytest.mark.parametrize("key", ["nba", "unknown", "..%2Fsecret", "%2e%2e"])
def test_a_logo_that_is_not_saved_or_known_is_not_found(client, key):
    _save("nfl")
    _save("secret")
    assert client.get(f"/api/artwork/leagues/{key}.png").status_code == 404


def test_logos_need_a_login(open_signup):
    _save("nfl")
    assert TestClient(app).get("/api/artwork/leagues/nfl.png").status_code == 401
