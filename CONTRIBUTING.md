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
uv run python scripts/sca_gate.py
```

**frontend/** (`cd frontend`):

```sh
npm ci
npm run lint
npm run check
npm run test
npm run build
npm run sca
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
  Schedules Direct, AI), when the server provides them. Its PIN is the server's `PREVIEW_ADMIN_PIN` (4-8 digits),
  since `1234` is public: without that secret the admin keeps `1234` and the keys are not loaded.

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

### Browser smoke tests (`e2e/`)

After the seed, the maintainer's runner runs `e2e/` (Playwright, Chromium) against **demo** previews only, and shows
the result on the PR as the `claude-queue/preview-e2e` check. A failure on a bot PR starts a fix-up run. CI's `e2e` job
runs the same tests on every PR that touches `backend/`, `frontend/` or `e2e/`, on a demo copy it starts itself.

- **What they cover:** logging in as Preview Admin, the guide's stand-in channels, the sample recordings and their
  stream, and Discovery.
- **Keep them independent of state:** a preview keeps its data from one commit to the next, and the tests run after
  every deploy. So they only read the seeded fixtures, and never depend on counts or a fresh database.
- **When the seed or the UI they use changes,** update them in the same PR.

To run them against the local demo copy above, with a production build of the frontend:

```sh
(cd frontend && npm ci && PUBLIC_API_BASE_URL=http://localhost:8100 npm run build \
  && PORT=3000 PUBLIC_API_BASE_URL=http://localhost:8100 node build/index.js &)
# start the backend above with CORS_ORIGIN=http://localhost:3000
cd e2e && npm ci && npx playwright install chromium
BASE_URL=http://localhost:3000 API_URL=http://localhost:8100 npx playwright test
```

`CHROMIUM_PATH=/path/to/chrome` uses a Chromium you already have instead. Keep the Playwright version in
`e2e/package.json` and the image tag in `e2e/Dockerfile` the same.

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
