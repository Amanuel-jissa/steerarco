# Local integration evidence

Executable candidate: `28361ff91aa421ebddab48582d4d0e9c891ef082`, based on
`da3888601db4e1a9aa590e3fb25ce5ceb4c7f9ab`. This directory records local
implementation verification. Real provider, external IdP, LLM and native-agent
execution are **NOT_RUN**; fixtures and injected transports are identified below.

| Final check | Result | Evidence |
| --- | --- | --- |
| Python unit suite | 473 passed; zero failures/errors/skips | `final-unit.log`, `final-unit.xml` |
| PostgreSQL18 integration suite | 150 passed; zero failures/errors/skips | `final-integration.log`, `final-integration.xml` |
| Reference interpreter | 20 passed | `final-reference.log` |
| Node semantic hash vectors | Six passed | `final-node.log` |
| Generated contracts | PASS | `final-contract-generation.log` |
| Client conformance | 55 assertions passed | `final-client-conformance.log` |
| TypeScript/client build | PASS | `fresh-checkout/client-build.log` |
| Committed archive startup, HTTP and deployed source | PASS; 134 deployed files match | `fresh-checkout/` |
| Existing process/storage/network isolation | PASS | `fresh-checkout/isolation.log` |
| Physical hosted-agent boundary | PASS; zero provider calls/effects and unchanged controlled store | `fresh-checkout/agent-isolation.log` |
| Browser workflows | All fifteen passed; zero failures/skips | `fresh-checkout/browser.log`, `fresh-checkout/reports/browser-results.json` |
| Standalone self-hosted test runtime | See final current-source startup record | `live-runtime-final/` |

The unit and PostgreSQL suites ran against frozen working-tree application/test
bytes subsequently committed in the candidate above. A separate archive of that
commit supplied fresh startup/build/browser/isolation checks. Final hashes and
versions are in `verification-manifest.json`. The final documentation/evidence
commit changes no executable source.

Integration checks create disposable databases with real PostgreSQL restricted
roles. Existing invoice/report checks exercise a persistent local fake provider
and controlled storage. Connected-provider checks inject explicit test transports
and assert their observed effects, trusted readback, durable ancestor spending,
retained uncertainty holds and absence of duplicate mutation. HTTP smoke tests
use the actual operator/enrollment/package/kernel interfaces with injected
provider responses. Their success does not qualify an external provider.

The archived browser run includes device pairing/revocation, honest service
availability, side-effect-free policy preview, exact report execution and ledger,
stored validated IR, changed provider-request commitments, tenancy, approval
separation, duplicate handling, uncertain outcomes and conditional restoration
protecting newer edits. It uses fixture login and designated fixture resources.
Physical agent probes create one-shot restricted containers without starting a
model bridge. Running-profile route checks and actual live model use are marked
`NOT_RUN` in that physical probe's result.

Reproduce using locked dependencies and a disposable PostgreSQL18 administrator
DSN in the protected `STEERARCO_TEST_ADMIN_DSN` environment variable:

```sh
PYTHONPATH=backend STEERARCO_MODE=local-fixture .venv/bin/python -m pytest tests/unit -q --tb=short
PYTHONPATH=backend STEERARCO_MODE=local-fixture .venv/bin/python -m pytest tests/integration -q --tb=short
python3 -m unittest discover -s reference -p 'test_*.py' -v
node reference/hash_vectors.mjs
PYTHONPATH=backend .venv/bin/python scripts/generate_contracts.py --check
node scripts/check_client_contracts.mjs
STEERARCO_FRESH_PORT=18002 STEERARCO_FRESH_AGENT_BOUNDARY=1 \
  STEERARCO_FRESH_EVIDENCE_DIR=docs/evidence/reproduced-live-extension \
  scripts/acceptance-fresh-checkout.sh 28361ff91aa421ebddab48582d4d0e9c891ef082
```

Set `STEERARCO_EVIDENCE_DIR`, `STEERARCO_RECOVERY_EVIDENCE_DIR` and `TRACE_DIR`
to separate output directories when recording durable traces. Do not overwrite
historical evidence. The fresh runner removes only its own temporary fixture
project/volumes. Earlier baseline/candidate and self-hosted validation volumes
remain preserved. No production deployment or live effect was performed.

Earlier records remain visible. `pre-final-integration` has three HTTP smoke
failures caused by a numeric provider ID reaching the strict JSON boundary;
explicit transport normalization corrected them before the complete passing
rerun. Earlier browser failures and the completed-root historical graph denial
are described in `browser/README.md`; migration021 provides authorized read-only
history without reopening execution. `baseline-integration` is an incremental
regression run, not an unchanged-checkout claim. Official source pins and
incremental component records retain their own scope and source hashes.

Use [the first-run guide](../../LIVE_SETUP.md) and
[bounded live smoke tests](../../LIVE_SMOKE_TESTS.md) after connecting explicitly
designated test accounts. Every live action still needs confirmed scope, current
permissions, exact independent approval and original-root accounting. A returned
agent success string is not trusted outcome evidence.
