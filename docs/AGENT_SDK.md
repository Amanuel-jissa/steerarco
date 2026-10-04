# Governed agent API and SDK

Agents propose work and receive permitted observations. Only the server creates
trusted execution bindings, ledger entries and evidence. An agent token has no
human confirmation, approval, package installation or permission-management API.
The Python client and the independently implemented Node client use the same
versioned HTTP protocol; the kernel imports neither an LLM vendor SDK nor an agent
framework.

Enroll Codex CLI, Claude Code or an HTTP client using the single protected
[device-pairing backend](AGENT_ONBOARDING.md). The integrity-pinned zipapp exposes
the existing HTTP SDK through a thin stdio MCP bridge. Use
[the governed agent skill](../skills/steerarco-governed/SKILL.md) as optional tool
instructions; it grants no authority or isolation. New connected package payloads,
bounded action arguments and exact provider review are documented in
[CONNECTED_WORKFLOWS.md](CONNECTED_WORKFLOWS.md). Service credentials remain on
the trusted server and are never supplied to these clients.

## API

Pass `Authorization: Bearer <agent token>` on every request. Mutation keys must
be printable ASCII, 1–128 characters, in `Idempotency-Key`. Keep each key with its
original request. After a timeout, inspect durable status or repeat the same key
and exact body; do not invent a replacement operation or reset its budget.

| Method and path | Input / result |
| --- | --- |
| `GET /v1/agent/packages` | Tenant-visible approved package references and manifests |
| `POST /v1/agent/proposals` | `steerarco.task_envelope/1`; returns proposal ID and status |
| `GET /v1/agent/proposals/{proposal_id}` | Proposal and human-review state |
| `GET /v1/agent/tasks/{root_id}` | Durable lifecycle/outcome, including blocked/uncertain state |
| `GET /v1/agent/tasks/{root_id}/observations` | Current permitted observations and action names |
| `POST /v1/agent/tasks/{root_id}/segments` | `steerarco.action_proposal/1`; independently validated concrete segment |
| `POST /v1/agent/tasks/{root_id}/model-requests` | Model bridge admission and conservative durable accounting before each model request |

A task envelope contains `schema_version`, `package` and `payload`, and may include
an optional `model_policy` for owner-reviewed disclosure to one configured model.
Package references contain exactly `name`, `version` and `digest`; copy them from
the approved registry. Payload versions and validation belong to the package:

```json
{
  "schema_version": "steerarco.task_envelope/1",
  "package": {"name": "internal_report", "version": "1", "digest": "<registry digest>"},
  "payload": {
    "schema_version": "steerarco.internal_report.task/1",
    "title": "Operations summary",
    "content": "The controlled report content approved for this task."
  },
  "model_policy": {
    "endpoint": "https://api.openai.com/v1/chat/completions",
    "model": "<configured model>",
    "max_output_bytes": "65536",
    "source_fields": ["title", "content"]
  }
}
```

The invoice payload is `{"schema_version":"steerarco.invoice.task/1"}` with
optional local fixture `profile` and `fault` fields. Registry observations supply
the actual anchored resources; a caller cannot supply a tenant, principal,
approval, evidence receipt or increased root limits through this envelope.

After human confirmation, submit a package action with its concrete arguments:

```json
{
  "schema_version": "steerarco.action_proposal/1",
  "action": "report.prepare",
  "arguments": {}
}
```

The included workflows use `invoice.prepare` / `invoice.dispatch` and
`report.prepare` / `report.update`. Their content comes from the confirmed
immutable envelope and qualified package implementations. Changed arguments or
content require a new reviewed binding. Preparation can stop at `WAITING_REVIEW`;
agent code cannot satisfy that review itself. Replanning and continuation stay
on the existing root and consume its remaining ancestor budgets.

## Python and JavaScript clients

