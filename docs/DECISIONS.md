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

## Approved domain and agent extension — 2026-10-04

The user explicitly authorized expanding the invoice-only release scope. The
original Phase 1/Apple Silicon acceptance remains historical evidence for its
recorded source and environment. The current specification is the v1.2 Markdown
source, especially section 49; its bundled PDF remains the historical authoring
snapshot until rebuilt and verified. This decision does not waive production,
OIDC, live connector, disaster, operator or performance gates.

| Decision | Rationale and boundary |
| --- | --- |
| Preserve the accepted kernel and applied migrations | Extend with additive migration 014 and package adapters. Never rewrite approved historical bytes or migration receipts; original root/ancestor ledger and conditional recovery stay authoritative. |
| Separate proposal envelope from root authority | `steerarco.task_envelope/1` identifies an immutable package reference and versioned payload. An authenticated human binds its digest to an existing confirmed root/contract; an agent proposal alone grants no permission or budget. |
| Owner/admin-approved immutable packages | Package name/version/digest, action/type/constraint/evidence declarations and implementation references are durable. Human owner/admin installation, permission changes and quarantine are distinct from agent proposal rights. Runtime references resolve deployed allowlisted code. |
| Invoice and controlled report are domain implementations | Move invoice data/templates/render/validation into its package; report preparation/update uses controlled document recovery. Domain differences must not require new core authority/ledger/scheduler/validator algorithms. |
| Import a bounded typed STRIPS subset | Compile anchored objects and approved actions into existing typed IR; independently validate concrete segments. PDDL initial facts and model effects are predictions and cannot establish current authority or observations. Unsupported features fail closed. |
| Portable clients and real LLM integration | Provider-neutral proposals/observations/status use a common API; Python tool-use loop and independent JavaScript client exercise the same interface. Scripted tests establish local protocol behavior; they never count as live LLM runs. |
| Explicit model/disclosure boundary | Model admission uses the same root/ancestor accounting and durable request identity. The credential-bearing model bridge is separate from the agent. External unmanaged credentials/network are outside the claimed mediation boundary. |
| Capability-specific evidence | Record code implementation, local tests, deployed boundary checks and live model/tool qualification separately. Missing live credentials or authorized infrastructure remains NOT_RUN. |

D01–D06 remain unresolved where their original evidence is missing. Controlled
report restoration is conditional on the expected head and protected dependency
closure. No adapter gains a generic rollback or exactly-once promise through
package installation. Current results and next actions belong in
`AGENT_EXTENSIBILITY_HANDOFF.md` and `BUILD_PROGRESS.md`.
