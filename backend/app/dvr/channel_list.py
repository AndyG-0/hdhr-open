"""A rule's channel may name several, as "4.1|7.1" (SiliconDust's ChannelOnly format)."""

from __future__ import annotations


def split_channels(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split("|") if part.strip()]
