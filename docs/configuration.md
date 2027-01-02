# Configuration

Most day-to-day settings (Schedules Direct credentials, DVR engine, guide
sources, playback mode, etc.) are configured through the web UI after first
boot, under **Settings**. The environment variables below are the ones you
typically set once, before first boot.

## Backend (`backend/.env`)

Copy from `backend/.env.example`. The most relevant settings:

- `TIMEZONE` — used for recording filenames and schedule matching.
- `CORS_ORIGIN` — must allow the origin the frontend is served from (e.g.
  `http://192.168.1.50:3000`) or the browser will block API calls.
- `DB_PATH` / `SECRET_KEY_PATH` / `HDHOMERUN_MEDIA_CACHE_DIR` /
  `RECORDINGS_DIR` / `LOG_DIR` / `HLS_SESSION_DIR` — storage paths, normally
  left at their local-dev defaults and only overridden by `docker-compose.yml`
  (which points all but `HLS_SESSION_DIR` into a mounted volume).
- Cookie flags and `LOG_LEVEL` — see the comments in `.env.example` for the
  full list.

## Frontend (`frontend/.env`)

Copy from `frontend/.env.example`.

- `PUBLIC_API_BASE_URL` — base URL of the backend API (e.g.
  `http://localhost:8000` for local dev, or the backend host's LAN IP/port
  otherwise). Must match whatever `CORS_ORIGIN` on the backend allows.

## Docker-specific overrides

- `BACKEND_PORT` — publishes the backend on a different *host* port if
  `:8000` is already taken by something else on the Docker host. This only
  changes the published port; it never collides with another container,
  since each container has its own isolated network namespace.
- `UVICORN_PORT` — the port uvicorn binds to *inside* the container
  (defaults to `8000`). Only needed if something else inside that same
  container namespace needs port 8000.
- `CONFIG_PATH` — host directory for the `/app/data` volume (database,
  `secret.key`, media cache, and logs) instead of the default Docker volume.
  Must be writable by uid 1000.
- `RECORDINGS_PATH` — host directory for the recordings volume, if you want
  recordings on a NAS or large disk instead of the default Docker volume.
  Must be readable *and* writable by uid 1000.
- `HDHOMERUN_RECORDINGS_PATH` — host mount for the **HDHomeRun DVR**
  engine's own recording storage, so HDHR Open's commercial-detection
  pipeline can read (and write `.edl` files next to) those recordings. Must
  be readable by uid 1000 and read-write in the container. After setting
  it, enter `/app/hdhomerun-recordings` as the "Recordings path (local
  mount)" in **Settings → Tuners → HDHomeRun** and press **Test
  recordings mount**. See [DVR Guide](dvr.md#local-access-to-hdhomerun-dvr-recordings)
  for the full walkthrough.

See the comments in `docker-compose.yml` for the complete list and exact
syntax.

## Network exposure

HDHR Open is built for a trusted home network, not the public internet.
There is no authentication in front of the HTTP server beyond the app's
own PIN-based profile login — treat the `ports:` mapping in your compose
file (or whatever reverse proxy you put in front of it) as the real
security perimeter.

- **Profiles.** The login picker lists every profile's name to anyone who
  can reach the server. PINs are 4–8 digits and repeated wrong guesses are
  locked out, but a PIN is not a strong password. Admin profiles must have
  one. New profiles can only be created by an admin unless self-signup is
  turned on in Settings. Members can schedule and delete any recording, so
  only give profiles to people you trust with them; settings and favorites
  are admin only.
- **TLS.** The app speaks plain HTTP. To reach it from outside your
  network, use a VPN or a reverse proxy that terminates TLS, and don't
  forward the app's own ports.
- **Reverse proxies.** Set `FORWARDED_ALLOW_IPS` in the backend's
  environment to the proxy's address so that failed logins are counted per
  client. Without it every client shares the proxy's address. Don't set it
  to `*` if clients can also reach the backend directly, since they could
  then choose the address they are counted under.
- **HDHomeRun devices.** Devices are contacted over plain HTTP and their
  answers are trusted. A DVR's recordings are only ever requested from the
  address it is configured with, whatever host its own URLs name.
- **DVR SSH.** The optional DVR SSH connection (used to list which clients
  are watching from a HDHomeRun DVR box) remembers the host key it first
  sees and refuses to connect if it later changes. Use "Forget host key" in
  Settings after reinstalling the DVR.

The backend is a single-SQLite-writer design — only run one instance of
the backend against a given `storage.db`.

Found a security issue? See the project's
[Security Policy](https://github.com/AndyG-0/hdhr-open/blob/main/SECURITY.md)
for how to report it privately.
