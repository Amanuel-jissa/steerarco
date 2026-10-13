# Self-hosted test runtime

`compose.live.yaml` starts an independent PostgreSQL 18 test server, compatible migrations and explicit non-fixture operator/SERVICE provisioning, OIDC API, connected broker, controlled writer, sandboxed janitor and loopback ingress. It uses the existing pinned Dockerfile and provider/kernel implementations. It has separate networks and volumes from `compose.yaml`; do not combine these files. No renderer, fixture seed, fake provider, fixture worker or agent process is included.

The generated configuration intentionally disables provider connectors. The placeholder issuer cannot authenticate anyone. Startup and health checks establish process readiness only; they do not establish OIDC authentication, agent isolation, provider execution or live qualification. See [LIVE_SETUP.md](LIVE_SETUP.md) and [LIVE_INTEGRATION_HANDOFF.md](LIVE_INTEGRATION_HANDOFF.md) for those separate checks.

## Prepare and start

**Google sign-in, first run:** `scripts/live-compose.sh setup` checks Docker and
ports, creates `.venv` (Python 3.12+), runs `init-config`, the Google setup
wizard, `build api` and `up --wait`, and skips steps already done. See
[FRESH_START.md](FRESH_START.md). `scripts/live-compose.sh reset` deletes this
installation's containers, data volumes, settings folder and remembered
settings after you type its project name; `scripts/live-compose.sh wipe-all`
deletes every SteerArco Docker project, data volume and image plus local agent
pairing files after you type `DELETE ALL STEERARCO DATA`. Both are permanent
and meant for test installations. The sections below describe the individual
steps and other identity providers.

The recorded startup-only validation instance contains a synthetic operator and
an unusable placeholder issuer. Preserve its evidence and volumes. For a real
first run in this shared workspace, choose a separate `STEERARCO_LIVE_PROJECT`
and protected `STEERARCO_LIVE_CONFIG_DIR` before `init-config`, then fill the
verified issuer/subject, synchronized env configuration and designated authority
before the first `up`. An immutable existing issuer/subject binding cannot be
replaced by editing a file or restarting. The helper never resets that history.

Docker Compose v2 and native Linux amd64/arm64 containers are required; Docker Desktop provides these on macOS. The helper uses the pinned Python base image without requiring host Python. It preserves existing configuration when repeated.

```sh
scripts/live-compose.sh init-config
```

This writes random database passwords, a shared store token, broker token, challenge secret and 32-byte connection encryption key inside ignored `.local/live/`. Secrets and env files use mode 0600 and the containing directory uses 0700. The mounted `operator-config.json` contains only explicit identity/ceiling configuration and is readable by the nonroot initializer. The initializer does not authorize packages, tasks or provider destinations.

Before authenticating, edit `.local/live/operator-config.json`: configure the exact verified OIDC issuer and subject, designated internal client identity, SERVICE principal and decimal tenant quota ceilings. The generated UUIDs are new internal identities, never fixture identities. Edit `.local/live/api.env` to use that same issuer, the actual audience and the provider's documented HTTPS JWKS endpoint. The generated `/.well-known/jwks.json` path is a placeholder; OIDC providers may use another endpoint. Keep the tenant/SERVICE mapping in `broker.env` synchronized with the operator configuration. Initial provisioning is explicit; repetition cannot broaden existing tenant roles or reset budgets.

Enable `live_connectors` only for explicitly designated test accounts/resources when you are ready to qualify them. Connecting accounts still grants no task approval. Existing tenants require explicit administration to change authority; editing the bootstrap JSON and restarting does not expand them.

```sh
scripts/live-compose.sh config --quiet
scripts/live-compose.sh build api
scripts/live-compose.sh up -d --wait --wait-timeout 120
scripts/live-compose.sh ps
```

The UI and `/health` are at `http://127.0.0.1:18020`. The project defaults to `steerarco-live-test` and must begin with `steerarco-live`; the settings folder defaults to `.local/live`. Choose others once with `init-config --project NAME --config-dir DIR [--port PORT]`. The choice is remembered in `.local/live-install.env` (no secrets, parsed as data), so later commands in any terminal need no `STEERARCO_LIVE_*` exports. For an installation created before this file existed, run `scripts/live-compose.sh remember --project NAME --config-dir DIR` once. An explicit `STEERARCO_LIVE_*` value that disagrees with the remembered installation is refused; open a new terminal or `unset` it. `scripts/live-compose.sh settings` shows the selection and `scripts/live-compose.sh doctor` checks Docker, ports, network address space and leftover projects. The wrapper selects only this composition and retains the selected Docker runtime behavior from the existing helpers.

Use `config --quiet`; resolved `docker compose config` output can include env-file secrets. Do not paste that output, protected env files or Docker container environment inspection into evidence. `examples/live/*.env.example` document exact variable names with placeholders, not usable credentials.

## Boundaries and network configuration

