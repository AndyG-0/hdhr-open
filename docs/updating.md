# Updating & Uninstalling

## Release channels

HDHR Open ships on two channels:

| Channel | What it is | Docker image tag | Barebones install |
| --- | --- | --- | --- |
| **Stable** (default) | Numbered releases (`vX.Y.Z`), listed on [GitHub Releases](https://github.com/AndyG-0/hdhr-open/releases) | `stable` (also `latest`), or a release tag such as `vX.Y.Z` (`0.16.0` and earlier have no `v`) | `HDHROPEN_CHANNEL=stable` |
| **Edge** | Every change merged to `main`, as soon as it lands — newer, but less tested | `edge`, or `sha-<first 12 characters of the commit>` to pin one build | `HDHROPEN_CHANNEL=edge` |

A stable release is the same image that ran on edge, promoted (with a
`vX.Y.Z-rc.N` pre-release and the `test` image tag in between), not a new
build.

Edge can include database changes that a stable release doesn't have yet,
and the database can't be moved back to an older version. Switching from
edge to stable is safe: an install that is ahead of the newest release stays
where it is until a newer release comes out, then follows stable from there.
Back up `storage.db` before trying edge on an install you care about.

### Docker

`docker-compose.prod.yml` follows `latest` (stable) unless `HDHROPEN_VERSION`
says otherwise. Set it in a `.env` file next to the compose file:

```sh
HDHROPEN_VERSION=edge      # follow main
HDHROPEN_VERSION=stable    # follow releases (the default)
HDHROPEN_VERSION=0.16.0    # stay on one release (vX.Y.Z after 0.16.0)
```

then `docker compose -f docker-compose.prod.yml up -d` — it pulls the image
for that tag every time. If you build locally with `docker-compose.yml`
instead, check out the code you want (`main` for edge, a `vX.Y.Z` tag for
stable) and run `docker compose up -d --build`.

## Updating

These scripts apply to the [barebones (non-Docker) install](installation.md#barebones-no-docker).

Run the standalone update script to move to the newest release, rebuild, and
restart the services — no interactive prompts, preserves your
configuration:

```bash
bash ~/hdhr-open/deploy/update.sh
```

Or as a one-liner without a local checkout:

```bash
curl -fsSL https://raw.githubusercontent.com/andyg-0/hdhr-open/main/deploy/update.sh | bash
```

To follow edge (`main`) instead, set `HDHROPEN_CHANNEL=edge` each time you
update:

```bash
HDHROPEN_CHANNEL=edge bash ~/hdhr-open/deploy/update.sh
```

`HDHROPEN_REPOSITORY_REF=<branch>` follows any other branch instead.

Installs made before release channels existed followed `main`. They now
follow stable: the first update leaves them where they are if they're newer
than the latest release, and moves them to releases from then on.

Rerunning the main installer also works and has the same effect, and takes
the same `HDHROPEN_CHANNEL` setting — see
[Installation](installation.md#barebones-no-docker).

## Uninstalling

Run the standalone uninstall script to stop and disable the systemd
services, remove the sudoers rule older installs added, and delete the installation directory:

```bash
bash ~/hdhr-open/deploy/uninstall.sh
```

Or as a one-liner without a local checkout:

```bash
curl -fsSL https://raw.githubusercontent.com/andyg-0/hdhr-open/main/deploy/uninstall.sh | bash
```

Or via the installer flag:

```bash
curl -fsSL https://raw.githubusercontent.com/andyg-0/hdhr-open/main/deploy/install.sh | bash -s -- --uninstall
```

### Uninstallation options

- `--keep-data`: Removes systemd services (and any old sudoers rule), but
  preserves your database, `.env` files, and the rest of `~/hdhr-open`:
  ```bash
  bash ~/hdhr-open/deploy/uninstall.sh --keep-data
  ```
- `-y, --yes, --force`: Non-interactive mode (skips confirmation prompts):
  ```bash
  bash ~/hdhr-open/deploy/uninstall.sh -y
  ```
