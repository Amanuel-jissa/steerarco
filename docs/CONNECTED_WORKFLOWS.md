# Governed connected workflows

`issue_triage/1` adds the third domain using the retained typed task, independently
validated PDDL/IR, operation binding, exact review, operation/attempt/receipt records,
and root/ancestor ledger. `service_workflow/1` uses the same gateway for Gmail and
Google Calendar. Connecting an account or installing a package grants no task
execution authority.

## Scope and boundaries

Each root binds one connection and one to four actions. Issue triage supports
`github.repositories.get`, `github.issues.list/get/create/update` in one designated
repository. Service workflows support `gmail.messages.list/get`,
`gmail.drafts.create`, `gmail.messages.send`, and
`google_calendar.events.list/get/create/update`. List requests have an explicit
`limit` of 1–20. Calendar lists require a bounded time window. Calendar writes
reject attendee, invitation, recurrence, and conference fields and request
`sendUpdates=none`. Gmail recipients are an explicit confirmed subset of the
connection's test-recipient allowlist. No merge, release, deletion, repository
administration, shell, or unrestricted provider proxy is exposed.

The retained public task-envelope limit is 65,536 canonical UTF-8 bytes,
including all arguments and model-policy fields. Every individual argument
ceiling is also subject to this aggregate limit; four maximum-sized Gmail bodies
are not a supported task. Oversized proposals fail `TASK_ENVELOPE_TOO_LARGE`
before creating task authority or effects. Internal preparation commands allow
at most 2 MiB to accommodate immutable IR, bindings and encoded provider payloads;
this does not widen the public task/API/SDK ingress limits.

A workflow spanning different connections requires separate independently
confirmed roots. There is no cross-provider transaction or automatic compensation.
Within a root actions dispatch sequentially; a later action cannot commit until
its predecessors have verified outcomes. A successful first action leaves the
whole root undecided until all actions verify. The front panel reports completed
and planned actions and a separate `workflow_status=PARTIAL_COMPLETION` when a
prefix has completed. Uncertainty and cancellation remain visible in root health
and lifecycle. An operator must inspect every root in a multi-service workflow.

The `client_id` and `contact_id` task fields are existing authenticated authority
anchors. They must identify the operator's authorized tenant metadata; they do
not designate a GitHub issue, calendar invitee, or mail recipient. Live tenants
must provision these metadata anchors through the protected administration setup.
Fixture tenant identities cannot create or execute live connections.

## Vertical slice

1. Authenticate as a live tenant operator and connect the explicitly designated
   test account in **Connected Services**. Inspect the provider identity, granted
   scopes, allowed actions, resources, health and connection revision.
2. In **Connected Agents**, select Codex CLI, Claude Code, or HTTP, copy the
   generated integrity-pinned command, register the device fingerprint, approve
   pairing, and redeem the short-lived single-use claim. Registration alone has
   no task authority. See [AGENT_ONBOARDING.md](AGENT_ONBOARDING.md).
3. Publish structured rules allowing the actual agent ID, package, connection,
   provider account ID, repository/calendar/recipients, and provider origin. Use
   `https://api.github.com`, `https://gmail.googleapis.com`, or
   `https://www.googleapis.com` as appropriate. Set bounded budgets, deadlines,
   prohibited actions and required review. Preview cannot authorize execution.
4. Install the reviewed package from `/v1/agent/packages/available`; submit a
   versioned task envelope through `/v1/agent/proposals`. The operator accepts its
   exact envelope digest and confirms its typed root contract. Acceptance creates
   only a restricted existing root scope for the proposing agent.
5. Submit `issue_triage.prepare` or `service_workflow.prepare`. Inspect
   `/v1/agent/tasks/{root}/review`, including exact arguments, argument bytes/hash,
   connection and policy revisions, independent validation and the actual
   prepared provider request. Approve the complete exact `reviews` array.
6. Submit `issue_triage.dispatch` or `service_workflow.dispatch`. The existing
   kernel reserves logical reads/writes/sends, commits a ticket, and durably
   charges bounded HTTP calls/bytes before the separately credentialed SERVICE
   broker obtains credentials and contacts the provider.
7. Inspect `/v1/agent/tasks/{root}` and `/graph`. Graph `plans` are the retained
   immutable operation IR, not a separate planner or UI execution model. Inspect
   durable receipts, attempts and every ancestor's `spent`/`held` accounting.

