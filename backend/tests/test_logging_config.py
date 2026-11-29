from __future__ import annotations

import logging

import pytest

from app import logging_config
from app.logging_config import RequestIdFilter, request_id_ctx


def test_request_id_filter_defaults_to_placeholder_outside_a_request():
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "msg", (), None)

    assert RequestIdFilter().filter(record) is True
    assert record.request_id == "-"


def test_request_id_filter_tags_record_with_the_current_context_value():
    token = request_id_ctx.set("abc123")
    try:
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "msg", (), None)
        RequestIdFilter().filter(record)
        assert record.request_id == "abc123"
    finally:
        request_id_ctx.reset(token)


def test_request_urls_are_not_logged(monkeypatch, tmp_path):
    """Gemini and TMDB take their API key in the query string, and httpx logs
    every request URL at INFO."""
    import httpx

    monkeypatch.setattr(logging_config, "LOG_DIR", tmp_path)
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        logging_config.configure_logging()
        transport = httpx.MockTransport(lambda _request: httpx.Response(200))
        with httpx.Client(transport=transport) as client:
            client.get("https://api.example/x", params={"key": "s3cret"})
        assert "s3cret" not in (tmp_path / "backend.log").read_text()
    finally:
        for handler in root.handlers:
            if handler not in saved[0]:
                handler.close()
        root.handlers, root.level = saved[0], saved[1]


@pytest.mark.parametrize(
    ("path", "logged"),
    [
        ("/api/hls/sess/tok123/playlist.m3u8", "/api/hls/sess/[redacted]/playlist.m3u8"),
        ("/api/hls/sess/tok123/segment00000.ts?x=1", "/api/hls/sess/[redacted]/segment00000.ts?x=1"),
        ("/api/hls/sess/tok123/heartbeat", "/api/hls/sess/[redacted]/heartbeat"),
        ("/api/hls/sess/playlist.m3u8", "/api/hls/sess/playlist.m3u8"),
        ("/api/hls/sess/playlist.m3u8?a=/b", "/api/hls/sess/playlist.m3u8?a=/b"),
        ("/api/guide", "/api/guide"),
    ],
)
def test_redact_path(path, logged):
    assert logging_config.redact_path(path) == logged


def test_uvicorn_access_log_leaves_out_cast_tokens(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(logging_config, "LOG_DIR", tmp_path)
    access = logging.getLogger("uvicorn.access")
    root = logging.getLogger()
    saved = root.handlers[:], root.level, access.filters[:]
    try:
        logging_config.configure_logging()
        logging_config.configure_logging()
        with caplog.at_level("INFO", logger="uvicorn.access"):
            access.info(
                '%s - "%s %s HTTP/%s" %d', "10.0.0.1:5", "GET", "/api/hls/sess/tok123/playlist.m3u8", "1.1", 200
            )
        logged = (tmp_path / "backend.log").read_text()
        assert "/api/hls/sess/[redacted]/playlist.m3u8" in logged
        assert "tok123" not in logged
    finally:
        for handler in root.handlers:
            if handler not in saved[0]:
                handler.close()
        root.handlers, root.level, access.filters = saved[0], saved[1], saved[2]
