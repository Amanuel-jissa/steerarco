# Shared status and revision-aware review

Requirements: REQ-27, REQ-28, C1, C3, C4 and C6. Every customer client uses
the server-built JobView. Execution, acceptance, observation freshness,
financial processing, bank posting, email delivery, goal and closed disposition
remain separate, including when a late receipt arrives after conservative closure.

Migration 034 builds that projection under the existing root and money locks.
Its revision is stable when state is unchanged and shared between callers.
Current roles, scope, Stop, deadlines, payment freshness, workflow compatibility,
remaining observations, and logical and financial capacity determine each
caller's allowed actions and denial reasons. Read-only viewers receive inspection
only. Capacity checks are shared with reservation and charging, preserving
idempotent reservation replay. Projection does not create execution authority.

Protected approval requires the displayed revision, exact bundle digest and
challenge in one transaction. A stale view is refused; receipt replay returns
current status. The approval lock order matches the existing command's deduplication
lock order. Ordinary API and broker roles cannot approve.

The generated closed JSON Schema and TypeScript types cover the complete JobView,
approval and errors. Python and browser validation use decimal-string quantities,
checked uint63 bounds, UUIDs, dates and unknown-field rejection. Five executable
fixtures come from actual PostgreSQL states, including an unknown notice closed
conservatively and its later accepted receipt.

Validation: the complete integration suite passed 349 cases and the unit suite
passed 871 cases. A subsequent read-only-viewer restriction and regression passed
65 targeted integration cases. Source hashes distinguish those runs. The actual
TypeScript validator passed 46 assertions on five PostgreSQL views; generation
check and the client production build passed. Exact commands and evidence hashes
are in `job-view-results.json`. HTTP journeys and UI are the next checkpoint;
external qualification and production remain separate gates.
