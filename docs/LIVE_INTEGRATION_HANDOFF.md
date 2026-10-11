# Connected services, agents and rules handoff

Work is restricted to `codex/steerarco-agent-extensibility`, based on remote HEAD
`da3888601db4e1a9aa590e3fb25ce5ceb4c7f9ab`. No main merge or production deployment
is authorized or performed. [BUILD_PROGRESS.md](BUILD_PROGRESS.md) retains the
baseline, sequence and historical checkpoints. The current Markdown specification
is authoritative; historical PDFs and prior evidence are retained.

## Implemented boundary

The operator front panel now manages a truthful Gmail/Calendar/GitHub service
catalog, protected tenant/owner connections, device-paired Codex CLI/Claude Code/
HTTP identities, versioned structured policies/presets and side-effect-free
previews. Registration, recent connection, task authority and verified isolation
are displayed separately. Dropbox remains an adapter extension target.

These extensions reuse the immutable package/envelope registry, original typed
contracts/PDDL/independent native validation, operation/attempt identities,
deduplication, root/ancestor ledger and controlled store. Migrations 016–021 are
additive. Connection/enrollment/configuration histories are management records,
not a second accounting or execution system. Legacy core authority, scheduler,
ledger, validator and recovery algorithms remain intact; narrow registration
wrappers and current-policy gates protect the same operations.

Connected packages lower typed bounded proposals into the existing validated IR
and immutable operation binding. Confirmed task scope, untrusted proposed
arguments, approved content and exact provider payload commitments remain
distinct. Every effect needs the original kernel gates, current connection and
policy revisions, exact human review and a trusted verifier. Current restrictions
cannot silently broaden active tasks. The front panel's diagram reads these
stored validated plans, including multiple operation plans; it is not a second
execution representation.

The trusted SERVICE broker has its own restricted SQL role and provider-only
egress. It admits and charges the existing attempt before reading server-side
credentials. Agents receive no credential, arbitrary provider proxy, approval,
package-installation or evidence endpoint. Unknown/possibly committed outcomes
retain durable holds and never cause a blind mutation retry. Revocation blocks
forward execution while preserving history and qualified read-only
reconciliation. Already-started remote effects may finish after revocation.

## Packages and capability status

| Capability | Implementation | Qualification |
| --- | --- | --- |
| Invoice | Original curated fixture workflow, exact mail binding and conditional controlled draft recovery retained | Original regression/local fake-provider checks; live LLM/provider qualification NOT_RUN |
| Internal report | Original package, independent validation, exact report update and conditional newer-head protection retained | Local controlled-store/effect/accounting/browser checks; live LLM NOT_RUN |
| Issue triage | New package-defined bounded GitHub issue read/create/update workflow using the same IR/kernel/broker | Local simulated-provider effects with real PostgreSQL accounting; live GitHub/LLM NOT_RUN |
| Gmail and Calendar | Narrow adapters and `service_workflow` package through the same governed connected execution path | Local protocol/governance checks; real designated-account effects NOT_RUN |
| Codex CLI | Integrity-pinned bridge/config shape accepted by installed CLI; single root MCP and HTTP SDK | Local installer/pairing/MCP checks; actual governed CLI model execution NOT_RUN |
| Claude Code | Config-preserving bridge and documented MCP entry | Local bridge/config tests; native CLI acceptance and live model execution NOT_RUN |
| Live tenant identities | Fixed issuer/audience/JWKS RS256 verification, Google browser sign-in, immutable issuer/subject mapping, current DB roles | Local authentication/browser protocol checks; actual Google/external IdP test NOT_RUN |
| Google service consent | Official Web OAuth flow for action-derived Gmail/Calendar scopes, browser-bound state/PKCE, existing versioned connection mutation | Local callback/session/replay/authority checks; actual Google consent and designated-resource qualification NOT_RUN |
| External agent isolation | Explicit boundaries documented; existing hosted fixed-root isolation preserved | Registration/skill installation does not verify the external host |

Google browser sign-in and Gmail/Calendar consent redirects are implemented.
The API's own Web OAuth client secret is configured once in protected storage;
Google account passwords remain on Google's page. First-run subject verification
precedes tenant provisioning, and callback login requires an existing immutable
operator mapping/current HUMAN membership. Connection consent uses current
operator session/CSRF/Origin and preserves existing connection restrictions,
credential histories and governed mutation. State is browser-bound, process-local,
bounded, valid for ten minutes and single-use before provider I/O; API restart
cancels pending flows and failed exchanges are not retried. This adds no database
migration. See [Google quickstart](GOOGLE_QUICKSTART.md) and
[the management contract](../contracts/live-integration-openapi.json) (27 paths since `/auth/logout` was added).

Protected credential entry remains available; automated GitHub OAuth redirects
and GitHub App installation are not implemented. Fine-grained GitHub PAT scopes
cannot be generically introspected: the UI reports that limit. Gmail verified acceptance
does not mean delivery. GitHub PATCH lacks an atomic documented expected-version
condition, so concurrent issue updates remain unqualified. Calendar updates use
ETag/If-Match, exclude invitation/conference/recurring-event modifications and
send no invitations. External effects have no universal rollback or exactly-once
execution guarantee.

