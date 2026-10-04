#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source_revision="${1:-HEAD}"
checkout_root="$(mktemp -d "${TMPDIR:-/tmp}/steerarco-checkout.XXXXXXXX")"
evidence_root="${STEERARCO_FRESH_EVIDENCE_DIR:-$(pwd)/docs/evidence/fresh-checkout}"
case "$evidence_root" in /*) ;; *) evidence_root="$(pwd)/$evidence_root" ;; esac
mkdir -p "$evidence_root"
git rev-parse "$source_revision" > "$evidence_root/source-commit.txt"
export STEERARCO_SOURCE_COMMIT="$(cat "$evidence_root/source-commit.txt")"
# Only committed files enter the fresh startup. No local secrets, wheels, node_modules,
# generated assets, or database volumes are copied from the developer checkout.
git archive "$source_revision" | tar -x -C "$checkout_root"
export COMPOSE_PROJECT_NAME="steerarco-fresh-$(date +%s)"
export STEERARCO_PORT="${STEERARCO_FRESH_PORT:-18001}"
cleanup() {
  test_exit=$?
  case "$COMPOSE_PROJECT_NAME" in
    steerarco-fresh-*) ;;
    *) printf 'Refusing cleanup of unexpected Compose project\n' >&2; return 1 ;;
  esac
  (cd "$checkout_root" && scripts/dev-compose.sh logs --no-color > "$evidence_root/stack.log" 2>&1) || true
  if [ "${STEERARCO_FRESH_AGENT_BOUNDARY:-0}" = 1 ] && [ -f "$checkout_root/.local/agent.env" ]; then
    (cd "$checkout_root" && scripts/agent-compose.sh down --volumes > "$evidence_root/cleanup.log" 2>&1) || true
  else
    (cd "$checkout_root" && scripts/dev-compose.sh down --volumes > "$evidence_root/cleanup.log" 2>&1) || true
  fi
  if [ "$test_exit" -ne 0 ]; then
    printf 'FAIL fresh checkout; exit=%s. Inspect captured logs.\n' "$test_exit" > "$evidence_root/status.txt"
  fi
  if [ -d "$checkout_root/reports" ]; then cp -R "$checkout_root/reports" "$evidence_root/"; fi
  rm -rf "$checkout_root"
}
trap cleanup EXIT
cd "$checkout_root"
scripts/dev-up.sh > "$evidence_root/startup.log" 2>&1
python3 - "$STEERARCO_PORT" <<'PY' > "$evidence_root/http.log"
import json,sys,urllib.request
base='http://127.0.0.1:'+sys.argv[1]
for path in ('/health','/'):
    with urllib.request.urlopen(base+path,timeout=10) as response:
        body=response.read()
        assert response.status==200 and body
        print(json.dumps({'path':path,'status':response.status,'bytes':len(body)}))
PY
python3 scripts/acceptance-isolation.py > "$evidence_root/isolation.log" 2>&1
if [ "${STEERARCO_FRESH_AGENT_BOUNDARY:-0}" = 1 ]; then
  # Physical one-shot boundary probes use nonsecret fixture configuration only.
  # No model bridge is started and no task/model/provider request is dispatched.
  export STEERARCO_AGENT_ROOT="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  python3 - <<'PY'
from pathlib import Path
for name, body in (
    ('agent.env', 'STEERARCO_AGENT_TOKEN=boundary-probe-fixture\n'),
    ('model-bridge.env', 'STEERARCO_MODEL_API_KEY=boundary-probe-fixture\nSTEERARCO_MODEL_NAME=boundary-probe-fixture\n'),
):
    path = Path('.local') / name
    with path.open('x') as stream:
        stream.write(body)
    path.chmod(0o600)
PY
  python3 scripts/acceptance-agent-isolation.py > "$evidence_root/agent-isolation.log" 2>&1
fi
# Browser dependencies are installed afresh from the lock file.
npm ci --prefix client > "$evidence_root/npm-install.log" 2>&1
npm run build --prefix client > "$evidence_root/client-build.log" 2>&1
python3 scripts/acceptance-deployed-source.py > "$evidence_root/deployed-source.log" 2>&1
export STEERARCO_BROWSER_URL="http://127.0.0.1:$STEERARCO_PORT"
# A prior development login must not override this fresh stack's generated key.
unset STEERARCO_OPERATOR_KEY STEERARCO_OPERATOR_KEY_FILE
npm run test:browser --prefix client > "$evidence_root/browser.log" 2>&1
python3 - <<'PY'
import json
from pathlib import Path
report = json.loads(Path('reports/browser-results.json').read_text())
assert report.get('stats',{}).get('skipped',0)==0, 'NOT_RUN: browser assertions were skipped'
PY
printf 'PASS fresh checkout at %s\n' "$(cat "$evidence_root/source-commit.txt")" > "$evidence_root/status.txt"
printf 'Fresh-checkout evidence: %s\n' "$evidence_root"
