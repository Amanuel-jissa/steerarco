# Root binding after native agent configuration changes

Bridge/binder version 0.3.1 fixes a 0.3.0 compatibility defect: Codex can add
native per-tool settings such as mcp_servers.steerarco.tools after enrollment.
The old binder uninstalled/reinstalled the entire managed entry and refused any
such addition with CONFIGURATION_CHANGED. Copying those settings into the old
installation record is unsafe: the old installer serializes only command/args.

The new binder updates only the managed argument array. It preserves Codex's
remaining TOML bytes, including tool approval settings, allow/deny lists, other
servers and unrelated operator configuration. For Claude it preserves other JSON
values and newly added native server settings. It verifies the interpreter,
credential arguments and previous root against the protected installation record;
changed installed fields still block. Codex requires one correctly ordered managed
marker pair and the installed managed table. A full TOML semantic comparison
checks that only the args value changes. A protected content-addressed backup and
conditional original-byte check protect newer changes observed before replacement.
Binding commands use the existing local setup lock; changed installation metadata
is detected before saving the new record.

Uninstall remains strict: it refuses to remove an entry containing native settings
outside the installation record's ownership. Binding does not adopt those settings
or grant task confirmation, approvals, tenant permissions, budgets or isolation.
An already running MCP process retains its old fixed root until restarted.

## Existing installation: use the updated checkout binder

Stop the existing Codex/Claude session first. In an ordinary terminal, change to
your existing checkout and update only the authorized branch:

~~~bash
git switch codex/steerarco-agent-extensibility
git pull --ff-only origin codex/steerarco-agent-extensibility
~~~

Run the **checkout** binder using the existing registered credential path and the
root from the operator dashboard:

~~~bash
PYTHONPATH="$PWD/backend" .venv/bin/python -m steerarco.agents.onboard bind \
  --credential-file /absolute/path/to/existing/credential.json \
  --root ROOT_UUID_FROM_DASHBOARD
~~~

This explicit PYTHONPATH selects the updated source even when the virtual
environment contains an old non-editable package. The binder does not read the
credential token or contact the server. The saved command/interpreter/credential
path and original integrity-pinned MCP artifact stay in place; only the root
argument changes. No pairing, new agent, database migration, new task, server
rebuild, credential rotation or budget reset is required. Do not modify an old
integrity-pinned .pyz in place or run its old bind subcommand.

Expected output:

~~~text
MCP process pinned to root ROOT_UUID_FROM_DASHBOARD. Server confirmation and authority remain required.
~~~

Restart the native agent with its normal command and call steerarco_status.
Verify the returned root matches the selected root. A DRAFT root still requires
human confirmation; effect dispatch still requires independently approved exact
content and current scope/connection/policy checks. An EXPIRED or terminal root
must be handled according to its existing lifecycle; changing the MCP argument
does not renew it.

New enrollments on a server rebuilt from the updated checkout receive the new
0.3.1 artifact with its own source-dependent integrity pin. Existing enrollments
can continue using the unchanged old MCP artifact and the new checkout binder.

## Conditional failures and interrupted writes

CONFIGURATION_CHANGED still blocks changed commands, credential arguments,
previous roots, missing/ambiguous markers or newer file/metadata changes. Preserve
both protected backups and the current files for operator inspection. Do not
replace the installation record wholesale, delete native tool settings, erase
markers, reset the database or repeat enrollment to conceal a conflict.

Configuration and installation metadata are separate protected files, not a
filesystem transaction. A crash after the config replacement but before metadata
replacement, or an independently modified record, can leave them unequal. The
next command blocks rather than adopting an unverified invocation. Restore only
after checking both versions and protecting newer changes. External programs that
ignore the setup lock can still race inside the final check/replace window; no
universal atomicity across independent configuration writers is claimed.

## Reproducible credential-free checks

~~~bash
PYTHONPATH=backend .venv/bin/python -m pytest \
  tests/unit/test_agent_binding.py tests/unit/test_enrollment_clients.py -q
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit -q
~~~

Tests assert actual file bytes/values, protected backups, repeated bindings,
tool settings inside/outside managed markers, multiline arrays and quoted
brackets, command/credential/root conflicts, symlinks, intervening writes and
changed installation metadata. A real versioned stdlib zipapp binds the existing
fixture registration twice without reading its deliberately invalid credential
file. Existing fixed-root MCP tests reject root switching, approvals and provider
proxying.

These are fixture configuration and governance checks. Real Gmail API effects,
native Codex/Claude model execution, macOS runtime and independent external-agent
isolation remain NOT_RUN by the implementation environment.

Official Codex documentation checked 2026-10-07:
[Model Context Protocol](https://developers.openai.com/codex/mcp/) documents
per-tool approval_mode and output_token_limit, enabled_tools and disabled_tools.
Those preferences are preserved; they do not replace SteerArco's independent
server-side exact effect approval.

Verification recorded: [CI run](https://github.com/Amanuel-jissa/steerarco/actions/runs/37624435397) for source b42c8c620184c7193a97db756f62af758e6256f8 passes all 661 unit tests, including 18 new binding cases. See
[versioned evidence](evidence/agent-binding/results.json) for source/archive hashes,
platform versions and qualification limits.
