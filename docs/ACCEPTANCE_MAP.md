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

## Domain and agent extension acceptance

The authorized extension retains R01–R34/T01–T40/E01–E08/G01–G10 and their
historical source-bound evidence. It expands the B07–B13 work packages without
renumbering those obligations. Current implementation and exact observed results
are recorded in `AGENT_EXTENSIBILITY_HANDOFF.md`; no row below marks a test PASS
merely because a feature was implemented.

| Extension assertion | Existing obligation families | Required evidence |
| --- | --- | --- |
| Immutable owner/admin-approved packages; agent installation rejected; package quarantine/revocation | R03/R04/R08/R14/R15/R26; T13/T14/T16/T22; G01/G06/G07 | Current-role checks, unchanged durable definitions, zero unauthorized operations/attempts/effects |
| Generic task proposal plus human-bound root; invoice/report through common interfaces | R01/R05/R08/R09/R17/R19; T01/T23/T33; G01/G02/G04 | Same-kernel executions, exact root/scope/package/payload binding and durable accounting |
| Bounded PDDL compile and independent concrete validation | R05/R07/R10/R11/R12/R13; T09/T10/T14/T15/T17/T25/T27/T28/T30; E05/G01 | Positive supported-subset cases, anchored identities, explicit unsupported/bound errors, rejected forged initial authority |
| Exact tool arguments/resources/destinations/payload and trusted outcome verification | R13/R14/R15/R16/R19/R20/R21/R22; T04/T13/T19/T24/T35/T36/T38; E02/E04/G03/G04/G08 | Actual dispatch bytes/footprints; changed approved material causes zero attempts/effects; uncertainty retains holds |
| Real tool-using LLM and independent client portability | R01/R08/R17/R27; T01/T13/T23/T32; E04/E05/G01/G06 | Real model tool calls completing invoice/report plus independent-client execution; scripted protocol tests labeled separately |
| Agent filesystem/credential/network/model/output mediation and malicious instruction rejection | R04/R16/R27/R32; T13/T14/T19/T24/T32; G06 | Deployed process/credential/egress denial probes and scoped disclosure/accounting; precise external-client assumptions |
| Duplicate/concurrent/cancel/revoke/timeout/restart behavior | R17–R20/R23–R29; T01–T08/T26/T31/T33/T34/T36/T38; E01/E03/E06/G02/G03/G05/G07 | Real PostgreSQL races, actual effect counts, durable attempt/ledger/pin state and restart traces |
| Controlled report update and conditional restore | R23–R25; T05/T06/T08/T12/T34/T39; E03/G05 | Original verified bytes, one restore hold, newer-head conflict preserving human edit and dependency pins |

Implementation means code exists; tested means a named assertion actually ran;
qualified means the enabled capability passed its required environment and owner
conditions. Record missing model credentials, permitted endpoint, live tool account
or isolated deployment as specific NOT_RUN inputs. Pure/parser tests, a fake model
or provider, historical Phase 1 passes and an API error response cannot substitute
for unexecuted live agent, process isolation or actual durable effect evidence.
