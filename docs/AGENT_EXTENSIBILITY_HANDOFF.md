# Agent and domain extensibility handoff

Checkpoint date: **2026-10-04**. Base: `codex/steerarco-phase-1-checkpoint`,
`0a406608`. Delivery branch: `codex/steerarco-agent-extensibility`.
Implementation commit: **`b1323536f9b5a41374f68cb26f047e713f5ea9f1`**.
This handoff records the local extension's executed checks separately from
historical Phase 1 acceptance and unexecuted live model/provider qualification.

The extension lets different agents propose work against approved domain
packages through one governed interface. The invoice package and a controlled
internal report package share existing contract validation, tenant authority,
root/ancestor accounting, immutable identities and controlled recovery. A model
or a PDDL declaration cannot grant execution permission. The isolation claim is
limited to paths actually mediated by the configured SteerArco gateways.

## Baseline and compatibility

The baseline review covered `PHASE_1_HANDOFF.md`, production specification,
three-phase prompts, decisions, contract gaps, acceptance mappings and evidence,
and the Apple Silicon handoff. The historical acceptance remains available in
[PHASE_1_HANDOFF.md](PHASE_1_HANDOFF.md) and
[APPLE_SILICON_HANDOFF.md](APPLE_SILICON_HANDOFF.md). The requested base was started
in an independent unchanged worktree and Compose project; resumable progress and
intermediate checks are recorded in [BUILD_PROGRESS.md](BUILD_PROGRESS.md).

The independent `native_validator`, typed semantics, operation/attempt identity,
ranked ancestor budget locking and existing recovery CAS algorithms remain the
common foundation. New durable package, proposal, continuation, model admission
and delegated document records use additive migrations following 001–013.
Apply them through the existing migration runner; do not modify old migration
receipts, rewrite historical approved JSON or reset existing volumes.

`fixtures.py` and `execution_validation.py` remain compatibility imports. Invoice
entities, rendering, templates, validation, catalog seed SQL and invoice read
projection declarations now live in `backend/steerarco/domains/invoice/`.
Original example records remain available. Existing fixture identities, mail
content, request bytes and the Phase 1 fixture protocol digest remain unchanged.
The new package manifest separately pins the current implementation sources and
assets. `tests/fixtures/phase1_pending_invoice.json` is a frozen pending operation
generated from the pre-extension fixture source, including exact approval,
provenance and payload bytes; the extracted verifier accepts it without changing
its binding. Its synthetic clock is fixed to 2099 solely for durable regression
reproduction.

The new user-facing `steerarco.task_envelope/1` contains a package reference and
versioned domain payload, optionally an explicit model disclosure policy.
Existing `steerarco.task/1` remains the internal storage contract. Its legacy
client/contact/freshness fields are not a claim that reports are invoices:
the report uses internal resource anchors and no mail destination or send budget.
Empty recipient scope is allowed for non-mail contracts; invoice mail checks
continue to require their exact authorized recipient.

## Implemented capability map

| Requested capability | Working implementation and review points |
| --- | --- |
| Approved domains separate from kernel | `domains.resolve` selects installed trusted implementations. `PackageManifest` content pins typed models, actions, code, PDDL, tool contracts, scope, evidence and recovery limitations. Owner/admin installation and enable/revoke use a durable tenant registry; an agent cannot approve its own package. |
| Generic task input | Exact package name/version/digest plus `steerarco.invoice.task/1` or `steerarco.internal_report.task/1`. Strict payloads reject caller identities, approval/evidence fields, arbitrary tool names and resource paths. The immutable envelope is bound to one existing accounting root. |
| PDDL input | Bounded `steerarco-pddl/1` typed STRIPS subset imports domain/problem text into the existing typed IR. Objects retain trusted UUID/tenant/version anchors. Unregistered actions, mismatched execution contracts and unsupported features are rejected. Imported initial facts are predictions only. |
| Independent execution validation | Both package adapters invoke independent native validation and verify frozen content/resources. PDDL compilation does not authorize dispatch; current database gates and exact execution bindings remain mandatory. |
| Provider-neutral agent interface | Authenticated task proposals, permitted observations, bounded action proposals, durable status, human review and continuation use the common HTTP protocol in `contracts/agent-openapi.json`. The core does not import an agent framework or model SDK. |
| Reusable controlled tool integration | `tool_gateway.py` and per-domain adapters resolve registered operations and concrete footprints. Invoice uses the existing broker/provider path; report uses delegated controlled-document commands over existing store/recovery primitives. New compatible packages require package implementation/catalog registration, not authority/ledger/validator algorithm edits. |
| Actual LLM integration | `OpenAICompatibleAgent` implements a chat-completions tool loop. Its separately credentialed bridge commits exact provider request bytes and obtains root admission before sending. A second independently implemented JavaScript client exercises the same protocol. |
| Credential/process/egress control | Optional fixed-root Compose agent profile separates agent, narrow API gateway, model bridge and fixed-host HTTPS proxy. The agent receives no provider/database/store credentials or direct tool route. Bounded local output and filesystem paths are documented explicitly. |
| Meaningful second domain | Report preparation freezes an entitled current document head, verified original/new blobs, content and independently validated plan. Human approval is separate from the agent's eventual `report.update`. Initialization of an absent report is an explicitly declared permanent creation with its own write/attempt charge. |

