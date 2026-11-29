"""Account rules: who may create profiles, admin PINs, last-admin protection,
and credential revocation when a PIN changes."""

from __future__ import annotations

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth, config
from app.api import admin as admin_api
from app.api import setup as setup_api
from app.api import users as users_api
from app.auth import hash_pin
from app.storage import db


@pytest.fixture
def app(tmp_db):
    app = FastAPI()
    app.include_router(users_api.router)
    app.include_router(admin_api.router)
    app.include_router(setup_api.router)
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def _user(user_id: str, role: str = "member", pin: str | None = None) -> None:
    pin_hash, pin_salt, iterations = hash_pin(pin) if pin else (None, None, None)
    db.create_user(user_id, user_id.title(), None, pin_hash, pin_salt, iterations, "2026-01-01T00:00:00Z", role=role)


def _login(app, user_id: str, pin: str | None = None, token_name: str | None = None):
    client = TestClient(app)
    response = client.post(f"/api/users/{user_id}/login", json={"pin": pin, "token_name": token_name})
    assert response.status_code == 200
    return client, response.json().get("token")


def _bearer_status(app, token: str) -> int:
    return TestClient(app).get("/api/users/me", headers={"Authorization": f"Bearer {token}"}).status_code


# --- self-signup ---------------------------------------------------------


def test_self_signup_is_closed_by_default(client):
    _user("admin", "admin", "1234")

    response = client.post("/api/users", json={"name": "Stranger"})

    assert response.status_code == 403
    assert [u["id"] for u in db.list_users()] == ["admin"]
    assert client.get("/api/users/me").status_code == 401


def test_self_signup_works_once_an_admin_allows_it(client):
    _user("admin", "admin", "1234")
    db.save_app_settings({"allow_self_signup": "true"})

    response = client.post("/api/users", json={"name": "Guest"})

    assert response.status_code == 200
    assert response.json()["role"] == "member"


def test_self_signup_cannot_take_the_place_of_setup(client, monkeypatch):
    """A member created before the first admin would close setup for good and
    leave the household with nobody able to administer it."""
    monkeypatch.setattr(config.settings, "allow_self_signup", "true")

    assert client.post("/api/users", json={"name": "Early"}).status_code == 409
    assert client.get("/api/setup/status").json()["needs_setup"] is True


def test_setup_status_tells_the_login_page_whether_signup_is_open(client):
    assert client.get("/api/setup/status").json() == {"needs_setup": True, "allow_self_signup": False}
    db.save_app_settings({"allow_self_signup": "true"})
    assert client.get("/api/setup/status").json()["allow_self_signup"] is True


def test_self_signup_is_rate_limited(client):
    _user("admin", "admin", "1234")
    db.save_app_settings({"allow_self_signup": "true"})

    statuses = [client.post("/api/users", json={"name": f"Guest {i}"}).status_code for i in range(20)]

    assert statuses[0] == 200
    assert statuses[-1] == 429


# --- setup ---------------------------------------------------------------


def test_setup_requires_a_pin(client):
    assert client.post("/api/setup/admin", json={"name": "Alice"}).status_code == 422
    assert db.list_users() == []


