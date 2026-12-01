"""Keeps a recording's file from being replaced while something else uses it.

Held by recording ID, from the event loop and worker threads alike.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator

_lock = threading.Lock()
_editing: set[str] = set()
_scanning: set[str] = set()


def start_edit(recording_id: str, *, allow_scan: bool = False) -> bool:
    """Claim the file for replacing or deleting. False if it's in use."""
    with _lock:
        if recording_id in _editing or (recording_id in _scanning and not allow_scan):
            return False
        _editing.add(recording_id)
        return True


def end_edit(recording_id: str) -> None:
    with _lock:
        _editing.discard(recording_id)


def is_editing(recording_id: str) -> bool:
    with _lock:
        return recording_id in _editing


def is_scanning(recording_id: str) -> bool:
    with _lock:
        return recording_id in _scanning


@contextlib.contextmanager
def scan(recording_id: str) -> Iterator[bool]:
    """Claim the file for a long read. Yields False if it's being edited."""
    with _lock:
        claimed = recording_id not in _editing
        if claimed:
            _scanning.add(recording_id)
    try:
        yield claimed
    finally:
        if claimed:
            with _lock:
                _scanning.discard(recording_id)
