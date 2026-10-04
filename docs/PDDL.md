# Supported PDDL input profile

`steerarco.pddl` imports PDDL as an untrusted planning model and compiles concrete
proposals into the existing `steerarco.ir/1`. It does not install packages, create
resources, approve operations, dispatch tools or produce observation evidence.
The unchanged independent `native_validator.validate_ir` checks every compiled
concrete plan. The gateway must still obtain current authority, reserve root and
ancestor budgets, bind the actual payload and dispatch through a qualified adapter.

## Profile `steerarco-pddl/1`

Supported declarations are `define`, `domain`, `problem`, `:requirements`,
`:types`, `:predicates`, `:action`, `:parameters`, `:precondition`, `:effect`,
`:domain`, `:objects`, `:init` and `:goal`. Requirements may name `:strips`,
`:typing` and `:negative-preconditions`. Tokens are ASCII and case insensitive;
semicolon comments are accepted. Symbols begin with a letter and may contain
letters, digits, hyphens, underscores and dots, up to 128 characters.

Variables and problem objects require explicit nominal types. Types and their
single-parent relationships must match the approved `DomainManifest`; root types
are declared without a parent. There is no implicit PDDL `object` type. Declare it
as an approved nominal type if the package needs it. Predicates must match approved
argument types. Preconditions and goals support an atom, a negated atom, or a flat
`and` of positive and negative atoms. `(and)` expresses true or an empty effect.
Effects support adding and deleting modeled facts. Initial facts may be positive
or explicitly negative modeled facts.

Unsupported constructs are rejected explicitly. These include ADL, quantifiers,
disjunction, equality, nested conjunctions or negations, functions/numeric fluents,
arithmetic, conditional effects, derived predicates, constants, temporal or
durative actions, metrics, preferences, probabilistic effects and arbitrary
extension sections. A malformed or unsupported model never falls back to a more
permissive parser or delegates evaluation to an agent.

## Trusted execution mapping

The caller supplies an approved domain, a trusted evidence manifest, an action
name-to-`ActionManifest` mapping, and a symbol-to-anchored-object-UUID mapping.
These inputs must come from the installed package registry and server observers;
they must not be taken verbatim from an agent request.

Every PDDL object must map to an existing object in the evidence manifest with the
same nominal type. Aliases for the same object are rejected. Existing UUIDs, tenant,
resource version, labels and binding digests are preserved. PDDL cannot establish
that a resource is current or permitted merely by naming it.

A PDDL action's parameters are the union of the approved action's
`parameter_types` and input port names/types. This profile supports anchored
object parameters and input ports; scalar inputs and future-output bindings need
an independently frozen subsequent segment. The action reference must occur in
the approved domain. Its compiled precondition and modeled effects must match
the approved execution contract, allowing only reordering of conjunctions and
effects. PDDL cannot replace the contract's adapter, footprint function, quantity
function, verifier, effect class, retry profile or recovery declaration.

An action contract must have already specified or referenced actual typed tool
arguments, resource/destination footprints, permissions and exact review,
deadline/budget gates, trusted observers and outcome verifiers, qualified failure
and reconciliation behavior, retry limits and recovery limitations. The importer
cannot infer those from logical effects. The installed implementation registry and
execution gateway resolve these references; PDDL cannot name executable Python,
URLs, subprocesses or arbitrary tool implementations.

## Predictions, evidence and authority

`:init` is kept only in `ImportedProblem.predicted_initial_state`. Declaring an
`AUTHORITY` or `OBSERVED` initial fact is rejected, as is any effect that tries to
write those categories. During optional planning, absent modeled facts use bounded
closed-world predictions. Authority and observed facts remain unknown unless a
trusted host supplies them. Imported predictions never enter an evidence store.

`compile_plan` deliberately does **not** pass the imported initial state to
`validate_ir`. Its `trusted_facts` argument must come from
`verified_evidence_state(...).facts` or equivalent trusted server observations.
Thus a planner may find a candidate assuming `(ready report)` from `:init`, while
concrete validation rejects that candidate when current verified readiness is
missing. Exact approvals cannot be created by PDDL, an agent or the search result.

