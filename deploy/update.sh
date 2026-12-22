#!/usr/bin/env bash
# Move a native HDHR Open installation to the newest release (or, with
# HDHROPEN_CHANNEL=edge, the latest code on main), rebuild both services, and
# restart them.  Safe to re-run; preserves backend/.env, frontend/.env, and
# storage.db.
#
# Run as the non-root account that owns the installation:
#   bash ~/hdhr-open/deploy/update.sh
#
# Or as a one-liner:
#   curl -fsSL https://raw.githubusercontent.com/andyg-0/hdhr-open/main/deploy/update.sh | bash
#
# Follow main instead of releases with HDHROPEN_CHANNEL=edge.
set -euo pipefail
IFS=$'\n\t'

# Which code to run: the newest release (HDHROPEN_CHANNEL=stable, the
# default) or main (HDHROPEN_CHANNEL=edge).  HDHROPEN_REPOSITORY_REF names a
# branch to follow instead of either.
readonly CHANNEL="${HDHROPEN_CHANNEL:-stable}"
readonly REPOSITORY_REF="${HDHROPEN_REPOSITORY_REF:-}"
TARGET_KIND=""
TARGET_REF=""
# Oldest version the frontend builds and runs on (frontend/package.json engines).
readonly NODE_MIN_VERSION="22.17.0"

INSTALL_HOME=""
INSTALL_DIR=""
BACKEND_DIR=""
FRONTEND_DIR=""

fail() {
  printf 'HDHR Open update failed: %s\n' "$*" >&2
  exit 1
}

info() {
  printf '\n==> %s\n' "$*"
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Missing required command: $1"
}

detect_install_user() {
  if [[ "${EUID}" -eq 0 ]]; then
    fail "Run this as the non-root account that owns the HDHR Open installation."
  fi
  INSTALL_HOME="$(getent passwd "$(id -un)" | cut -d: -f6)"
  [[ -n "$INSTALL_HOME" && -d "$INSTALL_HOME" ]] || fail "Could not determine home directory."
  INSTALL_DIR="${HDHROPEN_INSTALL_DIR:-$INSTALL_HOME/hdhr-open}"
  BACKEND_DIR="$INSTALL_DIR/backend"
  FRONTEND_DIR="$INSTALL_DIR/frontend"
}

check_install_dir() {
  [[ -d "$INSTALL_DIR/.git" ]] || fail "$INSTALL_DIR is not an HDHR Open Git checkout.  Set HDHROPEN_INSTALL_DIR or run install.sh first."
  [[ -f "$BACKEND_DIR/.env" ]] || fail "No backend/.env found in $INSTALL_DIR.  Run install.sh first."
}

check_node_version() {
  require_command node
  local version
  version="$(node --version)"
  printf '%s\n' "$NODE_MIN_VERSION" "${version#v}" | sort -V -C ||
    fail "Node.js $NODE_MIN_VERSION or newer is required (found $version).  Re-run install.sh to upgrade it."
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
  resolve_target "$(git -C "$INSTALL_DIR" remote get-url origin)"
  info "Fetching $TARGET_REF"
  checkout_target "$INSTALL_DIR"
}

build_application() {
  local uv_bin
  uv_bin="$(getent passwd "$(id -un)" | cut -d: -f6)/.local/bin/uv"
  PATH="$(dirname "$uv_bin"):$PATH"
  export PATH
  require_command uv

  info "Installing backend dependencies"
  (cd "$BACKEND_DIR" && uv sync)

  info "Building frontend"
  (cd "$FRONTEND_DIR" && npm ci && npm run build)
}

restart_services() {
  info "Restarting services"
  sudo systemctl restart hdhr-open-backend.service hdhr-open-frontend.service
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
  fail "The backend did not become healthy.  Review the service logs above."
}

print_completion() {
  local version
  version="$(cat "$INSTALL_DIR/VERSION" 2>/dev/null || echo 'unknown')"
  printf '\nHDHR Open updated to v%s and is running at http://localhost:3000\n' "$version"
  printf 'View logs: journalctl -u hdhr-open-backend -u hdhr-open-frontend -f\n'
}

main() {
  require_command sudo
  require_command git
  require_command curl
  sudo -v
  detect_install_user
  check_install_dir
  check_node_version
  sync_repository
  build_application
  restart_services
  wait_for_health
  print_completion
}

if [[ "${BASH_SOURCE[0]:-}" == "${0:-}" || "${#BASH_SOURCE[@]}" -eq 0 ]]; then
  main "$@"
fi
