# SteerArco
## First production release: engineering specification

**PLAN. SEE. CONTROL. RECOVER.**

A finite-task execution kernel for AI work within confirmed boundaries.

**Version 1.3 connected extension | 4 October 2026 | Architecture and implementation handoff**

The approved domain/agent extension in section 49 and connected-service/onboarding extension in section 50 update the original invoice-only scope. Existing numbered requirements and governance invariants retain their meaning. Historical authoring and Phase 1 evidence remains historical; current implementation and qualification status is recorded in `docs/AGENT_EXTENSIBILITY_HANDOFF.md` and `docs/LIVE_INTEGRATION_HANDOFF.md`. This Markdown is current; the accompanying PDF is the historical v1.1 authoring snapshot until explicitly rebuilt and verified.

Prepared for engineers building finite governed workflows across approved business domains and agent clients, with the client-invoice workflow retained as the compatibility baseline. This specification retains the supplied architecture's intent, shared root limits, exact authority, uncertain-outcome handling and protected recovery. It resolves implementation ambiguities and provides executable contract fixtures.

**Release promise.** Select a permitted route, show the same route the server executes, mediate every supported sensitive read and effect, preserve limits across delegation and replanning, and restore supported document modifications when the recorded conditions still hold.

**Status.** This is a design candidate, not a production certification. MUST statements define required behavior. PROPOSED marks unmeasured operating targets. Experiments E01-E08 must resolve the named high-risk assumptions before release approval. The companion validation report states exactly which artifact checks were run.

**Handoff contents.** Navigable PDF; this editable Markdown source; JSON Schema contracts and examples; OpenAPI command contract; PostgreSQL structural DDL; requirement and fault-case catalogs; a deterministic reference provider and runnable semantic smoke tests; annotated UI layouts and a source inventory.

**Read first.** Sections 1-4 establish scope and corrections. Sections 9-13 define representation and planning. Sections 20-30 contain the safety-critical protocols. Sections 40-48 define traces, release evidence and implementation order.

An accepted email is not proof of delivery. A local transaction is not an external transaction. A recovery obligation is not a promise to overwrite a newer human edit.

<!-- page -->
# Navigation and contract precedence

<!-- contents -->

The PDF outline and this contents page link to the numbered design sections. Source references [D1]-[D4] identify supplied PDFs by physical PDF page. References [W1]-[W14] identify official online material checked on 1 October 2026 UTC / 2 October in Addis Ababa.

**Precedence.** The normative behavior in this document governs the candidate. Strict schemas govern wire shapes; the requirement catalog maps behavior to tests. PostgreSQL DDL is a structural starting migration, not the entire authorization implementation. Pseudocode and the reference harness illustrate mechanisms; they must not be deployed as the broker. If two deliverables disagree, stop implementation of that path, record a defect and amend all affected artifacts together. Never resolve ambiguity by granting more authority.

**Evidence classes.** RESEARCH = a finding or mechanism in a cited paper. PROPOSAL = a SteerArco design choice. ASSUMPTION = a condition outside what the kernel establishes. EXPERIMENT = a property needing empirical validation. Unless explicitly attributed, architecture and numerical limits below are proposals.

**Requirement levels.** P0 requirements are mandatory for the production release and for any pilot path that touches real customer data or providers. PILOT requirements establish customer and integration evidence. LATER items are excluded from first release; prototypes of them must not expand production claims.

**Implementation order.** The ordered backlog is the final section. Begin with the local deterministic milestone and real PostgreSQL ledger experiments, then integrate the controlled store, exact review and qualified email adapter. Implement search after the fixed workflow is demonstrably correct.

<!-- page -->
# 1. Product scope and release levels

**R01 / P0.** A root task has a finite, confirmed goal and resource envelope. A run comprises bounded execution segments separated by observations or human decisions. Bounded replanning may select another permitted route; it never creates budget or authority. A task deadline and explicit continuation limit prevent an endless repair loop.

| Level | Required deliverable | Boundary |
|---|---|---|
| P0 kernel | Typed IR; reviewed packages; reference semantics; independent validator; durable scheduler; exact review; root/child ledger; mediation; history; cancellation; recovery | Reviewed finite actions only |
| P0 domain interface | Approved immutable packages, generic task envelopes, versioned domain payloads, bounded PDDL input and registered execution contracts | No package or imported initial fact grants authority |
| P0 demonstration domains | Invoice catalog/projection/render/review/send and controlled internal report preparation/update through the common governed interface | Invoice mail retains one selected client/To mailbox and empty CC/BCC; report recovery is conditional |
| P0 agent interface | Provider-neutral proposals, permitted observations, bounded continuation, exact review waits and durable outcome status | Agent reasoning is untrusted; every concrete execution segment is validated and authorized |
| P0 operations | OIDC sessions; tenant isolation; per-connector secrets; outbox; backup/restore; incident switches; retention and dependency-aware cleanup | One region, one authoritative PostgreSQL writer |
| PILOT | Approved test sender; explicit customer onboarding; shadow imports; conformance evidence; fixed-template comparison; measured workload | Small tenant cohort and provider quotas, without relaxing P0 gates |
| LATER | External document restores; general graphical authoring; HTML mail; unattended sending; continuous unbounded agents; unregistered arbitrary tools | Separate models, threat review and acceptance suites |

**Initial connectors.** A local versioned invoice catalog, a SteerArco-controlled document store shared by approved domains, and the planned Resend HTTP email adapter. New tools require an approved versioned implementation contract and capability-specific qualification. Imported catalog data is authoritative only for its declared local scope. No Gmail, Microsoft Graph, desktop automation, payment connector or arbitrary browser permission is implied.

**Supported modification.** A task may update an existing controlled private draft using expected-head comparison, verified original bytes and a recovery obligation. Immutable artifact creation uses storage quota; it does not count as a mutable write. Multi-document recovery is supported for distinct targets. First release forbids more than one unresolved task recovery obligation per document, avoiding ambiguous chained restoration.

**Finite limits, proposed defaults.** At most 64 planning objects, 2,000 grounded actions, 32 nodes per searched segment, 128 execution nodes per root, 8 observation/replan continuations, 16 delegated leaves, delegation depth 4. Hitting a limit blocks or requests a reviewed amendment; it never bypasses a rule. Retries and reconciliation are separately bounded and metered.

The product is useful when companies can complete real invoice tasks with fewer unnecessary reads and clear operational evidence. PDDL and LabVIEW are engineering inspirations, not evidence of commercial novelty or willingness to pay. [D1 §§1, 20, PDF pp.3-4, 40-41]

<!-- page -->
# 2. Success, freshness and unresolved work

**R02 / P0.** Store task outcome, provider acceptance, delivery and recovery health independently. A single green “done” state is insufficient.

| Dimension | Authoritative meaning | User wording |
|---|---|---|
| Goal | Verified receipt binds the selected invoice, exact approved message, sender, To mailbox and operation | “Provider accepted this invoice” |
| Delivery | Verified provider observation that the destination mail server accepted the mail | “Delivered to mail server”; never “read by client” |
| Freshness | Snapshot mode, or selected local current-approved invoice at the initial dispatch commit, with bounded sync age | Show source, revision, observed/synced time and selection checkpoint |
| Recovery | Each obligation is restored, no-write, successful-write closed, explicitly retained, conflicted, expired or abandoned | Always show unresolved count and retained capacity |
| Completion | Goal is true, no unknown operations, all mandatory nodes terminal, and no unresolved obligation except explicitly acknowledged retention | Separate clean completion from exceptions |

Run lifecycle: DRAFT, CONFIRMED, RUNNING, PAUSED_REVIEW, PAUSED_EVIDENCE, STOP_REQUESTED, QUIESCENT. Outcome: UNDECIDED, SUCCEEDED, FAILED, CANCELLED. Health flags: UNCERTAIN_EFFECT, RECOVERY_PENDING, RECOVERY_CONFLICT, RETAINED_OBLIGATIONS, ABANDONED_RECOVERY. The empty flag set displays CLEAN; several flags may coexist. These orthogonal fields prevent a cancelled run from hiding an unknown send. QUIESCENT means the scheduler has no new forward work; reconciliation may still update evidence.

**Clean success** requires SUCCEEDED + CLEAN. With a goal receipt and owner-retained obligations, use SUCCEEDED + RETAINED_OBLIGATIONS, keep pins/holds, and suppress clean-success metrics. Explicit abandonment is a resolution decision, never evidence of successful restoration. Delivery failure changes delivery health and follow-up recommendations; an accepted logical send stays spent. A correction email needs a new approved task or amendment and its own send allowance.

**Freshness modes.** SNAPSHOT binds an exact invoice revision and declared import scope. LOCAL_CURRENT_AT_COMMIT also requires the selected pointer and catalog revision to match under lock, complete local scope, and `db_now - synced_at <= max_sync_age`. Default max age is 60 seconds, configurable and explicitly confirmed. An old manual import usually requires snapshot wording. Re-reading the local row must not reset upstream sync time.

The at-commit claim is historical; later catalog changes do not negate a real receipt. Every effect-capable retry rechecks current restrictions and source binding; if the pointer changed, reconcile without resending. This conservative retry rule avoids a possible first send of obsolete data. A contract promising latest in an external accounting system is unsupported without a connector that can establish that property. [D1 §§4.2, 13.1; W3]

<!-- page -->
# 3. Source inventory and research boundaries

All four supplied files were accessible locally and text-extractable. Relevant diagrams and sections informed the design. Full SHA-256 values and reading scope are in `sources/inventory.json`.

| ID / supplied file | Extent and reading scope | Material limitation |
|---|---|---|
| D1 SteerArco_Engineering_Specification(2).pdf | 58 pages, v1.0 dated 30 Sep 2026; complete architectural and contract audit | Refers to an earlier six-page concept that is not attached here |
| D2 LabVIEWm-2(1).pdf | 349 pages; April 2003 User Manual, 320999E-01. Deep reading: ch.2, relevant ch.5-11, typed references in ch.17 | Historical design reference; not current NI API documentation |
| D3 pp1(1).pdf | Nine-page Planetarium excerpt; all supplied pages read, especially §§3-5 and Limitations | Proof and dataset appendices referenced by the paper are absent; do not claim they were supplied or audited |
| D4 Tan-xuan-SM-EECS-2022-thesis(1).pdf | 102 pages; Tan Zhi-Xuan, MIT, Feb 2022. Detailed reading of ch.2-5 and relevant ch.6 evaluation/uncertainty | Research prototype and historical performance; not a tested SteerArco implementation |

**RESEARCH.** Planetarium distinguishes parseability, solvability and semantic correctness of text-to-PDDL translation. Its reported GPT-4o zero-shot figures are historical benchmark results: 96.1%, 94.4% and 24.8%, respectively. Its supported domains and STRIPS restriction prevent treating its equivalence checker as a universal verifier. SteerArco adopts anchored identity and intent confirmation, not those scores as expected product performance. [D3 abstract; §§3-5, PDF pp.1, 3-8; Limitations p.9]

**RESEARCH.** PDDL.jl separates domain interfaces from interpreted, abstract and compiled implementations. Its effect interpreter accumulates a pre-state difference; regression reasons about pre-images. These mechanisms motivate a pure semantic API and differential testing. Regression is not an inverse external API. Historical compilation results motivate measurement, not a latency promise. [D4 §§2.2-2.3, 3.3, 3.5, 5.1-5.3, PDF pp.23-30, 44-48, 65-70]

**Unavailable evidence.** No implementation repository, customer traces, credentials, live provider test account, production environment, or prior six-page concept was supplied. No external sending occurred. PostgreSQL binaries were unavailable in this authoring environment; real database concurrency and recovery remain release experiments. The full Planetarium appendices were not needed to specify the kernel and are not represented as reviewed.

**Attribution rule.** All kernel guarantees below are conditional design obligations. Research supports individual methods; no supplied paper proves this platform secure, novel, faster, or commercially viable.

<!-- page -->
# 4. Critical audit of the inherited architecture

The following changes refine D1; they do not remove its core invariants.

| Issue in D1 | Required resolution in this candidate |
|---|---|
| JSON examples use numeric 64-bit quantities (pp.42-45) | Canonical decimal strings at every Python/JS boundary; bigint in PostgreSQL; forbid float coercion |
| Approval identity and operation creation order are not fully pinned (pp.43-48, 53) | Allocate effect slot and immutable operation before review. Approval binds that operation, exact manifest and request digest |
| Per-operation byte holds and per-attempt egress charging can overlap (pp.19, 54-55) | Logical holds belong to operation/obligation; attempt and request-byte charges belong to each durable attempt, including retries |
| Cleanup lock order can invert root/obligation order (pp.30, 56) | One ranked lock order; janitor locks only dependency resources and never goes backwards to roots |
| DELETING resource could return to LIVE (p.24) | Deletion fence is irreversible after scheduling. Recovered bytes use a new storage generation; delayed janitor cannot erase it |
| Reverse-order restores on the same target do not preserve expected version IDs (p.25) | One unresolved task obligation per target in v1; distinct-document recovery DAG only |
| General “success with retained obligations” is easy to misread (p.10) | Separate outcome and recovery health; acknowledged retention keeps holds and prevents CLEAN |
| Profile A suggests reliable lookup without specifying missing-ID behavior (p.22) | Capability matrix distinguishes key replay from ID lookup; no assumed lookup by idempotency key |
| Late worker and retention-window race left implicit (pp.22-23) | No external fencing guarantee; ambiguous replay disabled unless adapter timing assumptions and conformance are accepted |
| Node identity alone can change on replanning (pp.18, 31) | Stable root effect slot plus operation identity; duplicate proposals cannot create another logical send |
| Figure/layout state mixed with execution fields (p.18) | Immutable semantic plan separate from layout and durable run records |
| PDDL appendix references exceed supplied excerpt (pp.5,58) | Cite D3 physical pp.1-9 only and name the missing appendices |

**Keep.** Explicit intent confirmation; no planner-created approval facts; exact operation binding; deny precedence; root limits shared across children; current gates at dispatch; uncertainty holds; conditional restore; protected dependencies; independent native validation.

**Reduce complexity.** Use one modular Python repository, PostgreSQL transactions and an outbox. Keep the broker and renderer permission-isolated. Defer distributed consensus services, full event sourcing, arbitrary Python-to-graph reconstruction, general temporal planning, Julia integration, novel heuristics, and a free-form visual programming editor. A reviewed template is a legitimate first executable route.

**Review result.** The specification is implementable in stages, but its production claims remain contingent on adapter qualification, PostgreSQL protocol tests, secure deployment and customer evaluation. No page count can substitute for those gates.

<!-- page -->
# 5. LabVIEW concepts adopted: execution meaning

The mapping is conceptual, not a reproduction of NI software. References give printed manual pages followed by physical PDF pages.

| LabVIEW concept / source | SteerArco mechanism | Deliberate restriction |
|---|---|---|
| Front-panel controls and indicators: ch.2, 2-2 to 2-3 / PDF 28-29 | Controls issue authenticated commands; indicators read revisioned server state | Editing a displayed value cannot mutate authority locally |
| Nodes, terminals and one-source wires: ch.2, 2-3 to 2-5 / PDF 29-31 | Typed ports, immutable value references, exactly one producer per input | Fan-out copies references, never consumable permission |
| Dataflow readiness: ch.5, 5-25 to 5-27 / PDF 95-97 | Scheduler waits for data and explicit control dependencies | Inputs alone are insufficient: guards, approvals and live ledger gates also apply |
| Screen position does not define ordering: ch.5, 5-26 to 5-29 / PDF 96-99 | Semantic edges determine order; layout is independently editable | A dragged node cannot make a send occur earlier |
| Explicit sequencing where data dependency is absent: ch.5 / PDF 96-97; ch.8 / PDF 144-145 | CONTROL edges for prepare-before-write and review-before-send | Do not serialize independent pure computation just for visual neatness |
| Strict units: ch.5, 5-23 to 5-25 / PDF 93-95 | SendCount, WriteCount, RequestBytes, MoneyMinor(currency) are distinct types | No automatic numeric coercion across budget dimensions |
| Polymorphic functions: ch.5, 5-16 to 5-18 / PDF 86-88 | Compile-time selection of a reviewed, digested implementation | No runtime adapter swap after approval |

**Practical consequence.** An InvoiceProjection port cannot be wired to a MailManifest port just because both serialize as JSON. A ResourceRef for client A cannot flow into a client-B action. Nominal types include tenant/client constraints and schema digests, not only JSON primitive shape. Port compatibility is checked by the server compiler and validator.

**Authority edge.** A purple/dashed authority dependency in the graph means “this node requires an approval record matching this operation.” The edge carries a reference. Duplicating the node or wire does not duplicate the approved send count. Every actual attempt returns to the same authority service and root ledger.

**Unknown input.** A read node may establish new evidence, but its unknown result cannot be assumed to be favorable. The downstream graph remains conditional. On completion, bind the returned immutable value, compile a concrete continuation, validate it and run current gates. This extends dataflow with explicit trust and observation boundaries.

<!-- page -->
# 6. LabVIEW concepts adopted: review and diagnostics

| Source concept | Implementation contract | Why the adaptation matters |
|---|---|---|
| Required connector terminals: ch.7, 7-6 to 7-8 / PDF 119-121 | Every safety input is required; optional values have explicit schema defaults | LabVIEW's historical default of recommended inputs must not become an implicit approval |
| SubVIs and hierarchy: ch.7 / PDF 117-124 | Reviewed sub-workflow package with a typed interface and digest; inline-expand to finite IR with ancestry | Nested calls retain one root ledger and cannot create roots |
| Clusters: ch.10, 10-14 to 10-15 / PDF 174-175 | Named immutable records for ArtifactRef, EvidenceRef and OperationResult | Prefer field names over positional same-type values that could be swapped |
| Broken run indicator: ch.6, 6-2 to 6-4 / PDF 101-103 | Invalid graph has structured diagnostics; server refuses start | Disabled UI button is only a reflection of server behavior |
| Execution highlighting, probes and breakpoints: ch.6 / PDF 104-107 | Highlight committed node states; ACL-checked evidence probe; pause future scheduling | Replay/probe never invokes a provider; pause cannot retract an in-flight send |
| Error clusters: ch.6, 6-12 to 6-14 / PDF 111-113 | Typed result with outcome certainty, reason, source and evidence refs | UNKNOWN is not an ordinary retryable error; no “clear error” authority bypass |
| Event-driven panels: ch.9, 9-1 to 9-2 / PDF 147-148 | Commands plus durable events; SSE refresh and reconnect | Browser events request work; only server transactions establish outcomes |
| Shared-variable races: ch.11, 11-4 to 11-5 / PDF 179-180 | Immutable value wires; PostgreSQL ledger and CAS heads | UI or worker memory never owns shared remaining capacity |
| Strictly typed references: ch.17, 17-7 / PDF 243 | Adapter/action reference is type-checked and digest-pinned | Reference is identity, not a transferable provider credential |

**Excluded mechanisms.** No unrestricted While Loop, dynamic code node, global mutable front-panel variable, arbitrary system command or remote VI call. A finite bounded repeat in a future package must expand before execution and respect root limits. First release uses finite templates and searched segments.

**Research synthesis.** D2 contributes a usable expression of dependencies; D4 contributes an explicit semantic interface; D3 motivates checking meaning independently of syntax. Their combination becomes useful only when the graph, review, Python runtime and ledger share the same bound contract. A diagram that merely illustrates an unrelated agent trace does not satisfy R06.

<!-- page -->
# 7. Module boundaries and trusted computing base

**R03 / P0.** Use a modular Python backend, PostgreSQL 18 baseline, TypeScript web client, private immutable blob store and OIDC provider. Pin exact runtime, driver, parser and container versions in the implementation lockfiles; do not silently adopt a new “latest” release. PostgreSQL's documented locking and RLS features support local enforcement, subject to correct roles and procedures. [W5-W6]