Issue task payload (all placeholders must be replaced by authorized test inputs):

```json
{
  "schema_version": "steerarco.issue_triage.task/1",
  "client_id": "AUTHORIZED_CLIENT_UUID",
  "contact_id": "AUTHORIZED_CONTACT_UUID",
  "connection_id": "CONNECTED_GITHUB_UUID",
  "connection_revision": "1",
  "repository": "DESIGNATED_OWNER/DESIGNATED_TEST_REPOSITORY",
  "intents": [{
    "action": "github.issues.create",
    "arguments": {
      "repository": "DESIGNATED_OWNER/DESIGNATED_TEST_REPOSITORY",
      "title": "Operator-reviewed test issue",
      "body": "Exact reviewed issue text"
    }
  }]
}
```

Gmail/Calendar use `steerarco.service_workflow.task/1`, `service` of `gmail` or
`google_calendar`, and `resources: {"calendars": [...], "recipients": [...]}`
in place of `repository`. Calendar confirms exactly one calendar and no
recipients. Gmail confirms no calendars and an explicit test-recipient list for
writes. Strict provider argument validators reject additional fields. Updates
require `expected_updated_at` for GitHub or `expected_etag` for Calendar.

Prepare proposals optionally provide `arguments: {"intents": [...]}` with the
same bounded action count and confirmed resources/actions. The proposed content
may change before preparation. Preparation freezes one operation per slot;
changed frozen arguments cannot reuse approval and require a newly accepted and
confirmed task with fresh exact review. Dispatch arguments are always `{}`.
Agent continuations still consume the original root's bounded segment allowance;
neither proposals nor registration reset any budget.

## Exact bytes, accounting and outcome verification

The accepted envelope/contract, proposed arguments, immutable reviewed
`OperationBinding`, and primary provider payload remain separate records. The
operation payload blob contains canonical typed argument bytes. Its manifest
also contains `provider_request`, compiled by the installed adapter with exact
method, URL, nonsecret headers, UTF-8 provider JSON or Gmail MIME/base64 body,
body hash, and bounded call/byte costs. Gmail Message-ID and Calendar event-ID
correlation values derive from the durable operation ID. Both the API validator
and broker recompute this representation; the protected final SQL dispatch gate
compares it again before credentials/HTTP. Altering arguments, encoded bytes,
correlation identity, policy revision, connection revision or action invalidates
that binding.

Predicted native/PDDL effects are not observations. Trusted adapter responses
and independent bounded readback verify the permitted outcome. Creates and
Gmail writes have at most two provider calls; updates have at most three;
reads have one. The root ledger charges the primary and verifier/preflight
calls, read costs, and a conservative outbound-byte ceiling including bounded
credential headers and HTTP framing. This ceiling is not a report of measured
TCP traffic or exact model cost. The runtime enforces those bounds. Existing
ranked ledger functions, durable identities, approval records and attempt fences
remain authoritative; there is no connector accounting engine.

Gmail `SUCCEEDED` means verified provider acceptance or saved draft, never
verified delivery. GitHub `updated_at` plus readback is not atomic
compare-and-swap; changes by concurrent writers can yield uncertainty. Calendar
updates use the provider ETag condition. External creates/sends/updates are
irreversible in these packages; no automatic rollback is claimed.

Connection/agent/policy revocation, package disablement, current permissions,
confirmation, deadlines, exact approvals and ancestor budgets are checked before
admission and again immediately before the primary provider request, including
after an update's preflight read. SQL requires the actual connection account,
provider origin, resources, permission and prepared costs in the policy footprint;
omitting these fields cannot evade destination or account restrictions. A possible commitment followed by
response loss becomes `OUTCOME_UNKNOWN`, retains the logical effect hold and
cannot automatically retry. A restart cannot acquire a second write attempt.
Lease expiry uses retained kernel recovery and preserves uncertainty. The
connected broker runs that recovery itself: every 15 seconds it marks
`ATTEMPT_STARTED` operations whose lease expired more than 120 seconds ago (and
that it is not currently dispatching) `OUTCOME_UNKNOWN`, keeping holds and pins.
The operator reconciliation tool applies the same recovery to an orphaned attempt
before its single observation; a still-live lease returns `ATTEMPT_LEASE_ACTIVE`.

A failure before the mutating request leaves the broker -- an update's preflight
read error, an authority/connection change detected after admission, or an
unreadable credential -- is a known no-effect outcome (`FAILED_NO_EFFECT`, with
`primary_request_sent: false` in the receipt evidence). The admitted attempt's
charges stay spent; the logical effect hold is released.

