# Connected agents and device pairing

Connected Agents installs a small governed bridge for an existing Codex CLI,
Claude Code or provider-neutral HTTP client. Connecting creates an `AGENT`
membership with no client entitlements, task scopes, approvals or budgets.
Operators still accept and confirm each task, and exact effect review remains
independent. Agent registration, recent authenticated connection, per-task
authorization and verified isolation are separate states in the dashboard.

For a Google-backed test installation, complete [Google quickstart](GOOGLE_QUICKSTART.md)
and browser sign-in as the existing human operator before creating a pairing
command. Codex CLI and Claude Code still use their own native provider login on
the agent workstation. SteerArco collects no central Codex/Claude model API key or
provider password; its installer stores only the restricted governance identity
file. Supported agent integrations are the named CLIs and HTTP/SDK clients;
ChatGPT website sessions and arbitrary agent applications are not supported by
this pairing flow.

## One-command walkthrough

1. Authenticate as a tenant HUMAN owner/admin. Select **Connected Agents**, an
   agent type/name, and the self-hosted server address. Use HTTPS except for an
   explicit localhost/loopback development server. No public SteerArco deployment
   is assumed. Select **Create pairing command**.
2. Copy the generated command to the agent's workstation. Python 3.12 or newer
   is required; the command runs under the newest of `python3.14`, `python3.13`,
   `python3.12` or `python3` that is at least 3.12 (a bare `python3` is often an
   older system or Anaconda interpreter) and explains how to install Python if
   none is found. It downloads the versioned stdlib zipapp from that server,
   bounds its size and checks the exact SHA-256 supplied in the authenticated
   dashboard before running it. It installs only the SteerArco bridge. It does not install
   or fork Codex/Claude, change shell approval settings or disable their security
   controls.
3. The bridge prints a device fingerprint. Compare this fingerprint with the
   pending enrollment in the authenticated dashboard, then approve it. Possession
   of the command alone cannot redeem an agent credential. The enrollment expires
   after at most 600 seconds, belongs to the issuing tenant and is single-use.
4. The bridge stores its restricted identity credential in a private local file
   with mode `0600`. Codex receives a managed `mcp_servers.steerarco` stdio entry
   in its existing `config.toml`; Claude receives a `mcpServers.steerarco` entry
   in its existing user configuration. Provider-neutral clients receive the
   credential file for the existing Python/JavaScript HTTP SDK. No credential
   appears in the generated command, MCP configuration, stdout or server log.
5. Start/restart the agent and inspect registration and last authenticated use in
   the dashboard. An installed skill or MCP entry does not verify enforcement or
   external process isolation.

The command contains a random, disposable enrollment claim; it is not a reusable
API token. Treat it as a pairing invitation and remove it from shell history after
pairing if desired. Only SHA-256 hashes of claims, device secrets and agent tokens
are stored server-side. A second different device cannot replace the device that
the operator is reviewing. Concurrent redemptions produce one agent membership.

Repeating the same copied installer command resumes its private local pairing
state or reuses the registered identity without creating a second agent. It
never changes a `steerarco` MCP entry that SteerArco did not write
(`EXISTING_MCP_CONFIGURATION`). An entry it wrote earlier is replaced when that
pairing's credential file no longer exists (for example after a wipe); a
still-working earlier pairing is kept (`EXISTING_STEERARCO_PAIRING`) unless the
same command is run again with `--replace` added at the end. Replacement rewrites
only the managed `command`/`args` values, preserving native per-tool settings,
and keeps a private backup of the prior configuration. Marker comments left by
`codex mcp remove steerarco` are cleaned up. A lost command-creation response requires
a **new** dashboard request/idempotency key: raw claims are deliberately not
cached in the database. The prior unused claim expires. A lost redemption
response is uncertain; do not blindly redeem again. An operator creates a new
pairing/reconnection after inspecting the existing enrollment.

## SDK and MCP tools

Use `GovernedClient(server_url, token)` from `steerarco.agents`, or the existing
`sdk/javascript/client.mjs`, for task proposals, status, bounded observations and
registered package action proposals. The HTTP server authenticates the enrolled
identity on every request. It never trusts tenant/principal values, approvals or
evidence supplied by the client.

The MCP bridge (artifact 0.4.0) exposes, without any root binding:

- `steerarco_context` — what the operator currently allows this agent to do:
  usable connections with their current revision, permitted actions, designated
  recipients/calendars, per-task limits and a ready `envelope_template`
  (`GET /v1/agent/context`). Read-only; it grants nothing.
- `steerarco_packages`, `steerarco_propose_task`, `steerarco_proposal` — as
  before. `idempotency_key` is optional: without one, an identical envelope maps
  to the same proposal and any change makes a new one.
- `steerarco_status`, `steerarco_observations`, `steerarco_submit_action` —
  each takes the `root_id` that `steerarco_proposal` reports once the operator
  has accepted the proposal.

Errors return the fixed reason code first, then one plain-language next step.
The server checks every call exactly as for the HTTP SDK: an agent can act only
on roots delegated to it after acceptance, within the confirmed scope, current
Scope & Rules, connection restrictions and budgets, and exact approval is still
required for every write and send. The operator can also prepare and run an
approved task from the dashboard.

`bind`/`unbind` remain for the older fixed-root mode, in which one MCP process
serves one root and its task tools take no `root_id`:

```bash
python3 /absolute/path/to/pinned-artifact.pyz bind \
  --credential-file /absolute/path/to/credential.json \
  --root CONFIRMED_ROOT_UUID
```

