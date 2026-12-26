from __future__ import annotations

import time

import asyncssh
import httpx
import pytest
import respx

from app.integrations import hdhomerun_client
from app.integrations.hdhomerun import recordings, ssh, tuner
from app.storage import db
from app.storage.cache import cache

TUNER_SETTINGS = {"tuner_host": "hdhr.local", "tuner_port": 80, "dvr_host": "", "dvr_port": 50000}
DVR_SETTINGS = {**TUNER_SETTINGS, "dvr_host": "dvr.local", "dvr_port": 50000}

DISCOVER_RESPONSE = {
    "FriendlyName": "HDHomeRun FLEX 4K",
    "ModelNumber": "HDFX-4K",
    "FirmwareVersion": "20260326",
    "DeviceID": "10AFFFFF",
    "DeviceAuth": "sometoken",
    "LineupURL": "http://hdhr.local/lineup.json",
    "TunerCount": 4,
}

LINEUP_RESPONSE = [
    {
        "GuideNumber": "4.1",
        "GuideName": "WCMH-DT",
        "HD": 1,
        "URL": "http://hdhr.local:5004/auto/v4.1",
        "Affiliate": "NBC",
    },
    {"GuideNumber": "7.1", "GuideName": "WHIO-DT", "Tags": "drm", "URL": "http://hdhr.local:5004/auto/v7.1"},
]


def test_is_tuner_configured_true_with_host():
    assert hdhomerun_client.is_tuner_configured(TUNER_SETTINGS)


def test_is_tuner_configured_false_without_host():
    assert not hdhomerun_client.is_tuner_configured({"tuner_host": ""})


def test_is_dvr_configured_true_with_host():
    assert hdhomerun_client.is_dvr_configured(DVR_SETTINGS)


def test_is_dvr_configured_false_without_host():
    assert not hdhomerun_client.is_dvr_configured(TUNER_SETTINGS)


@respx.mock
async def test_fetch_discover_returns_json():
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))

    result = await hdhomerun_client.fetch_discover(TUNER_SETTINGS)

    assert result["FriendlyName"] == "HDHomeRun FLEX 4K"


@respx.mock
async def test_fetch_discover_raises_on_error():
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(500))

    with pytest.raises(hdhomerun_client.HDHomeRunError):
        await hdhomerun_client.fetch_discover(TUNER_SETTINGS)


@respx.mock
async def test_fetch_discover_raises_hdhomerun_error_on_non_json_response():
    # e.g. tuner_port pointed at the streaming port instead of the JSON API
    # port — should degrade like any other reachability failure, not crash
    # with an unhandled ValueError.
    respx.get("http://hdhr.local:80/discover.json").mock(
        return_value=httpx.Response(200, content=b"\x00\x01\x02not json")
    )

    with pytest.raises(hdhomerun_client.HDHomeRunError):
        await hdhomerun_client.fetch_discover(TUNER_SETTINGS)


@respx.mock
async def test_fetch_discover_normalizes_host_with_scheme_and_trailing_slash():
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))

    result = await hdhomerun_client.fetch_discover({**TUNER_SETTINGS, "tuner_host": "http://hdhr.local/"})

    assert result["FriendlyName"] == "HDHomeRun FLEX 4K"


@respx.mock
async def test_fetch_lineup_maps_channels():
    respx.get("http://hdhr.local:80/lineup.json").mock(return_value=httpx.Response(200, json=LINEUP_RESPONSE))

    channels = await hdhomerun_client.fetch_lineup(TUNER_SETTINGS)

    assert channels[0] == {
        "channel_number": "4.1",
        "name": "WCMH-DT",
        "is_hd": True,
        "is_drm": False,
        "stream_url": "http://hdhr.local:5004/auto/v4.1",
        "affiliate": "NBC",
    }
    assert channels[1]["is_drm"] is True
    assert channels[1]["affiliate"] is None
    assert channels[1]["is_hd"] is False
    assert "drm" not in channels[0]
    assert "drm" not in channels[1]


