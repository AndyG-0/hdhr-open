#!/usr/bin/env bash
# Installs or upgrades HDHR Open on apt-based Linux: the newest release, or
# with HDHROPEN_CHANNEL=edge the public main branch.
set -euo pipefail
IFS=$'\n\t'

readonly REPOSITORY_URL="${HDHROPEN_REPOSITORY_URL:-https://github.com/andyg-0/hdhr-open.git}"
# Which code to run: the newest release (HDHROPEN_CHANNEL=stable, the
# default) or main (HDHROPEN_CHANNEL=edge).  HDHROPEN_REPOSITORY_REF names a
# branch to follow instead of either.
readonly CHANNEL="${HDHROPEN_CHANNEL:-stable}"
readonly REPOSITORY_REF="${HDHROPEN_REPOSITORY_REF:-}"
TARGET_KIND=""
TARGET_REF=""
OS_RELEASE_FILE="${HDHROPEN_OS_RELEASE_FILE:-/etc/os-release}"
# Node.js is installed from NodeSource's apt repo, configured manually below
# (GPG key + explicit sources.list entry) rather than by piping NodeSource's
# setup script into `sudo bash` — same outcome, without trusting a remote
# script with root. See install_nodejs().
readonly NODE_MAJOR="${HDHROPEN_NODE_MAJOR:-22}"
# Oldest version the frontend builds and runs on (frontend/package.json engines).
readonly NODE_MIN_VERSION="22.17.0"
readonly NODE_GPG_KEY_URL="https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key"
readonly NODE_KEYRING="/etc/apt/keyrings/nodesource.gpg"
# uv is installed from a pinned, checksum-verified GitHub release tarball
# rather than by piping astral.sh's install script into `sh` — this mirrors
# what astral-sh/setup-uv@v4 already does under the hood in CI. Bump this
# (and nothing else) to pick up a newer uv release; the matching .sha256
# published alongside that release is what gets verified against.
readonly UV_VERSION="0.13.0"
SYSTEMD_DIR="${HDHROPEN_SYSTEMD_DIR:-/etc/systemd/system}"

INSTALL_USER="${INSTALL_USER:-}"
INSTALL_HOME="${INSTALL_HOME:-}"
INSTALL_DIR="${INSTALL_DIR:-}"
BACKEND_DIR="${BACKEND_DIR:-}"
FRONTEND_DIR="${FRONTEND_DIR:-}"
CUSTOM_API_URL=""

fail() {
  printf 'HDHR Open install failed: %s\n' "$*" >&2
  exit 1
}

info() {
  printf '\n==> %s\n' "$*"
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Missing required command: $1"
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --api-url|--backend-url)
        local api_url_flag="$1"
        shift
        [[ $# -gt 0 ]] || fail "Missing argument for $api_url_flag"
        CUSTOM_API_URL="$1"
        shift
        ;;
      --api-url=*|--backend-url=*)
        CUSTOM_API_URL="${1#*=}"
        shift
        ;;
      --uninstall)
        shift
        local script_source uninstall_script
        script_source="${BASH_SOURCE[0]:-}"
        uninstall_script=""
        if [[ -n "$script_source" && "$script_source" != "bash" && "$script_source" != "-" && -f "$script_source" ]]; then
          uninstall_script="$(cd "$(dirname "$script_source")" 2>/dev/null && pwd)/uninstall.sh"
        fi
        if [[ -n "$uninstall_script" && -f "$uninstall_script" ]]; then
          exec bash "$uninstall_script" "$@"
        else
          require_command curl
          curl -fsSL "https://raw.githubusercontent.com/andyg-0/hdhr-open/${REPOSITORY_REF:-main}/deploy/uninstall.sh" | bash -s -- "$@"
          exit $?
        fi
        ;;
      -h|--help)
        printf 'HDHR Open Linux Installer\n\n'
        printf 'Usage: install.sh [options]\n\n'
        printf 'Options:\n'
        printf '  --api-url URL     Set PUBLIC_API_BASE_URL for the frontend (default: http://<lan-ip>:8000)\n'
        printf '  --uninstall       Uninstall HDHR Open services and cleanup files (delegates to uninstall.sh)\n'
        printf '  -h, --help        Show this help message\n\n'
        printf 'Environment variables:\n'
        printf '  HDHROPEN_INSTALL_DIR           Custom install destination (default: ~/hdhr-open)\n'
        printf '  HDHROPEN_PUBLIC_API_BASE_URL   Custom frontend backend API URL\n'
        exit 0
        ;;
      *)
        fail "Unknown option '$1'. Use --help for usage."
        ;;
    esac
  done
}

