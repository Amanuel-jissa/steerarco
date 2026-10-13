#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(pwd)"
# Bash 3.2 compatible (the macOS system Bash): no associative arrays, no
# ${var,,}, no mapfile and no expansion of possibly empty arrays.

# A live installation is identified by its Compose project, protected settings
# folder and loopback port. init-config and remember record them once in
# .local/live-install.env (no secrets; parsed as data, never sourced), so later
# commands need no `export` lines. backend/steerarco/live_settings.py applies
# the same rules for the Python helpers; tests/unit/test_live_settings.py keeps
# both in step.
remembered_file="$root/.local/live-install.env"
setting_keys="STEERARCO_LIVE_PROJECT STEERARCO_LIVE_CONFIG_DIR STEERARCO_LIVE_PORT"
required_files="postgres.env init.env api.env broker.env writer.env janitor.env operator-config.json"

fail() { printf '%s\n' "$*" >&2; exit 1; }

usage() {
  cat >&2 <<'TEXT'
Usage: scripts/live-compose.sh COMMAND

  init-config [--project NAME] [--config-dir DIR] [--port PORT]
                      Create protected settings once and remember them
  remember [--project NAME] [--config-dir DIR] [--port PORT]
                      Record an existing installation for this checkout
  settings            Show which installation commands will use
  doctor              Check Docker, ports, network space and settings
  google-setup        Run the Google setup wizard for this installation
  reconcile ARGS      Inspect or settle an uncertain connected operation
  config --quiet | build api | up -d --wait | ps | logs | stop | down
                      Docker Compose commands for this installation
TEXT
  exit 1
}

default_for() {
  case "$1" in
    STEERARCO_LIVE_PROJECT) printf 'steerarco-live-test' ;;
    STEERARCO_LIVE_CONFIG_DIR) printf '.local/live' ;;
    STEERARCO_LIVE_PORT) printf '18020' ;;
  esac
}

is_setting_key() {
  case "$1" in STEERARCO_LIVE_PROJECT|STEERARCO_LIVE_CONFIG_DIR|STEERARCO_LIVE_PORT) return 0 ;; esac
  return 1
}

