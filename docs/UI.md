# M1 TypeScript interface

The minimal interface follows the supplied `ui/front.svg`, `ui/review.svg`, `ui/history.svg`, `ui/recovery.svg` and immutable-route requirements. Original wireframes remain untouched. Full generated topology, visual editing, administration, OIDC, bounded planning and live connectors remain Phase 2/3 work.

Start the complete local system with `scripts/dev-up.sh`, then open `http://127.0.0.1:8000`. Enter the operator key from `.runtime/operator-bootstrap` and select tenant A or B. The key is a local operator credential; it is not bundled into the client or available to agent fixture tokens. Human sessions use an HttpOnly SameSite cookie and server-generated CSRF token. API bearer identities remain separately scoped agents. Production login is not enabled.

1. Create a task using the curated invoice/contact and selected deterministic fake-provider behavior.
2. Inspect and confirm the exact structured contract, then prepare the fixed route.
3. Open **Executed route** to inspect the immutable IR returned by the runtime and its semantic digest.
4. Open **Exact review**. Inspect full sender, To/CC/BCC, subject, Unicode plain-text body and exact attachment filename, version, byte length and SHA-256. Download the attachment or complete serialized provider request. The browser independently verifies both hashes, all reviewed fields and attachment bytes against the manifest and serialized request. A verification failure disables approval.
5. A human reviewer checks the review acknowledgement and approves. Dispatch remains a separate server command with final authority/version/capacity checks. The task panel displays durable lifecycle, acceptance, independent delivery status, recovery health and approved/spent/held counters using `BigInt`.
6. In the lost-response fixture, refresh to observe UNKNOWN and its held send. Qualified fake replay uses the same immutable operation; the conservative profile disables replay. Cancel cannot erase uncertainty.
7. In **Recovery**, prepare the verified snapshot, review the exact proposed document content and approve its overwrite. Restore the original bytes, or first create the separate newer-human-edit fixture and observe the restore conflict. The conflict preserves the newer head, original snapshot/key pins and held write capacity.

All visible execution values are read from the API. There is no optimistic completion. **Refresh state** reloads authoritative data and shows the read time. Source/manifest details remain available for inspection. Status uses explicit text as well as color. Narrow screens stack cards without hiding destinations, attachment commitments or decision controls.

The client consumes generated `RunState`, `ReviewView`, `CommandResult` and integer types from `client/src/contracts.ts`; standard API responses pass the shared schema validator, and all responses use its duplicate-key/numeric-safe parser. Local fixture projection types are explicitly separate in `client/src/api.ts`. `scripts/generate_contracts.py --check` verifies generation. Human approval uses the exact returned challenge/binding/revision and clears the acknowledgement when those commitments change.

## Reproduction and evidence

- `npm ci --prefix client` installs pinned dependencies from `client/package-lock.json`.
- `npm run build --prefix client` performs strict TypeScript checking and writes static assets to `client/dist`, served by the Python API. Optional development: `npm run dev --prefix client` serves port 5173 and proxies `/v1` to API port 8000.
- `npm run test:browser --prefix client` runs Chromium against the real local API, PostgreSQL, worker, store and fake provider. Set `STEERARCO_BROWSER_URL` for another local origin and `CHROMIUM_PATH` for another Chromium executable. Tests require the actual local operator key through its generated file or `STEERARCO_OPERATOR_KEY`.
- Browser tests compare the reviewed request to the **actual fake-provider SQLite body**, inspected by the privileged test controller through `scripts/dev-compose.sh exec`. This evidence is not a capability exposed to the browser, API or production connector. The UNKNOWN test inspects the effect before replay, then verifies one effect and two calls afterwards.
- Browser JSON output is `reports/browser-results.json`. Failure traces/screenshots are under ignored `.runtime/browser-artifacts` because traces can contain local test session credentials. Do not publish these raw traces without redaction.

Final M1 evidence: production build and shared schema/type generation passed;
all nine Chromium workflows passed in the independent committed fresh checkout,
including actual reviewed/provider bytes, UNKNOWN/replay, restore/conflict, tenant
and agent/CSRF boundaries, 390px viewport and sixteen material transport mutations.
The canonical profile case covers all six published vectors, duplicate keys,
large integers and overflow. The earlier mobile overflow was corrected by sizing
the task selector within its field; the failed execution remains preserved.
See `PHASE_1_GATE_REPORT.md` and `evidence/fresh-checkout/reports/browser-results.json`.
This accepts the minimal M1 interface; full six-view accessibility/operator
qualification remains with Phases 2/3. The confirmed fixture uses SNAPSHOT mode.
