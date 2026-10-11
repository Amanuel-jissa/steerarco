#!/usr/bin/env bash
# Stage the operator-selected build trust bundle inside the project directory.
#
# Docker Compose builds through Buildx Bake. Since Buildx 0.37.2, Bake requires an
# explicit `fs.read` entitlement for client-side files outside the working
# directory, including build secrets such as /etc/ssl/certs/ca-certificates.crt.
# Non-interactive runs (CI, scripted startup) cannot answer that prompt, so the
# build stopped before any test ran. A copy under the ignored .runtime/ folder is
# inside the working directory and needs no extra entitlement. TLS verification
# is unchanged: the same public CA bundle is mounted only as a BuildKit secret.
set -euo pipefail
cd "$(dirname "$0")/.."
source_bundle="${STEERARCO_CA_BUNDLE:?STEERARCO_CA_BUNDLE must name a readable PEM bundle}"
if [ ! -r "$source_bundle" ]; then
  printf 'Cannot read the build CA bundle: %s\n' "$source_bundle" >&2
  exit 1
fi
mkdir -p .runtime
target=.runtime/build-ca.pem
if [ -f "$target" ] && cmp -s "$source_bundle" "$target"; then
  exit 0
fi
staged="$(mktemp .runtime/build-ca.XXXXXXXX)"
trap 'rm -f "$staged"' EXIT
cat "$source_bundle" > "$staged"
chmod 0644 "$staged"
mv -f "$staged" "$target"
trap - EXIT