@respx.mock
async def test_fetch_lineup_exposes_client_side_drm_descriptor():
    lineup = [
        {
            "GuideNumber": "7.1",
            "GuideName": "DRM-OTA",
            "DRM": 1,
            "Tags": "drm",
            "URL": "http://hdhr.local:5004/auto/v7.1",
            "DRMScheme": "Widevine",
            "LicenseURL": "https://drm.example.com/widevine/license",
            "ManifestURL": "http://hdhr.local:5004/auto/v7.1/dash.mpd",
            "InitData": "AAAAW3Bzc2gAAAAA7e+LqXnWSs6jyCfc1R0h7QAAAEs=",
            "DrmHeaders": {"X-Country": "US"},
        },
        {
            "GuideNumber": "7.2",
            "GuideName": "FPS-OTA",
            "DRM": 1,
            "URL": "http://hdhr.local:5004/auto/v7.2",
            "DrmScheme": "FairPlay",
            "LicenseURL": "https://drm.example.com/fps/license",
            "ManifestURL": "http://hdhr.local:5004/auto/v7.2/playlist.m3u8",
            "CertificateURL": "https://drm.example.com/fps/cert.cer",
        },
    ]
    respx.get("http://hdhr.local:80/lineup.json").mock(return_value=httpx.Response(200, json=lineup))

    channels = await hdhomerun_client.fetch_lineup(TUNER_SETTINGS)

    assert channels[0]["drm"] == {
        "scheme": "widevine",
        "license_url": "https://drm.example.com/widevine/license",
        "manifest_url": "http://hdhr.local:5004/auto/v7.1/dash.mpd",
        "init_data": "AAAAW3Bzc2gAAAAA7e+LqXnWSs6jyCfc1R0h7QAAAEs=",
        "key_system": None,
        "certificate": None,
        "certificate_url": None,
        "headers": {"X-Country": "US"},
    }
    assert channels[1]["drm"] == {
        "scheme": "fairplay",
        "license_url": "https://drm.example.com/fps/license",
        "manifest_url": "http://hdhr.local:5004/auto/v7.2/playlist.m3u8",
        "init_data": None,
        "key_system": None,
        "certificate": None,
        "certificate_url": "https://drm.example.com/fps/cert.cer",
    }


@respx.mock
async def test_fetch_lineup_reads_dashstream_url_only_for_drm_channels():
    # Shape of firmware 20261223+ lineup.json: DRM channels drop `URL` and
    # carry a top-level `DashStreamURL`; clear ATSC 3.0 channels carry both.
    lineup = [
        {
            "GuideNumber": "105.1",
            "GuideName": "DRM-NG",
            "VideoCodec": "HEVC",
            "DRM": 1,
            "DashStreamURL": "http://hdhr.local:5004/auto/v105.1?format=dashstream",
        },
        {
            "GuideNumber": "128.1",
            "GuideName": "CLEAR-NG",
            "VideoCodec": "HEVC",
            "HD": 1,
            "URL": "http://hdhr.local:5004/auto/v128.1",
            "DashStreamURL": "http://hdhr.local:5004/auto/v128.1?format=dashstream",
        },
    ]
    respx.get("http://hdhr.local:80/lineup.json").mock(return_value=httpx.Response(200, json=lineup))

    channels = await hdhomerun_client.fetch_lineup(TUNER_SETTINGS)

    assert channels[0]["is_drm"] is True
    assert channels[0]["stream_url"] == ""
    assert channels[0]["drm"] == {
        "scheme": None,
        "license_url": None,
        "manifest_url": "http://hdhr.local:5004/auto/v105.1?format=dashstream",
        "init_data": None,
        "key_system": None,
        "certificate": None,
        "certificate_url": None,
    }
    assert channels[1]["is_drm"] is False
    assert "drm" not in channels[1]


@respx.mock
async def test_fetch_lineup_exposes_nested_drm_descriptor():
    lineup = [
        {
            "GuideNumber": "9.1",
            "GuideName": "Nested-DRM",
            "DRM": 1,
            "URL": "http://hdhr.local:5004/auto/v9.1",
            "drm": {
                "scheme": "widevine",
                "license_url": "https://drm.example.com/license",
                "manifest_url": "http://hdhr.local:5004/auto/v9.1/manifest.mpd",
                "headers": {"X-Region": "US"},
            },
        },
    ]
    respx.get("http://hdhr.local:80/lineup.json").mock(return_value=httpx.Response(200, json=lineup))

    channels = await hdhomerun_client.fetch_lineup(TUNER_SETTINGS)

    assert channels[0]["is_drm"] is True
    assert channels[0]["drm"]["scheme"] == "widevine"
    assert channels[0]["drm"]["license_url"] == "https://drm.example.com/license"
    assert channels[0]["drm"]["manifest_url"] == "http://hdhr.local:5004/auto/v9.1/manifest.mpd"
    assert channels[0]["drm"]["headers"] == {"X-Region": "US"}


@respx.mock
async def test_fetch_lineup_ignores_partial_or_unknown_drm_fields():
    lineup = [
        {"GuideNumber": "7.1", "GuideName": "Bare DRM", "DRM": 1, "URL": "http://hdhr.local:5004/auto/v7.1"},
        {"GuideNumber": "7.2", "GuideName": "Unknown scheme", "DRM": 1, "DRMScheme": "mystery"},
    ]
    respx.get("http://hdhr.local:80/lineup.json").mock(return_value=httpx.Response(200, json=lineup))

    channels = await hdhomerun_client.fetch_lineup(TUNER_SETTINGS)

    assert "drm" not in channels[0]
    assert "drm" not in channels[1]


@respx.mock
async def test_fetch_tuner_status_maps_defensively_when_fields_missing():
    respx.get("http://hdhr.local:80/status.json").mock(return_value=httpx.Response(200, json=[{}]))

    statuses = await hdhomerun_client.fetch_tuner_status(TUNER_SETTINGS)

    assert statuses == [
        {
            "index": 0,
            "resource": "tuner0",
            "in_use": False,
            "channel_number": None,
            "channel_name": None,
            "target_ip": None,
            "signal_strength_percent": None,
            "signal_quality_percent": None,
            "symbol_quality_percent": None,
            "network_rate_bps": None,
        }
    ]


