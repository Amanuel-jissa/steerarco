# Bounded connected-service smoke tests

`scripts/live-smoke.py` prepares and executes **one fixed root using one existing connection**. It uses the normal HTTP SDK, task proposals, package preparation, independent exact approval, kernel dispatch and trusted provider receipts. It cannot install packages, connect accounts, change rules, confirm tasks, proxy provider APIs or create operator authority. Run it only against explicitly designated test resources.

Status at this handoff: orchestration is implemented and tested with the real local HTTP server, PostgreSQL kernel, encrypted request storage and injected provider transports. Gmail, Calendar and GitHub **live execution is NOT_RUN** because provider credentials and authorized test resources have not been supplied. These local tests are not provider qualification or installed Codex/Claude execution evidence.

## Prerequisites

Use the authenticated `live-tenant` server described in [LIVE_SETUP.md](LIVE_SETUP.md). Provision a nonfixture tenant and an independent HUMAN operator with the existing owner/operator permissions needed for proposals, confirmation and exact reviews. Finish [agent pairing](AGENT_ONBOARDING.md), connect an account as an authorized owner, restrict its actions/resources to designated tests, and install the current digest-pinned `issue_triage` or `service_workflow` package through the dashboard. Configure tenant rules and operator/agent permissions before running the smoke test. Registration and connection alone grant no task authority.

Supply:

- The self-hosted HTTPS server address; HTTP is accepted only for explicit loopback development.
- Existing tenant, enrolled agent, authorized client/contact and connection IDs. Fixture tenant IDs are rejected. The existing contact is accounting/task metadata; actual provider destinations must also be explicitly supplied and authorized.
- The connection's current revision, its supported action restrictions and designated test resources.
- The installed package's exact `name`, `version` and `digest`, from the dashboard or authenticated `GET /v1/agent/packages`.
- The protected credential JSON created by the installer. It contains the agent token, `kind: AGENT`, tenant, agent ID and `server_url`; it must be a regular nonsymlink file inaccessible to group/other users.
- An independently authenticated HUMAN JWT in `STEERARCO_SMOKE_HUMAN_TOKEN` for exact review and accounting inspection. Load it through your protected credential mechanism; never put it in a command argument, configuration, run-state file, source control or agent prompt. The server resolves its authority from current tenant membership. The smoke runner cannot mint this token.

No provider credential appears in smoke configuration. Provider credentials remain in the server-side encrypted connection store. The run state contains exact task content and evidence and is written atomically with mode `0600`; protect it as sensitive operational data.

## Configuration

Create one JSON configuration per new run. The following is a **template with required substitutions**, not an authorized destination. Replace every uppercase placeholder with an existing ID, approved value or designated resource; do not execute the template unchanged. All keys shown are required, and extra keys are rejected.

```json
{
  "schema_version": "steerarco.live_smoke/1",
  "server_url": "https://YOUR_SELF_HOSTED_SERVER",
  "tenant_id": "YOUR_NONFIXTURE_TENANT_UUID",
  "agent_id": "YOUR_ENROLLED_AGENT_UUID",
  "client_id": "YOUR_AUTHORIZED_CLIENT_UUID",
  "contact_id": "YOUR_EXISTING_CONTACT_UUID",
  "connection_id": "YOUR_EXISTING_CONNECTION_UUID",
  "connection_revision": "YOUR_CURRENT_POSITIVE_REVISION",
  "package": {
    "name": "issue_triage",
    "version": "1",
    "digest": "YOUR_INSTALLED_PACKAGE_SHA256"
  },
  "service": "github",
  "smoke": "github_create",
  "designated_test": true,
  "resources": {"repository": "YOUR_DESIGNATED_OWNER/YOUR_TEST_REPOSITORY"},
  "content": {"title": "YOUR_REVIEWED_TEST_TITLE", "body": "YOUR_REVIEWED_TEST_CONTENT"},
  "allow_gmail_send": false
}
```

