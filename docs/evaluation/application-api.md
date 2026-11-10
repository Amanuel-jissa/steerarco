# Customer API, paired agents and isolated services

Requirements: REQ-04–REQ-07, REQ-12, REQ-18, REQ-23, REQ-27–REQ-30,
C2, C3 and C4. Profile: **SIMULATOR**. External test providers and production
are not qualified by these tests.

Migration 035 adds nominated proposals, a separately maintained case-to-client
access mapping, human-confirmed application jobs and one-use broker requests.
An agent nominates a case ID, immutable workflow digest and visibly untrusted
note. It cannot supply an amount, contact, account, owner or executable program.
The independent human service confirms current trusted case/template digests,
finite logical and money limits, deadline and optional explicit delegation in one
PostgreSQL transaction. Exact preparation and exact approval remain separate.

Pairing starts without case access or an evaluation entitlement. An owner must
grant those separately, then explicitly delegate a job. Delegation preserves the
explicit evaluation grant while maintaining the existing client, mail and document
entitlements. The agent can nominate, inspect shared status/evidence, and request
bounded actions. It cannot publish, approve, widen quotas or change its program.

The API, independent human authority, and private loopback broker use separate
restricted database logins. Runtime startup rejects administrative, BYPASSRLS or
combined authority/broker logins. Only the broker configuration contains the
provider simulator and controlled writer/store configuration. Human passwords and
sessions are absent from API/broker configuration. The authority origin uses a
different hostname, exact Host/Origin checks, HttpOnly SameSite cookies and CSRF.
Authenticated human viewers may inspect explicitly readable jobs; this session
does not bypass any SQL widening guard.

A committed gateway request is claimed once by the broker, which rechecks current
caller membership and scope. Replayed gateway requests return current status;
lost request/claim COMMIT replies do not call the provider. These records are not
dispatch permits: actual provider calls still require C3's fresh, acknowledged
final admission in that live broker invocation. No transaction spans the RPC or
provider access. Expired attempt leases become unknown, never a resend. Stop
continues to allow authenticated historical status and bounded reconciliation.

`contracts/evaluation-openapi.json` describes v2 operator and agent endpoints,
errors, expected revisions, idempotency, pairing and independent authentication.
The generated JSON Schema, Python server, stdlib SDK validator, TypeScript types
and browser validator share the same wire definitions. Core records are closed;
append-only evidence and independent validator reports retain their own versioned
record contents as decimal-string JSON data. HTTP 409 includes the current JobView
when the caller may still read it. No client turns a response into authority.

The stdlib SDK exposes `EvaluationClient(origin, token)`: `context`, `propose`,
`proposals`, `jobs`, `status`, `evidence` and `request_action`. A reserve request
must preserve `expected_view_revision` with its idempotency key on retry. The
packaged MCP bridge uses `--evaluation` with the same private credential file.
The deterministic pairing artifact includes only client/validation code, with a
pinned SHA-256, a size limit, and a separate human device-fingerprint approval.

## Local setup

Use the pinned Python requirements and PostgreSQL 18 with fsync and synchronous
commit enabled. The setup command requires a disposable loopback admin DSN and
creates a **new** database; it refuses an existing output directory:

```sh
PYTHONPATH=backend python -m steerarco.evaluation.bootstrap --output /tmp/steerarco-evaluation --cases 24
```

Set `STEERARCO_TEST_ADMIN_DSN` in the environment. Setup creates private mode-600
`authority.json`, `api.json`, `broker.json` and `synthetic-logins.json`; runtime
files contain no administrative DSN. The owner publishes and approves jobs; a
different author owns the supplied template drafts. Both published compositions,
24 synthetic cases, three currencies and finite UTC windows are seeded. No job
is automatically approved. The manifest identifies the disposable database and
service origins. Each service starts separately:

```sh
PYTHONPATH=backend python -m steerarco.evaluation.server --config /tmp/steerarco-evaluation/broker.json
PYTHONPATH=backend python -m steerarco.evaluation.server --config /tmp/steerarco-evaluation/api.json
PYTHONPATH=backend python -m steerarco.evaluation.server --config /tmp/steerarco-evaluation/authority.json
```

At this checkpoint, the operator application is the next implementation step.
Trusted case observations expire after ten minutes and payment eligibility after
two minutes; expiry is a refusal, not implicit freshness. Fresh synthetic setup
was executed successfully. These fixture identities, limits and credentials grant
no authority for real customers or external providers.

## Evidence

`application-api-results.json` records exact commands, source/evidence hashes,
108 passing combined integration cases, 37 unit cases and the final focused HTTP
regression, including an actual stdio MCP subprocess. Tests cover both complete
compositions, pairing with no spending rights, explicit grants/delegation,
immutable request review, replayed current status, lost COMMIT replies,
revocation before claim, cross-tenant reads, concurrent actions, SQL ACLs, Host,
Origin, CSRF, bearer impersonation and process-role startup refusals. Browser
journeys, external qualification and C8 restore rehearsal remain later checkpoints.
