# Phase 1 handoff — accepted local M1

**Prompt 1 is complete.** B01–B06 and the minimal complete M1 invoice/recovery
interface are accepted for the isolated synthetic environment. Prompt 2 has not
started. **Accepted executable source:** `86f4508ef6079e9adcd978b47c93f51f32aa0ad5` on branch `work`.
The original handoff checkpoint `32513d0` contains final evidence/documentation
with the same executable source. It was subsequently published on
`codex/steerarco-phase-1-checkpoint`; the publication note at the end of this
historical handoff predates that push. The later user-requested Apple Silicon
platform adaptation is tracked in [its own handoff](APPLE_SILICON_HANDOFF.md).

## Preserved baseline and implemented behavior

The extracted v1.1 engineering handoff matched all 47 original manifest entries
before implementation. Its normative prose, catalogs, reference code, fixtures
and wireframes remain in the repository/history. No separate handoff ZIP or
original research PDFs were supplied; neither is represented as read. The
original manifest is authoring provenance, not a checksum for the modified build.

| Module boundary | Implemented M1 behavior |
| --- | --- |
| `backend/steerarco/contracts.py`, semantics and native validator; generated TypeScript | Strict shared wire model, checked decimal strings, canonical hashes, nominal/anchored types, bounded pure effects and independent validation; predicted effects grant no authority |
| `db/001_core.sql` through `013_validation_ready_guard.sql`; `database.py` | PostgreSQL18 authority, immutable bindings, restricted roles/RLS, ranked ancestor budgets, command identity, durable attempts/events/outbox and current gates |
| `api.py`, `fixtures.py`, `execution_validation.py`, `broker.py`, `worker.py` | Human-confirmed curated task, immutable executed IR, exact reviewed/PDF/provider bytes, charged fake-provider dispatch, UNKNOWN retention, qualified same-operation replay, safe outbox publication and authoritative run/node projections |
| `storage.py`, `recovery.py`, janitor sandbox | Verified encrypted immutable originals, complete dependency pins and reserved restore capacity, controlled overwrite, exact expected-head restore, newer-human-edit conflict, expiry/revocation/owner decisions preserving obligations |
| `client/src/` | Minimal task/limits, route, exact review, history/budgets and recovery UI; separate acceptance/delivery/health; duplicate-safe parsing and browser byte verification; readable narrow viewport |
| Compose, setup, locked dependencies and CI | Two isolated synthetic tenants, persistent fake provider, controlled store, independent credentials and real broker/renderer/writer/janitor/ingress boundaries; fresh install and recorded additive upgrade |

Supporting interfaces and operational details are in [setup](SETUP.md),
[database](DATABASE.md), [runtime](RUNTIME_M1.md), [recovery](RECOVERY.md),
[UI](UI.md), [contract gaps](CONTRACT_GAPS.md) and [decisions](DECISIONS.md).

## Executed acceptance

- Baseline candidate `30a4e8b`: 63 implementation unit and 50 real PostgreSQL
  integration checks passed (9 ledger / 18 recovery / 6 SQL / 17 runtime), with
  no skips. Shared generation, 55 Node assertions and local isolation passed.
- Candidate `86f4508`: 41 additional unit checks and one broker case passed;
  all six injected broker mutations produced zero attempts, calls and effects.
  Corrected 390px layout and sixteen browser review mutations passed.
- Exact committed fresh checkout: all nine browser workflows passed, plus HTTP,
  locked dependency install/build, all process boundary probes and 64-file
  deployed-source equality. It used independent credentials, database and volumes.
- M0 remains separate: 20 Python reference checks and 6 Node hash vectors passed.
  It is not counted as implementation acceptance.

The 63+41 unit and 50+1 integration results are separate runs, totaling 104 unit
and 51 integration checks. The supplement records that the only application
change after the baseline is the scoped selector CSS correction. Backend,
SQL, contracts and runtime configuration are identical. The final full browser
run verifies that correction. The earlier 8/9 browser result and CPU-contended
1/9 fresh attempt remain recorded as failures; neither was relabeled PASS.

See [gate report](PHASE_1_GATE_REPORT.md), [complete obligation map](PHASE_1_OBLIGATIONS.json),
[review closures](PHASE_1_REVIEW.md), [aggregate](evidence/phase1-final/results.json),
[supplement](evidence/phase1-supplement/results.json) and
[fresh checkout](evidence/fresh-checkout/status.txt). These record commands, source
hashes, environment, seeds, raw traces and capability decisions. E01/E03 and the
M1 portion of E04 passed. Full R/T/E/G families with later ownership remain pending.

Reproduction from a committed checkout (see SETUP for prerequisites and the
separate disposable PostgreSQL18 controller DSN):

```bash
scripts/dev-up.sh
PYTHONPATH=backend .venv/bin/python scripts/acceptance.py --stack
scripts/acceptance-fresh-checkout.sh 86f4508ef6079e9adcd978b47c93f51f32aa0ad5
```

`STEERARCO_TEST_ADMIN_DSN` is required for the integration run. The archive harness
creates an independent stack and runs all browser cases. On a small host, stop
other idle stacks first; three stacks' two-second health probes saturated this
two-core host. The successful retry changed no source, assertion or timeout.
Do not blindly rerun the full browser workflow against a retained document whose
conflict case deliberately left an unresolved obligation.

## Repository/task state and next action

All task changes and previously untracked files were preserved, with checkpoints
`4cf0704`, `30a4e8b`, `86f4508` and `4eaf5e7` preceding the final handoff. No reset,
clean or workspace replacement occurred. Applied migration 009's historical bytes
were restored from the deployed image and its correction added as 013; migration
receipts/data were not rewritten. The disk-full test database was recovered in
place after inspecting its shutdown outcome. See BUILD_PROGRESS and DECISIONS.

The original `steerarco-m1` and accepted `steerarco-m1-verify` containers/volumes,
local credentials and acceptance databases are preserved. Their idle services
were stopped during fresh acceptance. To resume the accepted verification stack:

```bash
COMPOSE_PROJECT_NAME=steerarco-m1-verify STEERARCO_PORT=18000 scripts/dev-compose.sh up -d --wait
```

Use the existing `.runtime/operator-bootstrap` for its local human session.
Do not reuse fresh archive credentials or delete retained volumes. The original
interrupted default stack is diagnostic history, not the accepted instance.
The fresh harness removed only its own uniquely named temporary test stacks.

There is no remaining Phase 1 implementation or required-check blocker. The exact
next engineering action, **only when Prompt 2 is separately requested**, is to
read Prompt 2, this handoff, the gate/map and decisions; verify inherited source
and Phase 1 regression/startup; then begin B07 catalog completeness/freshness and
deterministic invoice rendering. Preserve the fixed route and kernel guarantees.
B07–B14, full six views/OIDC, live Resend qualification, general intent/search,
deployed KMS/PITR, operator pilot and performance/release decisions remain pending.
D01–D06 are not silently resolved by local fixture success. Production is blocked.

GitHub availability: the user subsequently authorized publication, and checkpoint
`32513d0` was pushed to `codex/steerarco-phase-1-checkpoint`. The later native ARM
compatibility checkpoint `2e90edc` is also published there and passed full native
ARM64/amd64 CI. See [the compatibility handoff](APPLE_SILICON_HANDOFF.md) for
current setup and verification. The earlier rejected publication attempt remains
recorded in BUILD_PROGRESS; no force push or merge into `main` was performed.