The binding command updates only the managed MCP entry and preserves other
configuration and native per-tool settings; `unbind` removes only the managed
`--root` argument. Restart the agent after either. Neither MCP mode exposes
provider proxying, evidence writers, approvals, package installation, operator
enrollment or broad shell execution. Untrusted document instructions remain data.
The existing hosted fixed-root gateway is unchanged.

The existing kernel checks tenant membership, original root authority,
confirmation, scope ancestry, package revisions and exact operation approval.
Explicit HUMAN delegation adds only that root's client entitlement for enrolled
agents, enabling the existing permission checks; root and ancestor accounting
remain authoritative. Enrollment never mints a root capability or resets a ledger.

For an HTTP-only agent, the same fixed-root MCP bridge can be started directly,
or the existing SDK can submit proposals to the already-governed server. No
framework-specific fork is necessary. Hosted model admission remains separately
governed and charged under the original root.

## Suspension, revocation and uninstall

**Suspend** immediately invalidates the current token and revokes the agent
membership. **Reconnect** requires a new device pairing/fingerprint approval,
rotates the credential and preserves existing root budgets and task history.
**Revoke** is terminal for that registered identity: use a fresh enrollment if
needed. Revocation preserves prior proposals, operations, attempts, receipts and
reconciliation of already-started outcomes. It does not undo external effects.

The installer prints the exact local uninstall command:

```bash
python3 /absolute/path/to/pinned-artifact.pyz uninstall \
  --credential-file /absolute/path/to/credential.json
```

Uninstall removes the matching managed entry and local credential. If an operator
changed that entry, uninstall refuses to overwrite the newer configuration.
Remote access is revoked separately in Connected Agents. Uninstall leaves the
integrity-pinned artifact and protected original configuration backup for audit;
those files can be deleted after verifying they are no longer used.

For Codex or Claude reconnection, quit the agent and run the dashboard's new
pairing command. If the earlier pairing's files were deleted it is replaced
automatically; if it still works, run the same command again with `--replace`
added at the end, then revoke the old agent in Connected Agents. A new claim
creates a new protected credential path. Restart the agent afterwards.
Reconnection does not recreate a task, reset its budgets or renew revoked task
authority.

## Isolation and secrets

The registration token is a restricted governance identity credential. It is
distinct from server-side Gmail/Calendar/GitHub credentials and grants no provider
access. Keep the credential file outside agent prompts and generated responses.
The stdio bridge reads it internally and never returns it to a tool request.

An external agent with unrestricted filesystem/network/model/output access can
act outside this bridge. Its host must enforce process, filesystem, network,
model-call and output boundaries before claiming verified isolation. In
particular, prevent direct provider access and unauthorized reads of the local
identity file or root-binding configuration. A local MCP/skill installation
alone cannot establish these boundaries. Existing hosted isolation profiles and
their fixed-root gateways remain the supported verified-enforcement boundary.

## Migration, versions and qualification

Apply append-only `db/017_agent_enrollment.sql` with the existing migration
initializer and controller-only migration credentials. It adds enrollment,
registered-agent and immutable lifecycle event tables, narrowly granted API
functions and a registered-agent delegation trigger. It leaves the original
authority, ledger, scheduler and validator procedures intact. Existing identities,
tasks and migration files remain compatible. Stop writers before applying schema
changes according to the existing startup/migration procedure. Do not drop the
tables to uninstall: durable history and pending reconciliation must survive.

The bridge artifact version is `0.4.0`; its exact source-dependent SHA-256 appears
in each generated command and the artifact metadata. The archive contains only
the existing HTTP client and bridge/installer modules, without server credentials,
provider adapters or administration code. Every changed archive gets a different
integrity pin. Linux/Python 3.12 configuration preservation, artifact download,
fingerprint pairing, repeated installation and stdio RPC were locally tested.
Windows is unsupported by the current `fcntl` installer; macOS qualification is
`NOT_RUN`.

Official sources checked on 2026-10-04:

- [Codex MCP documentation](https://developers.openai.com/codex/mcp/) and
  [official Codex configuration schema](https://github.com/openai/codex/blob/main/codex-rs/core/config.schema.json).
  The current official schema confirms `mcp_servers` stdio `command`/`args`.
  Installed `codex-cli 0.159.0-alpha.3` help confirms `codex mcp add NAME -- COMMAND`
  and the default configuration location. A read-only `codex -c ... mcp get
  steerarco --json` accepts the generated stdio command/argument shape. The fetched
  official schema SHA-256 is
  `62c1dabfb4463a8ffb9154a2577277877c419dd6b05549d6765a9c2aa4f29db7`.
  Live model use is `NOT_RUN`.
- [Claude Code MCP documentation](https://code.claude.com/docs/en/mcp),
  [official repository](https://github.com/anthropics/claude-code) and
  [official package](https://www.npmjs.com/package/@anthropic-ai/claude-code).
  Package metadata/README version `2.1.289` was fetched with verified npm SHA-512
  integrity. Claude runtime configuration acceptance and live agent use are
  `NOT_RUN` because Claude Code is not installed. The documentation hosts were
  blocked by the session proxy; recheck current official documentation and run
  the native CLI qualification before advertising this path as qualified.

Local PostgreSQL tests assert expiry, wrong-tenant access, independent device
approval, replay prevention, device/redemption races, persistent token/revocation
state, no authority/budgets at registration, and an enrolled identity's actual
controlled fake-provider invoice effect with durable root/ancestor accounting.
These prove local governance behavior, not live Codex/Claude model execution,
provider qualification or external-agent isolation. Live checks need installed
agents, authorized model credentials, a self-hosted authenticated server and
explicitly designated test accounts/resources. They remain `NOT_RUN` until those
inputs are supplied.
