from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api._errors import install_error_handlers
from app.errors import ConflictError, DomainError, InvalidRequestError, NotFoundError


def test_domain_errors_are_answered_with_their_status_and_detail():
    app = FastAPI()
    install_error_handlers(app)
    errors = {"invalid": InvalidRequestError, "missing": NotFoundError, "conflict": ConflictError}

    @app.get("/{kind}")
    async def fail(kind: str):
        raise errors[kind]("Why it failed")

    client = TestClient(app)
    for kind, status in (("invalid", 400), ("missing", 404), ("conflict", 409)):
        response = client.get(f"/{kind}")
        assert response.status_code == status
        assert response.json() == {"detail": "Why it failed"}


def test_the_app_answers_domain_errors():
    from app.main import app

    assert DomainError in app.exception_handlers