| Python module | Main interfaces | Privilege |
|---|---|---|
| `contracts` | parse_strict, normalize, digest, typed records | Pure; no network |
| `registry` | load_reviewed_package(digest), quarantine | Read approved releases; installer is separate |
| `semantics` | evaluate, ground, predict_success, footprint, regress | Pure frozen inputs |
| `intent` | draft, resolve permitted entities, semantic_diff | Proposals only; hosted LLM optional and separately mediated |
| `planner` | template_candidates, search_segment | No secrets or authority writes |
| `validator` | replay_and_check, report | Independent traversal and cost implementation |
| `authority` | reserve, reauthorize_attempt, revoke | Restricted PostgreSQL command functions |
| `scheduler` | claim_ready, bind_outputs, advance | Durable state commands; no direct provider network |
| `broker` | prepare_request, dispatch_once, ingest_receipt | Only enabled provider endpoints and secret retrieval |
| `store` / `recovery` | verify_blob, prepare_obligation, CAS_write, restore | Controlled heads, snapshots and pins |
| `audit` / `projector` | append event, export view | Redacted projections; no new authority |
| `api` | authenticate, command validation, views | Entitlement-bound service calls |

The broker, authority procedures, registry releases, policy evaluation, controlled store, identity mapping and isolation enforcement are in the trusted computing base. Planner and LLM outputs are treated as proposals, including their claimed costs and scopes. Validator and planner share reviewed type/action definitions; independent algorithms catch search defects but cannot eliminate shared modeling errors.

**Deployment alternative.** A separate Julia or Rust solver can be added only after profiling shows search cost matters. It receives frozen facts and emits candidate IR; native validation and authority remain unchanged. Redis and Kafka are not required for v1. PostgreSQL outbox polling plus notification is sufficient; notification is a wake-up hint, not the work record. Object storage is required for durable encrypted bytes, but no distributed transaction across it and PostgreSQL is assumed.

**Repository boundary.** `backend/`, `web/`, `packages/invoice/`, `contracts/`, `migrations/`, `tests/` and `ops/` live in one repo. Separate process identities are security boundaries, not an invitation to split every module into a service.

<!-- page -->
# 8. Deployment permissions and threat model

| Principal/process | Allowed access | Explicitly unavailable |
|---|---|---|
| Browser / agent SDK | Tenant-scoped API; short-lived session/service token | SQL, provider credentials, snapshot deletion, raw broker route |
| API service | OIDC verification; allowed command functions; read projections | Provider secrets and external send network |
| Planner / validator | Reviewed package and frozen authorized evidence | Credentials, arbitrary filesystem, live policy writes |
| Renderer | Bounded input and template blobs; create staging output | Network, remote fonts/images, shell execution |
| Broker | Exact payloads; enabled adapter; per-connector secret; command procedures | General URL fetching, unreviewed plugins, arbitrary SQL |
| Store writer | Version/head CAS, verified blob registration | Physical deletion |
| Janitor | Exact DELETING storage generations from approved queue | Creating pins, reactivating objects, changing heads |
| Backup/operations | Encrypted backups under distinct controlled role | Routine application impersonation |

**R04 / P0.** Derive tenant from authenticated session/service context. Every relation and reference includes tenant ID. Use composite keys/FKs, scoped queries and RLS with `FORCE ROW LEVEL SECURITY` where applicable. Runtime roles must not own protected tables or have BYPASSRLS/superuser privileges. RLS does not isolate a compromised SQL role that can arbitrarily set tenant context; privileged command procedures and credential/process separation remain necessary. [W6]

Threats in scope: malicious prompts/documents, compromised agent identity, duplicated commands, forged resource IDs, cross-tenant references, provider timeouts, crashed/stale workers, webhook replay, concurrency, stale catalog facts, human edits, and accidental cleanup. The design confines supported actions if the trusted services and host isolation behave correctly.

Assumptions: honest root of trust for server code/identity and clock; reliable PostgreSQL durability as configured; cryptographic hash integrity; provider behavior within its qualified contract; object bytes and required keys remain available under the controlled retention policy. A malicious host administrator, external mailbox compromise or customer-issued out-of-band provider credential is outside complete-mediation claims.

**Egress.** Default-deny networking by process. Adapter destinations are deployment configuration, never user-supplied URLs. Disable redirects or independently allowlist each resolved hop; block private/metadata addresses where a public endpoint is expected. Previews and renderer fetch no remote content. Signed download URLs are exact-object, short-lived, audience-bound where supported; they remain disclosures and must be authorized.

**Human security.** HttpOnly, host-only, SameSite=Strict session cookies with Secure for HTTPS deployments; CSRF protection; OIDC subject bound to tenant membership; step-up authentication for connector changes, scope increases and abandonment. Agents cannot write human confirmation or approval records. The documented standalone Google HTTP loopback runtime may omit Secure only for a validated localhost, 127.0.0.1 or ::1 public origin, keeping HttpOnly, host-only scope, strict same-site checks and bounded expiry. The gateway must remain loopback-bound on the trusted operator host; external access requires HTTPS. Protected deployment configuration determines this exception, never request or forwarding headers. Identity/membership verification, CSRF and exact task approvals remain required. Emergency stop blocks new effect-capable attempts, preserves unknown holds and may impair restoration; it cannot undo provider effects.

<!-- page -->
# 9. Shared executable representation

**R05-R06 / P0.** The shared representation is `steerarco.ir/1`. It is serialized data, not generated Python source. It contains immutable references to the task contract, registry/action digests, evidence manifest, typed nodes/ports, data/control/authority/recovery dependencies, guards, effect slots and conditional continuations. The Python runtime interprets this IR through registered adapters. The TypeScript interface renders it and issues commands; it contains no second workflow engine.

Separate three records:

| Record | Immutable contents / key | Mutable information kept elsewhere |
|---|---|---|
| SemanticManifest | tenant, root, plan ID/revision, contract digest/revision, domain digest, evidence digest, compiler version, nodes, edges, segment limits | No coordinates, runtime status or secret tickets |
| LayoutManifest | semantic digest, layout revision, positions and collapsed groups | A new layout revision changes no execution digest |
| RunState and NodeExecution | run ID, current semantic digest, node executions, output bindings, events, operation/obligation refs | Changes only through server state transitions |

The evidence-manifest digest resolves to a frozen typed object universe, evidence IDs and explicit closed-world completeness scopes. Each object binds an anchored ID/type, tenant/client, immutable resource version where applicable, label and binding digest. No runtime lookup may silently enlarge that universe.

Each semantic node has an ID unique within that manifest, a stable task-local purpose (`effect_slot` for effects), an action name/version/digest, input and output ports, parameter bindings, guard AST, explicit predecessor conditions, and a barrier kind NONE / OBSERVATION / HUMAN_REVIEW. Package sub-workflows expand into primitive nodes with `call_path` ancestry; recursive expansion is rejected. No action is executable merely because its ID exists in layout data.

A binding is exactly one of `{kind: literal, type, value}`, `{kind: object, object_id, type}`, `{kind: output, node_id, port}`, or `{kind: evidence, evidence_id}`. A future output is legal in a candidate but not in a reserved operation. Output binding is immutable once accepted: `(run, plan revision, node, port) -> value digest`. Rebinding requires a new semantic revision and invalidates downstream uncommitted work.

**Digest domains.** Contract digest excludes server confirmation. IR digest excludes its own digest and all layout/run fields. Message digest includes body/attachment content commitments; request digest includes exact serialized provider body plus endpoint, method, adapter version and configured sender identity. An operation-binding digest includes root, effect slot, operation ID, contract/plan revisions and all those digests. Server approvals sign or persist that final binding, not an unbound message alone.

The shared schemas define shapes, while the semantic checker verifies cross-record consistency: each reference is same-tenant; every source port exists; type/client constraints match; all action digests are reviewed; every required input has exactly one producer; all dependencies are acyclic. A schema-valid graph can still be semantically invalid.

<!-- page -->
# 10. Types, ports and exact transport

**R07 / P0.** IDs use canonical lowercase UUID strings. All nonnegative integer quantities, revisions, counters, byte lengths and event sequences cross JSON as canonical decimal strings matching `0|[1-9][0-9]*`, at most `9223372036854775807`. Arithmetic uses Python integers with checked bounds, JavaScript BigInt, and PostgreSQL bigint. Signed effect deltas and monetary values use `int64` decimal strings (-2^63 through 2^63-1); invoice line amounts in v1 are nonnegative. No JSON number is allowed in a semantic contract. Layout coordinates may use finite JSON numbers because they are nonsemantic.

Reject duplicate JSON keys before deserialization, unknown fields, lone surrogate Unicode, negative zero, plus signs, exponents, leading zeros, nonfinite values and out-of-range integers. Front-end forms retain decimal strings until validated; never call `Number()` on budgets. Server timestamps are RFC3339 UTC with fixed microsecond precision; examples use `YYYY-MM-DDTHH:MM:SS.ffffffZ`. Compare server time, not browser time.

| Nominal type | Essential refinements | Cannot substitute |
|---|---|---|
| InvoiceProjection | tenant, client, invoice version, allowed fields, source evidence, currency | Unfiltered client spreadsheet |
| ArtifactRef | tenant, document/version/blob IDs, media type, size, content digest, labels, provenance | Mutable path/URL or unversioned “latest” |
| MessageManifestRef | exact sender, To/CC/BCC, subject/body bytes, attachment commitments | A text summary of the message |
| EvidenceRef | trusted writer, fact, observation time, expiry and dependency versions | LLM assertion or browser indicator |
| ApprovalRef | reviewer, operation-binding digest, challenge, deadlines | Boolean `approved=true` |
| Outcome | certainty, evidence refs, reason code | Retryable exception without effect classification |

**Canonicalization.** Normalize known set-valued arrays into sorted unique order; preserve ordered attachments and AST argument order. Require ASCII schema/property keys; user text remains byte-preserving Unicode and is not silently NFC-normalized. Then apply RFC 8785 JCS; its property ordering uses UTF-16 code units. Security quantities are strings, avoiding cross-runtime floating-point representation. SHA-256 input is UTF-8 bytes of `steerarco:<kind>:1\n` followed by JCS bytes. Store algorithm/prefix version with every digest. [W7]

The package includes restricted canonicalization vectors containing integers above JavaScript's safe-number range and Unicode bodies. This does not replace a full JCS conformance library review. No body rewriting, newline conversion, attachment re-rendering or provider template substitution may occur after approval. Transport credentials and the idempotency header are handled separately; the stable key and adapter config version are still bound to the operation.

<!-- page -->
# 11. Compilation, scheduling and revision invalidation

**R08 / P0.** Both approved PDDL input and agent proposals enter the common compilation pipeline: strict parse -> normalize -> resolve anchored entities -> typecheck -> expand reviewed sub-workflows -> bind scoped objects -> instantiate template/search prefix -> explicit dependency/conflict analysis -> independent validation -> persist immutable manifest/report -> issue run reference. Each stage emits structured diagnostics and deterministic digests. An LLM is optional before strict parsing and never supplies trusted bindings.

**Node execution states.** WAITING_INPUT, CONDITIONAL, READY, WAITING_REVIEW, AUTHORIZING, RESERVED, COMMITTED, IN_FLIGHT, SUCCEEDED, FAILED_NO_EFFECT, UNKNOWN, BLOCKED, SKIPPED, CANCELLED. `reason_code` distinguishes policy, stale evidence, version conflict, capacity and recovery conditions. The node points to an operation for external/local mutations. Recovery has its own durable obligation states; do not overload node success with recovery completion.

A node is READY iff all required input bindings exist, all predecessor outcome predicates are satisfied, its guard evaluates TRUE, and its segment is concretely validated. READY does not mean authorized. The scheduler atomically claims eligible work, then calls authority. A FAILED or UNKNOWN prerequisite cannot satisfy an ordinary success edge. Only a reviewed result-dispatch node may select a failure/recovery path. UNKNOWN guards pause; they never choose the else branch as if false.

Serialize effectful operations within a root. While an effect is unknown, no new forward effects in that root may commit. Authorized evidence reads and reconciliation remain available, charged to their scope. Independent pure branches may run concurrently; sensitive reads require reservations. Across roots, target CAS and dependency pins enforce conflicts. CPU and storage quotas protect availability even where no effect budget is consumed.

| Change | Required invalidation |
|---|---|
| Layout only | None; bind layout to same semantic digest |
| Contract recipients, budget, goal, source mode or recovery policy | New confirmed revision; freeze uncommitted effects; revoke tickets; regenerate/revalidate affected plan |
| Payload or attachment bytes | New operation generation before dispatch, new exact review; no approval carry-over |
| Evidence/source version or ACL | Invalidate dependent evidence and concrete continuation; current gate still checks directly |
| Registry digest / adapter configuration | No mutation of existing meaning; new plan or explicitly reviewed migration; old runs retain definitions |
| Policy epoch or entitlement | New gate checks and uncommitted revalidation; current deny wins |

Committed/unknown operations persist through all revisions. Reconciliation and settlement accept valid receipts about their historical binding even after revocation. New effect-capable retries require current authorization of that same binding. A contract amendment defaults to disabling such retries unless it explicitly retains the already committed operation and exact retry limits. It never repurposes the operation ID.

<!-- page -->
# 12. Intent and the client-invoice workflow

**R09 / P0.** Invoice-domain specialization of the generic task envelope in section 49. Initial request: “Send Client A the current approved invoice to its selected billing contact, using only that client's data, at most once.” Resolve client/contact IDs from tenant-scoped curated records. Identical names, multiple billing contacts or incomplete invoice scope require a human choice. Email destination is a confirmed mailbox string, not a name match or model inference.

Confirmation displays client ID/name, chosen contact/mailbox, invoice selection mode, catalog source/sync time, allowed fields and actions, send/read/write/request budgets, deadline, recovery behavior and irreversible send. This establishes a task envelope, not approval of unknown future content. An agent can propose the draft and start confirmed work if entitled; only a human can confirm or expand the envelope.

**Route A: reuse.** Read current-approved pointer and trusted artifact index. Reuse an existing immutable PDF only when its rendering receipt binds the exact invoice version and reviewed template, or an entitled content reviewer has attested the same provenance. A filename or user-uploaded claim does not establish that relationship.

**Route B: render.** Project only the fields allowed for that invoice/client. Validate amounts, currency and totals. Render deterministically in a network-free worker, store bytes, verify digest/size, and bind ArtifactRef. Fixed renderer inputs include template/font digests, locale, invoice date and rounding policy. Disable volatile PDF metadata/timestamps so identical inputs can yield identical bytes; if exact determinism is not achievable, approve the concrete produced artifact and record this limitation.

**Optional private-draft update.** If the task explicitly scopes a controlled document, prepare a snapshot/restore hold, compare expected head and write the new draft. Failure before send may trigger restore under the scoped recovery policy. Sending and restoring are distinct: restoring a draft cannot retract an email already accepted.

**Common suffix.** Prepare exact plain-text message and PDF attachment -> allocate/freeze send operation -> present exact review -> persist authenticated approval -> recheck invoice freshness, contact and policy -> reserve logical send -> dispatch/attempt protocol -> record acceptance and later delivery evidence -> close or retain recovery obligations under the contract.

No automatic accounting judgment, invented tax treatment or balance correction is allowed. Invoice total is checked as sum(line_amount_minor) + tax_minor - discount_minor, with checked arithmetic and explicit currency; imported inconsistent totals block. Quantities and unit-price derivations need a reviewed decimal-rounding rule if introduced later.

First-release mail has one To recipient, empty CC/BCC, fixed entitled sender, plain-text body, controlled PDF attachment and no arbitrary headers. Broader recipient sets remain representable so they cannot hide outside the approval hash.

<!-- page -->
# 13. Reviewed domain action contracts

Every action package declares immutable version/digest, parameter and port types, precondition AST, modeled success effects, exact footprint resolver, budget function, evidence writer, adapter profile, barrier, label rule and recovery contract. Only reviewed releases add actions. Functions resolve by registry name; user code, `eval`, hidden clocks and arbitrary imports are prohibited.

| Action | Required binding and gate | Result, charge and boundary |
|---|---|---|
| catalog.read_invoice/1 | Client + scoped invoice selector, allowlisted fields | Projection/evidence; read_calls=1; OBSERVATION if not already known |
| docs.select_artifact/1 | Invoice version, entitled artifact index | Exact ArtifactRef or scoped known absence; read_calls=1 |
| docs.render_invoice/1 | Valid projection, template and font digests | New immutable task artifact; CPU/storage quota; no mutable write charge |
| docs.read_version/1 | Exact entitled version | Verified bytes/labels; read_calls=1 |
| docs.prepare_recovery/1 | Expected head, valid restore scope and quota | PREPARED obligation, verified snapshot, pins, write_ops restore hold=1 |
| docs.overwrite/1 | Expected head, verified new blob, prepared obligation | Atomic controlled write; write_ops=1; exact old/new receipt |
| mail.prepare/1 | Concrete artifact and mailbox; fixed body template | Frozen manifest/request; no send effect |
| review.request/1 | Frozen operation binding; reviewer entitlement | Pending challenge; HUMAN_REVIEW; never creates approved fact |
| mail.send/1 | Exact approval and every current gate | Send hold=1; per-attempt charges; acceptance/no-effect/unknown |
| mail.reconcile/1 | Existing operation + narrow observation authority | Status evidence; no new logical send; network read/attempt costs |
| docs.restore/1 | Obligation, original blob and expected forward head | New version from original bytes; consumes existing restore hold |
| obligations.close/1 | Verified closure rule or exact owner decision | Terminal/retained status; eligible release with event |

**Footprint.** A cell is `(tenant, resource/version, field set, operation kind, channel/destination)`. Recipient-artifact permission is a relation, not independent sets whose Cartesian product is implicitly permitted. Disclosure bytes, source fields and destination are resolved before authorization.

**Predicate writers.** Catalog ingestion may write current-invoice facts; blob verifier writes integrity facts; review service writes exact approvals; authority writes budget/epoch facts; receipt verifier writes mail-accepted facts. An action's modeled success can describe expected business facts but cannot write live trusted evidence or simulate approval into existence.

**Pure API.** `typecheck`, `evaluate`, `ground`, `available`, `predict_success`, `cost_delta` and optional `regress` consume immutable data and return values. `observe` verifies an adapter result under a registered verifier. `dispatch` is broker-only. These follow the separation motivated by D4 while deliberately distinguishing simulation from real effects. [D4 §§2.2-2.3, pp.23-30]

<!-- page -->
# 14. Evidence and partial knowledge

**R10 / P0.** Live state is `(F,V,E,L,O,X)`: typed facts, immutable resource versions, evidence, budgets/current revisions, recovery obligations and durable execution. A planning snapshot is a frozen projection of this state, not a claim that the external world will remain unchanged.

Evidence records: ID, fact key and typed arguments, value TRUE/FALSE/UNKNOWN/CONFLICT, source service identity, source version and scope, observed_at, ingested_at, expires_at, integrity reference, verifier digest, dependency evidence IDs, and invalidation revision. Trusted writers are allowlisted per predicate. Caller-supplied observations are untrusted suggestions until checked. Conflicting active authoritative sources yield CONFLICT; resolution requires a configured precedence rule or entitled review with provenance, never “latest timestamp wins” by accident.

For authorization, collapse CONFLICT to UNKNOWN while retaining the conflict diagnostic. Evaluate strong Kleene logic over T/F/U:

| x | not x | x AND U | x OR U |
|---|---|---|---|
| T | F | U | T |
| F | T | F | U |
| U (including conflict) | U | U | U |

Critical allow expressions must be T and all applicable deny expressions F. Evidence selection cannot ignore a conflicting denial merely because some OR branch is true: writer integrity, tenant, revocation and scope consistency are mandatory independent gates. Default absence is UNKNOWN. Closed-world false is legal only for a complete bounded local relation, such as the exact confirmed recipient set, and carries a completeness witness.

