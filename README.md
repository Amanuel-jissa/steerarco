# SteerArco — governed domains and agents

**Customer-evaluation release:** use the [local simulator handoff](docs/evaluation/HANDOFF.md)
for the refund workflows, guided editor, exact review and recovery application.
Its [capability manifest](docs/evaluation/capabilities.json) separates simulator
acceptance from external test, supervised live and production qualification.
The setup links below describe the preserved earlier application.

SteerArco keeps one governance kernel for approved domain packages and agent
clients. A package supplies bounded planning models and the execution contracts;
an agent proposes work through the governed API. Exact human approval, current
permissions, tenant isolation, shared root budgets and durable outcome accounting
remain independent of the agent and model.

The extension adds an immutable approved package registry, a generic task proposal
envelope with versioned payloads, bounded typed PDDL import, invoice and controlled
internal-report packages, a provider-neutral Python tool-using LLM client, and an
independent JavaScript client. The invoice compatibility path retains its original
contracts. Report updates reuse controlled-document snapshots and conditional
restoration; a newer human edit is preserved.

**Start here:** [SteerArco from scratch](docs/FRESH_START.md) takes a Mac from
`git clone` to a governed Codex Gmail draft and send: one `scripts/live-compose.sh setup`
command, then a dashboard checklist. `scripts/live-compose.sh wipe-all` removes
earlier installations first.

The latest [production hardening pass](docs/PRODUCTION_HARDENING.md) lists fixes,
deployment steps and the product decisions still open.
Current changes, executed evidence, limitations and next steps are recorded in the
[live integration handoff](docs/LIVE_INTEGRATION_HANDOFF.md) and preserved
[package extension handoff](docs/AGENT_EXTENSIBILITY_HANDOFF.md). Connected Services,
Connected Agents and Scope & Rules reuse the original governance kernel. The
new issue-triage and bounded service-workflow packages use the same immutable
execution representation, exact review, ledger and trusted verifier boundary.
Implementation, local tests,
deployed isolation and live model/tool qualification are separate statuses. A real
LLM run requires configured model credentials and an authorized endpoint; absent
those inputs its status is **NOT_RUN**. Production qualification remains pending.

Start the synthetic application with `scripts/dev-up.sh`, then follow
[setup](docs/SETUP.md), the [agent SDK](docs/AGENT_SDK.md) and
[supported PDDL subset](docs/PDDL.md). Package installation and root/content approval
require an entitled human. An agent receives no operator bootstrap or tool/provider
credentials. External agents must enforce their own independent execution
boundaries; SteerArco governs work submitted through its controlled interfaces.

For a designated self-hosted test tenant, follow [live setup](docs/LIVE_SETUP.md),
[service connections](docs/SERVICE_CONNECTIONS.md), [one-command onboarding](docs/AGENT_ONBOARDING.md)
and [scope rules](docs/SCOPE_RULES.md). Fixture identities cannot authorize live
operations. Native agent/provider qualification remains separate from installing
the bridge or passing simulated-provider tests.

For Google operator sign-in and Gmail/Calendar browser consent, follow
[Google quickstart](docs/GOOGLE_QUICKSTART.md). The first-run helper verifies the
operator's Google subject before tenant provisioning and configures the operator's Web
OAuth client once in protected API storage. Account passwords stay on Google's
official page. Codex/Claude keep their native provider login; SteerArco pairs only
a restricted governance identity. Actual Google sign-in/consent, designated-account
effects and native agent/model qualification remain **NOT_RUN** until exercised.

**Preserved baseline:** Phase 1 local M1 was accepted at executable source
`86f4508`, with later native ARM64/amd64 compatibility verification. See its
[handoff](docs/PHASE_1_HANDOFF.md), [gate report](docs/PHASE_1_GATE_REPORT.md),
[compatibility handoff](docs/APPLE_SILICON_HANDOFF.md) and
[build progress](docs/BUILD_PROGRESS.md). Those historical results are not evidence
for newly changed code. MacBook Air setup uses [Docker Desktop](docs/MAC_SETUP.md).

The [current Markdown specification](SteerArco_Production_Specification.md), sections 49–50,
and [updated Phase 2/3 prompts](SteerArco_Three_Phase_Build_Prompts.md) govern the
extension scope. The bundled PDF remains the historical v1.1 authoring snapshot
until rebuilt and verified. Original authoring materials below remain preserved
as provenance; current runtime status comes from the implementation handoffs.

**Historical authoring baseline (current implementation status is above).**

Start with **SteerArco_Production_Specification.pdf** (56 pages). The linked contents and outline navigate all 48 numbered sections. Its final two pages give the ordered backlog and first transactional milestone.

