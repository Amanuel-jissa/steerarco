#!/usr/bin/env bash
# Fresh SIMULATOR application; never resets a database or existing configuration.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "$#" -lt 1 ]; then
  printf 'Usage: scripts/evaluation-setup.sh /absolute/NEW/config-directory [bootstrap options]\n' >&2
  exit 2
fi
: "${STEERARCO_TEST_ADMIN_DSN:?Set a disposable loopback PostgreSQL 18 admin DSN}"
evaluation_output="$1"
shift
case "$evaluation_output" in /*) ;; *) printf 'An absolute NEW configuration path is required\n' >&2; exit 2 ;; esac
if [ -e "$evaluation_output" ]; then printf 'Existing evaluation state is preserved; choose a NEW directory\n' >&2; exit 2; fi
evaluation_python="${STEERARCO_PYTHON:-python3.12}"
evaluation_venv="${STEERARCO_EVALUATION_VENV:-$(pwd)/.venv-evaluation}"
"$evaluation_python" -c 'import sys; assert sys.version_info[:2] == (3, 12), "CPython 3.12 required"'
node -e 'if (process.versions.node.split(".")[0] !== "24") throw Error("Node 24 required")'
if [ ! -d "$evaluation_venv" ]; then "$evaluation_python" -m venv "$evaluation_venv"; fi
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-$evaluation_venv/pip-cache}"
export npm_config_cache="${npm_config_cache:-$evaluation_venv/npm-cache}"
"$evaluation_venv/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary=:all: -r requirements.lock -r requirements-test.lock
npm ci --prefix client --no-audit --no-fund
npm run build --prefix client
PYTHONPATH="$(pwd)/backend" "$evaluation_venv/bin/python" -m steerarco.evaluation.bootstrap --output "$evaluation_output" "$@"
printf 'Start with: STEERARCO_EVALUATION_VENV=%q scripts/evaluation-run.sh %q\n' "$evaluation_venv" "$evaluation_output"
