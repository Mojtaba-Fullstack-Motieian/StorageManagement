#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

log() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage: bash docker-down.sh [options]

Options:
  --volumes, -v   Also delete PostgreSQL data and uploaded images
  -h, --help      Show this help
EOF
}

remove_volumes=""
for arg in "$@"; do
    case "$arg" in
        --volumes|-v) remove_volumes="--volumes" ;;
        -h|--help)
            usage
            exit 0
            ;;
        *) die "Unknown option: $arg" ;;
    esac
done

command -v docker >/dev/null 2>&1 || die "Docker is not installed."
docker info >/dev/null 2>&1 || die "Docker daemon is not running."
docker compose version >/dev/null 2>&1 || die "Docker Compose plugin is not available."

[ -f .env.docker ] || die ".env.docker not found. Nothing to stop for this project."

log "Stopping Docker services..."
docker compose --env-file .env.docker down $remove_volumes

if [ -n "$remove_volumes" ]; then
    log "Containers, PostgreSQL data, and uploaded images were removed."
else
    log "Containers stopped. PostgreSQL data and uploaded images were preserved."
fi