@respx.mock
async def test_fetch_tuner_status_returns_empty_list_on_error():
    respx.get("http://hdhr.local:80/status.json").mock(return_value=httpx.Response(500))

    statuses = await hdhomerun_client.fetch_tuner_status(TUNER_SETTINGS)

    assert statuses == []


@respx.mock
async def test_fetch_full_guide_paginates_across_multiple_days():
    cache.delete("hdhomerun_full_guide:w7")
    now = int(time.time())
    page1 = [
        {
            "GuideNumber": "4.1",
            "GuideName": "WCMH-DT",
            "Guide": [{"StartTime": now, "EndTime": now + 8 * 3600, "Title": "Show A"}],
        }
    ]
    page2 = [
        {
            "GuideNumber": "4.1",
            "GuideName": "WCMH-DT",
            "Guide": [{"StartTime": now + 24 * 3600, "EndTime": now + 25 * 3600, "Title": "Show B"}],
        }
    ]
    page3: list = []
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))
    guide_route = respx.get("https://api.hdhomerun.com/api/guide.php")
    guide_route.side_effect = [
        httpx.Response(200, json=page1),
        httpx.Response(200, json=page2),
        httpx.Response(200, json=page3),
    ]

    guide = await hdhomerun_client.fetch_full_guide(TUNER_SETTINGS, "w7")

    assert guide_route.call_count == 3
    assert len(guide) == 1
    titles = [a["title"] for a in guide[0]["airings"]]
    assert titles == ["Show A", "Show B"]
    first_params = guide_route.calls[0].request.url.params
    expected_start = now - 4 * 3600
    assert abs(int(first_params["Start"]) - expected_start) <= 2
    assert first_params["Duration"] == "24"
    second_params = guide_route.calls[1].request.url.params
    assert abs(int(second_params["Start"]) - (expected_start + 24 * 3600)) <= 2


@respx.mock
async def test_fetch_full_guide_stops_when_page_has_no_entries():
    cache.delete("hdhomerun_full_guide:w8")
    now = int(time.time())
    page1 = [
        {
            "GuideNumber": "4.1",
            "GuideName": "WCMH-DT",
            "Guide": [{"StartTime": now, "EndTime": now + 8 * 3600, "Title": "Show A"}],
        }
    ]
    # A channel entry with an empty Guide list — reached the free/subscribed
    # data ceiling but the response still lists the channel.
    page2 = [{"GuideNumber": "4.1", "GuideName": "WCMH-DT", "Guide": []}]
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))
    guide_route = respx.get("https://api.hdhomerun.com/api/guide.php")
    guide_route.side_effect = [httpx.Response(200, json=page1), httpx.Response(200, json=page2)]

    guide = await hdhomerun_client.fetch_full_guide(TUNER_SETTINGS, "w8")

    assert guide_route.call_count == 2
    assert len(guide[0]["airings"]) == 1


@respx.mock
async def test_fetch_full_guide_caches_result():
    cache.delete("hdhomerun_full_guide:w9")
    guide_route = respx.get("https://api.hdhomerun.com/api/guide.php").mock(return_value=httpx.Response(200, json=[]))
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))

    await hdhomerun_client.fetch_full_guide(TUNER_SETTINGS, "w9")
    await hdhomerun_client.fetch_full_guide(TUNER_SETTINGS, "w9")

    assert guide_route.call_count == 1


@respx.mock
async def test_fetch_full_guide_returns_none_on_total_failure():
    cache.delete("hdhomerun_full_guide:w10")
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))
    respx.get("https://api.hdhomerun.com/api/guide.php").mock(return_value=httpx.Response(403))

    guide = await hdhomerun_client.fetch_full_guide(TUNER_SETTINGS, "w10")

    assert guide is None


@respx.mock
async def test_test_tuner_connection_returns_friendly_name():
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(200, json=DISCOVER_RESPONSE))

    name = await hdhomerun_client.test_tuner_connection(TUNER_SETTINGS)

    assert name == "HDHomeRun FLEX 4K"


@respx.mock
async def test_test_tuner_connection_raises_on_error():
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(500))

    with pytest.raises(hdhomerun_client.HDHomeRunError):
        await hdhomerun_client.test_tuner_connection(TUNER_SETTINGS)


@respx.mock
async def test_test_dvr_connection_returns_friendly_name():
    respx.get("http://dvr.local:50000/discover.json").mock(
        return_value=httpx.Response(200, json={"FriendlyName": "HDHomeRun RECORD"})
    )

    name = await hdhomerun_client.test_dvr_connection(DVR_SETTINGS)

    assert name == "HDHomeRun RECORD"


