# Credential reconciliation verification

Executable source: `2c0e38371019220901ee6d6ffbc2e5cc47c3e2cb`.
[Dedicated CI run](https://github.com/Amanuel-jissa/steerarco/actions/runs/37845586344) passes **699 unit and 36 real-PG18 integration
tests on each of AMD64 and ARM64**, with zero failures/skips. The new cases use
identified Gmail/OAuth fixtures, not live provider/model/agent access.

[results.json](results.json) records source Git blob identities, identical
approved adapter source, tested versions, commands, job/artifact identity and
SHA256 archive digests. Each downloadable artifact contains JUnit, full test
logs and versions.json with exact source SHA256 values. Timestamped excerpts
are retained in ci-amd64.log and ci-arm64.log; complete workflow logs remain
available through the linked run.

The independent full-stack workflow stopped before application tests on the
previously observed Docker Bake CA-file read entitlement. That is BLOCKED, not
a new full-stack pass. Managed workspace execution and actual live Google/native
Mac/Codex/model qualification are separately BLOCKED/NOT_RUN. Reported Gmail
creation with readback401 remains partial live evidence and retains its hold.

No schema, credential-history, approval or accounting reset is required.
Follow [the operator procedure](../../GMAIL_READBACK_RECOVERY.md); preserve the
old unknown operation and use eligibility inspection before its remaining
bounded observation. No production merge or deployment occurred.
