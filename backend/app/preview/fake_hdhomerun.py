"""A stand-in HDHomeRun tuner and XMLTV guide feed for preview copies of the app.

    python -m app.preview.fake_hdhomerun

Serves, on API_PORT (default 8080), the parts of the tuner's HTTP API this app reads (`discover.json`,
`lineup.json`, `lineup_status.json`, `status.json`) plus `/xmltv.xml`, a guide for the fake channels that is
generated around the current time, so it never goes stale. On port 5004 (fixed by the HDHomeRun API, as in
`raw_stream_url`) it streams `/auto/v<channel>` as MPEG-TS: an ffmpeg test pattern and tone, at most
TUNER_COUNT at once, and 503 when every "tuner" is busy, as the real device answers.

Standard library plus the ffmpeg binary the backend image already ships. Every name, channel and programme is
made up.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from xml.sax.saxutils import escape, quoteattr

logger = logging.getLogger("fake-hdhomerun")

API_PORT = int(os.environ.get("FAKE_HDHOMERUN_API_PORT", "8080"))
STREAM_PORT = 5004
TUNER_COUNT = 2
DEVICE_ID = "1050FAKE"
# What the app should use as `tuner_host`: the compose service name.
PUBLIC_HOST = os.environ.get("FAKE_HDHOMERUN_HOST", "fake-hdhomerun")

CHANNELS: list[dict[str, Any]] = [
    {"GuideNumber": "2.1", "GuideName": "KDMO-HD", "HD": 1, "Affiliate": "DMO"},
    {"GuideNumber": "2.2", "GuideName": "KDMO-RT", "HD": 0},
    {"GuideNumber": "5.1", "GuideName": "KFAK", "HD": 1, "Affiliate": "FAK"},
    {"GuideNumber": "7.1", "GuideName": "KPRV-HD", "HD": 1, "Affiliate": "PRV"},
    {"GuideNumber": "9.1", "GuideName": "KSPT", "HD": 1},
]

# (title, minutes, category, description) per channel, repeated through the day.
SCHEDULE: dict[str, list[tuple[str, int, str, str]]] = {
    "2.1": [
        ("Morning Desk", 60, "News", "Local headlines, traffic and weather."),
        ("The Clockmakers", 30, "Series", "A family workshop takes on a stubborn grandfather clock."),
        ("Garden Plot", 30, "Series", "Raised beds and what to plant before the frost."),
        ("Harbor Lights", 60, "Series", "The lighthouse keeper's daughter finds an old logbook."),
    ],
    "2.2": [
        ("Classic Theatre", 120, "Movie", "A drawing-room mystery from a studio that never existed."),
        ("Retro Quiz", 30, "Series", "Contestants answer questions about decades past."),
    ],
    "5.1": [
        ("Kitchen Table", 30, "Series", "One pan, five ingredients, twenty minutes."),
        ("Wild Coast", 60, "Documentary", "Tide pools, sea lions and the creatures between them."),
        ("Evening Report", 30, "News", "The day's stories, in half an hour."),
    ],
    "7.1": [
        ("Night Shift", 60, "Series", "Paramedics on the late watch."),
        ("Comedy Hour", 60, "Series", "Stand-up from a club that only exists in previews."),
        ("Space Notes", 30, "Documentary", "What the probes found this week."),
    ],
    "9.1": [
        ("Fakeville Rovers vs. Demo United", 120, "Sports", "League match, live from Preview Park."),
        ("Scoreboard", 30, "Sports", "Highlights and results."),
    ],
}

_STREAM_PATH = re.compile(r"^/auto/v([0-9]+(?:\.[0-9]+)?)$")
_active_streams: dict[int, str] = {}  # id(handler) -> channel
_lock = threading.Lock()


def lineup() -> list[dict[str, Any]]:
    return [{**c, "URL": f"http://{PUBLIC_HOST}:{STREAM_PORT}/auto/v{c['GuideNumber']}"} for c in CHANNELS]


def discover() -> dict[str, Any]:
    base = f"http://{PUBLIC_HOST}:{API_PORT}"
    return {
        "FriendlyName": "HDHomeRun (preview stand-in)",
        "ModelNumber": "HDHR5-4US",
        "FirmwareName": "hdhomerun5_atsc",
        "FirmwareVersion": "20250101",
        "DeviceID": DEVICE_ID,
        "DeviceAuth": "preview-stand-in-not-a-real-device",
        "TunerCount": TUNER_COUNT,
        "BaseURL": base,
        "LineupURL": f"{base}/lineup.json",
    }


def status() -> list[dict[str, Any]]:
    with _lock:
        busy = list(_active_streams.values())
    out: list[dict[str, Any]] = []
    for i in range(TUNER_COUNT):
        entry: dict[str, Any] = {"Resource": f"tuner{i}"}
        if i < len(busy):
            name = next((c["GuideName"] for c in CHANNELS if c["GuideNumber"] == busy[i]), busy[i])
            entry.update(
                VctNumber=busy[i],
                VctName=name,
                TargetIP="127.0.0.1",
                SignalStrengthPercent=92,
                SignalQualityPercent=100,
                SymbolQualityPercent=100,
            )
        out.append(entry)
    return out


def _xmltv_time(t: datetime) -> str:
    return t.strftime("%Y%m%d%H%M%S +0000")


def xmltv(now: datetime | None = None, hours_back: int = 3, hours_ahead: int = 72) -> str:
    """A guide for CHANNELS from `hours_back` before `now` to `hours_ahead` after it. Deterministic: the same
    hour of the same day always has the same programme, so screenshots and tests can rely on it."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = now - timedelta(hours=hours_back), now + timedelta(hours=hours_ahead)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="hdhr-open preview stand-in">']
    for c in CHANNELS:
        lines.append(
            f"  <channel id={quoteattr(c['GuideNumber'])}>"
            f"<display-name>{escape(c['GuideNumber'])}</display-name>"
            f"<display-name>{escape(c['GuideName'])}</display-name></channel>"
        )
    for c in CHANNELS:
        shows = SCHEDULE[c["GuideNumber"]]
        t = day0 - timedelta(days=1)
        i = 0
        while t < end:
            title, minutes, category, desc = shows[i % len(shows)]
            stop = t + timedelta(minutes=minutes)
            if stop > start:
                episode = (t - day0).days % 20 + 1  # one new episode a day, season 1, 1-20
                ep_xml = (
                    f'<episode-num system="xmltv_ns">0.{episode - 1}.</episode-num>'
                    if category not in ("Movie", "Sports", "News")
                    else ""
                )
                lines.append(
                    f'  <programme start="{_xmltv_time(t)}" stop="{_xmltv_time(stop)}" '
                    f"channel={quoteattr(c['GuideNumber'])}><title>{escape(title)}</title>"
                    f"<desc>{escape(desc)}</desc><category>{escape(category)}</category>{ep_xml}</programme>"
                )
            t, i = stop, i + 1
    lines.append("</tv>")
    return "\n".join(lines) + "\n"