detect_install_user() {
  if [[ "${EUID}" -eq 0 ]]; then
    fail "Run this as the non-root account that should run HDHR Open; the installer will request sudo when needed."
  fi

  INSTALL_USER="$(id -un)"
  if [[ -z "${INSTALL_HOME:-}" ]]; then
    if command -v getent >/dev/null 2>&1; then
      INSTALL_HOME="$(getent passwd "$INSTALL_USER" 2>/dev/null | cut -d: -f6 || true)"
    fi
    if [[ -z "${INSTALL_HOME:-}" ]]; then
      INSTALL_HOME="${HOME:-}"
    fi
  fi
  [[ -n "$INSTALL_HOME" && -d "$INSTALL_HOME" ]] || fail "Could not determine the home directory for $INSTALL_USER."

  INSTALL_DIR="${HDHROPEN_INSTALL_DIR:-$INSTALL_HOME/hdhr-open}"
  BACKEND_DIR="$INSTALL_DIR/backend"
  FRONTEND_DIR="$INSTALL_DIR/frontend"
}

validate_platform() {
  [[ -r "$OS_RELEASE_FILE" ]] || fail "Cannot read $OS_RELEASE_FILE to identify this Linux distribution."
  # shellcheck disable=SC1090
  source "$OS_RELEASE_FILE"

  local is_debian_like=false
  case "${ID:-}" in
    debian|ubuntu|raspbian|pop|linuxmint|elementary|zorin|armbian|dietpi|devuan|kali|pureos|tuxedo|neon)
      is_debian_like=true
      ;;
    *)
      for like in ${ID_LIKE:-}; do
        if [[ "$like" == "debian" || "$like" == "ubuntu" ]]; then
          is_debian_like=true
          break
        fi
      done
      ;;
  esac

  if [[ "$is_debian_like" != true ]] && command -v apt-get >/dev/null 2>&1; then
    is_debian_like=true
  fi

  if [[ "$is_debian_like" != true ]]; then
    fail "Unsupported distribution '${ID:-unknown}'. HDHR Open's installer supports Debian, Ubuntu, Raspberry Pi OS, and other Debian-based distributions."
  fi

  case "$(uname -m)" in
    x86_64|aarch64|arm64|armv7l) ;;
    *) fail "Unsupported architecture '$(uname -m)'. Supported: x86_64, aarch64, arm64, armv7l." ;;
  esac
}

install_system_dependencies() {
  info "Installing system dependencies"
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl gnupg git build-essential python3

  node_is_recent || install_nodejs
}

node_is_recent() {
  command -v node >/dev/null 2>&1 || return 1
  local version
  version="$(node --version)"
  printf '%s\n' "$NODE_MIN_VERSION" "${version#v}" | sort -V -C
}

