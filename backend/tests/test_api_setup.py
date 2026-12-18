from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import setup as setup_api
from app.storage import db

# The default name; it must not change, or an upgrade logs everyone out.
SESSION_COOKIE_NAME = "hdhropen_session"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(setup_api.router)
    return TestClient(app)


def test_status_reports_needs_setup_on_a_fresh_install(client, tmp_db):
    response = client.get("/api/setup/status")

    assert response.status_code == 200
    assert response.json()["needs_setup"] is True


def test_status_flips_to_false_after_the_first_admin_is_created(client, tmp_db):
    client.post("/api/setup/admin", json={"name": "Alice", "pin": "1234"})

    response = client.get("/api/setup/status")

    assert response.json()["needs_setup"] is False


def test_create_admin_succeeds_and_logs_in_as_admin(client, tmp_db):
    response = client.post("/api/setup/admin", json={"name": "Alice", "avatar": "cat.png", "pin": "1234"})

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Alice"
    assert body["avatar"] == "cat.png"
    assert body["role"] == "admin"
    assert SESSION_COOKIE_NAME in response.cookies
    assert db.get_user(body["id"])["role"] == "admin"


def test_create_admin_returns_409_once_setup_is_already_complete(client, tmp_db):
    client.post("/api/setup/admin", json={"name": "Alice", "pin": "1234"})

    response = client.post("/api/setup/admin", json={"name": "Bob", "pin": "1234"})

    assert response.status_code == 409


def test_create_admin_rejects_a_malformed_pin(client, tmp_db):
    response = client.post("/api/setup/admin", json={"name": "Alice", "pin": "abc"})

    assert response.status_code == 422