The shipped package names are `invoice` and `internal_report`, both version `1`.
Invoice's optional `profile`/`fault` values are local synthetic provider options.
Report titles are bounded to 256 UTF-8 bytes and content to 16,384 bytes. Their
text is data, including malicious instructions embedded in documents.

The report reserves three write operations for initial creation, forward update
and retained restore capacity. A preexisting report does not need creation.
New envelope contracts also declare bounded model capacity; merely having that
capacity does not authorize model disclosure. The exact endpoint, model, response
ceiling and full source-field scope require a human-reviewed `model_policy`.
Partial source-field release is not implemented and is rejected.

## Preserved authority and accounting

- Package installation, confirmation, permission changes and exact review require
  current entitled humans. Agent claims, tool text, imported models and model
  output are never trusted approval or observation writers.
- Package/payload versions, concrete resources, expected document heads,
  dispatched bytes and execution plans are frozen before execution. Changed
  arguments/content require fresh review of a new binding; old approvals do not
  expand to cover them.
- Tenant isolation and current principal/package/policy checks apply at each
  concrete segment and before effects. Revocation and cancellation prevent new
  forward work while preserving existing uncertainty and recovery obligations.
- Observations, tool attempts and model requests use the original root and its
  delegated ancestors. Replanning, a different agent client or a continuation
  cannot reset spent/held budgets. Continuation and model-loop limits are bounded.
- Durable command keys reject changed duplicate content. Model admission permits
  one dispatch for an exact request identity; losing its response conservatively
  retains the charge. It does not authorize a second network call on replay.
- Model accounting charges request payload plus the complete allowed response
  ceiling before I/O. This is application-byte accounting, not TCP/TLS overhead.
  Timeout or restart does not imply a refund, success or permission to retry.
- Ambiguous mail outcomes retain the existing holds and durable operation.
  Qualified replay retains that same binding, rechecks current gates and charges
  attempts. Generic automatic retries and universal exactly-once claims are absent.
- Report overwrite/restore retains verified snapshot pins and reserved capacity.
  Restore requires the expected current head, current authority and applicable
  expiry gates; newer human edits survive. Accepted email and initial document
  creation are not reversed by document restoration.

## Interfaces and reproduction

Use [AGENT_API.md](AGENT_API.md) for exact request shapes and human review,
[AGENT_SDK.md](AGENT_SDK.md) for Python/JavaScript clients and the actual tool loop,
[PDDL.md](PDDL.md) for supported language features and hard limits, and
[AGENT_BOUNDARY.md](AGENT_BOUNDARY.md) for isolated execution and external-agent
requirements. Normal setup remains [SETUP.md](SETUP.md). The production
specification, backlog, acceptance mapping and Phase 2/3 instructions now cover
this authorized extension; historical M1 evidence remains historical.

The end-to-end local demonstration is:

```sh
PYTHONPATH=backend .venv/bin/python scripts/demo-extensibility.py --approve-fixtures
```

This explicit fixture-only operator option crosses synthetic human review
barriers. Model responses are labeled `SCRIPTED_NOT_LIVE`; actual invoice
provider/document effects still run through the deployed governed stack. For a
live run, follow the SDK's actual LLM integration and use `scripts/agent-run.sh`
on each separately confirmed root with its approved model policy. Resume the same
root after exact human review. The synthetic two-task demo does not reconfigure
a live bridge across roots. Inspect durable operations/versions and ancestor
ledgers rather than accepting the agent's final prose as evidence.

## Implemented, tested and qualified are distinct

| Level | Status at this handoff checkpoint |
| --- | --- |
| Implemented | Local approved-package registry, both domain adapters, common API, typed PDDL importer/search, independent validation, actual tool-use LLM driver, separate model bridge, independent Python/JavaScript clients and optional isolated agent profile. |
| Locally tested | 243 unit tests; 80 real PostgreSQL integration tests (51 existing, 29 extension); five final common-gateway tests rerun after agent status changes; all nine browser workflows; 20 Python references, six Node vectors, 55 client conformance assertions and generated contracts. Frozen Phase 1 pending-operation compatibility passes. |
| Baseline qualified | Existing isolated synthetic Phase 1 invoice/recovery and published native Linux ARM64/amd64 compatibility qualifications remain as documented in their own handoffs. They are not production or live-model qualification. |
| Live LLM completing both domains | **NOT_RUN.** A configured model API key and an owner-approved reachable model endpoint/model were not supplied for live execution. The real transport/driver and isolated path are implemented; scripted transcripts do not count as a live LLM demonstration. |
| Local domain execution | Invoice and report complete through the same deployed kernel using the actual LLM driver's scripted response transport; the independent JavaScript client executes real governed HTTP. The invoice integration asserts one provider call/effect; report approval produces zero forward writes, then the agent produces one update. Creation and conditional recovery are separately charged. |
| Final hosted boundary | Final deployed probes are recorded in the acceptance table below. These qualify the tested local Linux profile only. |

