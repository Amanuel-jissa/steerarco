# Requirement acceptance matrix

Tested implementation: `3dfc5373f22584e69106df8f2966b4fb2102e3f5`. See `requirements.json` for case-level links and profile-specific states.

PASS applies to the stated simulator scope. External test qualification remains blocked; production and later modes retain separate gates.

| ID | Requirement | State | Observed scope / remaining gate |
| --- | --- | --- | --- |
| REQ-01 | Complement and compatibility | PASS | Legacy regressions and simulator compatibility pass; future/production guarantees remain separately gated. |
| REQ-02 | Finite product boundary | PARTIAL_PASS | Complete simulator product passes; authorized external test qualification remains blocked. |
| REQ-03 | Honest capability manifest | PASS | Capability states, source discrepancy, measured evidence and profile exclusions are explicitly recorded. |
| REQ-04 | Separation of authority and execution | PASS | Independent authority origin/session and SQL role guard all authority creation/widening; broker/API bypasses are refused. |
| REQ-05 | Roles are checked, not inferred | PASS | Current human/agent membership, separate author/publisher/approver roles and explicit per-job delegation are enforced. |
| REQ-06 | Approval modes remain distinct | PASS | Bounded R and exact E remain distinct; no evaluation route enables P/G or promotes an observation into authority. |
| REQ-07 | Approval binding and revisions | PASS | Exact bundle/request/config/profile/entitlement/revision binding and stale approval refusal pass. |
| REQ-08 | Durable business identity | PASS | Canonical cross-root entitlement, immutable intent/operation identity, scoped evidence and tombstones pass. |
| REQ-09 | A no-effect outcome does not silently replenish intent | PASS | No-effect, closure, cleanup and replay cannot replenish the consumed entitlement or invocation. |
| REQ-10 | Restricted program, not arbitrary code | PASS | Restricted typed finite programs and guided template composition pass; arbitrary code/URLs and effect cycles are refused. |
| REQ-11 | Compile and runtime checks | PASS | Static compiler, independent validator and concrete runtime segment checks gate actual final admission. |
| REQ-12 | Publication and change | PASS | Draft CAS, simulation, authority diff, independent publication, immutable versions and separate layout pass. |
| REQ-13 | Trust is not permission | PASS | Trusted predicates, provenance/sensitivity and independently confirmed obligations cannot be supplied by model/agent content. |
| REQ-14 | Checked quantities and currency | PASS | Checked decimal-string quantities, supported currency exponents, bounded fees, overflow/currency/FX refusal pass. |
| REQ-15 | Atomic accounting | PASS | Real PostgreSQL serializes atomic leaf/ancestor/tenant logical and financial reservations with independent connections. |
| REQ-16 | Financial processing is separate from record creation | PASS | Refund creation, issuance, bank posting and retained exposure are distinct; late failure creates an incident. |
| REQ-17 | Reference journey | PASS | Both refund-only and exact-notification compositions plus customer-authored structure pass real browser/runtime journeys. |
| REQ-18 | Explicit transitions | PASS | Versioned transitions, one-use admission permit, unknown/partial/closure projections and durable cursor pass. |
| REQ-19 | No network transaction and no queue authority | PASS | No transaction spans provider transport; queue/replayed receipts cannot confer authority. Independent production journal is a later gate. |
| REQ-20 | Restore fencing | PASS | C8 supervised restore rehearsal passes with writes permanently fenced; independent production reconstruction is not claimed. |
| REQ-21 | Qualified capability, not provider optimism | PARTIAL_PASS | Simulator adapter/verifier compatibility passes. External candidates remain unqualified and cannot activate product execution. |
| REQ-22 | Replay is an explicit capability | PARTIAL_PASS | Initial profile permits one primary physical call; ambiguous commit/replay sends nothing. Qualified mutation replay stays disabled. |
| REQ-23 | Webhooks are evidence ingress | PARTIAL_PASS | Authenticated/deduplicated loopback event ingress passes offline/PG tests; actual provider delivery qualification is NOT_RUN. |
| REQ-24 | Executable evidence policy | PARTIAL_PASS | Complete source-time predicates and bounded pinned reconciliation pass in simulator; external evidence policy needs designated-provider conformance. |
| REQ-25 | Stop has defined scope | PASS | Job/account/tenant Stop, races and independent authority release pass through SQL/API/browser. |
| REQ-26 | Closure is not factual resolution | PASS | Owner closure remains distinct from factual resolution and retains unknown cross-window liability and original identity. |
| REQ-27 | JobView is computed once on the server | PASS | One current server-built JobView drives HTTP/MCP/SDK/UI with distinct axes and caller-specific allowed actions. |
| REQ-28 | Versioned commands | PASS | Closed generated Python/TypeScript/HTTP contracts, revisions, status-only receipts, packaged pairing and MCP routing pass. |
| REQ-29 | Complete operator application | PASS | Eight operator views, guided authoring, exact review, role separation and normal recovery journeys pass in Chromium. |
| REQ-30 | Supported operations | PASS | Pinned local setup, immutable compatibility, retention/tombstones and C8 operations pass. Distributed production controls remain outside this profile. |
| REQ-31 | Rule enablement is a separate decision | NOT_REQUIRED | Autonomous P rules are not enabled in this evaluation. Exact human E stays usable; separate qualification and opt-in are required. |
| REQ-32 | Completion is observable | PARTIAL_PASS | Observed case mapping, exact commands, commit/source hashes and reports are delivered. External qualification and customer measurements remain explicitly unrun. |

All eight C decisions are adopted from the controlling build prompt and implemented/tested in their evaluation scope. C8 remains a supervised, permanently fenced restore substitute. The absent Companion v0.2 register is not claimed as reviewed.

Basic editor: PASS — typed structural variation, validation, simulation, authority diff, independent publication and layout separation. LLM drafting and a general code canvas are excluded.
