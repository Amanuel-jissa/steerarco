#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export STEERARCO_SOURCE_COMMIT="${STEERARCO_SOURCE_COMMIT:-$(git rev-parse HEAD 2>/dev/null || printf 'working-tree')}"
if ! command -v docker >/dev/null 2>&1; then
  printf 'Docker is required. On an Apple Silicon Mac, install and open Docker Desktop for Apple silicon. See docs/MAC_SETUP.md.\n' >&2
  exit 1
fi
scripts/dev-docker.sh compose version >/dev/null
STEERARCO_PLATFORM="$(scripts/dev-platform.sh)"
export STEERARCO_PLATFORM
printf 'Starting SteerArco using native %s containers.\n' "$STEERARCO_PLATFORM"
# Reuse the pinned multi-architecture Python image from the application build.
# No host Python installation is needed, and bootstrap has no network access.
python_image="$(sed -n 's/^FROM \(python:[^ ]*\).*$/\1/p' Dockerfile)"
if [ -z "$python_image" ]; then
  printf 'Cannot find the pinned Python base image in Dockerfile.\n' >&2
  exit 1
fi
umask 077
mkdir -p .local .runtime
scripts/dev-docker.sh run --rm --platform "$STEERARCO_PLATFORM" \
  --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$(pwd)/scripts/dev-config.py,dst=/app/scripts/dev-config.py,readonly" \
  --mount "type=bind,src=$(pwd)/.local,dst=/app/.local" \
  --mount "type=bind,src=$(pwd)/.runtime,dst=/app/.runtime" \
  "$python_image" python -B /app/scripts/dev-config.py
scripts/dev-compose.sh build api
scripts/dev-compose.sh up -d --wait --wait-timeout 120
printf 'SteerArco local fixture UI: http://127.0.0.1:%s\n' "${STEERARCO_PORT:-8000}"
printf 'Operator bootstrap file: .runtime/operator-bootstrap (human operator only)\n'
