# Controlled storage and recovery interfaces

`storage.FileStore` is the writer-side implementation. `storage.HTTPStore` is
the API/broker client; it does not mount files or receive encryption keys.
`recovery.RecoveryService` performs byte verification before calling the
transactional PostgreSQL recovery commands. PostgreSQL owns authority, budgets,
document heads, resource generations, pins and recovery state. Storage verifies
actual ciphertext, plaintext digest, key, metadata and decoder dependencies.

Each stored value has immutable blob, key-version, version-metadata and decoder
resources. New versions use new storage generations. The writer cannot remove
existing files. The janitor can delete a specific fenced generation only after
PostgreSQL marks it for deletion; that state cannot return to AVAILABLE. A pin
and a deletion decision serialize on the same resource lock. A later upload of
identical bytes cannot revive an old deletion generation.

Snapshot preparation reads and verifies the current document version, pins its
complete dependency set and reserves both forward-write and restoration
capacity. Exact overwrite approval commits the proposed bytes and expected
document head. The forward write creates a new immutable version and spends
only its forward reservation. Snapshot preparation also protects capacity for the future restore node, so a later node limit cannot strand the promise. A restoration rechecks current policy and
membership, authority expiry, verified original bytes and the exact forward
result head. Its atomic compare-and-swap creates another version containing
the original bytes and consumes the existing restoration reservation once.

A newer human head yields CONFLICT without overwriting it or releasing the
restoration hold/pins. Corruption, a missing key, revocation, cancellation or
expired authority cannot erase a pending obligation. Cancellation explicitly chooses continued valid restoration or revoked restoration authority; revocation retains the obligation, pins and holds until a new exact owner decision. Exact owner review can
renew, retain, abandon or close a satisfied obligation; these resolutions do
not settle unrelated uncertain sends. Restoring a document never undoes email.

The HTTP interface exposes fixture preparation/overwrite/human edit plus the
shared recovery command envelopes. Agents cannot acquire human approval through
these routes. Only the synthetic local fixture mode is enabled in this phase.
Production storage/KMS selection and disaster-recovery survival require their
later-phase evidence.

`tests/integration/test_recovery.py` uses a new real PostgreSQL 18 database,
restricted logins, encrypted files, independent connections and barriers. Its
tests cover restoration and duplicate commands, a human edit after preflight,
insufficient capacity, one unresolved obligation per target, corruption and
missing keys, expiry and exact renewal, retained/abandoned obligations, all four
pin kinds, both pin/deletion lock orders, stale deletion generations, tenant and
role boundaries, current membership and successful-goal closure. Set
`STEERARCO_RECOVERY_EVIDENCE_DIR` to retain the durable table trace. The acceptance
report, rather than this interface document, records the tested source version
and results.