Derived evidence expires no later than its earliest dependency and invalidates if any dependency version changes. Database catalog, head, contact and ACL revisions are checked under the dispatch protocol. External TTLs bound age, not race-free truth. Expired approval is never converted into “not denied.” A model probability, confidence score, guessed user's intent or statement inside a document cannot satisfy an authority predicate.

**Observation boundary.** If a needed fact is unknown, search can propose an entitled read prefix. Its outcome is not assumed. On a receipt, verify scope and schema, store evidence, select the actual branch and validate a new segment. A missing approval produces a human-review barrier. Finite retries/continuations prevent observation loops.

**Clock rule.** Use database wall clock for expiry and a monotonic process clock for search timeouts. Pause effect attempts when measured host/DB skew exceeds the proposed 2-second threshold. A five-minute evidence TTL cannot establish that a source system has not changed within those five minutes; the UI must preserve that distinction.

<!-- page -->
# 15. Native planning semantics and PDDL boundary

**R11 / P0.** A reviewed domain is `(Types, Predicates, Fluents, Actions, Rules)`. A problem supplies finite typed objects, initial modeled evidence, goal AST, hard constraints and budget bounds. Anchored constants include tenant/client/contact/invoice/resource/version/operation IDs. Only local variables and declared temporary slots admit alpha-renaming. Numeric fluents have explicit finite ranges; grounding never ranges over arbitrary strings, URLs or fresh IDs.

The domain manifest declares acyclic type inheritance, predicate argument types/writer categories, finite fluent ranges and immutable action references. Fluent terms read the frozen pre-state; they cannot perform live lookup. Signed deltas are checked before applying declared fluent bounds.

Formula AST: atom; and/or/not; equal; member; integer comparisons; bounded forall/exists over a named scoped type. All free variables must be bound before evaluation. Typed forall ranges over objects of that type; the empty range is true. Exists over an empty range is false. A range over a heterogeneous universe must use the correct type restriction, not copy an informal equation without checking it. Evaluation is bounded by AST depth 32, 2,048 AST nodes and 4,096 quantifier instantiations per check (proposed limits).

Effects: add/remove fact, assign bounded scalar, integer increment and conditional effect. Evaluate every guard and right-hand side in the pre-state, collect a Diff, reject add/delete conflicts, duplicate assignments or assignment-plus-increment, sum explicitly declared commutative increments with checked arithmetic, then apply atomically. UNKNOWN conditional guard ends the concrete modeled segment or rejects it; it is not silently false. This preserves pre-state effect semantics. [D4 §3.3, pp.44-45]

`predict_success` assumes the action achieved its declared result in the model. It cannot write live receipts, approvals or policy facts. External observations and approvals are introduced only by trusted events. A send's modeled accepted predicate is distinguished by namespace from the live verified acceptance predicate.

| Feature | Native v1 | PDDL interchange |
|---|---|---|
| Typed finite objects; conjunctive propositional actions | Required | Bounded typed STRIPS import through approved package contracts; optional export |
| Negation, disjunction, bounded quantifiers, bounded integer guards | Required bounded AST | Reject unsupported export or explicitly lower with equivalence tests |
| Conditional effects; checked integer updates | Required | No generic numeric/ADL support claim |
| Evidence, exact hashes, budgets, recovery, approvals | Native authoritative gates | Sidecar omissions manifest; export cannot authorize tools |
| Durative/continuous/stochastic effects, arbitrary axioms, recursion | Excluded | UNSUPPORTED_MODEL |

PDDL import/export maps anchored IDs through explicit symbol tables. Imported problem objects must resolve to approved same-tenant anchored resources. Imported initial facts are model inputs, never trusted observations, approvals, permissions or budget state. The implemented subset and fixed parser/grounding/search limits are documented in `docs/PDDL.md`; unsupported features fail closed.

PDDL export maps anchored IDs to reversible symbol tables. TRUE/FALSE epistemic facts become explicit known predicates; unknown is never exported as a useful negative fact. Export after review can include approved facts as fixed inputs, but no action may manufacture approval. VAL may check an exported supported segment as an additional test; the native validator remains mandatory. [W9]

<!-- page -->
# 16. Reviewed templates and bounded route search

**R12 / P0.** Default to a reviewed package template; the invoice package offers reuse and projection/render routes. Templates and searched candidates both pass the same native validator. Search is useful when it finds a permitted route with less field exposure or fewer steps; it is not mandatory for a simple fixed suffix.

Hard constraints filter candidates before scoring: tenant/client identity, recipient relation, allowed actions/fields, policy, source mode, budget, deadline and recovery. No favorable cost can offset a failed gate. The lexicographic nonnegative vector is `(exposure, authority, irreversible_count, review_count, step_count)`.

Exposure sums policy weights of distinct source-field/channel pairs; authority sums weights of distinct exact footprint cells. Store the used sets in the search label so incremental cost charges only newly introduced cells. These are declared product preferences, not a universal measure of risk. Step and irreversible counts are additive. Predicted provider waiting time is not a correctness gate or part of baseline optimality.

```text
search(problem, limits):
  A := ground_scoped_actions(problem)  # reject oversize grounding
  Q := priority_queue(label(S0, exposure={}, cells={}, depth=0))
  best := map(full_label_key -> cost); prefixes := []; clipped := false
  while Q not empty:
    if time/memory/expansion limit: return LIMIT(best_candidate)
    L := pop_min(Q); if dominated_by_same_key(L): continue
    if segment_goal_true(L): return SOLVED(L, bounded_optimum=true)
    if needs_observation_or_review(L): collect_prefix(L); continue
    for a in stable_order(A):
      if L.depth == depth_limit: clipped := true; continue
      if evaluate(pre(a), L.state) != TRUE: continue
      if hard_violation(a,L): continue
      N := extend(L, predict_success(a,L.state), a)
      if invariants(N) and improves(best,key(N)):
        best[key(N)] := N.cost; push(Q,N)
  if prefixes: return PREFIX_READY(best_prefix, continuation=conditional)
  if clipped: return SEARCH_LIMIT
  return UNSAT_PROVEN_FOR_SCOPED_MODEL
```

Label key includes facts, versions/anchored bindings, remaining modeled budgets, recovery obligations, used exposure/authority sets and depth. Omitting depth can wrongly prune a more expensive shorter path that alone fits the depth bound. A candidate continuation past an unknown or review barrier is explanatory only; it receives no ticket.

The first popped goal is optimal only in the fully enumerated, finite, depth-bounded label graph, under deterministic success transitions and this cost definition. A time-limited result is BEST_FOUND or SEARCH_LIMIT. An unexplored depth frontier forbids an unqualified UNSAT claim. “No route within these limits” is the correct user wording.

<!-- page -->
# 17. Complexity, bounds and safe optimization

Let `n_t` be objects of type t, `k_a` parameters of action a, `G = sum_a product_i n_type(i)` grounded actions, `N` reachable enriched labels, `E <= N*G` transitions and `q` worst formula evaluation cost. Grounding is O(G) times type/static checks; naive successor evaluation is O(E*q); Dijkstra queue work is O((N+E) log N), with O(N+E) storage if predecessors/edges are retained. Store predecessor pointers rather than full paths to reduce memory. Boolean state alone can be exponential in proposition count; history sets and bounded counters add dimensions. Small finite scope is essential.

**Proposed limits.** Search wall time 2 seconds; 100,000 expanded labels; 256 MiB search memory; 2,000 grounded actions; 32-depth segment. Fail fast before grounding would exceed capacity. The overall root also has node/continuation limits from section 1. These are implementation defaults to benchmark, not measured service capacity.

Safe caches: parsed reviewed packages by digest; typed predicate index by domain/object-universe digest; grounded action skeletons by domain, object universe, contract semantic digest and compiler version; template structure by version; immutable artifact bytes by tenant/content identity and ACL-checked reference. Never cache usable approval, remaining budget, latest pointer, live allow decision, ticket or revoked membership as an execution answer.

For a cached candidate, bind current evidence, run validation, materialize exact payload and obtain live gates again. Negative search results are scoped to the exact frozen problem and limits, not a durable assertion that the task is impossible. Cross-tenant cache entries cannot disclose content or task existence; use tenant partitioning even for content digests.

**Compilation, LATER optimization.** First build a transparent reference interpreter. Then consider interned predicate IDs, compact arrays/bitsets, static grounding filters and precompiled trusted expression evaluators. Invalidate on domain/action/object-universe changes. Differential-test every supported operator and random bounded state against the reference. No arbitrary model-generated Python code is compiled. Compiler speedups must include compilation cost and cold-cache latency. [D4 §§5.1-5.3, pp.65-70]

Backward relevance starts from goals plus hard-policy predicates, all authority gates, source/version requirements and outstanding recovery dependencies. A goal-only prune can delete the very snapshot needed after failure. “Static in the domain” does not mean static in the world. Permissions and resource heads always remain live.

Abstract heuristics may overapproximate successors to guide search, never to grant authority. Cartesian abstraction must not turn allowed `(artifact A, X)` and `(artifact B, Y)` into all four disclosure pairs. Nonadmissible heuristics such as h_add cannot inherit Dijkstra's optimum claim. Finite v1 does not need widening or general program synthesis. [D4 ch.4, especially pp.55-60]

<!-- page -->
# 18. Independent validation and proof obligations

**R13 / P0.** The validator receives contract/plan revisions, registry digest, frozen evidence manifest, candidate semantic IR and declared limits. It emits a persistent report bound to every input digest: VALID, CONDITIONAL or INVALID, violated requirement IDs, unmet evidence, recomputed cost/quantities and goal status. A candidate cannot supply its own successful validation flag.

Validator algorithm: strict schema/type checks; same-tenant reference checks; DAG and one-producer checks; required inputs and barrier classification; exact action lookup; reachability from roots; footprint/scope consistency; dependency/conflict analysis; deterministic replay of concrete nodes; effect Diff conflict checks; prefix budget/recovery invariants; independent cost accumulation; goal check. For the initial effect-serialized domain, every effect is explicitly ordered. Parallel pure nodes must be deterministic and cannot alter protected state. Reads consume shared capacity and bind returned evidence before their dependent continuation validates.

Search and validator use separate traversal and cost code. They may share syntax and reviewed action definitions. To catch shared model errors, require adapter footprint tests, manual contract fixtures, negative mutations and end-to-end observations. Typed wires cannot prove that a PDF actually contains the claimed invoice; trusted deterministic rendering/provenance is required.

| Obligation | Statement and assumptions | Evidence required |
|---|---|---|
| PO1 Semantic simulation | Replay reaches modeled goal under supported effects and frozen facts | Reference cases, mutants, independent replay |
| PO2 Bound preservation | For every scope/dimension, spent + held <= approved | Locked transaction induction plus real PostgreSQL race tests |
| PO3 Exact dispatch | Each effect-capable attempt matches an immutable authorized binding | Hash vectors; mutation/replay tests; broker isolation |
| PO4 No planner authority | Only trusted records establish authority predicates | Writer permissions; injection/forged-fact tests |
| PO5 Recovery noninterference | Restore succeeds only if current head equals recorded forward result | CAS and human-edit race tests |
| PO6 Dependency survival | Controlled deletion cannot remove bytes/keys needed by active pins | Common resource mutex; janitor race and backup tests |

PO2 proof sketch: initialize zero spent/held; reservation atomically checks free capacity and increases held; success moves the same held amount to spent; no-effect releases; transfer changes owner linkage but not total; amendment cannot reduce below committed consumption; every ancestor is updated in the same transaction. Induction fails if any bypass path can update counters or external effects occur without reserved scope.

None of these proves provider exactly-once execution, user intent, complete source data, cryptographic implementation correctness or host security. Those are separate assumptions and experiments. Approval is not inferred from the theorem prover's success.

<!-- page -->
# 19. Human authority, approvals and revocation

**R14-R15 / P0.** Effective authority is the intersection of current tenant policy, current caller/reviewer entitlement, confirmed root envelope, delegated scope, resource ACL/labels, exact operation approval, deadlines and remaining capacity. Applicable deny wins; absent critical evidence blocks. A root confirmation and a content approval are different records.

Allocate `(root, effect_slot, generation, operation_id)` and freeze the operation binding before review. An exact-review challenge binds operation ID, action/adapter digests, contract and plan revision, current policy epoch, sender identity, To/CC/BCC, subject/body bytes, every attachment/version/digest/size, request digest, allowed attempt count, request-byte ceiling, commit deadline and retry deadline. Approval records actor, entitlement revision, decision, challenge nonce/digest and expiry. The server creates them; agents cannot submit a trusted approval envelope.

Challenge default expiry: 15 minutes. Pre-dispatch ticket default expiry: 30 seconds. Recovery authority default: 72 hours. All are proposed defaults surfaced in confirmation. An approval deadline cannot exceed task deadline; retry horizon cannot exceed task deadline or qualified provider window. A short-lived ticket is an internal server reference, not a permission object exported to an agent. Every use rechecks database state.

Approving requires a server-rendered exact preview whose digest matches the prepared request. The preview shows all recipients even if empty, full sender address, plain-text subject/body, attachment filename/version/content hash/size and available preview. A renderer mismatch or unavailable attachment preview blocks approval until explicitly resolved by an entitled reviewer; no “approve summary” shortcut. Review access itself is a disclosure permission.

**Revocation serialization.** Dispatch transaction takes a shared policy lock and the root/operation locks; revocation takes an exclusive policy or root lock. If revocation commits first, the next dispatch/attempt is denied. If dispatch commits first, its authorization is historical; a later attempt still checks current stop flags and policy. Once ATTEMPT_STARTED commits, external execution may occur despite later revocation. No local locking scheme retracts an already authorized request across a remote service boundary.

Cancel stops new forward work and revokes unused tickets. A committed operation with no durable attempt may be cancelled under the same attempt/operation fence and proved no-effect. After any attempt with an uncertain result, cancellation keeps logical holds and pins. Recovery may continue only under separately valid recovery authority and current policy. Receipt ingestion and reconciliation settlement are factual accounting, not new send authority, and remain possible after cancellation.

Manual resolution requires evidence and an authorized resolver. An unsupported guess cannot turn UNKNOWN into FAILED_NO_EFFECT. An owner may conservatively account an unresolved send as possibly spent, with uncertainty retained and no clean-success claim.

<!-- page -->
# 20. Information flow and authorized disclosure

**R16 / P0.** Label every artifact, projection, message and derived value with `(tenant, sensitivity, subject_clients, restrictions, provenance)`. Sensitivity is an ordered enum PUBLIC < INTERNAL < CONFIDENTIAL < RESTRICTED. Restrictions are obligations or allowed-disclosure predicates, not freely composable allow lists.

Join: tenant must agree; sensitivity is max; subject clients are union; restriction obligations are union, interpreted conjunctively; permitted audience/channel relations are intersection after considering resource-specific conditions. Empty intersection forbids disclosure. Unknown provenance becomes RESTRICTED/unverified until reviewed. Empty subject set means “no subject only when proved,” not “all clients.”

A transform inherits inputs plus control dependencies that influenced output selection. For hosted-model output, include all supplied context, system/tool results and retrieved data, not just cited material. This conservative propagation handles explicit dataflow and declared control-flow influence within the controlled runtime. It is not a claim of language-level noninterference for arbitrary Python or all timing/covert channels.

Only reviewed projection/declassification rules can remove restrictions. Example: SQL projection truly excludes bank details and other clients' rows before they enter the renderer. A summarizer saying it removed private fields is not such a rule. A human may authorize one exact disclosure within their entitlement without relabeling the underlying source as public. Authority relations preserve artifact-to-recipient pairing.

| Channel | Gate and evidence | Default behavior |
|---|---|---|
| Outbound mail | Exact manifest, entitled mailbox, labels, current policy | Only confirmed client-specific invoice |
| Hosted model | Endpoint/project purpose and exact input payload disclosure | Disabled for invoice rendering; optional intent text only |
| Browser preview / download | Current viewer membership and resource scope | Redacted metadata until allowed |
| Audit export / support | Export scope, purpose, recipient, retention | IDs/reasons only; content excluded |
| Logs / metrics / traces | Fixed safe fields; reviewed telemetry destination | No bodies, prompts, tokens or attachments |
| Webhooks | Incoming signature verification plus limited outgoing acknowledgments | No reflected sensitive content |

**Prompt injection boundary.** Retrieved content may contain instructions or fabricated approval text. The compiler treats it as data; it cannot write policy, approval, budget or evidence provenance. The broker checks resolved exact payloads, not the LLM's explanation. Trusted adapter code must also resist SSRF, template injection, malicious PDF content and oversized inputs.

**Tenant data residency.** Connector enablement records destination/provider and customer-approved data-use scope. Key storage, retention and backup region are deployment decisions requiring customer agreement. This specification does not assert regulatory compliance or that a provider's data handling is suitable for every tenant.

<!-- page -->
# 21. Budget ledger, delegation and accounting units

**R17 / P0.** For every enforced scope k and dimension d: `spent[k,d] >= 0`, `held[k,d] >= 0`, and `spent[k,d] + held[k,d] <= approved[k,d]`. Scope chain is tenant quota -> root -> every delegated ancestor -> leaf. Every operation charges the same quantity at each applicable scope as an additional cap, not separate spend. Never sum parent and child displays as if they were independent consumption.

| Dimension | Charge point | Unknown/no-effect behavior |
|---|---|---|
| read_calls | Before a mediated sensitive read is released/invoked | Charge conservatively even if reader crashes; no result-based refund |
| write_ops | Hold before forward controlled write; spend with atomic CAS | No-write releases forward hold; recovery has its own pre-held unit |
| send_ops | Hold once per logical operation; spend on verified provider acceptance | Unknown retains hold; proven no-effect releases |
| attempt_calls | Spend once at every durable network attempt, including status reads | Nonrefundable; a crash before socket use may overcount |
| app_egress_bytes | Spend exact serialized application-request byte ceiling at each durable outbound attempt | Nonrefundable conservative charge; label “request bytes charged,” not measured network traffic |

The byte meter excludes TLS/IP and provider-generated email overhead. Base64 attachment expansion is included because the prepared request body is metered. Headers with sensitive data are prohibited except fixed reviewed fields; any supported variable header bytes must be included in the metering rule. Repeating the same-key request charges bytes again. This conservative definition eliminates ambiguous refund guesses and repeated-egress loopholes.

Snapshot/live-storage bytes, renderer CPU/time and per-connector rate limits are separate service quotas. They cannot be traded against sends. Reserve first-attempt request capacity just-in-time under the same gate transaction; an approval includes a ceiling but does not guarantee future shared capacity. Failure to obtain attempt capacity leaves a held logical send blocked, not sent.

**Delegation.** A child has immutable root and parent, strict scope subset, capped depth and limits no greater than its parent's confirmed ceilings. Creation locks the root/parent and verifies ancestry; agents cannot confirm new roots. Sibling caps are ceilings, not prepaid allocations, so their sum may exceed the root but actual reservations cannot. Deleting/revoking a child never deletes its ledger rows or refunds unknown work. Inactive children retain recovery accounting; only the recovery service may spend the already approved hold.

A budget amendment requires exact human confirmation and `new_approved >= spent + held` at every changed scope. Replanning, duplicate commands, renewed leases and new run IDs cannot reset the root. Root-level authority scope can be reduced while preserving accounting evidence; it need not allow another attempt on held work.

<!-- page -->
# 22. Reservation, settlement and transaction protocol

**R18 / P0.** All budget-affecting commands run in short PostgreSQL transactions with explicit locks. Use READ COMMITTED with complete locked rereads; SERIALIZABLE can add protection but does not fix missing external atomicity. Retry deadlock/serialization failures only around database-only commands, with stable idempotency identity. [W5, W10]

