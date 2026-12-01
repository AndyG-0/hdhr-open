"""Whether the outside services the app uses are answering.

Filled in by real lookups and by the connection tests in settings, so a key
that stopped working shows up there instead of only as missing data. Kept in
memory: after a restart a service is "unknown" until it is next used.

Messages are shown to admins and must not carry a URL or a key, since several
of these services take the key in the URL.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

_status: dict[str, dict[str, Any]] = {}


def reset() -> None:
    _status.clear()


def record_success(service: str) -> None:
    _status[service] = {**_status.get(service, {}), "last_success": time.time(), "failing": False}


def record_failure(service: str, error: str) -> None:
    _status[service] = {
        **_status.get(service, {}),
        "last_error": time.time(),
        "error": error,
        "failing": True,
    }


def forget(service: str) -> None:
    """Its settings changed, so what was known about it no longer applies."""
    _status.pop(service, None)


def record_response(service: str, status_code: int) -> None:
    """From a lookup, where 404 is an answer like any other."""
    if status_code in (200, 404):
        record_success(service)
    else:
        record_failure(service, describe_status(status_code))


def is_failing(service: str) -> bool:
    return bool(_status.get(service, {}).get("failing"))


def snapshot() -> dict[str, dict[str, Any]]:
    return {
        service: {
            "failing": entry["failing"],
            "error": entry.get("error") if entry["failing"] else None,
            "last_success": entry.get("last_success"),
            "last_error": entry.get("last_error"),
        }
        for service, entry in _status.items()
    }


def describe_status(status_code: int) -> str:
    if status_code in (401, 403):
        return f"The request was refused: the key is not accepted (HTTP {status_code})"
    if status_code == 429:
        return "Too many requests: the service is limiting this app (HTTP 429)"
    return f"The service answered with an error (HTTP {status_code})"


def describe_exception(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "The service did not answer in time"
    if isinstance(exc, httpx.HTTPError):
        return "The service could not be reached"
    return "The service sent an unexpected answer"
