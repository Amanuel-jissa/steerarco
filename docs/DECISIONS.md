# Phase 1 implementation decisions

## Preserved migration history during local upgrade

The first running verification stack applied `009_fixed_execution.sql` with SHA-256
`29fe646311f18dfe1a146048bd1345eddad8b661986e1a3c5706b87f2f8fce87`.
A concurrent guard correction changed the checkpoint copy to
`326e57431e838dfb5ff2ec32c581ddb66795854fbabd0e707b0c740adb8651c5` before the
next upgrade. The initializer's checksum comparison detected the mismatch before
applying newer migrations. The repository's 009 was restored byte-for-byte from
the deployed image; no database receipt or durable state was rewritten.

`013_validation_ready_guard.sql` reapplies the corrected kernel function as an
additive migration. Approval retains `WAITING_REVIEW`; only concrete native
validation can advance a proposed operation through `READY` and `AUTHORIZING`.
The replacement preserves the cancellation choices already added in 011 (which
also contains the guard correction) and explicitly retains `pg_temp` last from
012. Startup requires 013. Fresh installs and upgrades therefore reach the same
function definition while preserving the recorded history of the running stack.

These decisions apply only to the synthetic local M1 environment. Normative
v1.1 behavior and the authority/connector/release invariants are unchanged.

| Decision | Rationale and boundary |
| --- | --- |
| Preserve extracted handoff in place | All 47 original entries matched before edits. No archive or research originals were supplied; Git baseline preserves the exact handoff. |
| Add contract definitions conservatively | Prompt 1 explicitly authorizes Attempt, BudgetScope and descriptive TransitionDeclaration. See `CONTRACT_GAPS.md`, written before dependent implementation. |
| Local fixture identity requires separate operator bootstrap | Agent credentials must not obtain human approval authority. Setup generates an operator-only secret for browser session bootstrap; the agent/worker do not receive it. This is not production OIDC; non-fixture startup remains disabled. |
| Fake provider uses a separate durable effect ledger | Independent privileged test introspection can prove lost-response/replay behavior without letting the kernel assume it can observe a live provider's hidden state. It provides no Resend qualification. |
| Use real PostgreSQL 18 for implementation tests | Python reference/pickle state cannot establish transaction, process restart, RLS or lock behavior. |
| Fixed curated invoice bytes and route | The minimal M1 exercises the same immutable request and IR shown in review. General catalog import, full rendering pipeline and alternative-route search remain B07–B12. |
| Retain original manifest as provenance | Code/schema changes deliberately no longer match the original authoring manifest. Baseline verification is reproduced from `1ca1641`; implementation evidence records its own commit/configuration digests. |

Outstanding release decisions D01–D06 from specification section 45 remain
pending in their responsible phases: live replay timing/qualification, broader
provider credentials, real import completeness/freshness, deployed KMS/storage
choice, measured capacity, and customer recovery retention defaults. Local test
implementation does not decide these on behalf of a release owner.

No live connector, real recipient, deployment or production release is enabled
by this phase. Missing required Phase 1 evidence blocks M1 acceptance itself.
