#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec scripts/dev-compose.sh -f compose.yaml -f compose.agent.yaml "$@"
