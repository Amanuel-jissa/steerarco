# Immutable publication and independent review

Requirements: C4, REQ-05, REQ-07, REQ-12 and basic authoring.

Migration 031 stores mutable author drafts separately from immutable compiled
versions. Saving uses expected revisions and durable command identity. The SQL
authority login and a current author capability are required to write a draft.
Publishing requires a current publisher capability and a different human from
the draft's author, even when that author holds both capabilities. Authoring and
publication grant no job-approver capability and create no execution operations.

The protected service recompiles and independently validates the saved draft
before publication. Clients submit its expected revision and exact semantic
digest; they cannot supply a successful compilation/validation report. SQL checks
the draft, compiled program, semantic digest, validation identity and independent
template obligations before recording the version. The version pins the compiler
and registry digests. Later edits cannot mutate that publication.

Layout has its own revision and storage. It changes neither executable meaning
nor mandatory review fields. A draft retains its known previous publication as
the authority-diff baseline; clearing a client field cannot hide that lineage.
The diff identifies added/removed nodes, changed wiring/configuration, budget
increases and removed effect/terminal obligations. The job-level C2 reference
remains the independently confirmed case/template.

Revocation is an audited narrowing command available to the entitled API caller.
It is idempotent and immutable; publishing the same digest cannot re-enable it.
Current role revocation prevents use of an earlier cached validation report.
All catalog records are tenant scoped, including draft and digest lookups.

Protected routes are `/authority/workflow/draft`, `/validate`, `/publish` and
`/layout`. The following runtime checkpoint connects published versions and
revocation to the actual admission cursor; this checkpoint does not claim that
custom published programs can yet execute. Browser editing and complete operator
journeys remain pending.

Changed files: migration 031; `workflow_catalog.py`; protected authority routing;
the compiler's richer authority diff; and publication SQL-role/concurrency tests.
`publication-results.json` contains exact commands, source hashes and results.
No external identity, payment or email provider was contacted.
