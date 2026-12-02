"""Shared "is this a major over-the-air network" classification, used to
auto-resolve a broadcast-network name (from ESPN, or any other source) to a
canonical OTA token that can be matched against a channel's `affiliate`
column (see app.dvr.builtin.discovery and app.dvr.builtin.sports_autorecord).

HDHomeRun's lineup.json `Affiliate` field isn't a clean enum - format varies
by market/firmware - so this takes the leading alphabetic run of the field
(strips trailing digits/"-DT"/"HD" suffixes) and explicitly denylists cable
lookalikes rather than trying to allowlist every real-world variant.
"""

from __future__ import annotations

import re

MAJOR_NETWORKS = {"NBC", "CBS", "ABC", "FOX", "CW", "PBS"}
MAJOR_NETWORK_DENYLIST = {
    "FOXNEWS",
    "FOXBUSINESS",
    "FOXSPORTS",
    "FOXSPORTS1",
    "FOXSPORTS2",
    "FS1",
    "FS2",
    "NBCSN",
    "NBCSPORTS",
    "NBCUNIVERSO",
    "NBCNEWS",
    "ABCNEWS",
    "CWSEED",
    "PBSKIDS",
}


def normalize_major_network_token(value: str | None) -> str | None:
    """Returns the canonical OTA token (e.g. "CBS") if `value` names a major
    over-the-air network, else None. For HDHomeRun's `affiliate` field; ESPN's
    network names go through `espn_network_token`."""
    if not value:
        return None
    match = re.match(r"[A-Za-z]+", value.strip())
    if not match:
        return None
    token = match.group(0).upper()
    if token in MAJOR_NETWORK_DENYLIST:
        return None
    return token if token in MAJOR_NETWORKS else None


_ESPN_NETWORK_NAMES = {name: name for name in MAJOR_NETWORKS} | {
    "THE CW": "CW",
    "CW NETWORK": "CW",
    "THE CW NETWORK": "CW",
}


def espn_network_token(network: str | None) -> str | None:
    """The canonical OTA token of one of ESPN's network names, else None.

    The whole name must be the network's: "CBS Sports Network" is cable. A
    simulcast such as "NBC/Peacock" counts, unless it names two OTA networks.
    """
    parts = (" ".join(part.split()).upper() for part in re.split(r"[/,]", network or ""))
    tokens = {_ESPN_NETWORK_NAMES[part] for part in parts if part in _ESPN_NETWORK_NAMES}
    return tokens.pop() if len(tokens) == 1 else None


def is_major_network(affiliate: str | None) -> bool:
    return normalize_major_network_token(affiliate) is not None