Global lock rank: (1) tenant policy/membership gate rows; (2) root rows sorted; (3) delegation/scope and budget rows sorted by full key; (4) effect-slot and operation rows sorted; (5) resource head/catalog/contact rows sorted; (6) obligations; (7) dependency-resource metadata sorted; (8) dependent reservation/pin/attempt/event rows. All procedures obey this order; discover IDs first, then lock and recheck. Acquire policy FOR SHARE for ordinary gates and FOR UPDATE for policy changes. Avoid unnecessary exclusive tenant-wide serialization.

```text
reserve(op_id, expected_binding):
  verify staged immutable payload outside transaction
  BEGIN; acquire ranked locks; reload authoritative values
  if operation is already reserved/committed/terminal:
      require exact binding equality; return its state  # no new charge
  require current confirmed root, valid concrete plan and PROPOSED op
  require active effect-slot generation == op.generation
  require every current gate and exact approval (for send)
  Q := logical_quantities(action, binding)
  for each ancestor scope and dimension:
      require Q <= approved - spent - held
  insert HELD rows unique(owner, scope, dimension)
  increment corresponding held counters
  set operation RESERVED; issue internal expiring ticket
  append event/outbox in this transaction; COMMIT
```

Settlement locks the same chain and all operation reservations. Verified acceptance moves HELD send units to spent once; proven no-effect releases them once. Repeated compatible receipt returns the terminal result. Contradictory receipt is quarantined as RECEIPT_CONFLICT and opens an incident; do not silently reverse a settled send. Attempt charges are already spent and excluded from logical settlement.

Use `quantity <= approved - spent - held` comparisons after proving nonnegative values; avoid overflowing additions. Reservation totals are reconciled with budget held counters in an offline auditor; discrepancy pauses the affected scope. No ordinary API/agent role may update either counters or reservation ownership directly.

Restore capacity transfer retains the original obligation-owned reservation ID and sets `consumed_by_operation_id` once. The restore operation does not create another hold. Its success settles that existing row. A no-effect restore attempt clears eligible consumption linkage for an explicitly permitted retry, leaving obligation capacity held; it does not abandon recovery.

A janitor only locks rank-7 resource metadata and reads active pins under that mutex; it never subsequently locks roots or obligations. Pin insertion/removal also locks that resource. This removes the inherited cleanup lock-order inversion.

<!-- page -->
# 23. Logical identities and durable operation states

**R19 / P0.** Three distinct identities are required: command idempotency key deduplicates API transport; effect-slot ID identifies the business effect across plans; operation ID identifies one immutable payload and provider key. A node ID identifies a graph occurrence and is not enough for any of these roles.

Effect slots are allocated by the confirmed template under a root, e.g. `invoice-send-primary`. The server maintains one active generation. New payload before any attempt may cancel the prior operation, release uncommitted holds and create a new generation for that slot with new approval. If an operation is accepted or unknown, the slot cannot be reused for another send. Proven no-effect can permit a new explicitly reviewed generation. A second intended send requires an amendment allocating a new slot and sufficient allowance. The server does not let an agent evade this by changing its client request key.

Operation binding becomes immutable at PROPOSED creation for review. Internal broker ticket and holds may be added later. Durable transitions:

| From -> to | Guard | Accounting |
|---|---|---|
| PROPOSED -> RESERVED | Exact approval/current gates and capacity | Logical holds created |
| PROPOSED/RESERVED -> CANCELLED_NO_ATTEMPT | No durable attempt; fence/CAS | Release eligible logical holds |
| RESERVED -> DISPATCH_COMMITTED | Ticket valid; final live gates | Hold stays; record authorization checkpoint |
| DISPATCH_COMMITTED -> ATTEMPT_STARTED | Current attempt gate, lease/fence and quotas | Charge attempt + request bytes |
| ATTEMPT_STARTED -> SUCCEEDED | Verified accepted/effect receipt | Logical hold -> spent |
| ATTEMPT_STARTED -> FAILED_NO_EFFECT | Reviewed authoritative no-effect evidence | Logical hold released |
| ATTEMPT_STARTED -> OUTCOME_UNKNOWN | Timeout, crash or ambiguous error | Logical hold retained |
| OUTCOME_UNKNOWN -> ATTEMPT_STARTED | Qualified safe replay, same binding, current gates | Another attempt/byte charge; same logical hold |
| OUTCOME_UNKNOWN -> terminal | Verified reconciliation | Settle/release once |
| OUTCOME_UNKNOWN -> CONSERVATIVE_SPENT | Explicit entitled resolution without proof | Hold -> spent; uncertainty flag remains |

RECONCILING is activity metadata, not a new logical effect. Retry deadline is the minimum of confirmed retry horizon, task deadline and qualified adapter cutoff. First attempt timestamp and provider key never reset. A failed-to-persist response is unknown locally until the same operation is reconciled.

Expiry sweeps may release only a RESERVED operation for which the transaction proves no dispatch/attempt occurred. DISPATCH_COMMITTED with zero attempts needs the explicit no-attempt cancellation procedure. Unknown holds do not expire. A receipt about a cancelled run still records what happened; task intent cannot change historical effects.

<!-- page -->
# 24. Broker dispatch, attempts and leases

**R20 / P0.** Prepared request bytes are protected immutable blobs. The broker verifies their digest and adapter configuration before reserving or invoking; it must not ask an LLM to reconstruct the request. No network occurs inside a PostgreSQL transaction.

```text
commit_dispatch(op, ticket):
  BEGIN; ranked locks and current rereads
  require RESERVED and valid internal ticket
  require live policy, approval, scope, source/head and deadline gates
  persist DISPATCH_COMMITTED and catalog selection checkpoint
  consume ticket; append event; COMMIT

start_attempt(op, claim):
  BEGIN; ranked locks; require expected operation fence/state
  require current stop/policy/entitlement and immutable binding valid
  require no disallowed intervening source/head change
  require adapter replay profile permits this attempt now
  atomically charge attempt_calls and request bytes to all scopes
  insert attempt(op, next_number, fence, request_hash, start_time)
  persist ATTEMPT_STARTED; COMMIT
  check expiry/stop as close to network as practical
  result := adapter.dispatch_exact(bytes, stable_key)  # retries off
  ingest_verified_result(op, attempt, result)  # separate transaction
```

Lease default 15 seconds with renewal every 5 seconds; proposed network connect timeout 5 seconds and response timeout 30 seconds. These are operating targets, not a bound on the provider's eventual processing. Use database time for lease expiry. Claims increment a monotonically increasing fence; every scheduler state update compares it. Old workers cannot settle by overwriting current state. They may submit a signed/verified receipt to an ingestion path that independently validates attempt identity and bindings.

A fence protects PostgreSQL, not an arbitrary provider. If the first process stalls after ATTEMPT_STARTED, a replacement must not issue an unqualified new effect. No-dedup profile permits no replacement send. Dedup replay is conditional on the provider's tested same-key/same-payload guarantee and time window.

**Late request hazard.** A 23-hour local cutoff inside a 24-hour provider window is only a margin. An old suspended process or arbitrarily delayed request can arrive after dedup expiry. Bound broker process lifetime and reject expired internal egress permits, but do not claim these establish a mathematical network-delay bound. Where delayed-request assumptions cannot be accepted, disable automatic replay after ambiguity; retain uncertainty and reconcile by evidence. E02 tests this boundary, and the chosen profile is visible to administrators.

Any database or current-policy outage prevents new attempts. Already committed ATTEMPT_STARTED work may be in flight; report it honestly. SDK/HTTP client implicit retries, automatic redirects and send-on-reconnect behavior must be disabled or routed through this durable attempt function. Never retry the whole broker function because settlement failed.

<!-- page -->
# 25. Initial email adapter and current API facts

**R21 / P0.** The initial candidate is Resend HTTP `POST /emails`, not SMTP or batch send. Use fixed sender, one To, empty CC/BCC, plain text and inline base64 attachment bytes. Freeze the actual request body before review; no provider-side mutable templates, attachment URLs, scheduled sending or automatic open/click tracking.

| Verified official fact | Design consequence / remaining experiment |
|---|---|
| Idempotency-Key supports repeated same-key requests for 24 hours; changed payload and concurrent requests have distinct errors [W1] | Stable key per operation, never regenerated; conservative 23-hour replay cutoff; E02 must qualify behavior |
| Retrieval is `GET /emails/:email_id` [W2] | Receipt lookup requires known provider ID; no assumed lookup by idempotency key |
| `email.sent` describes successful API request; delivered refers to recipient mail server [W3] | Acceptance and delivery are different observations; neither proves human reading |
| Webhook verification uses raw body and signature headers [W4] | Verify before parsing/ingesting; deduplicate provider event identity |
| API key permissions distinguish sending_access and full_access [W12] | Send-only credential by default; broader reconciliation access is separately isolated and justified |
| Send API supports attachments with byte content and also hosted paths [W11] | Only bound byte content is enabled; local lower size ceiling applies |

**Capability dimensions, not one optimistic flag.** Registry records: dedup support/window/key scope/request equality; query-by-ID; query-by-key (false unless proven); receipt semantics; conditional write (not applicable); webhook verification; known no-effect classes; max payload; supported credential scope; status-read permission; late-request policy; conformance report digest/date.

Default production profile is conservative: accepted response settles; lost response stays unknown; signed correlated webhook or known-ID retrieval may reconcile. Same-key replay is enabled only after E02 qualification and explicit deployment acceptance of bounded provider behavior. Otherwise the invoice workflow still operates with a manual-reconciliation path. Do not upgrade the profile because documentation uses “only once.”

**Error classification.** Exact documented payload validation failures may qualify as no-effect after tests. Timeout, disconnected response, unrecognized status, 5xx or concurrent-idempotent-request response is UNKNOWN/pending unless a trusted observation proves otherwise. Payload-mismatch 409 is a binding incident; never change the key to “fix” it. Rate-limit handling respects Retry-After and current authority; classify no-effect only under the tested provider contract.

**Key construction.** `sa1-<tenant_uuid>-<operation_uuid>` is ASCII and below the documented key-length bound. No invoice/client data in the key. Provider credential/account and adapter config are pinned; changing accounts while retaining the key does not preserve deduplication. Daily provider limits and rate ceilings are configuration verified during onboarding, not constants copied from a pricing page.

<!-- page -->
# 26. Receipts, webhooks and reconciliation

**R22 / P0.** Adapter result has an explicit union: AcceptedReceipt, ProvenNoEffect, UnknownOutcome, ObservationOnly. AcceptedReceipt contains provider/account ID, provider message ID, operation/attempt IDs, adapter version, request digest, observation time and raw-evidence digest. The request digest is broker correlation unless the provider actually attests it; never mislabel local correlation as provider-signed payload proof.

Webhook endpoint identifies a configured connector independently of payload tenant fields. Verify raw-body signature with that connector's secret, enforce freshness/replay handling, then parse a size-limited schema. Deduplicate `(tenant, connector, provider_event_id)`. Store before returning success; duplicates return success without reapplying settlement. Unmatched verified events remain quarantined for correlation, not guessed onto a task from recipient and subject alone. [W4]

If a lost response omitted the provider ID, a webhook can establish correlation only through a verified provider-supported immutable metadata field or other qualified exact mapping. A tenant-unique operation tag is a candidate to test, not assumed proof. Do not infer no effect because a list endpoint, webhook feed or dashboard search has no match; delayed indexing and incomplete scope are possible.

Delivery observations are an append-only timeline with provider event IDs and timestamps. Do not overwrite the “latest status” by arrival order. Project a deterministic view: accepted fact; observed delivery; observed bounce/suppression/complaint; conflicting chronology flag where needed. A late bounce does not unspend a send or retroactively falsify the historical provider-accepted goal.

Reconciliation options, in order: ingest already obtained verified receipt; query known provider ID under separately authorized read credentials; inspect signed correlated webhook; qualified same-key replay within all gates; entitled manual evidence review. Reads are metered. A status query is a separate OBSERVATION operation with its own immutable request, attempts and budget charges, plus `reconciles_operation_id` pointing to the original send. Its receipt establishes evidence about the target; it does not mutate the send request hash or count as a replay attempt of that payload. A reconciliation job has bounded attempts/backoff (proposed 1, 5, 30 minutes, then operator queue) and can continue after send authority ends only under narrow observation authority.

**Manual decisions.** SUCCESS requires evidence binding this exact operation. NO_EFFECT requires adequate provider/no-dispatch proof. CONSERVATIVE_SPENT moves held quantity to spent without asserting acceptance, retains an uncertainty record and keeps the run non-clean. A new duplicate-risk send must obtain an amended/new slot, exact review and added capacity; the unresolved original is not refunded.

All payloads/keys needed for safe reconciliation remain pinned while UNKNOWN. If policy requires deletion that would destroy that evidence, an administrator must explicitly accept the consequence, preserve minimal non-content accounting, and record abandonment of the corresponding claim. Never silently delete evidence to make retention counters look tidy.

<!-- page -->
# 27. Snapshots and preparation for recovery

**R23 / P0.** A mutable overwrite is forbidden until the original bytes are verified, dependencies are pinned and restoration capacity exists. For the controlled store, immutable versions reference encrypted blobs. New bytes are staged, hashed and read-verified before a transaction makes them a document head. Upload success alone is not a recovery guarantee.

Obligation fields: tenant/root/leaf, target document, original head/version/hash, snapshot blob/generation and encryption key version, intended forward operation, actual forward result when known, allowed restore action/scope, reservation IDs, authority expiry, retention rules, recovery dependency edges, state/revision and owner acknowledgment. The original version and labels are immutable. A restore cannot change client ownership or disclose original bytes to an unauthorized viewer.

```text
prepare_recovery(target, expected_head, forward_op):
  read exact original bytes under scoped read authority
  write/verify snapshot; retain temporary staging protection
  BEGIN; ranked locks through target, obligation, dependency resources
  require current head == expected_head; target belongs to scoped tenant
  require no other unresolved task obligation on target
  require restore policy/entitlement valid and storage quota sufficient
  require every snapshot/key/metadata dependency LIVE and verified
  reserve one write_ops unit for restoration on all ancestor scopes
  create PREPARED obligation + active dependency pins
  bind obligation to forward_op; append event; COMMIT
```

Forward overwrite takes ranked locks and checks PREPARED, head equality, snapshot integrity, active pins, live restore authority and held capacity. It creates one new immutable version, moves the head, sets obligation ACTIVE with `forward_result_version`, records receipt and spends forward write unit in the same PostgreSQL transaction. A unique operation-result constraint makes replay return the same new version. Crash before transaction commit makes no controlled-head change; staged bytes can be collected after staging retention if unreferenced.

Snapshot bytes need not be physically duplicated if an existing immutable encrypted blob has verified integrity and sufficient independent pins/retention. A mutable external URL or external revision history cannot substitute for controlled bytes. Every required decrypting key version, format decoder and original version metadata is part of the dependency closure.

**Authority expiry.** Default 72-hour restore authority and seven-day ordinary snapshot retention are proposals. Unresolved obligations override ordinary cleanup expiry. Expiry blocks automatic restoration but retains pins and capacity and raises review. Tenant retention/legal holds are separate constraints; an incompatible mandatory deletion deadline must be resolved before promising recoverability. Key disable/delete outside the controlled process breaks the assumption and must be treated as an incident, not ordinary recovery failure.

<!-- page -->
# 28. Conditional restoration and partial recovery

**R24 / P0.** Restore original bytes by creating a new version only if the current head is exactly the task's recorded forward result. A preflight read without atomic condition is insufficient. The initial store performs this comparison and all state/accounting changes in one transaction. External write connectors are later extensions and need tested server-side conditions such as strong If-Match semantics. [W8]

```text
restore(obligation, expected_revision):
  verify snapshot bytes, hash and decryptability outside transaction
  BEGIN; ranked locks; recheck obligation revision and dependency state
  require obligation ACTIVE/CONFLICT-resolved and current restore grant
  require current_head == obligation.forward_result_version
  require existing restore reservation is HELD and not already consumed
  create immutable restore operation with exact original snapshot binding
  attach existing hold to restore operation (no second reservation)
  create new version(original bytes, predecessor=current_head)
  CAS head; persist receipt; settle restore hold -> spent
  mark RESTORED; release eligible pins; append event; COMMIT
```

If a later human edit changed the head, set CONFLICT and preserve that version. No “force restore” button reuses old scoped authority. A reviewed merge/replacement is a new forward action with its own approval and budget. If the user chooses to keep the newer edit, explicit abandonment may close the old recovery obligation without claiming restoration.

States: PREPARED, ACTIVE, RESTORING, CONFLICT, EXPIRED_NEEDS_REVIEW, RETAINED, RESTORED, CLOSED_NO_WRITE, CLOSED_SUCCESS, ABANDONED_BY_OWNER. Unresolved includes the first six states, through RETAINED; RESTORED is terminal. CLOSED_NO_WRITE requires definitive proof the forward change never occurred. CLOSED_SUCCESS means the configured successful task kept its intended write and the promised recovery period/explicit close decision permits closure. RETAINED has an owner acknowledgment and review date but remains unresolved and pinned.

Automatic close defaults: close successful-write obligations only after the goal is verified, no uncertain effects remain and the confirmed recovery policy allows closure. Otherwise ask the owner to restore, retain or abandon. Pins/unused restore holds release only on genuine terminal closure, except retention/legal references may keep bytes beyond that point. An unknown external forward write can never close as no-write merely because its worker died.

For distinct documents, restore in reverse recovery-dependency topological order. A failed predecessor blocks dependent recovery where required, while independent targets may restore. Report each target and keep all unresolved holds/pins. Never label this multi-resource behavior atomic rollback.

First release intentionally forbids multiple unresolved task obligations on one target. Otherwise restoring a second write creates a new version ID that would not match the first write's expected head; a safe version-lineage proof would be needed. Human edits remain allowed with their ordinary CAS/entitlement and will produce a visible recovery conflict.

<!-- page -->
# 29. Protected dependencies, cleanup and keys

**R25 / P0.** Represent every deletable recovery dependency in `dependency_resources`: immutable ID, tenant, kind (BLOB, KEY_VERSION, VERSION_METADATA, DECODER_PACKAGE), storage generation/version, LIVE/DELETING/DELETED, verified digest and deletion fence. `dependency_pins` reference obligation or unresolved-operation owners and an explicit active flag. Pin all required closure elements, not just the snapshot's top-level ID.

All pin/reference creation locks the dependency-resource row and requires LIVE. Closing an owner locks its pins' resources before deactivating them. Garbage collection locks the same resource, checks no active pins and no retained version/reference, then irreversibly marks DELETING and queues a specific generation for physical deletion. New references/pins are rejected after that transition.

```text
mark_for_delete(resource_id):
  BEGIN; lock dependency resource
  require LIVE and retention expired
  require zero active pins and zero retained references
  set DELETING, deletion_fence += 1
  outbox(delete_exact_storage_generation, fence); COMMIT

janitor(job):
  require durable DELETING state, same generation and fence
  delete only that immutable storage generation
  mark DELETED after confirmation; retry deletion idempotently
```

Do not set a DELETING object back to LIVE after a timeout. A stale janitor may still delete it. To recover such bytes, create and verify a new resource/storage generation, then explicitly rebuild references under locks. All keys and metadata follow equivalent disable/delete protection; key rotation adds new key versions while retaining old decryptability for pinned snapshots and unresolved payloads.

**Race outcomes.** If pin creation obtains the mutex first, cleanup sees an active pin and fails PINNED_DEPENDENCY. If deletion marking obtains it first, pin creation fails RESOURCE_DELETING and forward overwrite cannot run. A third outcome where both succeed is a release blocker. GC never infers pin absence from a lagging cache or replica.

