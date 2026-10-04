# Hosted agent boundary

`compose.agent.yaml` adds an optional hosted-agent profile to the existing
governance stack. It does not replace the API, validator, worker, ledger,
broker, controlled writer, janitor or their independent credentials. Run
`scripts/dev-up.sh` first, then configure the agent profile below.

Connected-agent registration and an MCP/skill installation are distinct from this
hosted isolation boundary. The zipapp's MCP process uses one fixed root after
explicit binding and exposes no operator/provider proxy. An external Codex/Claude
process still needs separately enforced filesystem, credential, network, model
and output controls; its bridge health cannot claim verified isolation. The
connected SERVICE broker is separate from both the agent and model bridge and
checks original kernel admission before obtaining server-side provider secrets.
See [onboarding](AGENT_ONBOARDING.md), [service connections](SERVICE_CONNECTIONS.md)
and [live setup](LIVE_SETUP.md) for the configuration boundary. Hosted gateway
root restrictions and the profiles below are preserved.

## Credential, process and network paths

| Process | Credentials | Reachable application peers |
| --- | --- | --- |
| Agent | Its agent bearer token only | Narrow agent API gateway; model bridge |
| Agent gateway | None | API, through a dedicated internal network |
| Model bridge | Model provider key only; forwards caller agent token | Agent gateway; fixed-host TLS egress proxy |
| Model egress proxy | None | Operator-configured public HTTPS model host on port 443 |

The agent, gateway, bridge and egress proxy run as UID 10001, with a read-only
root filesystem, no host mounts, no Docker socket, no added capabilities,
`no-new-privileges`, process/memory/CPU limits and an ephemeral bounded `/tmp`.
Their image contains application code and public development fixtures, not the
operator bootstrap file or `.local` credentials. Agent and bridge have no direct
packet route to PostgreSQL, the controlled store, tool provider, broker or API.
The agent's only network is internal; it has no public network route.

Each hosted profile is bound to **one** `STEERARCO_AGENT_ROOT`. The gateway allows
GET status/observations and POST segments/plans/model requests only for that exact
root, with bounded bodies and responses. Other roots, package listings, proposal
creation/listings and human review routes are denied before reaching the API.
Bootstrap the root outside this agent process. This prevents an identity that
can access several roots from reading another root into this model session.
The gateway forwards only authorization, JSON content type and idempotency
headers. It refuses escaped/traversal paths, proxy URLs, CONNECT and transfer
encoding. API authorization remains necessary on every forwarded request.

The bridge independently rejects a different root before admission or provider
dispatch. It obtains a durable charge on its configured original root before
every model dispatch. Its endpoint, model and output cap are operator configuration; they
cannot come from agent proposals or model output. The HTTPS proxy permits only
CONNECT to that configured hostname on port 443. It rejects all nonpublic DNS
answers and connects to the exact checked address. TLS verification and the
bridge's redirect rejection remain enabled. The bridge has no general egress
route. The proxy bounds aggregate tunnel bytes and duration. Root output charges
measure application JSON bytes; they do not meter TLS, HTTP or DNS overhead.

Model results and document/tool instructions remain untrusted. Model tool calls
are proposals delivered to the governed API. They cannot install packages,
approve themselves, write evidence, mint observations, reset the root budget or
dispatch a tool directly. The controlled execution gateway still checks the exact immutable
execution binding and current authority before effects occur.

Logs from these four processes are bounded local Docker logs (1 MB × 2). HTTP
proxies log no request bodies, headers, observations or model responses. The
runner's status output is an operator-visible output path and must remain in the
same tenant's trusted logging boundary. No external log collector is configured.
An operator adding one must treat it as a data destination requiring review.

## Local setup

After the base stack is running, create ignored owner-readable configuration:

```sh
umask 077
mkdir -p .local
```

Put the agent credential in `.local/agent.env`, using the identity authorized for
the existing root. An optional unquoted `STEERARCO_AGENT_ROOT` line must equal the
exported root; the launch script rejects a conflicting selector in either env file:

```dotenv
STEERARCO_AGENT_TOKEN=your-agent-token
```

Put only provider configuration in `.local/model-bridge.env`:

```dotenv
STEERARCO_MODEL_API_KEY=your-provider-key
STEERARCO_MODEL_NAME=your-approved-model
STEERARCO_MODEL_MAX_TOKENS=1024
STEERARCO_MODEL_OUTPUT_BYTES=65536
```

