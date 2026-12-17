#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

log() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage: bash docker-up.sh [options]

Options:
  --no-build, -n   Do not rebuild the image before starting
  -h, --help       Show this help
EOF
}

build_flag="--build"
for arg in "$@"; do
    case "$arg" in
        --no-build|-n) build_flag="" ;;
        -h|--help)
            usage
            exit 0
            ;;
        *) die "Unknown option: $arg" ;;
    esac
done

command -v docker >/dev/null 2>&1 || die "Docker is not installed. Install Docker Engine and the Compose plugin first."
docker info >/dev/null 2>&1 || die "Docker daemon is not running. Start it with: sudo systemctl start docker"
docker compose version >/dev/null 2>&1 || die "Docker Compose plugin is not available. Install docker-compose-plugin."

random_token() {
    local bytes="$1"
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -base64 "$bytes" | tr '+/' '-_' | tr -d '=\n'
    else
        head -c "$bytes" /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n'
    fi
}

if [ ! -f .env.docker ]; then
    [ -f .env.docker.example ] || die ".env.docker.example not found. Cannot create .env.docker."
    log "Creating .env.docker from .env.docker.example with random secrets..."
    content="$(cat .env.docker.example)"
    content="${content//change-me-to-a-long-random-string/$(random_token 48)}"
    content="${content//change-me-too/$(random_token 24)}"
    content="${content//change-me-as-well/$(random_token 18)}"
    printf '%s\n' "$content" > .env.docker
    chmod 600 .env.docker 2>/dev/null || true
fi

log "Starting Docker services..."
docker compose --env-file .env.docker up -d $build_flag
docker compose --env-file .env.docker ps

web_port="$(grep -E '^[[:space:]]*WEB_PORT[[:space:]]*=' .env.docker | tail -n 1 | cut -d= -f2 | tr -d '[:space:]')"
web_port="${web_port:-8011}"

log ""
log "The system is available at:"
log "  http://127.0.0.1:${web_port}/"
if command -v hostname >/dev/null 2>&1; then
    for ip in $(hostname -I 2>/dev/null || true); do
        [ -n "$ip" ] && log "  http://${ip}:${web_port}/"
    done
fi
log ""
log "Logs: docker compose --env-file .env.docker logs -f web"
log "Stop: bash stop-server.sh"
log "Note: for LAN access, add this server's IP to DJANGO_ALLOWED_HOSTS in .env.docker."
