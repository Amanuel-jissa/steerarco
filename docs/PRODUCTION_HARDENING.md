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
| Python unit | 699 pass | 757 pass |
| PostgreSQL 18 integration | 164 pass | 173 pass |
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

## Live qualification — Codex drafts a Gmail email (2026-10-12)

Run by the operator on a MacBook Air (Docker Desktop, Codex CLI, Python 3.12)
against a designated real Gmail account, following the Codex Gmail draft guide.

| Run | Result |
| --- | --- |
| 1 | Draft created exactly as approved, but settled `OUTCOME_UNKNOWN`: Gmail replaced the draft's Message-ID, which the readback required. Reconciliation diagnostics: every other check matched. Retry was refused, nothing duplicated, nothing sent. Stays uncertain by design (a changed verifier may not settle older effects). |
| 2 (after fix `9f308eb`) | `SUCCEEDED`; receipt `ACCEPTED`, `provider_outcome: VERIFIED`, `provider_receipt: draft_saved`, `content_verified: true`, `delivery_verified: false`. |
| 3 (2026-10-13, draft then send) | Both reached Gmail as approved (operator report), after manual corrections listed under *Fresh-start pass* below. |

Governance probes behaved as designed in both runs: wrong recipient refused
(`RESOURCE_OUTSIDE_CONFIRMED_SCOPE`), dispatch before approval held at
`WAITING_REVIEW`, `gmail.messages.send` refused, and a reused idempotency key
with changed content refused (`COMMAND_HASH_MISMATCH`). Observations for the
next round: Codex retried failed calls without being asked; pasted multi-line
shell commands merged into single lines (`export` suffixes) and created a
second, mismatched Compose project; sessions and Google access tokens expire
after one hour with no refresh; Docker ran out of network address pools.
`gmail.messages.send` has succeeded once live (run 3, operator report); repeated
live qualification is still open.

## Fresh-start pass — 2026-10-13

The operator then ran the draft **and send** test live on the MacBook Air. Both
succeeded, but only after many manual corrections. Every one of them is fixed
here so that a wiped Mac can go from `git clone` to both tests with the single
guide [FRESH_START.md](FRESH_START.md).

| What went wrong live | Permanent fix |
| --- | --- |
| Long multi-line command chains broke when pasted; `.venv`, `init-config`, `SSL_CERT_FILE`, the wizard, `build` and `up` were separate steps. | `scripts/live-compose.sh setup` runs all of them in order, skips finished steps and prints the fix for each failure. Python on macOS is pointed at `/etc/ssl/cert.pem` automatically. |
| Old installations held ports and network space; cleanup needed hand-typed Docker filters. | `wipe-all` removes every SteerArco project, volume, image and local agent file after a typed confirmation (never other projects); `reset` removes one installation. |
| The pairing command ran under `python3` (Anaconda 3.11 / system Python), and a leftover Codex entry stopped pairing with a traceback (`EXISTING_MCP_CONFIGURATION`). | The command picks Python 3.12+ itself; a SteerArco entry whose credential is gone is replaced automatically, a working one with `--replace`; a foreign entry is never touched; failures print what to do, without a traceback. |
| The package was installed with a console script; Scope & Rules were typed by hand; proposal IDs were copied from Codex. | Dashboard **Get started** checklist with **Install**, a **Quick setup** that fills the rules from one agent and one connection (`GET /v1/policies/suggestion/{agent}/{connection}`, review then save), and a **Proposals waiting for you** list (migration 023). |
| "Save restrictions" appeared to do nothing: the editor did not say which of six connections it changed, errors appeared only at the top of the page, and no revision change was shown. | The editor names the connection, account and revision it edits and highlights its card; results and errors appear beside the button and show `revision N → N+1`; inactive connections are collapsed; connecting the same account again shows a warning; actions Google has not granted are marked. Errors at the top now scroll into view. |
| Codex prompts needed client, contact and connection IDs plus the revision; a new task needed `bind`, `unbind` and a Codex restart; reused keys failed with `COMMAND_HASH_MISMATCH`. | `steerarco_context` (`GET /v1/agent/context`) gives the agent its permitted connections, current revision and an envelope template; the anchor IDs come from `agent_scope_anchors()` (opaque IDs only, only for agents listed in the rules). Task tools take `root_id`, so no binding or restart. Idempotency keys are optional. Errors carry a plain next step. |
| Dispatch needed Codex. | **Prepare for review**, **Create draft now** / **Send email now** buttons drive the same governed routes. |
| Gmail's one-hour token required **Refresh health**, whose new revision then failed running tasks (`CONNECTION_VERSION_CHANGED`). | The broker renews Google access in memory from the same grant before dispatch and verification reads; nothing durable or revision-bearing changes. A refused renewal is a known no-effect outcome (`PROVIDER_TOKEN_RENEWAL_FAILED`). |
| The operator session ended after one hour (bound to the Google ID token). | 12-hour sessions ending after 4 idle hours (configurable), membership rechecked on every request. |

