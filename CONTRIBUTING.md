# Contributing

## Local development

```sh
./dev.sh
```

Starts the backend (`:8100`) and frontend (`:5273`) with hot reload. See the
[README](README.md#local-development) for details, including first-run env
file setup.

## Before opening a PR

Run the checks for whatever you touched — these mirror
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) exactly, so a clean
local run means CI should pass too.

**backend/** (`cd backend`):

```sh
uv sync
uv run ruff check .
uv run mypy
uv run pytest
```

**frontend/** (`cd frontend`):

```sh
npm ci
npm run lint
npm run check
npm run test
npm run build
```

**android/** (`cd android`):

```sh
./check.sh
```

**apple/** (`cd apple`):

```sh
bash scripts/lint.sh
bash scripts/test-kit.sh
bash scripts/test-app.sh ios
bash scripts/test-app.sh tv
```

## Preview copies

`.preview/` describes how a PR is started as a throwaway copy for review (the maintainer's homelab runs these).
A preview opens already set up, by `backend/app/preview/seed.py`:

- **demo**: a "Preview Admin" profile with PIN `1234`, a stand-in tuner (`backend/app/preview/fake_hdhomerun.py`:
  five made-up channels, test-pattern streams, two "tuners") and a generated guide around the current time.
  Nothing online is looked up.
- **live**: the same admin, plus a real tuner and DVR, a guide feed and preview-only keys (TMDB, TheSportsDB,
  Schedules Direct, AI), when the server provides them.

Both start with the settings in `backend/app/preview/settings.toml` (Discovery on, for example) and three short
sample recordings (generated test patterns). Edit that file to change what every preview starts with; it holds
nothing secret, and a test checks every name in it against the app.

The seed runs again when the server's keys change, and never overwrites a setting changed by hand in the app: it
only touches settings still at their default or still holding what it wrote last time (`preview-seed.json` next to
the database).

To try the demo locally without Docker, use a scratch database (the seed replaces the tuner settings):

```sh
cd backend
export DB_PATH=/tmp/hdhr-preview.db SECRET_KEY_PATH=/tmp/hdhr-preview.key FAKE_HDHOMERUN_HOST=127.0.0.1
uv run python -m app.preview.fake_hdhomerun &            # stand-in tuner: ports 8080 and 5004
uv run uvicorn app.main:app --port 8100 &                 # or ./dev.sh, with the same DB_PATH
PREVIEW_PROFILE=demo uv run python -m app.preview.seed    # once the backend is up
```

The seed refuses to run without `PREVIEW_PROFILE`, so it can't touch a real install. When setup changes (a new
setting, a new first-run step), update the seed too, so previews keep opening ready to use.

## Opening a PR

- `main` is protected: PRs require passing status checks before merging.
- PRs are squash-merged, so write a clear PR title/description — it becomes
  the commit message.
- Keep PRs scoped to one component/change where possible; see
  [`ROADMAP.md`](ROADMAP.md) for planned work if you're looking for
  something to pick up, and follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Reporting bugs / requesting features

Use the issue templates. For security issues, see
[`SECURITY.md`](SECURITY.md) instead of opening a public issue.
