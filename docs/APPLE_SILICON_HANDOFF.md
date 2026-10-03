# Apple Silicon compatibility handoff

Scope: user-requested MacBook Air support for the existing Phase 1 application.
Prompt 2 has not started. Baseline is published commit
`32513d0739785dc0c1089a3ef2610cf1ade35d13` on
`codex/steerarco-phase-1-checkpoint`; `main` is not modified.

## Implementation

- Compose selects the Docker server's native Linux amd64/arm64 architecture.
  No Intel emulation is needed on Apple Silicon.
- Mac commands respect Docker Desktop's context/socket; Linux keeps its prior
  local daemon. Acceptance inspections use the same selection.
- Builds use the Mac or Linux CA bundle through the existing BuildKit secret.
  TLS verification remains mandatory; credentials/CA files do not enter layers.
- Credential bootstrap uses the same pinned Python image with no network,
  non-root execution and only the two local credential/output folders writable.
  No host Python installation is required. Existing credentials are reused.
- Runtime package versions and multi-platform base-image digests are unchanged.
  The lock adds four verified ARM binary wheel hashes alongside the original
  Intel hashes.
- The janitor installs equivalent Linux syscall restrictions for x86_64 and
  aarch64 before importing storage code. It permits read-only opens and exact
  deletes, denies write/create/structured-open bypasses, rejects foreign ABIs,
  and also rejects the x32 alternate syscall encoding on x86_64. Docker's
  default-deny outer writer/janitor profiles are unchanged.
- CI runs the original Phase 1 acceptance and fresh-checkout/browser workflows
  on native `ubuntu-24.04` and `ubuntu-24.04-arm` runners. Jobs stop the first
  fixture stack before the independent archive to avoid known CPU contention.

No application workflow, API contract, SQL migration, approval/budget semantics,
provider behavior, immutable storage/recovery rule, UI, or fixture was changed.
No credentials, generated runtime files or browser traces are included in Git.
The original acceptance evidence and all old local stacks/volumes are preserved.

## Verification checkpoint — in progress

Current executor: Linux x86_64. Completed initial checks: shell syntax, diff
whitespace checks, 23 platform/sandbox unit checks, and hash-verified download of
all locked ARM runtime/test wheels. The original pinned Python, Node and PostgreSQL
image indexes were inspected and each includes amd64 and arm64.

The new launcher started an independent `steerarco-mac-compat` stack successfully
on Linux amd64 at port 18002; HTTP health passed and existing credential bytes
were preserved. Its first attempt was blocked solely by the cloud sandbox's
read-only Docker buildx cache; the failure log remains, and a narrowly scoped
cache write grant allowed the same build to complete. No data volumes were reset.

Full regression, new native ARM CI and actual MacBook Air/Docker Desktop
verification are still pending at this checkpoint. Shell routing simulations
are not a claim of execution on macOS. Native Linux ARM evidence, when available,
does not substitute for the remaining Docker Desktop/physical Mac check.

Exact next action: rebuild the committed candidate (the isolation probe was
strengthened after the first build), execute the Phase 1 regressions, inspect both CI architectures,
and record their actual outcomes here. The Mac operator then follows
[MAC_SETUP.md](MAC_SETUP.md) to establish the Docker Desktop result.
