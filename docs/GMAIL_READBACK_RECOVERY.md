# Retained Gmail operation: readback credential recovery

This guide repairs a known-ID uncertain operation without another Gmail write.
An HTTP401 from the readback means Google rejected that observer's credential;
it does not prove that the original creation failed, and it does not identify
whether the token expired, was revoked or was otherwise invalid.

## What changed

The original reconciliation path used only the immutable connection revision's
access token. A later **Refresh health** stored a renewed token in a new version,
leaving that historical token unchanged. Reconciliation now may use the verified
active newer version of the **same Google OAuth grant** for its one read:

- Original tenant, connection, service, owner, account and provider scope set match.
- Current connection owner/resource/action gates pass.
- Protected OAuth client ID and refresh token match exactly.
- Original approved adapter source/configuration still matches.
- The provider identifier comes from the original durable receipt, and the original
  adapter still verifies the exact approved content and operation Message-ID.

No automatic OAuth refresh, provider write retry, new root, approval change,
credential-history rewrite or accounting reset occurs. The observer records
historical connection revision and credential revision used in successful evidence.
A rotated/different refresh token, changed client/account/scopes, revoked or unhealthy
connection or changed verifier does not qualify for the newer credential. The
historical path stays available for previously admitted observations; unusable
historical credentials leave the operation uncertain.

Transport credentials are separate from immutable authority/content bindings.
Forward dispatch continues to require the exact current connection revision;
this recovery exception supplies no forward task authority.

## Update the retained self-hosted server

Use your existing checkout, configuration directory, Compose project, port and CA
bundle. Confirm the checkout is on `codex/steerarco-agent-extensibility` and inspect
`git status --short` before updating; preserve local work and stop on a conflict.
Do not reinitialize configuration, delete volumes or replace encryption keys.

```sh
git pull --ff-only origin codex/steerarco-agent-extensibility
scripts/live-compose.sh build api
scripts/live-compose.sh up -d --no-deps --force-recreate --wait --wait-timeout 120 api connected-broker
```

Both services use the same rebuilt image. No SQL migration, package reinstallation,
agent enrollment or root rebinding is required. API restart cancels browser sessions
and pending OAuth flows; open the configured dashboard and sign in again.

## Inspect without spending a provider read

Run this on the trusted operator host through the broker container. Replace the
two UUID placeholders with the retained operation's actual identifiers.

```sh
scripts/live-compose.sh exec -T connected-broker python scripts/reconcile-connected.py \
  --root ROOT_UUID --operation OPERATION_UUID --inspect
```

This reads local metadata/eligibility only. It prints the task's connection ID,
historical/current revisions, account and whether the approved verifier matches.
Credentials are processed only inside the protected server and never printed.
There is no HTTP/SDK/MCP endpoint exposing this operator helper.

## Renew the same connection and check eligibility

In **Connected Services**, select the exact connection ID from inspection, confirm
the designated account and original restrictions, and click **Refresh health**
once. Keep **Scope & Rules** and task content unchanged. Wait for ACTIVE/HEALTHY;
then rerun the inspection command. Require:

```json
{
  "approved_verifier_matches": true,
  "newer_same_grant_credential_available": true
}
```

This eligibility check is not outcome evidence or task authorization.
If refresh becomes REFRESH_UNCERTAIN, fails, or the proof flag stays false, stop.
A new OAuth consent/reconnection is not proof of continuity with an old refresh
grant. Do not spend more reconciliation attempts trying a different account/token.
Rotated/revoked historical grants require a separately designed and qualified
reconciliation credential reauthorization workflow.

## Make one bounded observation

Choose a new stable key for this explicit observation. Reuse that same key if
inspecting a lost response; do not invent new keys for automatic retries.

```sh
scripts/live-compose.sh exec -T connected-broker python scripts/reconcile-connected.py \
  --root ROOT_UUID --operation OPERATION_UUID --key gmail-readback-recovery-001
```

The original kernel admits/meters at most one provider GET for that key. Existing
root/ancestor budgets and the three-observation limit still apply. HTTP status and
Gmail comparison flags contain no token, raw MIME or message contents; these flags
are diagnostic only. The unchanged trusted adapter decides completion.

Then use `steerarco_status` in the same fixed-root agent session. Successful
verification reports operation SUCCEEDED, trusted ACCEPTED evidence, one completed
draft, one spent/zero held write and zero spent sends. Read/attempt/application-byte
charges increase for the observation. A newer cancellation remains CANCELLED even
when an already-started effect is verified. Check Gmail has the one intended draft
and no matching sent message.

If the result is still OUTCOME_UNKNOWN, preserve the draft, receipt, operation and
hold. A remaining HTTP401 means the selected credential still was not accepted;
HTTP200 with a false comparison identifies a content/MIME mismatch. A missing,
changed or similar draft never proves no effect. Do not dispatch, forge a receipt,
alter held budgets or exceed the existing observation limit.

## Verification status and production requirements

Credential-free tests use identified MemoryProvider/OAuth fixture transports and
real PostgreSQL18 roles, immutable records and ancestor accounting. They cover
renewal continuity, content/operation binding, grant/identity/scope mismatches,
current restrictions, revocation, cancellation, deduplication, source changes and
conditional version races. CI status/source versions are recorded in
`docs/evidence/credential-reconciliation/results.json` when available.

Managed workspace execution is BLOCKED while its runtime has no usable executor.
Real Google renewal/readback and native macOS/Codex verification are NOT_RUN by
this implementation environment until the designated operator runs this guide.
The operator's reported creation plus HTTP401 is partial live evidence, not a
verified-success qualification. Forward-task token expiry, refresh-token rotation,
broader credential reauthorization, server secret-store hardening and complete
provider/agent production qualification remain explicit release work.

Official OAuth reference:
<https://developers.google.com/identity/protocols/oauth2/web-server#offline>.

Recorded targeted result: executable `2c0e38371019220901ee6d6ffbc2e5cc47c3e2cb`, [CI](https://github.com/Amanuel-jissa/steerarco/actions/runs/37845586344):
699 unit and 36 PostgreSQL18 integration cases pass on each of AMD64/ARM64.
This is credential-free fixture verification; real retained-draft qualification
remains NOT_RUN by this implementation environment.