Do not put database, operator, store or provider credentials in `agent.env`.
Do not add bind mounts or external networks to the agent. Protect both files
with mode 0600. This is operator configuration, never an agent install API.
The launch script holds an exclusive `.runtime/agent-profile.lock` for the
agent process lifetime and refuses an existing hosted container. Inspect a stale
lock after an interrupted launch; do not reconfigure the profile under a running
agent. Build the current base image with `scripts/dev-up.sh` before launching.
`STEERARCO_MODEL_URL` is supplied once to Compose and passed identically to the
bridge and proxy; it must be an HTTPS endpoint with no query, credentials or
fragment, and a public hostname on port 443.

```sh
export STEERARCO_MODEL_URL=https://api.openai.com/v1/chat/completions
export STEERARCO_AGENT_ROOT=the-existing-root-uuid
export STEERARCO_AGENT_OBJECTIVE='Complete the approved task'
scripts/agent-run.sh
```

Root creation and exact human review use the provider-neutral SDK/API and normal
operator UI outside the hosted profile. Resume the same root after review. The run
script refuses a missing/malformed root and conflicting file selectors. Compose
binds the gateway, bridge and runner to the same exported root. Use a fresh agent
container per root; do not reuse transcripts, `/tmp` contents or objectives from
another root. Only trusted root-scoped input belongs in the initial objective.
Base startup and the optional overlay use
the existing native-platform/TLS-verified image build. For compose inspection,
use `scripts/agent-compose.sh`; avoid printing resolved config containing secrets.

To run boundary probes without provider access, populate both env files with
nonsecret test values, build the current image and run:

```sh
python scripts/acceptance-agent-isolation.py
```

The exported `STEERARCO_AGENT_ROOT` is required even for the no-provider probes;
use a designated test root UUID when exercising only the physical boundary.

After the profile services are running, add `--running-profile` to also prove
agent-to-gateway/bridge reachability, rejected operator/unsigned-model requests,
an unreachable egress proxy from the agent, and denied unapproved CONNECT requests
through the running proxy. It also rejects other-root observations/model calls
and package/proposal enumeration. These checks do not contact a model provider.

The probes create one-shot profile containers and attempt actual denied packet
and filesystem operations. They inspect only credential presence, never values.
They assert direct database/store/API/broker/provider/Internet/metadata paths fail
from agent and bridge, external DNS fails from the agent, provider effect/call
counts do not increase, and controlled-store file counts/content hashes do not
change. Run them against a quiescent fixture stack so unrelated authorized writes
do not alter the before/after comparison. Unit tests separately exercise gateway denial with **zero
upstream effects**, forwarding integrity, destination denial with **zero DNS or
connection attempts**, and private-address/rebinding rejection.

## Qualification and limits

This is a local Linux isolation profile, not production certification. The
baseline application's development identities are public fixture identities;
they are not production bearer-token issuance. Deployment operators and Docker
administrators are trusted. No claim covers host/root compromise, kernel escapes,
an operator mounting secrets or extra networks, or an untrusted agent run outside
this profile. `/tmp` is writable but cannot alter the immutable image/store.

External agents must supply their own process, credential, filesystem, egress
and output isolation: route all governed actions through the API, give them no
direct tool/provider/database credentials, and keep proposals separate from human
approval. Use a separate root-bound process and transcript for each model policy;
a broadly authorized client must not mix observations between roots. The SQL
model policy checks endpoint, model and declared source fields, but cannot prove
the provenance of arbitrary prompt text supplied by an unsandboxed external
client. SteerArco rejects unauthorized proposals it receives; it cannot protect
actions or disclosures through credentials, state or paths outside its control.

Provider prompts necessarily disclose permitted observations to the configured
model endpoint. This destination and model must be approved for the tenant's data.
Durable reservations limit requests and application output; provider timeout or
process death can consume the reservation without a useful answer. They do not
prove provider-side exact-once execution. The model egress proxy does not decrypt
TLS and trusts the bridge to use its fixed path/model/body contract. Live model
execution remains `NOT_RUN` when provider credentials or an allowed endpoint are
absent. Local protocol fixtures are not evidence of a live LLM completing tasks.

See `docs/AGENT_EXTENSIBILITY_HANDOFF.md` and
`docs/evidence/agent-extensibility/` for recorded verification and outstanding
qualification work.