@respx.mock
async def test_test_dvr_connection_raises_on_error():
    respx.get("http://dvr.local:50000/discover.json").mock(return_value=httpx.Response(500))

    with pytest.raises(hdhomerun_client.HDHomeRunError):
        await hdhomerun_client.test_dvr_connection(DVR_SETTINGS)


@respx.mock
async def test_fetch_dvr_recordings_degrades_to_empty_list_on_error():
    respx.get("http://dvr.local:50000/discover.json").mock(return_value=httpx.Response(500))

    recordings = await hdhomerun_client.fetch_dvr_recordings(DVR_SETTINGS)

    assert recordings == []


@respx.mock
async def test_fetch_dvr_recordings_maps_fields():
    respx.get("http://dvr.local:50000/discover.json").mock(
        return_value=httpx.Response(
            200, json={"FriendlyName": "HDHomeRun RECORD", "StorageURL": "http://dvr.local:50000/recorded_files.json"}
        )
    )
    respx.get("http://dvr.local:50000/recorded_files.json").mock(
        return_value=httpx.Response(
            200, json=[{"Title": "Local News", "ChannelAffiliate": "NBC", "Filename": "News/Local_News.mpg"}]
        )
    )

    recordings = await hdhomerun_client.fetch_dvr_recordings(DVR_SETTINGS)

    assert recordings[0]["title"] == "Local News"
    assert recordings[0]["channel_name"] == "NBC"
    assert recordings[0]["filename"] == "News/Local_News.mpg"


@respx.mock
async def test_fetch_dvr_recording_rules_degrades_to_empty_list_on_error():
    respx.get("http://dvr.local:50000/recording_rules.json").mock(return_value=httpx.Response(500))

    rules = await hdhomerun_client.fetch_dvr_recording_rules(DVR_SETTINGS)

    assert rules == []


def test_resolve_recording_url_with_dvr_settings():
    assert (
        hdhomerun_client.resolve_recording_url(DVR_SETTINGS, "/recorded/123") == "http://dvr.local:50000/recorded/123"
    )


def test_resolve_recording_url_falls_back_to_tuner_host_when_dvr_host_empty():
    assert (
        hdhomerun_client.resolve_recording_url(TUNER_SETTINGS, "/recorded/123")
        == "http://hdhr.local:50000/recorded/123"
    )


def test_resolve_recording_url_preserves_absolute_http_url_for_configured_host():
    assert (
        hdhomerun_client.resolve_recording_url(DVR_SETTINGS, "http://dvr.local:50000/recorded/123")
        == "http://dvr.local:50000/recorded/123"
    )


def test_resolve_recording_url_rejects_absolute_http_url_for_untrusted_host():
    """A fully-qualified `url` is only trusted when it points at the
    configured tuner/DVR host - otherwise a client could point the backend
    at an arbitrary LAN/internal service (SSRF) via a param that looks like
    a legitimate recording URL."""
    with pytest.raises(hdhomerun_client.HDHomeRunError):
        hdhomerun_client.resolve_recording_url(TUNER_SETTINGS, "http://192.168.1.50:50000/recorded/123")


def test_resolve_recording_url_resolves_tuner_stream():
    assert hdhomerun_client.resolve_recording_url(TUNER_SETTINGS, "/auto/v4.1") == "http://hdhr.local:5004/auto/v4.1"


@respx.mock
async def test_fetch_dvr_recordings_handles_relative_storage_and_episodes_urls():
    respx.get("http://dvr.local:50000/discover.json").mock(
        return_value=httpx.Response(
            200, json={"FriendlyName": "HDHomeRun RECORD", "StorageURL": "/recorded_files.json"}
        )
    )
    respx.get("http://dvr.local:50000/recorded_files.json").mock(
        return_value=httpx.Response(200, json=[{"EpisodesURL": "/episodes.json?SeriesID=101"}])
    )
    respx.get("http://dvr.local:50000/episodes.json?SeriesID=101").mock(
        return_value=httpx.Response(200, json=[{"Title": "Series Episode 1", "PlayURL": "/recorded/101_1"}])
    )

    recordings = await hdhomerun_client.fetch_dvr_recordings(DVR_SETTINGS)

    assert len(recordings) == 1
    assert recordings[0]["title"] == "Series Episode 1"
    assert recordings[0]["play_url"] == "/recorded/101_1"


@pytest.mark.parametrize(
    "storage_url, episodes_url",
    [
        ("http://elsewhere.local:50000/recorded_files.json", "/episodes.json"),
        ("http://user@elsewhere.local:50000/recorded_files.json", "http://elsewhere.local:50000/episodes.json"),
        ("//elsewhere.local:50000/recorded_files.json", "//elsewhere.local:50000/episodes.json"),
        ("recorded_files.json", "episodes.json"),
    ],
)
@respx.mock
async def test_fetch_dvr_recordings_only_contacts_the_configured_dvr(storage_url, episodes_url):
    respx.get("http://dvr.local:50000/discover.json").mock(
        return_value=httpx.Response(200, json={"StorageURL": storage_url})
    )
    respx.get("http://dvr.local:50000/recorded_files.json").mock(
        return_value=httpx.Response(200, json=[{"EpisodesURL": episodes_url}])
    )
    respx.get("http://dvr.local:50000/episodes.json").mock(
        return_value=httpx.Response(200, json=[{"Title": "Episode 1"}])
    )

    recordings = await hdhomerun_client.fetch_dvr_recordings(DVR_SETTINGS)

    assert [r["title"] for r in recordings] == ["Episode 1"]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://dvr.local/x", "http://dvr.local:notaport/x"])
