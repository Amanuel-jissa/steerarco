#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
STEERARCO_PLATFORM="$(scripts/dev-platform.sh)"
export STEERARCO_PLATFORM
if [ -z "${STEERARCO_CA_BUNDLE:-}" ]; then
  case "$(uname -s)" in
    Darwin) export STEERARCO_CA_BUNDLE=/etc/ssl/cert.pem ;;
    *) export STEERARCO_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt ;;
  esac
fi
if [ ! -r "$STEERARCO_CA_BUNDLE" ]; then
  printf 'Cannot read the build CA bundle: %s\nSet STEERARCO_CA_BUNDLE to a PEM certificate bundle. TLS verification is required.\n' "$STEERARCO_CA_BUNDLE" >&2
  exit 1
fi
scripts/stage-build-ca.sh
exec scripts/dev-docker.sh compose "$@"
