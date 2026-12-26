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
  `AI_PROVIDER` and `AI_MODEL`. Missing ones are skipped. Values are never printed. The admin's PIN comes from
  `PREVIEW_ADMIN_PIN`; the keys are only loaded once no admin has the public demo PIN.

Safe to run again, and it never undoes what you set in the app: it only changes a setting that is still at the app's
default or still holds what the seed itself wrote last time. It remembers that in `preview-seed.json` next to the
database (fingerprints, not values). A setting you changed in the app is kept, and listed as kept.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app import config, media_probe
from app.api.network_settings import _UPDATE_MODELS, KNOWN_INTEGRATION_TYPES
from app.auth import PIN_PATTERN, hash_pin, verify_pin
from app.config import APP_SETTINGS_KEYS
from app.guide import service, xmltv
from app.guide.xmltv import XMLTVError
from app.integrations import hdhomerun_client
from app.integrations.hdhomerun.base import HDHomeRunError
from app.preview import fake_hdhomerun
from app.storage import db
from app.storage.db import NETWORK_INTEGRATION_SECRET_KEYS

PROFILES = ("demo", "live")
ADMIN_NAME = "Preview Admin"
# The demo PIN, fixed so the e2e suite can sign in. It is public (`login` in .preview/preview.toml; keep the two in
# step), so `live` takes its PIN from PIN_SECRET and loads no credentials while any admin still accepts this one.
ADMIN_PIN = "1234"
PIN_SECRET = "PREVIEW_ADMIN_PIN"
# Server values the public PIN must not unlock: the credentials themselves and what goes with them.
CREDENTIAL_NAMES = frozenset(
    {"TMDB_API_KEY", "THESPORTSDB_API_KEY", "SD_USERNAME", "SD_PASSWORD", "AI_API_KEY", "AI_PROVIDER", "AI_MODEL"}
)
FAKE_TUNER = {"tuner_host": fake_hdhomerun.PUBLIC_HOST, "tuner_port": fake_hdhomerun.API_PORT}
FAKE_GUIDE_URL = f"http://{fake_hdhomerun.PUBLIC_HOST}:{fake_hdhomerun.API_PORT}/xmltv.xml"
# Keep in step with [secrets] in .preview/preview.toml.
LIVE_NAMES = (
    "HDHR_TUNER_HOST",
    "HDHR_DVR_HOST",
    "XMLTV_URL",
    "TMDB_API_KEY",
    "THESPORTSDB_API_KEY",
    "SD_USERNAME",
    "SD_PASSWORD",
    "AI_API_KEY",
    "AI_PROVIDER",
    "AI_MODEL",
    PIN_SECRET,
)
# Server value -> (integration, field). The rest of LIVE_NAMES is handled in seed() itself.
SECRET_FIELDS = {
    "HDHR_DVR_HOST": ("hdhomerun", "dvr_host"),
    "TMDB_API_KEY": ("tmdb", "api_key"),
    "THESPORTSDB_API_KEY": ("thesportsdb", "api_key"),
    "SD_USERNAME": ("schedules_direct", "username"),
    "SD_PASSWORD": ("schedules_direct", "password"),
}
SETTINGS_FILE = Path(__file__).with_name("settings.toml")
# Short generated clips, so the recordings pages have something to show and play: (id, title, episode title,
# season, episode, channel, category, seconds). Made-up shows from the stand-in's guide.
SAMPLE_RECORDINGS = (
    ("preview-sample-1", "Harbor Lights", "The Logbook", 1, 3, "2.1", "Series", 40),
    ("preview-sample-2", "Wild Coast", "Tide Pools", 1, 7, "5.1", "Documentary", 30),
    ("preview-sample-3", "Classic Theatre", None, None, None, "2.2", "Movie", 50),
)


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


