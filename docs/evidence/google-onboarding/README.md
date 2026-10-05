# Google browser onboarding evidence — 2026-10-05

Google operator sign-in, bounded Gmail/Calendar consent and protected verified-sub
first-run setup are implemented. Provider/model exchanges are explicit fixtures;
actual Google and native-agent qualification remains NOT_RUN. results.json records
exact executable commit, source hashes, versions and every capability status.

558 unit and 154 real disk-backed PostgreSQL18 integration checks pass with zero
skips. Ten new OAuth browser fixtures, references20/Node6/conformance55, client
build, 136-file deployed equality and Linux process boundary checks pass. Expanded
hosted OAuth route denial checks were rerun (24 tests, zero upstream effects).

The complete fresh 25-check browser run is BLOCKED by disk capacity. Failed runs
are preserved: first 23 passed/2 failed because provider inspection selected the
default Compose project; both failed checks passed in the correctly targeted retry.
The retry has 22 passed/3 failed with UNRESOLVED_OBLIGATION: earlier report/snapshot
protection correctly prevents replacement setup. No histories, budgets or holds
were removed. Fresh disk-backed and tmpfs-container attempts fail because the
32 GiB workspace is full. No tmpfs test result is claimed.

Reproduce: PYTHONPATH=backend .venv/bin/python -m pytest tests/unit -q. Load
STEERARCO_TEST_ADMIN_DSN from protected configuration for a disposable PG18
controller and run tests/integration; never print it. For a fresh fixture select
COMPOSE_PROJECT_NAME/STEERARCO_PORT, run scripts/dev-up.sh, then use those same
variables plus STEERARCO_BROWSER_URL for npm run test:browser --prefix client.
Provide at least 1 GiB free disk and retain old recovery-protected projects.

captured-regression preserves this run's generated ledger/browser files. Original
historical evidence is unchanged in the delivery checkout. Browser trace ZIPs with
authentication inputs are excluded. Evidence was checked against known actual
local bootstrap/database/API secrets. Raw logs retain intentional stdout whitespace.

No database migration is required. Follow ../../GOOGLE_QUICKSTART.md. Existing
Google operators can add browser client configuration without changing immutable
bindings. Other OIDC operators retain their login and can connect Google services.
Native agents retain their own login and restricted pairing; independent external
host isolation remains required. No production deployment or main merge occurred.