@respx.mock
async def test_fetch_dvr_recordings_skips_urls_it_cannot_use(url):
    respx.get("http://dvr.local:50000/discover.json").mock(
        return_value=httpx.Response(200, json={"StorageURL": "/recorded_files.json"})
    )
    respx.get("http://dvr.local:50000/recorded_files.json").mock(
        return_value=httpx.Response(200, json=[{"EpisodesURL": url}, {"Title": "Movie"}])
    )

    recordings = await hdhomerun_client.fetch_dvr_recordings(DVR_SETTINGS)

    assert [r["title"] for r in recordings] == ["Movie"]


@respx.mock
async def test_trigger_dvr_sync_only_contacts_the_configured_dvr():
    respx.get("http://dvr.local:50000/discover.json").mock(
        return_value=httpx.Response(200, json={"StorageURL": "http://elsewhere.local/recorded_files.json"})
    )
    sync = respx.get("http://dvr.local/recorded_files.json").mock(return_value=httpx.Response(200))

    await hdhomerun_client.trigger_dvr_sync(DVR_SETTINGS)

    assert sync.called


@respx.mock
async def test_delete_dvr_recording_only_contacts_the_configured_dvr():
    command = respx.post("http://dvr.local:50000/recorded/cmd").mock(return_value=httpx.Response(200))

    await hdhomerun_client.delete_dvr_recording(DVR_SETTINGS, "http://elsewhere.local:50000/recorded/cmd?id=abc")

    assert dict(command.calls.last.request.url.params) == {"id": "abc", "cmd": "delete", "rerecord": "0"}


def test_build_getset_req_packet():
    packet = tuner._build_getset_req_packet("/tuner0/target", "none")
    assert len(packet) > 8
    # Packet starts with big-endian type 0x0004
    assert packet[:2] == b"\x00\x04"


async def test_set_tuner_variable_requires_configured_tuner():
    ok = await hdhomerun_client.set_tuner_variable({"tuner_host": ""}, "/tuner0/target", "none")
    assert ok is False