normalize() {
  local key="$1" value="$2" path
  if [ -z "$value" ] || [[ "$value" =~ [[:cntrl:]] ]]; then
    fail "$key is empty or contains control characters."
  fi
  case "$key" in
    STEERARCO_LIVE_PROJECT)
      [[ "$value" =~ ^steerarco-live[a-z0-9_-]*$ ]] || fail 'STEERARCO_LIVE_PROJECT must begin with steerarco-live and contain lowercase letters, digits, underscore or hyphen.'
      printf '%s' "$value" ;;
    STEERARCO_LIVE_PORT)
      if ! [[ "$value" =~ ^[0-9]{4,5}$ ]] || [ "$value" -lt 1024 ] || [ "$value" -gt 65535 ]; then
        fail "STEERARCO_LIVE_PORT must be a number from 1024 to 65535 (got '$value')."
      fi
      printf '%s' "$value" ;;
    STEERARCO_LIVE_CONFIG_DIR)
      path="$value"
      case "$path" in /*) ;; *) path="$root/$path" ;; esac
      # sed rather than ${var//pattern/replacement}: Bash 3.2 (macOS) keeps
      # backslashes in replacement strings literally.
      path="$(printf '%s' "$path" | sed -e ':a' -e 's#/\./#/#g' -e 'ta' -e 's#//*#/#g')"
      path="${path%/.}"
      if [ "$path" != "/" ]; then path="${path%/}"; fi
      printf '%s' "$path" ;;
  esac
}

looks_merged() {
  local lowered
  lowered="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  [ "$lowered" != export ] && [[ "$lowered" == *export ]]
}

have_remembered=0
read_remembered() {
  local line key value number=0 seen=" " normalized trimmed
  [ -f "$remembered_file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    number=$((number + 1))
    trimmed="${line#"${line%%[![:space:]]*}"}"
    if [ -z "$trimmed" ] || [ "${trimmed:0:1}" = "#" ]; then continue; fi
    key="${line%%=*}"
    value="${line#*=}"
    if [[ "$line" != *=* ]] || ! is_setting_key "$key" || [[ "$seen" == *" $key "* ]]; then
      fail ".local/live-install.env line $number is not a recognised setting."
    fi
    seen="$seen$key "
    normalized="$(normalize "$key" "$value")"
    printf -v "remembered_$key" '%s' "$normalized"
  done < "$remembered_file"
  for key in $setting_keys; do
    [[ "$seen" == *" $key "* ]] || fail '.local/live-install.env is incomplete.'
  done
  have_remembered=1
}

# Resolve each setting: explicit environment value, else remembered, else default.
# An explicit value that differs from the remembered installation is refused.
resolve_settings() {
  local key explicit value remembered_name source
  read_remembered
  for key in $setting_keys; do
    explicit="${!key:-}"
    remembered_name="remembered_$key"
    if [ -n "$explicit" ]; then
      value="$(normalize "$key" "$explicit")"
      if [ "$have_remembered" = 1 ] && [ "$value" != "${!remembered_name}" ]; then
        fail "$key=$value differs from the remembered installation (${!remembered_name}). Open a new Terminal window, or run: unset $setting_keys. To switch this checkout to another installation on purpose, run scripts/live-compose.sh remember."
      fi
      source=environment
    elif [ "$have_remembered" = 1 ]; then
      value="${!remembered_name}"
      source=remembered
    else
      value="$(normalize "$key" "$(default_for "$key")")"
      source=default
    fi
    printf -v "$key" '%s' "$value"
    # shellcheck disable=SC2163 # export the variable NAMED by $key
    export "$key"
    printf -v "source_$key" '%s' "$source"
  done
}

# Flags for init-config/remember are deliberate choices and take precedence.
flag_project="" flag_config_dir="" flag_port=""
parse_setting_flags() {
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --project) [ "$#" -ge 2 ] || fail '--project needs a value.'; flag_project="$2"; shift 2 ;;
      --config-dir) [ "$#" -ge 2 ] || fail '--config-dir needs a value.'; flag_config_dir="$2"; shift 2 ;;
      --port) [ "$#" -ge 2 ] || fail '--port needs a value.'; flag_port="$2"; shift 2 ;;
      *) fail "Unknown option: $1" ;;
    esac
  done
}

choose_settings() {
  # Flags, then explicit environment, then remembered, then defaults.
  local key flag explicit remembered_name value
  read_remembered
  for key in $setting_keys; do
    case "$key" in
      STEERARCO_LIVE_PROJECT) flag="$flag_project" ;;
      STEERARCO_LIVE_CONFIG_DIR) flag="$flag_config_dir" ;;
      STEERARCO_LIVE_PORT) flag="$flag_port" ;;
    esac
    explicit="${!key:-}"
    remembered_name="remembered_$key"
    if [ -n "$flag" ]; then value="$flag"
    elif [ -n "$explicit" ]; then value="$explicit"
    elif [ "$have_remembered" = 1 ]; then value="${!remembered_name}"
    else value="$(default_for "$key")"; fi
    value="$(normalize "$key" "$value")"
    printf -v "$key" '%s' "$value"
    # shellcheck disable=SC2163 # export the variable NAMED by $key
    export "$key"
  done
}

refuse_new_merged_names() {
  # Only creating a NEW installation is refused: an existing settings folder
  # with all its files (adopted with remember) is real, whatever its name.
  local key
  [ -n "$(missing_config_files)" ] || return 0
  for key in STEERARCO_LIVE_PROJECT STEERARCO_LIVE_CONFIG_DIR; do
    if looks_merged "${!key}"; then
      fail "$key=${!key} ends in \"export\"; two pasted lines probably ran together. Type the command again on one line."
    fi
  done
}

missing_config_files() {
  local name missing=""
  for name in $required_files; do
    [ -r "$STEERARCO_LIVE_CONFIG_DIR/$name" ] || missing="$missing $name"
  done
  printf '%s' "${missing# }"
}

write_remembered() {
  local temporary
  mkdir -p "$root/.local"
  chmod 0700 "$root/.local" 2>/dev/null || true
  temporary="$remembered_file.tmp"
  (
    umask 077
    printf '# Remembered live installation (no secrets). Written by scripts/live-compose.sh.\n' > "$temporary"
    printf 'STEERARCO_LIVE_PROJECT=%s\nSTEERARCO_LIVE_CONFIG_DIR=%s\nSTEERARCO_LIVE_PORT=%s\n' \
      "$STEERARCO_LIVE_PROJECT" "$STEERARCO_LIVE_CONFIG_DIR" "$STEERARCO_LIVE_PORT" >> "$temporary"
  )
  mv "$temporary" "$remembered_file"
}

# shellcheck disable=SC2154 # source_* variables are assigned through printf -v
print_settings() {
  printf 'Project:          %s (%s)\n' "$STEERARCO_LIVE_PROJECT" "$source_STEERARCO_LIVE_PROJECT"
  printf 'Settings folder:  %s (%s)\n' "$STEERARCO_LIVE_CONFIG_DIR" "$source_STEERARCO_LIVE_CONFIG_DIR"
  printf 'Port:             %s (%s)\n' "$STEERARCO_LIVE_PORT" "$source_STEERARCO_LIVE_PORT"
  if [ "$have_remembered" = 1 ]; then
    printf 'Remembered in:    .local/live-install.env\n'
  else
    printf 'Remembered in:    nothing yet (run init-config, or remember for an existing installation)\n'
  fi
}

select_ca_bundle() {
  if [ -z "${STEERARCO_CA_BUNDLE:-}" ]; then
    case "$(uname -s)" in
      Darwin) STEERARCO_CA_BUNDLE=/etc/ssl/cert.pem ;;
      *) STEERARCO_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt ;;
    esac
  fi
  export STEERARCO_CA_BUNDLE
}

prepare_docker() {
  STEERARCO_PLATFORM="$(scripts/dev-platform.sh)"
  export STEERARCO_PLATFORM
  export STEERARCO_SOURCE_COMMIT="${STEERARCO_SOURCE_COMMIT:-$(git rev-parse HEAD)}"
  select_ca_bundle
  if [ ! -r "$STEERARCO_CA_BUNDLE" ]; then
    fail 'Set STEERARCO_CA_BUNDLE to a readable combined PEM trust bundle; TLS verification is required.'
  fi
  scripts/stage-build-ca.sh
}

find_setup_python() {
  local candidate version
  for candidate in "$root/.venv/bin/python" python3.12; do
    if command -v "$candidate" >/dev/null 2>&1; then
      version="$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
      if [ "$version" = 3.12 ]; then printf '%s' "$candidate"; return 0; fi
    fi
  done
  return 1
}

# ---------------------------------------------------------------- doctor
doctor_failures=0

# Portable 20-second bound (macOS has no `timeout`): a stuck Docker Desktop must
# produce a diagnosis, not a silent hang.
docker_info() {
  local output pid waited=0 status=0
  output="$(mktemp "${TMPDIR:-/tmp}/steerarco-doctor.XXXXXX")"
  scripts/dev-docker.sh info --format '{{.ServerVersion}} {{.OSType}}/{{.Architecture}}' >"$output" 2>/dev/null &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$waited" -ge "${STEERARCO_DOCTOR_TIMEOUT:-20}" ]; then
      kill "$pid" 2>/dev/null || true
      rm -f "$output"
      return 124
    fi
    sleep 1
    waited=$((waited + 1))
  done
  wait "$pid" || status=$?
  cat "$output"
  rm -f "$output"
  return "$status"
}
report() {
  local level="$1" message="$2" fix="${3:-}"
  printf '[%-4s] %s\n' "$level" "$message"
  if [ -n "$fix" ]; then printf '       -> %s\n' "$fix"; fi
  if [ "$level" = FAIL ]; then doctor_failures=$((doctor_failures + 1)); fi
}

port_holder() {
  # Prints "docker <project>" or "process <description>" for a listening port.
  local port="$1" project line
  project="$(scripts/dev-docker.sh ps --filter "publish=$port" --format '{{.Label "com.docker.compose.project"}}' 2>/dev/null | head -n 1 || true)"
  if [ -n "$project" ]; then printf 'docker %s' "$project"; return 0; fi
  if command -v lsof >/dev/null 2>&1; then
    line="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | sed -n '2p' || true)"
    if [ -n "$line" ]; then printf 'process %s' "$(printf '%s' "$line" | awk '{print $1 " (PID " $2 ")"}')"; return 0; fi
  fi
  return 1
}

run_doctor() {
  local conflict_output missing version holder others project probe probe_output health managed
  printf 'SteerArco live installation check\n\n'
  if conflict_output="$( (resolve_settings) 2>&1 >/dev/null)"; then
    resolve_settings
    report OK "Settings resolved: project $STEERARCO_LIVE_PROJECT, folder $STEERARCO_LIVE_CONFIG_DIR, port $STEERARCO_LIVE_PORT"
    if [ "$have_remembered" = 0 ]; then
      report WARN 'Settings are not remembered for this checkout yet' \
        'After init-config they are remembered automatically. For an existing installation run: scripts/live-compose.sh remember --project NAME --config-dir DIR'
    fi
    for key in STEERARCO_LIVE_PROJECT STEERARCO_LIVE_CONFIG_DIR; do
      source_name="source_$key"
      # A remembered name was adopted deliberately; only typed values are suspect.
      if [ "${!source_name}" = environment ] && looks_merged "${!key}"; then
        report WARN "$key ends in \"export\"" 'Two pasted lines may have run together. Check with scripts/live-compose.sh settings.'
      fi
    done
    missing="$(missing_config_files)"
    if [ -n "$missing" ]; then
      report FAIL "Settings folder is missing: $missing" 'Run scripts/live-compose.sh init-config, or point remember at the folder you created earlier.'
    else
      report OK 'Protected settings files are present'
    fi
  else
    report FAIL "${conflict_output}"
    STEERARCO_LIVE_PORT=18020
    STEERARCO_LIVE_PROJECT=""
  fi

  select_ca_bundle
  if [ -r "$STEERARCO_CA_BUNDLE" ]; then report OK "TLS trust bundle readable ($STEERARCO_CA_BUNDLE)"
  else report FAIL "TLS trust bundle not readable ($STEERARCO_CA_BUNDLE)" 'Set STEERARCO_CA_BUNDLE to a readable PEM bundle (on a Mac: /etc/ssl/cert.pem).'; fi

  printf '       Checking Docker (up to 20 seconds)...\n'
  version="" docker_status=0
  version="$(docker_info)" || docker_status=$?
  if [ "$docker_status" = 124 ]; then
    report FAIL 'Docker did not answer within 20 seconds' 'Docker Desktop may be starting, paused or stuck. Open it, wait for "Engine running" (or choose Restart), then run doctor again.'
  elif [ "$docker_status" != 0 ] || [ -z "$version" ]; then
    report FAIL 'Docker engine is not reachable' 'Open Docker Desktop and wait until it says the engine is running, then run doctor again.'
  fi
  if [ "$docker_status" != 0 ] || [ -z "$version" ]; then
    printf '\n%s problem(s) found.\n' "$doctor_failures"
    return 1
  fi
  report OK "Docker engine reachable ($version)"

  for port in "$STEERARCO_LIVE_PORT" 18025; do
    if holder="$(port_holder "$port")"; then
      case "$holder" in
        "docker $STEERARCO_LIVE_PROJECT")
          [ -n "$STEERARCO_LIVE_PROJECT" ] && report OK "Port $port is used by this installation" ;;
        docker\ *)
          project="${holder#docker }"
          report FAIL "Port $port is held by another SteerArco or Docker project: $project" \
            "Stop it without deleting its data: docker stop \$(docker ps -q --filter label=com.docker.compose.project=$project)" ;;
        *)
          if [ "$port" = 18025 ]; then
            report WARN "Port 18025 (Google setup callback) is held by ${holder#process }" 'Only needed while the Google setup wizard runs. Close any earlier wizard window (Ctrl+C).'
          else
            report FAIL "Port $port is held by ${holder#process }" 'Quit that program, or choose another port with remember --port.'
          fi ;;
      esac
    else
      report OK "Port $port is free"
    fi
  done

  probe="steerarco-doctor-probe-$$"
  if probe_output="$(scripts/dev-docker.sh network create --label steerarco.doctor=1 "$probe" 2>&1)"; then
    scripts/dev-docker.sh network rm "$probe" >/dev/null 2>&1 || true
    report OK 'Docker can create new networks'
  elif printf '%s' "$probe_output" | grep -qi 'address pools'; then
    report FAIL 'Docker has run out of network address space' 'Remove networks no container uses: docker network prune   (data volumes are not touched)'
  else
    report WARN 'Could not test Docker network creation' "$(printf '%s' "$probe_output" | head -n 1)"
  fi

  others="$(scripts/dev-docker.sh ps --format '{{.Label "com.docker.compose.project"}}' 2>/dev/null | grep '^steerarco' | sort -u | grep -vx -- "${STEERARCO_LIVE_PROJECT:-none}" || true)"
  if [ -n "$others" ]; then
    report WARN "Other SteerArco projects are running: $(printf '%s' "$others" | tr '\n' ' ')" \
      'They use memory and network space. Stop ones you are not using: docker stop $(docker ps -q --filter label=com.docker.compose.project=NAME)'
  fi

  if find_setup_python >/dev/null; then report OK 'Python 3.12 available for the setup wizard and agent pairing'
  else report WARN 'Python 3.12 not found' 'Install Python 3.12 from python.org, then run its Install Certificates.command.'; fi

  if [ -n "${STEERARCO_LIVE_PROJECT:-}" ] && command -v curl >/dev/null 2>&1; then
    if health="$(curl -fsS --max-time 3 "http://127.0.0.1:$STEERARCO_LIVE_PORT/health" 2>/dev/null)"; then
      report OK "Server answers on port $STEERARCO_LIVE_PORT: $health"
    else
      report INFO "Server is not answering on port $STEERARCO_LIVE_PORT" 'Start it with: scripts/live-compose.sh up -d --wait --wait-timeout 120'
    fi
  fi

  if [ -f "$HOME/.codex/config.toml" ]; then
    managed="$(grep -c 'BEGIN STEERARCO MANAGED' "$HOME/.codex/config.toml" 2>/dev/null || true)"
    if [ "${managed:-0}" -gt 0 ]; then
      report INFO 'Codex already has a SteerArco entry' 'Pairing a new agent needs the old one removed first: run the Uninstall line printed when it was paired.'
    fi
  fi

  if [ "$doctor_failures" -gt 0 ]; then printf '\n%s problem(s) found.\n' "$doctor_failures"; return 1; fi
  printf '\nNo problems found.\n'
}

# ---------------------------------------------------------------- commands
command="${1:-}"
case "$command" in
  ""|-h|--help|help) usage ;;
  settings)
    shift
    [ "$#" = 0 ] || fail 'settings takes no options.'
    resolve_settings
    print_settings
    exit 0 ;;
  remember)
    shift
    parse_setting_flags "$@"
    choose_settings
    missing="$(missing_config_files)"
    [ -z "$missing" ] || fail "Not remembered: $STEERARCO_LIVE_CONFIG_DIR is missing $missing. Point --config-dir at the folder init-config created."
    write_remembered
    printf 'Remembered this installation for %s:\n' "$root"
    printf '  project %s, settings folder %s, port %s\n' "$STEERARCO_LIVE_PROJECT" "$STEERARCO_LIVE_CONFIG_DIR" "$STEERARCO_LIVE_PORT"
    printf 'New Terminal windows no longer need export lines.\n'
    exit 0 ;;
  doctor)
    shift
    run_doctor
    exit $? ;;
  init-config)
    shift
    parse_setting_flags "$@"
    # Explicit environment values that disagree with the remembered installation
    # are the accidental case; flags are a deliberate switch.
    if [ -z "$flag_project$flag_config_dir$flag_port" ]; then resolve_settings; fi
    choose_settings
    refuse_new_merged_names ;;
  google-setup)
    shift
    resolve_settings
    [ -z "$(missing_config_files)" ] || fail 'Run scripts/live-compose.sh init-config first.'
    setup_python="$(find_setup_python)" || fail 'Python 3.12 is required for the setup wizard. Create the .venv as the guide describes, or install Python 3.12.'
    exec env PYTHONPATH="$root/backend" "$setup_python" scripts/google-setup.py --config-dir "$STEERARCO_LIVE_CONFIG_DIR" "$@" ;;
  reconcile)
    shift
    set -- exec -T connected-broker python scripts/reconcile-connected.py "$@"
    resolve_settings ;;
  *)
    resolve_settings ;;
esac

prepare_docker

if [ "$command" = init-config ]; then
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
print('Protected settings created or kept. Next, for Google sign-in: scripts/live-compose.sh google-setup (other identity providers: docs/LIVE_RUNTIME.md).')
PY
  missing="$(missing_config_files)"
  [ -z "$missing" ] || fail "init-config did not create: $missing. Nothing was remembered."
  write_remembered
  printf 'Remembered this installation (project %s, settings folder %s, port %s).\n' \
    "$STEERARCO_LIVE_PROJECT" "$STEERARCO_LIVE_CONFIG_DIR" "$STEERARCO_LIVE_PORT"
  printf 'New Terminal windows no longer need export lines.\n'
  exit 0
fi

missing="$(missing_config_files)"
if [ -n "$missing" ]; then
  fail "Missing protected live configuration files in $STEERARCO_LIVE_CONFIG_DIR: $missing. Run scripts/live-compose.sh init-config (or remember, for an existing installation); see docs/LIVE_RUNTIME.md."
fi
if [ "$have_remembered" = 0 ]; then
  printf 'Tip: run scripts/live-compose.sh remember so new Terminal windows need no export lines.\n' >&2
fi
exec scripts/dev-docker.sh compose --project-name "$STEERARCO_LIVE_PROJECT" --file compose.live.yaml "$@"
