#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# The caller's Docker authentication config is preserved. Use the intended local daemon.
export STEERARCO_CA_BUNDLE="${STEERARCO_CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}"
exec env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH \
  docker --host=unix:///var/run/docker.sock compose "$@"
