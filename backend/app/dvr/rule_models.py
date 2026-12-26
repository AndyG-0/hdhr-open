"""What a caller may ask of a recording rule."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.app_settings import MAX_PADDING_SECONDS

Padding = Annotated[int, Field(ge=0, le=MAX_PADDING_SECONDS)]
ShortText = Annotated[str, Field(max_length=300)]


class RecordingRuleCreateRequest(BaseModel):
    series_id: ShortText | None = None
    date_time: int | None = None
    channel: ShortText | None = None
    recent_only: bool | None = None
    start_padding: Padding | None = None
    end_padding: Padding | None = None
    max_episodes_to_keep: int | None = Field(default=None, ge=1)
    # "default" (or unset) follows the configured server priority.
    server: Literal["builtin", "hdhomerun", "default"] | None = None
    # Builtin-DVR-only: a caller-supplied title (bypasses guide lookup, so a
    # rule can be created with no backing airing yet), an alternate title
    # match mode, and an inclusion keyword filter checked against episode
    # description/subtitle/category. Not supported by the official
    # HDHomeRun DVR API.
    title: ShortText | None = None
    title_match_mode: Literal["exact", "contains"] | None = None
    keyword_query: str | None = Field(default=None, max_length=1000)
    # 'default' (follow the global comskip_mode setting), 'always', or
    # 'never' — see app.dvr.builtin.comskip.resolve_comskip_enabled.
    comskip_override: Literal["default", "always", "never"] | None = None
    # Whether comskip's commercials are then cut out for good: 'default'
    # follows commercial_cut_mode — see
    # app.dvr.media.commercial_cut.resolve_commercial_cut_enabled.
    commercial_cut_override: Literal["default", "always", "never"] | None = None