Bridge/artifact **0.4.0**. Migration **023** (additive). `services/adapters.py`
changed, so the connected adapter configuration digest changes (see step 2 of
*Deploying this branch*). Verification: 814 unit tests; PostgreSQL 18 integration
including a fresh-start flow through the real stdio bridge; and a new Chromium
test (`tests/browser/fresh-start.test.ts`) that drives the whole dashboard on a
real PostgreSQL 18 kernel with simulated Gmail, from sign-in to a draft and a
send.

## Fixes

| Area | Problem | Fix |
| --- | --- | --- |
| CI | Every "Phase 1 kernel acceptance" run since 2026-10-05 stopped at *Build and boot*: Buildx Bake (0.37.2+) asks for an `fs.read` entitlement for build secrets outside the working directory, which CI cannot grant. | `scripts/stage-build-ca.sh` copies `STEERARCO_CA_BUNDLE` to the ignored `.runtime/build-ca.pem`; both Compose files read the build secret from there. TLS verification is unchanged. |
| Connected effects | Failures before the mutating request left the process (update preflight 5xx/timeout, authority or connection change after admission, unreadable credential, changed verifier) became `OUTCOME_UNKNOWN`, holding the write/send forever with nothing to reconcile. | Outcomes are classified by whether the primary request was sent; pre-I/O refusals settle `FAILED_NO_EFFECT` with `primary_request_sent: false`. |
| Connected leases (I05) | The live composition never expired attempt leases; a broker crash left `ATTEMPT_STARTED` forever and the reconciliation CLI refused it. | The connected broker sweeps leases expired >120 s (skipping its own in-flight work) into `OUTCOME_UNKNOWN`; the CLI recovers an orphaned attempt before observing it. |
| Cancellation (I03) | A legacy finish overwrote a newer cancellation with `SUCCEEDED`/`FAILED`. | Migration 022: the root stays `STOP_REQUESTED`/`CANCELLED`; the effect and ledger settlement are still recorded. |
| Storage (I02, I07, R25) | Deletions never returned bytes to `storage_quotas`; nothing scheduled deletions; refused staging left orphan files. | Migration 022 reclaims allocation on deletion; the janitor collects unreferenced, retention-expired resources every 60 s (`--no-collect` to disable); refused staging discards its files. |
| Workflow label (I04) | Connected tasks showed `WAITING_REVIEW` after a failure or approval. | Labels now distinguish `APPROVED`, `UNCERTAIN`, `FAILED_NO_EFFECT` and `PARTIAL_FAILURE`. |
| Gmail draft verification (live finding) | On a real Gmail account the draft was created exactly as approved, but SteerArco recorded `OUTCOME_UNKNOWN`: Gmail replaces a stored draft's Message-ID, and the readback required SteerArco's own Message-ID. Recipients, subject, body, Cc/Bcc and single-part checks all matched. | Drafts are attributed by the draft and message IDs returned for SteerArco's own create request (or the durable receipt) plus exact content; the Message-ID is still required for sent mail, which is not yet qualified live. The simulated Gmail in the walkthrough test now rewrites draft Message-IDs too. |
| Live installation setup (live finding) | Every terminal needed four `STEERARCO_LIVE_*` exports. In the live test, pasted lines merged (`steerarco-live-codex-testexport`, port `18020export`), a second empty installation started with mismatched passwords, and port clashes and Docker network exhaustion had no diagnosis. | `init-config` and `remember` record the installation in `.local/live-install.env` (no secrets, parsed as data); later commands need no exports, and a disagreeing export is refused. New commands: `settings`, `doctor` (Docker, ports, network space, leftover projects, Python 3.12), `google-setup`, `reconcile`. Bash and Python resolve identically (tested, including Bash 3.2 compatibility mode). |
| Agent status | An attempt still running under a live lease was reported `UNCERTAIN`, so agents and the SDK's `wait_for_review` stopped and reported an unknown outcome for work that then succeeded (seen as an intermittent CI failure on slower arm64 runners). | A live-lease attempt reports `IN_FLIGHT`; an expired, missing or unreadable lease, or a recorded uncertain effect, still reports `UNCERTAIN`. |
| Sessions | The in-memory session map was never pruned; there was no way to sign out. | Expired sessions are pruned and the map is capped; `POST /v1/auth/logout` and a **Sign out** button end the session. |
| OIDC | Tokens with random key IDs forced a JWKS download per request under a global lock. | Unknown-kid refreshes are limited to one per 30 s. |
| HTTP | No read timeout (stalled clients held threads); malformed `Content-Length` dropped ingress connections; an int `code` crashed the error handler; the approval UI could be framed. | 30 s handler timeouts, 400 for bad lengths, robust error codes, `X-Frame-Options: DENY` and `frame-ancestors 'none'`. |
| Agent binding | `bind` was one-way: a bound Codex/Claude MCP process exposes only the bound tools, so the same enrollment could never propose a second task. | Bridge/artifact 0.3.2 adds `unbind --credential-file`, which removes only the managed `--root` argument under the same checks as `bind`. |
| Performance | Accepting a proposal or retrying a draft loaded every table for the whole tenant; the worker's 4 Hz polls and per-operation lookups had no indexes. | Root-scoped lookup; migration 022 adds the missing indexes. |