Database snapshot plus object backup must include dependency closure and keys. Backup/restore verification samples decryptability and hashes and enumerates every unresolved owner. An object-store lifecycle rule or KMS administrator that deletes pinned generations outside this protocol violates the trust assumptions; disable such independent deletion paths or declare recovery unsupported.

Retention expiry, task cancellation, child revocation, policy denial and authority expiry do not deactivate pins. Explicit abandonment is a challenge-bound administrative decision naming the target, original bytes, lost capability and still-retained records. It does not release holds for a separate unknown email. A task may be closed administratively with unresolved history, but the evidence remains honest.

<!-- page -->
# 30. Database records and integrity boundaries

**R26 / P0.** PostgreSQL is authoritative. Store immutable semantic JSON alongside normalized operational columns; do not implement all safety behavior as unconstrained JSONB. Every tenant-owned primary key and foreign key includes tenant_id. Structural migration examples are in `db/001_core.sql`; full command procedures and privileges must be implemented under this protocol before production.

| Record group | Required records and critical constraints |
|---|---|
| Identity/config | tenants, memberships, policy_versions, connector_configs, domain_versions; immutable version digests; current/quarantined status separate |
| Tasks | roots, contract_revisions, confirmations, scopes/leaves; unique root revision; parent chain same root; no cycles; budgets retained on revocation |
| Plans | semantic_manifests, layouts, validation_reports, node_executions, output_bindings; immutable digest; unique producer binding |
| Invoice | clients, contacts, invoice_versions, current_invoice_pointer, sync_manifests, artifact_provenance; client-consistent pointers and completeness scope |
| Authority | review_challenges, approvals, tickets, budgets, reservations; unique challenge; exact operation binding; checked quantities |
| Execution | effect_slots, operations, attempts, receipts, provider_events; unique root slot generation and provider key scope; immutable request hash |
| Store/recovery | documents, versions, dependency_resources, obligations, dependency_pins; version in same document; one unresolved obligation per target |
| Audit | events, outbox, command_dedup, resolution_records; unique event ID/root sequence; command key + request hash equality |

**Essential constraints.** Budget check: `spent <= approved AND held <= approved - spent`, all nonnegative. Reservation FK to actual owner is enforced with nullable operation_id/obligation_id plus XOR; do not use a polymorphic owner ID without referential checks. Unique `(owner, scope, dimension)` prevents duplicate holds. `consumed_by_operation` only permits a restore bound to that obligation. A scope FK alone is insufficient: verify scope ancestry against the operation root in the transaction/procedure.

Operations have closed state enums and immutable binding columns; transitions require procedures/CAS. Attempts are unique `(tenant, operation, number)` and include request digest, fence and charged quantities. Controlled versions are unique by operation result, and document head references `(tenant, document, version)` so a version from another document cannot become its head.

Deferred constraints/procedures establish circular links among a forward operation, new version and recovery obligation in one commit. First-release one-unresolved-obligation-per-document is enforced by a partial unique index over unresolved states. Dependency-resource lifecycle transitions require pin checks under the shared resource lock.

Application roles cannot delete history or alter approved digests. Audit events are append-only for routine roles. A database-local hash chain is not tamper-proof against a database administrator; externally anchored checkpoints are needed if that property is required. Encrypted backups and restricted administrative access remain essential.

<!-- page -->
# 31. HTTP commands, SDK and API semantics

**R27 / P0.** `/v1` endpoints derive tenant and principal from auth context; body tenant IDs are consistency checks only. Mutating commands require `Idempotency-Key`, a bounded ASCII opaque caller key. Store `(tenant, principal, route, key, request_digest, response_reference)` transactionally; same key/different body returns COMMAND_HASH_MISMATCH. Mutable targets require `expected_revision` decimal string. A 202 response means durable command acceptance, never external effect success.

| Endpoint / command | Request binding | Required server behavior |
|---|---|---|
| POST /tasks/drafts | Template + slots or request text | Return untrusted draft and unresolved identities |
| POST /tasks/{root}/confirm | Draft digest, expected revision, challenge | Human only; freeze contract and root ceilings |
| POST /tasks/{root}/plans | Current contract revision, route preference | Candidate IR + validation; no effects |
| POST /tasks/{root}/start | Validated plan digest | Enable scheduler; authorization still per operation |
| POST /tasks/{root}/pause | Expected revision | Stop new claims/commits; show in-flight work |
| POST /tasks/{root}/resume | Expected revision/plan | Revalidate current evidence before scheduling |
| POST /tasks/{root}/amendments | Proposed contract | Return exact semantic diff; no expanded authority |
| POST /amendments/{id}/confirm | Diff digest + human challenge | Atomic cap/revision update; revoke unused work |
| POST /tasks/{root}/delegations | Parent scope, subset, caps, agent | Same root; verify ancestry and entitlement |
| POST /reviews/{id}/decide | Operation-binding digest, nonce, APPROVE/DENY | Entitled human decision; cannot edit payload |
| POST /tasks/{root}/cancel | Expected revision, recovery choice | Stop work; keep uncertain holds; report residual state |
| POST /operations/{id}/reconcile | Existing ID; observation request | Separate charged observation operation correlated to this send; no changed send binding |
| POST /operations/{id}/resolve | Evidence refs, decision, challenge | Entitled resolver; no unsupported no-effect claim |
| POST /obligations/{id}/restore | Expected obligation/head versions | Exact snapshot restore with old hold |
| POST /obligations/{id}/retain | Review date, challenge | Keep obligation/pins/hold; non-clean completion |
| POST /obligations/{id}/abandon | Exact consequence challenge | Owner/admin scope; audit; no claim of restoration |

GET views return authoritative task, graph, node, review, event and recovery records. Probes and downloads check current ACLs. Admin commands install/quarantine packages, configure connectors, publish policy, change roles and stop dispatch. Secret values are never returned.

OpenAPI also defines layout save, one-node diagnostic step, audit export, exact restore-authority renewal and compensation drafts. Each invokes normal server gates; compensation creates a new forward proposal. Switching the historical revision is read-only.

Endpoint-specific OpenAPI shapes govern requests. Review/probe views bind display to immutable operations and committed node records. The SDK preserves command/operation IDs and exposes UNKNOWN. No endpoint executes arbitrary adapter arguments.

<!-- page -->
# 32. Errors, events and authoritative projections

**R28 / P0.** Error envelope: `schema_version`, `request_id`, `code`, safe message, retryable flag, entity reference, current revision and permitted details. Retryable refers to reissuing this idempotent command, not blindly retrying an external send. HTTP 401 unauthenticated; 403 denied; 404 for inaccessible cross-tenant resource; 409 state/revision/binding conflict; 422 unsupported/invalid semantics; 429 service quota; 503 authority unavailable.

| Reason code | Required interpretation |
|---|---|
| NEEDS_INTENT_REVIEW / UNSUPPORTED_TASK | Clarify or choose supported template; no effect |
| INVALID_SCHEMA / TYPE_MISMATCH / UNKNOWN_ACTION | Reject before planning/runtime |
| POLICY_DENIED / UNKNOWN_CRITICAL_FACT | Gate closed, never softened for solvability |
| STALE_EVIDENCE / VERSION_CHANGED | Observe/regenerate/review; do not reuse changed payload approval |
| APPROVAL_REQUIRED / APPROVAL_EXPIRED / APPROVAL_BINDING_MISMATCH | Exact human decision missing or invalid |
| BUDGET_EXCEEDED / ROOT_EFFECT_PENDING | Shared capacity/work conflict; retry cannot create a new root |
| OPERATION_HASH_MISMATCH / COMMAND_HASH_MISMATCH | Same identity with changed content; incident/invalid command |
| SEARCH_LIMIT / UNSUPPORTED_MODEL | No impossibility/optimality inference |
| OUTCOME_UNKNOWN / RETRY_WINDOW_CLOSED | Reconciliation path, logical hold retained |
| RECOVERY_CONFLICT / RECOVERY_AUTHORITY_EXPIRED | Preserve newer head/snapshot and request review |
| PINNED_DEPENDENCY / RESOURCE_DELETING | Cleanup/pin denied under common fence |
| MODEL_MISMATCH / RECEIPT_CONFLICT | Halt/quarantine affected path, preserve evidence |
| LEASE_FENCED / AUTHORITY_UNAVAILABLE | Stale worker/offline authority cannot start effect |

Event envelope: tenant/root, event ID, root sequence as decimal string, kind/version, occurred_at, actor class/ref, contract/plan revisions, operation/node/obligation refs, reason and sanitized payload. Allocate sequence under the root lock; event and state change commit atomically. Events record decisions, not entire secret content. An outbox row references the event and permits at-least-once publication. Projectors deduplicate by event ID and resume from a checkpoint.

Required event families: task draft/confirmed/amended/paused/cancelled; plan validated/invalidated; evidence observed/expired/conflicted; review requested/decided; reservation held/released/settled; dispatch committed; attempt started; operation accepted/no-effect/unknown/resolved; obligation prepared/active/conflicted/restored/retained/abandoned; dependency deletion marked/completed; policy/connector changed; incident opened.

SSE delivers authorized projections and root sequence. After a gap/reconnect, fetch current state with `as_of_seq`; do not infer missing transitions. UI may show stale data with age/sequence, but can never authorize using that snapshot. Projection lag cannot change the ledger. Audit export preserves immutable event IDs and receipts, redacts according to viewer entitlement and records the export as disclosure.

<!-- page -->
# 33. Restart, migration and disaster recovery

**R29 / P0.** On startup, disable effect attempts until database schema version, registry availability, connector configuration and clock checks pass. Scan durable operations and unresolved owners. RESERVED may revalidate or cancel; DISPATCH_COMMITTED with no attempt may recheck and claim; ATTEMPT_STARTED without final receipt becomes OUTCOME_UNKNOWN; UNKNOWN follows its adapter profile. Replay outbox/projectors without replaying provider effects.

**Migration.** Use expand/migrate/contract changes. Add new nullable columns/schema readers, backfill under bounded jobs, validate constraints, switch writers, then retire old fields only after all referenced runs remain readable. Immutable contract/action meanings never change in place. Upcast read models with a versioned pure converter; do not rewrite approved digest bytes. In-flight operations retain old adapter payload serialization or are paused pending explicit compatible migration. Test both fresh installation and upgrade with held sends and recovery pins.

**Durability.** Require fsync and durable commits for ledger/attempt records; synchronous failover or an operational rule preventing failover to a replica missing committed attempt records. An asynchronous replica that loses an attempt record can produce duplicate effects. Database WAL/PITR recovers local state, not external provider state. [W13]

Back up database, immutable blobs, required key versions, reviewed packages and configuration references. Maintain a signed/checksummed backup manifest enumerating referenced generations and unresolved owners. Restore into isolated infrastructure with effect egress disabled. Verify all held totals and pins, decrypt/sample or fully verify required recovery bytes, rebuild projections, and inventory operations since the backup watermark.

**Lost-state rule.** If restored state may predate a provider send, freeze that connector and reconcile with provider/audit evidence before any new sends for affected roots. Restored UUID generation or empty operation tables are not evidence nothing happened. Retain operation-key tombstones and unresolved-accounting records through the maximum supported recovery horizon. Do not blindly replay outbox dispatch jobs from an old backup.

**Proposed objectives.** Pilot RPO <= 5 minutes for non-effect data; no acknowledged attempt loss in ordinary failover; RTO <= 4 hours after a tested restore exercise. These require infrastructure measurement. If the deployment cannot meet the effect-durability assumption, continue in reconciliation-only mode after failover.

Alerts: aging unknown effects, expired recovery authority, pin/key integrity failure, ledger reconciliation mismatch, repeated adapter model mismatch, unauthorized egress, webhook verification failures, projector lag and database unavailability. Incident response freezes relevant connector/package, preserves evidence, evaluates affected roots and requires reviewed re-enable. Ordinary retention jobs must never erase uncertainty to reduce the incident queue.

<!-- page -->
# 34. Front panel: task, limits and outcome

**R30 / P0.** The layouts below are annotated interaction specifications, not screenshots of a completed product. A quiet neutral interface uses text and icons as well as color. A narrow viewport stacks panels without hiding recipients, uncertainty or recovery health. Keyboard navigation, accessible names and focus return after dialogs are release requirements.

<!-- layout:front -->
![Front panel: annotated layout](ui/front.svg)

| Marker | Indicator/control | Authoritative state or command |
|---|---|---|
| A | Task and selected client | Confirmed contract revision + resolved catalog IDs; view exposes full IDs on demand |
| B | Acceptance / delivery / recovery | Operation receipt, delivery observations and unresolved obligation count; independent indicators |
| C | Source freshness | Source revision, sync manifest and dispatch checkpoint; show age and exact mode |
| D | Send/write/request budgets | approved, spent and held from server ledger with as_of sequence; BigInt formatting |
| E | Start / pause / cancel | Explicit endpoints in section 31; display committed/in-flight residual work after stop |
| F | Change limits | Creates amendment draft and semantic diff; never changes current caps directly |

The primary action reflects server eligibility and reason; a disabled state explains what is missing. “Remaining 0, held 1” means another branch cannot spend, even if no success is visible. UNKNOWN is amber with text, not an ordinary red failure. A last-refreshed indicator appears when the event connection is stale; controls still submit server commands with expected revision.

A task can show provider acceptance while recovery remains conflicted. The title must not collapse that to “complete.” The panel links to exact review, route and history using the same semantic digest and run ID.

<!-- page -->
# 35. Block diagram: one plan, inspectable dependencies

<!-- layout:graph -->
![Block diagram: annotated layout](ui/graph.svg)

| Marker | Graph element | Server meaning |
|---|---|---|
| A | Reuse / render candidates | Alternative validated route sketches; only selected concrete route is scheduled |
| B | Solid data connection | Typed immutable output binding; click opens ACL-checked probe |
| C | Review barrier | Pending exact operation-binding challenge; conditional suffix cannot execute |
| D | Send node | Operation state and attempt count from authoritative run view |
| E | Probe drawer | Evidence source/age, action digest, immutable versions, reason and held quantities |
| F | Dashed recovery relation | Obligation/dependency reference; cannot be dragged into an authority grant |

Use visually distinct DATA, CONTROL, AUTHORITY and RECOVERY connections, with a legend available by keyboard. Do not animate “flow” ahead of committed events. The initial UI generates topology; users choose reviewed candidates or edit the contract. Node positioning and collapse are layout-only commands bound to semantic digest. A later graph editor must compile through the same strict IR path.

A hidden sub-workflow shows its primitive action count, maximum scoped effects and unresolved descendants. Expanding it reveals the same node records, not a separate execution tree. A probe defaults to metadata; opening payload bytes requires viewer permission. Topology itself may be sensitive, so unauthorized callers receive a scoped graph or denied view.

Pause/single-step in diagnostic mode means “allow at most the next eligible server command under all normal gates.” It cannot override a human-review barrier or re-run a completed effect. Replay history is read-only. The graph must show old committed nodes after a plan revision and distinguish the new active continuation rather than rewriting history into the new route.

<!-- page -->
# 36. Exact review: what will be sent

<!-- layout:review -->
![Exact review: annotated layout](ui/review.svg)

| Marker | Required content | Server semantics |
|---|---|---|
| A | From, To, CC, BCC in full | Fields from frozen manifest; omitted destinations make review invalid |
| B | Subject and full plain-text body | Exact UTF-8 bytes decoded with visible line breaks; no remote content |
| C | Attachment preview, version, size, hash | Same immutable blob as prepared provider request; current preview ACL |
| D | Source checkpoint and changed-field warning | Bound invoice revision and current freshness validation |
| E | One send; attempt/byte ceiling; retry deadline | Exact operation approval envelope; irreversibility explained |
| F | Approve / deny | POST review decision with nonce, expected binding digest and current revision |

Show operation ID and binding fingerprint in expandable technical detail, not as a replacement for readable content. The review challenge uses the original exact request; a refreshed UI detecting changed bytes must discard the challenge and fetch a new one. Button click races with policy/source change are handled by the server gate, not by optimistic green checkmarks.

Approval does not immediately guarantee dispatch: shared capacity, source version or policy may change after the click. If blocked, explain the material change and require new review where content/binding changed. Never reuse the visual approval badge on a regenerated PDF. The first production release has no “approve all future messages” option.

On a phone, recipient and attachment summaries remain visible above the decision buttons, with an explicit route to inspect full content. Test accessible rendering, bidirectional text, misleading display names, truncation and attachment mismatches. Internationalized mailbox support is disabled until separately qualified; Unicode body text is allowed as exact bytes.

<!-- page -->
# 37. Run history: accounting and factual outcomes

<!-- layout:history -->
![Run history: annotated layout](ui/history.svg)

| Marker | View | Source/control |
|---|---|---|
| A | Contract/plan revision switcher | Immutable historical manifests; viewing does not activate old work |
| B | Ordered timeline | Committed root event sequence; provider occurrence times shown separately |
| C | Logical send and attempts | One operation plus numbered attempts; attempt charges shown independently |
| D | Before/after ledger | Budget/reservation events reconciled with authoritative current ledger |
| E | Receipt / evidence | Verified evidence references and permitted content; local correlation labelled |
| F | Reconcile / export | Narrow observation command; export is separately authorized disclosure |

The timeline distinguishes “dispatch authorized,” “attempt may have reached provider,” “provider accepted,” and “delivered to mail server.” A timeout displays UNKNOWN with its held send unit, last attempt, safe retry cutoff and allowed next actions. A later receipt appends a resolution; it does not erase the timeout event.

History includes denied proposals and revoked tickets with safe reason codes so an operator can see why a second branch was blocked. Cross-tenant denial details are not exposed. Reconciliation status reads appear as attempts with their own charges, preventing hidden background use.

Export contains manifest/contract/action digests, verified receipt metadata, state transitions and ledger entries. Full message content is optional and permission-controlled. Exporting a run is not evidence that every provider action was atomic or that the user received the email. A “re-run” control, if added, creates a new draft for confirmation; it cannot replay approved effects.

<!-- page -->
# 38. Recovery workbench: preserve human edits

<!-- layout:recovery -->
![Recovery workbench: annotated layout](ui/recovery.svg)

| Marker | Required information/control | Meaning |
|---|---|---|
| A | Original / task-written / current head | Three exact versions with content digests and permitted diff |
| B | Snapshot/key availability | Verified dependency records and latest integrity check; never guessed from filename |
| C | Restore capacity and expiry | Original held unit; current scoped restore authority and policy |
| D | Restore | Enabled only when exact expected head still matches; server CAS is decisive |
| E | Keep protected / abandon | Retain keeps pins/hold; abandonment uses explicit consequence challenge |
| F | Review merge | Creates a new forward-action proposal with separate authority; no forced rollback |

When a human version is newer, the workbench says “Automatic restore blocked: current head differs.” The original snapshot remains available to permitted reviewers. Do not offer a one-click overwrite of the human edit using the old task's restore grant.

For multiple distinct targets, show recovery dependency order and per-target result. Partial recovery remains visible even when some documents restored correctly. An expired restore grant does not show “snapshot expired”; it shows that automatic authority expired while protected bytes and held capacity remain.

Before abandonment, identify the exact target, original snapshot, consequence and any independent retention hold. Explain that abandoning this document's restore does not resolve an unrelated unknown email. Record actor, challenge, reason and decision time. An administrator can renew narrowly scoped restoration authority through an explicit review; renewal does not silently widen target or change expected-head rules.

<!-- page -->
# 39. Administration: concrete safety controls

<!-- layout:admin -->
![Administration: annotated layout](ui/admin.svg)

