# Acceptance ownership and evidence

`PHASE_1_OBLIGATIONS.json` accounts for every R01–R34, T01–T40,
E01–E08 and G01–G10. It retains the normative assertion, responsible phase(s),
required environment, seed and evidence references. Original handoff catalogs
are preserved; their authoring statuses are not implementation results.

Phase 1 owns B01–B06 and the minimal complete M1 workflow. In particular, E01
requires real PostgreSQL with 100 independent connections, randomized ancestor
accounting, amendments/settlements and disconnects. E03 requires real controlled
storage and key/pin/CAS races. E04 requires Python, Node and browser byte
correspondence, including all material review mutations. An M0 pass substitutes
for none of these.

Split cases retain their full requirements: fake-provider acceptance in Phase 1
never qualifies a live Resend capability; the minimal UI never completes all
six Phase 2 views; a process restart never completes Phase 3 PITR/failover.
Bounded alternative-route search and its oracle corpus belong to Phase 2,
while Phase 1 must independently validate its fixed executable route.

Every evidence run must record commands, source commit, configuration and
environment, deterministic seed/schedule, expected and observed assertions,
and raw traces. Tests that cannot execute are NOT_RUN. Failures are FAIL.
Passing selected assertions does not mark an entire case, experiment or release
gate PASS when other required assertions remain unexecuted.

The final `PHASE_1_HANDOFF.md` and gate report state acceptance explicitly.
Production release remains outside this phase.

Final local M1 decision: **ACCEPTED** at `86f4508`; see `PHASE_1_GATE_REPORT.md`.
The derived JSON map now records every obligation's executed local scope, actual
evidence/check locator and later-phase status. Full split families remain pending;
G02 is passed only for the tested PostgreSQL kernel/configuration. Original
authoring catalogs are unchanged. The failed aggregate browser/contended archive
runs remain in their original evidence directories, with the resolving checks
recorded separately.
