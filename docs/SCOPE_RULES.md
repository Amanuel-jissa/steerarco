# Scope & Rules

Structured rules are restrictions on existing authority. They do not install a
package, connect a service, register an agent, confirm a task, approve content,
or allocate a second budget. The compiler narrows the existing `steerarco.task/1`
contract, and PostgreSQL remains authoritative for scopes, ancestor budgets,
exact immutable approvals, operation identities and outcome evidence.

## Quick setup

`GET /v1/policies/suggestion/{agent_id}/{connection_id}` (owner/admin) returns
a draft policy for one active agent on one active Gmail/Calendar connection,
built from that connection's own restrictions: its allowed actions plus
`task.observe`, its account, recipients or calendars, its provider destination,
`read` plus the write/send permissions those actions need, and per-task ceilings
(`read_calls` 10, `write_ops` 4 when writes are allowed, `send_ops` 1 when sends
are allowed, `attempt_calls` 12, `app_egress_bytes` 262144). Nothing changes
until the operator reviews it and publishes it with `POST /v1/policies`. The
dashboard's **Quick setup** card fills the structured editor from this draft.
Because rules apply to the whole tenant, saving it replaces earlier rules.

## Policy and template API

All endpoints derive tenant and principal from authenticated server context.
`GET /v1/policies` returns the current structured `policy` (null before setup),
`revision`, `policy_epoch`, `digest` and server time. Human tenant owners or
administrators may publish with `POST /v1/policies`, an `Idempotency-Key` and:

```json
{
  "expected_revision": "1",
  "policy": {
    "schema_version": "steerarco.scope_rules/1",
    "name": "Designated test resources",
    "agents": [],
    "connections": [],
    "packages": [],
    "actions": [],
    "accounts": [],
    "repositories": [],
    "calendars": [],
    "document_ids": [],
    "recipients": [],
    "destinations": [],
    "permissions": ["read"],
    "budgets": {
      "read_calls": "5",
      "write_ops": "0",
      "send_ops": "0",
      "attempt_calls": "3",
      "app_egress_bytes": "2048"
    },
    "valid_from": null,
    "valid_until": null,
    "deadline": null,
    "required_approval": [],
    "prohibited_actions": []
  }
}
```

This empty example grants no resource authority. Enter only designated resources;
the example is not a suggested live destination. Every policy key is required.
Unknown keys, wildcard resources, unsupported permissions, nondecimal quantities,
invalid UUIDs, duplicate lists and unsupported time formats are rejected.
Agent and connection lists contain their server UUIDs, packages contain approved
package names, and action lists contain exact registered action names. Account,
repository, calendar and destination values match the adapter's resolved resource
footprint exactly. A displayed description or retrieved natural-language text
cannot contribute authority.

The governed metadata observation uses action `task.observe` with permission
`read`; model admission uses `model.request` with permission `read` and separately
charged attempts/application bytes. The exact accepted envelope must already
authorize the model endpoint, model, source fields and output allowance. Rules
must additionally include that endpoint in `destinations`. These two admission
paths have no per-request exact-review workflow, so placing either in
`required_approval` is rejected as `UNSUPPORTED_APPROVAL_RULE`; prohibition and
resource/destination restrictions remain supported.

`GET /v1/templates` lists the latest version of each reusable rule preset.
`POST /v1/templates` accepts `{name, expected_revision, policy}`; use revision
`"0"` for a new name. Templates have immutable versions and do not become tenant
policy until explicitly published through the same policy endpoint. No task,
effect, approval or ledger charge is created by saving or reading a preset.

## Preview and execution

`POST /v1/policies/preview` accepts `{proposal, root_id?}`. A proposal contains
required `action` and `permission` (`read`, `write`, `send`), plus the applicable
`agent_id`, `connection_id`, `package`, `account`, `repository`, `calendar`,
`document_ids`, `recipients`, `destinations`, `deadline` and `costs`. `costs` uses
the five original accounting dimensions and decimal strings. Unknown fields,
including agent-supplied approval or evidence, are rejected.

The response explains `PERMITTED`, `REVIEW_REQUIRED` or `DENIED`, with reason
codes and the evaluated revision/digest. It always includes
`authorization: false`. Preview is side-effect free and does not prove sufficient
remaining capacity, active task confirmation, valid exact approval, current
resource ACLs or trustworthy provider evidence. Those independent kernel gates
still apply when executing. Writes and sends are displayed as requiring review;
package-defined confirmation of permanent known initialization remains a distinct
authority boundary. A rule can require extra exact review of an otherwise
permissible registered action. It cannot bypass a package's required approval.

