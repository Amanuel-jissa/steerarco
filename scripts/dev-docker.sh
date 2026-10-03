#!/usr/bin/env bash
set -euo pipefail
# Docker Desktop's selected context locates its per-user Mac socket. Linux keeps
# the original local-daemon selection, including the managed cloud environment.
# Never change global context, Docker authentication, or registry configuration.
if [ "$(uname -s)" = Darwin ]; then
  exec docker "$@"
fi
exec env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH \
  docker --host=unix:///var/run/docker.sock "$@"