def test_concurrent_setup_creates_exactly_one_admin(app):
    start = threading.Barrier(6)
    statuses: list[int] = []

    def go(n: int) -> None:
        client = TestClient(app)
        start.wait()
        statuses.append(client.post("/api/setup/admin", json={"name": f"A{n}", "pin": "1234"}).status_code)

    threads = [threading.Thread(target=go, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(statuses) == [200, 409, 409, 409, 409, 409]
    assert len(db.list_users()) == 1


# --- admin PINs ----------------------------------------------------------


def test_creating_an_admin_requires_a_pin(app):
    _user("admin", "admin", "1234")
    client, _ = _login(app, "admin", "1234")

    assert client.post("/api/admin/users", json={"name": "Bob", "role": "admin"}).status_code == 400
    assert client.post("/api/admin/users", json={"name": "Bob", "role": "admin", "pin": "4321"}).status_code == 200


@pytest.mark.parametrize("path", ["/api/admin/users/kid/role", "/api/admin/users/kid"])
def test_promoting_a_profile_without_a_pin_is_refused(app, path):
    _user("admin", "admin", "1234")
    _user("kid")
    client, _ = _login(app, "admin", "1234")

    assert client.patch(path, json={"role": "admin"}).status_code == 400
    assert db.get_user("kid")["role"] == "member"


def test_promoting_and_setting_a_pin_together_is_allowed(app):
    _user("admin", "admin", "1234")
    _user("kid")
    client, _ = _login(app, "admin", "1234")

    assert client.patch("/api/admin/users/kid", json={"role": "admin", "pin": "9999"}).status_code == 200
    assert db.get_user("kid")["role"] == "admin"


def test_an_admin_cannot_clear_their_pin(app):
    _user("admin", "admin", "1234")
    client, _ = _login(app, "admin", "1234")

    assert client.patch("/api/users/me", json={"pin": "", "current_pin": "1234"}).status_code == 400
    assert client.patch("/api/admin/users/admin", json={"pin": ""}).status_code == 400
    assert db.get_user("admin")["pin_hash"] is not None


def test_an_existing_admin_without_a_pin_can_still_log_in_and_edit(app):
    """Upgrades must not lock anyone out: the app asks for a PIN instead."""
    _user("admin", "admin")
    client, _ = _login(app, "admin")

    assert client.get("/api/users/me").json()["has_pin"] is False
    renamed = client.patch("/api/admin/users/admin", json={"name": "Renamed", "role": "admin"})
    assert renamed.status_code == 200
    assert client.patch("/api/users/me", json={"pin": "1234"}).json()["has_pin"] is True


# --- changing a PIN ------------------------------------------------------


@pytest.mark.parametrize("new_pin", ["4321", ""])
@pytest.mark.parametrize("current_pin", [None, "", "9999"])
def test_changing_your_pin_needs_the_current_one(app, new_pin, current_pin):
    """A signed-in screen left unattended must not be enough to take the profile over."""
    _user("kid", pin="1234")
    client, _ = _login(app, "kid", "1234")
    before = db.get_user("kid")["pin_hash"]

    payload = {"name": "Renamed", "pin": new_pin}
    if current_pin is not None:
        payload["current_pin"] = current_pin
    response = client.patch("/api/users/me", json=payload)

    # Not 401, which clients take to mean the session is gone.
    assert response.status_code == 403
    assert db.get_user("kid")["pin_hash"] == before
    assert db.get_user("kid")["name"] != "Renamed"


@pytest.mark.parametrize(("new_pin", "has_pin"), [("4321", True), ("", False)])
def test_the_current_pin_allows_a_pin_change(app, new_pin, has_pin):
    _user("kid", pin="1234")
    client, _ = _login(app, "kid", "1234")

    response = client.patch("/api/users/me", json={"pin": new_pin, "current_pin": "1234"})

    assert response.status_code == 200
    assert response.json()["has_pin"] is has_pin


def test_the_current_pin_is_not_needed_for_other_changes(app):
    _user("kid", pin="1234")
    client, _ = _login(app, "kid", "1234")

    assert client.patch("/api/users/me", json={"name": "Renamed"}).status_code == 200


def test_guessing_the_current_pin_locks_out_like_a_login(app):
    _user("kid", pin="1234")
    client, _ = _login(app, "kid", "1234")

    for _ in range(5):
        assert client.patch("/api/users/me", json={"pin": "4321", "current_pin": "0000"}).status_code == 403

    assert client.patch("/api/users/me", json={"pin": "4321", "current_pin": "1234"}).status_code == 429
    assert client.post("/api/users/kid/login", json={"pin": "1234"}).status_code == 429


# --- last admin ----------------------------------------------------------


def test_the_last_admin_cannot_delete_their_own_profile(app):
    _user("admin", "admin", "1234")
    _user("kid")
    client, _ = _login(app, "admin", "1234")

    assert client.delete("/api/users/me").status_code == 400
    assert db.get_user("admin") is not None


def test_two_admins_demoting_each_other_at_once_leaves_one(tmp_db):
    _user("a", "admin", "1234")
    _user("b", "admin", "1234")
    start = threading.Barrier(2)
    failures: list[str] = []

    def demote(user_id: str) -> None:
        start.wait()
        try:
            db.update_account(user_id, {"role": "member"})
        except db.AccountRuleError as exc:
            failures.append(str(exc))

    threads = [threading.Thread(target=demote, args=(u,)) for u in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(failures) == 1
    assert [u["role"] for u in db.list_users()].count("admin") == 1


# --- revocation ----------------------------------------------------------


def test_changing_your_pin_signs_out_everything_but_this_session(app):
    _user("kid", pin="1234")
    here, _ = _login(app, "kid", "1234")
    elsewhere, token = _login(app, "kid", "1234", token_name="Old phone")

    assert here.patch("/api/users/me", json={"pin": "4321", "current_pin": "1234"}).status_code == 200

    assert here.get("/api/users/me").status_code == 200
    assert elsewhere.get("/api/users/me").status_code == 401
    assert _bearer_status(app, token) == 401


def test_changing_your_pin_from_a_token_keeps_that_token(app):
    _user("kid", pin="1234")
    _, mine = _login(app, "kid", "1234", token_name="This phone")
    _, other = _login(app, "kid", "1234", token_name="Other phone")

    response = TestClient(app).patch(
        "/api/users/me", json={"pin": "4321", "current_pin": "1234"}, headers={"Authorization": f"Bearer {mine}"}
    )

    assert response.status_code == 200
    assert _bearer_status(app, mine) == 200
    assert _bearer_status(app, other) == 401


@pytest.mark.parametrize("pin", ["4321", ""])
def test_an_admin_resetting_a_pin_revokes_that_users_sessions_and_tokens(app, pin):
    _user("admin", "admin", "1234")
    _user("kid", pin="1234")
    admin, _ = _login(app, "admin", "1234")
    kid, token = _login(app, "kid", "1234", token_name="Phone")

    assert admin.patch("/api/admin/users/kid", json={"pin": pin}).status_code == 200

    assert kid.get("/api/users/me").status_code == 401
    assert _bearer_status(app, token) == 401
    assert admin.get("/api/users/me").status_code == 200


# --- login throttling and cookies ----------------------------------------


def test_one_device_guessing_pins_does_not_lock_out_the_rest_of_the_house(app):
    _user("kid", pin="1234")
    attacker = TestClient(app, client=("10.0.0.66", 1))
    owner = TestClient(app, client=("10.0.0.5", 1))

    for _ in range(auth._MAX_FAILED_ATTEMPTS):
        attacker.post("/api/users/kid/login", json={"pin": "0000"})

    assert attacker.post("/api/users/kid/login", json={"pin": "1234"}).status_code == 429
    assert owner.post("/api/users/kid/login", json={"pin": "1234"}).status_code == 200


def test_guessing_from_many_addresses_still_locks_the_profile(app):
    _user("kid", pin="1234")
    for n in range(auth._MAX_FAILED_ATTEMPTS_PER_PROFILE):
        TestClient(app, client=(f"10.0.0.{n}", 1)).post("/api/users/kid/login", json={"pin": "0000"})

    late = TestClient(app, client=("10.0.1.1", 1))
    assert late.post("/api/users/kid/login", json={"pin": "1234"}).status_code == 429


def test_logout_clears_the_cookie_with_the_attributes_it_was_set_with(app, monkeypatch):
    """Browsers ignore a deletion for a Secure/SameSite=None cookie that
    doesn't carry those attributes itself."""
    monkeypatch.setattr(config.settings, "cookie_secure", True)
    monkeypatch.setattr(config.settings, "cookie_samesite", "none")

    header = TestClient(app).post("/api/users/logout").headers["set-cookie"].lower()

    assert "secure" in header
    assert "samesite=none" in header
    assert "httponly" in header


def test_pins_must_be_ascii_digits(client):
    assert client.post("/api/setup/admin", json={"name": "Alice", "pin": "١٢٣٤"}).status_code == 422


def test_profile_names_are_trimmed_and_bounded(app):
    _user("kid")
    client, _ = _login(app, "kid")

    assert client.patch("/api/users/me", json={"name": "   "}).status_code == 422
    assert client.patch("/api/users/me", json={"name": "x" * 500}).status_code == 422
    assert client.patch("/api/users/me", json={"name": "  Sam "}).json()["name"] == "Sam"