## Deploying this branch

1. Apply migrations `022_settlement_storage_hardening.sql` and
   `023_operator_proposal_list.sql` (the normal migration runner does this;
   `startup_check` requires both). They are additive.
2. `services/adapters.py` and the `issue_triage` package source changed, so the
   connected adapter configuration digest and the `issue_triage` /
   `service_workflow` package digests change. Before upgrading a live test
   tenant, let in-flight connected tasks finish (or cancel them); afterwards,
   reinstall those packages from **Available packages**. Old operations that
   were prepared but not dispatched will settle `FAILED_NO_EFFECT` instead of
   dispatching under a different verifier.
3. Restart the janitor and connected broker so the collector and lease sweeper
   start.

## Product decisions (2026-10-11) — not yet implemented

- **Tenant budgets reset weekly.** Today `tenant_quotas.spent` is a lifetime
  total; with the documented example ceilings a live tenant stops after roughly
  100 provider calls. Implement weekly windows (spent resets at the window
  boundary; in-flight holds stay charged to the window they were reserved in).
- **Finished-task evidence is kept for 2 weeks.** Today completed-task evidence
  (pinned invoice bytes, versions, payloads) is kept forever against a fixed
  64 MiB default. Set retention to 14 days after the root reaches a terminal
  state; the janitor's collector then reclaims it.
- **Released package versions are frozen.** Today any edit inside a domain
  package directory changes `package_digest` and breaks in-flight tasks bound
  to the old digest. Freeze released versions, ship each change as a new
  version, and keep old versions resolvable until their tasks finish.

## Decisions still needed before real customers
- **Database connections are not pooled.** Each transaction opens a new SCRAM
  connection (about 10 ms; a trivial `/v1/tasks` read takes about 23 ms), and the
  threaded servers have no concurrency bound, so a burst can exhaust
  `max_connections=200`. A bounded pool (e.g. `psycopg_pool`) is the next
  efficiency step; all session settings are already transaction-local.
- **Sessions and OAuth flows are process-local.** A restart signs everyone out,
  and more than one API replica would need shared session storage. Renewed
  Google access tokens are likewise kept per broker process.
- **Model limits.** The hosted model egress cuts tunnels at 60 s and the bridge
  sends `max_tokens`; slower or newer OpenAI-style models may need longer
  tunnels and `max_completion_tokens`.
- **Repository hygiene.** Running the test suites rewrites tracked evidence under
  `docs/evidence/` and `reports/`; `.DS_Store` is tracked; the pinned GitHub
  actions target the deprecated Node 20 runtime.
