from __future__ import annotations

from app.dvr.builtin.network_affiliates import espn_network_token, is_major_network, normalize_major_network_token


def test_is_major_network_rejects_cable_lookalikes():
    assert is_major_network("NBC") is True
    assert is_major_network("FOX") is True
    assert is_major_network("FOXNEWS") is False
    assert is_major_network("FOXSPORTS1") is False
    assert is_major_network("NBCSN") is False
    assert is_major_network(None) is False
    assert is_major_network("TBS") is False


def test_is_major_network_recognizes_pbs_but_not_pbs_kids():
    assert is_major_network("PBS") is True
    assert is_major_network("PBSKIDS") is False


def test_normalize_major_network_token_strips_suffixes_and_uppercases():
    assert normalize_major_network_token("cbs-DT") == "CBS"
    assert normalize_major_network_token("FOX5HD") == "FOX"
    assert normalize_major_network_token("ESPN") is None
    assert normalize_major_network_token("") is None
    assert normalize_major_network_token(None) is None


def test_espn_network_token_takes_whole_names_only():
    assert espn_network_token("CBS") == "CBS"
    assert espn_network_token("Fox") == "FOX"
    assert espn_network_token("NBC/Peacock") == "NBC"
    assert espn_network_token("The CW") == "CW"
    for name in ("CBS Sports Network", "Fox Sports 1", "FS1", "ESPN", "NBC Sports", "ABC/FOX", "", None):
        assert espn_network_token(name) is None