# Configures NodeSource's apt repo by hand (GPG key + explicit sources.list
# entry) instead of piping their setup script into `sudo bash`, so we're
# never executing an unreviewed remote script as root. This follows
# NodeSource's own documented manual-install steps, adapted to verify the
# key before trusting it.
install_nodejs() {
  info "Installing Node.js ${NODE_MAJOR}.x"

  local key_tmp
  key_tmp="$(mktemp)"
  require_command curl
  curl -fsSL "$NODE_GPG_KEY_URL" -o "$key_tmp" || { rm -f "$key_tmp"; fail "Failed to download the NodeSource signing key from $NODE_GPG_KEY_URL"; }
  [[ -s "$key_tmp" ]] || { rm -f "$key_tmp"; fail "Downloaded NodeSource signing key is empty."; }

  require_command gpg
  local keyring_tmp
  keyring_tmp="$(mktemp)"
  # `gpg --dearmor` fails on anything that isn't a well-formed ASCII-armored
  # OpenPGP key, so a successful conversion is itself a validity check —
  # this isn't blind trust of whatever curl happened to return.
  if ! gpg --dearmor <"$key_tmp" >"$keyring_tmp" 2>/dev/null; then
    rm -f "$key_tmp" "$keyring_tmp"
    fail "Downloaded NodeSource signing key is not a valid GPG key."
  fi
  rm -f "$key_tmp"

  sudo install -d -m 755 "$(dirname "$NODE_KEYRING")"
  sudo install -m 644 "$keyring_tmp" "$NODE_KEYRING"
  rm -f "$keyring_tmp"

  local node_arch
  node_arch="$(dpkg --print-architecture)"
  printf 'deb [arch=%s signed-by=%s] https://deb.nodesource.com/node_%s.x nodistro main\n' \
    "$node_arch" "$NODE_KEYRING" "$NODE_MAJOR" | sudo tee /etc/apt/sources.list.d/nodesource.list >/dev/null

  sudo apt-get update
  sudo apt-get install -y nodejs
}

# Installs uv from a pinned GitHub release tarball, verified against its
# published sha256 checksum, instead of piping astral.sh's install script
# into `sh`. Mirrors what astral-sh/setup-uv@v4 already does under the hood
# in CI.
install_uv() {
  if [[ -x "$INSTALL_HOME/.local/bin/uv" ]]; then
    export PATH="$INSTALL_HOME/.local/bin:$PATH"
    require_command uv
    return
  fi

  info "Installing uv $UV_VERSION"
  require_command curl
  require_command sha256sum
  require_command tar

  local target
  case "$(uname -m)" in
    x86_64) target="x86_64-unknown-linux-gnu" ;;
    aarch64|arm64) target="aarch64-unknown-linux-gnu" ;;
    armv7l) target="armv7-unknown-linux-gnueabihf" ;;
    *) fail "Unsupported architecture for uv install: $(uname -m)" ;;
  esac

  local base_url="https://github.com/astral-sh/uv/releases/download/$UV_VERSION"
  local archive="uv-$target.tar.gz"
  local workdir
  workdir="$(mktemp -d)"

  curl -fsSL -o "$workdir/$archive" "$base_url/$archive" || { rm -rf "$workdir"; fail "Failed to download uv archive from $base_url/$archive"; }
  curl -fsSL -o "$workdir/$archive.sha256" "$base_url/$archive.sha256" || { rm -rf "$workdir"; fail "Failed to download uv checksum from $base_url/$archive.sha256"; }
  (cd "$workdir" && sha256sum -c "$archive.sha256") || { rm -rf "$workdir"; fail "uv archive checksum verification failed."; }
  tar -xzf "$workdir/$archive" -C "$workdir" || { rm -rf "$workdir"; fail "Failed to extract uv archive."; }

  mkdir -p "$INSTALL_HOME/.local/bin"
  install -m 755 "$workdir/uv-$target/uv" "$workdir/uv-$target/uvx" "$INSTALL_HOME/.local/bin/"
  rm -rf "$workdir"

  export PATH="$INSTALL_HOME/.local/bin:$PATH"
  require_command uv
}

# Prints the newest vX.Y.Z tag on the remote $1 (pre-releases left out).
latest_release_tag() {
  git ls-remote --tags --refs "$1" 'v*' | sed 's#.*refs/tags/##' |
    grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1 || true
}

