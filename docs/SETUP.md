# Local setup and agent extension

This is an isolated synthetic M1 fixture environment. It does not enable live email,
production identities, or qualify a live connector. The fixture launcher uses
`STEERARCO_MODE=local-fixture`. The API and connected-service broker additionally
support explicit authenticated `live-tenant` mode described in
[LIVE_SETUP.md](LIVE_SETUP.md); fixture identities cannot authorize live operations.
Fixture agents have no human approval key.

Prerequisites for running the app: Git, Docker Engine with Compose v2 and BuildKit,
and access to the pinned image/package registries. On an Apple Silicon Mac, use
Docker Desktop for Apple silicon and follow [the Mac guide](MAC_SETUP.md).
No host Python, Node, PostgreSQL, Homebrew or Ubuntu installation is needed to run
the app: the startup script generates local credentials with the pinned Python
container, without network access. Development/acceptance tools need the host
dependencies described below.

The launcher selects native Linux amd64 or arm64 from the Docker server. ARM
containers run inside Docker Desktop's Linux VM on Apple Silicon; Rosetta/Intel
emulation is unnecessary and unsupported. Both ABIs use the same pinned package
versions, contracts, migrations, workflows and security boundaries. The janitor
selects the corresponding Linux syscall table and refuses unsupported ABIs.
See [compatibility evidence and remaining qualification](APPLE_SILICON_HANDOFF.md)
before interpreting implementation support as a completed Mac hardware test.
PostgreSQL 18.0, Python 3.12.12, and Node 24.11.1 base images are digest-pinned.

From a fresh checkout:

```bash
scripts/dev-up.sh
```

