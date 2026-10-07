# Exact review after an external agent prepares an operation

## Cause and boundaries

At baseline `9cd1833728fbaaa394e5ce72590486c5535862d8`, the dashboard's
**Inspect exact review** button fetched the current immutable review but compared
it with the browser's previously loaded task operations. If Codex or another
external client prepared after that snapshot, the operation was absent locally
and commitment verification correctly returned false. This is a reproducible
stale-state path; an individual failed review may also have another cause.

The button now discards previous review consent, refreshes the selected task,
run state and graph, and only then loads and verifies the exact review. Failed
reads and changed arguments still block approval. The existing binding, argument,
manifest and provider-request verification, human-only approval endpoint,
current policy/connection checks, root budgets and dispatch gates are preserved.
No database migration, new proposal, enrollment or budget reset is required.

## Resume an existing local test

1. In **Your tasks**, select the root returned when the exact proposal was accepted.
   The proposal ID, agent ID and connection ID are different identifiers.
2. With the older client, click **Refresh state** after the agent's successful
   `service_workflow.prepare`, then click **Inspect exact review**.
3. Inspect the exact action, recipient, subject, body, connection revision,
   operation ID and binding digest. Draft-only testing must show only
   `gmail.drafts.create`; quoted instructions in the body grant no authority.
4. Continue only when **Browser verified** is visible. Check the human review
   checkbox and approve the exact package operation. If verification still
   fails, retain this root and operation and investigate; do not bypass the block.
5. Ask the root-bound agent to submit `service_workflow.dispatch` with empty
   arguments and the existing test's chosen dispatch idempotency key, then inspect
   trusted status/evidence. Stop on uncertainty. Check Gmail Drafts and durable
   accounting; do not claim delivery from Gmail acceptance.

## Install the fix in the existing self-hosted installation

Run from the checkout, using its existing protected configuration and Compose
project. `git pull --ff-only` stops on divergent history rather than overwriting
local work. Commit/stash local changes deliberately if Git reports a conflict;
never include protected configuration or credentials in a commit.

```bash
git switch codex/steerarco-agent-extensibility
git pull --ff-only origin codex/steerarco-agent-extensibility
export STEERARCO_LIVE_CONFIG_DIR="$PWD/.local/live-google-ready"
export STEERARCO_LIVE_PROJECT=steerarco-live-google-ready
export STEERARCO_LIVE_PORT=18020
scripts/live-compose.sh config --quiet
scripts/live-compose.sh build api
scripts/live-compose.sh up -d --wait --wait-timeout 120
scripts/live-compose.sh ps
```

Reload the same configured localhost address to load the rebuilt client.
Retain the existing configuration, database volumes, connection, policy,
registration, root, approvals and accounting. Do not run `init-config`,
installation recovery, enrollment or `down --volumes` for this display fix.

## Reproducible credential-free verification

The operator-session browser suite runs the production UI and production HTTP
session handler against explicit synthetic identity and read transports.
The added cases cover preparation outside the browser, changed review content
and a failed fresh task read after prior checked consent. They verify that no
approval/dispatch mutations occur during inspection and synthetic ledger values
remain unchanged. These tests do not assert real provider effects or durable
database accounting; those remain covered by separate kernel/integration tests.

```bash
python -m pip install --require-hashes -r requirements.lock -r requirements-test.lock
npm ci --prefix client
npm run build --prefix client
client/node_modules/.bin/playwright install --with-deps chromium webkit
PYTHONPATH=backend client/node_modules/.bin/playwright test --config tests/browser/operator-session.config.ts
```

Pinned tools: Python 3.12.12, Node 24.11.1, TypeScript 5.9.3,
Vite 7.3.6 and Playwright 1.56.1. The `Operator browser session` GitHub workflow
runs unit regression and these browser tests on Ubuntu 24.04 ARM64 in Chromium
and WebKit. WebKit coverage is not native macOS Safari qualification.

Execution in the managed local environment is **BLOCKED** because provisioning
failed. [Credential-free CI](https://github.com/Amanuel-jissa/steerarco/actions/runs/37679830127)
for executable commit `2a81047f9e8168bfef965c69bdfa3657fa921bf7` passed:
**661 unit tests, the client build and 28 browser tests** in Chromium
141.0.7390.37 (Playwright 1194) and WebKit 26.0 (Playwright 2215), including
three new cases per engine. [Pinned evidence](evidence/exact-review/results.json)
records source blobs, versions and the downloadable CI artifact digest.
The separately triggered full-stack workflow is not a successful acceptance
result: ARM64 startup is blocked by a Docker Bake CA-file read permission request;
AMD64 was still running at evidence capture.
Real Gmail API, Codex/model and native Safari qualification for this fix are
**NOT_RUN** by the implementation environment. The operator's retained live
smoke test supplies those observations without equating fixtures with live use.

## A later Gmail HTTP 401 is a separate connection problem

Successful exact approval can be followed by a provider authentication rejection.
Gmail documents HTTP 401 as an invalid/expired access token (and potentially
missing scope authorization):
https://developers.google.com/workspace/gmail/api/guides/handle-errors#401_errors.

The current trusted dispatch reads the encrypted credential version selected by
the approved connection revision. It does not silently refresh credentials or
retry a mutation after HTTP 401. **HEALTHY** is the last connection observation,
not continuous verification. **Refresh health** uses the server-held refresh
token when available and rechecks provider token scopes and Gmail profile.
The refresh is admitted durably before provider I/O; failed refresh can leave a
reconnection-required state rather than claiming fresh health.

If a draft operation is durably `FAILED_NO_EFFECT` with trusted `NO_EFFECT`,
`retry_permitted: false`, no unresolved operations and no holds, preserve that
terminal root and its charged reads/attempts/egress. Refresh the selected Gmail
connection once. If unsuccessful, configure/reconnect **that same connection**
with Google consent and the same narrow account/recipient/action restrictions.
Keep the registration and policy; do not collect passwords or hand tokens to the
agent. Refresh/reconnection changes the connection revision, so the old approved
root and binding are not authorization for the changed connection.

Only after connection repair, create a separately confirmed draft-only smoke
test with the new connection revision and a new proposal idempotency key. Keep
all previous task history/accounting; this is a new explicit test, not a retry
or budget reset of the failed operation. Inspect the package reference, IDs and
current enforceable policy again; require exact human approval of the new
operation. A refreshed health observation alone does not qualify draft execution.

Root/ancestor ledger rows repeat the same hierarchical debit; do not add them as
separate provider effects. A single durable attempt can reserve/charge the
adapter's bounded multi-request envelope. Two `attempt_calls` do not prove that
two drafts or two independent durable attempts occurred. Verify actual effects
with the trusted result and provider resource, and distinguish reserved bounds
from measured provider calls.

The reported `workflow_status: WAITING_REVIEW` is a coarse package projection
that can remain after failure. It does not reopen a `FAILED_NO_EFFECT` operation.
For the reported run, `lifecycle: QUIESCENT`, `outcome: FAILED` and the immutable
operation/evidence identify the terminal result. Correcting that terminal-status
label is a separate remaining display improvement; do not reapprove or redispatch
based on the label.
