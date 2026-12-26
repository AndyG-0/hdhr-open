from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, BeforeValidator, ConfigDict, create_model

from app.app_settings import APP_SETTINGS, AppSetting, is_on, parse, validate
from app.async_utils import run_in_background
from app.auth import get_current_admin
from app.config import SECRET_APP_SETTINGS_KEYS, commercial_cut_mode_in, effective_settings
from app.dvr.builtin.sports_autorecord import sync_sports_autorecord
from app.integrations import hdhomerun_series_watch
from app.storage.db import save_app_settings

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(get_current_admin)])

_JSON_INPUT_TYPES: dict[str, Any] = {"bool": bool | str | None, "int": int | str | None}


def _field(setting: AppSetting) -> Any:
    """`setting`'s request field: validated to its stored string, or None to clear it."""

    def check(value: Any) -> str | None:
        return validate(setting, value)

    input_type = _JSON_INPUT_TYPES.get(setting.kind, str | None)
    return (Annotated[str | None, BeforeValidator(check, json_schema_input_type=input_type)], None)


# Partial update of APP_SETTINGS: a key left out stays as it is; null or ""
# clears the override. `extra="forbid"` doubles as the allow-list: any other
# key is rejected with a 422 instead of being silently persisted.
if TYPE_CHECKING:
    UpdateSettingsRequest = BaseModel
else:
    UpdateSettingsRequest = create_model(
        "UpdateSettingsRequest",
        __config__=ConfigDict(extra="forbid"),
        **{setting.key: _field(setting) for setting in APP_SETTINGS},
    )


def _public_value(setting: AppSetting, raw: Any) -> Any:
    value = parse(setting, raw)
    if isinstance(value, tuple):
        return ",".join(value)
    if setting.api_as_string:
        return str(value)
    return value


def _public_shape(current: dict[str, Any]) -> dict[str, Any]:
    # Every value as the app reads it, so an unusable stored value shows as
    # the fallback actually in effect. Secrets are write-only: callers get a
    # boolean "is it set", never the raw value, so the key can't leak back out.
    return {
        **{setting.key: _public_value(setting, current[setting.key]) for setting in APP_SETTINGS},
        "commercial_cut_mode": commercial_cut_mode_in(current),
        **{f"has_{key}": bool(current.get(key)) for key in SECRET_APP_SETTINGS_KEYS},
    }


def _check_commercial_cut(overrides: dict[str, Any]) -> None:
    """Automatic removal can only be on while its risk is acknowledged."""
    merged = {**effective_settings(), **overrides}
    mode = merged.get("commercial_cut_mode") or "none"
    if mode != "none" and not is_on(merged.get("commercial_cut_risk_acknowledged") or "false"):
        raise HTTPException(
            status_code=400, detail="Acknowledge the risk before turning on automatic commercial removal"
        )


@router.get("")
async def get_settings():
    return _public_shape(effective_settings())


@router.patch("")
async def update_settings(payload: UpdateSettingsRequest):
    # Each value is already its stored string, or None to clear the key:
    # `save_app_settings` deletes the override for a key mapped to None,
    # falling back to the .env default on the next read. `exclude_unset` keeps
    # this a partial update — a key the client never sent stays untouched.
    overrides: dict[str, str | None] = payload.model_dump(exclude_unset=True)
    _check_commercial_cut(overrides)
    await asyncio.to_thread(save_app_settings, overrides)
    if "hdhomerun_free_series_workaround_enabled" in overrides:
        # Turning it off withdraws what it has pending; on resumes right away.
        run_in_background(hdhomerun_series_watch.sync_series_watches())
    if "sports_autorecord_top25_enabled" in overrides:
        # Turning it off withdraws the games it scheduled.
        run_in_background(sync_sports_autorecord())
    return _public_shape(effective_settings())
