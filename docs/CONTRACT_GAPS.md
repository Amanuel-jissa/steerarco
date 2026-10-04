# Phase 1 contract decisions

Recorded before dependent implementation, 2026-10-02. Source precedence: v1.1 normative prose defines behavior; kernel schemas define wire shapes; endpoint OpenAPI defines commands. Original examples contain synthetic byte references and do not establish executable evidence. Original reference code remains design evidence.

1. **Authorized additive shapes.** `Attempt` mirrors `db/001_core.sql` identity `(tenant_id, operation_id, number)`, fence, request digest, timestamps, charged bytes and outcome; its version tag grants no authority. `BudgetScope` records same-root parent hierarchy, revision and approved/spent/held vectors. Parent cycles, foreign roots, overflow and reductions below consumption are rejected by semantic checks/database procedures. `TransitionDeclaration` describes entity/from/to/required guard names/accounting; it is documentation, never an executable permission or caller-granted authority.
2. **Derived scheduler transitions.** Section 11 READY requires concrete segment validation, all required immutable inputs, successful ordinary predecessors and TRUE guard. READY -> AUTHORIZING additionally requires claimed fence. Human-review/observation waits resume only with verified review/evidence and revalidation. AUTHORIZING -> RESERVED requires all current gates plus capacity; RESERVED -> COMMITTED requires final gates; COMMITTED -> IN_FLIGHT requires a durable charged attempt. IN_FLIGHT -> SUCCEEDED/FAILED_NO_EFFECT requires verified outcome; ambiguity -> UNKNOWN. UNKNOWN cannot become READY or CANCELLED: only verified settlement or qualified same-binding charged replay is allowed. Cancellation before commitment proves no attempt; commitment/uncertainty keeps holds and obligations. Terminal nodes cannot restart within the same semantic revision. BLOCKED resumes only after revalidation.
3. **Derived run lifecycle.** DRAFT -> CONFIRMED requires human-confirmed contract. CONFIRMED -> RUNNING requires concrete validation/current authority. RUNNING can pause for review/evidence, resume only after verified input plus revalidation, or STOP_REQUESTED. Stops prevent new forward effects while reconciliation/recovery remain possible. QUIESCENT requires no schedulable forward work, independently retaining unresolved operations/obligations and health flags. QUIESCENT does not imply success. Terminal outcomes require verified business success or proven no-forward-work failure/cancellation; uncertainty never disappears through outcome labels.
4. **Operation transitions.** Section 23 guards are enforced by server-derived gates. DISPATCH_COMMITTED -> CANCELLED_NO_ATTEMPT is conservatively included only with fenced proof that no durable attempt exists, as explicitly required by section 23 expiry prose. OUTCOME_UNKNOWN retains its logical hold without expiry. Explicit conservative spending requires entitled resolution and retains uncertainty.
5. **Canonical normalization.** Known set fields normalize sorted unique: recipient sets, client IDs, restrictions, provenance/evidence/dependency IDs, permitted actions/fields/resources, health flags and unresolved IDs. Ordered attachment arrays, AST operands, node order and call paths retain order. Schema keys are ASCII; strings preserve Unicode bytes without NFC. Semantic numbers are prohibited. Canonical bytes are RFC 8785 compatible within the no-number/ASCII-key profile; layout finite-number serialization is separate and never hashed as execution semantics.
6. **Conservative semantic completions.** Scalar values must match nominal scalar kind, anchored objects must exist in the frozen same-tenant universe, inheritance is acyclic, and undeclared refinement checkers fail closed. Pure modeled effects cannot create observed/authority predicates. Unknown conditional guards reject a concrete segment. Costs and quantities are independently accumulated from trusted reviewed resolver outputs; unregistered resolvers block concrete validation. Authority/evidence cannot be supplied by caller prediction.
7. **Closed-world scope.** Initial evaluator uses explicit trusted completeness witnesses scoped to exact finite argument tuples; a bare missing fact is UNKNOWN. Whole-predicate absence never becomes FALSE merely from a claimed complete source label.
8. **Reference fixture hashing.** Original reference examples were hashed without set normalization despite unsorted set fields. Raw `digest(kind, value)` preserves their published vectors; executable records must pass `normalize` before digesting. New semantic helpers use normalized content. Both profiles are explicit; no old synthetic reference digest grants execution authority.

