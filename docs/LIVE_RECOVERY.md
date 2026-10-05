# Recover an existing local installation

Use this guide when `live-init` fails after a configuration directory was lost or
recreated and its tenant/operator UUIDs no longer match the retained database.
This restores the existing installation; it does not create a replacement tenant.
Run from a trusted operator OS account with Docker/database administrator access.
Agents must use separate accounts/hosts and cannot receive this configuration or
administrator access. The recovery CLI is never exposed through HTTP/MCP/SDK.

The helper reconstructs bootstrap metadata from existing memberships, internal
client/contact scope anchors, policy and approved quota ceilings. Database spent
and held balances, root budgets, exact approvals, histories, revocations,
uncertainty holds, operation identities and controlled-store volumes remain in
place. Quota values in the reconstructed JSON are descriptive bootstrap values;
repeated initialization never resets the database balances or permissions.

## One recovery procedure

These commands target the user's retained `steerarco-live-google-ready` project.
For another installation, select its actual project and protected configuration;
never point at a fixture/production project or invent an original tenant UUID.
Use a Git checkout with Python 3.12 and the existing runtime dependencies.

```sh
cd /Users/perfectoid/Downloads/steerarco-live-checkout
git pull --ff-only origin codex/steerarco-agent-extensibility
export STEERARCO_LIVE_CONFIG_DIR="$PWD/.local/live-google-ready"
export STEERARCO_LIVE_PROJECT=steerarco-live-google-ready
export STEERARCO_LIVE_PORT=18020
scripts/live-compose.sh stop gateway api connected-broker writer janitor live-init
scripts/live-compose.sh up -d --no-deps --wait --wait-timeout 60 postgres
export SSL_CERT_FILE=/etc/ssl/cert.pem
.venv/bin/python scripts/live-recover.py --recover
```

The helper inserts the checkout's backend into its source path itself, avoiding
the installed-wheel `contracts/kernel.schema.json` lookup problem. No host
`PYTHONPATH` or password arguments are needed. The completed first-run Google
application configuration is retained; do not rerun first-run setup against this
existing database.

Review the displayed tenant, task/operation counts, verified historical
credential count, existing Google binding and provider-connector policy. Enter
`RECOVER EXISTING INSTALLATION` only for the existing installation you intend to
recover. It creates a `0700` recovery-backup directory inside the protected
configuration with `0600` configuration copies, the verified historical connection key and a PostgreSQL custom-format
dump before any identity/file mutation. Preserve it with controlled-store backups.
The helper uses the existing local PostgreSQL administrator socket, so inspecting
and backing up data does not require recovering a forgotten network password.

If the configured Google identity already maps to the stored human owner, it
retains that binding. Otherwise it requires the explicit administrator phrase
`ADD VERIFIED GOOGLE LOGIN`, opens the official Google page and verifies the
same Google subject used by the completed setup: state, S256 PKCE, nonce, issuer,
audience, expiry and RS256 signature are checked through the existing verifier.
An emailed address, editable bootstrap file, arbitrary token or JWT role claim
cannot supply this proof. A different chosen Google account fails closed.

The authorized change appends a login alias to the existing human owner; it does
not replace an immutable identity record, add a membership, change an entitlement,
reactivate a revoked owner or approve a task. Old bindings remain in history.
The database snapshot is rechecked in a serializable transaction under the
existing migration lock. A concurrent authority/policy/quota change blocks the
alias insertion. Failed/lost responses are not automatically retried; inspect or
rerun the read-only check before deciding what happened.

After the success marker `Existing installation configuration recovered`, run:

```sh
scripts/live-compose.sh config --quiet
scripts/live-compose.sh build api
scripts/live-compose.sh up -d --wait --wait-timeout 120
scripts/live-compose.sh ps
```

Open <http://localhost:18020> and sign in with the same verified Google account.
Check the existing history, account permissions, active tasks and held/spent
balances before resuming work. Reconciliation for started/unknown operations
remains necessary; recovery never treats stopping a process as provider rollback.
Sessions/pending local flows may require fresh sign-in or agent reconnection.
Existing connector restrictions, tenant stop flags and revocations remain active.
Recovery does not enable a previously disabled provider-connector policy.