Supported choices use the same enrollment and execution interfaces:

| Service / choice | Package | Resources | Exact content | Effects |
|---|---|---|---|---|
| `github` / `github_read` | `issue_triage` | `{"repository":"YOUR_DESIGNATED_OWNER/YOUR_TEST_REPOSITORY"}` | `{}` | One bounded repository read. |
| `github` / `github_create` | `issue_triage` | Same repository object | `{"title":"YOUR_TITLE","body":"YOUR_CONTENT"}` | One bounded repository read, then one issue creation. |
| `gmail` / `gmail_draft` | `service_workflow` | `{"recipients":["YOUR_DESIGNATED_TEST_RECIPIENT"]}` | `{"subject":"YOUR_SUBJECT","body":"YOUR_CONTENT"}` | One draft creation; no send. |
| `gmail` / `gmail_send` | `service_workflow` | Same explicitly authorized recipients | Same subject/body object | One send; additionally requires `allow_gmail_send: true`, separate send permissions and exact HUMAN approval. |
| `google_calendar` / `calendar_create` | `service_workflow` | `{"calendar_id":"YOUR_DESIGNATED_TEST_CALENDAR_ID"}` | `{"title":"YOUR_TITLE","description":"YOUR_CONTENT","start":"YOUR_APPROVED_RFC3339_START","end":"YOUR_APPROVED_RFC3339_END"}` | One event creation with `sendUpdates=none`; invitations are excluded. |

Gmail defaults to the draft choice; the runner has no implicit promotion from draft to send. Up to three designated recipients are allowed. Each content field is bounded to 2048 UTF-8 bytes. Adapter/package strict schemas apply, including no Calendar attendees or arbitrary Gmail headers. A new resource, content, package digest or connection revision requires a new reviewed root rather than editing an existing run.

## Prepare, independently confirm, then execute

From the reviewed repository checkout and its installed virtual environment:

```bash
PYTHONPATH=backend .venv/bin/python scripts/live-smoke.py prepare \
  --config /YOUR_PROTECTED_PATH/smoke-config.json \
  --state /YOUR_PROTECTED_PATH/smoke-state.json \
  --agent-credential-file /YOUR_INSTALLER_PATH/credential.json
```

The first `prepare` submits one bounded proposal and returns `WAITING_TASK_CONFIRMATION` with its proposal ID. In the authenticated dashboard, inspect that exact proposal, accept it, inspect its scope/budgets/deadline and explicitly confirm its task contract. The runner never performs acceptance or confirmation. Rerun the same `prepare` command, with the independent HUMAN JWT available. Preparation creates immutable operations and reviews; it performs no provider action. `WAITING_EXACT_REVIEW` shows the exact arguments, connection revision, policy binding, canonical argument bytes, provider method/URL/headers/body encoding, byte ceilings and immutable operation binding.

The runner independently reconstructs the package arguments and provider wire request; it verifies the immutable binding digest, manifest and request commitments, canonical argument SHA-256/length, and decoded provider-body SHA-256 against the operator's persisted operation record before showing it for approval. Scope previews, natural-language text, a local approval file and the presence of a connected account cannot authorize dispatch.

Execute the same saved root:

```bash
PYTHONPATH=backend .venv/bin/python scripts/live-smoke.py execute \
  --state /YOUR_PROTECTED_PATH/smoke-state.json \
  --agent-credential-file /YOUR_INSTALLER_PATH/credential.json
```

Inspect every displayed effect, destination, argument and irreversible-effect statement. Type exactly `APPROVE <displayed-review-digest>` to send the bound review decision through the independent HUMAN approval endpoint. Refusal or any mismatch stops before dispatch. If the dashboard has already granted the same immutable operation approvals, the runner verifies those server records and proceeds without issuing another approval. Approval is never inferred from an agent message.

For controlled noninteractive execution, `--approval-file` accepts only a protected file describing approvals **already independently granted on the server**:

