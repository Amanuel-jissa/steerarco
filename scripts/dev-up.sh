#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export STEERARCO_SOURCE_COMMIT="${STEERARCO_SOURCE_COMMIT:-$(git rev-parse HEAD 2>/dev/null || printf 'working-tree')}"
python3 scripts/dev-config.py
scripts/dev-compose.sh build api
scripts/dev-compose.sh up -d --wait --wait-timeout 120
printf 'SteerArco local fixture UI: http://127.0.0.1:%s\n' "${STEERARCO_PORT:-8000}"
printf 'Operator bootstrap file: .runtime/operator-bootstrap (human operator only)\n'