Precedence is:

1. Hard denial, unavailable authority, expired windows and unsupported scope block.
2. Required review applies only to an otherwise permissible proposal.
3. Allowance subtracts no invariant and never bypasses confirmation, exact review,
   independent validation, trusted outcomes, source binding or remaining budgets.

Execution intersects current tenant policy, current operator/agent membership,
approved package contracts, connection restrictions, the confirmed root contract,
delegation and the exact approved operation. The compiler minimizes each existing
contract budget, narrows actions, documents and recipients, and shortens its
deadline. It rejects a resulting incompatible typed contract rather than
inventing a mailbox recipient or different resource.

Recovery uses the original separately confirmed restoration authority, reserved
capacity and conditional expected-head checks. This editor does not expose a new
restoration policy language; extra review/prohibition rules for `docs.restore`
are rejected as unsupported. Existing tenant `docs` policy and recovery authority
continue to govern restoration. A failed forward action or policy update does
not release uncertainty holds, destroy evidence pins or overwrite newer edits.

## Immutable bindings and revocation

Publishing adds an immutable row to the existing `policy_versions` history and
increments `tenants.policy_epoch`. Original policy fields such as `send` and
`docs` are retained; this is an additive restriction, not a replacement permission
system. Current human membership is checked in PostgreSQL on every command,
including idempotent replays; browser identity claims cannot restore revocation.

The restricted broker SQL role may read only the current and frozen root policy
under its current tenant-bound service identity for dispatch checks. It cannot
publish rules, save/read templates or substitute a human identity. Operator/API
reads retain the original tenant and root permissions.

Accepting a restricted draft freezes its policy epoch/digest, confirmed resource
footprint and original typed contract digest in `root_scope_rule_bindings` before
confirmation. The connected adapter also pins `scope_policy_binding` and
`scope_proposal` in the immutable operation `source_versions` and reviewed
payload. Legacy invoice and controlled-document adapters derive their rule
footprints from the retained contract/action digest, exact recipients and
document IDs. The same SQL gate checks operation insertion, dispatch, attempts
and controlled version insertion; direct API bypasses cannot substitute a new
resource or stale policy revision.

A policy change blocks further forward dispatch of active roots and invalidates
their old policy bindings, even when the edit is more permissive. The UI must
create and confirm a new governed task for changed scope; no refresh endpoint
expands an existing root. Its original spent/held accounting is retained. Once
a structured policy is configured, a previously unbound forward task is blocked
pending a new reviewed binding. Existing roots retain their original behavior
when no structured policy is configured. Started operation reconciliation and
separately valid recovery remain factual/history-preserving paths.

Provider execution already started before revocation may finish. No rule editor
can recall an in-flight remote effect; uncertain provider outcomes remain held
for reconciliation. This feature makes no universal rollback or exactly-once
external execution claim.

## Migration and local evidence

Apply `db/018_scope_rules.sql` after migrations 001–017, and before the connected
execution migration. It creates only immutable template/root binding records and
restricted functions/triggers; it reuses tenant policy history, command dedup,
the original live gate and original budget tables. Existing rows are not reset
or rewritten. Take the normal database backup and run startup/migration checks.
There is no downgrade that deletes audit history; revert application code while
retaining the additive schema if necessary.

The dedicated suite runs real PostgreSQL 18 and checks current human roles,
wrong-tenant access, immutable policy/template/root records, template revision
races, stale configuration, side-effect-free preview, rejected forged operations,
and preserved actual root charges/holds after a revision change. The unit suite
checks typed narrowing, resource/action/window/budget denial, hard-deny precedence,
untrusted instruction/evidence rejection and incompatible mail scope rejection.
The suites use isolated fixture databases and perform no live provider effects.

```bash
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit/test_scope_policy.py -q
PYTHONPATH=backend .venv/bin/python -m pytest tests/integration/test_scope_rules.py -q --tb=short
```

The second command requires `STEERARCO_TEST_ADMIN_DSN` for a disposable
PostgreSQL 18 controller. Do not log the DSN or use verbose traceback locals.
Live authentication and provider policy qualification are separate gates: local
fixture identities and simulated/provider-test transports do not qualify live
tenant access or real remote effects. Consult `LIVE_INTEGRATION_HANDOFF.md` for
the recorded test status and post-implementation connection instructions. Real
account connection and installed-agent demonstrations are deferred by the user
and remain `NOT_RUN`; they do not prevent delivery of independently tested code.
