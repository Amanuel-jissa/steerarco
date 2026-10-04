#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -r .local/agent.env ] || [ ! -r .local/model-bridge.env ]; then
  printf 'Configure .local/agent.env and .local/model-bridge.env as described in docs/AGENT_BOUNDARY.md.\n' >&2
  exit 1
fi
if [ -z "${STEERARCO_AGENT_ROOT:-}" ]; then
  printf 'Set STEERARCO_AGENT_ROOT to the original governed root ID. Confirm its exact task in the operator UI before execution.\n' >&2
  exit 1
fi
if [[ ! "$STEERARCO_AGENT_ROOT" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]]; then
  printf 'STEERARCO_AGENT_ROOT must be one canonical root UUID.\n' >&2
  exit 1
fi
# Parse only this nonsecret selector; never source or print credential files.
# The explicit Compose environment then binds all three processes identically.
for config_file in .local/agent.env .local/model-bridge.env; do
  while IFS='=' read -r config_key config_value || [ -n "$config_key" ]; do
    if [ "$config_key" = STEERARCO_AGENT_ROOT ] && [ "$config_value" != "$STEERARCO_AGENT_ROOT" ]; then
      printf 'Configured root in %s differs from exported STEERARCO_AGENT_ROOT. Use one root per hosted profile.\n' "$config_file" >&2
      exit 1
    fi
  done < "$config_file"
done
# One root per running profile: a previous agent must not carry observations
# across an operator's root switch. A stale lock requires operator inspection.
mkdir -p .runtime
if ! mkdir .runtime/agent-profile.lock 2>/dev/null; then
  printf 'A hosted agent profile is active or needs inspection; see .runtime/agent-profile.lock.\n' >&2
  exit 1
fi
agent_container="${COMPOSE_PROJECT_NAME:-steerarco}-hosted-agent"
cleanup() {
  scripts/dev-docker.sh rm -f "$agent_container" >/dev/null 2>&1 || true
  rmdir .runtime/agent-profile.lock 2>/dev/null || true
}
if scripts/dev-docker.sh inspect "$agent_container" >/dev/null 2>&1; then
  rmdir .runtime/agent-profile.lock
  printf 'A prior hosted agent container remains; inspect and stop it before switching roots.\n' >&2
  exit 1
fi
trap cleanup EXIT
# Base initialization/build is explicit; this overlay never changes credentials.
scripts/agent-compose.sh up -d --wait --wait-timeout 120 agent-gateway model-egress model-bridge
scripts/agent-compose.sh run --rm --no-deps --name "$agent_container" agent "$@"
