# Acceptance ownership and evidence

`PHASE_1_OBLIGATIONS.json` accounts for every R01–R34, T01–T40,
E01–E08 and G01–G10. It retains the normative assertion, responsible phase(s),
required environment, seed and evidence references. Original handoff catalogs
are preserved; their authoring statuses are not implementation results.

Phase 1 owns B01–B06 and the minimal complete M1 workflow. In particular, E01
requires real PostgreSQL with 100 independent connections, randomized ancestor
accounting, amendments/settlements and disconnects. E03 requires real controlled
storage and key/pin/CAS races. E04 requires Python, Node and browser byte
correspondence, including all material review mutations. An M0 pass substitutes
for none of these.

Split cases retain their full requirements: fake-provider acceptance in Phase 1
never qualifies a live Resend capability; the minimal UI never completes all
six Phase 2 views; a process restart never completes Phase 3 PITR/failover.
Bounded alternative-route search and its oracle corpus belong to Phase 2,
while Phase 1 must independently validate its fixed executable route.

Every evidence run must record commands, source commit, configuration and
environment, deterministic seed/schedule, expected and observed assertions,
and raw traces. Tests that cannot execute are NOT_RUN. Failures are FAIL.
Passing selected assertions does not mark an entire case, experiment or release
gate PASS when other required assertions remain unexecuted.

The final `PHASE_1_HANDOFF.md` and gate report state acceptance explicitly.
Production release remains outside this phase.

Final local M1 decision: **ACCEPTED** at `86f4508`; see `PHASE_1_GATE_REPORT.md`.
The derived JSON map now records every obligation's executed local scope, actual
evidence/check locator and later-phase status. Full split families remain pending;
G02 is passed only for the tested PostgreSQL kernel/configuration. Original
authoring catalogs are unchanged. The failed aggregate browser/contended archive
runs remain in their original evidence directories, with the resolving checks
recorded separately.

## Domain and agent extension acceptance

The authorized extension retains R01–R34/T01–T40/E01–E08/G01–G10 and their
historical source-bound evidence. It expands the B07–B13 work packages without
renumbering those obligations. Current implementation and exact observed results
are recorded in `AGENT_EXTENSIBILITY_HANDOFF.md`; no row below marks a test PASS
merely because a feature was implemented.

| Extension assertion | Existing obligation families | Required evidence |
| --- | --- | --- |
| Immutable owner/admin-approved packages; agent installation rejected; package quarantine/revocation | R03/R04/R08/R14/R15/R26; T13/T14/T16/T22; G01/G06/G07 | Current-role checks, unchanged durable definitions, zero unauthorized operations/attempts/effects |
| Generic task proposal plus human-bound root; invoice/report through common interfaces | R01/R05/R08/R09/R17/R19; T01/T23/T33; G01/G02/G04 | Same-kernel executions, exact root/scope/package/payload binding and durable accounting |
| Bounded PDDL compile and independent concrete validation | R05/R07/R10/R11/R12/R13; T09/T10/T14/T15/T17/T25/T27/T28/T30; E05/G01 | Positive supported-subset cases, anchored identities, explicit unsupported/bound errors, rejected forged initial authority |
| Exact tool arguments/resources/destinations/payload and trusted outcome verification | R13/R14/R15/R16/R19/R20/R21/R22; T04/T13/T19/T24/T35/T36/T38; E02/E04/G03/G04/G08 | Actual dispatch bytes/footprints; changed approved material causes zero attempts/effects; uncertainty retains holds |
| Real tool-using LLM and independent client portability | R01/R08/R17/R27; T01/T13/T23/T32; E04/E05/G01/G06 | Real model tool calls completing invoice/report plus independent-client execution; scripted protocol tests labeled separately |
| Agent filesystem/credential/network/model/output mediation and malicious instruction rejection | R04/R16/R27/R32; T13/T14/T19/T24/T32; G06 | Deployed process/credential/egress denial probes and scoped disclosure/accounting; precise external-client assumptions |
| Duplicate/concurrent/cancel/revoke/timeout/restart behavior | R17–R20/R23–R29; T01–T08/T26/T31/T33/T34/T36/T38; E01/E03/E06/G02/G03/G05/G07 | Real PostgreSQL races, actual effect counts, durable attempt/ledger/pin state and restart traces |
| Controlled report update and conditional restore | R23–R25; T05/T06/T08/T12/T34/T39; E03/G05 | Original verified bytes, one restore hold, newer-head conflict preserving human edit and dependency pins |

Implementation means code exists; tested means a named assertion actually ran;
qualified means the enabled capability passed its required environment and owner
conditions. Record missing model credentials, permitted endpoint, live tool account
or isolated deployment as specific NOT_RUN inputs. Pure/parser tests, a fake model
or provider, historical Phase 1 passes and an API error response cannot substitute
for unexecuted live agent, process isolation or actual durable effect evidence.

## Connected integration acceptance

