# Self-hosted live-test setup

This is an operator guide for an explicitly designated test installation. The
existing `scripts/dev-up.sh` creates the isolated synthetic fixture environment.
It does not connect provider accounts or expose a public deployment. No production
deployment was performed for this extension.

For complete server startup, use [the standalone test runtime](LIVE_RUNTIME.md):
`scripts/live-compose.sh init-config`, configure the actual OIDC identity and
designated test authority **before first provisioning**, then build/start that
separate composition. It provides PostgreSQL, controlled writer, sandboxed
janitor, OIDC API, connected broker and loopback ingress using the existing pinned
images and restricted roles. Placeholder env files are under `examples/live/`.
Use authenticated HTTPS ingress for remote operator/agent access. The original
fixture composition and its credentials/volumes remain separate.

For Google browser sign-in and Gmail/Calendar consent, start with
[Google quickstart](GOOGLE_QUICKSTART.md). Its first-run helper verifies the real
Google subject before tenant provisioning and configures the operator's own Web
application OAuth client once in protected API storage:

```sh
PYTHONPATH=backend .venv/bin/python scripts/google-setup.py \
  --config-dir .local/live-google
```

Register the exact runtime redirect
`http://localhost:18020/v1/auth/google/callback` and first-run verification redirect
`http://localhost:18025/callback` on that Google client. Google handles account
passwords on its official page; SteerArco accepts no Google or app password.

## Database and identities

Use PostgreSQL 18 and the locked Python dependencies. Back up the database,
controlled store and connection-encryption key before migration. Preserve all
existing migration receipts and histories. Stop application writers while the
controller applies the additive migrations 016–021. The shared migration runner
checks SHA-256 receipts and uses the existing advisory migration lock; modifying
an applied migration fails closed.

Run the following from the checkout, with the administrator DSN provided through
protected environment configuration, never a command argument:

```sh
STEERARCO_MODE=live-tenant PYTHONPATH=backend .venv/bin/python scripts/live-init.py \
  --operator-config /absolute/protected/operator-config.json
```

`STEERARCO_ADMIN_DATABASE_URL` identifies the controller connection. Optional
`STEERARCO_INIT_CREDENTIALS_JSON` contains strong passwords for the separately
restricted `api`, `broker`, `worker`, `writer`, `recovery` and `janitor` roles.
These inputs must not be inherited by an agent or retained in shell history.
The non-secret operator configuration has exactly these fields:

```json
{
  "tenant_id": "<new tenant UUID>",
  "principal_id": "<human operator UUID>",
  "issuer": "<trusted HTTPS OIDC issuer>",
  "subject": "<verified operator subject>",
  "display_name": "Test operator",
  "client_id": "<internal client scope UUID>",
  "client_name": "Designated test scope",
  "contact_id": "<internal contact scope UUID>",
  "service_principal_id": "<trusted broker SERVICE UUID>",
  "quotas": {
    "read_calls": "100", "write_ops": "20", "send_ops": "5",
    "attempt_calls": "100", "app_egress_bytes": "1000000"
  },
  "live_connectors": true
}
```

UUID/issuer placeholders are invalid until replaced. Budgets are examples for
operator review, not defaults granted by registration. The initializer creates
an explicitly identified human owner, a trusted SERVICE identity, existing typed
client/contact scope anchors and the original tenant quota rows. It invents no
recipient address, task or approval. Repeating it retains an existing tenant's
roles, scope and budgets; changed authority requires explicit administration.
Fixture tenant IDs are forbidden. Additional human admin/reviewer/viewer roles
are provisioned through the existing database administration boundary.

## Protected runtime configuration

| Process | Required protected configuration | Boundary |
| --- | --- | --- |
| API | `STEERARCO_MODE=live-tenant`, restricted `DATABASE_URL`, `STEERARCO_CHALLENGE_SECRET`, `STEERARCO_OIDC_ISSUER`, `STEERARCO_OIDC_AUDIENCE`, `STEERARCO_OIDC_JWKS_URL`, `STEERARCO_CONNECTION_KEY`, controlled-store URL/token, fixed `STEERARCO_CONNECTED_BROKER_URL` and token | Human configuration, OIDC verification, proposals and exact review; no broker SQL credentials |
| Connected broker | `STEERARCO_MODE=live-tenant`, restricted `STEERARCO_CONNECTED_BROKER_DSN`, same connection key, `STEERARCO_CONNECTED_BROKER_TOKEN`, `STEERARCO_CONNECTED_SERVICE_ACTORS`, controlled-store URL/token | Kernel admission, historical credentials, narrow provider transport and trusted verification |
| Controlled writer/recovery/janitor | Existing separate database/store roles and protected storage configuration | Existing immutable bytes, evidence retention and conditional restoration |
| Model bridge | Existing fixed-root model endpoint/model/key configuration | Exact model disclosure policy and original root admission/accounting |
| Agent/MCP | Restricted enrolled identity file, server URL and one confirmed root | No provider/database/store/operator secret |

Google browser OAuth additionally requires API-only protected
`STEERARCO_GOOGLE_CLIENT_ID`, `STEERARCO_GOOGLE_CLIENT_SECRET` and
`STEERARCO_PUBLIC_URL`. The public URL is the exact application origin without a
path or trailing slash; remote origins require HTTPS. For Google operator login,
set the OIDC issuer to `https://accounts.google.com`, audience to that client ID
and JWKS URL to `https://www.googleapis.com/oauth2/v3/certs`. Service consent and
operator login are separate flows; neither provisions tenant membership. The
Google variables are never passed to an agent or model client.

