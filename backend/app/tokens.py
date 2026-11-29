from __future__ import annotations

import hashlib


def hash_token(token: str) -> str:
    """A plain, unsalted SHA-256 digest for storing bearer tokens and session ids.

    Unlike a PIN, these are `auth.new_token()` output — 256 bits of CSPRNG
    entropy — so they aren't brute-forceable from their hash the way a short
    numeric PIN would be; PBKDF2's per-guess slowdown buys nothing here and
    would only slow down every authenticated request.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
