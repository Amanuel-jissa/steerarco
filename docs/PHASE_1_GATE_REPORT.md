# Phase 1 gate report

**Decision: ACCEPTED for local M1 only.** Accepted source
candidate: `86f4508ef6079e9adcd978b47c93f51f32aa0ad5` on local branch `work`.
Prompt 1 owns B01–B06 and the minimal complete M1 invoice/recovery interface.
Production release and live sending remain disabled.

## Executed evidence and source identity

| Execution | Observed result | Evidence |
| --- | --- | --- |
| Supplied M0 | 20 Python checks and 6 Node vectors passed; reference evidence only | `evidence/phase1-final/reference-*.log` |
| Shared contracts | Generated files current; 55 Node conformance assertions passed | `evidence/phase1-final/contract-generation.log`, `client-conformance.log` |
| Implementation unit baseline | 63 passed, no skips | `evidence/phase1-final/unit.xml` |
| PostgreSQL integration baseline | 50 passed in 299.88s: 9 ledger, 18 recovery, 6 SQL, 17 runtime; no skips | `evidence/phase1-final/integration.xml` |
| Local process boundaries | Actual egress, credential, SQL-role and filesystem denial probes passed | `evidence/phase1-final/process-isolation.log` |
| First complete browser run | 8 passed, 1 failed: task selector exceeded a 390px viewport | `evidence/phase1-final/browser/results.json` |
| Additional unit assertions | 41 passed in 4.09s: 35 material/approval mutations, 4 recovery-health projections, 2 native IR defects | `evidence/phase1-supplement/material-unit.xml` |
| Additional broker boundary | 1 passed in 49.97s; six faults each produced zero attempts, calls and effects | `evidence/phase1-supplement/broker-negative.xml`, `runtime/runtime-workflow.json` |
| Corrected/expanded browser checks | 2 passed in 1.8m: 390px viewport and all 16 material transport mutations | `evidence/phase1-supplement/browser-results.json` |
| Final source and client build | PASS; 64 deployed files match the candidate | `evidence/phase1-supplement/deployed-source.log`, `client-build.log` |
| Independent fresh checkout | PASS: startup, isolation, source match and all nine browser scenarios; zero skips | `evidence/fresh-checkout/` |

The baseline aggregate executed commit
`30a4e8b651c83c6a1d33271002a44b342230583b`. Its report remains **FAIL** because
of the observed mobile overflow; it has not been relabeled. DOM inspection found
only the task selector and its label exceeded the viewport. Candidate `86f4508`
adds a scoped CSS correction and focused test coverage. The supplemental report
checks every original source/configuration hash: the only existing-file changes
are `client/src/styles.css`, `tests/browser/m1.spec.ts` and the runtime suite's new
mixin import. Backend, SQL, contracts, deployment and locked dependencies are
unchanged. The 63+41 unit and 50+1 integration checks are separate actual runs,
not a claimed single rerun of 104/51 cases. The final fresh checkout passed
all nine browser workflows with the CSS correction and expanded mutation case.

Source/configuration digests (complete per-file maps are in the JSON reports):

- Baseline: `204eeba278181e49eba962a69d0cd844a1baa3bb2fa11964498c32f02fb1aefe`.
- Candidate supplement: `6dc4e2cdc4c2408a328d8c554048a631a526d6e8fb92712e0feedde2c6cb4eb5`.
- Final deployed source: `12c98e9ce7917aa0222609dbddebc8ab8ce7169ca0d4a622f1937c7dfc3e8483`;
  image `sha256:2931d0ea8201926924b210a89799afdf25eac735984060281d005bc785baa714`.

Environment: Linux amd64, real PostgreSQL 18.0, host Python 3.12.14, Node 24.19.0
and Chromium 151.0.7922.173. Docker application images pin Python 3.12.12,
Node 24.11.1 and PostgreSQL 18.0 by digest. All migrations 001–013 execute on fresh
integration databases; the retained stack also passed the checksum-checked
upgrade. Ledger scheduling uses seed 17 and controlled barriers; the pure
200-formula differential corpus uses seed 104729. The local permanent-key fake
provider and controlled encrypted store use synthetic data only.

The aggregate's `results.json` and supplemental `results.json` record actual
commands, environments, source hashes, exit codes, skipped counts and raw logs.
JUnit is authoritative for Python results. Legacy ledger trace metadata builds
an `unittest` display command even when pytest hosts it; the aggregate's actual
pytest invocation takes precedence. The fresh archive records its exact commit,
startup, HTTP responses, lock-file install/build, deployed source, isolation,
browser JSON and cleanup of only its own generated test stack.

## Experiment decisions