async def test_set_tuner_variable_success_with_mock_socket(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    reader = AsyncMock()
    reader.readexactly = AsyncMock(
        side_effect=[
            b"\x00\x05\x00\x00",  # Header: TYPE_GETSET_RPY, payload_len=0
            b"",  # Payload
            b"\x00\x00\x00\x00",  # CRC
        ]
    )
    writer = MagicMock()
    writer.write = MagicMock()
    writer.drain = AsyncMock()
    writer.close = MagicMock()
    writer.wait_closed = AsyncMock()

    monkeypatch.setattr(asyncio, "open_connection", AsyncMock(return_value=(reader, writer)))

    ok = await hdhomerun_client.set_tuner_variable(TUNER_SETTINGS, "/tuner0/target", "none")
    assert ok is True


async def test_release_hardware_tuner_calls_channel_and_target(monkeypatch):
    from unittest.mock import AsyncMock

    mock_set = AsyncMock(return_value=True)
    monkeypatch.setattr(tuner, "set_tuner_variable", mock_set)

    ok = await hdhomerun_client.release_hardware_tuner(TUNER_SETTINGS, 0)
    assert ok is True
    assert mock_set.call_count == 4


async def test_resolve_hostname_returns_none_for_empty():
    assert await hdhomerun_client.resolve_hostname(None) is None
    assert await hdhomerun_client.resolve_hostname("") is None
    assert await hdhomerun_client.resolve_hostname("127.0.0.1") is None


SSH_SETTINGS = {
    **DVR_SETTINGS,
    "dvr_ssh_enabled": True,
    "dvr_ssh_host": "dvr.local",
    "dvr_ssh_port": 22,
    "dvr_ssh_username": "root",
    "dvr_ssh_key": "",
    "dvr_ssh_password": "hunter2",
}


def test_is_dvr_ssh_configured():
    assert hdhomerun_client.is_dvr_ssh_configured(SSH_SETTINGS) is True
    assert hdhomerun_client.is_dvr_ssh_configured({**SSH_SETTINGS, "dvr_ssh_enabled": False}) is False
    assert hdhomerun_client.is_dvr_ssh_configured({**SSH_SETTINGS, "dvr_ssh_host": ""}) is False


async def test_fetch_dvr_ssh_clients_not_configured_skips_ssh(monkeypatch):
    from unittest.mock import AsyncMock

    connect_mock = AsyncMock()
    monkeypatch.setattr(asyncssh, "connect", connect_mock)

    clients = await hdhomerun_client.fetch_dvr_ssh_clients(DVR_SETTINGS)
    assert clients == []
    connect_mock.assert_not_called()


async def test_fetch_dvr_ssh_clients_ss_format(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    ss_output = (
        "State  Recv-Q Send-Q Local Address:Port   Peer Address:Port  Process\n"
        "ESTAB  0      0      192.168.1.200:50000  192.168.1.50:54321 "
        'users:(("hdhomerun_record",pid=1234,fd=10))\n'
    )
    conn = AsyncMock()
    conn.run = AsyncMock(return_value=MagicMock(exit_status=0, stdout=ss_output))
    conn.close = MagicMock()
    conn.get_server_host_key = MagicMock(return_value=None)
    conn.wait_closed = AsyncMock()
    monkeypatch.setattr(asyncssh, "connect", AsyncMock(return_value=conn))
    monkeypatch.setattr(ssh, "resolve_hostname", AsyncMock(return_value="roku.local"))

    clients = await hdhomerun_client.fetch_dvr_ssh_clients(SSH_SETTINGS)
    assert clients == [{"ip": "192.168.1.50", "hostname": "roku.local"}]
    assert conn.run.call_count == 1  # ss succeeded — no fallback to lsof/netstat
    cache.delete("hdhomerun_dvr_ssh_clients:dvr.local:50000")


async def test_fetch_dvr_ssh_clients_falls_back_to_lsof(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    lsof_output = (
        "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
        "hdhomerun 1234 root   10u  IPv4 123456      0t0  TCP "
        "192.168.1.200:50000->192.168.1.51:54322 (ESTABLISHED)\n"
    )
    conn = AsyncMock()
    conn.run = AsyncMock(
        side_effect=[
            MagicMock(exit_status=127, stdout=""),  # ss: command not found
            MagicMock(exit_status=0, stdout=lsof_output),
        ]
    )
    conn.close = MagicMock()
    conn.get_server_host_key = MagicMock(return_value=None)
    conn.wait_closed = AsyncMock()
    monkeypatch.setattr(asyncssh, "connect", AsyncMock(return_value=conn))
    monkeypatch.setattr(ssh, "resolve_hostname", AsyncMock(return_value=None))

    clients = await hdhomerun_client.fetch_dvr_ssh_clients(SSH_SETTINGS)
    assert clients == [{"ip": "192.168.1.51", "hostname": None}]
    assert conn.run.call_count == 2
    cache.delete("hdhomerun_dvr_ssh_clients:dvr.local:50000")


async def test_fetch_dvr_ssh_clients_falls_back_to_netstat(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    netstat_output = "tcp  0  0  192.168.1.200:50000  192.168.1.52:54323  ESTABLISHED 1234/hdhomerun_record\n"
    conn = AsyncMock()
    conn.run = AsyncMock(
        side_effect=[
            MagicMock(exit_status=127, stdout=""),  # ss: not found
            MagicMock(exit_status=127, stdout=""),  # lsof: not found
            MagicMock(exit_status=0, stdout=netstat_output),
        ]
    )
    conn.close = MagicMock()
    conn.get_server_host_key = MagicMock(return_value=None)
    conn.wait_closed = AsyncMock()
    monkeypatch.setattr(asyncssh, "connect", AsyncMock(return_value=conn))
    monkeypatch.setattr(ssh, "resolve_hostname", AsyncMock(return_value=None))

    clients = await hdhomerun_client.fetch_dvr_ssh_clients(SSH_SETTINGS)
    assert clients == [{"ip": "192.168.1.52", "hostname": None}]
    assert conn.run.call_count == 3
    cache.delete("hdhomerun_dvr_ssh_clients:dvr.local:50000")


async def test_fetch_dvr_ssh_clients_swallows_connection_error(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(asyncssh, "connect", AsyncMock(side_effect=OSError("unreachable")))

    clients = await hdhomerun_client.fetch_dvr_ssh_clients(SSH_SETTINGS)
    assert clients == []
    cache.delete("hdhomerun_dvr_ssh_clients:dvr.local:50000")


async def test_test_dvr_ssh_connection_success(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    conn = AsyncMock()
    conn.run = AsyncMock(return_value=MagicMock(exit_status=0))
    conn.close = MagicMock()
    conn.get_server_host_key = MagicMock(return_value=None)
    conn.wait_closed = AsyncMock()
    monkeypatch.setattr(asyncssh, "connect", AsyncMock(return_value=conn))

    result = await hdhomerun_client.test_dvr_ssh_connection(SSH_SETTINGS)
    assert "dvr.local" in result


async def test_test_dvr_ssh_connection_requires_configuration():
    with pytest.raises(hdhomerun_client.HDHomeRunError):
        await hdhomerun_client.test_dvr_ssh_connection(DVR_SETTINGS)


async def test_test_dvr_ssh_connection_raises_on_unreachable_host(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(asyncssh, "connect", AsyncMock(side_effect=OSError("no route to host")))

    with pytest.raises(hdhomerun_client.HDHomeRunError):
        await hdhomerun_client.test_dvr_ssh_connection(SSH_SETTINGS)


async def test_resolve_hostname_resolves_and_caches(monkeypatch):
    import socket

    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: ("my-device.local", [], [ip]))

    hostname = await hdhomerun_client.resolve_hostname("192.168.1.99")
    assert hostname == "my-device.local"
    # Second call uses cache
    assert await hdhomerun_client.resolve_hostname("192.168.1.99") == "my-device.local"


@respx.mock
async def test_update_recording_rule_official():
    cache._store.clear()
    respx.get("http://hdhr.local/discover.json").mock(return_value=httpx.Response(200, json={"DeviceAuth": "AUTH123"}))
    rules_route = respx.post("https://api.hdhomerun.com/api/recording_rules").mock(
        return_value=httpx.Response(
            200, json=[{"RecordingRuleID": "rule_off_1", "SeriesID": "EP123", "StartPadding": 300}]
        )
    )

    result = await hdhomerun_client.update_recording_rule(
        TUNER_SETTINGS,
        "rule_off_1",
        {"channel": "4.1", "start_padding": 300, "end_padding": 600, "recent_only": True},
    )

    assert len(result) == 1
    assert result[0]["RecordingRuleID"] == "rule_off_1"
    assert rules_route.called
    req_body = rules_route.calls.last.request.content.decode()
    assert "Cmd=change" in req_body
    assert "RecordingRuleID=rule_off_1" in req_body
    assert "StartPadding=300" in req_body
    assert "EndPadding=600" in req_body
    assert "RecentOnly=1" in req_body


@respx.mock
async def test_add_recording_rule_validates_series_id():
    cache._store.clear()
    respx.get("http://hdhr.local/discover.json").mock(return_value=httpx.Response(200, json={"DeviceAuth": "AUTH123"}))
    with pytest.raises(hdhomerun_client.HDHomeRunError) as exc_info:
        await hdhomerun_client.add_recording_rule(TUNER_SETTINGS, {"series_id": "auto", "channel": "4.1"})
    assert "SeriesID" in str(exc_info.value)


@respx.mock
async def test_add_recording_rule_extracts_http_400_error_detail():
    cache._store.clear()
    respx.get("http://hdhr.local/discover.json").mock(return_value=httpx.Response(200, json={"DeviceAuth": "AUTH123"}))
    respx.post("https://api.hdhomerun.com/api/recording_rules").mock(
        return_value=httpx.Response(400, text="Invalid DateTimeOnly parameter")
    )
    with pytest.raises(hdhomerun_client.HDHomeRunError) as exc_info:
        await hdhomerun_client.add_recording_rule(
            TUNER_SETTINGS, {"series_id": "EP123", "channel": "4.1", "date_time": 1725465600}
        )
    assert "Add recording rule failed (HTTP 400): Invalid DateTimeOnly parameter" in str(exc_info.value)


@respx.mock
async def test_add_recording_rule_extracts_json_error_detail():
    cache._store.clear()
    respx.get("http://hdhr.local/discover.json").mock(return_value=httpx.Response(200, json={"DeviceAuth": "AUTH123"}))
    respx.post("https://api.hdhomerun.com/api/recording_rules").mock(
        return_value=httpx.Response(400, json={"error": "Airing not found in guide"})
    )
    with pytest.raises(hdhomerun_client.HDHomeRunError) as exc_info:
        await hdhomerun_client.add_recording_rule(TUNER_SETTINGS, {"series_id": "EP123", "channel": "4.1"})
    assert "Airing not found in guide" in str(exc_info.value)


@respx.mock
async def test_add_recording_rule_requires_channel_for_datetime_only():
    cache._store.clear()
    respx.get("http://hdhr.local/discover.json").mock(return_value=httpx.Response(200, json={"DeviceAuth": "AUTH123"}))
    with pytest.raises(hdhomerun_client.HDHomeRunError) as exc_info:
        await hdhomerun_client.add_recording_rule(TUNER_SETTINGS, {"series_id": "EP123", "date_time": 1725465600})
    assert "requires a channel" in str(exc_info.value)


def test_resolve_account_tier_unknown_with_no_cached_guide_data(tmp_db):
    assert hdhomerun_client.resolve_account_tier() == "unknown"


def test_resolve_account_tier_free_when_cloud_guide_window_is_narrow(tmp_db):
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_1",
                "channel_id": "ch_41",
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP1",
                "title": "Jeopardy!",
                "start_ts": time.time() + 3600,
                "end_ts": time.time() + 5400,
            }
        ]
    )
    assert hdhomerun_client.resolve_account_tier() == "free"


def test_resolve_account_tier_paid_when_cloud_guide_window_is_wide(tmp_db):
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_1",
                "channel_id": "ch_41",
                "source_provider": "hdhomerun_cloud",
                "external_program_id": "EP1",
                "title": "Jeopardy!",
                "start_ts": time.time() + 10 * 86400,
                "end_ts": time.time() + 10 * 86400 + 1800,
            }
        ]
    )
    assert hdhomerun_client.resolve_account_tier() == "paid"


