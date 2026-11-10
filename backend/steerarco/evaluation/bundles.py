"""Exact bundle orchestration around short SQL transactions and C3 capabilities."""
import hashlib
import secrets
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from ..contracts import ContractError, canonical, semantic_digest
from ..database import Database, KernelError, wire
from ..dispatch_permit import AdmissionResult, DispatchPermit
from ..domains.common import child_id
from .fintech import ADAPTER_DIGEST, job_view, prepare_request, validate_context, verify_request
from .contracts import validate
from .runtime import DEFAULT_RUNTIME, pinned_verifier


class Bundles:
    def __init__(self, database, store=None, *, runtime=DEFAULT_RUNTIME):
        self.db = database if isinstance(database, Database) else Database(database)
        self.store = store
        self.runtime = runtime

    def _query(self, identity, query, args):
        try:
            with self.db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                result = wire(conn.execute(query, args).fetchone()['result'])
            return result
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except psycopg.errors.InsufficientPrivilege as exc:
            raise KernelError('POLICY_DENIED') from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation,
                psycopg.errors.NotNullViolation, psycopg.errors.NumericValueOutOfRange) as exc:
            raise KernelError('INVALID_SCHEMA') from exc

    def command(self, identity, route, key, payload):
        return self._query(identity, 'SELECT steerarco.bundle_command(%s,%s,%s) AS result',
                           (route, key, Jsonb(payload)))

    def snapshot(self, identity, bundle_id):
        return self._query(identity, 'SELECT steerarco.bundle_snapshot(%s) AS result', (bundle_id,))

    def recovery(self, identity, route, key, payload):
        return self._query(identity, 'SELECT steerarco.evaluation_recovery_command(%s,%s,%s) AS result',
                           (route, key, Jsonb(payload)))

    def view(self, identity, bundle_id):
        from .api_contracts import validate as validate_api
        return validate_api(job_view(self.project(identity, bundle_id)), 'JobView')

    def project(self, identity, bundle_id):
        return self._query(identity, 'SELECT steerarco.evaluation_job_snapshot(%s) AS result', (bundle_id,))

    def approve_view(self, identity, payload, key):
        return self._query(identity, 'SELECT steerarco.evaluation_approve_bundle(%s,%s) AS result', (key, Jsonb(payload)))

    def record_resolution(self, identity, observed):
        return self._query(identity, 'SELECT steerarco.payment_resolution_record(%s) AS result', (Jsonb(observed),))

    def record_case(self, identity, observed):
        validate(observed['body'], 'TrustedCase')
        return self._query(identity, 'SELECT steerarco.trusted_case_record(%s) AS result', (Jsonb(observed),))

    def confirm_intent(self, identity, root_id, case_digest, template_digest, key, revision='1'):
        return self._query(identity, 'SELECT steerarco.intent_confirm(%s,%s) AS result', (key, Jsonb({
            'root_id': root_id, 'expected_revision': revision, 'case_digest': case_digest, 'template_digest': template_digest})))

    def intent(self, identity, root_id):
        return self._query(identity, 'SELECT steerarco.intent_snapshot(%s) AS result', (root_id,))

    def intent_diff(self, identity, root_id, proposed):
        from .obligations import authority_diff
        return authority_diff(proposed, self.intent(identity, root_id))

    def configure_finance(self, identity, limits):
        return self._query(identity, 'SELECT steerarco.financial_configure(%s) AS result', (Jsonb({'limits': limits}),))

    def configure_runtime(self, identity, runtime):
        return self._query(identity, 'SELECT steerarco.evaluation_runtime_configure(%s,%s) AS result',
                           (runtime.adapter_digest, runtime.verifier_digest))

    def prepare(self, identity, root_id, scope_id, context, workflow, key, challenge):
        validate_context(context)
        self.workflow_roles(identity, workflow)
        bundle_id = child_id(root_id, 'exact-bundle-v2')
        try:
            existing = self.snapshot(identity, bundle_id)
        except KernelError as exc:
            if exc.code != 'NOT_FOUND':
                raise
        else:
            body = existing['bundle']['body']
            if body['context'] != context or body['workflow'] != workflow:
                raise ContractError('BUNDLE_ALREADY_PREPARED')
            if any(e['request']['adapter_digest'] != self.runtime.adapter_digest or e['request']['verifier_digest'] != self.runtime.verifier_digest for e in body['effects']):
                raise ContractError('ADAPTER_REPREPARATION_REQUIRED')
            return existing
        payload = self.prepare_payload(identity, root_id, scope_id, context, workflow, challenge)
        return self.command(identity, 'prepare', key, payload)

    def prepare_payload(self, identity, root_id, scope_id, context, workflow, challenge):
        validate_context(context)
        roles = self.workflow_roles(identity, workflow)
        bundle_id = child_id(root_id, 'exact-bundle-v2')
        effects = []
        for role in roles:
            request = prepare_request(root_id, context, role, self.runtime)
            raw = canonical(request)
            ref = self.store.register_bytes(identity['tenant_id'], raw, 'application/json')
            self.store.verify(identity['tenant_id'], ref['blob_id'])
            effects.append({'operation_id': child_id(root_id, 'evaluation-' + role), 'role': role,
                'dimension': 'write_ops' if role == 'refund' else 'send_ops', 'request': request,
                'request_digest': semantic_digest('exact-request', request), 'adapter_digest': self.runtime.adapter_digest,
                'payload_resource_id': ref['blob_id'], 'payload_sha256': hashlib.sha256(raw).hexdigest(),
                'request_bytes': str(len(raw))})
        body = {'schema_version': 'steerarco.exact_bundle/2', 'profile': 'SIMULATOR',
                'context': context, 'workflow': workflow, 'effects': effects}
        validate(body, 'ExactBundle')
        return {'bundle_id': bundle_id, 'root_id': root_id,
            'scope_id': scope_id, 'body': body, 'digest': semantic_digest('exact-bundle', body),
            'challenge_digest': hashlib.sha256(challenge.encode()).hexdigest()}

    def workflow_roles(self, identity, workflow):
        if isinstance(workflow, str) and workflow.startswith('published:'):
            from .workflow_runtime import installed_version
            return installed_version(self, identity, workflow)['compiled']['effect_roles']
        if workflow not in ('refund_only', 'refund_then_notice'):
            raise ContractError('UNSUPPORTED_WORKFLOW')
        return ['refund'] if workflow == 'refund_only' else ['refund', 'notice']

    def approve(self, identity, snapshot, challenge, key):
        return self.command(identity, 'approve', key, {'bundle_id': snapshot['bundle']['bundle_id'],
            'digest': snapshot['bundle']['digest'], 'challenge_digest': hashlib.sha256(challenge.encode()).hexdigest()})

    def admit(self, identity, key, payload, invocation):
        # _query returns only after a positively acknowledged COMMIT. Exceptions
        # (including a lost COMMIT reply) cannot construct or recreate a permit.
        from .workflows import compiler_digest
        from .blocks import REGISTRY_DIGEST
        result = self.command(identity, 'admit', key, {**payload,
            'compiler_digest': compiler_digest(), 'registry_digest': REGISTRY_DIGEST,
            'adapter_digest': self.runtime.adapter_digest, 'verifier_digest': self.runtime.verifier_digest})
        status = result['operation']
        permit = DispatchPermit(invocation, identity['tenant_id'], status['operation_id']) if result['fresh'] is True else None
        return AdmissionResult(status, permit)


