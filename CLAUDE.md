# CLAUDE.md

How to work in HDHR Open: a self-hosted web app for HDHomeRun tuners (live TV, guide, DVR). A FastAPI backend, a
SvelteKit frontend, plus native Android and Apple clients. User docs are in `docs/` (MkDocs); contributor docs in
`CONTRIBUTING.md` and `backend/README.md`.

## Install, run, test

The commands CI runs (`.github/workflows/ci.yml`), one directory at a time:

```sh
cd backend && uv sync && uv run ruff check . && uv run mypy && uv run pytest   # Python 3.15 (backend/.python-version)
cd frontend && npm ci && npm run lint && npm run check && npm run test && npm run build   # Node 22
cd android && ./check.sh
cd apple && bash scripts/lint.sh   # and scripts/test-kit.sh, scripts/test-app.sh ios|tv (macOS)
```

- Run the app with hot reload: `./dev.sh` (backend on `:8100`, frontend on `:5273`).
- Full stack in containers: `docker compose up -d --build` (`docker-compose.yml`); released images:
  `docker-compose.prod.yml`.
- CI also runs the SCA gates (`uv run python scripts/sca_gate.py` in backend, `npm run sca` in frontend) and the
  browser smoke tests in `e2e/` (Playwright) against a demo copy; see CONTRIBUTING.md to run those locally.
- Formatting is not checked in CI, but keep it clean: `uv run ruff format --check .` (backend) and
  `npm run format:check` (frontend).

## Layout

- `backend/app/api/` — FastAPI route handlers, one module per resource. `app/main.py` wires them up.
- `backend/app/integrations/` — clients for outside services (HDHomeRun, TMDB, TheSportsDB, ESPN, Schedules
  Direct, AI providers in `integrations/ai/`).
- `backend/app/guide/`, `backend/app/dvr/` — guide sources and the recording rules / built-in DVR.
- `backend/app/storage/db/` — SQLite schema, migrations (`connection.py`) and queries split by area.
- `backend/app/config.py` — environment settings (`backend/.env.example` documents them);
  `backend/app/app_settings.py` — the settings an admin can change at runtime, each declared once.
- `backend/app/preview/` — the preview seed and the stand-in tuner (`fake_hdhomerun.py`).
- `backend/tests/` — pytest, one `test_<area>.py` per module or API.
- `frontend/src/routes/` — SvelteKit pages; `frontend/src/lib/` — shared code, components, i18n; tests sit next to
  the code as `*.test.ts` (Vitest).
- `e2e/` — Playwright smoke tests; `android/`, `apple/` — native clients; `deploy/` — the barebones installer.
- `.preview/` — how a PR is started as a review copy (`preview.toml`, `compose.yaml`).
- `scripts/release.sh` — promotes edge to test/stable (see Releasing).

## Conventions

- Backend errors: code outside `app/api` raises a `DomainError` subclass from `app/errors.py`
  (`NotFoundError`, `ConflictError`, `UpstreamError`, ...); `app/api/_errors.py` turns it into the HTTP response.
  New domain code should raise those rather than `HTTPException` (older `auth.py` and `hls_streaming.py` still
  raise it).
- A new runtime setting is one entry in `app_settings.py` plus its default on `config.Settings`
  (`tests/test_app_settings.py` checks they agree).
- Backend tests never touch the network: `tests/conftest.py` fails any test that opens a socket, so stub HTTP
  with `respx` or monkeypatch the client. Tests monkeypatch names on the module that uses them, so moving a function
  means retargeting those patches.
- ruff and mypy must stay clean; the frontend uses ESLint, Prettier and `svelte-check`.
- A bug fix comes with a test that fails without it. A UI or seed change updates `e2e/` in the same PR; the e2e
  tests read seeded fixtures and never count rows (preview data persists between deploys).
- PRs are squash-merged; label them (`feature`, `bug`, `breaking`, `dependencies`, ...): the labels set the next
  version and the release-note sections (`.github/release.yml`).

## Releasing

Releases are promoted, never rebuilt. `.github/workflows/edge.yml` tests every push to `main`, builds both images
(linux/amd64 and linux/arm64) as `:edge` and `:sha-<12 hex>`, and moves the git tag `edge`. The *Promote* workflow
(`gh workflow run promote.yml -f channel=test|stable`) runs `scripts/release.sh`: test takes `edge`, stable takes
`test`, each makes a GitHub release and retags the images. The image names are in `.preview/preview.toml` `[edge]`.

## Gotchas

- The backend Docker build context is the repo root, not `backend/` (`backend/Dockerfile` copies `backend/...`
  paths); the frontend's is `frontend/`. The backend image compiles ccextractor and comskip from source, so it is slow.
- Base images are pinned by digest; Dependabot (`docker` ecosystem) bumps them.
- `PUBLIC_API_BASE_URL` is read at runtime and must be an address the browser can reach, not a compose service name.
- The seed (`python -m app.preview.seed`) refuses to run without `PREVIEW_PROFILE`, so it can't touch a real install.
  Keep `seed.LIVE_NAMES` in step with `[secrets]` in `.preview/preview.toml` (a test checks it).
- `.env` files hold real settings; document new settings in `backend/.env.example` only.
