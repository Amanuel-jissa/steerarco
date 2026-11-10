# Local implementation milestones

All commits below are local on `codex/customer-evaluation-release`, based on `e366cd920e4b53c71765bfc844ff6cbd961d3fb9`. No push, merge or deployment was performed. Each report includes exact commands, changed files/hashes and unrun cases. Historical development failures remain recorded; final acceptance is reported separately.

| Commit | Coherent change | Evidence |
| --- | --- | --- |
| `80f86c427c88495f14493e7138d05a59c49fd28b` | fix(dispatch): make replayed receipts status-only (C3) | [C3-results.json](C3-results.json) |
| `9c39a551d97119c84472768434a1f62ec62bdb02` | feat(workflows): approve exact bundles and gate notices on issuance (C1) | [C1-results.json](C1-results.json) |
| `c542d99f2a8c3719d112d22daf9c856638b1c24b` | feat(identity): bind refund entitlements to canonical provider keys (C5) | [C5-results.json](C5-results.json) |
| `39ebfb2dc967d5e0e610960fd7c6ff9072255689` | feat(finance): retain monetary exposure across closure and windows (C6) | [C6-results.json](C6-results.json) |
| `05f97dbc23b74c40e333fc413ebe7891a4ae4dfc` | feat(runtime): gate upgrades before admission and pin prior verifiers (C7) | [C7-results.json](C7-results.json) |
| `257ab7e2d61602c18796e9cb963eb5f0a1ea940e` | feat(authority): isolate human widening behind independent SQL role (C4) | [C4-results.json](C4-results.json) |
| `02f07c9f2e155618d79b6f658c4f9ce72ba89094` | feat(workflows): check confirmed independent intent obligations (C2) | [C2-results.json](C2-results.json) |
| `4fc4a0b74cd6a85a03a9ed18f2c0263ec162e1bd` | feat(workflows): compile typed bounded programs with independent validation (REQ-10, REQ-11) | [compiler-results.json](compiler-results.json) |
| `c2d1e8111c270493d9d0868e3414da891cf1245b` | feat(workflows): require independent immutable publication (C4, REQ-12) | [publication-results.json](publication-results.json) |
| `1d6440b43d6b5efb691990da1da477c8d0a11af2` | feat(workflows): enforce published programs at final admission (REQ-11, C3) | [workflow-runtime-results.json](workflow-runtime-results.json) |
| `1eb45c051068637d3f15dc1722577cc910e2fccd` | fix(recovery): check fresh payment facts and reconcile unknown notices (REQ-24, C6) | [qualified-recovery-results.json](qualified-recovery-results.json) |
| `44ed5fb97747f0ea56f62658f88ff048046471ca` | feat(status): share current JobView and revision-aware approval (REQ-27, REQ-28) | [job-view-results.json](job-view-results.json) |
| `74cea06f8d103a22eed35a29d9c6279d298ab19d` | feat(evaluation): connect independent operator and agent services (REQ-28, C4) | [application-api-results.json](application-api-results.json) |
| `1bf94d4d9e5940b602b39712fa670bae93ce5ba0` | feat(operator): complete governed authoring and recovery views (REQ-29, C6) | [operator-ui-results.json](operator-ui-results.json) |
| `de7ba45d077ecc7bcd92975079f0a04d3e38c885` | fix(evidence): enforce source-time payment freshness (REQ-24) | [payment-freshness-results.json](payment-freshness-results.json) |
| `e0ba59d063bae010a29e4a66fb66893234352105` | feat(api): return validated status-only command receipts (REQ-28, C3) | [command-receipts-results.json](command-receipts-results.json) |
| `8b31f7455783f73d74d421d117383089d381a6a9` | feat(connectors): stage bounded test adapters and signed event ingress (REQ-21, REQ-23) | [external-test-results.json](external-test-results.json) |
| `1b7e076462db6091a37e365903b5daa76e4ab209` | fix(recovery): keep evaluation restores fenced and rehearse rollback (C8) | [C8-results.json](C8-results.json) |
| `d705b364157c2347f8b0478cb5009338c7617cf8` | feat(evaluation): ship reproducible local setup and customer handoff (REQ-32) | [setup-results.json](setup-results.json) |
| `d1115b489ac27b870e81a5706e04e29017016222` | test(agent): track the receipt-aware packaged client version (REQ-28) | 10 pairing regressions passed; final full unit run also passes. |
| `3dfc5373f22584e69106df8f2966b4fb2102e3f5` | fix(agent): select evaluation tools from paired credentials (REQ-28) | [pairing-profile-results.json](pairing-profile-results.json) |

Final source validation at `3dfc5373f22584e69106df8f2966b4fb2102e3f5`: **923 unit / 388 PostgreSQL integration tests, zero failures/errors/skips**. Browser acceptance: **11/11 journeys**, zero flaky/skipped/unexpected results. Final TypeScript conformance: **49 assertions** over five server-built views; TypeScript/Vite build passes. See [final-results.json](final-results.json) for exact commands, source hashes, versions and per-run source commits.

C8 restored a database with zero attempts while the independent provider retained one effect. Old worker/logins were stopped/revoked; new admission remained fenced. Missing authority evidence also retained the committed fence. Production reconstruction is not claimed.

Fresh source archive setup installed locked dependencies into a new venv, migrated a new database and built the client. The ready local session has 24 unused synthetic cases, zero jobs and zero provider calls. Human login and the cases/workflows/jobs/provider views pass.

External candidates and event ingress pass offline tests. Official API/account qualification, protected external activation and actual test-service conformance remain blocked pending authorized provider contact. Supervised live and production are disabled. Customer-session measurements are unrun.