def _setting_value(value: object) -> object:
    """TOML booleans and numbers as the app stores Settings values: "true"/"false" and strings."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value) if isinstance(value, int | float) else value


def profile_settings(profile: str, text: str | None = None) -> tuple[dict[str, str], dict[str, dict]]:
    """settings.toml for one profile: (app settings, {integration: fields}); the profile's tables win."""
    raw = tomllib.loads(text if text is not None else SETTINGS_FILE.read_text())
    over = raw.get(profile) or {}
    app = {k: str(_setting_value(v)) for k, v in {**raw.get("app", {}), **over.get("app", {})}.items()}
    integrations: dict[str, dict] = {}
    for table in (raw.get("integrations", {}), over.get("integrations", {})):
        for kind, fields in table.items():
            integrations.setdefault(kind, {}).update(fields)
    return app, integrations


def settings_problems(text: str | None = None) -> list[str]:
    """Names in settings.toml the app doesn't know, or secret fields (those come from the server)."""
    problems = []
    for profile in PROFILES:
        app, integrations = profile_settings(profile, text)
        problems += [f"[app] {k}: not a Settings key" for k in app if k not in APP_SETTINGS_KEYS]
        for kind, fields in integrations.items():
            if kind not in KNOWN_INTEGRATION_TYPES:
                problems.append(f"[integrations.{kind}]: no such connection")
                continue
            for field in fields:
                if field not in _UPDATE_MODELS[kind].model_fields:  # what Settings can save, defaults or not
                    problems.append(f"[integrations.{kind}] {field}: no such field")
                elif field in NETWORK_INTEGRATION_SECRET_KEYS:
                    problems.append(f"[integrations.{kind}] {field}: secret; it comes from the server")
    return sorted(set(problems))


async def add_sample_recordings(owned: Owned) -> int:
    """Create the sample recordings that don't exist yet: an ffmpeg test pattern of the listed length, probed like a
    real capture. One the user deleted in the app stays deleted. Returns how many were made."""
    made = 0
    if not shutil.which("ffmpeg"):  # the backend image has it; a bare checkout may not
        return 0
    folder = config.RECORDINGS_DIR / "preview-samples"
    for rec_id, title, episode, season, number, channel, category, seconds in SAMPLE_RECORDINGS:
        key = f"recording.{rec_id}"
        if db.get_recording(rec_id) or key in owned.last:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{rec_id}.ts"
        cmd = [*fake_hdhomerun.ffmpeg_cmd(), "-y", str(path)]
        cmd[cmd.index("-t") + 1] = str(seconds)
        cmd.remove("-re")
        cmd.remove("pipe:1")
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        if await proc.wait() != 0 or not path.exists():
            continue
        info = await media_probe.probe(str(path)) or {}
        video, audio = info.get("video") or {}, (info.get("audio") or [{}])[0]
        start = datetime.now(UTC).timestamp() - 86400 * (made + 1)
        name = next((c["GuideName"] for c in fake_hdhomerun.CHANNELS if c["GuideNumber"] == channel), channel)
        await asyncio.to_thread(
            db.create_recording,
            {
                "id": rec_id,
                "scheduled_recording_id": None,
                "title": title,
                "episode_title": episode,
                "season_number": season,
                "episode_number": number,
                "synopsis": "A sample recording in a preview copy of the app: a test pattern and a tone.",
                "channel_id": channel,
                "channel_name_snapshot": name,
                "start_ts": start,
                "end_ts": start + seconds,
                "original_air_date": None,
                "category": category,
                "file_path": str(path),
                "file_size_bytes": path.stat().st_size,
                "duration_seconds": info.get("duration_seconds") or seconds,
                "status": "completed",
                "image_url": None,
                "has_captions": 0,
                "video_codec": video.get("codec"),
                "video_width": video.get("width"),
                "video_height": video.get("height"),
                "audio_codec": audio.get("codec"),
                "audio_channels": audio.get("channels"),
                "media_info": json.dumps(info) if info else None,
                "is_temporary": 0,
                "pid": None,
            },
        )
        owned.last[key] = "created"
        made += 1
    return made


def ensure_admin(pin: str = ADMIN_PIN) -> bool:
    """Create the first admin if there are no profiles yet. True if it was created."""
    if db.list_users():
        return False
    pin_hash, pin_salt, pin_iterations = hash_pin(pin)
    return db.create_first_admin(
        uuid.uuid4().hex, ADMIN_NAME, None, pin_hash, pin_salt, pin_iterations, datetime.now(UTC).isoformat()
    )


