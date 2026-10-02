# Phase 1 build progress

Scope: Prompt 1 only, B01–B06 plus the minimal M1 API and TypeScript interface.
Current acceptance: **IN PROGRESS — M1 is not accepted**.

## Baseline — 2026-10-02

- Clean local branch `work`, initial commit `1ca1641f465c55e463c6075d0015da40a31f5208`.
- GitHub main inspected at `bf8decfe11829322e94f019938e90bf5c476fa7b`;
  its only added file is `SteerArco_Three_Phase_Build_Prompts.md`.
  The prompt was retrieved through the authenticated GitHub connector because
  shell Git fetch could not connect to the inherited network proxy.
- The repository already contains the complete extracted v1.1 candidate handoff.
  No ZIP or original research PDFs are present in the repository or supplied
  file directories. No claim is made to have read those missing originals.
- Original `MANIFEST.sha256`: **47/47 files verified before modification**.
- Supplied M0: **20 Python reference tests and six Node vectors passed**.
  This is baseline/reference evidence, not PostgreSQL/browser acceptance.
- No AGENTS.md or pre-existing application/demo was found. Original reference,
  source/specification, fixtures, wireframes and structural migration are retained.

## Work underway

1. B01/B02: additive contract-gap decisions, strict transport, bounded reference
   interpreter and independent native validation.
2. B03/B04: PostgreSQL procedures, restricted roles, commands/outbox and root/ancestor ledger.
3. B05: fixture-only API, durable worker, deterministic isolated fake provider.
4. B06: immutable bytes, dependency pins, conditional overwrite/restore and cleanup.
5. Minimal TypeScript confirmation, route, exact review, history/budgets and recovery.
6. Pinned setup, real integration/browser checks, evidence and phase handoff.

## Resumption checkpoint — 2026-10-02

- Inspected branch `work`, HEAD `70b4ba9`, staged/unstaged/untracked files and
  process/container output. No reset or regeneration was performed.
- `docs/SteerArco_Three_Phase_Build_Prompts.md` is absent; the authoritative
  file is at the repository root. Its bytes now match GitHub blob
  `354caa352480f0808c8f9ab606ac177d6887c85b` exactly (removed one import newline).
- Last verified implementation milestone: **35 Python contract/semantic tests
  pass**; preceding Node run passed **55 assertions**, and TypeScript type
  checking passed. Nine authoring consistency checks pass in a disposable copy.
- All 11 current backend modules parse successfully. This is only a syntax
  check, not acceptance of their partly integrated behavior.
- Existing PostgreSQL 18 container is healthy. Its recorded migration is
  `002_kernel`; there are **zero operations, attempts and obligations**. No
  provider/worker/API process was active at inspection. No uncertain send was
  retried. Revised migrations will be tested in a new isolated database,
  preserving this recorded state.
- Partial files retained: database procedures/wrapper, storage/recovery,
  API/broker/worker, client/browser checks, pinned Compose/setup/seccomp.
- **Next unfinished dependency:** finish B03/B04 guards and execute the real
  ledger suite; complete B05/B06 API integration, then run full M1 browser,
  crash/recovery/isolation and fresh-checkout acceptance.
- GitHub refs were fetched successfully with the managed network permission.
  GitHub currently has `origin/main` at `bf8decf`; the local implementation
  checkpoint has **not yet been published**.
- Checkpoint `b467eaf` contains verified B01/B02 code, generated client contracts,
  tests, evidence and the obligation map. `eb4e0d3` merges the current remote
  prompt commit without discarding local work.
- Publishing `HEAD` to `codex/phase-1-m1` was rejected by automatic approval
  review because publication was not explicitly authorized. No remote branch
  was created. This does not block local implementation or acceptance checks;
  publishing requires the user's explicit approval after reviewable checkpoints.

All production/live connector gates and Phase 2/3 work remain pending. The
acceptance report will name failures and infrastructure NOT_RUN results rather
than count mocks, skipped tests or M0 as implementation evidence.

## Full implementation checkpoint after second interruption

This checkpoint preserves **all current task source, migrations, setup, client,
tests and recorded evidence**, including previously untracked files. It is an
unfinished implementation snapshot, **not an accepted M1**. Local credentials,
installed dependencies, container volumes and browser session traces remain
preserved outside Git under the existing ignore rules.

State inspected before checkpoint: branch `work`, parent `eb4e0d3`, two modified
tracked documents and the untracked implementation files. No staged changes were
lost, and no repository reset, cleanup, checkout replacement or generated-module
rebuild was performed. The app has no attached terminal; saved evidence and
command outputs were inspected instead.

Last observed checks before the interruption:

- 35 contract/semantic tests and 13 execution-binding tests passed.
- Node conformance: 55 assertions / six published vectors passed.
- UI type/build passed; the isolated browser canonicalization scenario passed.
- Recovery agent observed 11 real PostgreSQL/encrypted-storage tests passing;
  additional tests were subsequently added and must still be rerun/captured.
- Pinned container image built. Full stack startup **failed**, with an initial
  janitor sandbox/startup issue followed by a Docker network-namespace/exit-event
  error. A janitor startup wrapper is present but is not yet verified.
- Ledger and runtime integration tests exist; completed passing results are not
  yet recorded. Full browser, isolation and fresh-checkout acceptance are NOT_RUN.

Exact next action: inspect current container and database outcomes without
replaying effects; verify the partially added janitor wrapper and ledger/runtime
tests; resume the real PostgreSQL suites and a separate clean stack startup.
Then close remaining review findings, run browser/isolation/fresh-checkout checks,
and write the Phase 1 handoff and gate report. Stay within Prompt 1.

GitHub remains unchanged: checkpoint publication requires explicit user approval
after the earlier automatic approval rejection. All checkpoint commits are local.
