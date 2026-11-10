# Customer-evaluation implementation checkpoints

The **simulator evaluation gate passes**: 923 unit tests, 388 PostgreSQL
integration tests, 11 browser journeys and 49 TypeScript conformance assertions.
Use [the handoff](HANDOFF.md), [final evidence](final-results.json),
[requirement matrix](REQUIREMENTS.md) and [local milestone commits](MILESTONES.md).
External test-service qualification is blocked pending authorized provider/API
review, designated accounts and qualified activation. Live and production use
remain disabled. See `capabilities.json` for each separate gate.

Baseline: `e366cd920e4b53c71765bfc844ff6cbd961d3fb9`.
Local implementation branch: `codex/customer-evaluation-release`.
Original worktrees were clean and remain separate. No push, merge, deployment or
provider qualification is authorized. Local disposable PostgreSQL and deterministic
simulators supply implementation evidence.

## Source status and precedence

All three supplied attachments were read, including the System Description's
diagrams. Their exact hashes are recorded in `sources.json`. The supplied
Companion is **v0.1, 16 pages**, ending at section 23. The requested v0.2/19-page
edition, section 24 and its adopted C1–C8 register are absent. The System
Description has 76 pages and describes the same baseline commit.

The user confirmed that the received Companion is v0.1 and that the build prompt
references a later revision. **For C3, Section 5 of the Engineer Build Prompt is
controlling.** Only a fresh final admission known committed to the same broker
invocation yields a one-use permit. Replays return status; lost/ambiguous commit
replies send nothing. If committed, the right remains consumed and is reconciled
without resend. This resolves the source question for C3. The build prompt also
provides explicit C1–C8 clarifications for continuing implementation. No report
claims review of the absent section 24. The REQ-01–REQ-32 inventory from the actual
Companion is in `requirements.json`.

The user/build prompt advance a minimal constrained visual/template editor into
evaluation scope. Older read-only/Later labels do not defer that requirement.
Historical embedded prompts, example amounts and fixtures grant no external
authority. Package installation for the local development environment is separate
from contacting payment, email, identity or model providers.

## Repository assessment

The existing Python/PostgreSQL/TypeScript foundation contains a governed API,
connected broker, strict contracts, immutable review bindings, ancestor ledgers,
controlled storage, four domain packages and a Vite operator dashboard. Migrations
001–023 are append-only. Existing tests include real SQL service roles and an
independent in-memory provider transport with call/effect counters.

The complete baseline path inventory is available in the workspace at
`/workspace/steerarco-branch-map/`. Key modification points:

| Concern | Existing implementation | Target change |
| --- | --- | --- |
| Admission and dispatch | `connected_execution.py`, migration 019, `services/connections.py` | C3: cached receipts cannot grant a dispatch permit; commit ambiguity consumes no local permit |
| Review | Per-operation exact approvals | C1: one exact bundle, separate refund creation and issuance observation |
| Identity | Root/slot/operation uniqueness | C5: canonical account/environment/charge/policy-slot entitlement across roots |
| Money | Five nonfinancial budget dimensions | C6: checked currency holds and cross-window liabilities, including conservative closure |
| Adapter upgrades | Whole-source digests and current adapter resolution | C7: compatibility before admission; preserve started uncertainty and pinned verification |
| Human authority | API DB login performs human commands | C4: independent authority origin/session and SQL role for every creation or widening |
| Workflow meaning | Curated package IR/native validator | C2: check trusted confirmed obligations independently of candidate; constrained compiler/editor |
| Restore | Database history and local store | C8: rehearsed evaluation fencing/runbook; independent journal remains production stage 5 |

## Adopted order and requirement mapping

The C decisions below are sourced from the **Engineer Build Prompt** under the
user's source clarification above; C3 is controlled by its section 5. Each checkpoint includes
implementation and executable regressions in one local Git commit.

| Order | Checkpoint | Requirements and cases |
| --- | --- | --- |
| 1 | C3: fresh final admission and invocation-local permit | REQ-01, REQ-18, REQ-19, REQ-22, REQ-32; replay, commit-reply loss, duplicate scheduling, rollback, tenant/SQL-role boundaries |
| 2 | C1: exact bundle and issuance-gated notification | REQ-07, REQ-15–REQ-18, REQ-24, REQ-27; pending, issued/notice/later failure, notification failure |
| 3 | C5: canonical entitlement and scoped evidence/resume identity | REQ-08–REQ-09, REQ-24; alias races, new roots/windows, wrong-operation evidence, one-use resume |
| 4 | C6: money and retained exposure | REQ-14–REQ-16, REQ-25–REQ-27; overflow, currency, atomic holds, closed-unknown rollover |
| 5 | C7: immutable executable compatibility | REQ-01, REQ-07, REQ-21, REQ-24, REQ-30; upgrade before and after start |
| 6 | C4: independent authority service and SQL permissions | REQ-04–REQ-07, REQ-12, REQ-25; all widening routes, legacy bypasses, impersonation |
| 7 | C2: trusted intent obligations | REQ-10–REQ-13, REQ-17; reject create-only for confirmed refund-and-notify, accept refund-only for its own confirmed intent |
| 8 | Complete shared workflow/compiler, basic editor and both compositions | REQ-02, REQ-10–REQ-13, REQ-17, REQ-28–REQ-29; structural customer edit, invalid wiring/outcomes/cycles, simulation and publication |
| 9 | Operator/agent journeys and recovery | REQ-05–REQ-06, REQ-23–REQ-29; eight views, shared JobView, Stop/quarantine/closure, signed event replay |
| 10 | C8 evaluation runbook and handoff | REQ-03, REQ-20, REQ-30–REQ-32; restore rehearsal with writes fenced, source/evidence/limitations |

The initial profile permits R/E, a single primary physical mutation, deterministic
notification content and synthetic identities. Qualified ambiguity replay, P/G,
LLM authoring, real money and production journal claims remain disabled. External
test qualification needs explicit authorization and designated test accounts.

## Evidence conventions

The operator application checkpoint is documented in `operator-ui.md`, with
exact commands and the ten browser journeys in `operator-ui-results.json`.
`application-api.md` records the preceding service milestone; its statements
that the UI is pending describe that earlier commit.

`PASS` means executed assertions; `FAIL` means an executed failure; `NOT_RUN`
includes missing sources, credentials or prerequisites. Production-only controls
are `NOT_REQUIRED` for simulator acceptance, with their production gate retained.
Baseline and checkpoint logs are stored outside the source tree at
`/workspace/steerarco-evaluation-evidence/`. Checkpoint reports record exact
commands, environment, source hashes, test results and exclusions. Simulator
acceptance does not establish external-test, supervised-live or production release.