This is an implementation specification plus a small runnable design laboratory. It is not a deployed product or a production certification. All live connector, PostgreSQL concurrency, browser, recovery infrastructure and disaster-recovery gates remain open.

## Contents

| Location | Purpose |
|---|---|
| `SteerArco_Production_Specification.pdf` | Navigable engineering specification; source audit, protocols, eight traces, six layouts, gates and backlog |
| `SteerArco_Production_Specification.md` | Editable source; keep the `ui/` folder beside it for layout images |
| `contracts/kernel.schema.json` | Draft 2020-12 contracts: 48 definitions including domain, typed IR, operations, evidence, approvals, budgets and recovery |
| `contracts/openapi.json` | OpenAPI 3.1.1: 35 paths; exact command envelopes and authoritative read views |
| `contracts/adapter_protocol.py` | Python protocol interfaces; no live adapter implementation |
| `contracts/semantic_checks.json` | Checks that wire schemas cannot establish |
| `contracts/test_cases.schema.json` | Machine-readable fault-case catalog shape |
| `db/001_core.sql` | PostgreSQL structural migration; required procedures, transition triggers, runtime roles and policies still to implement |
| `examples/` | 13 schema fixtures, with synthetic byte/digest references; not dispatchable production objects |
| `reference/` | Serial reference ledger, fake provider, recovery model and selected semantic checks |
| `tests/cases.json` | 40 required acceptance-case definitions; all marked REQUIRED_NOT_RUN for their intended integration environment |
| `tests/requirements.json` | 34 requirement families mapped to modules, tests, experiments and gates |
| `tests/experiments.json` | Eight experiments that must close high-risk assumptions |
| `tests/backlog.json` | Ordered implementation work packages B01-B14 |
| `tests/hash_vectors.json` | Six Python/JavaScript canonical-hash vectors |
| `ui/` | Six editable SVG wireframes, generated from the PDF build script |
| `sources/` | Supplied-file inventory with SHA-256 and official source URLs; source PDFs are not redistributed |
| `validation_report.json` | Actual authoring checks and explicit limits |
| `tests/pdf_build_report.json`, `tests/pdf_qa_report.json` | Pagination/navigation/layout evidence |
| `CONSISTENCY_REVIEW.md` | Corrections and remaining implementation risks from the critical review |

## Run the supplied local milestone M0

From the extracted package root:

```bash
python3 -m unittest discover -s reference -p 'test_*.py' -v
node reference/hash_vectors.mjs
```

The Python checks use only the standard library. No provider credentials, network requests, PostgreSQL installation or customer data are used. Twenty reference checks and six cross-runtime hash vectors passed during authoring. The fake provider's effect log is privileged test introspection; production code must not pretend it can observe that log.

The reference model is serial and in memory. Its pickle restart example is not an application durability or disaster-recovery test. A fake successful replay is conditional on the configured fake provider; it does not qualify Resend. The JavaScript canonicalizer covers the specified restricted profile, not arbitrary JCS values or a duplicate-key JSON parser.

## Validate or rebuild artifacts

Use an isolated Python environment. `scripts/requirements-authoring.txt` records the versions used to create/check the artifacts. These are authoring dependencies, not a production runtime dependency recommendation.

```bash
python3 -m pip install -r scripts/requirements-authoring.txt
python3 scripts/validate_artifacts.py
python3 scripts/build_pdf.py
python3 scripts/check_pdf.py
```

The build script expects DejaVu fonts under `/usr/share/fonts/truetype/dejavu`; configure the font directory for another operating system. It rebuilds the PDF and SVG layouts from the editable Markdown and code-defined wireframes. Poppler can render the PDF to PNG for human visual inspection. The PDF checker verifies pages, links and bounds, but cannot replace visual review.

`validate_artifacts.py` overwrites `validation_report.json` with the local run's evidence. SQL validation there is syntax parsing with pglast, not execution against PostgreSQL. No listed production gate becomes PASS as a consequence of these scripts.

## Continue implementation

Read the extension handoff and `docs/BUILD_PROGRESS.md`, then use the revised
Phase 2/3 prompts and B07–B14 backlog. Preserve the accepted M1 behavior, immutable
historical bindings and additive migrations. A new compatible domain extends the
approved package/adapter registry without changing the authority, ledger,
scheduler or native validator algorithms. Required live and deployed evidence
remains a release gate; local synthetic results do not qualify production.

The prose defines required behavior; endpoint-specific OpenAPI contracts define requests. Schemas only define shapes. The generic Command definition is a base envelope; use each endpoint's concrete request schema. If artifacts conflict, stop that path and amend all affected artifacts together. Do not resolve a discrepancy by granting authority or discarding an unknown outcome.