def test_resolve_account_tier_ignores_non_cloud_guide_data(tmp_db):
    # A wide xmltv/Schedules Direct guide window says nothing about the
    # HDHomeRun cloud account's own subscription tier.
    db.upsert_channel("ch_41", "4.1", "KTVK", True)
    db.upsert_guide_programs(
        [
            {
                "id": "prog_1",
                "channel_id": "ch_41",
                "source_provider": "xmltv",
                "external_program_id": "EP1",
                "title": "Jeopardy!",
                "start_ts": time.time() + 10 * 86400,
                "end_ts": time.time() + 10 * 86400 + 1800,
            }
        ]
    )
    assert hdhomerun_client.resolve_account_tier() == "unknown"


def test_tuner_transcode_url_appends_profile_query():
    url = hdhomerun_client.tuner_transcode_url(TUNER_SETTINGS, "7.1", "mobile")

    assert url == "http://hdhr.local:5004/auto/v7.1?transcode=mobile"
    assert hdhomerun_client.raw_stream_url(TUNER_SETTINGS, "7.1") in url


@respx.mock
async def test_probe_tuner_transcode_support_true_for_extend_model_number():
    cache.delete("tuner_transcode_support:hdhr.local")
    respx.get("http://hdhr.local:80/discover.json").mock(
        return_value=httpx.Response(200, json={**DISCOVER_RESPONSE, "ModelNumber": "HDTC-2US"})
    )

    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is True


