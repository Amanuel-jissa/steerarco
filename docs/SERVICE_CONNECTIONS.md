# Connected services: setup, boundary and qualification

The connected-service catalog implements Gmail, Google Calendar and GitHub.
Every connection belongs to the authenticated tenant and a current human owner
or administrator. Connecting an account permits no task or provider action by
itself. Approved packages, independent plan validation, exact human review,
current policies, the existing root/ancestor ledger and the trusted broker remain
mandatory. Dropbox is an extension target, not an available integration.

## Protected credential setup

Apply additive migration `016_service_connections.sql` with the normal ordered
migration runner. It adds tenant-scoped connection metadata and immutable
configuration/credential versions; it does not rewrite operations or budgets.
Back up the database and the connection encryption key together. Historical
ciphertexts are retained for admitted-operation reconciliation. Existing
migration receipts and volumes must be preserved.

Use the authenticated `live-tenant` server mode, a configured trusted OIDC issuer,
and the intended human tenant membership. Current tenant policy must explicitly
permit `live_connectors: true`. Development fixture identities and fixture tenant
policies fail closed, including known fixture IDs. An agent cannot create,
reconnect, refresh, restrict, disconnect or revoke a connection.

Supply `STEERARCO_CONNECTION_KEY` as a base64-encoded random 32-byte AES-256 key
from a server-only secret file or secret manager. It is loaded lazily, so catalog
inspection and ordinary fixture startup need no key. Do not put it, provider
access tokens, refresh tokens or OAuth application secrets into an agent,
installation command, model prompt, repository or log. Use HTTPS and the existing
human-session CSRF protection for protected credential entry. Never send tokens
through a URL in the user interface. The provider token-introspection URL stays
inside the trusted HTTPS transport and is never emitted in application logs or
evidence. Production ingress/proxy logging must also redact that request.

The screen accepts a previously obtained Google OAuth access token (plus optional
refresh token/client credentials), or a GitHub OAuth token or fine-grained PAT.
This is protected credential entry; it is not an implemented OAuth consent-page
or GitHub App installation flow. Obtain the token through the provider's official
account/application workflow and request the narrowest scopes appropriate to
explicitly designated test resources. Google identity and scopes are verified
using the provider's token-info and profile/user-info endpoints. GitHub `/user`
verifies identity. Provider-reported classic OAuth scopes are displayed; a
fine-grained PAT does not have a general scope-introspection API, so its scopes
are `[]` with `grant_source: unavailable` and a resource qualification requirement.
An empty reported scope list is not a grant of unrestricted access.

Connection responses contain account identity, provider-reported scopes,
implemented action support, restrictions, last observed health, version/digests,
local state and provider revocation state. They never contain credentials or
ciphertext. Google connection actions are reduced to the verified scopes needed
for execution and trusted readback. A send-only token lacks the read authority
needed for the shipped verifier and is rejected for verified sends.

The connection key has one implemented format (`aes-gcm/1`). Changing the key
without controlled re-encryption makes existing and reconciliation credentials
unreadable. Automated key rotation and cloud KMS integration are production
milestones; do not replace the key casually.

## First Google OAuth configuration after implementation

No provider credentials or test resources are needed for local implementation
and protocol checks. Keep live checks `NOT_RUN` until an operator deliberately
configures the following inputs. There is no public deployment assumption and no
SteerArco OAuth callback/consent-page implementation hidden behind protected
entry.

