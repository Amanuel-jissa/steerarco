#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "$#" -ne 1 ]; then printf 'Usage: scripts/evaluation-run.sh /absolute/config-directory\n' >&2; exit 2; fi
evaluation_venv="${STEERARCO_EVALUATION_VENV:-$(pwd)/.venv-evaluation}"
export PYTHONPATH="$(pwd)/backend"
exec "$evaluation_venv/bin/python" -m steerarco.evaluation.run_local --directory "$1"