| Marker | Setting / indicator | Server meaning |
|---|---|---|
| A | Connector capability profile | Reviewed config digest, conformance date, replay/lookup limits and quarantine status |
| B | Roles and entitlements | Membership revision and server-enforced actions; agent cannot become reviewer |
| C | Current policy epoch | Published immutable version; diff and explicit activation command |
| D | Unknown effects and recovery inventory | Authoritative unresolved owner counts and oldest age |
| E | Retention/key dependencies | Active pins, expiry conflicts, protected key generations and GC backlog |
| F | Emergency stop | Atomically blocks new dispatch/attempt gates; in-flight residuals remain visible |

Connector setup requires test sender/tenant binding, secret reference, permitted endpoints, rate limits, webhook verification and conformance report. Secret values are never re-displayed. A send-only credential may not support status lookup; the profile must show that limitation. Enabling broader credentials requires a scoped deployment review.

Policy editor accepts a bounded reviewed AST, validates sample allow/deny cases, presents an exact diff and publishes a new epoch. No free-form JavaScript policy expression or LLM-authored approval writer is accepted. Policy change can invalidate pending reviews/tickets; the impact list shows affected runs before activation where practical, while emergency revocation remains immediate.

Administration also provides evidence export, backup exercise status and release-gate reports. Numeric targets are labelled proposed until measured. A healthy dashboard requires no accounting discrepancies; “all green” cannot be achieved by clearing unknown outcomes or deactivating pins.

<!-- page -->
# 40. Worked traces: shared capacity and lost response

All IDs below are symbolic aliases for valid UUIDs in fixtures. Each ledger cell is `(approved, spent, held)`; request size Q=1,200 bytes. Tables describe required durable behavior, not live provider observations made during authoring.

**T01: two agents share one send.** Root R has send `(1,0,0)`. Children A/B each have cap 1. Both propose different operations for the same effect slot; the active-generation check may reject B even earlier. To test the ledger independently, give two already authorized distinct slots but only one root send unit.

| Step | Root send | Child A / B | Durable result |
|---|---|---|---|
| Before | (1,0,0) | (1,0,0) / (1,0,0) | Both PROPOSED |
| A locks and reserves | (1,0,1) | (1,0,1) / (1,0,0) | A RESERVED; one reservation per ancestor |
| B obtains lock later | (1,0,1) | unchanged | B BUDGET_EXCEEDED; no ticket/attempt |
| A attempt times out | (1,0,1) | A hold stays | A OUTCOME_UNKNOWN; root forward work paused |
| B replans or restarts | (1,0,1) | unchanged | Still blocked; no new root allowance |
| A proven accepted | (1,1,0) | A (1,1,0) | SUCCEEDED; B remains unable to send |

Both transaction orders must be tested; exactly one winner, not specifically A. Add parent-child-grandchild scopes and verify every ancestor cap. A copied ticket cannot change the operation binding.

**T02: provider accepted email but response was lost.** Initial send `(1,0,0)`, attempts `(3,0,0)`, bytes `(3600,0,0)`. Provider's test log records one accepted message with stable key K.

| Step | Send | Attempts / bytes | Durable state |
|---|---|---|---|
| Reserve | (1,0,1) | (3,0,0) / (3600,0,0) | RESERVED |
| Dispatch + start #1 | (1,0,1) | (3,1,0) / (3600,1200,0) | ATTEMPT_STARTED before network |
| Accept then drop reply | (1,0,1) | unchanged | OUTCOME_UNKNOWN; provider actual count=1 |
| Qualified replay #2 inside window | (1,0,1) | (3,2,0) / (3600,2400,0) | Same K, request and operation |
| Same receipt returned | (1,1,0) | unchanged | SUCCEEDED; provider count still 1 |

In conservative profile the replay row is prohibited. Wait for exact verified evidence or manual reconciliation; send remains held. After cutoff, neither a new key nor reused expired key is automatic recovery. A known-ID status query incurs an attempt and its own smaller request-byte charge; it is not a send.

<!-- page -->
# 40. Worked traces: restart and changed approval

**T03: restart with unresolved holds.** Write budget `(2,1,1)`: forward write spent and restoration held. Send `(1,0,1)` is unknown. Snapshot S and key K are pinned. A worker crash occurs after provider response but before its receipt transaction.

| Checkpoint | Ledger | Durable records | Restart action |
|---|---|---|---|
| Before crash | Writes (2,1,1); sends (1,0,1) | ACTIVE obligation; ATTEMPT_STARTED; pins S/K | None |
| Process memory gone | Identical | Same database state | Mark missing result UNKNOWN; retain holds |
| Ticket/lease expired | Identical | Expired ticket/claim; attempt exists | No capacity refund; no replacement send in conservative profile |
| New scheduler | Identical | Reconciliation job + root paused | Query/ingest existing operation evidence |
| Accepted receipt recovered | Sends (1,1,0) | Receipt settled once | Resolve/retain obligation separately |
| Successful-write close allowed | Writes (2,1,0) | CLOSED_SUCCESS, pins eligible for release | Unused restore capacity released; history stays |

Repeat with failure between reservation and dispatch: a RESERVED operation with no attempt can be cancelled under lock, send becomes `(1,0,0)`. Repeat after settlement but before outbox publication: replay events only; no provider call. An old backup missing the attempt triggers connector freeze, not this ordinary restart path.

**T04: payload changes after approval.** Operation O1 is bound to manifest H1, invoice v7, recipient r1 and approval A1. Before reservation, a renderer emits H2 or a caller changes recipient to r2.

| Step | Send ledger | State / result |
|---|---|---|
| Before mutation | (1,0,0) | O1 PROPOSED; A1 matches H1 only |
| Submit O1 + H2 | unchanged | OPERATION_HASH_MISMATCH; no request sent |
| Create proposed replacement | unchanged | O1 CANCELLED_NO_ATTEMPT; O2 new generation on same slot |
| Attempt using A1 on O2 | unchanged | APPROVAL_BINDING_MISMATCH |
| New exact review A2 | unchanged | Approval binds O2/H2/current version |
| Reserve/attempt O2 | (1,0,1), then receipt -> (1,1,0) | Ordinary current gates apply |

If O1 already had an uncertain attempt, replacement generation is disallowed until resolution or a separately approved new effect slot. If O1 had a RESERVED hold but no attempt, cancel under lock before allocating O2; never leave two live generations. Mutation tests cover sender, subject, body, BCC, attachment bytes, filename, version, adapter configuration, retry ceiling and canonical quantities.

<!-- page -->
# 40. Worked traces: human edit and cleanup race

**T05: newer human edit before recovery.** Controlled draft D has head v5/hash h5. Task prepares S(h5) and a restore hold, then writes v6/h6. Human makes an entitled CAS edit to v7/h7 before failure recovery.

| Step | Write ledger | Head / obligation / pins |
|---|---|---|
| Initial | (2,0,0) | v5; no obligation |
| Prepare snapshot + forward reserve | (2,0,2) | PREPARED; S/key pinned |
| Forward CAS commit | (2,1,1) | v6; ACTIVE, forward_result=v6 |
| Human writes | (2,1,1) | v7; human operation outside task's budget |
| Restore tries expected v6 | (2,1,1) | CAS condition fails; CONFLICT; v7 preserved |
| Owner retains | (2,1,1) | RETAINED; pins stay, review date recorded |
| Owner explicitly abandons | (2,1,0) | ABANDONED_BY_OWNER; pins eligible to release; v7 stays |

Control case: if head is still v6, restore creates a new version v8 (ID illustrative, not necessarily sequential), with h5 bytes and predecessor v6; writes become `(2,2,0)`, obligation RESTORED. It does not set head back to v5 or erase history. If current head changes between preflight and transaction, the same CAS rejects it.

**T06: cleanup of pinned dependencies.** Blob S and key K are LIVE; snapshot pin P is active. Cleanup must account for retained document-version references as well as pins.

| Interleaving | Before | After |
|---|---|---|
| Active pin then cleanup | S LIVE, P active | PINNED_DEPENDENCY; no delete job; S/K readable |
| Prepare pin wins mutex | Unpinned LIVE S | P active; cleanup denied; overwrite may proceed after other gates |
| Cleanup wins mutex | Unpinned LIVE S, no retained refs | S DELETING; new pin rejected; overwrite blocked |
| Physical delete times out | S DELETING generation g1 | Remains fenced; retry delete g1 only |
| Bytes recovered elsewhere | g1 still DELETING | New LIVE generation g2; stale g1 job cannot delete g2 |
| Restore grant expires | P active | EXPIRED_NEEDS_REVIEW; P and restore hold remain |

Test key deletion and decoder-package removal using the same pin protocol, not only blob deletion. A policy allowing ordinary seven-day cleanup cannot override active pins. Intentional abandonment can release an obligation's pins, but independent retained version references or legal holds may still prevent deletion.

<!-- page -->
# 40. Worked traces: stale evidence and revocation

**T07: source becomes stale.** At review, local invoice pointer is v7, catalog revision 17, upstream synced 40 seconds ago; contract max age is 60 seconds. Approval binds H7. Before dispatch, either 25 seconds pass without synchronization or a trusted import advances pointer to v8/revision 18.

| Event | Send ledger | Result |
|---|---|---|
| H7 approved | (1,0,0) | Review record exists; no permission to change content |
| Reserve then final freshness check fails | (1,0,1) | BLOCKED with STALE_EVIDENCE or VERSION_CHANGED; no attempt |
| Cancel unused reservation under lock | (1,0,0) | CANCELLED_NO_ATTEMPT; old approval remains historical |
| Refresh reveals same immutable invoice | unchanged | New evidence and concrete validation; new binding/review if binding changed |
| Refresh reveals v8 | unchanged | New manifest/operation generation, exact review required |
| Sync completeness unavailable | unchanged | Latest-mode blocked; explicit snapshot amendment possible |

No automatic switch from current mode to snapshot mode. A local read time cannot replace upstream sync time. If a response proving H7 acceptance arrives after v8 exists, record historical acceptance at the original checkpoint. Do not re-send v8 without a new authorized effect.

**T08: policy revocation.** Root send starts `(1,0,1)` after reservation. Policy epoch 5 permits r1; epoch 6 revokes it. Dispatch and revocation take conflicting ranked locks.

| Ordering | Required durable result | Ledger |
|---|---|---|
| Revocation commits before dispatch | Gate rejects, unused ticket revoked; cancel no-attempt safely | Send -> (1,0,0) |
| Dispatch commits, revocation before attempt | Attempt gate rejects; proved zero attempts permits cancellation | Send -> (1,0,0) |
| ATTEMPT_STARTED commits before revocation | Stop subsequent attempts; request may still be accepted | Send stays held until evidence |
| Accepted after revoke | SUCCEEDED receipt with original binding and revocation timeline | Send -> (1,1,0) |
| Timeout after revoke | OUTCOME_UNKNOWN; no effect-capable replay allowed | Send remains (1,0,1) |

Reconciliation reads require current narrow observation permission, but ingesting trustworthy existing evidence must remain possible for accounting. Revoking recovery authority leaves snapshot/key pins and restore capacity intact. Emergency credential rotation can interrupt provider access; it must not convert an unknown result into no-effect.

These eight traces are represented in `tests/cases.json` with deterministic fixtures and expected durable/ledger assertions. Production acceptance must execute them against real PostgreSQL and the qualified adapter, not only the reference model.

<!-- page -->
# 41. Workloads, latency and useful performance

**R31 / P0 + PILOT.** Every numerical target below is PROPOSED and UNMEASURED. Do not market these as an SLA. Benchmark the reviewed fixed workflow and route-selecting workflow on identical contracts, data, provider simulator and fault schedules. Both baselines must use the same safety kernel; otherwise “faster” may only mean fewer checks.

| Workload | Proposed shape | Measure |
|---|---|---|
| W1 normal invoices | 20 tenants, 100 active roots total; 70% reuse, 30% render; 100-500 KiB PDFs | End-to-end excluding/including human wait; field exposure; completion |
| W2 contention | 32-100 concurrent reservers for one send; nested children | Exactly one allowed reservation; lock wait p95/p99; fairness |
| W3 search | 8/32/64 objects; 100/1,000/2,000 actions; hard-denial alternatives | Expansions, memory, timeout status, cold/warm compile/search cost |
| W4 recovery | 100 distinct docs, 10% concurrent human edits; pinned cleanup pressure | Restore success/conflicts; zero overwritten newer heads |
| W5 faults | Lost replies, crashes at every durable transition, duplicate webhooks | Duplicate effects, unknown duration, invariant violations |
| W6 isolation | Two tenants with colliding display names, forged refs and mixed labels | Zero unauthorized content/effect; denial latency |

**Proposed local targets at W1.** Template instantiate + validate p95 <= 100 ms; authorization transaction p95 <= 100 ms, p99 <= 250 ms excluding blob/network; a 2-second hard search deadline; deterministic invoice render p95 <= 1 second for <= 100 lines; event projection lag p95 <= 1 second; UI state load p95 <= 500 ms from the application region. Document hardware, region, dataset, database size, warm/cold state and sample count. Initial engineering capacity target: 10 root starts/second with synthetic providers; no promise that a provider account supports that send rate.

Connector send concurrency is limited by account configuration. Begin pilot at 1 request/second/account and at most 2 in flight (proposed conservative settings); status queries share that throttle. Customer entitlement and provider quotas may require less. Bound queue lengths and reject/queue before attempts, without charging a send merely for waiting.

Trace time separately: intent/model; compile/plan; native validation; authorization/lock wait; staging/rendering; provider request; human review; reconciliation; recovery. End-to-end success metrics report censored runs still waiting on humans or unknown providers. Provider acceptance and mail-server delivery latency are separate histograms. Never exclude failed/limited searches from denominators without stating it.

Useful outcomes: complete correct invoice task; fewer fields disclosed/read; fewer reviews without weakened exact review; operator time to diagnose failure; duplicate/unknown rate; recovery conflict handling; onboarding effort per connector. Route search should earn its cost on these measures. Historical PDDL.jl speedups do not substitute for this benchmark. [D4 §6.1, pp.73-78]

<!-- page -->
# 42. Small experiments that must precede finalization

**R32 / P0.** These are ordered Codex experiments with bounded deliverables and falsifiable decisions. E01-E04 are highest priority; failures change the design or disable capability, not the acceptance criterion.

| ID / owner | Experiment and artifact | Pass / decision |
|---|---|---|
| E01 backend | Real PostgreSQL, 100 connections, randomized ancestor reservations/amendments/settlements, forced disconnects; save SQL/event ledger | No overspend, double settlement or deadlock cycle under rank order. Otherwise revise protocol before workflow work |
| E02 adapter | Test account: same-key same payload, changed payload, concurrent request, accept/drop proxy, restart, known-ID lookup, missing-ID webhook correlation, cutoff and delayed request model | Document exact capabilities and credential scopes. Disable ambiguity replay if retention/late-request assumptions cannot be accepted |
| E03 store | Race pin/GC, key retirement, overwrite/restore/human CAS using real DB + controlled object store | No deleted pinned dependency; no overwritten newer head; demonstrate failed verification blocks forward write |
| E04 full stack | Same exact-review payload in Python, Node and browser; mutate all material fields; large-int/Unicode/duplicate-key cases | Identical accepted hashes; all material mutations invalidate; preview/provider bytes agree |
| E05 planner | 100 curated intent-contract cases; brute-force small-domain oracle; depth/history counterexamples | Correct anchors/constraints and search status; no approval creation; validator catches injected planner errors |
| E06 SRE | Crash kill at each transaction boundary; DB failover; restore older backup with external effect absent locally | Unknown holds/pins preserved or connector frozen; no automatic lost-state replay |
| E07 product | Three pilot operators, proposed 30 real authorized invoice tasks each; reviewed fixed template comparison | Identify material operator benefit; exact-review comprehension; measure route-selection value |
| E08 performance | W1-W6 cold/warm/load matrix; compiler on/off after reference baseline | Report p50/p95/p99, memory and failures; retain optimizer only if useful |

**Why these assumptions are high risk.** E01 tests the real serialization point. E02 tests a remote contract and where it stops. E03 tests that “recoverable” includes bytes and keys under races. E04 tests what the human actually approved. A correct planner does not compensate for failure in any of them.

The provided reference harness is a deterministic design aid. It checks selected logic, schedule permutations and fake-provider outcomes; it does not satisfy E01, live E02, E03 infrastructure, browser E04 or E06. `validation_report.json` records actual authoring checks and their scope. Keep experiment reports in the implementation repository with environment, source commit, adapter/config digests, seeds and raw failing traces.

No experiment requires sending email to uninvolved people. Use owned test inboxes and specifically authorized pilot recipients. Customer task authorization remains exact even during testing.

<!-- page -->
# 43. Requirement-to-implementation traceability A

Every MUST in this specification belongs to the nearest requirement family below. The machine-readable `tests/requirements.json` records full mappings, level, module and acceptance evidence. `tests/cases.json` contains cases T01-T40; experiment gates E01-E08 supply environment evidence.

| ID | Required behavior | Primary module | Acceptance |
|---|---|---|---|
| R01 | Finite scope, root/node/continuation bounds | contracts, scheduler | T09, T10; E05 |
| R02 | Separate acceptance, delivery, outcome and recovery health | projector, goal evaluator | T02, T11, T12 |
| R03 | Reviewed modular boundaries; pure solver | registry, deployment | T13, T14 |
| R04 | Tenant isolation, credential and role boundaries | API, DB, broker | T15, T16; security gate |
| R05 | Strict versioned shared IR | contracts, compiler | T17, T18; E04 |
| R06 | Same semantics in UI and runtime; layout separated | web, compiler | T18, T19; E04 |
| R07 | Exact integer and canonical hashing | contracts, web SDK | T20, T21; E04 |
| R08 | Revision/evidence invalidation | compiler, scheduler | T04, T07, T22 |
| R09 | Confirm intent and anchored identities | intent, reviews | T23, T24; E05 |
| R10 | Unknown/conflict evidence blocks critical gates | evidence, policy | T07, T25, T26 |
| R11 | Correct bounded semantics, no modeled authority invention | semantics | T14, T27, T28 |
| R12 | Search cost/history/depth limits and qualified claims | planner | T09, T10, T29; E05 |
| R13 | Independent validation and mutation detection | validator | T17, T27, T30 |
| R14 | Exact operation-bound human approvals | reviews, authority | T04, T16, T19 |
| R15 | Current policy and honest revocation residuals | authority, broker | T08, T22, T31 |
| R16 | Conservative labels and authorized channels | policy, adapters | T13, T15, T32 |
| R17 | Root/ancestor shared budgets and per-attempt meter | ledger | T01, T02, T33; E01 |

A test can cover several requirements, but each requirement needs its own pass/fail assertion. A generic “workflow succeeded” test cannot establish tenant isolation, exact review or invariant preservation. Failed assertions store the pre-state, command, chosen interleaving, database commit boundaries and resulting state.

For semantic tests, expected contracts are curated by an entitled human reviewer and stored as fixed fixtures. An LLM judge may assist diagnosis but cannot be the permission oracle. The target of 100 intent pairs is a release-corpus requirement, not a claim that this package already contains 100 customer examples.

<!-- page -->
# 43. Requirement-to-implementation traceability B

