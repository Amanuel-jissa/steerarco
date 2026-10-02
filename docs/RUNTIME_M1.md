# M1 API and execution worker

This is a **local synthetic fixture implementation**. All server entrypoints refuse startup unless `STEERARCO_MODE=local-fixture`. No live email provider, OIDC identity verification or live connector qualification is implemented. The fake provider's persistent same-key equality applies only to the local SQLite test service.

## Boundaries

- `api.py`: strict endpoint-specific OpenAPI commands; authenticated projections; confirmed task and exact human review; PostgreSQL commands. It receives neither provider network access nor a broker credential.
- `fixtures.py`: curated two-tenant invoice/contact identities and deterministic PDF bytes. The isolated renderer produces fixture files; the API verifies those exact bytes. Runtime provenance receipts bind the invoice, renderer code and actual output bytes.
- `execution_validation.py`: independent concrete validation at both API start and broker attempt boundaries. It verifies immutable operation columns, action registry, exact message/request/attachment bytes, trusted rendering evidence, scope and durable approval. The persisted IR displayed to the UI is the IR being validated for execution.
- `worker.py`: reads durable events from the PostgreSQL outbox, publishes sanitized event references to process logs, and acknowledges publication. Duplicate event delivery is harmless. Separately, it polls authoritative operations for committed dispatch or explicitly requested qualified replay. Outbox events themselves never cause an external effect.
- `broker.py`: restricted broker SQL identity; controlled-store reads; one provider HTTP call after the attempt and charges commit. It never opens an SQL transaction across the provider request. Redirects and transport retries are absent. Unknown responses preserve logical holds.
- The fake provider is a separate process with a SQLite WAL/FULL ledger. It records exact received request bytes and commits acceptance before an optional deterministic dropped/delayed response. Its qualified replay returns the original effect identity; a different payload under the same key is rejected.

## Local human authentication

The controller generates `.runtime/operator-bootstrap` with mode `0600`. An operator explicitly enters that key in the browser. `POST /v1/local/login` accepts only `{operator_key, tenant}` for tenant `a` or `b`; successful login sets an HttpOnly/SameSite session and returns a CSRF token. Every human mutation requires `X-CSRF-Token`. The key is absent from worker/agent process credentials. Public fixture identity discovery exposes only AGENT identities, whose bearer tokens cannot confirm a task or approve content. Authentication caches identity only; SQL reads and commands recheck current membership and entitlement. Production authentication is a later-phase prerequisite.

## Routes

Canonical `/v1` draft, confirm, plan, review, start, pause/resume, cancellation, task/IR/event and restore routes use the supplied endpoint command envelopes. Every mutation requires a bounded `Idempotency-Key`. Numbers are decimal strings; duplicate fields, unknown fields and unsupported commands are rejected.

The explicitly fixture-only `/v1/local` routes provide login/session, curated catalog, complete task projections, verified exact-review content, snapshot preparation, exact controlled overwrite, a newer human edit and qualified fake replay. Exact review includes every sender/destination, subject/body, PDF bytes/filename/hash/version/length and serialized provider body. Projection and byte disclosure consume the persistent read budget. Replay queues work durably for the worker; the API cannot call the provider.

Only the fixed invoice template is enabled. Bounded search, arbitrary adapters, broader mail formats and live connector changes are unsupported. A paused run can resume its existing immutable plan; this does not manufacture a new effect slot or approval. An unresolved effect is never replaced with another operation.

## Acceptance execution

Run with the pinned Python environment and an explicitly configured controller-only PostgreSQL 18 DSN:

```sh
STEERARCO_TEST_ADMIN_DSN='<controller DSN>' \
TRACE_DIR=docs/evidence/runtime-workflow \
PYTHONPATH=backend python -m unittest tests.integration.test_workflow -v
```

The suite creates a distinct database and random restricted login roles. It launches real store/provider/broker subprocesses and uses independent PostgreSQL connections. Missing infrastructure raises `NOT_RUN` instead of skipping. The process-kill test uses `SIGKILL` after fake-provider acceptance but before receipt settlement, waits for actual lease expiry, verifies UNKNOWN send/restore holds and pins, restarts the broker and explicitly replays the same qualified operation. Controller inspection reads the provider SQLite bytes independently of application projections.

Raw evidence is under `docs/evidence/runtime-*`. Earlier failed runs remain evidence of discovered integration defects; only the latest successful full run can establish the runtime acceptance result. PostgreSQL and process isolation, browser acceptance and the complete requirement/gate decision also require their respective reports.

## Observed runtime result

The final isolated PostgreSQL 18 runtime run passed **17 of 17 tests** in **360.324 seconds**, against migrations 001–012. Source checkpoint: `19d36faed121989031f0c8877566c097bfe6924c` with the exact tested source-file SHA-256 map retained in [the machine-readable evidence](evidence/runtime-acceptance-final/runtime-workflow.json). The tested working tree contained the subsequent runtime and SQL fixes; this checkpoint identifier alone is not a claim that its committed tree includes those fixes.

The run proved exact reviewed/provider SQLite bytes for both tenants, current policy boundary behavior, full request-envelope idempotency, actual SIGKILL/restart with held send and restore capacity, one qualified replay effect with two charged attempts, conservative/expired replay denial, unavailable database and measured host-clock fault rejection, explicit cancellation of restore authority without deleting holds or pins, outbox re-publication without provider replay, and both real PostgreSQL send-pin/cleanup lock orders. It also validated canonical run/node/event response shapes and persisted concrete validation reports.

The per-test result list, source hashes, process logs and snapshots are evidence for this runtime slice. Full Phase 1 acceptance still depends on the repository-wide browser, startup/isolation, ledger and recovery reports and the final source commit recorded by the root handoff.

Final accepted source `86f4508` retains the 17 passing aggregate runtime cases and
adds one real broker boundary case with six malformed projections, all rejected
with zero durable attempts/provider calls/effects. Supplemental unit tests cover
approval bounds/deadlines and material binding changes. Durable root incidents,
retained obligations and explicit abandonment remain visible in RunState. Final
source equivalence, browser and fresh-checkout evidence is in the gate report;
the earlier intermediate statuses above remain historical.