# Sets TARGET_KIND (branch or tag) and TARGET_REF: HDHROPEN_REPOSITORY_REF
# when it is set, otherwise the newest release (stable) or main (edge).
resolve_target() {
  local remote="$1"
  if [[ -n "$REPOSITORY_REF" ]]; then
    TARGET_KIND=branch
    TARGET_REF="$REPOSITORY_REF"
    return
  fi
  case "$CHANNEL" in
  edge)
    TARGET_KIND=branch
    TARGET_REF=main
    ;;
  stable)
    TARGET_KIND=tag
    TARGET_REF="$(latest_release_tag "$remote")"
    [[ -n "$TARGET_REF" ]] || fail "No release found at $remote.  Set HDHROPEN_CHANNEL=edge to follow main instead."
    ;;
  *) fail "HDHROPEN_CHANNEL must be stable or edge (got '$CHANNEL')." ;;
  esac
}

# Moves the checkout in $1 to the target, but never backwards: database
# migrations can't be undone, so an install that is already newer than the
# target (one that followed main, say) stays put until the target catches up.
checkout_target() {
  local dir="$1" target head new
  if [[ "$TARGET_KIND" == branch ]]; then
    git -C "$dir" fetch --quiet origin "+refs/heads/$TARGET_REF:refs/remotes/origin/$TARGET_REF"
    target="refs/remotes/origin/$TARGET_REF"
  else
    git -C "$dir" fetch --quiet origin "+refs/tags/$TARGET_REF:refs/tags/$TARGET_REF"
    target="refs/tags/$TARGET_REF"
  fi
  head="$(git -C "$dir" rev-parse HEAD)"
  new="$(git -C "$dir" rev-parse "$target^{commit}")"
  if [[ "$head" != "$new" ]]; then
    if git -C "$dir" merge-base --is-ancestor "$new" "$head"; then
      printf 'This install is newer than %s, so it stays on %s until a newer one is out.\n' \
        "$TARGET_REF" "$(git -C "$dir" describe --tags --always)"
      return
    fi
    git -C "$dir" merge-base --is-ancestor "$head" "$new" ||
      fail "$dir has commits that $TARGET_REF doesn't.  Set HDHROPEN_REPOSITORY_REF to the branch it follows."
  fi
  if [[ "$TARGET_KIND" == branch ]]; then
    git -C "$dir" checkout --quiet -B "$TARGET_REF" "$target"
  else
    git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$target"
  fi
}

sync_repository() {
  info "Fetching HDHR Open"
  if [[ -e "$INSTALL_DIR" && ! -d "$INSTALL_DIR/.git" ]]; then
    fail "$INSTALL_DIR already exists but is not an HDHR Open Git checkout. Move it aside or set HDHROPEN_INSTALL_DIR."
  fi

  if [[ -d "$INSTALL_DIR/.git" ]]; then
    resolve_target "$(git -C "$INSTALL_DIR" remote get-url origin)"
    checkout_target "$INSTALL_DIR"
  else
    resolve_target "$REPOSITORY_URL"
    git -c advice.detachedHead=false clone --quiet --branch "$TARGET_REF" --single-branch "$REPOSITORY_URL" "$INSTALL_DIR"
  fi
  printf 'Using %s\n' "$TARGET_REF"
}

set_env_value() {
  local file="$1"
  local key="$2"
  local value="$3"
  python3 - "$file" "$key" "$value" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
key = sys.argv[2]
value = sys.argv[3]
prefix = f"{key}="
lines = path.read_text().splitlines()
for index, line in enumerate(lines):
    if line.startswith(prefix):
        lines[index] = prefix + value
        break
else:
    lines.append(prefix + value)
path.write_text("\n".join(lines) + "\n")
PY
}

get_env_value() {
  local file="$1" key="$2"
  if [[ -f "$file" ]]; then
    grep -E "^${key}=" "$file" 2>/dev/null | tail -n 1 | cut -d= -f2- || true
  fi
}

detect_system_timezone() {
  local tz=""
  if command -v timedatectl >/dev/null 2>&1; then
    tz="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
  fi
  if [[ -z "$tz" && -f /etc/timezone ]]; then
    tz="$(cat /etc/timezone 2>/dev/null || true)"
  fi
  if [[ -z "$tz" && -L /etc/localtime ]]; then
    tz="$(readlink /etc/localtime 2>/dev/null | sed 's#.*/zoneinfo/##' || true)"
  fi
  printf '%s' "${tz:-UTC}"
}

