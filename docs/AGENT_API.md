# Governed agent API v1

Machine-readable routes and request shapes are in
[`contracts/agent-openapi.json`](../contracts/agent-openapi.json).
All paths below are prefixed `/v1`. Authentication supplies tenant and principal;
request bodies cannot supply either. The local fixture authenticates agents with
its synthetic bearer identities and humans with a separately bootstrapped session
plus CSRF. The explicit `live-tenant` mode verifies OIDC and current database
membership; external IdP/provider qualification remains outstanding. See
[LIVE_SETUP.md](LIVE_SETUP.md). Enrolled AGENT tokens grant registration only;
per-root delegation and confirmation remain mandatory.
Every mutation requires an ASCII `Idempotency-Key` of 1–128 characters. Reusing
that key with changed content fails. Keep keys across response loss/restart.

## Package and task lifecycle

| Method and path | Caller and behavior |
| --- | --- |
| GET `/agent/packages/available` | Human: inspect installed executable candidates and exact digest; no tenant authority is granted. |
| POST `/agent/packages/install` | Owner/admin: `{name,version,digest}` selects a trusted local manifest. Arbitrary code/module paths are rejected. |
| POST `/agent/packages/enable` or `/revoke` | Owner/admin: `{digest}` changes current use permission. Existing recovery obligations remain. |
| GET `/agent/packages` | Current member: inspect tenant package installation/version/digest. |
| POST `/agent/proposals` | Propose an immutable envelope. Does not create execution authority or a root budget. |
| GET `/agent/proposals` | Owner/admin: the 10 newest proposals with a compact summary (agent, actions, recipients, subjects, state, root once accepted). Envelopes remain untrusted data. |
| GET `/agent/proposals/{proposal_id}` | Inspect own proposal or owner/admin review, with current tenant/root permissions. |
| GET `/agent/context` | Agent: what current Scope & Rules, connection restrictions and installed packages let it propose, with each usable connection's current revision and a ready `envelope_template`. Grants no authority. |
| GET `/agent/context/{agent_id}` | Owner/admin preview of one agent's context. |
| POST `/agent/proposals/{proposal_id}/accept` | Owner/admin: `{envelope_digest}` binds the exact proposal to a DRAFT root and existing delegated scope. |
| GET `/agent/tasks/{root}` | Durable lifecycle, outcome, ledger, operations, review state and segment proposals. Human additionally sees the exact contract/model disclosure policy and confirmation challenge. |
| GET `/agent/tasks/{root}/graph` | Existing stored independently validated IR; bounded multi-operation packages return `{plans:[IR,...]}`. No graph grants authority. |
| POST `/agent/tasks/{root}/confirm` | Human: existing `steerarco.command/1` with `parameters.draft_digest` and `challenge`; confirms displayed contract. |
| POST `/agent/tasks/{root}/cancel` | Human: existing cancel command including explicit recovery choice/reason. Stops forward effects without erasing uncertainty or recovery holds. |

The task envelope is:

```json
{
  "schema_version": "steerarco.task_envelope/1",
  "package": {"name": "internal_report", "version": "1", "digest": "<installed digest>"},
  "payload": {
    "schema_version": "steerarco.internal_report.task/1",
    "title": "Operations summary",
    "content": "Completed: 12\nPending: 2"
  }
}
```

Invoice payload: `{"schema_version":"steerarco.invoice.task/1"}`. The local-only
`fault`/`profile` options retain the qualified and conservative fake-provider
fixtures. Report content is UTF-8 data, at most 16,384 bytes, with a title up to
256 bytes. Content cannot provide tools, resource paths, approvals or evidence.
Package version/content references and domain payloads are immutable after binding.
Changing business intent requires a new human-reviewed contract; it cannot reset
an existing root through a continuation.

For an actual model call, the envelope must also contain an explicit human-reviewed
`model_policy`:

```json
{
  "endpoint": "https://approved-provider.example/v1/chat/completions",
  "model": "operator-selected-model",
  "max_output_bytes": "16384",
  "source_fields": ["title", "content"]
}
```

The accepted policy authorizes the complete package observation and its governed
metadata to that fixed model endpoint. Partial source-field policies are rejected
until selective observation release is implemented. Omitting the policy denies
model dispatch. Invoice source fields are `invoice_number`, `currency`,
`total_amount_minor`, `client_name`. Endpoint/model/output ceiling are rechecked
at admission, independently of budget capacity. A managed agent process and its
network gateway are bound to one root; arbitrary external agent processes must
provide equivalent data/credential/process isolation. Text in an external agent's
uncontrolled memory cannot be proven to originate from its asserted root.