Open [the local interface](http://127.0.0.1:8000). The setup creates
`.runtime/operator-bootstrap` with mode 0600; the human operator reads its value and
enters it into the local operator login. Never give this value to an agent or copy
it into source, screenshots, URLs, or logs. Two distinct fixture tenants each have
one curated client/contact/invoice. Select a tenant, confirm the task, inspect the
immutable route, review the exact message/attachment, approve, and dispatch. The
history and budget panels report durable database state. Recovery supports a
snapshot, controlled overwrite, restoration, and a newer-human-edit conflict.

`STEERARCO_PORT=18000 scripts/dev-up.sh` selects a different loopback UI port.
`scripts/dev-down.sh` stops the stack while preserving durable volumes.
`scripts/dev-down.sh --volumes` explicitly deletes **all local fixture state**.
Keep `.local/` credentials with retained volumes. Losing/changing those credentials
requires deliberate local recovery; initialization does not erase a database.

The init job applies SQL files in lexical order and records their SHA-256. Re-running
an unchanged migration is safe; changing an applied migration fails closed. A new
behavioral migration must have a new numbered file. Startup seeds two tenants
idempotently and refuses PostgreSQL versions outside major 18.

## Process boundaries

The renderer runs once with no network, credentials, or database; only its output
volume is mounted read-only in the API. API, worker, broker, store writer and janitor
use distinct database logins with restricted role grants. Only API receives the
operator credential; worker and broker share a dispatch token that the API never
receives. The one-shot bootstrap receives only the SQL credentials it installs. Fake-provider
traffic is confined to an internal Docker network shared with the broker. All
application service networks are internal; no live Internet route is configured
for the API, worker, broker, writer, janitor, or provider. A credential-free ingress
gateway publishes the loopback UI port and forwards only to the fixed internal API
address; it receives no database or store credentials.

Only writer and janitor mount the encrypted controlled-store volume. The writer's
seccomp profile denies delete, rename, chmod/chown and truncate operations. The
janitor's profile permits read-only opens and exact deletion while denying
creation, write-open, rename, chmod/chown and directory creation. Both profiles
narrow the vendored Docker default deny-by-default profile. The janitor stacks its
write-open restriction after interpreter startup, because Docker itself must open
a writable initialization FIFO before starting the application; this filter is
irreversible and installed before the janitor imports storage code. The source is
`deploy/seccomp/docker-default.json`, obtained from
[moby/profiles](https://github.com/moby/profiles/blob/main/seccomp/default.json).
Regenerate them with `python3 scripts/build-seccomp.py`. The host/Docker administrator
remains trusted; these controls do not claim protection from that administrator.

The fixture encryption key versions are independently named immutable resources
stored in the protected volume. This exercises dependency pinning; production
KMS/storage selection remains a later explicit operational decision.

## Verification

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock -r requirements-test.lock
npm ci --prefix client
PYTHONPATH=backend .venv/bin/python scripts/acceptance.py --stack
scripts/acceptance-fresh-checkout.sh HEAD
```

Run acceptance with capacity for one active fixture stack. On a small Docker
host, stop other idle task stacks with `scripts/dev-compose.sh stop`
before starting the independent archive. Their containers, credentials and
volumes must remain available for resumption; inspect any in-flight operation
before stopping its services. During this build, three stacks' two-second Python
health probes saturated a two-core host and caused browser timing failures.
The recorded retry preserves the same source, assertions and timeout limits.

Host acceptance checks also need Node 24 and Chromium; set `CHROMIUM_PATH` to its executable when it is not
`/usr/bin/chromium`. The CI workflow installs the browser version paired with the
locked Playwright dependency. `STEERARCO_BROWSER_URL` selects the test UI endpoint.
Database integration tests require `STEERARCO_TEST_ADMIN_DSN` identifying a
separate synthetic PostgreSQL 18 instance; they create their own databases and
restricted login roles. Set that environment variable before the acceptance command.
Do not point fault tests at a production or valuable development database.

The acceptance runner writes raw logs, command arguments, seed 17, source commit,
source/configuration hashes and status into `docs/evidence/phase1-run`. Any missing
required infrastructure or skipped assertion is `NOT_RUN`, never acceptance PASS.
It compares deployed source and built UI bytes with the checkout and rejects stale
containers or mixed application image generations before recording stack evidence.
The fresh-checkout script uses `git archive HEAD`, creates independent credentials
and volumes, boots the entire stack, runs denial probes and browser workflows,
captures logs, and removes only that temporary stack's volumes. Commit the candidate
first: uncommitted working-tree files intentionally do not enter this check.

## Managed cloud runtime

Use the managed local Docker daemon and preserve its registry/proxy configuration.
`scripts/dev-docker.sh` clears unrelated Docker endpoint selectors on Linux and
targets `unix:///var/run/docker.sock`, preserving the original managed setup.
On macOS it respects Docker Desktop's selected context and per-user socket.
Neither path changes global context or registry authentication. All acceptance
Docker inspections use this same wrapper.
Builds mount the combined CA bundle as a BuildKit secret: Linux defaults to
`/etc/ssl/certs/ca-certificates.crt`, macOS to `/etc/ssl/cert.pem`.
Set `STEERARCO_CA_BUNDLE` if the system bundle is elsewhere. TLS verification
stays enabled. Runtime fixture services intentionally receive no external proxy.
The CA bundle and local credentials are never copied into image layers.

The supplied `reference/` tests remain M0 design evidence. Passing them does not
substitute for PostgreSQL concurrency, crash/restart, recovery, process isolation,
fresh-checkout or browser evidence.


## Approved packages and agent clients

The extension is additive to the synthetic stack above. Migration
`014_domain_packages.sql` adds immutable approved package, proposal, root binding,
segment and model-request admission records. Keep existing volumes and `.local/`
credentials and apply new migrations normally; never edit old migration receipts
or rewrite historical approvals to upgrade them.

Deployed package implementations live under `backend/steerarco/domains/`:

| Package | Versioned payload | Supported local work |
| --- | --- | --- |
| `invoice` version `1` | `steerarco.invoice.task/1` | Existing curated invoice render, exact mail review and fake-provider dispatch; conditional controlled draft recovery |
| `internal_report` version `1` | `steerarco.internal_report.task/1` | Prepare report title/content and update a controlled internal document using snapshot, reserved restore capacity and expected-head comparison |
| `issue_triage` version `1` | `steerarco.issue_triage.task/1` | Bounded designated-repository issue actions through the connected broker and exact review |
| `service_workflow` version `1` | `steerarco.service_workflow.task/1` | Bounded Gmail/Calendar actions on one designated connection through the same governed execution path |

The report payload requires `title` and `content`, bounded to 256 and 16,384 UTF-8
bytes respectively. The invoice payload supports only its declared local fixture
profile/fault fields. Payload validators reject unknown fields. Package metadata
pins the deployed implementation, PDDL, action/tool definitions and evidence and
recovery contracts; installing a JSON declaration does not install arbitrary code.

An entitled HUMAN owner/admin installs an exact package version for the tenant.
An agent submits a `steerarco.task_envelope/1` containing `package` (name, version,
digest) and `payload`; authenticated identity supplies the tenant. The human
acceptance route creates a draft contract from the exact envelope digest; the
human inspects and confirms that contract before any forward execution. The
resulting immutable package/payload binding refers to the confirmed root and its
contract digest. Delegated agents use that root's existing scope and budgets.
Human confirmation of the envelope and exact content/action approval remain
separate decisions.

Model use additionally requires an explicit `model_policy` in the accepted envelope
with `endpoint`, `model`, `source_fields` and decimal-string `max_output_bytes`.
The policy binds exact model destination/configuration and disclosure scope; its
absence denies model requests even when the root has spare budget. Inspect this
policy before accepting the envelope. The managed boundary must prevent one
root's observations being sent under another root's policy; see
[AGENT_BOUNDARY.md](AGENT_BOUNDARY.md) for enforced paths and external-client
responsibilities.

The package and human confirmation routes are documented in
[AGENT_API.md](AGENT_API.md): `GET /v1/agent/packages/available` lists deployed
candidates; `POST /v1/agent/packages/install` installs the exact name/version/digest
for the tenant; `POST /v1/agent/proposals/{id}/accept` checks the envelope digest and
creates the draft; `POST /v1/agent/tasks/{root}/confirm` confirms the reviewed root.
These human routes are unavailable to agent credentials.

Use the client commands and complete request shapes in [AGENT_SDK.md](AGENT_SDK.md).
With `STEERARCO_API_URL` and a scoped `STEERARCO_AGENT_TOKEN` already configured,
the Python proposal client is:

```bash
PYTHONPATH=backend .venv/bin/python -m steerarco.agents.run \
  --envelope /absolute/path/to/task-envelope.json --key stable-proposal-key
```

The independently implemented JavaScript client is
`sdk/javascript/client.mjs`; `examples/agents/run.mjs` uses it. Preserve command
keys across retries and retain returned proposal/root/operation references.
Do not convert an UNKNOWN response into a new proposal or replacement effect.

## Real LLM execution and qualification

The real tool-use loop is implemented in `steerarco.agents.llm`. It consumes the
same governed API as other agents and submits model-selected tool calls as
untrusted proposals. The model bridge, `steerarco.agents.model_bridge`, holds the
OpenAI-compatible endpoint/model credentials. Those credentials belong only in
that isolated process; the agent receives only its own scoped interface token.

After package installation, human root confirmation and agent delegation, a
configured client can run against an existing root:

```bash
PYTHONPATH=backend .venv/bin/python -m steerarco.agents.run \
  --root CONFIRMED_ROOT_UUID --objective 'Complete the approved task.'
```

Set `STEERARCO_MODEL_BRIDGE_URL` for the agent. Configure the bridge endpoint,
model, request/output ceilings and credential as described in AGENT_SDK.md.
`STEERARCO_INTERNAL_HTTP=1` is limited to an isolated internal network; external
connections require the documented transport boundary. The client pauses for
human review and reports blocked/uncertain outcomes instead of self-approving.

Model admission charges the original root/ancestor scope before network dispatch,
with durable duplicate identity and a conservative bounded output-byte allowance.
Every tool action still needs its own exact execution authorization. Review
[the extension handoff](AGENT_EXTENSIBILITY_HANDOFF.md) for actual tested/qualified
limits, including process, filesystem, network and output mediation. Running a
client on an ordinary host with unrelated credentials does not make those paths
governed. External-agent deployments must restrict them independently.

Live invoice/report LLM demonstration requires an authorized OpenAI-compatible
model endpoint, its working credential/model identifier, permitted model egress,
and the human-confirmed package/root plus exact operation decisions. When these
are unavailable, record **NOT_RUN** and the precise missing input. Scripted model
responses, fake-provider effects and SDK unit tests remain local protocol evidence.
The invoice fixture never sends to a live recipient; live connector qualification
has its own authorized account/recipient and release-gate requirements.

PDDL syntax, lowerable parser/grounding/search limits, compiled-IR interface and
rejection examples are in [PDDL.md](PDDL.md). Imported initial-state facts cannot
satisfy authority or replace trusted observations. Current extension test commands
and evidence are in the handoff; run the original regression checks above as well
when application, SQL, contracts or process configuration changes.
