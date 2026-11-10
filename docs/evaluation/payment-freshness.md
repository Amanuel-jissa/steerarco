# Source-time payment evidence (REQ-24)

The Companion's proposed initial maximum age is now **30 seconds**. Migration
037 records the source observation time, caps its effective expiry by current
policy and checks age again at actual final admission. A future source expiry
cannot disguise an old observation. Missing, future, out-of-order or expired
timestamps are refused. Same-sequence conflicting facts remain conflicted.
History retains source and effective expiry; migration expires prior records
whose source time was not recorded and requires a fresh read.

The initial policy field is `evaluation_payment_max_age_seconds`. Disposable
setup exposes `--payment-max-age-seconds` (1–120 seconds, default 30); it is stored
in the immutable tenant policy version. A later policy change must use a new
policy epoch and fresh authority. It cannot revive old approvals. Source expiry
may impose a shorter interval. Inspection is not an atomic provider reservation;
unrelated provider-account writers remain outside this guarantee.

Exact review and run views offer a bounded refresh of the same payment. It
neither substitutes request bytes nor grants authority. A delayed browser review
was held past expiry, found approval disabled, explicitly refreshed the payment,
retained the bundle digest and completed the first refund admission.

`payment-freshness-results.json` records exact commands and source hashes:
28 PostgreSQL/HTTP cases, three browser journeys, the client build and 46 wire
assertions passed. Both reference workflows use the new default. External
freshness conformance is unrun and remains a separate qualification gate.
