# HDHR Open

[![CI](https://github.com/AndyG-0/hdhr-open/actions/workflows/ci.yml/badge.svg)](https://github.com/AndyG-0/hdhr-open/actions/workflows/ci.yml)
[![CodeQL](https://github.com/AndyG-0/hdhr-open/actions/workflows/github-code-scanning/codeql/badge.svg)](https://github.com/AndyG-0/hdhr-open/security/code-scanning)
[![License: MIT](https://img.shields.io/github/license/AndyG-0/hdhr-open)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/AndyG-0/hdhr-open)](https://github.com/AndyG-0/hdhr-open/releases/latest)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-donate-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/andyg0)

A self-hosted server and web client for watching and recording live TV
through an [HDHomeRun](https://www.silicondust.com/) network tuner. Point it
at your tuner, get a channel guide and live player in your browser, and
record shows with HDHR Open's own Built-in DVR or SiliconDust's official DVR
service. Native iOS, tvOS, and Android client apps live in this repo too
(build them from source for now).

This is not a general-purpose dashboard — it does one thing: HDHomeRun guide,
playback, and recording. See [`ROADMAP.md`](ROADMAP.md) for where it's headed.

> **Not affiliated with SiliconDust.** HDHR Open is an independent project and
> is not affiliated with or endorsed by SiliconDust USA, Inc. HDHomeRun is a
> registered trademark of SiliconDust USA, Inc.

## Features

- **Live guide + player** — channel lineup with program info, tune in with
  one click. Playback works either by transcoding server-side to H.264
  (`server_transcode`, works with any tuner but costs CPU per viewer) or by
  handing a raw stream link to an external player like VLC (`external`).
- **Live playback controls** — a Go Live button returns to the live edge of
  an in-progress channel or recording, with live-edge join, a playback stats
  panel, and automatic quality downgrade when playback stalls or buffers drain.
- **Commercial detection** — comskip marks commercial breaks in completed
  recordings (Built-in DVR, and HDHomeRun DVR once its storage is mounted),
  with an opt-in auto-skip in the player. See the
  [DVR Guide](https://andyg-0.github.io/hdhr-open/dvr/#commercial-detection).
- **Optional hardware-accelerated transcoding** — VAAPI/Quick Sync support
  with a built-in diagnostics page (Settings → Tuners → Playback) to verify the
  container actually has GPU access before relying on it.
- **DVR** — dual-engine recording support with either HDHR Open's Built-in
  self-hosted DVR or SiliconDust's official HDHomeRun DVR engine. Supports
  cross-provider Series ID enrichment (matching XMLTV airings against
  HDHomeRun Cloud) and automatic fallback with user notifications when a Series
  ID cannot be resolved. Browse in-progress and completed recordings, and seek
  within recordings in `server_transcode` mode. See the
  [DVR Guide](https://andyg-0.github.io/hdhr-open/dvr/) for details on guide
  matching, Series IDs, and fallback behavior.
- **Multi-user profiles** — PIN-protected household profiles with
  admin/member roles, one browser session per device.
- **Multi-language UI** — English, Spanish, French, German.

## Architecture

- **`backend/`** — FastAPI (Python 3.15), no ORM (raw `sqlite3`), single
  household / single-tuner data model. See `backend/README.md`.
- **`frontend/`** — SvelteKit 3 / Svelte 5, using `mpegts.js` for in-browser
  playback (MSE). `frontend/src/lib/api.ts` is the single point of contact
  with the backend REST API.
- **`apple/`** — Native Apple TV (tvOS) and iOS client apps sharing a unified
  Swift framework (`HDHROpenKit`). See `apple/README.md`.
- **`android/`** — Native Android mobile client app built with Jetpack Compose
  and a shared core module (`core`). See `android/README.md`.

## Running it

📖 **Full install, config, and usage docs: <https://andyg-0.github.io/hdhr-open/>**

### Docker (recommended for self-hosting)

```sh
cp backend/.env.example backend/.env   # edit if you need to
docker compose up -d --build
```

This starts the backend on `:8000` and the frontend on `:3000`. Open
`http://<host>:3000` in a browser, or the host's LAN IP on the same network.
See the [Installation guide](https://andyg-0.github.io/hdhr-open/installation/)
for port overrides, production/tagged images, Podman, and the
[Configuration guide](https://andyg-0.github.io/hdhr-open/configuration/) for
every environment variable, including `RECORDINGS_PATH` and
`HDHOMERUN_RECORDINGS_PATH`.

Hardware-accelerated transcoding (VAAPI/Quick Sync, or NVENC with an NVIDIA
GPU) requires passing the right device through to the backend container —
see [Hardware Acceleration](https://andyg-0.github.io/hdhr-open/hardware-acceleration/).

### Local development

```sh
./dev.sh
```

Starts the backend on `:8100` and the frontend on `:5273`. See
[`backend/README.md`](backend/README.md) and
[`frontend/README.md`](frontend/README.md) for details.

### Barebones (no Docker)

For running directly on the host without containers (e.g. a Raspberry Pi
you don't want to run Docker on):

```sh
curl -fsSL https://raw.githubusercontent.com/andyg-0/hdhr-open/main/deploy/install.sh | bash
```

Installs system dependencies, builds both services, and runs them as
systemd services. See the
[Installation guide](https://andyg-0.github.io/hdhr-open/installation/#barebones-no-docker)
for manual setup and hardware acceleration, and
[Updating & Uninstalling](https://andyg-0.github.io/hdhr-open/updating/).

## Network exposure

HDHR Open is built for a trusted home network, not the public internet. There is no authentication in front of the HTTP server beyond the app's own
PIN-based profile login — treat the `ports:` mapping in your compose file (or
whatever reverse proxy you put in front of it) as the real security
perimeter. See
[Configuration → Network exposure](https://andyg-0.github.io/hdhr-open/configuration/#network-exposure)
for the full picture.

## Releasing

Releases are promoted, never rebuilt:

- **edge**: every push to `main` runs the unit tests, builds both images for linux/amd64 and linux/arm64, pushes them as `edge` and `sha-<12-char commit>`, and moves the git tag `edge` (`.github/workflows/edge.yml`).
- **test**: the *Promote* workflow (`.github/workflows/promote.yml`, channel `test`) takes the commit tagged `edge`, makes a GitHub pre-release `vX.Y.Z-rc.N`, retags its images `test` and `X.Y.Z-rc.N`, and moves the git tag `test`.
- **stable**: *Promote* with channel `stable` takes the commit tagged `test`, makes the GitHub release `vX.Y.Z`, retags its images `stable`, `X.Y.Z` and `latest`, and moves the git tag `stable`.

Run it from the Actions tab or with `gh workflow run promote.yml -f channel=stable`. Both call `scripts/release.sh` (`--dry-run` shows what it would do). The version bump comes from the labels of the PRs merged since the last release (`breaking` major, `feature`/`enhancement` minor, anything else patch) unless a `version` is given; `.github/release.yml` groups the generated release notes by the same labels.

Barebones installs follow the newest `vX.Y.Z` release by default and `main` with `HDHROPEN_CHANNEL=edge`. See [Release channels](docs/updating.md#release-channels).

## License

MIT — see [`LICENSE`](LICENSE).

The backend Docker image also bundles separately licensed tools: FFmpeg,
Comskip and CCExtractor (GPL) and GPAC (LGPL). See
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for versions, sources, and
license texts.

## Trademarks and credits

HDHR Open is an independent project and is not affiliated with or endorsed by
SiliconDust USA, Inc. HDHomeRun is a registered trademark of SiliconDust USA,
Inc. It talks to SiliconDust's [publicly documented
APIs](https://github.com/Silicondust/documentation) using your own devices and
account.

This product uses the TMDB API but is not endorsed or certified by
[TMDB](https://www.themoviedb.org/). Sports artwork comes from
[TheSportsDB](https://www.thesportsdb.com/).