Successful model replay predicts a result; only trusted execution evidence
establishes the actual result. A validation report is not an execution ticket.
`compile_plan(..., concrete=False)` supports explanatory proposals before review:
it independently checks types, anchored objects and approved action references,
and marks its report `concrete=False`. It does not assert that execution gates
passed. The default `concrete=True` rejects absent current approvals or facts.
After a barrier, changed input or uncertain outcome, reobserve/reconcile and submit
a bounded continuation under the existing root and ancestor accounting. Document
restoration remains conditional; irreversible effects are not promised rollback
or exactly-once external execution.

## API example

```python
from steerarco.pddl import import_pddl

# All four mappings/records below are obtained from trusted server services.
problem = import_pddl(
    domain_text, problem_text,
    approved_domain=installed_domain,
    manifest=verified_manifest,
    action_contracts={"mail.send": installed_mail_action},
    object_bindings={"send": anchored_operation_id,
                     "message": anchored_message_id},
)

# An agent may instead supply this bounded sequence directly.
calls = [("mail.send", ["send", "message"])]
ir, report = problem.compile_plan(
    calls,
    contract_digest=current_contract_digest,
    contract=current_contract,
    trusted_facts=verified_state.facts,
    quantities=registered_quantity_functions,
    footprints=registered_footprint_functions,
)
# Submit `ir` through the common governed segment path. Never dispatch on the
# basis of `report` alone. The gateway rechecks current authority and payloads.
```

For this example the domain action declares
`(?operation - operation ?message - message_manifest_ref)`. Parameter order in
the PDDL declaration determines the positional call arguments. The operation and
message records must already exist in the verified manifest. Domain package PDDL
files and `tests/unit/test_pddl.py` provide complete examples.

Optional `problem.search(trusted_facts=verified_state.facts)` performs deterministic
breadth-first proposal search. It does not optimize the kernel's authority/exposure
cost vector, reserve budgets, perform a model request or dispatch a tool. Resource
costs and footprints are independently recomputed during concrete validation.
An exhausted bound raises a specific `PDDL_*_LIMIT` error; exhausting the permitted
search space/depth raises `PDDL_NO_PLAN_WITHIN_LIMITS`.

## Bounds

`PDDLLimits` defaults are hard ceilings and may only be lowered by the host.

| Dimension | Maximum |
| --- | ---: |
| Each input text | 131,072 ASCII bytes |
| Tokens per input | 8,192 |
| Parenthesis nesting | 32 |
| Anchored manifest objects | 64 |
| Action schemas | 64 |
| Grounded action candidates | 2,000 |
| Modeled initial fact cells | 4,096 |
| Search action examinations | 10,000 |
| Plan steps | 32 |
| Search elapsed time | 2,000 ms |
| Distinct search states | 2,000 |
| Cumulative stored search fact cells | 65,536 |

Parsing is iterative and bounded before AST construction. Grounding cardinalities
are checked before Cartesian products are materialized. Search bounds count work,
states and cumulative fact cells; the process/container must independently enforce
its memory/CPU envelope. They are logical resource limits, not a claim about exact
Python RSS. Shared native AST and schema limits also apply.

## Verification and qualification

Local tests cover anchored compilation through the independent validator, negative
preconditions and delete effects, prediction/evidence separation, forged approval
and observation rejection, cross-tenant anchors, changed action models, unregistered
actions/resolvers, parser/grounding/search/segment limits and malformed proposals.
The PDDL importer itself has no external effects. Gateway effect counts, durable
budget accounting, cancellation and restart qualification are tested separately.
No planner benchmark score, full PDDL compatibility or external tool qualification
is implied by these importer tests.

Run:

```bash
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit/test_pddl.py tests/unit/test_semantics.py -q
```
