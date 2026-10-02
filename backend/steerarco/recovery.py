"""M1 controlled-document commands. Filesystem access stays in the store process."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .contracts import uint63
from .database import wire
from .storage import HTTPStore

ORIGINAL_CONTENT = 'Original private invoice draft.\nAmount: USD 125.00.\nOwner notes: awaiting review.\n'
PROPOSED_CONTENT = 'Prepared private invoice draft.\nAmount: USD 125.00.\nOwner notes: approved invoice attached for exact review.\n'
HUMAN_CONTENT = 'Newer human edit — keep this version.\nAmount: USD 125.00.\nOwner notes: do not overwrite my corrections.\n'


class RecoveryService:
    def __init__(self, dsn, store=None):
        self.dsn = dsn
        self.store = store if store is not None else HTTPStore()

    def _call(self, tenant, actor, function, args):
        if function not in ('recovery_inspect', 'recovery_cached', 'recovery_command'):
            raise ValueError('UNSUPPORTED_COMMAND')
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("select set_config('steerarco.tenant_id',%s,true)", (str(UUID(str(tenant))),))
            conn.execute("select set_config('steerarco.principal_id',%s,true)", (str(UUID(str(actor))),))
            placeholders = ','.join('%s' for _ in args)
            return wire(conn.execute(f'select steerarco.{function}({placeholders}) as result', args).fetchone()['result'])

    def inspect(self, tenant, actor, root_id=None, obligation_id=None, document_id=None):
        return self._call(tenant, actor, 'recovery_inspect', (root_id, obligation_id, document_id))

    def _cached(self, tenant, actor, route, key, request):
        return self._call(tenant, actor, 'recovery_cached', (route, key, Jsonb(request)))

    def _command(self, tenant, actor, route, key, request, **payload):
        return self._call(tenant, actor, 'recovery_command', (route, key, Jsonb({'request': request, **payload})))

    def prepare_fixture(self, tenant, actor, root_id, key):
        request = {'root_id': str(UUID(str(root_id)))}
        cached = self._cached(tenant, actor, 'prepare', key, request)
        if cached is not None:
            return cached
        context = self.inspect(tenant, actor, root_id=root_id)
        document_id = context['contract']['scope']['document_ids'][0]
        try:
            document = self.inspect(tenant, actor, document_id=document_id)
        except psycopg.Error as exc:
            if str(exc).splitlines()[0] != 'NOT_FOUND':
                raise
            initial = self.store.register_bytes(tenant, ORIGINAL_CONTENT.encode(), 'text/plain;charset=utf-8')
            verified = self.store.verify(tenant, initial['blob_id'])
            self._command(tenant, actor, 'seed', key, request, root_id=root_id, document_id=document_id,
                          blob_id=initial['blob_id'], verification_id=verified['verification_id'])
            document = self.inspect(tenant, actor, document_id=document_id)
        old = self.store.verify(tenant, document['blob_id'])
        new = self.store.register_bytes(tenant, PROPOSED_CONTENT.encode(), 'text/plain;charset=utf-8')
        checked_new = self.store.verify(tenant, new['blob_id'])
        return self._command(tenant, actor, 'prepare', key, request, root_id=root_id,
                             document_id=document_id, expected_head_version=document['head_version_id'],
                             new_blob_id=new['blob_id'], proposed_content=PROPOSED_CONTENT,
                             verification_id=old['verification_id'], new_verification_id=checked_new['verification_id'])

    def overwrite_fixture(self, tenant, actor, obligation_id, key, approval_digest=None):
        request = {'obligation_id': str(UUID(str(obligation_id))), 'approval_digest': approval_digest}
        cached = self._cached(tenant, actor, 'overwrite', key, request)
        if cached is not None:
            return cached
        obligation = self.inspect(tenant, actor, obligation_id=obligation_id)
        if not approval_digest or approval_digest != obligation['forward_binding_digest']:
            raise ValueError('APPROVAL_BINDING_MISMATCH')
        old = self.store.verify(tenant, obligation['snapshot_resource_id'])
        new = self.store.verify(tenant, obligation['new_blob_resource_id'])
        return self._command(tenant, actor, 'overwrite', key, request, obligation_id=obligation_id,
                             approval_digest=approval_digest, verification_id=old['verification_id'],
                             new_verification_id=new['verification_id'])

    def restore(self, tenant, actor, obligation_id, expected_revision, expected_head, key):
        uint63(expected_revision)
        expected_head = str(UUID(str(expected_head)))
        request = {'obligation_id': str(UUID(str(obligation_id))), 'expected_revision': expected_revision,
                   'expected_head_version': expected_head}
        cached = self._cached(tenant, actor, 'restore', key, request)
        if cached is not None:
            return cached
        obligation = self.inspect(tenant, actor, obligation_id=obligation_id)
        expiry = datetime.fromisoformat(obligation['authority_expires_at'].replace('Z', '+00:00'))
        # PostgreSQL decides expiry and CAS atomically. Preflight clock can only
        # suppress unnecessary IO, never grant authority.
        verified = None
        if obligation['state'] != 'RESTORED' and expiry > datetime.now(timezone.utc):
            verified = self.store.verify(tenant, obligation['snapshot_resource_id'])['verification_id']
        return self._command(tenant, actor, 'restore', key, request, obligation_id=obligation_id,
                             expected_revision=expected_revision, expected_head_version=expected_head,
                             verification_id=verified)

    def human_edit_fixture(self, tenant, actor, document_id, key):
        request = {'document_id': str(UUID(str(document_id))), 'content': HUMAN_CONTENT}
        cached = self._cached(tenant, actor, 'human-edit', key, request)
        if cached is not None:
            return cached
        document = self.inspect(tenant, actor, document_id=document_id)
        new = self.store.register_bytes(tenant, HUMAN_CONTENT.encode(), 'text/plain;charset=utf-8')
        verified = self.store.verify(tenant, new['blob_id'])
        return self._command(tenant, actor, 'human-edit', key, request, document_id=document_id,
                             expected_head_version=document['head_version_id'], blob_id=new['blob_id'],
                             verification_id=verified['verification_id'])

    def review(self, tenant, actor, obligation_id, action, reason, key, review_at=None):
        request = {'obligation_id': str(UUID(str(obligation_id))), 'action': action,
                   'reason': reason, 'review_at': review_at}
        return self._command(tenant, actor, 'review', key, request, **request)

    def decide(self, tenant, actor, obligation_id, action, review_id, binding_digest, key):
        request = {'obligation_id': str(UUID(str(obligation_id))), 'review_id': str(UUID(str(review_id))),
                   'binding_digest': binding_digest}
        return self._command(tenant, actor, action, key, request, **request)
