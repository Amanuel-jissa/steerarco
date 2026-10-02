# Phase 1 handoff — acceptance in progress

**Active prompt:** Prompt 1 in the root `SteerArco_Three_Phase_Build_Prompts.md`.
**Boundary:** B01–B06 and the minimal complete M1 invoice/recovery interface.
**Accepted commit:** none yet. Do not start Prompt 2 from this provisional handoff.
**Candidate under final acceptance:** `30a4e8b651c83c6a1d33271002a44b342230583b`
on local branch `work`. Checkpoint `4cf0704` preserves all resumed implementation
and evidence before the final durable-health projection fix.

The extracted v1.1 engineering handoff was verified against all 47 original
manifest entries before edits. The original structural SQL, reference tests,
fixtures, wireframes and specifications remain available in Git. No original
research PDFs or separate handoff ZIP were supplied; neither is claimed read.
The original manifest records authoring provenance, not the modified build.

Implemented modules include strict shared Python/TypeScript contracts and
semantic validation; a PostgreSQL 18 ledger with restricted identities and
tenant policies; immutable exact approvals, attempts, outbox and fake-provider
dispatch; isolated immutable encrypted storage and conditional recovery; and a
TypeScript task, route, review, history/budget and recovery interface. The fixed
fixture route uses actual verified PDF bytes and two isolated synthetic tenants.
No live mail connector or production identity mode is enabled.

Interface and setup references:

- `SETUP.md`: pinned Compose startup, credentials, migrations and acceptance.
- `DATABASE.md`: ledger, current gates, locking, identities and durable state.
- `RUNTIME_M1.md`: API, immutable execution, outbox, broker and fake provider.
- `RECOVERY.md`: encrypted resources, dependency closure, restoration and cleanup.
- `UI.md`: minimal M1 views and browser checks.
- `CONTRACT_GAPS.md`, `DECISIONS.md`: source conflicts and conservative completions.
- `PHASE_1_REVIEW.md`: independent findings and their closure evidence.
- `PHASE_1_OBLIGATIONS.json`: ownership for every R/T/E/G obligation.

Observed verification and interruptions are recorded in `BUILD_PROGRESS.md` and
`docs/evidence/`. Earlier failed runs are retained as diagnostic evidence. A later
passing test never relabels those executions. Component passes do not accept a
newer source snapshot or substitute for full browser/fresh-checkout execution.

Exact current next action: finish the running aggregate acceptance at
`docs/evidence/phase1-final/` against the committed candidate and migration chain
001–013, then run `scripts/acceptance-fresh-checkout.sh 30a4e8b` and record the
source-bound gate decision. The aggregate uses the retained
`steerarco-m1-verify` stack at port 18000 and the separate PostgreSQL 18 acceptance
instance at 55432. The two scoped browser smoke cases passed; the complete nine
scenarios and fresh checkout are pending. Required NOT_RUN/FAIL evidence blocks
M1. Existing containers, databases and task files must be inspected and preserved
before resuming; do not reset them. A browser conflict case deliberately retains
an unresolved obligation: inspect its outcome before retrying a workflow that
uses the same controlled document.

The exact Phase 2 starting action, once an accepted M1 commit is recorded, is to
read Prompt 2 and this handoff, verify the inherited source and Phase 1 regression
checks, then begin B07 catalog import/freshness and deterministic rendering.
B07–B14, production OIDC, live Resend qualification, deployed KMS/PITR, pilot and
performance/release-owner decisions remain pending in their assigned phases.

GitHub availability: **not published**. Automatic approval review rejected the
earlier push because exporting the repository to that remote was not explicitly
authorized. No remote implementation branch was created. Continue local work;
publication requires explicit approval of the completed checkpoint.