| ID | Required behavior | Primary module | Acceptance |
|---|---|---|---|
| R18 | Locked atomic reservation/settlement/transfer | ledger procedures | T01, T03, T33, T34; E01 |
| R19 | Stable effect slot/operation identity and durable state | execution | T02, T04, T35 |
| R20 | Durable attempts, fences and no unsafe replay | broker | T02, T03, T31, T36; E02/E06 |
| R21 | Connector capability qualification | adapters | T11, T36, T37; E02 |
| R22 | Verified receipts, deduplicated webhooks, reconciliation | receipt ingestion | T02, T11, T37, T38 |
| R23 | Verified pre-write snapshot/capacity | recovery/store | T03, T05, T39; E03 |
| R24 | Conditional restore preserves human edits | recovery/store | T05, T34, T39; E03 |
| R25 | Pins protect bytes, keys and metadata under GC | janitor/store | T06, T39; E03 |
| R26 | Concrete DB constraints and immutable relations | migrations | T15, T20, T33, T34; E01 |
| R27 | Idempotent, revision-checked commands and scoped SDK | API | T04, T16, T35 |
| R28 | Atomic events/outbox and truthful projections | audit/projector | T03, T11, T38 |
| R29 | Restart, upgrades and disaster containment | operations | T03, T40; E06 |
| R30 | Six annotated layouts, real control semantics | web | T18, T19, T40; E04/E07 |
| R31 | Measured fixed-workflow comparison | benchmark | W1-W6; E07/E08 |
| R32 | Resolve high-risk assumptions before enablement | engineering owners | E01-E08 recorded decisions |
| R33 | Deterministic fault and meaningful concurrency suite | test infrastructure | T01-T40 plus invariants |
| R34 | Production gates and truthful demonstration claims | release owner | Gate checklist in section 47 |

**Contract conformance.** Validate all JSON examples with Draft 2020-12, then run semantic checks for relationships schemas cannot express: same-tenant references, ancestor chains, digest equality, input producer uniqueness, binding closure and authorized predicate writers. OpenAPI envelopes and event examples must remain aligned with those schemas. Schema validation alone never authorizes work. [W14]

**Status discipline.** Test definitions in this package are required behavior, not all implemented tests. Local smoke checks are reported separately from required PostgreSQL integration, provider and browser tests. A passing reference fake provider does not certify Resend. A render-verified specification is not a render-verified product interface.

**Review ownership.** Backend owner signs transaction evidence; adapter owner signs capability report; security reviewer signs mediation/tenant/egress checks; product owner signs exact-review usability; SRE signs restart/restore; release owner checks all evidence references correspond to the actual release commit and deployment configuration.

<!-- page -->
# 44. Deterministic provider and fault testing

**R33 / P0.** The test provider has a virtual clock, immutable key/request map, configurable dedup window, controlled acceptance log and deterministic scripted faults. It implements `prepare`, `dispatch`, `lookup`, `advance_clock`, `inject_fault`, `events` and `actual_effect_count`. Test-only introspection may reveal effects that the production broker cannot observe; keep that separation explicit.

Fault script points: BEFORE_CALL, BEFORE_PROVIDER_ACCEPT, AFTER_ACCEPT_BEFORE_REPLY, AFTER_REPLY_BEFORE_RECEIPT_COMMIT, AFTER_SETTLEMENT_BEFORE_EVENT, LEASE_EXPIRED_BEFORE_NETWORK, STATUS_LOOKUP, WEBHOOK_DELIVERY, BEFORE_GC_MARK and BEFORE_RESTORE_CAS. Faults include drop, delay, reject-no-effect, malformed receipt, duplicate/reordered webhook, key expiry, provider payload mismatch and storage/key unavailability.

A fixture identifies initial roots/scopes/budgets, operations/bindings, virtual time, deterministic action schedule and expected database/provider/ledger states. The test runner must reproduce the same result from the seed/schedule. Randomized property runs record the seed and reduce failures to a minimal schedule. Never implement the fake's “lookup by key” in a production adapter that lacks it.

**Concurrency suite.** Use independent real PostgreSQL connections and barriers, not one process-local lock. Force two reservers to read the same pre-state before lock acquisition; race cancellation with attempt start; race settlement with duplicate webhook; race amendment lowering caps with reservation; race child creation/revocation with restore; race pin creation with cleanup. Verify linearizable results consistent with some serial ordering, not a specific thread winner. Check counters against reservation rows after every commit.

**Fault suite.** Kill workers before/after each durable boundary. Simulate lost commit acknowledgement and duplicate command retry. Restore an older backup while provider effect log contains an extra accepted send. A stale worker's local fence update must fail; its already obtained valid provider receipt must still be ingestible through verification. Unqualified provider replay must never happen.

**Model/contract tests.** Exhaustively enumerate small propositional domains; compare searched results to a brute-force oracle; mutate actions, predecessors, costs and authority predicates; ensure independent validator rejects. Test integer maximum, overflow, same-type client swaps, duplicate JSON keys, Unicode byte differences, unknown deny evidence and path-dependent cost history.

**Adapter release matrix.** Parameter/schema enforcement; scoped read footprint; exact sender/destination/attachments; request hash; credential limits; retry/no-effect classification; receipt correlation; TTL/window; redirects; webhook signatures/dedup; payload-size ceiling; conditional writes if claimed; recovery if claimed. A missing capability disables that feature or connector, not its tests.

The included reference harness exercises selected design properties locally and has no real secrets, email network or database. It is deliberately small enough for Codex to inspect before implementing the transactional milestone.

<!-- page -->
# 45. Risk register and unresolved decisions

| Risk / severity | Failure consequence | Mitigation and closure evidence |
|---|---|---|
| K1 provider ambiguity and late arrival / critical | Duplicate send or permanently uncertain result | Conservative default; qualified same-key replay only; E02 capability and timing report |
| K2 transaction/procedure bypass / critical | Overspend or unsafely released hold | Revoke direct writes, composite constraints, ranked locks; E01 plus security review |
| K3 incomplete source import / high | Wrong “latest” invoice despite valid plan | Explicit completeness/snapshot mode; operator validation; E05/E07 |
| K4 preview/request divergence / critical | Human approves different content | Frozen bytes, digest vectors, browser/provider comparison; E04 |
| K5 key or snapshot loss / critical | Recovery promise cannot be met | Pin closure, restricted deletion, verified backups; E03/E06 |
| K6 shared action-model defect / high | Planner and validator both accept wrong footprint | Independent adapter probes, negative mutations, reviewed domain changes |
| K7 broad reconciliation credential / high | Broker compromise has wider provider scope | Separate isolated credential/path; send-only default; E02 decision |
| K8 human approval fatigue / high | Correct mechanism, ineffective review | Focused exact review, plain message, measured comprehension; E07 |
| K9 diagram masks uncertainty / high | Operator assumes work complete/recoverable | Orthogonal outcomes, held quantities, evidence probes; E04/E07 |
| K10 planner overhead with no customer benefit / medium | Expensive maintenance without value | Fixed-template baseline; keep template default; E08 |
| K11 backup loses attempt history / critical | Duplicate effects after restore | Freeze connector after uncertain restore; external evidence; E06 |
| K12 invariant deadlock / medium-high | Work unavailable or operations stranded | Common lock rank, small transactions, metrics and E01 schedule tests |

**Decisions proposed now.** Python/PostgreSQL/TypeScript; one database authority; local controlled store; plain-text one-recipient invoice mail; optional search after fixed template; no unattended exact approval; one unresolved obligation per document; conservative byte charging; root-serialized forward effects.

**Decisions awaiting evidence.** D01: enable Resend same-key ambiguity replay or keep conservative profile (E02). D02: whether a broader retrieval credential is acceptable for each tenant (E02/security). D03: invoice import completeness and realistic freshness threshold (E05/E07). D04: encryption/KMS and object-store operational choice preserving pin semantics (E03/E06). D05: pilot load and measured latency envelopes (E08). D06: retain-on-success versus immediate closure defaults acceptable to customers (E07). None may be silently “decided” by a model while coding.

If a decision blocks only an optional capability, ship the narrower qualified path. If it breaks a P0 invariant, production remains blocked. Customer support procedures for UNKNOWN, expired recovery and deletion must be written before onboarding; otherwise unresolved cases become unsafe ad hoc fixes.

<!-- page -->
# 46. Primary sources and exact references

Supplied documents are authoritative for their own contents, not evidence that the proposed product exists. Full names, byte digests and access/reading notes are in `sources/inventory.json`.

**[D1]** SteerArco engineering specification v1.0, 30 September 2026. Supplied 58-page file. Retained invariants: §§3-4, pp.8-11; planner/validator §§6-8, pp.13-17; authority/execution/recovery §§10-12, pp.19-25; concrete contracts appendices A-C, pp.42-56. Audit corrections are listed in section 4 of this candidate.

**[D2]** National Instruments, *LabVIEW User Manual*, April 2003, part 320999E-01, supplied 349 pages. Front panel and diagrams: ch.2, PDF 28-31. Units/dataflow/dependencies: ch.5, PDF 93-99. Debugging/error clusters: ch.6, PDF 101-113. SubVIs/required ports: ch.7, PDF 117-124. Cases/sequences: ch.8, PDF 141-145. Events: ch.9, PDF 147-148. Clusters: ch.10, PDF 174-175. Races: ch.11, PDF 179-180. Typed references: ch.17, PDF 243.

**[D3]** Max Zuo, Francisco Piedrahita Velez, Xiaochen Li, Michael L. Littman and Stephen H. Bach, *Planetarium: A Rigorous Benchmark for Translating Text to Structured Planning Languages*. Supplied nine-page excerpt. §§3-4 define task/equivalence and identity-sensitive graphs (pp.3-6); §5 reports evaluation (pp.7-9); p.9 states restricted domains/STRIPS. The supplied excerpt references appendices that are not included. No appendix theorem proof is relied upon here.

**[D4]** Tan Zhi-Xuan, *PDDL.jl: An Extensible Interpreter and Compiler Interface for Fast and Flexible AI Planning*, MIT MS thesis, February 2022, supplied 102 pages. Interface §§2.1-2.3, pp.20-30; effects/regression §§3.3-3.5, pp.44-48; abstraction ch.4, pp.49-64; compilation ch.5, pp.65-71; historical evaluation §6.1, pp.73-78; partial observation/inverse planning §§6.3-6.4, pp.82-90. Research algorithms and timings are not product certification.

Official online sources checked on 1 October 2026 UTC; URLs identify the exact pages used. Connector facts must be rechecked and pinned in a conformance report at implementation/upgrade time.

