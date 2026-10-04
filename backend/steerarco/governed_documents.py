"""Reusable delegated controlled-document transport; domain data is caller-owned.

API adapters supply independently validated immutable plans. This client never
changes authenticated actors and owns no alternate authority or budget ledger.
"""
from __future__ import annotations

import hashlib
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from .contracts import semantic_digest
from .database import Database, KernelError, wire


class GovernedDocuments:
    def __init__(self, database, store):
        self.db = database if isinstance(database, Database) else Database(database)
        self.store = store

    def command(self, tenant, actor, route, key, request, **payload):
        try:
            with self.db.connection(tenant, actor) as conn:
                value = conn.execute('SELECT steerarco.agent_document_command(%s,%s,%s) AS result',
                    (route, key, Jsonb({'request': request, **payload}))).fetchone()['result']
                return wire(value)
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation,
                psycopg.errors.NotNullViolation, psycopg.errors.NumericValueOutOfRange) as exc:
            raise KernelError('INVALID_SCHEMA') from exc
        except psycopg.errors.UniqueViolation as exc:
            raise KernelError('STATE_CONFLICT') from exc

    def inspect(self, tenant, actor, root, *, obligation_id=None, document_id=None):
        p = {'root_id': root}
        if obligation_id is not None:
            p['obligation_id'] = obligation_id
        if document_id is not None:
            p['document_id'] = document_id
        return self.command(tenant, actor, 'inspect', str(uuid4()), p, **p)

    def initialize(self, tenant, actor, root, document, content, key, plan, validation):
        # The database compares verified bytes to the approved package digest.
        p = {'root_id': root, 'document_id': document, 'content_digest': hashlib.sha256(content.encode()).hexdigest()}
        current = self.inspect(tenant, actor, root, document_id=document)
        if current['head_version_id'] is not None:
            return current
        blob = self.store.register_bytes(tenant, content.encode(), 'text/plain;charset=utf-8')
        verified = self.store.verify(tenant, blob['blob_id'])
        return self.command(tenant, actor, 'initialize', key, p, root_id=root,
            document_id=document, blob_id=blob['blob_id'], verification_id=verified['verification_id'],
            operation_id=plan['ir']['nodes'][0]['bindings']['operation']['object_id'], plan=plan, validation=validation)

    def prepare(self, tenant, actor, root, document, content, key, operation_id):
        current = self.inspect(tenant, actor, root, document_id=document)
        if current['head_version_id'] is None:
            raise KernelError('DOCUMENT_NOT_INITIALIZED')
        old = self.store.verify(tenant, current['blob_id'])
        blob = self.store.register_bytes(tenant, content.encode(), 'text/plain;charset=utf-8')
        new = self.store.verify(tenant, blob['blob_id'])
        request = {'root_id': root, 'document_id': document, 'operation_id': operation_id, 'content_digest': hashlib.sha256(content.encode()).hexdigest()}
        return self.command(tenant, actor, 'prepare', key, request, root_id=root, document_id=document, operation_id=operation_id,
            expected_head_version=current['head_version_id'], new_blob_id=blob['blob_id'], proposed_content=content,
            verification_id=old['verification_id'], new_verification_id=new['verification_id'])

    def attach_plan(self, tenant, actor, root, obligation, binding_digest, plan, validation, key):
        request = {'root_id': root, 'obligation_id': obligation, 'binding_digest': binding_digest,
                   'plan_digest': semantic_digest('execution-plan', plan)}
        return self.command(tenant, actor, 'attach_plan', key, request, **request, plan=plan, validation=validation)

    def approve(self, tenant, actor, root, obligation, binding_digest, plan_digest, validation, key):
        request = {'root_id': root, 'obligation_id': obligation, 'binding_digest': binding_digest, 'plan_digest': plan_digest}
        return self.command(tenant, actor, 'approve', key, request, **request, validation=validation)

    def execute(self, tenant, actor, root, obligation, binding_digest, plan_digest, validation, key):
        request = {'root_id': root, 'obligation_id': obligation, 'binding_digest': binding_digest, 'plan_digest': plan_digest}
        cached = self.command(tenant, actor, 'cached', key, request, root_id=root, cached_route='execute')
        if cached is not None:
            return cached
        current = self.inspect(tenant, actor, root, obligation_id=obligation)
        old = self.store.verify(tenant, current['snapshot_resource_id'])
        new = self.store.verify(tenant, current['new_blob_resource_id'])
        request = {'root_id': root, 'obligation_id': obligation, 'binding_digest': binding_digest, 'plan_digest': plan_digest}
        return self.command(tenant, actor, 'execute', key, request, **request, validation=validation,
                            verification_id=old['verification_id'], new_verification_id=new['verification_id'])
