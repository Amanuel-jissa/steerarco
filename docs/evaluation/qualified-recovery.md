# Complete payment predicates and notification recovery

Requirements: C1, C3, C4, C6, C7, REQ-13, REQ-16, REQ-24, REQ-25 and
REQ-26. These are simulator capabilities; no external provider is qualified.

Published jobs require a complete, unconflicted payment observation with the
same canonical account/charge and currency, enough refundable minor units, and
an unexpired two-minute validity bound. Qualified updates retain monotonic
provider sequences and history. Conflicting facts freeze the predicate instead
of silently choosing a favorable answer. Pinned legacy alias-only records retain
their original meaning; the new customer workflow path requires complete facts.

A bounded read can refresh that predicate after exact approval. If the remaining
amount changes from 5000 to 4000, final admission refuses the original 5000
request without consuming its right. It cannot substitute 4000. A later complete
observation of 6000 may satisfy the original predicate without changing approved
bytes. A changed request still needs a new confirmed preparation and exact
approval while preserving the stable business identity.

An unknown notification can now be reconciled against its original operation,
exact request and pinned verifier. Only a matching acceptance record settles the
send hold. An absent, mismatched or unavailable record retains unknown; it never
authorizes another send. Read admissions are charged, bounded (at most eight per
recovery read family, also limited by scope/tenant and compiled program costs),
and status-only on replay. No transaction spans provider access. The independent
simulator now counts reads as well as physical mutations and effects, and keeps
refundable-balance fixtures outside PostgreSQL.

The protected authority service also supports owner-only conservative closure
of an unknown notice. It converts the retained send hold to conservative spend,
preserving factual uncertainty and the closed disposition. A later accepted
receipt is appended separately: execution/accounting history stays conservative,
the factual acceptance becomes known, and delivery remains unobserved. Stop does
not prevent this bounded historical readback. Conflicting provider identities
open an incident.

Changed files: migration 033; bundle recovery and status projection; simulator;
protected authority routing; regression tests and explicit synthetic-currency
fixtures. The authority-role regression recognizes the new dedicated function's
SQL `EXECUTE` denial, which rejects the API before its human-role guard runs.

Validation: **139 integration cases and 37 focused unit cases passed**. See
`qualified-recovery-results.json` for exact commands and source/JUnit hashes.
The operator UI and v2 contracts are the next checkpoint. External test-provider
qualification and production recovery remain separate gates.
