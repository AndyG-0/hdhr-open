"""Set up a preview copy of the app, so it opens ready to use instead of on the setup wizard.

    uv run --no-sync python -m app.preview.seed

claude-queue runs this after the stack is healthy (`seed` in .preview/preview.toml): on fresh data, and again
whenever the server's preview keys change. It refuses to run anywhere `PREVIEW_PROFILE` isn't set, so it can't touch
a real install.

- `demo`: everything is fake. The admin has a fixed PIN, the tuner is the `fake-hdhomerun` service, and the guide
  is its generated XMLTV feed. TMDB and the AI assistant stay off.
- `live`: the same admin, plus whatever preview-only values the server provides as files in /run/secrets/:
  `HDHR_TUNER_HOST` (the real tuner; without it, the fake one), `XMLTV_URL` (a guide feed; without it, the fake
  tuner's generated guide, or none with a real tuner), `TMDB_API_KEY`, and `AI_API_KEY` with the optional
  `AI_PROVIDER` and `AI_MODEL`. Missing ones are skipped. Values are never printed.

Safe to run again, and it never undoes what you set in the app: it only changes a setting that is still at the app's
default or still holds what the seed itself wrote last time. It remembers that in `preview-seed.json` next to the
database (fingerprints, not values). A setting you changed in the app is kept, and listed as kept.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.api.network_settings import KNOWN_INTEGRATION_TYPES
from app.auth import hash_pin
from app.guide import service, xmltv
from app.guide.xmltv import XMLTVError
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
# Keep in step with [secrets] in .preview/preview.toml.
LIVE_NAMES = ("HDHR_TUNER_HOST", "XMLTV_URL", "TMDB_API_KEY", "AI_API_KEY", "AI_PROVIDER", "AI_MODEL")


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


def _fingerprint(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:32]


class Owned:
    """The settings the seed wrote, so a re-run updates its own values (a rotated key, a new tuner address) and keeps
    everything set by hand in the app."""

    def __init__(self) -> None:
        self.path = Path(db.DB_PATH).parent / "preview-seed.json"
        try:
            self.last: dict[str, str] = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.last = {}
        self.kept: list[str] = []

    def _mine(self, key: str, current: object, default: object) -> bool:
        return current in (None, "", default) or self.last.get(key) == _fingerprint(current)

    def integration(self, kind: str, wanted: dict) -> dict:
        """Apply `wanted` to one of the app's integrations, field by field; returns its settings."""
        spec = KNOWN_INTEGRATION_TYPES[kind]
        row = db.get_network_integration(kind)
        current = {**spec["defaults"], **(row["settings"] if row else {})}
        changes = {}
        for field, value in wanted.items():
            key = f"{kind}.{field}"
            if self._mine(key, current.get(field), spec["defaults"].get(field)):
                changes[field] = value
                self.last[key] = _fingerprint(value)
            elif current.get(field) != value:
                self.kept.append(key)
        return db.update_network_integration(kind, spec["name"], changes, defaults=spec["defaults"])

    def app_settings(self, wanted: dict[str, str]) -> None:
        current = db.get_app_settings()
        changes: dict[str, str | None] = {}
        for name, value in wanted.items():
            key = f"app.{name}"
            if self._mine(key, current.get(name), None):
                changes[name] = value
                self.last[key] = _fingerprint(value)
            elif current.get(name) != value:
                self.kept.append(key)
        if changes:
            db.save_app_settings(changes)

    def save(self) -> None:
        self.path.write_text(json.dumps(self.last, indent=1, sort_keys=True))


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
    secrets = read_secrets(LIVE_NAMES, secrets_dir) if profile == "live" else {}
    done = []
    db.init_db()
    done.append(f"admin: {'created' if ensure_admin() else 'already there'} ({ADMIN_NAME}, PIN {ADMIN_PIN})")
    owned = Owned()

    if profile == "demo":
        # Fake titles: nothing to look up online, and the demo stays the same from one preview to the next.
        await asyncio.to_thread(
            owned.app_settings, {"poster_backfill_enabled": "false", "sports_autorecord_enabled": "false"}
        )
        done.append("online lookups: off (posters, sports auto-record)")
    real_tuner = "HDHR_TUNER_HOST" in secrets
    tuner = {"tuner_host": secrets["HDHR_TUNER_HOST"], "tuner_port": 80} if real_tuner else FAKE_TUNER
    settings = await asyncio.to_thread(owned.integration, "hdhomerun", tuner)
    done.append("tuner: the real one (HDHR_TUNER_HOST)" if real_tuner else "tuner: fake-hdhomerun")
    # A guide feed from the server wins. Otherwise the fake tuner brings its generated guide, and a real tuner keeps
    # the app's own guide sources (an empty URL; one typed in the app is kept).
    guide_url = secrets.get("XMLTV_URL") or ("" if real_tuner else FAKE_GUIDE_URL)
    xmltv_settings = await asyncio.to_thread(owned.integration, "xmltv", {"url": guide_url})
    if "XMLTV_URL" in secrets:
        done.append("guide feed: XMLTV_URL")

    if "TMDB_API_KEY" in secrets:
        await asyncio.to_thread(owned.integration, "tmdb", {"api_key": secrets["TMDB_API_KEY"]})
        done.append("tmdb: key set")
    if "AI_API_KEY" in secrets:
        ai = {"api_key": secrets["AI_API_KEY"], "enable_recording_tools": False}
        ai.update({k: secrets[s] for k, s in (("provider", "AI_PROVIDER"), ("model", "AI_MODEL")) if s in secrets})
        await asyncio.to_thread(owned.integration, "ai", ai)
        done.append(f"ai: key set ({ai.get('provider', KNOWN_INTEGRATION_TYPES['ai']['defaults']['provider'])})")
    await asyncio.to_thread(owned.save)
    if owned.kept:
        done.append("kept, changed in the app: " + ", ".join(sorted(owned.kept)))

    try:
        lineup = await hdhomerun_client.fetch_lineup(settings)
    except HDHomeRunError as exc:
        done.append(f"channels: tuner not reachable yet ({exc}); the app picks them up when it is")
        return done
    for entry in lineup:
        await asyncio.to_thread(service.sync_channel_from_lineup_entry, entry)
    done.append(f"channels: {len(lineup)}")
    if (xmltv_settings.get("url") or "").strip():
        try:
            await xmltv.reload_xmltv_guide()
            done.append("guide: XMLTV loaded")
        except XMLTVError as exc:
            done.append(f"guide: XMLTV feed not loaded ({exc}); the app retries on its schedule")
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