The connected package binds one connection per root. Multiple bounded actions
retain separate operation identities and partial completion. A cross-service
activity currently requires independently confirmed roots; a single plural-
connection root is a remaining compatible extension, not an advertised feature.
The hosted gateway still binds one original root and cannot select another task.

## Reproducible evidence

Evidence under [evidence/live-integration](evidence/live-integration/) records the
unchanged baseline and incremental/final local checks. Baseline: 243 Python unit
tests, 20 reference tests, six Node vectors and the unchanged archived startup
passed. Candidate `28361ff91aa421ebddab48582d4d0e9c891ef082` passed all **473 unit
tests, 150 PostgreSQL integration tests, fifteen browser workflows, 20 reference
tests, six Node vectors and 55 client conformance assertions**, with zero skips.
Its committed archive passed fresh startup, locked build, 134-file deployed-source
equality and actual process/storage/hosted-agent physical isolation probes. The
agent probe produced zero provider-call/effect deltas and unchanged storage;
its running-profile route and live-model checks remain explicitly NOT_RUN.
The same candidate's separate self-hosted test composition also started with
all current migrations and zero tasks/operations/connections. See the
[evidence guide](evidence/live-integration/README.md) and
[verification manifest](evidence/live-integration/verification-manifest.json).
The early `baseline-integration` files are an **early regression run** of
the original 80 integration tests during incremental development, not an
unchanged-checkout integration claim. Final source/configuration hashes and
command identities are recorded in the verification manifest. Earlier failed
checks are retained separately with their corrections and exact scope.

Local connector tests use deterministic provider transports and assert actual
fixture state changes, trusted readback, unknown holds, no duplicate mutating
replay and durable ancestor accounting. Real PostgreSQL tests use disposable
databases and restricted API/broker roles. These are implementation checks, not
live-provider qualification. Browser workflows exercise real fixture APIs,
pairing, policy preview, exact review and actual controlled report content.

Reproduce with the locked dependencies and a disposable PostgreSQL18 controller:

```sh
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit -q
PYTHONPATH=backend .venv/bin/python -m pytest tests/integration -q --tb=short
python3 -m unittest discover -s reference -p 'test_*.py' -v
node reference/hash_vectors.mjs
npm run build --prefix client
STEERARCO_BROWSER_URL=http://127.0.0.1:18001 npm run test:browser --prefix client
```

The integration command requires protected `STEERARCO_TEST_ADMIN_DSN`; browser
setup requires the designated fixture stack and existing operator-bootstrap file.
Do not print these secrets. Preserve source/configuration hashes and test output;
do not reinterpret skips or missing inputs as PASS. Consult the repository's
original acceptance runner for hosted isolation, deployed-source and restart
checks; those regressions remain required.

## Versions and official sources

Local host: Linux x86_64, Python3.12.14, Node24.19.0, npm11.9.0,
PostgreSQL18.0; container bases remain the existing digest-pinned Python3.12.12,
Node24.11.1 and PostgreSQL18.0. Client locks pin TypeScript5.9.3, Vite7.3.6 and
Playwright1.56.1; browser checks use Chromium151.0.7922.173. The enrolled zipapp
is version0.3.1 with its exact source-dependent integrity digest supplied by the
authenticated server. Package and adapter digests come from the runtime registry
and exact frozen execution manifest, never a model description.

Installed Codex is `codex-cli 0.159.0-alpha.3`. Claude Code is absent; official
package2.1.289 metadata was inspected without claiming execution. The current
official Google discovery/GitHub REST schemas and Codex configuration schema
were retrieved from official repositories and pinned with SHA-256. Rendered
provider/agent documentation hosts were blocked by the session proxy. Source
links, revisions and exact hashes are in [SERVICE_CONNECTIONS.md](SERVICE_CONNECTIONS.md)
and [AGENT_ONBOARDING.md](AGENT_ONBOARDING.md).

## Live checks and missing inputs

The user will connect services and agents after independent implementation and
local verification. Account details are not required to complete that work. No
designated live accounts/resources or credentials were used here. Actual Google
browser sign-in/consent and designated-account effects remain **NOT_RUN**; local
OAuth transports and browser fixtures are implementation evidence only. Do not
use the repository under development, schema examples or invented addresses as effect
destinations. Live provider, actual Codex/Claude model, external IdP, native
Mac/Windows, rate-limit/concurrency and participant/operator study checks remain
**NOT_RUN** until the operator configures access and designates test resources.

Required non-secret inputs: test sender and permitted recipients; calendar ID;
test repository; server/issuer/audience/JWKS and tenant/operator/SERVICE IDs;
installed agent/model versions; allowed model source fields/endpoints and budget;
Google Web OAuth client ID and exact fixed application/setup redirect origins;
secret environment names or protected file paths. Keep secret values outside chat,
source, commands, prompts, evidence and logs. Each live run records exact source,
configuration, package/adapter/model/platform versions, confirmed root, approvals,
actual observed effects and original durable accounting.

