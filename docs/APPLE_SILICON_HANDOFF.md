# Apple Silicon compatibility handoff

Scope: user-requested MacBook Air support for the existing Phase 1 application.
Prompt 2 has not started. Baseline is published commit
`32513d0739785dc0c1089a3ef2610cf1ade35d13` on
`codex/steerarco-phase-1-checkpoint`; `main` is not modified.

**Implemented and verified on native Linux ARM64 and amd64** at executable
commit `2e90edc2d44002837718573ea7a6085cf6c0c697`.
[GitHub workflow 37155805943](https://github.com/Amanuel-jissa/steerarco/actions/runs/37155805943)
completed successfully on both architectures. The user's physical MacBook Air
with Docker Desktop remains a separate operator check, not a claimed test result.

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

## Executed verification — 2026-10-04

Current executor: Linux x86_64. Completed initial checks: shell syntax, diff
whitespace checks, 23 platform/sandbox unit checks, and hash-verified download of
all locked ARM runtime/test wheels. The original pinned Python, Node and PostgreSQL
image indexes were inspected and each includes amd64 and arm64.

The new launcher started an independent `steerarco-mac-compat` stack successfully
on Linux amd64 at port 18002; HTTP health passed and existing credential bytes
were preserved. Its first attempt was blocked solely by the cloud sandbox's
read-only Docker buildx cache; the failure log remains, and a narrowly scoped
cache write grant allowed the same build to complete. No data volumes were reset.

After rebuilding the committed candidate, local deployed-source equality passed
for 66 files, and all 25 actual process/credential/network/filesystem probes
passed. The enhanced janitor probe used mode 0600 to establish filter enforcement
independently of read-only file permissions. Source-only whitespace and shell
syntax checks passed; verbatim tool logs retain their original whitespace.

Both native GitHub runners completed the following against the same source and
configuration digest, with no skipped or flaky tests:

| Check | Linux ARM64 | Linux amd64 |
| --- | --- | --- |
| Implementation unit tests, including native kernel sandbox execution | 127 passed | 127 passed |
| Actual PostgreSQL 18 ledger/recovery/runtime integration | 51 passed | 51 passed |
| Browser workflows against the running complete stack | 9 passed | 9 passed |
| Independent committed fresh checkout, startup, HTTP, deployed source and isolation | PASS | PASS |
| Browser workflows in that independent fresh checkout | 9 passed | 9 passed |
| Reference Python/Node, generated contracts, 55 client conformance assertions, client build | PASS | PASS |

The native ARM result is actual Linux aarch64 execution, not CPU emulation or a
mock. It includes exact approval/provider bytes, lost-response UNKNOWN/replay,
protected restore/conflict, tenant/agent boundaries, mobile layout and material
review mutations. Business source invariance is separately recorded for all 45
unchanged core files.

Evidence is under [evidence/apple-silicon](evidence/apple-silicon/):
[ARM provenance](evidence/apple-silicon/ci-arm64/provenance.json),
[amd64 provenance](evidence/apple-silicon/ci-amd64/provenance.json), current-run
aggregate reports, JUnit, browser JSON, fresh-start logs and workflow/job status.
Both downloaded artifact SHA-256 values were verified against GitHub's digests;
selected files retain their original bytes. Historical screenshots and older
evidence bundled in the CI artifact were not relabeled as this run.

## Publication, preserved state and exact next action

Executable checkpoint `2e90edc` is pushed to the existing authorized Phase 1
branch. The final handoff/evidence commit changes documentation only, and uses
`[skip ci]` to avoid repeating the already-passing suite on identical executable
files. No force push or main-branch merge was performed.

The local compatibility stack was inspected before being stopped: 13 migration
receipts, zero operations, zero attempts and zero obligations. Its containers,
credentials and volumes remain available, as do the earlier Phase 1 stacks and
acceptance database. Only this task's new idle stack was stopped. Local disk space
is low after the builds; inspect capacity before any additional build, and do
not delete the preserved data to reproduce the already-completed checks.

Remaining qualification: **actual macOS/Docker Desktop startup on the user's
MacBook Air is NOT_RUN here**, as is a physical Safari/Chrome operator check.
Mac shell/context routing was tested with controlled command responses; it is
not represented as running on Mac hardware. Native Linux ARM acceptance covers
the container architecture and application, not Docker Desktop's host integration.

Exact next action: the Mac operator installs/opens Docker Desktop for Apple
silicon, updates `codex/steerarco-phase-1-checkpoint`, and runs `./scripts/dev-up.sh`
as documented in [MAC_SETUP.md](MAC_SETUP.md). Expect native `linux/arm64`, open
`http://127.0.0.1:8000`, sign in using the generated local operator key, and complete
the sample invoice review/dispatch. If that host check fails, preserve its data
and inspect the specific Docker/service error. No additional Phase 1 business
logic work or Phase 2 implementation is required for this compatibility update.