These routine conservative completions preserve authority, permission and connector invariants. Missing external qualification remains NOT_RUN, not inferred from local model checks.

9. **Missing fixture parameter binding discovered during execution.** The supplied `action_mail_send.json` declares the `operation` parameter but the original IR fixture supplies only `message`. The native checker rejects this unbound parameter. Executable fixtures add the anchored operation binding; the supplied original fixture is preserved as reference evidence, and is not represented as independently executable.

10. **Digest prefixes and reviewed definitions.** New executable records retain the supplied `task`, `evidence-manifest`, `domain`, `ir`, `message` and `operation-binding` domain prefixes. The action registry is trusted server code bound to its reviewed package; accepting an action body from an API caller is prohibited. Original example action digests are synthetic identities, not a content-signature qualification. The first-release one-To constraint now explicitly rejects empty recipient arrays as well as multiple recipients.

## Extension contract decisions — 2026-10-04

The user authorized domain/agent scope expansion. These additions preserve the
original meanings of all approved v1 records and the existing safety invariants.

11. **Proposal versus confirmed envelope.** `steerarco.task_envelope/1` contains
    its schema tag, immutable package reference and domain payload, plus an optional
    explicit model-disclosure policy. Tenant
    and principal come from authentication. The proposal is untrusted until an
    entitled human binds package/payload digest to an existing confirmed root and
    contract digest. That binding, its delegated scope and original root ceilings
    govern every continuation; a new command key or client is not a new allowance.
12. **Package approval is independent authority.** Immutable packages contain
    nominal declarations and complete execution contracts, including actual
    footprint/quantity resolvers, typed tool arguments, observer/verifier refs,
    retry/failure rules and recovery limits. References resolve approved deployed
    implementations, never arbitrary imports or executable PDDL. Installation,
    permission changes and quarantine require a current HUMAN owner/admin. Legacy
    trusted fixture domain records do not authorize general agent installation.
13. **Versioned domain payloads.** Invoice and report payload schemas specialize
    a common proposal interface. Preserve old invoice record digests/readers and
    one-recipient mail constraints; isolate business-specific rendering and
    validation behind package references. A package is compatible only if its
    execution primitives fit the existing governance contracts.
14. **PDDL is planning input.** Supported syntax, explicit rejection and enforced
    bounds are defined in `PDDL.md`. Symbols must resolve exact anchored objects
    and approved actions. Initial facts never enter the concrete validator as
    trusted state. Native validation uses independently supplied trusted facts,
    current scope and registered actual footprint/quantity implementations.
15. **Model and tool calls remain distinct effects.** A provider-neutral LLM
    tool-call response is an untrusted action proposal. Model request admission
    has its own durable request identity and original-root charges, including a
    conservative bounded output allowance. Model policy pins endpoint, model,
    source fields and maximum output bytes in the exact accepted envelope; absence
    denies model egress. Duplicate admitted requests cannot
    silently replay network work. Tool dispatch still requires exact approved
    arguments/bytes and ordinary operation/attempt gates.
16. **Integration boundary.** Hosted agent isolation must account for credentials,
    filesystem, egress, model-request and output paths. External clients retain
    responsibility for their own independent execution paths. Schema validity or
    a cooperative SDK does not prove process isolation; actual denial probes and
    source/environment-bound evidence are required.

These are contract decisions, not blanket evidence of execution. See the extension
handoff for implemented, tested and qualified scopes, including live NOT_RUN work.
