# Browser evidence

These records are local fixture and browser conformance evidence. They are not
provider, agent CLI, LLM or external isolation qualification. The tests use actual
HTTP/session/enrollment/database interfaces and the existing controlled-store
and fake-provider effects. The pure connected review test creates no authority,
root, reservation or provider request.

The test platform was Linux amd64, Chromium 151.0.7922.173, Node 24.19.0,
Playwright 1.56.1, TypeScript 5.9.3 and Vite 7.3.6. Dependency versions are from
the existing lockfile. Source was the working tree based on
`da3888601db4e1a9aa590e3fb25ce5ceb4c7f9ab`; intermediate files below do not
represent a later committed branch HEAD. Preserve the final source manifest and
fresh-candidate result separately.

| Record | Outcome and interpretation |
| --- | --- |
| `baseline-ui-results.json` | Original nine regression checks passed against preserved baseline API at port 18000 and intermediate extended UI at port 5173; 76.4 seconds. |
| `candidate-initial-results.json` | Ten of fourteen passed against isolated candidate 18001, including all original nine. Four new tests had selector/loading errors; their original failures are preserved. |
| `candidate-corrected-first-results.json` | Service rejection and side-effect-free policy preview passed. Pairing textarea selector and report preparation completion timing needed corrections. |
| `candidate-resume-corrected-results.json` | Device pairing/revocation and connected request commitment tamper checks passed. The report completed its approved write; its final assertion compared the input body to the package's correctly formatted report. |
| `candidate-resume-sandbox-launch-results.json` | Chromium failed before opening pages because the execution sandbox denied socket configuration. No product checks ran. The next invocation used the environment's network capability. |
| `candidate-resume-second-results.json` | Pairing and connected commitment checks passed again. A completed-report historical review read returned `POLICY_DENIED`, exposing a backend history projection restriction. |
| `candidate-report-completed-first-results.json` | Proof harness used the generic provider payload shape for the existing report binding. Corrected to its existing report `binding.sha256`; no new operation was created. |
| `candidate-management-final-results.json` | All five non-report extension checks passed together against the final UI source at Vite 5174 and candidate API 18001; 18.5 seconds. This includes pairing command/artifact preservation through inspection and approval. |
| `candidate-report-completed-second-results.json` | Completed report bytes, durable document head, operation success, write spending and protected restore hold matched. The final historical graph read returned `POLICY_DENIED`; recorded for the backend projection fix. |

The retained report root is `6e9ce9aa-b373-5816-af07-836ea0912c32`. Its approved
forward operation completed on the original root, with `write_ops` spent `2` and
held `1`. Repeated proof attempts read this same root rather than reset its
budgets or discard its restoration obligation. The explicit
`STEERARCO_BROWSER_REPORT_ROOT` option resumes a prepared root or inspects a
completed root; omit it for the normal fresh-stack workflow test.

The screenshots were copied into this directory before restoring the historical
`docs/evidence/browser` screenshots and `reports/browser-results.json`. Raw
failure logs remain alongside each JSON result. They must not be summarized as
passing final-source checks.

Run the final fifteen checks on a fresh isolated fixture project built from the
final source. Preserve any completed or uncertain histories on earlier test
volumes. Provide the fixture project's operator-bootstrap key through its
protected file/environment and set `STEERARCO_BROWSER_URL`, `STEERARCO_PORT` and
`COMPOSE_PROJECT_NAME` to that project; do not print the key. Start with:

```sh
client/node_modules/.bin/playwright test --config tests/browser/playwright.config.ts
```

The additional six checks cover real single-use device pairing and restricted
identity revocation, truthful service availability and fixture credential
rejection, policy preview without ledger mutation, narrow viewports, the original
root report's exact review/guarded write/durable accounting/IR projection, and
connected provider request tampering. The report embeds hostile instructions and
script source as untrusted content; it checks that these bytes do not execute or
authorize approval. Existing nine regression checks still cover invoice effect
counts, duplicate/replay accounting, uncertain outcomes, tenancy, human approval,
conditional restoration and preservation of a newer edit.
