# Phase 1 implementation decisions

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
