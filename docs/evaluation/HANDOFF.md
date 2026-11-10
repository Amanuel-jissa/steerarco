# Customer-evaluation handoff

This branch provides the local PostgreSQL/simulator application, both refund
workflows, guided workflow authoring, exact human review, agent access and
operator recovery. Qualification results and profile exclusions are recorded in
`final-results.json` and `capabilities.json`. Local commits have not been pushed,
merged or deployed. External test candidates have offline protocol tests only;
their product activation remains disabled pending authorized API/account review.

## Fresh checkout and start

Tested baseline: Linux x86-64, CPython 3.12.14, Node 24.19.0, npm 11.9.0,
PostgreSQL 18.6. Python runtime/test dependencies are hash-pinned in the two
requirements lock files; npm dependencies use `client/package-lock.json`.
Docker is required for the documented disposable PG setup and C8 rehearsal.
Dependency installation contacts package registries, not payment/email providers.

Obtain this local branch/checkpoint from its owner; it has not been pushed to
GitHub. From a fresh checkout, start a new disposable PG container (the name and
port must be unused). Its synthetic password is for this local fixture only:

```sh
docker run -d --name steerarco-evaluation-pg \
  -e POSTGRES_PASSWORD=synthetic-evaluation-only \
  -p 127.0.0.1:55432:5432 \
  postgres@sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42
docker exec steerarco-evaluation-pg pg_isready -U postgres
export STEERARCO_TEST_ADMIN_DSN='postgresql://postgres:synthetic-evaluation-only@127.0.0.1:55432/postgres'
scripts/evaluation-setup.sh "$PWD/.evaluation/session-01"
scripts/evaluation-run.sh "$PWD/.evaluation/session-01"
```

Run setup after `pg_isready` succeeds. An existing container may be reused only
if it is your disposable PG18 instance; no reset/drop is performed by setup.
Setup creates a **new database**, applies all migrations in order, builds the
client and writes private, complete configurations. The admin DSN is absent from
runtime configs. The example environment is `fixtures/evaluation/setup.env.example`.
Optional bootstrap flags select unused ports, fixture count (2..100) and payment
evidence age (default 30 seconds, capped at 120). Do not disable fsync or
synchronous_commit. Ctrl-C to the supervisor terminates all three children.

Open **http://localhost:8901/**. Credentials for the synthetic `owner` and
`author` are in the generated `synthetic-logins.json`; keep it private. The owner
publishes and approves jobs; the author drafts workflows. The same author cannot
publish their own version. The agent API is **http://127.0.0.1:8900/**; the
broker's private loopback RPC is port 8902. Use the authority hostname exactly:
origins and CSRF are checked. Never send authority cookies/passwords to agents.

## First session

1. Sign in as owner, open **Setup & connections**, inspect the explicit SIMULATOR
   labels and refresh synthetic trusted case fixtures. There are 24 cases,
   alternating refund-only/refund-and-notify, in USD, JPY and KWD.
2. In **Job front panel**, choose a case and matching published workflow. Review
   the trusted account, canonical charge, contact, policy slot, amount, currency,
   obligations and limits; confirm the job. No candidate-supplied identity
   replaces the trusted case. Prepare the exact bundle and continue to approval.
3. In **Exact review**, read the full method, destination, headers, payload and
   digests for every effect. Approve the bundle, reserve the branch and continue.
   If the trusted payment read expires, explicitly refresh it and review current
   status. Refresh never changes approved bytes to fit new facts.
4. The simulator initially reports a pending refund. In **Run & diagram**, set
   its synthetic processing state to ISSUED and resume the original observation.
   The already-approved notice sends only for the notification composition.
   Bank posting and email delivery remain separate, unobserved facts.
5. Use **History & evidence** for the trace/export and **Recovery & incidents**
   for bounded reconciliation, Stop, quarantine and owner closure. A late FAILED
   observation after an issued refund/notice creates an incident with no resend.
   Lost or unavailable evidence stays Unknown; closure retains possible liability.
