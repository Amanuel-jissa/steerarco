# Critical consistency review

This review was performed during authoring. It is not an independent production security assessment.

| Issue examined | Resolution in this handoff | Remaining evidence |
|---|---|---|
| Inherited integer JSON and Python/JavaScript disagreement | Decimal-string counters; checked uint63/int64; six cross-runtime hash vectors | Full parser/JCS library and browser qualification E04 |
| Approval created before stable operation identity | Allocate immutable operation first; exact review binds operation/request/content/config/revisions | Real API/DB tamper and race tests |
| Replanning creates a fresh identity for the same send | Stable root effect slot, active generation and shared root ledger | PostgreSQL uniqueness/procedure tests E01 |
| Send hold mixed with per-attempt request bytes | One logical send hold; each durable attempt spends its own attempt/body-byte quantities | Real concurrency and crash tests |
| Restoration reserves the same capacity twice | Obligation keeps original hold; consumed-by link transfers usage without another reservation | E01/E03 |
| Multiple health conditions forced into a single state | Lifecycle/outcome plus a set of health flags | Authoritative projector and UI tests |
| Reconciliation changes a send's immutable request | Separate OBSERVATION operation with target correlation ID and its own charges | Adapter/API implementation tests |
| Lost provider response treated as retryable failure | Unknown retains hold; no automatic replay in conservative profile | Resend conformance E02; delayed-request assumptions remain unresolved |
| Pinned resources reactivated while an old janitor can still delete them | DELETING is irreversible; recovered bytes use a new generation | Controlled-store/KMS races E03 |
| General reverse restores overwrite a newer version or break chained heads | One unresolved obligation per document; exact expected-head CAS | Human-edit and partial recovery tests E03 |
| Evidence digest lacks a declared finite object universe | Typed EvidenceManifest plus DomainManifest and writer categories | Independent semantic/type/reference checks |
| UI controls lack complete command contracts | Explicit endpoint schemas for review, layout, step, export, renewal, compensation and admin | Full browser/API permission tests |
| JSON.stringify reorders numeric-looking object keys | Reference JS serializer emits lexicographically sorted key/value strings directly | Six vectors passed; full strict parsing still required |
| A syntax-valid DDL file mistaken for a working safety kernel | DDL explicitly structural; default-deny RLS; command/transition procedures unimplemented | Real PG install/upgrade/role/lock tests E01/E06 |
| Missing Planetarium appendices cited as reviewed | Inventory limits references to the supplied nine-page excerpt | No universal equivalence claim |
| Reference tests mistaken for all required acceptance cases | Actual local results separate from 40 normative REQUIRED_NOT_RUN cases | Production gates remain open |

The highest risks are still external ambiguity and delayed requests, transaction/role correctness, snapshot/key survival, and correspondence between reviewed bytes and dispatched bytes. Experiments E01-E04 must decide those capabilities before the candidate is finalized. Current official documentation supports feature declarations; it does not establish deployed behavior.