def _public_pin_admins() -> list[dict]:
    """The admins that the public demo PIN signs in as."""
    return [
        u
        for u in db.list_users()
        if u["role"] == "admin"
        and u["pin_hash"]
        and verify_pin(ADMIN_PIN, u["pin_hash"], u["pin_salt"], u["pin_iterations"])
    ]


def secure_live_admin(pin: str | None) -> bool:
    """Move the seed's own admin off the public PIN onto `pin` (a preview made before PIN_SECRET existed), signing
    it out everywhere. True if no admin accepts the public PIN any more, so live credentials may be loaded."""
    for user in _public_pin_admins():
        if pin is not None and user["name"] == ADMIN_NAME:
            pin_hash, pin_salt, pin_iterations = hash_pin(pin)
            db.update_account(
                user["id"], {"pin_hash": pin_hash, "pin_salt": pin_salt, "pin_iterations": pin_iterations}
            )
    return not _public_pin_admins()


async def seed(profile: str, secrets_dir: Path) -> list[str]:
    """Apply the profile; returns what was done, one line each, with no secret values."""
    if profile not in PROFILES:
        raise SystemExit(f"PREVIEW_PROFILE must be one of {', '.join(PROFILES)}, not {profile!r}")
    secrets = read_secrets(LIVE_NAMES, secrets_dir) if profile == "live" else {}
    done = []
    db.init_db()
    pin = secrets.pop(PIN_SECRET, None)
    if pin is not None and not re.fullmatch(PIN_PATTERN, pin):
        pin = None
        done.append(f"{PIN_SECRET}: not 4-8 digits, ignored")
    created = ensure_admin(pin or ADMIN_PIN)
    shown = f"PIN from {PIN_SECRET}" if pin else f"PIN {ADMIN_PIN}"
    done.append(f"admin: {'created' if created else 'already there'} ({ADMIN_NAME}, {shown})")
    if profile == "live" and not await asyncio.to_thread(secure_live_admin, pin):
        skipped = sorted(CREDENTIAL_NAMES & secrets.keys())
        secrets = {k: v for k, v in secrets.items() if k not in CREDENTIAL_NAMES}
        if skipped:
            done.append(
                f"credentials not loaded ({', '.join(skipped)}): an admin still has the public PIN {ADMIN_PIN}; "
                f"set {PIN_SECRET} on the server"
            )
    owned = Owned()

    app_wanted, integrations_wanted = profile_settings(profile)
    await asyncio.to_thread(owned.app_settings, app_wanted)
    for kind, fields in integrations_wanted.items():
        if fields:  # an empty table (all commented out) mustn't create the connection
            await asyncio.to_thread(owned.integration, kind, fields)
    done.append(
        f"settings: {len(app_wanted)} app, {sum(map(len, integrations_wanted.values()))} connection (settings.toml)"
    )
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

    by_kind: dict[str, dict[str, str]] = {}
    for name, (kind, field) in SECRET_FIELDS.items():
        if name in secrets:
            by_kind.setdefault(kind, {})[field] = secrets[name]
    for kind, fields in by_kind.items():
        await asyncio.to_thread(owned.integration, kind, fields)
        done.append(f"{kind}: {', '.join(sorted(fields))} set")
    if "AI_API_KEY" in secrets:
        ai = {"api_key": secrets["AI_API_KEY"], "enable_recording_tools": False}
        ai.update({k: secrets[s] for k, s in (("provider", "AI_PROVIDER"), ("model", "AI_MODEL")) if s in secrets})
        await asyncio.to_thread(owned.integration, "ai", ai)
        done.append(f"ai: key set ({ai.get('provider', KNOWN_INTEGRATION_TYPES['ai']['defaults']['provider'])})")
    made = await add_sample_recordings(owned)
    done.append(f"sample recordings: {made} made" if made else "sample recordings: already there")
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
