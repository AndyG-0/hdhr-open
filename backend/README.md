# HDHR Open — backend

FastAPI backend for HDHR Open. No ORM — raw `sqlite3` (see
`app/storage/db/`). Single household, single tuner per deployment.

See the [root README](../README.md) for what this project is and how to run
it via Docker. This file covers backend-specific local development.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) for dependency management
- `ffmpeg` on `PATH` — required for `server_transcode` playback mode and for
  generating recording thumbnails/captions. Not needed if you only use
  `external` playback mode.

## Setup

```sh
cp .env.example .env   # edit as needed — see comments in .env.example
uv sync
uv run uvicorn app.main:app --reload
```

The server listens on `:8000` by default. See `.env.example` for every
setting the app reads (`TIMEZONE`, `CORS_ORIGIN`, cookie flags, `LOG_LEVEL`,
and the storage paths `DB_PATH` / `SECRET_KEY_PATH` /
`HDHOMERUN_MEDIA_CACHE_DIR` / `RECORDINGS_DIR`, which are normally left at
their local-dev defaults and only overridden by `docker-compose.yml` to
point into a mounted volume).

## Tests

```sh
uv run pytest
```

## Layout

- `app/api/` — route handlers, one module per resource (`tuner`, `guide`,
  `dvr`, `dvr_rules`, `streaming`, `hls`, `network_settings`, `settings`,
  `users`, `setup`, `admin`, `ai`, `sports`, `syncplay`, and others).
- `app/integrations/` — clients for external services:
  `hdhomerun_client.py` (the local tuner's HTTP API and SiliconDust's cloud
  guide/DVR API), `hdhomerun_series_watch.py` (the opt-in free-account
  series workaround), TMDB, Schedules Direct, TheSportsDB, ESPN, and AI
  providers.
- `app/guide/` — guide sources (HDHomeRun cloud, XMLTV, Schedules Direct)
  and guide cleanup.
- `app/dvr/` — recording rules (`rule_engine.py`), the Built-in DVR
  (`builtin/`: capture, scheduling, Comskip, retention), and recording media
  (`media/`: WebVTT captions and scrub-bar thumbnails).
- `app/storage/` — `db/` (schema, migrations, and queries split by area) and
  `cache.py` (in-process caching for guide/tuner responses).
- `app/auth.py` — PIN-based profile login, device/session cookies.
- `app/crypto.py` — encrypts secret values (e.g. API keys) stored in the
  database at rest.
- `app/transcoding.py` / `app/hwaccel.py` — ffmpeg command construction and
  hardware-acceleration (VAAPI/Quick Sync/NVENC) detection + diagnostics.
- `app/scheduler.py` — shared APScheduler instance. Guide refresh, guide
  cleanup, the Built-in DVR engine, and sports auto-recording register their
  jobs against it at startup (see `app/main.py`).
