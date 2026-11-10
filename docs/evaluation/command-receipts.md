# Status-only command responses (REQ-28, C3)

Successful v2 command responses include `command_receipt` alongside the existing
resource or current JobView. Its deterministic identifier binds tenant,
principal, endpoint, idempotency key and the canonical wire payload digest.
`result_kind` is `CURRENT_STATUS`; `dispatch_permit` is always false. It is a
reference to the acknowledged command, not a bearer credential or a proof of
provider acceptance. Durable command deduplication remains in the domain's SQL
records. Pure validate/simulate commands carry the same response metadata without
creating execution authority.

The server builds a receipt only after the command path returns successfully.
A lost or ambiguous commit/RPC reply produces no successful receipt. Retrying
the same durable command uses its existing status-only path and may return a
newer JobView with the same command reference; it never reconstructs a dispatch
permit. The same live broker invocation must still receive a fresh, acknowledged
final admission before its one primary call.

OpenAPI requires the receipt on successful v2 POST responses. Shared GET record
types permit it as optional metadata. Both the TypeScript operator and stdlib
SDK verify the closed receipt shape, command path and canonical payload digest.
The packaged client is version 0.6.0. MCP returns the same checked response.
Failure responses retain typed reason codes and current accessible JobView;
they do not assert successful acknowledgment.

`command-receipts-results.json` contains changed files, exact commands and
evidence hashes. The combined run passed 56 cases, followed by 10 final HTTP/
application cases, 17 focused unit cases, 49 TypeScript conformance assertions,
the client build and two complete browser journeys. These cover original-key
replay after later progress, lost commit replies, wrong-path/payload receipts,
missing receipts and attempts to smuggle a dispatch grant. External qualification
remains unrun.
