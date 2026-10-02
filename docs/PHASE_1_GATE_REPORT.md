# Phase 1 gate report

**Decision: acceptance in progress.** Candidate source is
`30a4e8b651c83c6a1d33271002a44b342230583b` on local branch `work`.
Prompt 1 owns B01–B06 plus the minimal complete M1 invoice/recovery interface.
Only synthetic local fixture capabilities are eligible for this decision.

The authoritative aggregate command is recorded in
`docs/evidence/phase1-final/results.json` once the running acceptance completes.
That report captures the source/configuration SHA-256 map, environment, seed 17,
every invoked command, exit status and raw logs. Ledger, recovery and runtime
traces are in its subdirectories. JUnit is the authoritative Python result.
Legacy ledger trace metadata constructs an `unittest` display command even when
pytest hosts the suite; the aggregate's actual invocation takes precedence.

The fresh-checkout gate must separately archive the committed candidate, install
locked dependencies, create independent credentials and volumes, start all
services, verify deployed source and process boundaries, and pass all browser
workflows. No development credentials, node_modules or volumes may stand in for
that gate. Its evidence belongs in `docs/evidence/fresh-checkout/`.

The supplied M0 reference checks remain separate design evidence. A passing fake
provider proves only its declared synthetic profile: it does not qualify Resend,
live idempotency, delivery, or a general exactly-once guarantee. Full production
release, B07–B14, OIDC, live connector conformance, PITR/failover, operator pilot
and performance decisions remain pending in their assigned phases.

Final result table, E01/E03/M1 E04 decisions and G01–G10 status will be filled from
completed evidence, not inferred from the presence of test source.
