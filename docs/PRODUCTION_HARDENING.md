# Production hardening pass — 2026-10-11

Branch `claude/production-hardening`, based on
`codex/steerarco-agent-extensibility` at `113f11f`. This pass fixes defects that
would stop CI, strand money/holds, or slowly lock tenants out, and records what
still needs a product decision. It does not claim live provider, model or
deployment qualification; those remain **NOT_RUN** as in the earlier handoffs.

## Verified locally

Native (no Docker) run on Linux x86_64 with Python 3.12.3, PostgreSQL 18.4 and
Node 22, using the locked dependencies:

| Check | Before | After |
| --- | --- | --- |
| Python unit | 699 pass | 721 pass |
| PostgreSQL 18 integration | 164 pass | 172 pass |
| M1 + live-integration browser workflows (Chromium) | 13 of 15 pass* | 15 of 15 pass* |
| Operator-session + Google onboarding browser fixtures (Chromium) | 14 pass | 14 pass |
| Reference checks / hash vectors / client conformance | 20 / 6 / 55 pass | unchanged |
| Strict client build and generated-contract check | pass | pass |
| Agent demo (`scripts/demo-extensibility.py`) | 2 tasks SUCCEEDED, 1 fake-provider effect | same |

\* Two M1 browser tests inspect the fake provider through `docker compose exec`,
which needs Docker; with that call pointed at the native provider database all
15 pass on a fresh stack. The M1 recovery tests need a fresh database because
they reuse one fixture document.

The Compose stack itself cannot run in that environment (no Docker daemon or
registry access), so it is verified by GitHub Actions instead (below).

## Fixes

| Area | Problem | Fix |
| --- | --- | --- |
| CI | Every "Phase 1 kernel acceptance" run since 2026-10-05 stopped at *Build and boot*: Buildx Bake (0.37.2+) asks for an `fs.read` entitlement for build secrets outside the working directory, which CI cannot grant. | `scripts/stage-build-ca.sh` copies `STEERARCO_CA_BUNDLE` to the ignored `.runtime/build-ca.pem`; both Compose files read the build secret from there. TLS verification is unchanged. |
| Connected effects | Failures before the mutating request left the process (update preflight 5xx/timeout, authority or connection change after admission, unreadable credential, changed verifier) became `OUTCOME_UNKNOWN`, holding the write/send forever with nothing to reconcile. | Outcomes are classified by whether the primary request was sent; pre-I/O refusals settle `FAILED_NO_EFFECT` with `primary_request_sent: false`. |
| Connected leases (I05) | The live composition never expired attempt leases; a broker crash left `ATTEMPT_STARTED` forever and the reconciliation CLI refused it. | The connected broker sweeps leases expired >120 s (skipping its own in-flight work) into `OUTCOME_UNKNOWN`; the CLI recovers an orphaned attempt before observing it. |
| Cancellation (I03) | A legacy finish overwrote a newer cancellation with `SUCCEEDED`/`FAILED`. | Migration 022: the root stays `STOP_REQUESTED`/`CANCELLED`; the effect and ledger settlement are still recorded. |
| Storage (I02, I07, R25) | Deletions never returned bytes to `storage_quotas`; nothing scheduled deletions; refused staging left orphan files. | Migration 022 reclaims allocation on deletion; the janitor collects unreferenced, retention-expired resources every 60 s (`--no-collect` to disable); refused staging discards its files. |
| Workflow label (I04) | Connected tasks showed `WAITING_REVIEW` after a failure or approval. | Labels now distinguish `APPROVED`, `UNCERTAIN`, `FAILED_NO_EFFECT` and `PARTIAL_FAILURE`. |
| Sessions | The in-memory session map was never pruned; there was no way to sign out. | Expired sessions are pruned and the map is capped; `POST /v1/auth/logout` and a **Sign out** button end the session. |
| OIDC | Tokens with random key IDs forced a JWKS download per request under a global lock. | Unknown-kid refreshes are limited to one per 30 s. |
| HTTP | No read timeout (stalled clients held threads); malformed `Content-Length` dropped ingress connections; an int `code` crashed the error handler; the approval UI could be framed. | 30 s handler timeouts, 400 for bad lengths, robust error codes, `X-Frame-Options: DENY` and `frame-ancestors 'none'`. |
| Performance | Accepting a proposal or retrying a draft loaded every table for the whole tenant; the worker's 4 Hz polls and per-operation lookups had no indexes. | Root-scoped lookup; migration 022 adds the missing indexes. |

## Deploying this branch

1. Apply migration `022_settlement_storage_hardening.sql` (the normal migration
   runner does this; `startup_check` now requires it). It is additive.
2. `services/adapters.py` and the `issue_triage` package source changed, so the
   connected adapter configuration digest and the `issue_triage` /
   `service_workflow` package digests change. Before upgrading a live test
   tenant, let in-flight connected tasks finish (or cancel them); afterwards,
   reinstall those packages from **Available packages**. Old operations that
   were prepared but not dispatched will settle `FAILED_NO_EFFECT` instead of
   dispatching under a different verifier.
3. Restart the janitor and connected broker so the collector and lease sweeper
   start.

## Decisions still needed before real customers

- **Tenant quotas are lifetime totals.** `tenant_quotas.spent` never resets and
  there is no tool to raise `approved`; with the documented example ceilings a
  live tenant stops after roughly 100 provider calls. Choose periodic quotas
  (e.g. monthly windows) or an audited administrative raise.
- **Storage quota vs. retained history.** GC now removes abandoned bytes, but
  completed-task evidence (pinned invoice bytes, versions, payloads) is kept
  forever against a fixed 64 MiB default. Decide a retention policy and a
  per-tenant quota setting.
- **Package versions are tied to source digests.** Any edit inside a domain
  package directory changes `package_digest` and breaks in-flight tasks bound
  to the old digest. Freeze released versions and add a new version for each
  change, keeping old versions resolvable.
- **Database connections are not pooled.** Each transaction opens a new SCRAM
  connection (about 10 ms; a trivial `/v1/tasks` read takes about 23 ms), and the
  threaded servers have no concurrency bound, so a burst can exhaust
  `max_connections=200`. A bounded pool (e.g. `psycopg_pool`) is the next
  efficiency step; all session settings are already transaction-local.
- **Sessions and OAuth flows are process-local.** A restart signs everyone out,
  and more than one API replica would need shared session storage.
- **Model limits.** The hosted model egress cuts tunnels at 60 s and the bridge
  sends `max_tokens`; slower or newer OpenAI-style models may need longer
  tunnels and `max_completion_tokens`.
- **Repository hygiene.** Running the test suites rewrites tracked evidence under
  `docs/evidence/` and `reports/`; `.DS_Store` is tracked; the pinned GitHub
  actions target the deprecated Node 20 runtime.