@respx.mock
async def test_probe_tuner_transcode_support_false_for_non_extend_model_number():
    cache.delete("tuner_transcode_support:hdhr.local")
    respx.get("http://hdhr.local:80/discover.json").mock(
        return_value=httpx.Response(200, json={**DISCOVER_RESPONSE, "ModelNumber": "HDFX-4K"})
    )

    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is False


@respx.mock
async def test_probe_tuner_transcode_support_false_when_discover_unreachable():
    cache.delete("tuner_transcode_support:hdhr.local")
    respx.get("http://hdhr.local:80/discover.json").mock(return_value=httpx.Response(500))

    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is False


@respx.mock
async def test_probe_tuner_transcode_support_caches_positive_result():
    cache.delete("tuner_transcode_support:hdhr.local")
    route = respx.get("http://hdhr.local:80/discover.json").mock(
        return_value=httpx.Response(200, json={**DISCOVER_RESPONSE, "ModelNumber": "HDTC-2US"})
    )

    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is True
    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is True
    # Second call must be served from cache, not a second discover.json fetch.
    assert route.call_count == 1


def test_record_tuner_transcode_failure_caches_negative_result():
    cache.delete("tuner_transcode_support:hdhr.local")
    hdhomerun_client.record_tuner_transcode_failure(TUNER_SETTINGS)

    assert cache.get("tuner_transcode_support:hdhr.local") is False


@respx.mock
async def test_record_tuner_transcode_failure_overrides_cached_probe():
    cache.delete("tuner_transcode_support:hdhr.local")
    respx.get("http://hdhr.local:80/discover.json").mock(
        return_value=httpx.Response(200, json={**DISCOVER_RESPONSE, "ModelNumber": "HDTC-2US"})
    )
    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is True

    hdhomerun_client.record_tuner_transcode_failure(TUNER_SETTINGS)

    assert await hdhomerun_client.probe_tuner_transcode_support(TUNER_SETTINGS) is False


def test_recording_ids_are_unique_when_program_id_repeats():
    # Same episode recorded twice: same ProgramID, different files.
    first = {"ProgramID": "EP0001", "CmdURL": "http://dvr.local/recorded/cmd?id=aaa1", "Filename": "Show/a.mpg"}
    second = {"ProgramID": "EP0001", "CmdURL": "http://dvr.local/recorded/cmd?id=bbb2", "Filename": "Show/b.mpg"}

    assert recordings._recording_dict(first)["recording_id"] == "aaa1"
    assert recordings._recording_dict(second)["recording_id"] == "bbb2"


def test_recording_id_fallback_order():
    rid = recordings._recording_id
    assert rid({"RecordingID": "r1", "CmdURL": "http://x/cmd?id=c1", "ProgramID": "p1"}) == "r1"
    assert rid({"CmdURL": "http://x/cmd?id=c1", "Filename": "a.mpg", "ProgramID": "p1"}) == "c1"

    by_file = rid({"CmdURL": "http://x/cmd", "Filename": "Show/a.mpg", "ProgramID": "p1"})
    assert by_file.startswith("f-") and "/" not in by_file
    assert by_file != rid({"Filename": "Show/b.mpg", "ProgramID": "p1"})

    assert rid({"ProgramID": "p1"}) == "p1"
    assert rid({}) is None


def test_play_url_fallback_still_uses_program_id():
    rec = recordings._recording_dict({"ProgramID": "EP0001", "Filename": "Show/a.mpg"})
    assert rec["play_url"] == "/recorded/EP0001"