Specification section 50 extends the same R/T/E/G families and B07–B14 tickets;
their original IDs and historical assertions remain intact. The vertical slice is
connect service → enroll agent → configure restrictions → confirm task → execute
through kernel → inspect verified evidence. The current source-bound commands,
results, migration record and external blockers belong in
`LIVE_INTEGRATION_HANDOFF.md` and `BUILD_PROGRESS.md`. The following table maps
assertions and test locations; a locator does not mark an entire requirement or
live release gate PASS.

| Connected assertion | Existing obligation ownership | Test/evidence locator and required observations |
| --- | --- | --- |
| Authenticated live tenant/operator roles; fixture credentials excluded; revoked/current membership | R04/R14/R15/R27/R32; T13/T15/T16/T22; G06; B08/B13 | `tests/unit/test_authentication.py`, `tests/integration/test_live_authentication.py`; live identity enrollment/configuration and production OIDC/deployed boundary qualification recorded separately |
| Google browser sign-in and narrow service consent preserve existing identity/connection authority | R04/R14/R15/R16/R26/R27/R32; T13/T15/T16/T22/T24/T35; G06/G07; B08/B09/B13 | `tests/unit/test_google_oauth.py`, `tests/unit/test_live_management_contract.py`, `tests/browser/google-onboarding.spec.ts`; exact Origin/CSRF/current HUMAN session, browser-bound expiring single-use state, S256 PKCE, login nonce, immutable current operator binding, no callback provisioning/redirect override/provider proxy, unchanged versioned connection mutation; actual Google sign-in/consent remains NOT_RUN |
| Narrow catalog/adapters, verified account/granted scopes, tenant/owner/resource/action restrictions | R03/R04/R16/R21/R22/R27; T13/T15/T16/T24/T37; E02/G06/G08; B09 | `tests/unit/test_service_adapters.py`, `tests/unit/test_service_connection_rules.py`, `tests/integration/test_service_connections.py`; bounded provider requests, official pinned references, unsupported integrations unavailable, credential values absent from results/logs |
| Refresh/reconnect/disconnect/revoke prevents later execution and preserves history | R08/R15/R19/R21/R22/R29; T08/T22/T31/T36/T38/T40; E02/E06/G03/G07/G08 | Connection and connected-execution integration suites; actual pre-attempt zero effects plus post-attempt honest uncertainty/history/reconciliation; provider revocation itself requires live test account evidence |
| One backend, device pairing, tenant-bound expiring single-use claims and restricted identity | R04/R08/R14/R15/R26/R27; T13/T15/T16/T22/T35; G06/G07; B10 | `tests/unit/test_enrollment_clients.py`, `tests/integration/test_enrollment.py`; expiry/replay/device mismatch/wrong tenant/redeem races/current owner; durable membership and zero self-approved roots/budget reset |
| Codex/Claude supported config preserves prior settings, repetition/uninstall; thin MCP excludes privileged paths | R03/R04/R16/R27/R32; T13/T14/T19/T32; G06; B10/B13 | Enrollment client tests, `AGENT_ONBOARDING.md`, `AGENT_BOUNDARY.md`; actual installed CLI/platform versions and governed tool-use demonstrations separately required; an MCP protocol fixture is not an installed-agent live run |
| Structured policy/presets compile by narrowing original typed contract/accounting; deny precedence/unsupported rules/preview | R05/R07/R08/R09/R14–R18/R26/R27; T04/T13/T16/T20/T22/T23/T24/T33/T34; E01/E04/G01/G02/G04/G06 | `tests/unit/test_scope_policy.py`, `tests/integration/test_scope_rules.py`, `SCOPE_RULES.md`; actual unchanged original root/ancestor charges/holds, immutable revisions, wrong-tenant/current-role denial, zero preview effects |
| Current/frozen policy and connection revision bound to exact operations; no silent scope broadening | R08/R14/R15/R17/R19/R20/R26; T04/T08/T22/T31/T33/T35/T36; G02/G03/G04/G06 | Scope and connected-execution suites; more-permissive policy edit still blocks old root, changed payload/config cannot use old approval, current SQL gates reject direct bypass before attempts/effects |
| Metadata/model admission enforces current/frozen rules and exact accepted destination/source/output scope | R04/R14–R17/R20/R27/R32; T13/T19/T24/T32/T33/T35; G02/G06 | Scope integration suite: rejected model destination creates no request/charge; accepted admission charges original root once; replay is nondispatchable; revoked policy blocks direct metadata read without charge; deployed model/output boundary remains separate |
| Meaningful third domain and bounded typed multi-action proposals use original IR/kernel | R01/R03/R05/R08/R13/R17/R19/R27; T01/T04/T09/T10/T17/T23/T24/T33/T35; E04/E05/G01/G02/G04 | `tests/unit/test_connected_arguments.py`, `tests/unit/test_agent_live_contracts.py`, `tests/integration/test_connected_execution.py`; issue-triage and service workflows, exact reviewed content/arguments, bounded effects/operations/ancestor accounting, compatible v1.1 agent contract and stored IR graph conformance, touched integration seams and effort recorded |
| Trusted outcome verification, partial completion and conservative provider ambiguity | R02/R10/R13/R20–R22/R28/R29; T02/T03/T07/T11/T25/T26/T31/T36/T37/T38/T40; E02/E06/G03/G07/G08 | Adapter/connected-execution tests; independently counted injected effects, lost-response UNKNOWN/retained hold/no blind replay, Gmail acceptance distinct from delivery, Calendar invitations absent, GitHub conditional-update limitation explicit; real provider conformance required for qualification |
| All regressions, malicious instructions/forgery/bypass/concurrent budgets/cancellation/restart/conditional restore | R04/R13–R29/R32/R33; T01–T08/T13–T17/T19/T22/T24/T26/T31–T40; E01/E03/E04/E06/G01–G08 | Existing unit, ledger, workflow, package, recovery, gateway and browser suites plus current connected suites; actual attempts/effects/ledger/pin/newer-head assertions; historical passing source alone is insufficient after relevant change |
| Actual LLM across invoice/report/third domain and actual Codex/Claude governed tool use | R01/R03/R04/R08/R17/R21/R27/R32/R34; T01/T13/T23/T32/T33; E02/E04/E05/G01/G06/G08 | Live run report with actual CLI/agent/model/package/adapter versions, designated resources, exact approvals, provider/observer evidence and original-root accounting; missing credentials/installations/resources NOT_RUN |