class BundleBroker:
    def __init__(self, execution, provider):
        self.execution, self.provider = execution, provider
        self.worker_id = str(uuid4())

    def dispatch(self, identity, bundle_id, role, key=None):
        snap = self.execution.snapshot(identity, bundle_id)
        op = next(o for o in snap['operations'] if o['effect_role'] == role)
        if op['attempt_count'] != '0' or op['state'] != 'RESERVED':
            return self.execution.view(identity, bundle_id)  # scheduling is status-only
        request = op['manifest']['request']
        if (request['adapter_digest'] != self.provider.runtime.adapter_digest
                or request['verifier_digest'] != self.provider.runtime.verifier_digest
                or self.provider.runtime != self.execution.runtime):
            raise ContractError('ADAPTER_REPREPARATION_REQUIRED')
        verifier = pinned_verifier(request['verifier_digest'])
        body = self.execution.store.read(identity['tenant_id'], op['payload_resource_id'])
        verify_request(snap['bundle']['root_id'], snap['bundle']['body']['context'], op['manifest'], body, self.execution.runtime)
        if snap['bundle']['body']['workflow'].startswith('published:'):
            from .workflow_runtime import installed_version
            from .workflow_native import verify_concrete_segment
            version = installed_version(self.execution, identity, snap['bundle']['body']['workflow'])
            payloads = {e['role']: self.execution.store.read(identity['tenant_id'], e['payload_resource_id'])
                        for e in snap['bundle']['body']['effects']}
            verify_concrete_segment(version['program'], snap['workflow_run']['node_id'],
                                    snap['bundle']['body']['context'], snap['bundle'], payloads, snap)
        invocation = object()
        request = {'bundle_id': bundle_id, 'operation_id': op['operation_id'],
            'request_digest': op['request_digest'], 'worker_id': self.worker_id}
        if role == 'notice':
            tokens = [t for t in snap['resume_tokens'] if t['target_operation_id'] == op['operation_id'] and t['consumed_at'] is None]
            if tokens:
                request['resume_token'] = tokens[0]['token_id']
        admission = self.execution.admit(identity, key or str(uuid4()), request, invocation)
        if admission.permit is None:
            return self.execution.view(identity, bundle_id)
        # No transaction is open while the independently counted provider runs.
        admission.permit.consume(invocation, identity['tenant_id'], op['operation_id'])
        result = {'outcome': 'UNKNOWN', 'provider_id': None, 'evidence': {'reason': 'LOST_OR_UNVERIFIED_RESPONSE'}}
        try:
            candidate = self.provider.execute(op['operation_id'], op['manifest']['request'])
            if candidate['outcome'] == 'NO_EFFECT' or verifier.matches(op['manifest']['request'], self.provider.read_record(op['operation_id']), candidate['provider_id']):
                result = candidate
        except Exception:
            pass  # ambiguous transport result; never resubmit
        self.execution.command(identity, 'record', str(uuid4()), {'bundle_id': bundle_id,
            'operation_id': op['operation_id'], 'fence': admission.status['fence'], **result})
        return self.execution.view(identity, bundle_id)

    def observe(self, identity, bundle_id, key=None):
        snap = self.execution.snapshot(identity, bundle_id)
        op = next(o for o in snap['operations'] if o['effect_role'] == 'refund')
        verifier = pinned_verifier(op['manifest']['request']['verifier_digest'])
        key = key or str(uuid4())
        admission = self.execution.command(identity, 'observation_admit', key,
            {'bundle_id': bundle_id, 'operation_id': op['operation_id'], 'verifier_digest': op['manifest']['request']['verifier_digest']})
        if admission['admitted']:
            try:
                observed = verifier.observation(op['manifest']['request'], self.provider.read_record(op['operation_id']))
            except (ConnectionError, TimeoutError):
                observed = None  # the charged read established no new fact
            if observed is not None:
                if op['state'] in ('ATTEMPT_STARTED', 'OUTCOME_UNKNOWN'):
                    # A matched readback resolves the original create attempt.
                    # Absence never grants another call or proves no effect.
                    self.execution.command(identity, 'record', key + '-record', {'bundle_id': bundle_id,
                        'operation_id': op['operation_id'], 'fence': op['fence'], 'outcome': 'DONE',
                        'provider_id': observed['provider_id'], 'evidence': {'reason': 'MATCHED_READBACK',
                            'request_digest': op['request_digest'], 'observation': observed}})
                observation = {**observed, 'operation_id': op['operation_id'],
                    'request_digest': op['request_digest'], 'binding': snap['bundle']['body']['context']}
                self.execution.command(identity, 'observe', key, {'bundle_id': bundle_id, 'observation': observation})
        return self.execution.view(identity, bundle_id)

    def refresh_payment(self, identity, bundle_id, key=None):
        snap = self.execution.snapshot(identity, bundle_id)
        op = next(o for o in snap['operations'] if o['effect_role'] == 'refund')
        pinned_verifier(op['manifest']['request']['verifier_digest'])
        admission = self.execution.recovery(identity, 'payment_refresh_admit', key or str(uuid4()), {
            'bundle_id': bundle_id, 'verifier_digest': op['manifest']['request']['verifier_digest']})
        if admission['admitted']:
            context = snap['bundle']['body']['context']
            observed = self.provider.resolve(context['account'], context['charge'])
            self.execution.record_resolution(identity, observed)
        return self.execution.view(identity, bundle_id)

    def observe_notice(self, identity, bundle_id, key=None):
        snap = self.execution.snapshot(identity, bundle_id)
        op = next((o for o in snap['operations'] if o['effect_role'] == 'notice'), None)
        if op is None:
            raise ContractError('UNSUPPORTED_EFFECT')
        request = op['manifest']['request']
        verifier = pinned_verifier(request['verifier_digest'])
        key = key or str(uuid4())
        admission = self.execution.recovery(identity, 'notice_read_admit', key,
            {'bundle_id': bundle_id, 'verifier_digest': request['verifier_digest']})
        if admission['admitted']:
            try:
                record = self.provider.read_record(op['operation_id'])
            except (ConnectionError, TimeoutError):
                record = None
            if verifier.matches(request, record) and record['state'] == 'ACCEPTED':
                self.execution.recovery(identity, 'notice_record', key, {'bundle_id': bundle_id,
                    'operation_id': op['operation_id'], 'request_digest': op['request_digest'],
                    'provider_id': record['provider_id'], 'verifier_digest': request['verifier_digest'],
                    'evidence': {'state': 'ACCEPTED', 'sequence': record['sequence'],
                                 'request_digest': op['request_digest'], 'reason': 'PINNED_MATCHED_READBACK'}})
        return self.execution.view(identity, bundle_id)


def new_challenge():
    return secrets.token_urlsafe(32)
