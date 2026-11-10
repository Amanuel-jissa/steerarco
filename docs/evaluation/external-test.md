# External test connector preparation and qualification gate

This checkpoint implements **candidate** Stripe test and Gmail connectors and
signed event ingress. It does not qualify an external service, activate an
external product profile, or extend simulator evidence to real money. The
customer HTTP server still accepts only `SIMULATOR`. No external provider or
official documentation endpoint was contacted: the user requires prior approval.

`external_test.py` provides deterministic Stripe refund preparation with exact
form bytes, account, API version, idempotency key and amount. It permits only
test-key prefixes, performs one primary POST, verifies a matching refund through
readback, and separates record creation, financial processing and bank posting.
PaymentIntent aliases resolve through account/intent/charge reads; the captured
and refunded amounts use checked minor units. Every response remains explicitly
`EXTERNAL_TEST_UNQUALIFIED`. Source time expires after 30 seconds; inspection is
not a reservation against other provider-account writers.

No generic HTTP error establishes financial no effect. An error, lost reply or
unmatched readback after a possible POST remains unknown. Reconciliation uses the
original refund ID or at most three list pages, matching account scope, charge,
amount, currency and operation metadata. Empty, incomplete, duplicate or conflicting
results remain unknown. It never POSTs. The account scope and status mapping are
candidate assumptions that require official-version and designated-account
conformance before product activation. The fixture version
`2025-09-30.clover` is an explicit offline test pin, **not a claim about the current
Stripe API**. Direct versus connected-account header behavior also needs that
qualification.

Gmail uses the existing reviewed exact MIME/request builder and bounded readback.
Credential renewal is an explicit pre-admission operation: it rechecks token
audience, account and required scopes, and preserves exact message bytes. It is
never an automatic renew-and-resend after an uncertain send. This candidate
wrapper conservatively retains unknown for an unqualified HTTP rejection after
transmission. Provider acceptance remains separate from delivery. Stripe test-key
rotation likewise requires an explicit same-account verification; no automatic
key creation or broadening is implemented.

Both connectors default to a transport that refuses provider contact. Their
trusted `before_primary` hook cannot arrive from HTTP/MCP and does not create a
kernel permit. Product wiring must supply the same broker invocation's fresh
final admission only after the external profile's reviewed request/verifier
manifest has been qualified. No endpoint installs these candidates as qualified
blocks. The existing simulator admission, approval, identity and money contracts
are unchanged.

Migration 038 adds a broker-only durable event inbox. The loopback webhook
listener verifies HMAC over the exact raw bytes, a 300-second signature window,
test mode, account and event identity. `refund.updated` and `refund.failed` are
accepted as readback hints. `charge.refund.updated` is off by default and requires
an explicit legacy configuration; it makes no claim about current event delivery.
Concurrent duplicate delivery records once. Different bytes under the same event
identity retain the original digest and a conflict record. Signed event contents
never directly settle a refund, grant authority or trigger another effect.
No webhook forwarding, hosting or deployment was performed.

The remaining external gate requires:

1. Approval to consult the linked official API references and verify the chosen
   Stripe version, event payloads, statuses and account-scope behavior.
2. Designated Stripe test account/charges and Gmail test sender/recipient, with
   credentials supplied through a private local file or existing secret store.
3. A reviewed external request/verifier profile and protected activation on the
   actual admission path; changed bytes/profile require fresh exact review.
4. Authorized test qualification of both workflows, exact readback, error/timeout
   behavior, finite reconciliation, renewal, webhook delivery/replay and account
   identity. Preserve independent provider counters and label exclusions.

There is deliberately no CLI that sends a refund or email outside the final
admission path. Offline transport injection is used only by regression tests.
The external gate is blocked; simulator implementation continues independently.

Evidence: `external-test-results.json` records exact commands, source hashes,
174 passing connector/legacy-adapter/renewal unit cases and 11 real PostgreSQL /
loopback HTTP webhook cases. None of these counts is external qualification.