Local protocol/transport fixtures establish working code and deterministic
assertions within their named environment. They do not qualify real Gmail,
Calendar, GitHub, Codex CLI, Claude Code or LLM execution. Real provider tests need
explicitly designated accounts, calendar/repository/test recipients and authority;
no invented destination or production testing is permitted. Missing inputs must
be named precisely, and only their dependent checks remain NOT_RUN/BLOCKED.

Final candidate `28361ff` has 473 unit, 150 PostgreSQL integration and fifteen
archived-checkout browser checks passing with zero skips, plus reference,
contract, build, deployed-source and physical isolation checks. The independent
self-hosted test composition also passed current-source startup with no tasks or
connections. [Current evidence](evidence/live-integration/README.md) binds those
results to source/configuration hashes and separates fixtures, earlier failures
and every pending live qualification. Completed-root history checks in
`tests/integration/test_execution_history.py` assert the stored validated IR,
unchanged accounting, tenant/current-reader denial and absence of write grants.

Graphical polish, matched benchmarks and operator studies are distinct later
milestones in `tests/backlog.json`. The front panel and block diagram must render
the same validated execution representation. E07/E08 report completion,
unauthorized/duplicate effects, uncertainty, false blocks, latency, model cost,
interventions and setup effort on equivalent workloads/capabilities. A Clawvisor
comparison additionally requires pinned versions and an authorized equivalent
environment; without it the comparison is NOT_RUN. Missing operators cannot be
replaced by synthetic comprehension results. No table above declares production
readiness or authorizes a production deployment.

## Existing installation recovery

`tests/unit/test_live_recovery.py` covers preserved tenant/scope/configuration, full historical credential decryption, explicit confirmations, independent Google verification flow, wrong-account/fixture/ambiguity denials, protected backups, and concurrent/partial file-write safety. `tests/integration/test_live_recovery.py` asserts actual PostgreSQL binding immutability/identity resolution and preserved budgets/rows, stale-state refusal, restart mismatch refusal and quoted input safety. Current qualification and blocked checks are recorded in [recovery evidence](evidence/live-recovery/results.json); see [operator recovery](LIVE_RECOVERY.md).

### Operator callback/session transport

`tests/unit/test_operator_session_cookie.py` exercises the production HTTP
callback and protected token login with real cookie-jar restoration, plus default/
HTTPS Secure behavior and forwarding-header spoof resistance. The dedicated
`tests/browser/operator-session.config.ts` runs existing onboarding fixtures and
a real production-handler callback through Chromium/WebKit cookie storage and
the built frontend; identity/provider transports are explicitly synthetic. It
checks restoration/reload, HttpOnly/Strict attributes, CSRF rejection and the
visible loss-of-session error. Run `npm run build --prefix client`, then
`client/node_modules/.bin/playwright test --config tests/browser/operator-session.config.ts`.
See [evidence](evidence/operator-session/results.json) for actual platform/status
records. Real Google and native Mac Safari remain a separate operator smoke check.

## Credential renewal for an uncertain connected operation

`tests/unit/test_reconciliation_credentials.py` asserts one existing fixture
effect, unchanged content/verifier binding, same-grant renewal, identity/client/
scope/refresh-token mismatch, current restriction and race denial and no automatic
refresh/write retry. `tests/unit/test_reconcile_connected_cli.py` covers fixed
root/tenant/state checks, metadata-only inspection and redacted diagnostics.
`tests/integration/test_reconciliation_credentials.py` uses real PostgreSQL18
roles and immutable rows to assert accepted draft/read401/renew/readback, same
operation/approval/attempt, original ancestor debit/hold settlement, deduplication,
revocation, recipient restriction and preservation of newer cancellation.
The dedicated credential-reconciliation workflow also runs existing unit and
connected/service integration regression on both architectures.
Provider/model/native-agent qualification remains NOT_RUN by the implementation
environment; reported Gmail creation/read401 does not satisfy verified completion.