Without `--recover`, the helper inspects and verifies only (apart from acquiring
the existing local configuration lock). `--version` reports recovery format 1.

## Stops and missing inputs

- `ORIGINAL_CONNECTION_ENCRYPTION_KEY_REQUIRED`: the current files and retained
  API/broker container configurations cannot decrypt every historical credential
  revision. Recover the original key from a protected backup/secret store. Do not
  recreate it or discard uncertain operations; AES-GCM keys cannot be derived
  from tenant UUIDs, passwords or encrypted database rows. The helper does not
  print keys or credentials or call provider APIs to test them.
- `RECOVERY_REQUIRES_*` / `RECOVERY_SCOPE_AMBIGUOUS`: this narrow helper supports
  one non-fixture tenant, one active human owner, one active broker SERVICE identity
  and one unambiguous internal bootstrap scope. An administrator must explicitly
  select identities for a more complex installation; it does not guess.
- `GOOGLE_IDENTITY_ALREADY_BOUND_ELSEWHERE`: a login is already mapped to another
  principal. Recover the original account or use reviewed administrator identity
  management; do not move its authority by editing files.
- `COMPLETED_GOOGLE_CONFIGURATION_REQUIRED` / `CONFIGURED_GOOGLE_IDENTITY_REQUIRED`:
  restore the protected OAuth application configuration and previously verified
  expected subject. First-run setup must not be used to replace an existing
  immutable database binding.
- `RECOVERY_STATE_CHANGED`: an administrator or service changed observed state
  during recovery. Inspect again; no stale binding/configuration should be forced.
- `LOCAL_ADMIN_COMMAND_FAILED`: inspect the selected project's PostgreSQL status
  and local administrator access. No subprocess diagnostic/secret is echoed.
- `CONFIGURATION_CHANGED_DURING_RECOVERY` / `PARTIAL_CONFIGURATION_RECOVERY_REVIEW_REQUIRED`:
  keep the backup and inspect before restarting. File replacement is conditional;
  newer edits are never overwritten by stale rollback. Multi-file replacement
  and database/file replacement are not a universal atomic transaction.

The helper also checks that `credentials.json`, `postgres.env` and `init.env`
agree on the saved strong administrator password and intended internal database.
After protected backup and administrator confirmation, it synchronizes PostgreSQL
using local `psql \password postgres` and verifies a TCP `SELECT 1`. Secret input
travels through stdin inside the trusted administrator process; no plaintext
password enters SQL, command arguments, returned diagnostics or agent access.
It retains the existing saved password rather than generating new credentials.
`SAVED_ADMIN_CREDENTIALS_MUST_AGREE` blocks mismatched files before mutation;
`ADMIN_PASSWORD_VERIFICATION_FAILED` requires inspection before restart.

The initializer now refuses a mismatched bootstrap tenant on a nonempty database
before runtime-role password provisioning. Deliberate additional tenant creation
uses explicit trusted administration; a routine standalone restart is not that
operation. No applied migration changed and no database migration is required.

## Evidence and qualification

[Recovery evidence](evidence/live-recovery/results.json) records source baseline,
Python/package versions and local test status. Unit tests use labeled fixtures,
including authenticated historical ciphertexts and browser transport substitutes.
The five integration tests use real PostgreSQL 18 and assert unchanged durable
rows/budgets, immutable old bindings, correct identity resolution, races and
quoted-input safety. Run them on a disposable configured test database:

```sh
PYTHONPATH=backend .venv/bin/python -m pytest tests/integration/test_live_recovery.py -q
```

Set `STEERARCO_TEST_ADMIN_DSN` in protected operator environment configuration;
never use the retained installation as a disposable integration-test database.
A blocked local integration run does not count as a pass. Real Google, recovery
on the user's Mac and resumption/reconciliation remain NOT_RUN until performed
on the explicitly designated installation. No production deployment occurred.