def ffmpeg_cmd() -> list[str]:
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-re",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=640x360:rate=30",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000",
        "-t",
        "14400",
        "-c:v",
        "mpeg2video",
        "-b:v",
        "1500k",
        "-c:a",
        "mp2",
        "-b:a",
        "128k",
        "-f",
        "mpegts",
        "pipe:1",
    ]


class _Handler(BaseHTTPRequestHandler):
    server_version = "HDHomeRun/1.0"
    streams = False  # the API port; _StreamHandler serves port 5004

    def log_message(self, fmt: str, *args: Any) -> None:
        logger.info("%s %s", self.address_string(), fmt % args)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        path = self.path.split("?", 1)[0]
        if self.streams:
            self._stream(path)
            return
        routes = {
            "/discover.json": discover,
            "/lineup.json": lineup,
            "/status.json": status,
            "/lineup_status.json": lambda: {
                "ScanInProgress": 0,
                "ScanPossible": 1,
                "Source": "Antenna",
                "SourceList": ["Antenna"],
            },
        }
        if path in routes:
            self._send(200, json.dumps(routes[path]()).encode(), "application/json")
        elif path == "/xmltv.xml":
            self._send(200, xmltv().encode(), "application/xml")
        else:
            self._send(404, b"not found\n", "text/plain")

    def _stream(self, path: str) -> None:
        m = _STREAM_PATH.match(path)
        if not m or not any(c["GuideNumber"] == m.group(1) for c in CHANNELS):
            self._send(404, b"Unknown Channel\n", "text/plain")
            return
        with _lock:
            if len(_active_streams) >= TUNER_COUNT:
                busy = True
            else:
                busy = False
                _active_streams[id(self)] = m.group(1)
        if busy:
            self._send(503, b"All Tuners In Use\n", "text/plain")
            return
        proc = subprocess.Popen(ffmpeg_cmd(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # noqa: S603
        try:
            self.send_response(200)
            self.send_header("Content-Type", "video/mpeg")
            self.end_headers()
            assert proc.stdout is not None
            while chunk := proc.stdout.read(188 * 64):
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client stopped watching
        finally:
            proc.kill()
            proc.wait()
            with _lock:
                _active_streams.pop(id(self), None)


class _StreamHandler(_Handler):
    streams = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    servers = [
        ThreadingHTTPServer(("0.0.0.0", port), handler)  # noqa: S104
        for port, handler in ((API_PORT, _Handler), (STREAM_PORT, _StreamHandler))
    ]
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    logger.info("fake HDHomeRun: API on :%d, streams on :%d, %d channels", API_PORT, STREAM_PORT, len(CHANNELS))
    servers[0].serve_forever()


if __name__ == "__main__":
    main()