```json
{
  "schema_version": "steerarco.live_smoke_approval/1",
  "root_id": "YOUR_PREPARED_ROOT_UUID",
  "review_digest": "THE_SAVED_REVIEW_DIGEST",
  "reviews": [
    {"operation_id":"THE_IMMUTABLE_OPERATION_UUID","binding_digest":"THE_IMMUTABLE_BINDING_DIGEST","challenge":"THE_SAVED_EXACT_REVIEW_CHALLENGE"}
  ]
}
```

Include all reviewed operations in their original order. The file must match the saved review exactly and every decision must exist as `APPROVE` with the same operation/binding in authenticated server state. The file cannot grant approval, bypass the interactive requirement for an unapproved root or broaden its payload. Do not add an automatic command that approves the server reviews.

## Evidence, duplicates and uncertainty

`SMOKE_VERIFIED` requires trusted provider readback receipts for every exact operation and durable accounting in the original root and every ancestor scope. Output includes receipts, partial completion and per-scope approved/spent/held amounts. Approved budgets must remain unchanged; spent costs must include the immutable logical request/read/write/send and egress ceilings; successful roots must have no remaining holds. Repeating a completed invocation inspects the existing root without another dispatch. Gmail evidence verifies provider acceptance or draft persistence; **it does not verify email delivery**. Calendar evidence verifies that invitations were excluded.

Read-only inspection is reusable:

```bash
PYTHONPATH=backend .venv/bin/python scripts/live-smoke.py inspect \
  --state /YOUR_PROTECTED_PATH/smoke-state.json \
  --agent-credential-file /YOUR_INSTALLER_PATH/credential.json
```

The runner persists a stable command key before each mutation. A lost response after possible commitment preserves that pending stage/key and stops with uncertainty; subsequent invocations inspect without retrying that mutation. A crash with a pending key also requires inspection. An uncertain proposal/approval/prepare response may need operator inspection of the saved command identity before its result is known. An uncertain provider write preserves the existing root and budget holds. Use the server's trusted read-only reconciliation for a known provider receipt; a lost response without a usable receipt can remain held and unresolved. Do not delete the state and resend, reset budgets or fabricate evidence.

Exit status is `0` for a safe checkpoint or verified smoke, `1` for a blocked/invalid invocation, and `2` for known uncertain outcomes. Review the JSON status, not exit status alone. Concurrent changes to policy, agent authorization, connection revision or revocation are enforced again by the server before dispatch. Partial completion is reported and never described as atomic multi-service execution. Issues, drafts, sent mail and events are external effects: there is no universal rollback or exactly-once claim. Cleanup needs a separately authorized workflow; the smoke runner performs none.

## Reproduce local checks and record a later live run

```bash
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit/test_live_smoke.py tests/integration/test_live_smoke_http.py -q
```

PostgreSQL tests require the documented protected `STEERARCO_TEST_ADMIN_DSN`. They check actual local HTTP stages, genuine restricted agent enrollment, independently confirmed task contracts, immutable transformed wire-byte commitments, trusted injected provider effects, repeated invocation, every ancestor debit and lost-response holds. JWT signature validation has separate authentication tests; the smoke HTTP fixtures inject an independent HUMAN identity and do not claim live OIDC verification.

For a later live run, retain the reviewed source commit, server/database/platform versions, package name/version/digest, adapter manifest/API version, enrollment artifact/agent version, designated connection ID/revision, configuration digest, root/operation IDs, operator decisions, provider receipts and ancestor-ledger output. Record the start/end time, verified effects, latency, setup effort, interventions and unresolved outcomes. Protect content and identities; never archive tokens. Mark each provider/action **live smoke tested** only after its designated resource has a verified effect. A bounded smoke pass does not qualify concurrency, provider quotas, all failures/reconciliation, security isolation, benchmarks or production readiness. Actual Codex/Claude/model-driven runs and full provider qualification remain separate handoff checks.