detect_primary_lan_ip() {
  local addresses addr addr_list
  addresses="$(hostname -I 2>/dev/null || true)"
  if [[ -n "$addresses" ]]; then
    IFS=' ' read -ra addr_list <<<"$addresses"
    for addr in "${addr_list[@]}"; do
      if [[ "$addr" != *:* && "$addr" != 127.* ]]; then
        printf '%s' "$addr"
        return
      fi
    done
  fi
}

detect_default_api_url() {
  if [[ -n "${CUSTOM_API_URL:-}" ]]; then
    printf '%s' "$CUSTOM_API_URL"
    return
  fi
  if [[ -n "${HDHROPEN_PUBLIC_API_BASE_URL:-}" ]]; then
    printf '%s' "$HDHROPEN_PUBLIC_API_BASE_URL"
    return
  fi
  local lan_ip
  lan_ip="$(detect_primary_lan_ip)"
  if [[ -n "$lan_ip" ]]; then
    printf 'http://%s:8000' "$lan_ip"
  else
    printf 'http://localhost:8000'
  fi
}

configure_timezone_and_cors() {
  local timezone default_tz api_url
  [[ -r /dev/tty ]] || fail "First-run configuration needs an interactive terminal. Run the installer from a terminal session, or pre-populate backend/.env and frontend/.env yourself."
  default_tz="$(detect_system_timezone)"
  read -r -p "Timezone [$default_tz]: " timezone </dev/tty
  timezone="${timezone:-$default_tz}"
  set_env_value "$BACKEND_DIR/.env" TIMEZONE "$timezone"

  api_url="$(detect_default_api_url)"
  if [[ -z "${CUSTOM_API_URL:-}" && -z "${HDHROPEN_PUBLIC_API_BASE_URL:-}" ]]; then
    local input
    read -r -p "Frontend API Base URL [$api_url]: " input </dev/tty
    api_url="${input:-$api_url}"
  fi
  set_env_value "$FRONTEND_DIR/.env" PUBLIC_API_BASE_URL "$api_url"
  # CORS_ORIGIN must match wherever the browser actually loads the frontend
  # from — same reasoning as docker-compose.yml's CORS_ORIGIN override.
  local frontend_origin="${api_url%:8000}:3000"
  set_env_value "$BACKEND_DIR/.env" CORS_ORIGIN "$frontend_origin"
}

prepare_configuration() {
  local first_install=false
  if [[ ! -f "$BACKEND_DIR/.env" ]]; then
    cp "$BACKEND_DIR/.env.example" "$BACKEND_DIR/.env"
    first_install=true
  fi
  if [[ ! -f "$FRONTEND_DIR/.env" ]]; then
    cp "$FRONTEND_DIR/.env.example" "$FRONTEND_DIR/.env"
  fi
  chmod 600 "$BACKEND_DIR/.env"

  # Ensure PUBLIC_API_BASE_URL has a working value on upgrade or non-interactive installs.
  local current_api_url
  current_api_url="$(get_env_value "$FRONTEND_DIR/.env" PUBLIC_API_BASE_URL)"
  if [[ -n "${CUSTOM_API_URL:-}" || -n "${HDHROPEN_PUBLIC_API_BASE_URL:-}" ]]; then
    set_env_value "$FRONTEND_DIR/.env" PUBLIC_API_BASE_URL "$(detect_default_api_url)"
  elif [[ -z "$current_api_url" && "$first_install" != true ]]; then
    set_env_value "$FRONTEND_DIR/.env" PUBLIC_API_BASE_URL "$(detect_default_api_url)"
  fi

  printf '%s' "$first_install"
}

build_application() {
  info "Installing application dependencies"
  (cd "$BACKEND_DIR" && uv sync)
  (cd "$FRONTEND_DIR" && npm ci && npm run build)
}

