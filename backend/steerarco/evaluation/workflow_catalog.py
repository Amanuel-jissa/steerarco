"""Author drafts and independently publish freshly validated immutable meaning."""
from uuid import UUID

from psycopg.types.json import Jsonb

from ..contracts import ContractError, uint63
from .blocks import semantic_program
from .bundles import Bundles
from .workflows import compile_workflow, authority_diff, validate_shape


def shape(payload, keys):
    if not isinstance(payload, dict) or set(payload) != set(keys):
        raise ContractError('INVALID_SCHEMA')


def layout_schema(layout, program):
    if not isinstance(layout, dict) or set(layout) - {n['id'] for n in program['nodes']}:
        raise ContractError('INVALID_LAYOUT')
    for position in layout.values():
        shape(position, ['x', 'y'])
        if any(uint63(v) > 10000 for v in position.values()):
            raise ContractError('INVALID_LAYOUT')


class WorkflowCatalog(Bundles):
    def configure(self, identity, key, payload):
        from .workflows import compiler_digest
        from .blocks import REGISTRY_DIGEST
        shape(payload, ['expected_revision'])
        uint63(payload['expected_revision'])
        return self._query(identity, 'SELECT steerarco.workflow_configure(%s,%s) AS result',
            (key, Jsonb({**payload, 'compiler_digest': compiler_digest(), 'registry_digest': REGISTRY_DIGEST})))

    def read(self, identity, kind, id_=None):
        return self._query(identity, 'SELECT steerarco.workflow_read(%s,%s) AS result', (kind, id_))

    def _write(self, identity, route, key, payload):
        return self._query(identity, 'SELECT steerarco.workflow_author_command(%s,%s,%s) AS result',
                           (route, key, Jsonb(payload)))

    def draft(self, identity, key, payload):
        shape({k: v for k, v in payload.items() if k != 'base_digest'}, ['draft_id', 'expected_revision', 'program', 'layout'])
        UUID(payload['draft_id']); uint63(payload['expected_revision'])
        validate_shape(payload['program'])
        layout_schema(payload['layout'], payload['program'])
        return self._write(identity, 'draft', key, {**payload, 'program': semantic_program(payload['program'])})

    def validate_draft(self, identity, draft_id):
        draft = self.read(identity, 'draft', draft_id)
        compiled = compile_workflow(draft['program'])
        before = self.read(identity, 'version', draft['base_digest'])['compiled'] if draft['base_digest'] else None
        return {'draft_id': draft_id, 'revision': draft['revision'], 'compiled': compiled,
                'authority_diff': authority_diff(before, compiled), 'authorization': False}

    def publish(self, identity, key, payload):
        shape(payload, ['draft_id', 'expected_revision', 'digest'])
        report = self.validate_draft(identity, payload['draft_id'])
        if report['revision'] != payload['expected_revision']:
            raise ContractError('VERSION_CHANGED')
        if report['compiled']['digest'] != payload['digest']:
            raise ContractError('PUBLICATION_REVIEW_MISMATCH')
        return self._write(identity, 'publish', key, {**payload, 'compiled': report['compiled']})

    def layout(self, identity, key, payload):
        shape(payload, ['digest', 'expected_revision', 'layout'])
        version = self.read(identity, 'version', payload['digest'])
        layout_schema(payload['layout'], version['program'])
        return self._write(identity, 'layout', key, payload)

    def revoke(self, identity, key, payload):
        shape(payload, ['digest', 'reason'])
        return self._query(identity, 'SELECT steerarco.workflow_revoke(%s,%s) AS result', (key, Jsonb(payload)))