Executed tests assert actual effects and durable accounting for malicious
document/tool instructions, forged approval/evidence, changed approved bytes,
cross-tenant resources, unregistered tools, bypass attempts, concurrent budget
consumption, duplicates, cancellation/revocation, timeout and restart behavior.
The importer itself has no effects; its rejection tests cannot substitute for
gateway/SQL/provider/store evidence. Scripted model responses test the real agent
protocol loop against local services and must retain that qualification label.

## Remaining limitations and next actions

1. Supply a model credential available to the bridge, a reachable approved HTTPS
   host/model, matching human-reviewed model policy and sufficient confirmed
   budgets. Run the actual LLM through invoice and report review/completion under
   isolation; record observed effects, request identities and ancestor accounting.
2. Run the updated CI matrix on native Linux ARM64 and amd64 after publication.
   This extension was verified locally on amd64; the baseline's native ARM64
   results do not qualify changed extension code. Physical MacBook/Docker Desktop
   and production infrastructure qualification also remain outside this run.
3. Preserve installed implementation versions while referenced roots and recovery
   obligations remain active. New package code/digests require explicit owner/admin
   installation; changing Python files does not upgrade existing approval scope.
4. Arbitrary PDDL, executable packages and unknown tools are not dynamically
   trusted. Additional domains use reviewed implementation hooks and supported
   contracts. New providers/tools need their own adapter, observer, reconciliation
   and failure/retry qualification before the boundary can claim those effects.
5. Production authentication/credential issuance, real business catalog imports,
   live invoice delivery guarantees, provider-specific APIs outside the supported
   chat-completions shape and operational/disaster qualification remain separate
   work. The legacy internal Contract/1 shape is a compatibility layer to retire
   through a separately versioned migration, not an agent-facing universal schema.
6. A directly run SDK is not a sandbox. External agents need equivalent credential,
   process, filesystem, model-request, output and egress isolation. SteerArco
   cannot protect unrelated credentials/direct tools, prove provenance of arbitrary
   external prompt memory, or contain host/root compromise. Operators and Docker
   administrators remain trusted.

## Final acceptance and publication record

Raw artifacts and commands are under [extension evidence](evidence/agent-extensibility/).
The final manifest binds the delivered executable files to SHA-256 digests.
Earlier test metadata naming `0a406608` identifies the then-current Git HEAD;
those runs used the extension working tree, not the unmodified baseline. Full
integration passed before the final agent status fix; the affected five HTTP
integration tests and all unit tests were rerun after that fix. Final subsequent
changes only corrected acceptance/demo scripts and were exercised directly.

| Gate | Final result / evidence |
| --- | --- |
| Final source commit and migration set | `b132353`; additive 014/015, unchanged 001–013 and existing native validator/worker/broker/recovery algorithms |
| Complete existing and extension unit/reference/contract checks | PASS: 243 unit tests, 20 references, six vectors, 55 conformance assertions; generated contracts and client build pass; no skips |
| PostgreSQL regression and extension concurrency/accounting/effect tests | PASS: 80 tests, no skips; `final-integration.xml`, `ledger/`, `registry.json`, `delegated-documents.json` |
| Invoice plus report agent loop and independent JavaScript client | PASS with scripted model transport: five final tests, `gateway/runtime-workflow.json`; deployed two-domain demonstration in `deployed-demo.json` |
| Fresh local fixture startup/browser regression and deployed-source identity | PASS: committed stack starts, nine browser workflows; 101 deployed files exactly match source; `checks/` and `browser/` |
| Actual hosted agent filesystem/network/credential/output boundary probes | PASS: authorized root status works; unauthorized paths reject; zero provider call/effect deltas and unchanged controlled storage; `isolation/final-native-boundary.log` |
| Live model execution for both domains | NOT_RUN — missing configured model credential and approved reachable endpoint/model |
| Publication target | Implementation and documentation/evidence commits on `codex/steerarco-agent-extensibility` only; the base checkpoint and `main` are unchanged |

No merge into `main` or production deployment is part of this extension.

The final [manifest](evidence/agent-extensibility/manifest.json) records 16 passing
local checks, commands, limitations, source hashes and resolved harness/configuration
failures. The deployed demonstration records settled ancestor totals: invoice
`send_ops spent=1, held=0`; report `write_ops spent=2, held=1`. A repeat report root
was correctly blocked by the earlier recovery obligation; the final independent
tenant-b run preserved that prior task and passed. Historical evidence and all
existing volumes are preserved. A report restore hold is a live recovery promise,
not permission to reset accounting or erase a previous task.