All runtime processes are nonroot, read-only and drop all capabilities. PostgreSQL writes only its independent data volume and socket tmpfs. Writer and janitor retain the original seccomp profiles; the janitor also installs its original write-open restriction. Gateway has no database/provider/store credentials. The API uses `live_api`; only the connected broker uses `live_broker`. Neither role is a database superuser or RLS bypass role. Provider credentials are stored as authenticated server-side ciphertext and never mounted into an agent environment.

Only the gateway publishes a host port, bound to loopback. Database, writer and broker networks are internal. The API has a separate network for the configured HTTPS OIDC JWKS origin; the connected broker has a separate provider egress network. Provider adapters still constrain official hosts, typed actions and designated resources; configure a deployment firewall/proxy if network-level destination enforcement is required. This composition does not claim a provider-host firewall or production perimeter qualification.

API and broker env files allow operator-owned `HTTP_PROXY`/`HTTPS_PROXY` configuration. Preserve applicable inherited network policy and credentials when configuring a managed environment; do not bypass its proxy. `STEERARCO_CA_BUNDLE` supplies a readable combined PEM trust bundle for both build and runtime. API/broker mount it read-only and set `SSL_CERT_FILE`; TLS verification remains enabled. An enterprise proxy CA must be combined with the normal roots when needed. Internal services do not inherit outbound proxy credentials.

Codex CLI, Claude Code and provider-neutral enrollment connect to this loopback or a separately protected server address. Installing a skill/MCP configuration does not establish hosted process/filesystem/network/model/output isolation. The existing `compose.agent.yaml` remains a separate fixed-root hosted profile; this test server composition adds no claims about live hosted-agent qualification.

## Persistence and shutdown

```sh
scripts/live-compose.sh down
```

This stops only the separate live-test project and preserves its named data/store volumes. Preserve `.local/live/credentials.json` and the protected env files with database/store backups: losing the connection encryption key makes historical provider credentials unavailable for reconciliation. Do not rotate credentials by recreating bootstrap configuration. Compatible migrations run through `scripts/live-init.py`/the existing migration runner before process startup; failed or conflicting migrations block dependent services.

Do not use `down --volumes` while retaining operation history, uncertain-outcome holds, stored artifacts or reconciliation requirements. Production rollout, public ingress/TLS termination, real OIDC qualification, resource/account designation, provider qualification, backup/restore and operational monitoring remain separate requirements.

## Recorded verification

The checked-in placeholders are configuration examples. Compose validation and a startup-only run with synthetic non-fixture identities can be recorded separately from authenticated/live tests. Record source commit and image ID, Docker/Compose platform versions, installed migrations, runtime health and isolated volume names without secret values. No production account or destination is needed for these checks.

On 2026-10-04, the independent `steerarco-live-test` project was built and started
on Linux amd64 with Docker Engine 28.4.0 and Compose 2.40.3. The immutable local
image ID was `sha256:4c111606e60f60cfe6b915a23c9a87b34ddfe1436f2d83b0b153702f48e836d4`.
Its source label was base commit `da3888601db4e1a9aa590e3fb25ce5ceb4c7f9ab`; the
image included this task's uncommitted working-tree changes. This is startup
evidence for that image, not a claim about a later branch HEAD.

`bash -n`, `config --quiet`, the frontend/container build, `up --wait` and repeated
`init-config` passed. Repeated configuration generation preserved all eight
existing configuration files and their protected modes. The initializer exited
successfully; the six persistent services ran, and every configured health check
passed. Loopback `/health` returned HTTP 200; unauthenticated `/v1/connections`
returned HTTP 401. PostgreSQL reported version 18.0 and all 19 migrations, one
synthetic tenant, HUMAN and SERVICE memberships, zero roots, zero operations and
zero service connections. The synthetic tenant had `live_connectors=false`.

The isolated volumes were `steerarco-live-test_live-postgres-data` and
`steerarco-live-test_live-controlled-store`. The project was stopped with `down`
after validation, preserving both volumes and protected configuration. Fixture
volumes were not used. OIDC-authenticated requests, real provider execution,
Codex/Claude sessions, live LLM execution and production qualification were
`NOT_RUN` in this startup check; they require the designated identities,
credentials, resources and installed agents described in the handoff.

A second isolated startup verified the committed candidate
`28361ff91aa421ebddab48582d4d0e9c891ef082` in project
`steerarco-live-final-28361ff`, loopback port18021. Image
`sha256:0211e7e0098df79ecaec1de5ffa432af5a8ba478887303730b362f63beebecf7`
has that exact source label and Linux amd64 platform. All six persistent services
were ready and the initializer exited successfully. PostgreSQL18.0 reported
20 receipts002–021 plus the applied structural001, one synthetic non-fixture
tenant with HUMAN/SERVICE identities and `live_connectors=false`, and zero roots,
operations or connections. Repeated initialization preserved all eight protected
configuration files and their modes. HTTP readiness/authentication rejection and
runtime-role checks passed. Only this new project was stopped; its two independent
data volumes and ignored `.local/live-runtime-final-28361ff` configuration remain
preserved. [Final runtime evidence](evidence/live-integration/live-runtime-final/)
records the exact image, configuration boundaries and results. This is process
startup qualification with placeholder identities; external OIDC/provider/model
and native-agent qualification remain NOT_RUN.