Reusable bounded [live smoke tests](LIVE_SMOKE_TESTS.md) stage an enrolled agent
proposal, stop for dashboard human acceptance/confirmation, freeze exact
operation review and require a separate authenticated human approval before
agent execution. They keep stable identities and inspect trusted receipts and
ancestor balances. Gmail defaults to a draft; sending requires a separately
designated send smoke. They have local test-transport coverage and are not
recorded as live execution.

## Remaining release gates

Use [LIVE_SETUP.md](LIVE_SETUP.md) and the focused setup/API guides before staging
tests. Production requires audited ingress/identity/egress isolation, operational
secret management and key rotation, qualified connector concurrency/rate-limit/
failure/reconciliation behavior, external-agent enforcement, monitoring/backups,
and completion of the specification's existing release gates. Benchmark and
operator studies are separate milestones with matched workloads, completion,
unauthorized/duplicate effects, uncertainty, false blocks, latency/model cost,
interventions and setup effort. Any Clawvisor comparison needs pinned versions
and equivalent capability/boundary conditions; no comparison was run here.

Rollback preserves the additive schema, credential/enrollment histories, root
budgets, exact approvals, unresolved-operation holds and evidence retention.
Recovery remains conditional on the current document head and separately
confirmed original restoration authority. An application rollback or disconnect
must never erase uncertainty or overwrite a newer edit.

## Google follow-up verification

Current follow-up: 558 unit, 154 PostgreSQL18 integration, ten OAuth browser
fixtures, client/reference checks, source equality and Linux process isolation
pass. Fresh full 25-check browser validation is BLOCKED by disk capacity; stateful
retries preserve prior recovery protection. See
[evidence](evidence/google-onboarding/README.md) and its source manifest. Actual
Google sign-in/consent/effects and native-agent/model checks remain NOT_RUN.
No database migration or existing identity/budget reset is required.

## Existing-installation recovery

For a retained database whose bootstrap configuration no longer matches its tenant,
use [the local recovery procedure](LIVE_RECOVERY.md). It preserves stored authority
and accounting, verifies historical encryption keys, and requires independent signed
Google verification and explicit local administrator confirmation for a new login
alias. Do not regenerate tenant identities or delete volumes to repair a mismatch.

### Localhost operator session compatibility

Google callbacks and protected token login share a cookie builder. A validated
Google HTTP loopback origin permits the standalone local browser session without
Secure so Safari can retain it; HTTPS/default settings require Secure. HttpOnly,
host-only scope, SameSite=Strict, expiry, server-side identity verification,
current membership and CSRF remain enforced. No request header changes the
transport decision. The configured loopback gateway must stay on the trusted
operator host; external deployment requires HTTPS. A missing session after a
Google return is now visible in the front panel instead of a silent login loop.

See the existing-installation update steps in
[Google quickstart](GOOGLE_QUICKSTART.md#safari-returns-to-sign-in-on-localhost)
and [versioned evidence](evidence/operator-session/results.json). No migration,
tenant recreation, permission change, approval change or budget reset is needed.
Browser fixtures run the production HTTP callback, real browser cookie storage
and application frontend with synthetic Google/identity transports. They count
as local/CI protocol checks, not live Google or native macOS Safari qualification.

## Native agent root-binding compatibility — 2026-10-07

Bridge/binder 0.3.1 preserves native tool settings when changing the process's
fixed root. Existing registrations and pinned MCP archives remain usable through
the updated checkout binder; no schema migration, task recreation or accounting
reset is required. Invocation conflicts and newer detected changes still block;
uninstall does not adopt/remove operator-added settings. See
[repair and migration guide](AGENT_BINDING_FIX.md) and the dedicated credential-free
Agent root binding CI workflow. Real native macOS/model/provider qualification
remains NOT_RUN by the implementation environment until run by the operator.

## Retained Gmail readback renewal — 2026-10-08

The protected observer can use an operator-renewed token for the same verified
Google OAuth grant while retaining immutable historical task/configuration/content
bindings. No adapter source, package reference, SQL migration, MCP tool or root
identity changes. The operator-only broker-container helper inspects eligibility
without provider I/O, then performs one original-kernel-metered reconciliation.
See [recovery, migration and remaining requirements](GMAIL_READBACK_RECOVERY.md).
Different/rotated grants and missing continuity proof remain blocked for renewal;
unknown effects and holds survive. Fixture/real-PG CI and actual live qualification
are reported separately in the build progress and versioned evidence.

Final targeted evidence: [credential reconciliation](evidence/credential-reconciliation/results.json)
binds the executable commit to 699 unit/36 real-PG integration passes on both
architectures. Actual Google/native Mac/Codex qualification remains NOT_RUN here;
the separate full-stack CA-file startup blocker remains explicit.
