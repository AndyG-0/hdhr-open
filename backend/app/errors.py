"""Errors raised by code outside app/api, which knows nothing of HTTP
responses. `app.api._errors` answers each with its status code and detail."""

from __future__ import annotations


class DomainError(Exception):
    status_code = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class InvalidRequestError(DomainError):
    status_code = 400


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    status_code = 409


class OperationFailedError(DomainError):
    """Something on this server went wrong (a file couldn't be removed)."""

    status_code = 500


class UpstreamError(DomainError):
    """A device this server talks to (the official HDHomeRun DVR) failed."""

    status_code = 502
