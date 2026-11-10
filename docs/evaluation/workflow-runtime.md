# Published workflow execution

Requirements: C1–C7, REQ-10, REQ-11, REQ-12, REQ-17, REQ-18, REQ-19,
REQ-24 and the basic-editor clarification. Shared client contracts and browser
journeys remain a following checkpoint.

Migration 032 binds a job to an immutable `published:<digest>` version. Its case
and reviewed template remain the independent C2 reference. Publication alone
does not grant execution permission: an owner configures the installed compiler
and registry, confirms the job, and approves the exact bundle. The real final
admission also checks current authority, accounting, business identity, versions,
and the durable workflow cursor. A direct broker request cannot skip a guard or
approval barrier. Python independently revalidates the concrete selected segment
and stored exact request bytes before asking PostgreSQL for admission.

Each step derives its branch from confirmed inputs or durable effect facts. A
caller cannot supply an outcome or jump target. Expected revisions serialize
workers; replayed step receipts report current state without advancing it.
Independent workers compete for the same C3 right. A replayed final-admission
receipt has no permit. A lost commit reply has no permit, leaves a committed
right consumed, and resumes at observation of the original operation. Neither
the cursor nor a queue message is a dispatch capability.

Initial payment inspection and refund observation have short, durable read
admissions; no provider call spans a transaction. Replayed read admissions never
repeat the read. An abandoned initial read remains pending for its 30-second
lease, then becomes unknown. Observation resumes only at the immutable reviewed
read node. Reads have per-node and whole-program bounds, also checked against
the independently compiled maximum costs and the existing scope/tenant budgets.
Unused branches cannot increase that compiled path allowance. Request
verification reads retain C7's pinned prior verifier.

The interpreter stops for human approval/reservation and at explicit pause
terminals. An amount guard can reject an already reserved job: only unstarted
holds are released; identity and historical facts remain. Successful graph
completion requires observed issuance and, where required, notice acceptance.
A later failure creates an incident without rewriting completion history or
creating another provider call. Workflow revocation or incompatible installation
blocks unstarted effects; bounded reconciliation of a consumed operation remains
available through its pinned verifier.

The executable structural variation inserts `policy.amount_at_most` between
inspection and preparation. The same published program allows USD 50 when its
reviewed limit is 6000 minor units and rejects it when the limit is 1000. Both
cases use the existing block implementation, real PostgreSQL service roles,
encrypted exact payloads, and independent SQLite provider counters.

Changed implementation: migration 032; bundle preparation/admission; published
workflow interpreter; catalog configuration; protected authority routing; exact
bundle schema; and the server status projection. Fifteen new integration cases
cover compositions, the structural variation, direct admission bypass, replay,
lost commit reply, concurrent workers, bounded reads, revocation, upgrades,
authority roles, step conflicts, incomplete reads, and branch-cost bounds.

Validation: **149 integration cases and 865 unit cases passed**. Exact commands,
environment, source hashes and JUnit hashes are in `workflow-runtime-results.json`.
Browser acceptance, external provider qualification, restore rehearsal and
production acceptance are not claimed by this checkpoint.