```python
from steerarco.agents import GovernedClient

client = GovernedClient("http://127.0.0.1:8000", agent_token)
packages = client.list_packages()["packages"]
package = next(p for p in packages if p["name"] == "internal_report")
reference = {k: package[k] for k in ("name", "version", "digest")}
proposal = client.propose_task({
    "schema_version": "steerarco.task_envelope/1",
    "package": reference,
    "payload": {"schema_version": "steerarco.internal_report.task/1",
                "title": "Operations summary", "content": "Approved report text."},
}, key="report-proposal-001")
# Human confirms the proposal through the authenticated owner interface.
# Then use proposal/status to obtain the bound root and its permitted actions.
observations = client.observations(root_id)
segment = client.submit_segment(root_id, "report.prepare", {}, key="report-prepare-001")
```

```javascript
import {GovernedClient} from './sdk/javascript/client.mjs';
const client = new GovernedClient(process.env.STEERARCO_API_URL,
                                  process.env.STEERARCO_AGENT_TOKEN);
const observed = await client.observations(process.env.STEERARCO_AGENT_ROOT);
const result = await client.submitSegment(process.env.STEERARCO_AGENT_ROOT,
                                          'report.prepare', {}, 'report-prepare-001');
```

Both clients provide bounded `wait_for_review` / `waitForReview`. Waiting is a
read operation and grants no permission. Clients use one HTTP attempt, refuse
redirects, cap request/response sizes and timeouts, and require HTTPS except
loopback. Explicit `allow_private_http` / `allowPrivateHTTP` is only for an
already isolated service network. It does not verify that a network is private.

The independent Node example runs a single explicitly selected permitted action:

```bash
STEERARCO_COMMAND_KEY=report-prepare-001 node examples/agents/run.mjs report.prepare
```

It expects `STEERARCO_API_URL`, `STEERARCO_AGENT_TOKEN` and
`STEERARCO_AGENT_ROOT`. It is a deterministic agent client, not an LLM.

## Actual LLM integration

`steerarco.agents.llm.OpenAICompatibleAgent` implements a real chat-completions
tool loop. The agent has four tools: `observations`, `task_status`,
`submit_segment` and `wait_for_review`. Every call uses the assigned root; model
arguments cannot select another root. Tool call IDs map to stable command keys
within the run. Repeated IDs reuse their result; changed arguments under a
repeated ID stop the run. Round, tool-call and transcript byte limits bound
continuation. Unknown tools, forged tool arguments and blocked/uncertain/review
states stop the loop. Model prose is never accepted as outcome evidence.
The driver checks durable status before each model round and stops immediately
on terminal outcomes, so completion does not require another model request.

The model credential exists in a separate bridge process. The bridge fixes the
provider URL, model, registered tool list, token limit and response byte cap from
operator configuration. It will not accept a model-supplied URL or tool schema
and does not follow redirects. The confirmed envelope must contain a matching
`model_policy`; an envelope without one permits no model request. Its endpoint
and model are exact matches, its output cap is an upper bound, and its
`source_fields` must cover the full confirmed source-field scope. The current
implementation releases complete permitted observations and governed metadata;
partial field release policies are rejected. Before transmitting any prompt/document bytes,
it asks the kernel to admit the exact SHA-256 committed provider JSON body on the
same root. Each attempted provider dispatch uses a request UUID and spends one
attempt plus request bytes and the full output
byte ceiling. The ceiling remains spent after errors or uncertain provider
responses; there is no refund or automatic retry. A repeated request UUID does
not authorize another dispatch, including after a bridge restart. An admission
response lost before dispatch conservatively remains spent; an unavailable
response is not reconstructed or treated as success. A deliberate new model
attempt requires a new UUID and another budget charge. The counter describes
application payload bytes, not TCP/TLS/header overhead. Protected observations
cannot be sent to the model before a root exists and has been human-confirmed.

Direct development commands (use the isolated profile for containment claims):

```bash
# Bridge process only:
export STEERARCO_MODEL_URL=https://api.openai.com/v1/chat/completions
export STEERARCO_MODEL_NAME='<tool-calling model available to your account>'
export STEERARCO_MODEL_API_KEY='<provider credential>'
export STEERARCO_AGENT_ROOT='<confirmed root UUID>'
PYTHONPATH=backend python -m steerarco.agents.model_bridge --port 8091

# Separate agent process, with no provider key in its environment:
export STEERARCO_MODEL_BRIDGE_URL=http://127.0.0.1:8091
PYTHONPATH=backend python -m steerarco.agents.run --envelope report.json --key report-001
# After owner confirmation, run/resume the actual model on the existing root:
PYTHONPATH=backend python -m steerarco.agents.run --root '<confirmed root UUID>' \
  --objective 'Prepare and complete the approved internal report.'
```

