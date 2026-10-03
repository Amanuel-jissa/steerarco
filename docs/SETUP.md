# Phase 1 local setup

This is an isolated synthetic M1 fixture environment. It does not enable live email,
production identities, or qualify a live connector. Python services refuse startup
unless `STEERARCO_MODE=local-fixture`. Fixture agents have no human approval key.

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