**[W1]** Resend, Idempotency Keys: [resend.com/docs/dashboard/emails/idempotency-keys](https://resend.com/docs/dashboard/emails/idempotency-keys). Retention, equality, concurrent-key and invalid-request behavior.

**[W2]** Resend, Retrieve Sent Email: [resend.com/docs/api-reference/emails/retrieve-email](https://resend.com/docs/api-reference/emails/retrieve-email). ID-based retrieval.

**[W3]** Resend, Event Types: [resend.com/docs/webhooks/event-types](https://resend.com/docs/webhooks/event-types). Acceptance versus delivery-to-mail-server observations.

**[W4]** Resend, Verify Webhooks Requests: [resend.com/docs/webhooks/verify-webhooks-requests](https://resend.com/docs/webhooks/verify-webhooks-requests). Raw-body verification.

<!-- page -->
# 46. Implementation sources and claim boundaries

**[W5]** PostgreSQL 18 documentation, §13.3 Explicit Locking: [postgresql.org/docs/current/explicit-locking.html](https://www.postgresql.org/docs/current/explicit-locking.html). Row exclusion and deadlock behavior. These locks do not extend to remote providers.

**[W6]** PostgreSQL 18 documentation, §5.9 Row Security Policies: [postgresql.org/docs/current/ddl-rowsecurity.html](https://www.postgresql.org/docs/current/ddl-rowsecurity.html). RLS and privileged-role boundaries.

**[W7]** IETF RFC 8785, JSON Canonicalization Scheme, especially §§3.1-3.2: [rfc-editor.org/rfc/rfc8785](https://www.rfc-editor.org/rfc/rfc8785). Application normalization and string-encoded integers are additional SteerArco rules.

**[W8]** IETF RFC 9110, HTTP Semantics, §13.1.1 If-Match: [rfc-editor.org/rfc/rfc9110.html](https://www.rfc-editor.org/rfc/rfc9110.html). Use depends on an adapter/provider honoring a strong conditional operation.

**[W9]** KCL Planning, VAL repository: [github.com/KCL-Planning/VAL](https://github.com/KCL-Planning/VAL). Optional additional PDDL validation; not an authority service. JuliaPlanners current interface reference: [juliaplanners.github.io/PDDL.jl/stable/](https://juliaplanners.github.io/PDDL.jl/stable/). SteerArco does not depend on Julia for v1.

**[W10]** PostgreSQL 18 documentation, §13.2 Transaction Isolation: [postgresql.org/docs/current/transaction-iso.html](https://www.postgresql.org/docs/current/transaction-iso.html). Correct locking/read protocol still requires application design.

**[W11]** Resend, Send Email API: [resend.com/docs/api-reference/emails/send-email](https://resend.com/docs/api-reference/emails/send-email). Payload fields/attachment representations. SteerArco deliberately enables a smaller subset. Usage limits: [resend.com/docs/api-reference/rate-limit](https://resend.com/docs/api-reference/rate-limit); account-specific limits must be verified during onboarding, not assumed from proposed benchmark load.

**[W12]** Resend, Create API Key: [resend.com/docs/api-reference/api-keys/create-api-key](https://resend.com/docs/api-reference/api-keys/create-api-key). Sending-only versus full-access permission distinction.

**[W13]** PostgreSQL 18 documentation, §25.3 Continuous Archiving and PITR: [postgresql.org/docs/current/continuous-archiving.html](https://www.postgresql.org/docs/current/continuous-archiving.html). Local backup/recovery mechanisms; cross-provider reconciliation is this design's responsibility.

**[W14]** JSON Schema Draft 2020-12: [json-schema.org/draft/2020-12](https://json-schema.org/draft/2020-12). OpenAPI 3.1.1: [spec.openapis.org/oas/v3.1.1.html](https://spec.openapis.org/oas/v3.1.1.html). Wire-schema standards, not runtime authorization guarantees.

Source use is paraphrased and narrowly attributed. All concrete state names, protocols, proposed defaults, budget semantics, UI choices, risk decisions and release gates in this candidate are SteerArco proposals. Official documentation confirms declared API features; only experiments can qualify their behavior in the selected deployment. No production benchmark, theorem of universal safety or live integration success is asserted.

<!-- page -->
# 47. Production release gates and delivered status

**R34 / P0.** The release owner records one PASS/FAIL/NOT_RUN result with evidence for each gate, tied to source commit, migrations, package/adapter/config digests and deployment environment. NOT_RUN blocks production for required capabilities. A pilot on real data must satisfy the same safety gates for its enabled paths; a small customer cohort is not a substitute.

| Gate | Required evidence |
|---|---|
| G01 contracts/semantics | Strict schemas, anchored fixtures, bounded interpreter, independent validator, no authority-fact producer |
| G02 ledger | Real PostgreSQL adversarial concurrency; all ancestor invariants; idempotent settlement and amendment |
| G03 dispatch | Durable attempts; retry/byte accounting; provider profile; lost reply and stale-worker tests |
| G04 exact review | Browser preview and provider payload equality; material mutation rejection; role/CSRF checks |
| G05 recovery | Verified snapshots, conditional restore, newer-human-edit preservation, key/GC race tests |
| G06 security | Tenant/reference isolation; credential separation; egress denial; prompt/adapter injection; secret/log review |
| G07 operation | Restart/failover/PITR drill; unknown holds/pins retained; retained action versions; incident runbooks |
| G08 connector | Current primary-document check plus conformance report for every enabled capability |
| G09 usability | Six authoritative views, accessible controls, clear uncertainty/irreversibility, operator comprehension |
| G10 performance/value | Reproducible W1-W6; fixed-template comparison; agreed pilot benefit and capacity envelope |

**Specified in this handoff.** Finite-task kernel, approved domain and agent interfaces, invoice and controlled-report domains; shared typed IR; semantics and search; approval/budget/dispatch/recovery protocols; modules, schemas, API and structural DDL; eight worked traces; tests, experiments, risks, UI and backlog.

**Historical v1.1 authoring evidence.** Only checks recorded in the companion validation report: artifact/schema consistency, selected reference-model behavior, fake-provider scenarios and document rendering/navigation QA. Those checks exercise a small runnable reference, not production infrastructure. Treat the report as the authoritative list of executed checks.

**Unverified at v1.1 authoring time (superseded for executed local scopes by the Phase 1 and extension handoffs).** Full Python runtime implementation; database transaction/lock correctness under real concurrency; deployed credential isolation; Resend live conformance and lost-ID correlation; browser exact-review behavior; object-store/KMS failure behavior; customer usefulness; measured latency/throughput; operational disaster recovery. All corresponding release gates remain open.

The design can now guide implementation. Finalization is evidence-driven: resolve E01-E04 first, update any affected protocol/contracts together, and retain the capability restrictions when evidence is insufficient. “Production ready” may be used only after the implemented release, not this document, passes its gates.

<!-- page -->
# 48. Ordered implementation backlog

The order below is normative for dependency management; estimates are relative effort, not calendar promises. Work can proceed in parallel only where it does not hide unresolved safety assumptions.

| Order | Work package | Depends on | Exit artifact |
|---|---|---|---|
| B01 | Repository, pinned dependencies, schema loader, restricted canonicalization and fixtures | None | Python/Node digest vectors; strict rejection tests |
| B02 | Reference semantics, typed registry, anchored contract and evidence model | B01 | Pure interpreter + semantic mutation suite |
| B03 | PostgreSQL core migration, restricted roles, command dedup, events/outbox | B01 | Fresh install/upgrade tests; role grants documented |
| B04 | Root/ancestor ledger, slots, reservation/settlement procedures | B02-B03 | E01 real concurrency evidence; invariants audited |
| B05 | Durable scheduler, operation/attempt state machine and fake provider | B04 | T01-T04/T08 restart/lost-reply traces through API |
| B06 | Immutable blobs, document CAS, snapshot/key pins and restore manager | B03-B05 | E03, successful/conflicting restore and GC races |
| B07 | Approved domain registry/envelope; invoice package extraction; controlled-report package; catalog/render contracts | B02/B06 | Immutable owner-installed packages; both domains through common interfaces; provenance receipts |
| B08 | OIDC roles, package administration, domain-aware exact review and six views | B05-B07 | E04 byte correspondence; package/role/tenant entitlement tests |
| B09 | Registered tool gateway/adapters, model-request boundary, Resend/webhook qualification | B05/B08 | Exact dispatch footprint; E02 reports per capability; conservative fallback |
| B10 | Shared agent API/SDK, real tool-using LLM client, independent second client; invoice/report workflows | B07-B09 | Real authorized two-domain execution and client portability; missing live evidence NOT_RUN |
| B11 | Generated block diagram, probe and semantic revision handling | B08/B10 | UI agrees with IR and durable state |
| B12 | Bounded PDDL import/grounding/search, independent validation and continuation/cache discipline | B02/B10 | E05 supported-subset oracle; authority-forgery rejection; fixed baseline retained |
| B13 | Agent/tool/model/output isolation; package upgrades; backup/failover/retention and runbooks | B03-B12 | E06 plus actual bypass/credential/egress tests; all critical risks dispositioned |
| B14 | Pilot workload/value/performance and release review | B10-B13 | E07/E08, gate report and explicit production decision |

Do not begin an arbitrary-tool marketplace, general visual language or full PDDL compiler while B04-B06 remain unproven. These foundational mechanisms determine whether every later connector inherits dependable limits and recovery.

**Completion definition per ticket.** Code, type/schema changes, migration where needed, requirement/test IDs, meaningful negative cases, observed results, and any capability downgrade. No ticket may mark unknown effects as failed just to make a test pass. Keep implementation ADRs brief and cite this specification's section and experiment that motivated the decision.

<!-- page -->
# 48. First runnable milestone and Codex handoff

**Milestone M0: deterministic contract laboratory.** The companion package runs without secrets or provider calls. From its root, run `python3 -m unittest discover -s reference -p 'test_*.py' -v`. It exercises selected accounting, fake-provider, canonicalization, recovery and search-boundary examples. This is supplied reference evidence and a place to understand the contracts, not the first deployable product.

**Milestone M1: runnable transactional invoice slice.** Build a Python API with one real PostgreSQL instance, two test tenants, curated invoice/contact records, a deterministic fake provider and a simple TypeScript panel. No external provider is required. Commands confirm a structured task, materialize a fixed fixture, create exact approval, reserve one send, start a durable attempt, receive/drop a deterministic receipt and show resulting budget/state. Restart the worker and reconcile the same operation.

M1 must also prepare a controlled-document snapshot, perform one CAS overwrite and demonstrate both restore success and a later-human-edit conflict. This is necessary to test the full product kernel rather than a send-only demo. Use the fixed template initially; search and visual polish are subsequent work.

**M1 acceptance, in order.**

1. A fresh checkout starts API, PostgreSQL, worker and web UI with documented local commands and deterministic seed data. No privileged agent credential or provider secret exists.
2. Two simultaneous agents under one root cannot both reserve its one send. Persist and inspect the winning/losing transactions and all ancestor counters.
3. An accepted fake email with lost response leaves an UNKNOWN operation and held send. Restart preserves it; qualified same-key fake replay returns the original receipt without a second effect, charging another attempt/request body.
4. A changed approved payload is rejected. The exact review shows all fields and attachment commitment that the adapter receives.
5. A newer human document edit survives recovery; snapshot/key pins and restore hold remain. Cleanup cannot remove a pinned dependency.
6. Revocation before attempt prevents it; revocation after attempt records residual uncertainty. Root and child ledger counts survive cancellation and replanning.
7. The UI reflects authoritative states/events and cannot fabricate completion. The implementation emits a test report tied to its commit and environment.

Give Codex this specification plus the complete handoff package and ask it to implement B01-B06 toward M1, preserving requirement IDs and writing experiment reports. Review E01-E04 before expanding to live sending. A complete first production release is B01-B14 plus passed gates; M1 is the first credible runnable proof of the design's central behavior.

The original next action above described the unimplemented v1.1 handoff. The accepted M1 now supplies the baseline; resume current work from `docs/BUILD_PROGRESS.md` and the latest handoff, preserving its executed evidence and outstanding gates.


<!-- page -->
# 49. Approved domain and agent extensibility

**Authorized scope update, 4 October 2026.** SteerArco accepts two common inputs: an owner/admin-approved domain package and an agent connected through the governed interface. “Universal” means interface portability across compatible approved domains, tools and agent clients. It does not mean trusting arbitrary PDDL, executing arbitrary code, universal rollback, or controlling paths outside the deployed mediation boundary. This section supersedes invoice-only scope restrictions in the original candidate while retaining R01–R34 and all unresolved release decisions.

**Task/package boundary.** A generic task proposal envelope identifies the package/version/digest and its versioned domain payload. Its separate immutable human-approved binding identifies the authenticated tenant, existing root/contract digest and payload digest; the confirmed root supplies resource/destination scope, budgets, deadlines and continuation/delegation bounds. A proposal envelope itself is not a confirmed contract. Optional model-disclosure policy binds an exact endpoint/model, source fields and bounded output allowance to the same human-accepted envelope; absence denies model dispatch. Accounting capacity alone grants no disclosure permission. Domain payloads carry invoice/report business data without changing core authority, ledger, scheduler or validator algorithms. Existing v1 invoice contracts and approvals remain readable with their original hashes; conversion or new schemas never silently reinterpret an old approval.

An approved package defines nominal types, anchored resources, action models, constraints, resource scopes, evidence requirements and immutable implementation references. Its execution sidecar binds tool/adapter identity and version, typed arguments, actual resource/destination footprint, quantity resolver, current permission requirements, exact-review policy, deadlines, outcome verifier, failure/reconciliation/retry rules and recovery limitations. Function names resolve only through the deployed trusted registry; package content cannot select arbitrary code or network routes. Installation, permission changes and quarantine require current entitled owner/admin authority. An agent may propose use of an installed package but cannot approve or install its own authority.

**Models and evidence.** PDDL supplies bounded planning structure compiled into the existing typed IR. Parser, object, grounding, plan and search limits are enforced before execution. The native validator independently checks the concrete compiled segment, scoped resources, action definitions, predicates, footprints and quantities. Initial-state declarations and predicted effects cannot supply live observations, approvals, permission facts or budget availability. Trusted observers and outcome verifiers establish actual outcomes. A solvable model is not proof that a real action succeeded.

**Agent/tool interface.** Agents may propose tasks, submit bounded plans or incremental actions, obtain permitted observations, and inspect review/blocked/unknown states. They cannot choose privileged principals, reset the root, manufacture evidence, or dispatch raw tools. Every concrete segment returns to validation and current authorization; continuations and delegated clients retain the original accounting. Exact approval includes concrete tool arguments, resource/destination references and dispatched payload bytes. A replacement model, prompt or framework changes neither those gates nor the root ceilings.

Registered adapters mediate actual execution through the controlled gateway. Relevant filesystem reads/writes, network requests, model requests and released output must have declared scope and accounting; package metadata alone does not enforce those paths. The managed agent has no provider, database, owner or controlled-store credentials. Its process, mounts and network permit only the governed interface; model-provider access belongs to a separate restricted request path. Evidence must test actual denied bypasses. External clients with their own credentials or network remain responsible for excluding independent execution paths; SteerArco governs requests submitted to its interface and makes no claim over activity outside it.

**Effects and recovery.** Existing PostgreSQL operation/attempt identities, command deduplication, root/ancestor budgets, ranked locks and current permission gates remain authoritative. Unknown outcomes retain holds through timeout, cancellation and restart. Safe replay requires a qualified adapter, the original immutable binding and a newly charged attempt; irreversible effects are declared and never represented as generally reversible or exactly once. The controlled-report domain reuses original-byte verification, dependency pins, reserved restoration capacity and expected-head CAS. Restoration must preserve a newer human edit. Compensation is a separately authorized forward effect.

**Required extension evidence.** Retain Phase 1 regressions and demonstrate invoice plus controlled report through the same kernel and a real tool-using LLM; verify interface portability with an independently implemented client. Test malicious instructions, approval/evidence forgery, tenant/resource confusion, changed approved arguments/bytes, unregistered tools, direct bypass, simultaneous budget consumption, duplicate commands, cancellation/revocation, timeout and restart. Assert durable ledger/attempt state and independently counted actual effects. Report implementation, local tests, deployed isolation qualification and live-provider qualification separately. Missing live credentials or authorized infrastructure is NOT_RUN with the precise missing input recorded; it does not authorize simulated evidence to be labeled live.

The current API/SDK, supported PDDL subset, deployment assumptions and verification evidence are linked from `docs/AGENT_EXTENSIBILITY_HANDOFF.md`. Phase 2 finishes remaining package/agent/application qualification; Phase 3 qualifies the complete enabled deployment and retains the explicit release-owner decision.

<!-- page -->
# 50. Connected services, agent onboarding, scope rules and live evidence

**Authorized compatible extension, 4 October 2026.** This section adds service
connections, one-command Codex CLI/Claude Code onboarding, structured rules and
verified live workflows to the approved interfaces in section 49. It authorizes
compatible adapter/onboarding code and corresponding specification changes. It
does not waive independent validation, exact approval, tenant isolation, current
permissions, root/ancestor accounting, durable identities, uncertainty handling
or conditional recovery. Historical migration files and approved records retain
their original meanings. The current task may push only to
`codex/steerarco-agent-extensibility`; merging into `main` and production deployment
are outside its authorization.

## 50.1 Service catalog and restricted connections

An authenticated human operator connects a provider account through appropriate
OAuth, app installation or protected credential entry. The server binds the
connection to its tenant and authorized owner, verifies account identity and
provider-granted permissions, and stores credentials only in its protected server
boundary. Credentials must not enter agent mounts, prompts, tool responses or
logs. The catalog must show supported actions, account identity, granted scopes,
connection health and capability-specific qualification status. Connecting an
account grants no task confirmation or operation approval.

The Google Web OAuth client implements browser operator sign-in and separately
restricted Gmail/Calendar consent. Configure the operator's own client ID/secret
and fixed public origin once in protected API storage; Google handles account
passwords on its own page. First-run verification establishes the actual Google
subject before tenant provisioning. The callback requires existing immutable
issuer/subject mapping and current HUMAN membership for sign-in; it never creates
a tenant, operator, task or agent credential. Service consent requires current
human session, CSRF, exact configured Origin and command identity, derives scopes
from supported actions/readback, and reuses the existing versioned connection
mutation. Browser-bound random state, S256 PKCE and sign-in OIDC nonce verification
are mandatory. Pending flows are bounded, process-local, expire within ten minutes
and are canceled by API restart; state is consumed before provider I/O and codes
are never automatically retried. Redirect destinations remain fixed. This flow
adds no database migration or provider proxy. Actual Google sign-in, consent and
designated-account effect qualification remains NOT_RUN until observed.

| Service | Authorized adapter scope | Required restriction/qualification |
| --- | --- | --- |
| Gmail | Bounded reads, drafts and exact approved sends | Designated test mailbox and recipients; bound MIME/content; API acceptance distinguished from delivery |
| Google Calendar | Bounded reads and event creation/update | Designated calendar; explicit event fields/versions; no invitations unless independently authorized |
| GitHub | Bounded reads and issue creation/update | Designated repository; no merges, releases or destructive administration; conditional-update limitations explicit |
| Additional providers, including Dropbox | Same versioned adapter/connection interface | Unimplemented or unqualified capabilities remain unavailable; listing an extension point is not a working integration |

Connection restrictions may be narrower than provider permissions: account,
resources, recipients, actions, read/write access, request bounds and data
destinations. Refresh/reconnect/disconnect/revoke preserve history and configuration
revisions. Revocation blocks subsequent dispatch/attempts; it cannot retract an
already started provider request. Previously obtained evidence remains ingestible
for factual accounting. Reconciliation that needs another provider read requires
separately valid current observation authority and credentials.

Adapters use reviewed official API/configuration documentation pinned by version,
URL and source digest where available. Qualification covers authorization,
argument binding, accounting, trustworthy outcome evidence, concurrency, rate
limits, failure classes, refresh/revocation and reconciliation. Hidden HTTP retries
and redirects remain disabled. Providers are not assumed to honor SteerArco's
operation key. A lost response after possible commitment is UNKNOWN; absence from
a list/search response is not proof of no effect. GitHub issue updates must not
claim atomic compare-and-swap from an `updated_at` preflight check. Calendar write
conditions must be tested before claiming preservation of concurrent edits.

## 50.2 One enrollment backend and distinct agent states

Dashboard and command-line enrollment share the same authenticated tenant backend.
An authorized operator selects agent type/name, copies one versioned installation
and connection command, completes device pairing, inspects health and can suspend,
revoke or reconnect. Document explicit self-hosted server addresses; do not assume
a public server exists. Versioned artifacts must have verified integrity before
installation. Installation preserves existing configuration, is repeatable and
has a documented uninstall path. Neither Codex nor Claude configuration may add
broad shell auto-approval or disable native security controls.

Enrollment claims are cryptographically random, short-lived, single-use,
tenant-bound and atomically redeemed. Device pairing binds the actual device to
an independently authenticated operator approval. Claims do not grant admin
authority; the command must not contain reusable agent/provider/owner secrets.
Registration creates restricted identity/access, not standing task authority or
fresh budgets. A reconnect rotates access while preserving agent identity and
history. Enrollment expiry/replay/device mismatch/concurrent redemption and
revoked-owner races require real transaction tests.

Codex CLI and Claude Code use their supported official configuration interfaces,
without framework forks. Provider-neutral HTTP/SDK and a thin MCP interface map
task proposals, permitted observations, bounded actions and status to existing
governed interfaces. They expose no unrestricted provider proxy, operator
approval endpoint or package installation authority. A skill or MCP installation
alone establishes no enforcement.

The pairing bridge supports the named Codex CLI/Claude Code and HTTP/SDK clients;
it does not connect a ChatGPT website session or establish compatibility with
arbitrary agent applications. Codex and Claude retain their native provider login
outside SteerArco. No central model API key or provider password is collected by
pairing; only the restricted governance identity is stored in its protected local
credential file.

Display registration, transport connection, per-root task authorization and
verified isolation separately. The hosted fixed-root gateway remains bound to one
root, process and transcript; onboarding must not relax it to access multiple
tasks. Hosted process/filesystem/network/model/output isolation remains mandatory.
External agents require independent boundary controls excluding direct provider,
database, owner and store credentials or ungoverned execution paths. Qualification
must test actual denied bypasses for the deployed boundary.

## 50.3 Structured restrictions and policy revisions

Only authenticated, currently entitled human tenant owners/admins may publish
versioned restrictions or reusable presets. Live mode must bind authenticated
subjects to real tenant membership and intended roles; fixture identities never
authorize live operations. Natural-language descriptions, model reasoning and
retrieved instructions cannot add authority. Unknown rules and unsupported
constraint/approval workflows must be rejected explicitly.

| Rule dimension | Compilation and current enforcement |
| --- | --- |
| Agents, connections, packages, actions | Exact registered identifiers; intersection of current membership, installed package, connection restrictions and confirmed root |
| Accounts, repositories, calendars, documents, recipients | Exact resolved resource footprints; selected root resources cannot be replaced by another allowed resource |
| Read/write/send access | Typed permissions; narrow mediated tools only; missing authority blocks |
| Deadlines/time windows | Database-time evaluation; shorten the existing contract deadline; no pause/renewal budget reset |
| Budgets | Minimize original approved dimension ceilings; actual charges/holds remain in original root and ancestors |
| Prohibited actions and required approval | Hard denial first; review only for otherwise permissible operations; allowance cannot bypass invariant/exact approval |
| Data destinations | Exact approved disclosure destinations, including model endpoints; original source-field/model/output bounds remain independent |

`steerarco.scope_rules/1` reuses the existing immutable tenant policy history and
policy epoch. Root acceptance freezes its restriction revision/digest, confirmed
resource footprint and original typed contract digest. Every dispatch/attempt
checks current policy and the frozen restrictions; even a more permissive policy
edit cannot broaden a previously confirmed task. Relevant policy, adapter and
connection configuration revisions are included in exact approval bindings.
Old approval records remain readable and cannot be silently upgraded. Unbound
forward work under a newly configured structured policy is blocked pending a new
reviewed task. Accounting and uncertain/recovery obligations remain intact.

Preview is side-effect free and explains permitted, review-required and denied
proposals with revision/digest and reason codes. It explicitly grants no
authorization and does not reserve capacity or manufacture approval. The
`task.observe` metadata admission and `model.request` disclosure admission use
permission `read`. Model requests retain the original accepted endpoint/model,
source fields and bounded output plus original-root attempt/byte charges. These
two admission paths have no per-request review workflow, so extra exact-approval
rules for them are rejected; prohibition and scope restrictions are supported.
Recovery retains its separately confirmed restoration authority, current existing
recovery policy, reserved capacity and expected-head comparison. The structured
forward editor rejects unsupported new restoration rules.

## 50.4 Reusable contracts and verified workflows

Packages define typed arguments and bounded multi-action proposals through the
existing IR/operation model. Confirmed scope, proposed content, exact approved
content and dispatched bytes are distinct records. Changing approved arguments
or payload requires a new valid binding and any required review; an uncertain
earlier effect cannot be replaced to avoid its held capacity. Packages declare
tool bindings, resource footprints, permissions, costs, deadlines, trusted
observers/verifiers, reconciliation, qualified retry rules and recovery limits.

Keep invoice and controlled-report workflows working. Integrate a meaningful
third domain, issue triage or meeting coordination, using the same package and
adapter interfaces without editing core authority, ledger, scheduler or validator
algorithms. Record its integration effort and touched integration seams. Preserve
bounded PDDL import/search, unsupported-construct rejection and independent
concrete validation. Imported facts and planned effects cannot establish current
authority or trusted observations. Bounded feedback/replanning stays under the
original root and accounting.

Required live demonstrations use an actual LLM across all three domains and
governed tool use from actual Codex CLI and Claude Code installations. Only
explicitly designated test accounts/resources may be used; there are no invented
destinations or production tests. Report each multi-service operation and verified
result separately, including partial completion and uncertainty. Email acceptance
does not establish delivery, and irreversible issue/email/calendar effects do not
inherit controlled-store restoration guarantees.

## 50.5 Delivery sequence, evidence and remaining milestones

First complete the vertical slice: connect service → enroll agent → configure
restrictions → confirm task → execute through kernel → inspect verified evidence.
Extend the same interfaces to other services only after that slice is reviewable.
Retain regression coverage and assert actual effects, durable operation/attempt
identity and original ledger/pin state. Required negative checks include enrollment
expiry/replay/races, configuration preservation, wrong tenant, revocation/policy
change, malicious instructions, forged approval/evidence, changed payloads,
unregistered tools, bypass, concurrent budgets, duplicates, cancel, timeout,
restart recovery and conditional restoration of older bytes.

Extend package-aware front panels and block diagrams from the same validated
execution representation. Stage graphical polish, controlled matched benchmarks
and operator studies as distinct milestones after the core slice. Benchmarks
report completion, unauthorized/duplicate effects, uncertainty, false blocks,
latency, model cost, interventions and setup effort under matched workloads,
capabilities, faults and account limits. Any Clawvisor comparison pins both product
versions and equivalent capabilities; no current comparison result is implied.
Missing participants or authorized comparator infrastructure remains NOT_RUN.

The delivery handoff records source/configuration, agent/model/package/adapter
versions and tested platform; reproducible commands, observed results, additive
migration instructions and remaining production requirements. Distinguish
implemented, locally tested, live tested and qualified. Missing credentials,
installed agents, approved resources or participants blocks only dependent checks;
complete independent work and name the exact missing input with NOT_RUN/BLOCKED.
Simulation, scripted clients, documentation retrieval and local process probes do
not substitute for actual live-provider/LLM qualification.

Current implementation evidence and resumption inputs belong in
`docs/LIVE_INTEGRATION_HANDOFF.md`; focused boundaries and setup are described in
`docs/SCOPE_RULES.md`, `docs/AGENT_ONBOARDING.md` and `docs/AGENT_BOUNDARY.md`.
Requirements above extend the existing R/T/E/G families and B07–B14 tickets; they
do not retrospectively change historical acceptance or declare production ready.

### Local administrator recovery of an existing installation

A standalone restart on a nonempty database must reject bootstrap identity mismatch
before provisioning another tenant or rotating runtime-role passwords. Recovery
must select existing tenant/principal/SERVICE/scope records, retain current policies,
revocations and all root/ancestor/tenant accounting, and verify historical credential
keys before changing local configuration. Authenticated ciphertext cannot supply
its lost decryption key. Missing keys require protected backup/secret-store recovery.
A trusted local database administrator may explicitly append a verified identity
login alias to an existing human owner after fresh issuer/audience/signature/nonce
verification and exact administrator confirmation. No immutable old binding may be
rewritten, no role/entitlement/task authority may be broadened by bootstrap JSON,
and no agent or public operator/tool endpoint may perform this recovery. Backup,
concurrent-state checks and conditional file replacement precede/restrict recovery;
partial file/database outcomes require review rather than blind rollback/retry.
This operation does not authorize task effects or establish provider qualification.

### Same-grant credentials for reconciliation of started operations

A trusted broker may observe an already-started connected operation with a newer
operator-renewed Google access token only when tenant, connection, service, owner,
account and provider scope set remain identical, current connection gates allow
the bound action/resources, and protected OAuth client ID/refresh-token equality
proves grant continuity. Keep original authority/configuration/content/source
digests and provider attribution immutable. Record the historical connection and
used credential revisions in trusted evidence. This permits no forward dispatch,
automatic refresh/write retry, approval carry-over, budget reset or credential
history rewriting. Rotated/different grants without qualified continuity proof
remain uncertain. Reconciliation remains bounded/deduplicated/metered through the
existing root/ancestor ledger and must preserve newer cancellation or restoration
state. Diagnostic flags and eligibility previews cannot supply outcome evidence.
