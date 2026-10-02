"""Version 1 broker adapter contracts; interfaces only, not an implementation.
Wire records are defined by kernel.schema.json. Python integers never cross JSON
without decimal-string encoding. Providers cannot create authority or settle SQL.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Mapping, Protocol, Sequence, Literal, TypeAlias
from uuid import UUID

Digest: TypeAlias = str
JSON: TypeAlias = None | bool | str | list['JSON'] | dict[str, 'JSON']

class Certainty(str, Enum):
    ACCEPTED = 'ACCEPTED'
    PROVEN_NO_EFFECT = 'PROVEN_NO_EFFECT'
    UNKNOWN = 'UNKNOWN'
    OBSERVATION_ONLY = 'OBSERVATION_ONLY'

@dataclass(frozen=True)
class CallIdentity:
    tenant_id: UUID
    root_id: UUID
    operation_id: UUID
    attempt_number: int
    fence: int
    adapter_digest: Digest
    binding_digest: Digest
    request_digest: Digest

@dataclass(frozen=True)
class PreparedRequest:
    adapter_digest: Digest
    connector_config_digest: Digest
    route_name: str  # registered deployment route, NEVER a caller-provided URL
    method: Literal['POST', 'GET']
    endpoint_path: str  # constructed by reviewed adapter; encoded IDs only
    body: bytes  # frozen exact bytes; not regenerated after approval
    body_digest: Digest
    request_digest: Digest  # endpoint+method+config+body commitment
    stable_provider_key: str | None
    request_bytes_charged: int  # exact body bytes, plus any declared variable headers
    safe_headers: tuple[tuple[str, str], ...]

@dataclass(frozen=True)
class DispatchPermit:
    """Broker-internal opaque authorization handle; not a client bearer grant.
    Issued only after durable attempt commit; resolve current permit in the
    broker's authenticated capability store. Constructing this DTO grants nothing.
    """
    permit_id: UUID
    identity: CallIdentity
    expires_at: datetime
    allowed_request_digest: Digest

@dataclass(frozen=True)
class CredentialHandle:
    secret_reference: str  # never return this or its value to browser/agent
    connector_id: UUID
    config_digest: Digest
    permission_profile: str

@dataclass(frozen=True)
class AdapterResult:
    certainty: Certainty
    identity: CallIdentity
    provider_account_id: str
    provider_object_id: str | None
    observed_at: datetime
    raw_evidence: bytes  # size-limited; immediately encrypted in evidence storage
    raw_evidence_digest: Digest
    request_digest: Digest
    correlation_kind: Literal['BROKER_REQUEST_BINDING', 'PROVIDER_ATTESTED', 'VERIFIED_METADATA', 'MANUAL_EVIDENCE']
    reason_code: str
    retry_after_seconds: int | None  # suggestion only; never an authorization
    observation: JSON

@dataclass(frozen=True)
class VerifiedWebhook:
    connector_id: UUID
    provider_event_id: str
    provider_object_id: str | None
    occurred_at: datetime
    raw_evidence_digest: Digest
    verified_metadata: Mapping[str, str]
    observation: JSON

class ExternalAdapter(Protocol):
    def capabilities(self) -> Mapping[str, JSON]:
        """Return pinned steerarco.adapter/1 profile, including report digest."""
        ...
    def prepare(self, manifest: Mapping[str, JSON], config: Mapping[str, JSON]) -> PreparedRequest:
        """Pure deterministic function; no credentials/network/live lookup."""
        ...
    async def dispatch_exact(self, request: PreparedRequest, permit: DispatchPermit,
                             credential: CredentialHandle) -> AdapterResult:
        """Broker only; one transport invocation, no hidden retries/redirects.
        All unclassified transport exceptions must become UNKNOWN. Cancellation
        after permit consumption is not evidence of no effect. The caller persists
        even an exception outcome and retains logical holds until proven otherwise.
        """
        ...
    def prepare_status_query(self, provider_object_id: str,
                             config: Mapping[str, JSON]) -> PreparedRequest:
        """Produces a NEW OBSERVATION operation; target send binding is unchanged.
        Never assumes lookup by idempotency key when profile does not support it.
        """
        ...
    def verify_webhook(self, raw_body: bytes, headers: Mapping[str, str],
                       credential: CredentialHandle, received_at: datetime) -> VerifiedWebhook:
        """Authenticate raw bytes, freshness and connector; reject before ingest.
        No settlement here. Idempotent SQL ingestion applies correlation rules.
        """
        ...
    def verify_result(self, result: AdapterResult, request: PreparedRequest) -> bool:
        """Checks evidence/identity/digest under pinned profile, not task authority."""
        ...

@dataclass(frozen=True)
class VersionReceipt:
    tenant_id: UUID
    document_id: UUID
    operation_id: UUID
    previous_version_id: UUID
    new_version_id: UUID
    content_digest: Digest
    obligation_id: UUID

class ControlledStore(Protocol):
    def prepare_snapshot(self, tx: object, tenant: UUID, document: UUID,
                         expected_head: UUID, verified_original_digest: Digest,
                         dependency_ids: Sequence[UUID]) -> UUID:
        """Register verified bytes/pins and pre-held restore unit atomically.
        Byte verification happens before tx; resource locks recheck LIVE generation.
        No mutable write until PREPARED obligation and all dependencies commit.
        """
        ...
    def overwrite(self, tx: object, identity: CallIdentity, expected_head: UUID,
                  verified_blob_id: UUID, obligation_id: UUID) -> VersionReceipt:
        """One DB transaction: CAS head, activate obligation, spend forward hold,
        receipt/event. Unique operation application prevents double local writes.
        """
        ...
    def restore(self, tx: object, identity: CallIdentity,
                obligation_id: UUID, expected_forward_head: UUID) -> VersionReceipt:
        """CAS only from recorded forward head; creates NEW version with original
        bytes, consumes the existing restore hold. Never overwrites newer human head.
        """
        ...