## Segments, observations and review

| Method and path | Behavior |
| --- | --- |
| GET `/agent/tasks/{root}/observations` | Current permitted package observations; charges `read_calls` to current scope and original ancestors. Document strings remain untrusted. |
| POST `/agent/tasks/{root}/segments` | Submit one bounded concrete action proposal below; validates approved action/arguments, records durable identity and returns execution/review state. |
| POST `/agent/tasks/{root}/prepare` | Human, connected service_workflow/issue_triage tasks: `{}` prepares the exact operations of an accepted, confirmed task for review (the same as the agent's `*.prepare` segment, without using a segment). |
| GET `/agent/tasks/{root}/review` | Human exact content/arguments/resources, immutable binding and plan identifiers, challenge and recovery limitations. |
| POST `/agent/tasks/{root}/approve` | Human exact `{binding_digest,challenge}`; controlled report also supplies its displayed `plan_digest`. Approval permits only those frozen execution bytes. |
| POST `/agent/tasks/{root}/model-requests` | Credential bridge admission with exact request digest/length, fixed endpoint/model and response ceiling. Charges before network I/O. Duplicate admission returns `ALREADY_ADMITTED`, never another dispatch permit. |

```json
{
  "schema_version": "steerarco.action_proposal/1",
  "action": "report.prepare",
  "arguments": {}
}
```

Current concrete actions are `invoice.prepare`, `invoice.dispatch`, `report.prepare`
and `report.update`. Arguments are resolved from the immutable envelope and
trusted current observations; changed/extra arguments fail closed. Each package's
PDDL domain/problem is imported against approved typed contracts and anchored
objects. Imported plans are independently checked; an imported explanatory plan
is not execution authority. The compatibility invoice adapter proves equivalence
to the immutable M1 executed IR and identifies its imported proposal digest
separately. See [PDDL](PDDL.md) for the lower-level compiler/search API.

Agents prepare, return `WAITING_REVIEW`, then resume the approved action. Approval
and execution remain distinct. Poll durable status after dispatch: an accepted
proposal is not an observed outcome. `IN_FLIGHT` means an attempt is running
under a live lease: keep polling (`wait_for_review` does). `UNCERTAIN` means the
outcome is unknown and retains durable accounting;
never generate a fresh operation or new root to retry it. Qualified mail replay
uses the retained M1 same-operation path with current approval and charged attempts.
No automatic generic retry is provided. Controlled document restoration uses the
existing recovery endpoints and expected-head CAS; newer human edits survive.

Model admission requires schema `steerarco.model_request/1`, `request_digest`
(SHA-256 of the complete provider body), decimal `request_bytes` and
`output_max_bytes`, and exact `endpoint`/`model`. The model bridge constructs these
fields from the bytes it dispatches. Each attempt charges one `attempt_calls` and
request bytes plus the entire reserved response ceiling conservatively; no refund
is inferred from a lost response. It never uses a cached successful admission to
repeat a provider call.

## Reproduction and integration

See [SDK](AGENT_SDK.md) for independent Python and JavaScript clients and the actual
OpenAI-compatible tool loop; [boundary](AGENT_BOUNDARY.md) for managed isolation.
The operator bootstrap stays outside the agent process. The executable local demo
installs two packages, confirms synthetic tasks, runs the tool loop, crosses exact
human review barriers and inspects durable outcomes:

```bash
PYTHONPATH=backend .venv/bin/python scripts/demo-extensibility.py --approve-fixtures
```

The demo uses deterministic model transcripts and labels them
`SCRIPTED_NOT_LIVE`; real invoice-provider/document effects still go through the
running kernel. For live execution, follow the SDK's actual LLM integration and
run `scripts/agent-run.sh` separately for each confirmed root, resuming that root
after human review. Each root needs its accepted model policy; the bridge's
configured output ceiling must fit it. Live endpoint/credentials and isolated
configuration are prerequisites, never inferred from a transcript test. The
fixed-root managed profile runs one confirmed root at a time; deploy separate
instances when two roots need simultaneous live agents. The synthetic two-task
demo intentionally does not reconfigure a live bridge across roots.
The controlled report keeps its recovery obligation after completion. A repeated
demo in the same tenant must wait for the owner to resolve that obligation through
the existing recovery API; it cannot overwrite a report protected by another
root. Use a fresh local fixture project for independent acceptance runs.
