# Phase 1 local setup

This is an isolated synthetic M1 fixture environment. It does not enable live email,
production identities, or qualify a live connector. Python services refuse startup
unless `STEERARCO_MODE=local-fixture`. Fixture agents have no human approval key.

Prerequisites: Docker Engine with Compose v2 and BuildKit, Python 3.12, and access to
the pinned image/package registries. The locked application images and Python wheels
target Linux amd64; Docker can emulate that architecture on an ARM development host.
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
operator credential; only worker receives the broker dispatch token. Fake-provider
traffic is confined to an internal Docker network shared with the broker. All
application networks are internal; no live Internet route is configured.

Only writer and janitor mount the encrypted controlled-store volume. The writer's
seccomp profile denies delete, rename, chmod/chown and truncate operations. The
janitor's profile permits read-only opens and exact deletion while denying
creation, write-open, rename, chmod/chown and directory creation. Both profiles
narrow the vendored Docker default deny-by-default profile in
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

Browser tests need Chromium; set `CHROMIUM_PATH` to its executable when it is not
`/usr/bin/chromium`. The CI workflow installs the browser version paired with the
locked Playwright dependency. `STEERARCO_BROWSER_URL` selects the test UI endpoint.
Database integration tests use the explicitly supplied test administrator DSN
documented alongside their test files; use a separate synthetic test database.
Do not point fault tests at a production or valuable development database.

The acceptance runner writes raw logs, command arguments, seed 17, source commit,
source/configuration hashes and status into `docs/evidence/phase1-run`. Any missing
required infrastructure or skipped assertion is `NOT_RUN`, never acceptance PASS.
The fresh-checkout script uses `git archive HEAD`, creates independent credentials
and volumes, boots the entire stack, runs denial probes and browser workflows,
captures logs, and removes only that temporary stack's volumes. Commit the candidate
first: uncommitted working-tree files intentionally do not enter this check.

## Managed cloud runtime

Use the managed local Docker daemon and preserve its registry/proxy configuration.
`scripts/dev-compose.sh` clears unrelated Docker endpoint selectors and targets
`unix:///var/run/docker.sock`. Builds mount the combined CA bundle as a BuildKit
secret; set `STEERARCO_CA_BUNDLE` if the system bundle is elsewhere. TLS verification
stays enabled. Runtime fixture services intentionally receive no external proxy.
The CA bundle and local credentials are never copied into image layers.

The supplied `reference/` tests remain M0 design evidence. Passing them does not
substitute for PostgreSQL concurrency, crash/restart, recovery, process isolation,
fresh-checkout or browser evidence.