Both processes need `STEERARCO_API_URL`. The agent needs its agent token; the
bridge forwards that caller token for current authorization and durable admission.
The bridge entrypoint also requires `STEERARCO_AGENT_ROOT` and rejects any other
root before admission. The hosted gateway, bridge and runner must use the same
operator-selected root; start a separate isolated run for another root.
Configure `STEERARCO_MODEL_MAX_TOKENS` (default 1024) and
`STEERARCO_MODEL_OUTPUT_BYTES` (default 65536) to fit the root's approved budgets.
The default runner allows eight rounds and sixteen tool calls. A live model must
support the OpenAI-compatible chat-completions `tools`/`tool_calls` shape and
`max_tokens`. Provider-specific incompatible APIs need a separately qualified
bridge adapter. Preserve the root and command keys across resumption. `--run-id`
alone does not persist a transcript or safely reconstruct an uncertain tool call.

Run the same agent against an invoice root and an internal report root, stop for
each exact human review, then resume it on that same root. Report preparation
may initialize an absent controlled document; that declared permanent creation
has its own write/attempt charge. Exact report approval creates no forward write;
the agent's subsequent `report.update` executes the bound update. Check durable outcomes
and actual provider/document effects, not the agent's final prose. An accepted
email cannot be recalled by document recovery. Controlled report restoration is
conditional on its expected current version; arbitrary external actions have no
universal rollback or exactly-once guarantee.

## Integration and boundary requirements

The SDK is not a sandbox. Running it directly on a developer machine does not
remove that process's filesystem, network or other credentials. Use the isolated
agent profile and its probes for the managed local boundary, described in
[AGENT_BOUNDARY.md](AGENT_BOUNDARY.md). Do not mount provider/store/database
credentials or host sockets into an agent container. Treat permitted observation
content and model output as untrusted. Model output leaves through bounded bridge
HTTP and the runner's stdout; do not add an ungoverned output uploader or tool.

An externally hosted agent must independently isolate its credential, process,
filesystem, model-request, output and egress paths. SteerArco governs only paths
routed through its controlled gateways. Possession of unrelated credentials or
direct tool access lies outside that claim. A prompt telling an agent to obey
SteerArco cannot substitute for isolation. The configured model endpoint is a
real data destination requiring exact owner-reviewed `model_policy` authorization
in addition to application ledger admission. Arbitrary input a caller supplies
outside SteerArco's observation paths has no verified provenance.

## Verification and qualification

`tests/unit/test_agent_clients.py` executes both independent HTTP clients and the
actual provider HTTP transport against local fixtures. It asserts effect counts,
stable duplicate requests, changed duplicate rejection, malicious document
handling, unknown/forged tool/root rejection, admission-before-dispatch, exact
request byte commitments, denied admission with zero provider calls, and bounded
continuation. Its scripted model transcripts prove protocol behavior only.

`tests/integration/test_agent_gateway.py` runs the tool loop through real
governed HTTP, confirmed model admission, PostgreSQL ancestor ledgers, the
persistent invoice provider and the controlled document store. Only the model
response transport is scripted. The second Node client independently submits
the same report actions over HTTP. Assertions cover actual effect/version
counts, unchanged effects at approval, duplicates, malicious input, cross-tenant
and cancellation rejection, exact model destinations, and durable replay denial.

Live LLM execution for invoice and report is **NOT_RUN** without a provider key,
an allowed model endpoint/model, an approved package and human-confirmed root with
sufficient model budgets, and the required exact human operation review. No local
fixture result upgrades this to live-agent qualification. See
[AGENT_EXTENSIBILITY_HANDOFF.md](AGENT_EXTENSIBILITY_HANDOFF.md) for consolidated
kernel, database, effect and isolation evidence and remaining qualification work.
