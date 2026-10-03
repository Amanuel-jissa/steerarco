# SteerArco engineering handoff — v1.1 candidate

**Phase 1 local M1 is accepted** at executable source `86f4508`.
The Python/PostgreSQL kernel and minimal TypeScript invoice/recovery workflow
passed their required local checks, including an independent fresh checkout
and all nine browser scenarios. See the [handoff](docs/PHASE_1_HANDOFF.md),
[gate report](docs/PHASE_1_GATE_REPORT.md), [setup](docs/SETUP.md) and
[build progress](docs/BUILD_PROGRESS.md). Phase 2 has not started;
live sending and production qualification remain pending.

Local fixture startup is `scripts/dev-up.sh`; it uses pinned PostgreSQL 18 and
isolated services. Human login requires the operator bootstrap file shown by
setup. Live sending and production authentication are disabled in this phase.

**MacBook Air / Apple Silicon:** use [the Mac setup guide](docs/MAC_SETUP.md).
Native ARM containers run through Docker Desktop; no UTM or Ubuntu installation
is needed. The Phase 1 behavior is preserved. Platform verification and its
limits are recorded separately in [the compatibility handoff](docs/APPLE_SILICON_HANDOFF.md).

The original handoff below remains the source specification. Its original
manifest was verified before implementation; baseline evidence is in
`docs/evidence/baseline/`. New implementation evidence is recorded separately.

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

## Implement next

Follow B01-B06 to establish strict contracts, the independent semantic baseline, actual PostgreSQL procedures, durable attempts and protected restoration. Build the minimal fixture API/panel required by M1, then expand through B07-B14. Run E01-E04 before enabling live sending. Preserve requirement IDs and capture reproducible failing interleavings.

The prose defines required behavior; endpoint-specific OpenAPI contracts define requests. Schemas only define shapes. The generic Command definition is a base envelope; use each endpoint's concrete request schema. If artifacts conflict, stop that path and amend all affected artifacts together. Do not resolve a discrepancy by granting authority or discarding an unknown outcome.
