#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if ! daemon_platform="$(scripts/dev-docker.sh info --format '{{.OSType}}/{{.Architecture}}')"; then
  printf 'Docker is not ready. On a Mac, open Docker Desktop and wait for its engine to start.\n' >&2
  exit 1
fi
case "$daemon_platform" in
  linux/x86_64|linux/amd64) native_platform=linux/amd64 ;;
  linux/aarch64|linux/arm64) native_platform=linux/arm64 ;;
  *) printf 'Unsupported Docker server platform: %s (requires Linux amd64 or arm64).\n' "$daemon_platform" >&2; exit 1 ;;
esac
if [ -n "${STEERARCO_PLATFORM:-}" ] && [ "$STEERARCO_PLATFORM" != "$native_platform" ]; then
  printf 'STEERARCO_PLATFORM=%s differs from the native Docker server %s. Unset it; CPU emulation is not supported.\n' "$STEERARCO_PLATFORM" "$native_platform" >&2
  exit 1
fi
printf '%s\n' "$native_platform"
