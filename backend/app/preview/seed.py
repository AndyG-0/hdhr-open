"""Set up a preview copy of the app, so it opens ready to use instead of on the setup wizard.

    uv run --no-sync python -m app.preview.seed

claude-queue runs this once per fresh data volume, after the stack is healthy (`seed` in .preview/preview.toml).
It refuses to run anywhere `PREVIEW_PROFILE` isn't set, so it can't touch a real install.

- `demo`: everything is fake. The admin has a fixed PIN, the tuner is the `fake-hdhomerun` service, and the guide
  is its generated XMLTV feed. TMDB and the AI assistant stay off.
- `live`: the same admin, plus whatever preview-only values the server provides as files in /run/secrets/:
  `HDHR_TUNER_HOST` (the real tuner; without it, the fake one), `TMDB_API_KEY`, and `AI_API_KEY` with the
  optional `AI_PROVIDER` and `AI_MODEL`. Missing ones are skipped. Values are never printed.

Safe to run again: it only creates what's missing and overwrites the settings it owns.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.api.network_settings import KNOWN_INTEGRATION_TYPES
from app.auth import hash_pin
from app.guide import service, xmltv
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun.base import HDHomeRunError
from app.preview import fake_hdhomerun
from app.storage import db

PROFILES = ("demo", "live")
ADMIN_NAME = "Preview Admin"
# Fixed on purpose: previews hold fake data (or preview-only keys) and are reachable on the LAN/VPN only. Shown
# in the preview's PR comment (`login` in .preview/preview.toml); keep the two in step.
ADMIN_PIN = "1234"
FAKE_TUNER = {"tuner_host": fake_hdhomerun.PUBLIC_HOST, "tuner_port": fake_hdhomerun.API_PORT}
FAKE_GUIDE_URL = f"http://{fake_hdhomerun.PUBLIC_HOST}:{fake_hdhomerun.API_PORT}/xmltv.xml"


def read_secrets(names: tuple[str, ...], directory: Path) -> dict[str, str]:
    """The named secrets that exist as non-empty files in `directory` (trailing newline stripped)."""
    out = {}
    for name in names:
        try:
            value = (directory / name).read_text().strip()
        except OSError:
            continue
        if value:
            out[name] = value
    return out


def _integration(kind: str, changes: dict) -> dict:
    """Merge `changes` into one of the app's integrations (created from its defaults); returns its settings."""
    spec = KNOWN_INTEGRATION_TYPES[kind]
    return db.update_network_integration(kind, spec["name"], changes, defaults=spec["defaults"])


def ensure_admin() -> bool:
    """Create the first admin if there are no profiles yet. True if it was created."""
    if db.list_users():
        return False
    pin_hash, pin_salt, pin_iterations = hash_pin(ADMIN_PIN)
    return db.create_first_admin(
        uuid.uuid4().hex, ADMIN_NAME, None, pin_hash, pin_salt, pin_iterations, datetime.now(UTC).isoformat()
    )


async def seed(profile: str, secrets_dir: Path) -> list[str]:
    """Apply the profile; returns what was done, one line each, with no secret values."""
    if profile not in PROFILES:
        raise SystemExit(f"PREVIEW_PROFILE must be one of {', '.join(PROFILES)}, not {profile!r}")
    secrets = (
        read_secrets(("HDHR_TUNER_HOST", "TMDB_API_KEY", "AI_API_KEY", "AI_PROVIDER", "AI_MODEL"), secrets_dir)
        if profile == "live"
        else {}
    )
    done = []
    db.init_db()
    done.append(f"admin: {'created' if ensure_admin() else 'already there'} ({ADMIN_NAME}, PIN {ADMIN_PIN})")

    if profile == "demo":
        # Fake titles: nothing to look up online, and the demo stays the same from one preview to the next.
        await asyncio.to_thread(
            db.save_app_settings, {"poster_backfill_enabled": "false", "sports_autorecord_enabled": "false"}
        )
        done.append("online lookups: off (posters, sports auto-record)")
    real_tuner = "HDHR_TUNER_HOST" in secrets
    tuner = {"tuner_host": secrets["HDHR_TUNER_HOST"], "tuner_port": 80} if real_tuner else FAKE_TUNER
    settings = await asyncio.to_thread(_integration, "hdhomerun", tuner)
    done.append("tuner: the real one (HDHR_TUNER_HOST)" if real_tuner else "tuner: fake-hdhomerun")
    # The fake tuner comes with a generated XMLTV guide. A real tuner keeps the app's own guide sources.
    await asyncio.to_thread(_integration, "xmltv", {"url": "" if real_tuner else FAKE_GUIDE_URL})

    if "TMDB_API_KEY" in secrets:
        await asyncio.to_thread(_integration, "tmdb", {"api_key": secrets["TMDB_API_KEY"]})
        done.append("tmdb: key set")
    if "AI_API_KEY" in secrets:
        ai = {"api_key": secrets["AI_API_KEY"], "enable_recording_tools": False}
        ai.update({k: secrets[s] for k, s in (("provider", "AI_PROVIDER"), ("model", "AI_MODEL")) if s in secrets})
        await asyncio.to_thread(_integration, "ai", ai)
        done.append(f"ai: key set ({ai.get('provider', KNOWN_INTEGRATION_TYPES['ai']['defaults']['provider'])})")

    try:
        lineup = await hdhomerun_client.fetch_lineup(settings)
    except HDHomeRunError as exc:
        done.append(f"channels: tuner not reachable yet ({exc}); the app picks them up when it is")
        return done
    for entry in lineup:
        await asyncio.to_thread(service.sync_channel_from_lineup_entry, entry)
    done.append(f"channels: {len(lineup)}")
    if not real_tuner:
        await xmltv.reload_xmltv_guide()
        done.append("guide: generated XMLTV loaded")
    return done


def main() -> int:
    profile = os.environ.get("PREVIEW_PROFILE", "")
    if not profile:
        print("PREVIEW_PROFILE isn't set: this only runs in a preview stack (.preview/compose.yaml)", file=sys.stderr)
        return 2
    for line in asyncio.run(seed(profile, Path(os.environ.get("PREVIEW_SECRETS_DIR", "/run/secrets")))):
        print(f"seed ({profile}): {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