render_service_units() {
  local service template temporary api_base_url
  api_base_url="$(get_env_value "$FRONTEND_DIR/.env" PUBLIC_API_BASE_URL)"
  api_base_url="${api_base_url:-$(detect_default_api_url)}"

  for service in hdhr-open-backend hdhr-open-frontend; do
    template="$INSTALL_DIR/deploy/$service.service"
    temporary="$(mktemp)"
    python3 - "$template" "$temporary" "$INSTALL_USER" "$BACKEND_DIR" "$FRONTEND_DIR" "$api_base_url" <<'PY'
from pathlib import Path
import sys

template = Path(sys.argv[1])
destination = Path(sys.argv[2])
user = sys.argv[3]
backend = sys.argv[4]
frontend = sys.argv[5]
api_base_url = sys.argv[6]

content = template.read_text()
content = content.replace("__HDHROPEN_USER__", user)
content = content.replace("__HDHROPEN_BACKEND_DIR__", backend)
content = content.replace("__HDHROPEN_FRONTEND_DIR__", frontend)
content = content.replace("__HDHROPEN_PUBLIC_API_BASE_URL__", api_base_url)
destination.write_text(content)
PY
    sudo install -m 644 "$temporary" "$SYSTEMD_DIR/$service.service"
    rm -f "$temporary"
  done

  sudo systemctl daemon-reload
  sudo systemctl enable --now hdhr-open-backend.service hdhr-open-frontend.service
}

wait_for_health() {
  info "Waiting for the backend health check"
  for _ in $(seq 1 30); do
    if curl -fsS http://127.0.0.1:8000/api/health >/dev/null; then
      return
    fi
    sleep 2
  done
  sudo systemctl --no-pager --full status hdhr-open-backend.service || true
  fail "The backend did not become healthy. Review the service logs above."
}

print_completion() {
  local addresses addr api_base
  addresses="$(hostname -I 2>/dev/null || true)"
  api_base="$(get_env_value "$FRONTEND_DIR/.env" PUBLIC_API_BASE_URL)"
  printf '\nHDHR Open is running at http://localhost:3000\n'
  if [[ -n "$addresses" ]]; then
    for addr in $addresses; do
      if [[ "$addr" != *:* && "$addr" != 127.* ]]; then
        printf 'LAN access:      http://%s:3000\n' "$addr"
      fi
    done
  fi
  if [[ -n "$api_base" ]]; then
    printf 'Frontend API:    %s\n' "$api_base"
  fi
  printf 'Manage services: sudo systemctl status hdhr-open-backend hdhr-open-frontend\n'
  printf 'View logs:       journalctl -u hdhr-open-backend -u hdhr-open-frontend -f\n'
  printf 'Configuration:   %s/backend/.env and %s/frontend/.env\n' "$INSTALL_DIR" "$INSTALL_DIR"
  printf 'Hardware transcoding: disabled by default — see https://andyg-0.github.io/hdhr-open/hardware-acceleration/\n'
  printf 'Rerun this installer later to fast-forward, rebuild, and restart HDHR Open.\n'
}

# Earlier versions let the service user run deploy/restart.sh as root without a
# password. Nothing used it, and the service user can write that file, so it
# amounted to passwordless root. Upgrades take the rule back out.
remove_legacy_sudoers_rule() {
  sudo rm -f /etc/sudoers.d/hdhr-open-restart
}

main() {
  parse_args "$@"
  require_command sudo
  sudo -v
  detect_install_user
  validate_platform
  install_system_dependencies
  install_uv
  sync_repository
  local first_install
  first_install="$(prepare_configuration)"
  build_application
  if [[ "$first_install" == true ]]; then
    info "First-run configuration"
    configure_timezone_and_cors
  fi
  render_service_units
  remove_legacy_sudoers_rule
  wait_for_health
  print_completion
}

if [[ "${BASH_SOURCE[0]:-}" == "${0:-}" || "${#BASH_SOURCE[@]}" -eq 0 ]]; then
  main "$@"
fi
