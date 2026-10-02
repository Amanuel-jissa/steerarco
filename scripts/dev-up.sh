#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/dev-config.py
scripts/dev-compose.sh build api
scripts/dev-compose.sh up -d --wait --wait-timeout 120
printf 'SteerArco local fixture UI: http://127.0.0.1:%s\n' "${STEERARCO_PORT:-8000}"
printf 'Operator bootstrap file: .runtime/operator-bootstrap (human operator only)\n'