1. In the [Google Cloud console](https://console.cloud.google.com/), create/select
   the operator's designated test project and enable **Gmail API** and/or
   **Google Calendar API**. In Google Auth Platform, configure branding, audience,
   data access and an OAuth client. For an external app in testing, explicitly
   add the designated Google test accounts as test users. Follow the current
   [official OAuth web-server guide](https://developers.google.com/identity/protocols/oauth2/web-server)
   for the selected client type and approved callback URI. Production publishing,
   verification and restricted-scope review are separate provider requirements.
2. Choose the least provider scope set supported by the shipped verifier:
   Gmail read is `https://www.googleapis.com/auth/gmail.readonly`; draft support
   additionally uses `https://www.googleapis.com/auth/gmail.compose`; approved
   sends additionally use `https://www.googleapis.com/auth/gmail.send` (compose
   can also grant sends). Calendar read uses
   `https://www.googleapis.com/auth/calendar.events.readonly`; create/update uses
   `https://www.googleapis.com/auth/calendar.events`, plus `openid` and `email`
   for verified account identity. Add only the scopes corresponding to the
   configured connection actions. A Gmail send-only token cannot satisfy the
   independent readback verifier. Do not request full mailbox/calendar scopes
   merely to make configuration simpler.
3. Complete consent using the designated test account through the operator's
   OAuth client. Request offline access if refresh is required; an existing
   consent may require provider reconfirmation to issue a refresh token. For a
   manual official workflow, [Google OAuth Playground](https://developers.google.com/oauthplayground/)
   can use **your own OAuth credentials** and its documented redirect URI; register
   that exact URI on the matching client, configure offline access and select
   the exact scopes above. The Playground is Google tooling, not a SteerArco
   redirect handler. Do not use a mismatched client or copy another person's
   grant. Obtain the authorization code and exchange it at the fixed official
   token endpoint. Keep authorization codes and reusable secrets out of command
   arguments/history and logs.
4. The following optional local exchange writes an owner-only credential file.
   It accepts secrets without echoing them and does not print provider tokens.
   The registered redirect URI must exactly match the earlier authorization
   request. The client type determines whether a client secret is required.

```sh
umask 077
mkdir -p .local
cat > .local/steerarco-google-oauth.py <<'PYCODE'
import getpass, json, os, pathlib, urllib.parse, urllib.request
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None
client_id = input('OAuth client ID: ').strip()
client_secret = getpass.getpass('OAuth client secret (if required): ')
code = getpass.getpass('Single-use authorization code: ')
redirect_uri = input('Exact registered redirect URI: ').strip()
form = {'client_id': client_id, 'code': code, 'redirect_uri': redirect_uri,
        'grant_type': 'authorization_code'}
if client_secret:
    form['client_secret'] = client_secret
request = urllib.request.Request('https://oauth2.googleapis.com/token',
    data=urllib.parse.urlencode(form).encode(), method='POST',
    headers={'Content-Type': 'application/x-www-form-urlencoded'})
with urllib.request.build_opener(NoRedirect).open(request, timeout=15) as response:
    raw = response.read(16385)
    if response.status != 200 or len(raw) > 16384:
        raise SystemExit('Token exchange was not verified')
    issued = json.loads(raw)
credential = {'access_token': issued['access_token'], 'client_id': client_id}
if client_secret:
    credential['client_secret'] = client_secret
if issued.get('refresh_token'):
    credential['refresh_token'] = issued['refresh_token']
directory = pathlib.Path('.local')
directory.mkdir(mode=0o700, exist_ok=True)
path = directory / 'google-connection-credentials.json'
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as target:
    json.dump(credential, target)
    target.flush()
    os.fsync(target.fileno())
print('Credentials saved in protected .local/google-connection-credentials.json')
PYCODE
python3 .local/steerarco-google-oauth.py
```

5. Enter those values only in the authenticated operator's protected connection
   form. Designate the actual test calendar and/or test recipients before any
   task is confirmed. Verify the displayed account, provider-reported scopes,
   supported actions and connection restrictions. Scope-limited Gmail and
   Calendar connections remain separate metadata records even when one grant
   contains both scope sets. Sharing a grant can couple provider revocation;
   inspect the displayed deferred-grant state. Do not expose the credential file
   to an external/hosted agent or send its contents in a model conversation.
6. Use the first-run operator walkthrough and bounded live qualification harness
   only after selecting concrete test resources, model endpoint/model and exact
   task review. Inspect durable evidence and provider resources. A successful
   connection/identity query is not verified live task execution or email
   delivery.

For GitHub, issue a fine-grained token in the official
[token settings](https://github.com/settings/personal-access-tokens/new), select
only the explicitly designated test repository, and grant the supported Issues
read/write and required Metadata read access. Enter it through protected entry;
confirm the verified account and exact repository/action restrictions. Do not
use the source repository as an effect destination merely because this task
permits editing its branch. Fine-grained permission qualification remains
pending until the designated-resource test has actually run.

## Narrow restrictions and API

`GET /v1/services` lists only implemented adapters. `GET /v1/connections` and
`GET /v1/connections/{id}` return safe metadata;
`GET /v1/connections/{id}/history` returns immutable metadata history.

`POST /v1/connections` requires an idempotency key and this shape:

```json
{
  "service": "github",
  "credential": {"access_token": "protected-entry-only"},
  "designated_test": true,
  "restrictions": {
    "actions": ["github.issues.create"],
    "resources": {"repositories": ["explicitly-designated-owner/test-repository"]}
  }
}
```

The example repository is a schema placeholder, not an authorized destination.
The server binds `resources.accounts` to the verified account. Supported
resource keys are `accounts`, `repositories`, `calendars` and `recipients`, as
appropriate to that service. Arrays contain exact identifiers. Arbitrary URLs,
wildcards, irrelevant resource categories, unknown actions and natural-language
rules are rejected. Gmail drafts/sends require designated recipients. Calendar
operations require a designated calendar; GitHub operations require a designated
repository. Connecting a broad provider token does not broaden these allowlists.

Versioned updates use `POST /v1/connections/{id}/restrict` with
`expected_revision` and `restrictions`. Reconnection uses `/reconnect` with
`expected_revision`, protected `credential`, `designated_test: true` and optional
`restrictions`; the verified account must remain identical. Create another
connection to use a different account. `/refresh`, `/disconnect` and `/revoke`
require `expected_revision`. Quantities and revisions are decimal strings.
Connection changes invalidate execution bindings pinned to an older revision.

Refresh checks current identity/health. When refresh credentials are supplied,
it may rotate the token through the official Google endpoint. A durable refresh
admission is recorded before network I/O. A lost/invalid refresh response leaves
`REFRESH_UNCERTAIN`, blocks forward use and is not retried by repeating its
command key. Reconnect through protected entry to recover. GitHub PAT lifetime
changes require issuing a new token and reconnecting; a health refresh does not
claim to extend a PAT.

Local disconnection/revocation immediately blocks subsequent admission/dispatch
and preserves historical versions. Already-started effects may still complete;
inspect their trusted evidence. Google provider-grant revocation is attempted
once after durable local revocation when no operation for that connection needs
reconciliation and no other active Google connection owned by that operator
could share the grant. Otherwise it is `DEFERRED_RECONCILIATION` or
`DEFERRED_SHARED_GRANT`. A lost provider response is `UNKNOWN` and repeating the
same command does not reissue revocation. GitHub token revocation is
`OPERATOR_REQUIRED`: use the official provider account settings, then inspect
health. Ciphertext retention does not make a provider-revoked token usable; a
manually revoked grant may require separate read credentials/manual evidence to
resolve an old uncertain operation. Provider revocation can affect other clients
sharing the OAuth grant; resolve the shared-grant condition explicitly.

## Supported action contracts

| Service | Actions and enforced bounds | Verification and limits |
| --- | --- | --- |
| Gmail | `gmail.messages.list/get`; max 50 results, bounded query/IDs and metadata projection. `gmail.drafts.create` and `gmail.messages.send`; 1–5 designated recipients, subject/body bounds; no cc/bcc/attachments/arbitrary MIME. | Deterministic MIME and operation Message-ID; trusted readback verifies recipient/subject/body. Acceptance is **not delivery**. Sends are irreversible; lost response/readback remains unknown. |
| Google Calendar | `google_calendar.events.list/get/create/update`; max 50 results and a bounded time window; designated calendar, bounded event content. No attendee/invitation/conference/recurrence writes. | Explicit `sendUpdates=none`; updates require exact ETag and `If-Match`, reject existing invited/conference/recurring events, then read back exact modeled content. Create uses an operation-derived valid event ID; this is **not** a universal provider idempotency guarantee. |
| GitHub | `github.repositories.get`, `github.issues.list/get/create/update`; max 50 results; exact designated repository; bounded issue title/body; pull requests rejected. No merge, release, delete, label/assignee/admin or arbitrary API proxy. | Trusted GET verifies exact issue number/content after writes. Update requires the observed `updated_at` precondition; GitHub issue PATCH has no documented atomic CAS, so concurrency qualification is incomplete and conditional restoration is unsupported. |

The transport fixes HTTPS provider hosts and API paths, verifies TLS, rejects
redirects, bounds time/response bytes, discards error bodies and logs no request
or token. Provider failures never trigger an automatic mutating retry. An
unrecognized response or failed readback following possible commitment retains
`UNKNOWN`, even if the provider may already have accepted the effect. Recognized
provider rejections are no-effect evidence. Rate-limit rejection is not retry
permission; a separately authorized attempt must satisfy all original gates.

Pure `prepare_request` freezes the exact primary method, fixed provider URL,
nonsecret headers, UTF-8/MIME-derived body bytes (base64 plus SHA-256) and decimal
request/read/egress ceilings before human review. The immutable connected-action
manifest binds this provider request separately from its typed arguments. The
broker recomputes it against the exact approved manifest before decryption/HTTP;
the adapter compares the outgoing primary request immediately before transport.
Changed content, Unicode serialization, MIME bytes, operation IDs or arguments
require a new valid binding and review. Secrets never enter the frozen request.
The connection configuration digest also binds the adapter source SHA-256, so a
verifier-only change invalidates an older approval even when its HTTP request
bytes remain identical. Protected dispatch checks this current digest before
credential decryption and again before the primary provider call.

The trusted server rechecks the current root, confirmation, exact approval,
policy, cancellation, connection revision and owner immediately before the
primary HTTP request. Update preflight reads occur before this final check, so
revocation or cancellation during that read blocks the PATCH and produces
no-effect evidence. Readback still finishes evidence for an already started
effect. Cancellation cannot atomically recall a provider request after its
call starts; a restriction change in that remaining distributed race may leave
an effect or uncertainty requiring reconciliation.

Writes include verification requests. Reads use one GET; create/draft/send use
POST plus one GET; updates use preflight GET, PATCH and GET. The connected
execution package declares their read and application-byte bounds and charges
them through the existing ledger before I/O. Egress ceilings include bounded
provider URL/header/body application bytes, an 8192-byte maximum token and a
framing allowance per request; TLS/TCP overhead is outside this application
measure. Provider response bodies are bounded ingress. Multi-action workflows retain each
operation and its outcome; a success in one service does not imply completion of
another. Planned success effects cannot manufacture observation evidence.

Read-only `adapter.reconcile` observes a known durable provider identifier, or
the operation-derived Calendar event ID. It performs no mutation or retry. An
unknown Gmail/GitHub create with no trusted provider ID remains uncertain; title
search or a similar resource cannot establish attribution. The broker checks the
exact existing unresolved operation, historical credential revision and current
narrow reconciliation authority, and separately meters reads on the original
root. No unrestricted reconciliation/credential endpoint is exposed to agents.
Reconciliation recomputes the digest from immutable historical connection
metadata and the currently installed adapter source. A source mismatch blocks
the verifier before decryption or HTTP and retains the original unknown outcome,
accounting holds and history. Restoring the exact approved adapter source allows
its bounded historical observation; loading multiple pinned adapter artifacts is
a future production extension, not an automatic substitution of a new verifier.

## Adapter extension and runtime boundary

`ServiceAdapter` provides `describe`, strict `validate`, `connect`, `execute`,
`refresh`, `revoke` and read-only `reconcile`. Outcomes are trusted server
observations (`VERIFIED`, `NO_EFFECT`, `UNKNOWN`), never an agent-supplied receipt.
Additional services require reviewed versioned adapter code, typed arguments,
footprints, costs, trusted verifier/reconciliation qualification and a compatible
catalog/configuration migration. Add the adapter to the same registry and
existing governed package/tool gateway. Do not add a parallel ledger, arbitrary
HTTP proxy or load caller-supplied Python code. Unsupported services remain
absent from the catalog until implemented and tested.

The service broker has a separate SERVICE identity and restricted broker SQL
role. Dispatch checks the existing `ATTEMPT_STARTED` operation and exact immutable
connection revision/action/arguments before decryption or HTTP. API/agent roles
cannot use this broker entry, forge a provider ID, settle evidence or approve
content. The API holds protected-entry encryption capability for human account
management; isolate its configuration egress and key access from agent processes.
The production secret-manager/network topology, revocation propagation and
runtime isolation must be qualified in the deployment. An external agent with
its own provider credentials can bypass these boundaries; onboarding a skill
does not prove external-agent isolation.

## Official references and evidence

Current official maintained schemas were fetched on **2026-10-04** and checked
for implemented routes, scopes, Calendar notification/ETag behavior and GitHub
issue-update limits. Rendered provider documentation hosts were blocked by this
execution environment's network policy; that limitation is recorded separately
from the successful official-schema review.

| Official source | Version/pin | SHA-256 |
| --- | --- | --- |
| [Gmail discovery schema](https://raw.githubusercontent.com/googleapis/google-api-python-client/3974f97bbdfe42c27f0f3f246be2184e41e64291/googleapiclient/discovery_cache/documents/gmail.v1.json) | revision `20260727`; google-api-python-client `3974f97bbdfe42c27f0f3f246be2184e41e64291` | `1dce9f6dcfd7df99b25b35a368c15eb50bf9df2a605191e0d86817be9a477ed5` |
| [Calendar discovery schema](https://raw.githubusercontent.com/googleapis/google-api-python-client/3974f97bbdfe42c27f0f3f246be2184e41e64291/googleapiclient/discovery_cache/documents/calendar.v3.json) | revision `20260708`; same source commit | `8c3010e96ba9963bd7b44d1cf663ee87f270a977575dc25ec0023067943cac1a` |
| [GitHub REST OpenAPI](https://raw.githubusercontent.com/github/rest-api-description/836ce198db13a6fb194547e53eea99c6ddae495b/descriptions/api.github.com/api.github.com.json) | OpenAPI information version `1.1.4`; REST header `2022-11-28`; source `836ce198db13a6fb194547e53eea99c6ddae495b` | `f3efa055b46b43f5f133ecf792a36a7f50cf8a4378cbd177390bc2bf8c6097cd` |

Reproduce local checks using locked Python dependencies:

```sh
PYTHONPATH=backend .venv/bin/python -m pytest tests/unit/test_service_adapters.py tests/unit/test_service_connection_rules.py
# Supply controller-only STEERARCO_TEST_ADMIN_DSN for isolated PostgreSQL 18:
PYTHONPATH=backend .venv/bin/python -m pytest tests/integration/test_service_connections.py
```

Protocol tests assert actual in-memory provider effects, readback, uncertainty,
no duplicate mutating retry, narrow inputs, TLS host/redirect restrictions,
refresh/revocation, preflight cancellation with zero PATCH effects, concurrent
adapter request binding and known-ID reconciliation. Real PostgreSQL tests assert
ciphertext/history persistence, no task creation on connection, exact command
identity, cross-tenant denial, agent/fixture denial, current owner/revision gates,
configuration races and local revocation. These are local simulated-provider
checks. Live Gmail/Calendar/GitHub effect, delivery, rate-limit/concurrency and
platform qualification are **NOT_RUN**, because explicitly designated test
accounts/resources and credentials were not supplied. Do not reuse schema
placeholders or the repository under development as test effect destinations.