The connection key is a base64-encoded random 32-byte AES-GCM key. The challenge
secret and broker token must be strong independent secrets. The SERVICE actor
mapping is a protected JSON object `{ "<tenant UUID>": "<SERVICE UUID>" }`.
The broker endpoint is fixed by the operator; callers cannot choose a provider
URL, tenant actor or tool. Do not expose this endpoint publicly.

Start the API and connected broker in separately isolated processes:

```sh
PYTHONPATH=backend .venv/bin/python -m steerarco.api --host 127.0.0.1 --port 8000
PYTHONPATH=backend .venv/bin/python -m steerarco.connected_execution \
  --host 127.0.0.1 --port 8098
```

Provide each process only its own protected environment. The commands assume the
existing controlled-store services are running. They are entrypoints, not a
qualified production topology. Use authenticated HTTPS ingress, bounded/redacted
logs, allowlisted provider/OIDC/model egress and the original storage/process
isolation. The fixture Compose networks intentionally have no provider Internet
route. Do not repurpose the fixture worker or give it live credentials.

OIDC accepts RS256 tokens from one configured HTTPS issuer/JWKS URL and audience.
`POST /v1/auth/login` accepts `{token}` through the operator UI and returns a
HttpOnly, host-only, SameSite=Strict session plus CSRF token. HTTPS sessions
retain Secure; the validated Google HTTP loopback profile uses the documented
[localhost cookie exception](GOOGLE_QUICKSTART.md#safari-returns-to-sign-in-on-localhost). JWT role, email and tenant claims grant
no permissions: the verified issuer/subject must have an administratively
provisioned immutable binding and current HUMAN membership. Sessions expire no
later than the verified token and are rechecked against current membership.
Fixture login/identities and fixture task-draft endpoints cannot authorize live
operations. Configured Google browser sign-in uses
`POST /v1/auth/google/start` and the fixed `/v1/auth/google/callback`; the same
verified issuer/subject mapping and current membership checks remain authoritative.
Login uses state, a browser cookie, S256 PKCE and OIDC nonce verification. Browser
flow state expires after ten minutes, is consumed before provider exchange and
is canceled on API restart; failed exchanges require a new flow. No callback
creates an operator, tenant, task or agent access. Other configured OIDC providers
continue to use protected token login.

## Complete the governed slice

1. Sign in to the configured test tenant. Open **Connected Services**, select
   Gmail/Calendar and narrow actions/designated resources, then use Google's
   official browser consent. GitHub uses protected official-token entry. Google
   connection start requires the current operator session, CSRF, exact configured
   Origin and idempotency key; callback rechecks current authority and uses the
   existing versioned connection mutation. Select only designated test resources.
   Inspect verified account identity, granted scopes, restrictions and health.
2. Open **Connected Agents**, select Codex CLI, Claude Code or HTTP, copy the
   integrity-pinned installation command, then independently approve the displayed
   device fingerprint. Inspect registration and connection state. Pairing grants
   no task or budget authority.
3. Open **Scope & Rules**. Publish the complete typed policy for that agent,
   connection, package, exact actions/resources/destinations, time window and
   original accounting dimensions. Save a reusable preset if useful. Preview a
   proposal and inspect its reasons; preview is not authorization.
4. Install the reviewed package version as a HUMAN owner/admin. The enrolled
   agent submits a typed envelope. Inspect the exact proposal/payload/model
   disclosure policy, accept it, delegate the existing bounded root scope to the
   agent and confirm the resulting typed contract.
5. Bind one MCP process or hosted gateway to that confirmed root. Submit the
   package preparation action. Inspect each operation's distinct arguments,
   provider request commitment, costs, policy/configuration revisions and exact
   content. Approve independently, then execute the registered dispatch action.
6. Inspect operation attempts, trusted readback receipts, actual provider
   resources and root/ancestor spent/held balances. Report each operation and
   unresolved outcome. An agent's success message is not evidence.

See [Connected workflows](CONNECTED_WORKFLOWS.md) for exact envelopes/actions,
[service connections](SERVICE_CONNECTIONS.md) for resource restrictions and
reconciliation, [onboarding](AGENT_ONBOARDING.md) for configuration preservation
and uninstall, and [rules](SCOPE_RULES.md) for current/frozen policy enforcement.
Gmail acceptance does not prove delivery. Calendar creation, issue creation and
sent mail have no universal rollback. No external exactly-once guarantee is made.

## Qualification and migration recovery

Do not run failure, concurrency or rate-limit tests against production or an
unidentified resource. Live qualification requires explicit sender/recipient,
calendar and repository identifiers, working credentials, installed agent/model
versions and exact human reviews. Keep secrets in protected files or the secret
manager; record only their configuration names and non-secret identities.

Restore application code only with schema compatibility verified. Retain the
additive schema, immutable histories, encrypted credential versions and key needed
for uncertain-operation reconciliation. A downgrade must not delete operation
identities, release holds or restore an older document over a newer edit. Inspect
started/unknown work before stopping a broker or revoking provider grants.
Production key rotation/KMS, secret-manager integration, native platform testing,
provider concurrency/reconciliation qualification and audited deployment topology
remain explicit release gates in [the integration handoff](LIVE_INTEGRATION_HANDOFF.md).

After pairing and independent task confirmation, use the staged
[bounded smoke tests](LIVE_SMOKE_TESTS.md) to review and execute designated actions.
No live credential is required for the local implementation and test suites.

## Existing-installation recovery

For a retained database whose bootstrap configuration no longer matches its tenant,
use [the local recovery procedure](LIVE_RECOVERY.md). It preserves stored authority
and accounting, verifies historical encryption keys, and requires independent signed
Google verification and explicit local administrator confirmation for a new login
alias. Do not regenerate tenant identities or delete volumes to repair a mismatch.