6. In **Workflow library**, sign in as author, open a template, add an amount
   guard, edit typed links, save, validate, simulate and examine the authority
   diff. Sign in as owner to validate and publish that draft. Start a fresh case
   with the new version. Layout edits do not change executable meaning.

Normal recovery is in the UI. Disaster rollback uses the separate offline
[C8 runbook](C8.md); a restored affected tenant stays fenced. Every case has a
stable entitlement: use a fresh synthetic case/session for a new demonstration,
not a replacement root intended to repeat an old refund.

## API, SDK and roles

`contracts/evaluation-openapi.json` describes every evaluation endpoint and
`contracts/evaluation-api.schema.json`, `evaluation.schema.json` and
`workflow.schema.json` close the payloads. Runtime output is the server-built
JobView; clients do not infer permission from status. Mutations carry an
`Idempotency-Key`, required expected revisions and a status-only command receipt.
Reuse the original key and exact payload after a lost reply. A receipt is never
a dispatch permit. Conflicting payloads under the same key are refused.

Pair an agent from **Administration** with the documented device flow. Pairing
alone grants neither case access nor spending authority. The owner grants scoped
membership and confirms a job for that agent. `EvaluationClient` in
`backend/steerarco/agents/client.py` supports context, proposals, bounded actions
and shared status. The MCP bridge is:

```sh
PYTHONPATH=backend .venv-evaluation/bin/python -m steerarco.agents.mcp \
  --evaluation --credential-file /absolute/private/agent.json
```

Agent credentials contain the local API URL, agent bearer and identity metadata.
The pairing response also identifies the evaluation API profile; the standard
installed zipapp selects its evaluation tools automatically. This profile is
routing metadata and confers no permission. The authority service uses its own
SQL login for confirmation, publication, approval, grants,
limit increases and Stop/quarantine release. API and broker SQL roles cannot
impersonate that authority. Publication grants no job spending rights. P/G modes,
qualified mutation replay, generated blocks and LLM authoring are disabled.

## Verification and evidence

Run with the same disposable PG environment:

```sh
PYTHONPATH=backend .venv-evaluation/bin/python -m pytest tests/unit -q
PYTHONPATH=backend .venv-evaluation/bin/python -m pytest tests/integration -q
npm run build --prefix client
node scripts/check_evaluation_contracts.mjs
```

Integration tests retain their own databases for evidence. C8 also requires the
owned `steerarco-evaluation-pg` Docker container, or
`STEERARCO_TEST_PG_CONTAINER` identifying that same local server. For browser
acceptance, bootstrap an unused 24-case session on ports 8920/8921/8922, start it,
install Chromium at `/usr/bin/chromium`, and run:

```sh
export STEERARCO_EVALUATION_FIXTURE=/absolute/private/browser-session
export STEERARCO_BROWSER_EVIDENCE=/absolute/private/browser-evidence
client/node_modules/.bin/playwright test --config tests/browser/evaluation.config.ts
```

The fixture is consumed by the journeys; use a new session for a full rerun.
Reports include original HEAD, exact commands, changed-file hashes, outcomes and
unrun cases. `requirements.json` maps REQ-01–32 and the checkpoint register links
C1–C8. `CUSTOMER_SESSION.md` supplies unmeasured customer tasks and a score sheet.

## Known limits and remaining gate

The evaluator controls the host and DB. Local processes and private files supply
the supervised boundary; this release has no independent host/OS isolation for
an arbitrary external agent, durable distributed human sessions, production KMS,
independent effect journal or external incarnation fence. Restart preserves SQL,
encrypted object and simulator state, while human login sessions expire.

Stripe/Gmail candidate code and signed event ingress have offline tests, with
no provider calls made. Current official API behavior, designated test accounts,
real credential renewal/events and reviewed external profiles on the product
admission path remain **NOT_RUN/disabled** until the owner authorizes provider
contact and supplies private test configuration. See `external-test.md` for the
concrete qualification work. Simulator acceptance cannot qualify external test,
supervised live or production use. No real money or model benefit is claimed.
