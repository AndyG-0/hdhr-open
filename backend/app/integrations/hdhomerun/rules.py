"""Recording rules on the official HDHomeRun DVR."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import USER_AGENT
from app.integrations.hdhomerun.base import (
    HDHomeRunError,
    _dvr_base_url,
    _get_json,
    _on_dvr_host,
    is_dvr_configured,
    is_tuner_configured,
)
from app.integrations.hdhomerun.tuner import fetch_discover

logger = logging.getLogger(__name__)

_RULES_URL = "https://api.hdhomerun.com/api/recording_rules"


async def fetch_dvr_recording_rules(settings: dict[str, Any], *, strict: bool = False) -> list[dict[str, Any]]:
    """Recording rules on the official DVR engine. With `strict`, raises
    HDHomeRunError when no source answered, instead of returning an empty list
    that reads the same as "there are no rules"."""
    answered = False
    if is_tuner_configured(settings):
        try:
            discover = await fetch_discover(settings)
            device_auth = discover.get("DeviceAuth")
            if device_auth:
                async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
                    resp = await client.get(_RULES_URL, params={"DeviceAuth": device_auth})
                if resp.status_code < 400:
                    res = resp.json()
                    if isinstance(res, list):
                        return res
                    # An account with no rules at all gets a JSON null.
                    answered = res is None
        except Exception as exc:
            logger.warning("Could not fetch cloud recording rules: %s", exc)

    if is_dvr_configured(settings):
        try:
            data = await _get_json(f"{_dvr_base_url(settings)}/recording_rules.json")
            if isinstance(data, list):
                return data
        except HDHomeRunError as exc:
            logger.warning("Could not fetch local DVR recording rules: %s", exc)

    if strict and not answered:
        raise HDHomeRunError("Could not fetch recording rules from the HDHomeRun DVR")
    return []


async def trigger_dvr_sync(settings: dict[str, Any]) -> None:
    """Notify local DVR storage to recompute recording tasks after a rule change."""
    if not is_dvr_configured(settings):
        return
    try:
        discover = await _get_json(f"{_dvr_base_url(settings)}/discover.json")
        storage_url = discover.get("StorageURL")
        if storage_url:
            async with httpx.AsyncClient(timeout=5, headers={"User-Agent": USER_AGENT}) as client:
                await client.get(_on_dvr_host(settings, storage_url))
    except (HDHomeRunError, httpx.HTTPError) as exc:
        logger.warning("Could not send sync trigger to DVR StorageURL: %s", exc)


def _rules_or_raise(rules: Any) -> list[dict[str, Any]]:
    """The recording_rules API always documents a JSON array as its success shape.

    A rejected request (e.g. no active HDHomeRun DVR subscription) still comes
    back as HTTP 200, but with an object/error body instead of a list — silently
    treating that as "zero rules" would report success for a rule that was never
    actually created, leaving nothing for the DVR engine to ever record.
    """
    if isinstance(rules, list):
        return rules
    message = None
    if isinstance(rules, dict):
        message = rules.get("error") or rules.get("Error") or rules.get("ErrorMessage")
    raise HDHomeRunError(message or f"HDHomeRun rejected the recording rule request: {rules!r}")


def _extract_http_error(response: httpx.Response, action: str) -> str:
    detail = ""
    try:
        body = response.json()
        if isinstance(body, dict):
            detail = body.get("error") or body.get("Error") or body.get("ErrorMessage") or ""
        elif isinstance(body, str):
            detail = body
    except Exception:
        pass
    if not detail:
        detail = response.text.strip()
    return f"{action} failed (HTTP {response.status_code})" + (f": {detail}" if detail else "")


async def add_recording_rule(settings: dict[str, Any], rule_data: dict[str, Any]) -> list[dict[str, Any]]:
    if not is_tuner_configured(settings):
        raise HDHomeRunError("Tuner is not configured")

    discover = await fetch_discover(settings)
    device_auth = discover.get("DeviceAuth")
    if not device_auth:
        raise HDHomeRunError("No DeviceAuth token available from tuner discovery")

    series_id = rule_data.get("series_id")
    if not series_id or series_id == "auto":
        raise HDHomeRunError("HDHomeRun DVR requires a valid SiliconDust SeriesID")

    post_data: dict[str, Any] = {
        "DeviceAuth": device_auth,
        "Cmd": "add",
        "SeriesID": series_id,
    }

    dt = rule_data.get("date_time")
    if dt is not None:
        post_data["DateTimeOnly"] = int(dt)

    if "channel" in rule_data and rule_data["channel"]:
        raw_channel = str(rule_data["channel"]).strip()
        if dt is not None and "|" in raw_channel:
            raw_channel = raw_channel.split("|")[0].strip()
        post_data["ChannelOnly"] = raw_channel
    elif dt is not None:
        raise HDHomeRunError("HDHomeRun DVR requires a channel for single-airing recording rules")

    if "recent_only" in rule_data and rule_data["recent_only"] is not None:
        post_data["RecentOnly"] = 1 if rule_data["recent_only"] else 0
    if "start_padding" in rule_data and rule_data["start_padding"] is not None:
        post_data["StartPadding"] = rule_data["start_padding"]
    if "end_padding" in rule_data and rule_data["end_padding"] is not None:
        post_data["EndPadding"] = rule_data["end_padding"]

    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.post(_RULES_URL, data=post_data)
        if response.status_code >= 400:
            err_msg = _extract_http_error(response, "Add recording rule")
            logger.warning(
                "HDHomeRun rules API error: %s (params: %s)",
                err_msg,
                {k: v for k, v in post_data.items() if k != "DeviceAuth"},
            )
            raise HDHomeRunError(err_msg)
        rules = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HDHomeRunError(f"Could not post recording rule: {exc}") from exc

    rules = _rules_or_raise(rules)
    logger.info(
        "HDHomeRun recording rule created (params: %s)",
        {k: v for k, v in post_data.items() if k != "DeviceAuth"},
    )
    await trigger_dvr_sync(settings)
    return rules


async def delete_recording_rule(settings: dict[str, Any], rule_id: str) -> list[dict[str, Any]]:
    if not is_tuner_configured(settings):
        raise HDHomeRunError("Tuner is not configured")

    discover = await fetch_discover(settings)
    device_auth = discover.get("DeviceAuth")
    if not device_auth:
        raise HDHomeRunError("No DeviceAuth token available from tuner discovery")

    post_data = {
        "DeviceAuth": device_auth,
        "Cmd": "delete",
        "RecordingRuleID": rule_id,
    }

    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.post(_RULES_URL, data=post_data)
        if response.status_code >= 400:
            err_msg = _extract_http_error(response, "Delete recording rule")
            logger.warning("HDHomeRun rules API error: %s", err_msg)
            raise HDHomeRunError(err_msg)
        rules = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HDHomeRunError(f"Could not delete recording rule: {exc}") from exc

    rules = _rules_or_raise(rules)
    await trigger_dvr_sync(settings)
    return rules


async def update_recording_rule(
    settings: dict[str, Any], rule_id: str, rule_data: dict[str, Any]
) -> list[dict[str, Any]]:
    if not is_tuner_configured(settings):
        raise HDHomeRunError("Tuner is not configured")

    discover = await fetch_discover(settings)
    device_auth = discover.get("DeviceAuth")
    if not device_auth:
        raise HDHomeRunError("No DeviceAuth token available from tuner discovery")

    post_data: dict[str, Any] = {
        "DeviceAuth": device_auth,
        "Cmd": "change",
        "RecordingRuleID": rule_id,
    }

    if "channel" in rule_data:
        post_data["ChannelOnly"] = rule_data["channel"] or ""
    if "recent_only" in rule_data and rule_data["recent_only"] is not None:
        post_data["RecentOnly"] = 1 if rule_data["recent_only"] else 0
    if "start_padding" in rule_data and rule_data["start_padding"] is not None:
        post_data["StartPadding"] = rule_data["start_padding"]
    if "end_padding" in rule_data and rule_data["end_padding"] is not None:
        post_data["EndPadding"] = rule_data["end_padding"]

    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.post(_RULES_URL, data=post_data)
        if response.status_code >= 400:
            err_msg = _extract_http_error(response, "Update recording rule")
            logger.warning("HDHomeRun rules API error: %s", err_msg)
            raise HDHomeRunError(err_msg)
        rules = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HDHomeRunError(f"Could not update recording rule: {exc}") from exc

    rules = _rules_or_raise(rules)
    await trigger_dvr_sync(settings)
    return rules