| Experiment | Phase 1 result and observed conclusion | Capability decision / remaining scope |
| --- | --- | --- |
| E01 | PASS: 100 physical connections, forced disconnects, mixed ancestor reservations/amendments/revocation/settlements; exact two-agent one-send race; all audited spent+held bounds held and settlement was not duplicated | Local PostgreSQL ledger supported at the tested version/configuration. Traces: `evidence/phase1-final/ledger/`; changed deployment needs relevant requalification |
| E03 | PASS: real encrypted bytes and PostgreSQL CAS; both pin/GC lock orders; protected keys/metadata/decoders; corrupt verification blocks forward write; restore preserves newer human head and consumes existing capacity once | Controlled local storage/recovery supported. Deployed KMS/object-store/backup survival remains Phase 3, not qualified by these tests |
| E04 | PASS for the M1 portion: exact reviewed request equals actual fake-provider SQLite body, material mutations rejected, Python/SQL/Node/Chromium integer and Unicode agreement | Local fixed M1 review/dispatch only. Full application/OIDC/live-adapter qualification remains Phase 2 |
| E02 / E05 | NOT_RUN in their required environments | Phase 2 live connector and intent/search oracle work remains pending |
| E06 / E07 / E08 | NOT_RUN | Phase 3 PITR/failover, authorized operator pilot and workload measurements remain pending |

These conclusions use real integration evidence, not M0 mocks. Broker projection
faults intentionally inject malformed read data while preserving immutable rows;
the real database and provider prove zero attempts/calls/effects. An accepted
fake send does not prove delivery. Permanent fake-key equality is stronger than a
finite live dedup window; actual database retry cutoffs are tested separately.
No live Resend capability or general exactly-once guarantee is claimed.

## Release gate accounting

| Gate | Local Phase 1 evidence | Release status / unfinished ownership |
| --- | --- | --- |
| G01 contracts/semantics | PASS fixed-route model and independent validator | NOT_RUN for complete release; Phase 2 search/oracle corpus |
| G02 ledger | PASS real PostgreSQL adversarial ledger | PASS for this tested kernel/configuration; not a production release decision |
| G03 dispatch | PASS durable fake attempts, UNKNOWN, fences, crash/outage and replay accounting | NOT_RUN live provider qualification, Phase 2 |
| G04 exact review | PASS corrected local checks and full fresh run | NOT_RUN full application/OIDC/live review, Phase 2 |
| G05 recovery | PASS controlled store/CAS/pins/keys | NOT_RUN deployed dependency survival, Phase 3 |
| G06 security | PASS local identities, tenant/process/credential/egress boundaries | NOT_RUN OIDC, prompt/adapter injection and deployed secret/log review, Phases 2/3 |
| G07 operation | PASS local migration/restart and fresh startup | NOT_RUN failover/PITR and operational drills, Phase 3 |
| G08 connector | No live connector enabled | NOT_RUN authorized live qualification, Phase 2 |
| G09 usability | PASS all nine minimal M1 browser workflows, including corrected viewport | NOT_RUN six views/accessibility/operator comprehension, Phases 2/3 |
| G10 performance/value | No production measurements inferred from test durations | NOT_RUN workloads/pilot/owner capacity decision, Phase 3 |

`PHASE_1_OBLIGATIONS.json` preserves all 34 R, 40 T, 8 E and 10 G obligations.
Its per-phase scopes govern partial cases: T18 layout invariance is not an editor;
T22 fixed current gates are not semantic revision controls; T23 curated anchored
selection does not implement ambiguous intent resolution; T32 fixed invoice
footprints do not implement general model-context/control-flow label joins.
R33 local faults do not complete virtual-clock/finite-dedup or disaster matrices.
The original catalogs remain unchanged and their authoring statuses are not
implementation results. Outstanding decisions D01–D06 remain assigned to later
phases in `DECISIONS.md`.

GitHub availability is recorded in `evidence/github-availability.json`: only
`main` at `bf8decfe` was observed. Implementation checkpoints are local. The earlier
push was rejected by automatic approval review because exporting repository
contents to that destination was not explicitly authorized; no publication retry
or alternate route was used.

## Final fresh-checkout closure

The first archive passed startup/isolation/source checks but finished 1/9 browser
cases under measured CPU contention. Its complete failure record remains in
`evidence/fresh-checkout-contention/`, including sanitized request timings and
resource/state diagnosis. A normal send acceptance is recorded in its stack log;
a separate provider-count dump was unavailable after temporary-stack cleanup,
so none is claimed. Older retained stacks had no active dispatch before their
services were stopped; their containers, credentials and volumes remain intact.

The retry archived the same `86f4508` commit into a new independent stack and
passed all nine browser cases without changing code, assertions or timing limits.
The final image is `sha256:e904ed6f4856eaa5b5ce07605d07f75a48a6dd9058fa49ae0ce47ebc57c0e746`, with the same
64-file source digest `12c98e9ce7917aa0222609dbddebc8ab8ce7169ca0d4a622f1937c7dfc3e8483`.
Only the uniquely named temporary stacks were removed by the harness. Required
Phase 1 checks are complete; there is no Phase 1 blocker. Later release gates and
GitHub publication remain as described above.
