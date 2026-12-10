"""Household default padding is applied to new rules that don't set their own."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import dvr_rules
from app.dvr.rule_models import RecordingRuleCreateRequest
from app.integrations import hdhomerun_client
from app.storage import db


def _set_defaults(start: int, end: int) -> None:
    db.save_app_settings({"default_start_padding_seconds": str(start), "default_end_padding_seconds": str(end)})


async def _create(monkeypatch, **fields):
    monkeypatch.setattr(dvr_rules, "get_hdhomerun_settings_or_empty", AsyncMock(return_value={}))
    monkeypatch.setattr(dvr_rules, "resolve_dvr_server_priority", lambda: ("builtin", "hdhomerun"))
    monkeypatch.setattr("app.dvr.rule_engine.run_in_background", lambda coro: coro.close())
    await dvr_rules.create_recording_rule(RecordingRuleCreateRequest(**fields))
    (rule,) = db.list_recording_rules()
    return rule


async def test_unset_padding_takes_household_default(tmp_db, monkeypatch):
    _set_defaults(30, 120)

    rule = await _create(monkeypatch, title="Jeopardy!", channel="4.1")

    assert rule["start_padding_seconds"] == 30
    assert rule["end_padding_seconds"] == 120


async def test_explicit_padding_including_zero_is_kept(tmp_db, monkeypatch):
    _set_defaults(30, 120)

    rule = await _create(monkeypatch, title="Jeopardy!", channel="4.1", start_padding=0, end_padding=300)

    assert rule["start_padding_seconds"] == 0
    assert rule["end_padding_seconds"] == 300


async def test_no_default_configured_keeps_zero(tmp_db, monkeypatch):
    rule = await _create(monkeypatch, title="Jeopardy!", channel="4.1")

    assert rule["start_padding_seconds"] == 0
    assert rule["end_padding_seconds"] == 0


async def test_official_dvr_receives_default_padding(tmp_db, monkeypatch):
    _set_defaults(60, 180)
    mock_add = AsyncMock(return_value=[])
    monkeypatch.setattr(hdhomerun_client, "add_recording_rule", mock_add)
    monkeypatch.setattr(dvr_rules, "get_hdhomerun_settings_or_empty", AsyncMock(return_value={"dvr_host": "dvr.local"}))
    monkeypatch.setattr(dvr_rules, "resolve_dvr_server_priority", lambda: ("hdhomerun", "builtin"))
    monkeypatch.setattr(dvr_rules, "list_recording_rules", AsyncMock(return_value=[]))

    await dvr_rules.create_recording_rule(
        RecordingRuleCreateRequest(series_id="SH123", channel="4.1", date_time=1725465600)
    )

    rule_data = mock_add.call_args.args[1]
    assert rule_data["start_padding"] == 60
    assert rule_data["end_padding"] == 180


def test_defaults_endpoint_reports_configured_values(tmp_db):
    _set_defaults(45, 90)
    app = FastAPI()
    app.include_router(dvr_rules.router)

    response = TestClient(app).get("/recording-rules/defaults")

    assert response.status_code == 200
    assert response.json() == {"start_padding_seconds": 45, "end_padding_seconds": 90}
