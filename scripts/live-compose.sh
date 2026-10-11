#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
STEERARCO_PLATFORM="$(scripts/dev-platform.sh)"
export STEERARCO_PLATFORM
export STEERARCO_SOURCE_COMMIT="${STEERARCO_SOURCE_COMMIT:-$(git rev-parse HEAD)}"
export STEERARCO_LIVE_CONFIG_DIR="${STEERARCO_LIVE_CONFIG_DIR:-$(pwd)/.local/live}"
live_project="${STEERARCO_LIVE_PROJECT:-steerarco-live-test}"
if [[ ! "$live_project" =~ ^steerarco-live[a-z0-9_-]*$ ]]; then
  printf 'STEERARCO_LIVE_PROJECT must begin with steerarco-live and contain lowercase letters, digits, underscore or hyphen.\n' >&2
  exit 1
fi
if [ -z "${STEERARCO_CA_BUNDLE:-}" ]; then
  case "$(uname -s)" in
    Darwin) export STEERARCO_CA_BUNDLE=/etc/ssl/cert.pem ;;
    *) export STEERARCO_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt ;;
  esac
fi
if [ ! -r "$STEERARCO_CA_BUNDLE" ]; then
  printf 'Set STEERARCO_CA_BUNDLE to a readable combined PEM trust bundle; TLS verification is required.\n' >&2
  exit 1
fi
scripts/stage-build-ca.sh
if [ "${1:-}" = init-config ]; then
  # A local configuration generator needs only the pinned Python base, no host
  # Python/dependencies and no network. It never prints generated credentials.
  umask 077
  mkdir -p "$STEERARCO_LIVE_CONFIG_DIR"
  chmod 0700 "$STEERARCO_LIVE_CONFIG_DIR"
  live_python_image="$(sed -n 's/^FROM \(python:[^ ]*\).*$/\1/p' Dockerfile)"
  scripts/dev-docker.sh run --rm -i --platform "$STEERARCO_PLATFORM" \
    --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --user "$(id -u):$(id -g)" \
    --mount "type=bind,src=$STEERARCO_LIVE_CONFIG_DIR,dst=/config" \
    --mount "type=bind,src=$(pwd)/examples/live,dst=/examples,readonly" \
    "$live_python_image" python -B - <<'PY'
import base64,json,os,secrets
from pathlib import Path
from uuid import uuid4

root=Path('/config')
operator=root/'operator-config.json'
if not operator.exists():
    value=json.loads(Path('/examples/operator-config.json.example').read_text())
    for key in ('tenant_id','principal_id','client_id','contact_id','service_principal_id'):
        value[key]=str(uuid4())
    operator.write_text(json.dumps(value,indent=2)+'\n')
    # Only this nonsecret identity/ceiling document is mounted into UID10001.
    operator.chmod(0o644)
value=json.loads(operator.read_text())
secret_file=root/'credentials.json'
if secret_file.exists():
    credentials=json.loads(secret_file.read_text())
else:
    credentials={name:secrets.token_hex(32) for name in ('postgres','api','broker','writer','janitor','store_token','broker_token','challenge_secret')}
    credentials['connection_key']=base64.b64encode(secrets.token_bytes(32)).decode()
    secret_file.write_text(json.dumps(credentials,sort_keys=True)+'\n')
    secret_file.chmod(0o600)
def write(name,entries):
    target=root/name
    if target.exists():
        return # Repetition preserves operator edits and existing secrets.
    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as stream:
        for key,item in entries.items():
            if '\n' in item or '\r' in item or '\x00' in item:
                raise SystemExit('Invalid configuration field; no secret values logged.')
            stream.write(key+'='+item+'\n')
common={'STEERARCO_MODE':'live-tenant','HTTP_PROXY':'','HTTPS_PROXY':'','ALL_PROXY':'',
        'http_proxy':'','https_proxy':'','all_proxy':'','NO_PROXY':'localhost,127.0.0.1,postgres,writer,connected-broker,api',
        'no_proxy':'localhost,127.0.0.1,postgres,writer,connected-broker,api'}
write('postgres.env',{'POSTGRES_DB':'steerarco_live','POSTGRES_USER':'postgres','POSTGRES_PASSWORD':credentials['postgres']})
write('init.env',{'STEERARCO_MODE':'live-tenant','STEERARCO_ADMIN_DATABASE_URL':'postgresql://postgres:'+credentials['postgres']+'@postgres/steerarco_live',
    'STEERARCO_INIT_CREDENTIALS_JSON':json.dumps({role:credentials[role] for role in ('api','broker','writer','janitor')},separators=(',',':'))})
for role in ('api','writer','janitor'):
    entries={**common,'DATABASE_URL':'postgresql://live_'+role+':'+credentials[role]+'@postgres/steerarco_live'}
    if role in ('api','writer'):
        entries.update(STEERARCO_STORE_URL='http://writer:8092',STEERARCO_STORE_TOKEN=credentials['store_token'])
    if role in ('writer','janitor'):
        entries['STEERARCO_STORE_ROOT']='/data'
    if role=='api':
        entries.update(STEERARCO_OIDC_ISSUER=value['issuer'],STEERARCO_OIDC_AUDIENCE='steerarco-test',
            STEERARCO_OIDC_JWKS_URL=value['issuer'].rstrip('/')+'/.well-known/jwks.json',
            STEERARCO_CHALLENGE_SECRET=credentials['challenge_secret'],STEERARCO_CONNECTION_KEY=credentials['connection_key'],
            STEERARCO_CONNECTED_BROKER_URL='http://connected-broker:8098',STEERARCO_CONNECTED_BROKER_TOKEN=credentials['broker_token'])
    write(role+'.env',entries)
write('broker.env',{**common,'STEERARCO_CONNECTED_BROKER_DSN':'postgresql://live_broker:'+credentials['broker']+'@postgres/steerarco_live',
    'STEERARCO_CONNECTED_BROKER_TOKEN':credentials['broker_token'],
    'STEERARCO_CONNECTED_SERVICE_ACTORS':json.dumps({value['tenant_id']:value['service_principal_id']},separators=(',',':')),
    'STEERARCO_STORE_URL':'http://writer:8092','STEERARCO_STORE_TOKEN':credentials['store_token'],
    'STEERARCO_CONNECTION_KEY':credentials['connection_key']})
print('Protected test configuration retained/prepared. Edit the operator identity and OIDC issuer/audience/JWKS fields before authenticated use. Provider connectors remain disabled in the generated operator configuration.')
PY
  exit 0
fi
if [ "$#" = 0 ]; then
  printf 'Usage: scripts/live-compose.sh init-config | config --quiet | build api | up -d --wait | ps | down\n' >&2
  exit 1
fi
for live_file in postgres.env init.env api.env broker.env writer.env janitor.env operator-config.json; do
  if [ ! -r "$STEERARCO_LIVE_CONFIG_DIR/$live_file" ]; then
    printf 'Missing protected live configuration file: %s. Run scripts/live-compose.sh init-config; see docs/LIVE_RUNTIME.md.\n' "$live_file" >&2
    exit 1
  fi
done
exec scripts/dev-docker.sh compose --project-name "$live_project" --file compose.live.yaml "$@"
