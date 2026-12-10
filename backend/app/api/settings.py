from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.async_utils import run_in_background
from app.auth import get_current_admin
from app.config import (
    APP_SETTINGS_KEYS,
    BOOLEAN_APP_SETTINGS_KEYS,
    SECRET_APP_SETTINGS_KEYS,
    effective_settings,
    is_on,
    resolve_default_padding_seconds,
)
from app.dvr.builtin.sports_autorecord import sync_sports_autorecord
from app.dvr.rule_models import MAX_PADDING_SECONDS
from app.integrations import hdhomerun_series_watch
from app.storage.db import save_app_settings

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(get_current_admin)])


def _switch(value: Any) -> Any:
    """A JSON boolean, or any of the strings that mean one, as "true"/"false".
    null and "" pass through: both reset the setting to its default."""
    if value is None or value == "":
        return value
    if is_on(value):
        return "true"
    if str(value).strip().lower() in ("false", "0", "no", "off"):
        return "false"
    raise ValueError("must be true or false")


Switch = Annotated[str | None, BeforeValidator(_switch, json_schema_input_type=bool | str | None)]


def _seconds(value: Any) -> Any:
    """A whole number of seconds (JSON number or numeric string), stored as a
    string like the other settings. null and "" both reset to the default."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("must be a whole number of seconds")
    try:
        return int(str(value).strip())
    except ValueError as exc:
        raise ValueError("must be a whole number of seconds") from exc


PaddingSeconds = Annotated[
    Annotated[int, Field(ge=0, le=MAX_PADDING_SECONDS)] | None,
    BeforeValidator(_seconds, json_schema_input_type=int | str | None),
]


class UpdateSettingsRequest(BaseModel):
    # `extra="forbid"` doubles as the allow-list: a key outside APP_SETTINGS_KEYS
    # is rejected with a 422 instead of being silently persisted.
    model_config = ConfigDict(extra="forbid")

    timezone: str | None = None
    allow_self_signup: Switch = None
    guide_provider_priority: str | None = None
    dvr_server_priority: str | None = None
    sports_extension_enabled: Switch = None
    sports_extension_max_minutes: str | None = None
    comskip_mode: str | None = None
    discovery_enabled: Switch = None
    poster_backfill_enabled: Switch = None
    sports_autorecord_enabled: Switch = None
    sports_autorecord_top25_enabled: Switch = None
    hdhomerun_free_series_workaround_enabled: Switch = None
    default_start_padding_seconds: PaddingSeconds = None
    default_end_padding_seconds: PaddingSeconds = None


assert set(UpdateSettingsRequest.model_fields) == set(APP_SETTINGS_KEYS), (
    "UpdateSettingsRequest fields must mirror APP_SETTINGS_KEYS exactly"
)


def _public_shape(current: dict[str, Any]) -> dict[str, Any]:
    # Secrets are write-only: callers get a boolean "is it set", never the
    # raw value, so the key can't leak back out over the API.
    return {
        "timezone": current["timezone"],
        "guide_provider_priority": current.get("guide_provider_priority", "xmltv,schedules_direct,hdhomerun_cloud"),
        "dvr_server_priority": current.get("dvr_server_priority", "builtin,hdhomerun"),
        "sports_extension_max_minutes": current.get("sports_extension_max_minutes", "240"),
        "comskip_mode": current.get("comskip_mode", "all"),
        **dict(
            zip(
                ("default_start_padding_seconds", "default_end_padding_seconds"),
                resolve_default_padding_seconds(),
                strict=True,
            )
        ),
        **{key: is_on(current[key]) for key in BOOLEAN_APP_SETTINGS_KEYS},
        **{f"has_{key}": bool(current.get(key)) for key in SECRET_APP_SETTINGS_KEYS},
    }


@router.get("")
async def get_settings():
    return _public_shape(effective_settings())


@router.patch("")
async def update_settings(payload: UpdateSettingsRequest):
    # An empty string means "clear this key"; `save_app_settings` deletes
    # the override for any key mapped to None, falling back to the .env
    # default (or unset) on the next read. `exclude_unset` keeps this a
    # partial update — a key the client never sent stays untouched.
    overrides = {
        key: (None if value == "" else str(value) if isinstance(value, int) else value)
        for key, value in payload.model_dump(exclude_unset=True).items()
    }
    await asyncio.to_thread(save_app_settings, overrides)
    if "hdhomerun_free_series_workaround_enabled" in overrides:
        # Turning it off withdraws what it has pending; on resumes right away.
        run_in_background(hdhomerun_series_watch.sync_series_watches())
    if "sports_autorecord_top25_enabled" in overrides:
        # Turning it off withdraws the games it scheduled.
        run_in_background(sync_sports_autorecord())
    return _public_shape(effective_settings())