A restart between reservation and commit resumes the same operation and held
accounting. An expired unused ticket can be replaced after current authority and
exact approval checks; its predecessor is revoked. This creates no external
attempt, releases no uncertainty hold and resets no root budget.

The protected broker `/reconcile` route performs only a bounded read of the
already started operation. It charges the original root, allows at most three
observer admissions, and deduplicates command keys without readmission. It may
use historical connection credentials after local disconnection/revocation.
A known provider ID must come from durable trusted receipts. A GitHub create
with no known provider ID remains unknown; searching for similar title/body is
not proof. Calendar can read its deterministic operation-derived event ID.
Verified reconciliation settles the original operation and does not override a
newer cancelled root. Provider grants may themselves expire or be revoked,
leaving reconciliation blocked.

## Isolated connector broker setup

Run `python -m steerarco.connected_execution --host 127.0.0.1 --port 8098` in a
separate server process with protected environment configuration:

- `STEERARCO_MODE=live-tenant`
- `STEERARCO_CONNECTED_BROKER_DSN`: independent nonsuperuser database login granted
  `steerarco_broker`; the API/agent environment must never receive it.
- `STEERARCO_CONNECTED_SERVICE_ACTORS`: JSON mapping authorized tenant UUIDs to
  preprovisioned SERVICE principal UUIDs. Requests cannot supply SERVICE actors.
- `STEERARCO_CONNECTED_BROKER_TOKEN`: a random secret of at least 32 characters;
  server-to-server dispatch only, outside agent prompts/configuration.
- `STEERARCO_CONNECTION_KEY`: protected server-side connection encryption key;
  preserve it for historical credential revisions and reconciliation.
- Existing `STEERARCO_STORE_URL`/`STEERARCO_STORE_TOKEN` for the protected verified
  encrypted store.

The API receives only `STEERARCO_CONNECTED_BROKER_URL` and the narrow dispatch
token. Network policy must allow only the chosen API/broker/store/provider routes.
No public deployment is assumed. The Python class/protocol cannot constrain an
external agent's own shell, filesystem, other credentials or network access;
external enforcement requires the documented hosted isolation boundary or
operator-managed equivalent controls.

## Migration and reproducible evidence

Apply additive migrations 016–021 in numeric order with the protected migration
owner, preserving all prior migration receipts, volumes, histories and keys.
Migration 019 adds no execution or ledger tables. It wraps only connected
operation routing; historical invoice/report routes invoke the retained kernel
implementation. The old implementation remains inaccessible to runtime roles.
Do not reset a database or regenerate keys to upgrade.

Run the focused suite with the repository virtual environment and a disposable
PostgreSQL18 administrative DSN supplied through the environment:

```bash
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit/test_connected_arguments.py -q --tb=short
PYTHONPATH=backend .venv/bin/python -m pytest tests/integration/test_connected_execution.py -q --tb=short
```

The tests create isolated nonfixture tenants, real device pairing, encrypted
payloads and a separate restricted broker login. Injected provider transports
assert actual simulated effects, trusted readback, argument/provider-body
binding, ancestor accounting, cross-role denial, uncertain holds, restart,
reconciliation after cancellation/revocation, partial completion, concurrency,
policy changes and duplicate handling. A third-domain test runs the common HTTP
client and scripted model transport through durable model admission and kernel
tool use. This is protocol evidence; it is **not** actual LLM or live provider
qualification.

Actual provider/LLM and Codex CLI/Claude Code installed-tool demonstrations are
`NOT_RUN` until the operator supplies designated provider accounts/resources,
protected credentials, enrolled installed agents, and a confirmed approved
model endpoint/model. Provider qualification, controlled benchmarks and operator
studies remain separate milestones. Do not infer exactly-once external execution,
universal rollback, qualified live integration or production readiness from
passing local tests. See [LIVE_INTEGRATION_HANDOFF.md](LIVE_INTEGRATION_HANDOFF.md).

Integration effort: two reviewed domain modules, a shared gateway, two bounded
PDDL declarations for issue triage, a generic broker/client wrapper, and one
additive routing migration. The approved implementation catalog is the only
registration change. Authority, ancestor ledger, native validator, scheduler,
PDDL import/search, invoice accounting and controlled document CAS algorithms
were not replaced.
