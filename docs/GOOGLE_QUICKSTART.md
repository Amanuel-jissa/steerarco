# Google sign-in and account connections

This guide prepares a new self-hosted test installation, signs in its human
operator through Google, and connects designated Gmail/Calendar resources through
browser consent.

> For a first run, `scripts/live-compose.sh setup` performs every command in
> this guide in order (checks, `.venv`, `init-config`, this wizard, build and
> start) and skips steps already done. [FRESH_START.md](FRESH_START.md) walks
> through it end to end. The sections below explain each step. The operator identity uses Google's signed `sub` claim. No token
copying, OAuth Playground, Google password entry or email-as-subject configuration
is required.

## Register the application once

The trusted local operator needs a Google Cloud project and its OAuth **Web
application** client. This registration is required by Google before an application
can request browser consent; SteerArco cannot create credentials for your account.

1. In [Google Cloud Console](https://console.cloud.google.com/), create/select the
   project. Enable **Gmail API** and **Google Calendar API** if you will connect
   those services.
2. Configure the application's branding and audience in **Google Auth Platform**.
   For an external application in testing, add the designated operator and test
   account addresses under **Test users**. A Workspace internal application must
   follow that organization's administrator policy.
3. Create an OAuth client with application type **Web application**. Register both
   exact **Authorized redirect URIs**:

   ```text
   http://localhost:18025/callback
   http://localhost:18020/v1/auth/google/callback
   ```

   Port 18025 is used only by the first-run local setup command; port 18020 is the
   application callback for later sign-in and service consent. Google JavaScript
   SDK origins are not needed for this server-side flow.
4. Keep the client ID and client secret available to the trusted operator. The
   setup command asks for the secret with hidden terminal entry. Enter the OAuth
   **application secret**, not a Google account password. Do not put it in command
   arguments, shell history, screenshots or an agent environment.

Google may require consent-screen scope configuration, organization approval or
verification for Gmail/Calendar grants. External testing refresh grants may expire
after seven days; reconnect the designated account through the application when
needed. This guide makes no production-provider qualification claim.

## Prepare a fresh local installation

Run these commands from the checkout on the **same computer as the browser**.
Use Docker/Compose as described in [LIVE_RUNTIME.md](LIVE_RUNTIME.md). Choose a new
configuration directory and Compose project together. The repository's retained
startup-only projects have already provisioned placeholder identities; editing
their bootstrap files cannot replace those immutable database bindings.

```sh
scripts/live-compose.sh doctor
scripts/live-compose.sh init-config --project steerarco-live-google --config-dir .local/live-google
```

`init-config` remembers the project, settings folder and port in
`.local/live-install.env` (no secrets), so later commands in any Terminal window
use the same installation without `export` lines. `scripts/live-compose.sh settings`
shows which installation is selected. An older `export` that disagrees with the
remembered installation is refused rather than starting a second, empty one.
`doctor` checks Docker, the ports, Docker network space and leftover SteerArco
projects, and prints the fix for each problem.

Use another unused `live-*` directory and `steerarco-live*` project if these names
have already been provisioned. Preserve existing installations and their history.
The generator retains existing files and produces independent UUIDs, credentials,
encryption keys and initial quota ceilings. Do not start the new project yet.

The wizard needs **Python 3.12** and the existing runtime dependencies
(`cryptography`, `psycopg`, `jsonschema`); it adds no OAuth library. Reuse the
checkout's `.venv` if available. On the supported Linux runtime, create it only if
missing and install the existing hash-locked requirements:

```sh
if [ ! -x .venv/bin/python ]; then
  python3.12 -m venv .venv
fi
.venv/bin/python -m pip install --require-hashes -r requirements.lock
```

The runtime lock contains Linux wheel hashes. On a macOS operator host without an
existing environment, Python 3.12 can install the repository's pinned package and
platform dependencies with `.venv/bin/python -m pip install .`; retain applicable
network proxy/CA policy. The wizard uses the same dependency versions declared in
`pyproject.toml` and does not install anything itself.

## Verify the operator before provisioning

```sh
scripts/live-compose.sh google-setup
```

This runs `scripts/google-setup.py` with the `.venv` Python 3.12 and the remembered
settings folder.

The wizard requires confirmation that this configuration has **never provisioned
a tenant**, displays its current quota ceilings, and reviews provider connectors.
Leaving the connector prompt empty keeps them disabled. To explicitly enable
designated test connections before first provisioning, enter exactly:

```text
ENABLE DESIGNATED TEST CONNECTORS
```

Review the existing ceilings and internal client/contact scope anchors in
`operator-config.json` before provisioning. The wizard preserves those values,
all UUIDs, the SERVICE mapping, database/store/broker/challenge credentials and the
connection-encryption key. It refuses any already configured operator binding or
non-placeholder OIDC configuration. It does not connect to or edit the database.
An existing tenant needs the established administrator process for authority
changes; changing bootstrap JSON and restarting cannot broaden it.

Enter your application's client ID and hidden client secret when asked. The
wizard can alternatively read `STEERARCO_GOOGLE_CLIENT_ID` and
`STEERARCO_GOOGLE_CLIENT_SECRET` from an operator-owned protected environment;
never supply their values as CLI flags. Without hidden terminal input or a
protected environment secret, setup stops before reading an echoed secret.

Google opens in the local browser. Select the designated human operator. The
wizard receives a one-use authorization code on IPv4 loopback, uses PKCE, and
verifies the ID token's RS256 signature, exact Google issuer, your own client ID
audience, expiry and nonce through `OIDCAuthentication` and Google's fixed HTTPS
JWKS endpoint. It uses only the verified `sub`, and discards the transient tokens.
No provider access/refresh token is stored by first-run identity setup.

Keep this configuration on the trusted operator/server host. Agent workstations
receive only the paired governance credential and bridge. A native agent running
under the same OS account can potentially read that account's files: `0600` and
Git ignore rules do not establish isolation from that process. Use separate
server/agent accounts or hosts with enforced filesystem and network boundaries,
or the existing hosted fixed-root profile, before claiming verified isolation.
Provider credentials are never supplied through the bridge or model prompts.

After successful verification, it writes the Google issuer/subject to
`operator-config.json` and these settings to `api.env`:

```text
STEERARCO_GOOGLE_CLIENT_ID=<your registered Web client ID>
STEERARCO_GOOGLE_CLIENT_SECRET=<protected application secret>
STEERARCO_PUBLIC_URL=http://localhost:18020
STEERARCO_OIDC_ISSUER=https://accounts.google.com
STEERARCO_OIDC_AUDIENCE=<the same registered Web client ID>
STEERARCO_OIDC_JWKS_URL=https://www.googleapis.com/oauth2/v3/certs
```

Unrelated `api.env` settings and comments are retained. Secret env files remain
mode `0600` inside a `0700` directory. The non-secret operator configuration remains
readable by the container initializer (`0644` inside that protected directory).
The wizard locks setup, checks for concurrent operator edits, and stages file
replacement. A write failure reports that protected files need review before
provisioning; it never restores an old snapshot over a newer operator edit.

If sign-in is declined, times out after four minutes, or fails verification, the
existing configuration is retained. For a callback error, verify both registered
URIs, run the command on the browser host, and ensure localhost port 18025 is
available. A registered operator cannot be rebound by rerunning setup.

## Start, sign in and connect services

The remembered installation is selected automatically:

```sh
scripts/live-compose.sh config --quiet
scripts/live-compose.sh build api
scripts/live-compose.sh up -d --wait --wait-timeout 120
```

Open [http://localhost:18020](http://localhost:18020), select **Sign in with
Google**, and use the operator verified during setup. Use this exact localhost
origin so it matches the configured OAuth callback. **Sign out** (beside
**Refresh state**) ends that server-side session immediately. A session otherwise
lasts 12 hours and ends after 4 hours without activity, or when the API restarts
(`STEERARCO_SESSION_HOURS`, 1–24, and `STEERARCO_SESSION_IDLE_MINUTES`, 15–1440,
in `api.env` change these). The Google ID token only proves who signed in; it no
longer limits the session to one hour. Membership is still checked on every
request, so removing an operator takes effect immediately.

In **Connected Services**, select Gmail or Google Calendar, choose allowed
actions, enter exact designated accounts/calendars/recipients, and confirm the
test designation. Select **Connect with Google** and approve the browser consent.
The server requests scopes for those chosen actions and stores provider
credentials encrypted through the existing connection lifecycle. Inspect the
verified account, granted scopes, restrictions and health on return. Reconnect
and revoke continue through that same lifecycle. Gmail sends require designated
recipients; Calendar actions require designated calendar IDs.

Connecting an account or pairing an agent grants no task, root, package or budget
authority. Continue with **Connected Agents**, independently approve the displayed
device fingerprint, publish the narrow **Scope & Rules** (its **Quick setup** fills
them from one agent and one connection for you to review and save), and
independently review the task/root/operations as described in
[AGENT_ONBOARDING.md](AGENT_ONBOARDING.md) and
[CONNECTED_WORKFLOWS.md](CONNECTED_WORKFLOWS.md). The **Task & limits** start
page shows this as a checklist.

Google access tokens last about an hour. The connected broker renews them in
memory from the stored refresh token of the same grant before each provider call
and verification read. Renewal changes nothing durable: the connection revision,
scopes and restrictions stay the same, so tasks pinned to that revision keep
working. **Refresh health** is only needed to re-check a grant, and it still
creates a new revision. Provider write/send effects
still require exact human review and original accounting admission.

The tests in `tests/unit/test_google_setup.py` use local signed-token, HTTP and
protected-file fixtures. They establish local flow/configuration behavior, not
live Google, provider execution, installed-agent or production qualification.

## Diagnose a setup failure without sharing credentials

The browser page `Google sign-in received. Return to the setup terminal to finish
verification.` means only that the callback arrived. Setup completes only when
the terminal prints `Verified Google operator binding saved before provisioning.`
A failed exchange or ID-token verification writes no operator binding or OAuth
configuration. Reuse that same never-provisioned configuration after correcting
the failure; do not create a new tenant or reset an existing database to retry.
Every rerun obtains a fresh state, PKCE verifier, nonce and authorization code.
The wizard never retries a token exchange or reuses a callback code automatically.

Use a Git clone of the branch, not a GitHub source ZIP: `live-compose.sh` uses
Git metadata to identify its source. Run commands from the directory containing
`pyproject.toml`, `scripts/live-compose.sh` and `scripts/google-setup.py`. Create
`.venv` in that directory as described above. The two callback addresses are
values for Google Cloud's **Authorized redirect URIs**, not shell commands or
pages to open manually.

Token exchange errors now expose only fixed categories, never Google's raw
response, descriptions, exception messages, authorization codes or tokens:

| Terminal code | Next check |
| --- | --- |
| `GOOGLE_TOKEN_INVALID_CLIENT` | Use the active Client ID and Client secret from the same Google **Web application** client. A masked secret, Gmail password or API key cannot substitute. |
| `GOOGLE_TOKEN_INVALID_GRANT` | Start a fresh wizard/browser flow; never reuse the callback URL or authorization code. Check the local clock and client configuration if it recurs. |
| `GOOGLE_TOKEN_REDIRECT_MISMATCH` | Register the exact `http://localhost:18025/callback` setup redirect on that client. |
| `GOOGLE_TOKEN_UNAUTHORIZED_CLIENT`, `GOOGLE_TOKEN_ACCESS_DENIED` | Check application type, audience, test users and organization policy. |
| `GOOGLE_TOKEN_TLS_CERTIFICATE_ERROR` | Configure Python with the operator's trusted CA bundle, retaining TLS verification. |
| `GOOGLE_TOKEN_TIMEOUT`, `GOOGLE_TOKEN_NETWORK_ERROR` | Check Python's access to `oauth2.googleapis.com`, required DNS/TLS connectivity and the configured proxy/firewall. Browser or curl access alone does not prove Python access. |
| `GOOGLE_TOKEN_RATE_LIMITED`, `GOOGLE_TOKEN_PROVIDER_UNAVAILABLE` | Inspect provider status and wait before initiating a new, manually reviewed sign-in flow. |
| `GOOGLE_TOKEN_INVALID_REQUEST`, `GOOGLE_TOKEN_EXCHANGE_FAILED` | Record the source commit and fixed error code for diagnosis; do not paste provider responses or credentials. |

On macOS, where `/etc/ssl/cert.pem` is the appropriate readable trusted system
bundle, this configures the **current terminal's Python process**:

```sh
export SSL_CERT_FILE=/etc/ssl/cert.pem
```

A managed proxy may require its documented combined CA bundle instead. Preserve
its trust/proxy policy; certificate verification remains required. This terminal
setting does not install certificates, change the system network or configure the
server containers. The live runtime has its own `STEERARCO_CA_BUNDLE` configuration.
An HTTPS GET to Google's token endpoint may return HTTP404 because GET is not a
token exchange; that proves a response for the probe, not correct OAuth credentials
or a successful authorization-code POST. Keep secret input in the wizard's hidden
prompt or protected environment. Share only the fixed terminal error code.

## Existing-installation recovery

For a retained database whose bootstrap configuration no longer matches its tenant,
use [the local recovery procedure](LIVE_RECOVERY.md). It preserves stored authority
and accounting, verifies historical encryption keys, and requires independent signed
Google verification and explicit local administrator confirmation for a new login
alias. Do not regenerate tenant identities or delete volumes to repair a mismatch.

## Safari returns to sign-in on localhost

Some Safari versions reject a `Secure` session cookie received over
`http://localhost`. Earlier code set `Secure` unconditionally after the Google
callback, so Google could succeed while the browser returned without a session.
The operator host does not need a pasted identity token to repair this.

The API now derives cookie transport settings from the protected, validated
Google public origin. HTTP is accepted only for `localhost`, `127.0.0.1` and `::1`;
these local cookies retain HttpOnly, host-only scope, SameSite=Strict, Path=/ and
a bounded lifetime. HTTPS origins and missing Google configuration retain Secure.
Request Host, Origin and forwarding headers cannot select this exception.
Keep the standalone gateway bound to loopback, use the exact configured origin
and keep external agents outside the trusted operator host boundary. A remotely
accessible deployment requires HTTPS and Secure cookies. Do not disable Safari's
privacy/security controls or change confirmed authority to repair sign-in.

For an existing recovered installation, pull the branch and rebuild the API,
keeping its current configuration and project. This example selects the retained
installation used in the recovery walkthrough:

```sh
cd /Users/perfectoid/Downloads/steerarco-live-checkout
git pull --ff-only origin codex/steerarco-agent-extensibility
scripts/live-compose.sh remember --project steerarco-live-google-ready --config-dir .local/live-google-ready
scripts/live-compose.sh build api
scripts/live-compose.sh up -d --no-deps --force-recreate --wait --wait-timeout 120 api
```

Open a new tab at <http://localhost:18020> and start **Sign in with Google**
again. API restart cancels old sessions and pending flows; do not refresh an old
Google callback. Repeated failure to restore a session now produces a visible
error. Report that fixed error and the browser/version, without callback queries,
cookies, tokens or secrets. Existing data, identities, permissions, task approvals,
accounting and connection restrictions are retained; no migration or new setup
configuration is required.

Browser references: [MDN cookie transport guidance](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Cookies)
and [WebKit's localhost Secure-cookie issue](https://bugs.webkit.org/show_bug.cgi?id=232088).
[Session evidence](evidence/operator-session/results.json) distinguishes local HTTP
fixture verification, browser-engine CI and actual macOS/Google qualification.
