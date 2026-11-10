"""Connected actions reuse immutable IR, operation IDs, reviews and kernel ledger.

Only the separately configured SERVICE broker can acquire attempts and invoke
providers. Provider credentials never enter this package's request/IR/envelope.
Unknown commitment is held durably and is never blindly retried.
"""
from __future__ import annotations
import hashlib
import threading
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
from .contracts import ContractError, canonical, semantic_digest, strict_loads, uint63, validate_record
from .database import Database, KernelError, wire
from .dispatch_permit import AdmissionResult, DispatchPermit
from .domains import issue_triage, resolve
from .domains.common import child_id
from .tool_gateway import compile_segment, require_compiled_equivalence


def request_commitment(manifest, payload):
    return semantic_digest('connected-request', {'connection_id': manifest['connection_id'],
        'connection_revision': manifest['connection_revision'], 'action': manifest['action'],
        'body_sha256': hashlib.sha256(payload).hexdigest(),
        'provider_request_digest': semantic_digest('provider-request', manifest['provider_request'])})


def validate_operation(operation, contract, approvals, payload, now, *, concrete=True):
    """Trusted persisted records only; this check cannot grant a SQL attempt."""
    from datetime import datetime
    binding = validate_record(operation['binding'], 'OperationBinding')
    if semantic_digest('operation-binding', binding) != operation['binding_digest']:
        raise ContractError('OPERATION_HASH_MISMATCH')
    manifest = operation['manifest']
    if manifest.get('schema_version') != 'steerarco.connected_action/1':
        raise ContractError('UNREGISTERED_CONNECTED_MANIFEST')
    from .services.adapters import adapter_for
    service = 'google_calendar' if manifest['action'].startswith('google_calendar.') else manifest['action'].split('.')[0]
    prepared = adapter_for(service).prepare_request(manifest['action'], manifest['arguments'], operation['operation_id']).to_dict()
    if manifest.get('provider_request') != prepared:
        raise ContractError('PROVIDER_REQUEST_BINDING_MISMATCH')
    if canonical(manifest['arguments']) != payload or hashlib.sha256(payload).hexdigest() != binding['payload']['sha256'] or len(payload) != uint63(binding['payload']['byte_length']):
        raise ContractError('REVIEW_DISPATCH_BYTES_MISMATCH')
    if semantic_digest('connected-manifest', manifest) != binding['manifest_digest'] or request_commitment(manifest, payload) != binding['request_digest']:
        raise ContractError('REQUEST_DIGEST_MISMATCH')
    for name in ('tenant_id', 'root_id', 'scope_id', 'operation_id', 'node_id', 'contract_revision', 'plan_revision', 'policy_epoch', 'request_digest', 'adapter_config_digest', 'provider_key'):
        if str(operation[name]) != binding[name]: raise ContractError('BINDING_COLUMN_MISMATCH')
    if binding['tenant_id'] != contract['tenant_id'] or binding['root_id'] != contract['root_id'] or manifest['tenant_id'] != contract['tenant_id'] or manifest['root_id'] != contract['root_id']:
        raise ContractError('TENANT_ROOT_MISMATCH')
    if binding['mode'] != 'FORWARD' or binding['generation'] != '1' or binding['effect_slot'] != operation['slot_name'] or binding['action'] != operation['plan']['action']['action']:
        raise ContractError('OPERATION_PLAN_MISMATCH')
    node = operation['plan']['ir']['nodes'][0]
    if node['node_id'] != binding['node_id'] or node['effect_slot'] != binding['effect_slot'] or node['bindings']['operation']['object_id'] != binding['operation_id']:
        raise ContractError('OPERATION_PLAN_MISMATCH')
    approved = [a for a in approvals if a['operation_id'] == operation['operation_id'] and a['decision'] == 'APPROVE']
    if concrete:
        current = datetime.fromisoformat(now.replace('Z', '+00:00'))
        if len(approved) != 1 or approved[0]['binding_digest'] != operation['binding_digest'] or str(approved[0]['policy_epoch']) != binding['policy_epoch']:
            raise ContractError('APPROVAL_BINDING_MISMATCH')
        if current >= datetime.fromisoformat(approved[0]['retry_until'].replace('Z', '+00:00')) or current >= datetime.fromisoformat(contract['deadline'].replace('Z', '+00:00')):
            raise ContractError('APPROVAL_EXPIRED')
    implementation = resolve(operation['plan']['domain']['name'])
    native = implementation.validate_execution(operation['plan'], contract, manifest, approved=concrete, request_bytes=str(len(payload)))
    opid = operation['operation_id']
    action = operation['plan']['action']
    dimension = 'send_ops' if manifest['action'] == 'gmail.messages.send' else 'write_ops' if manifest['action'].endswith(('.create', '.update')) else 'read_calls'
    costs = {dimension: '1', 'attempt_calls': prepared['request_count'], 'app_egress_bytes': prepared['app_egress_bytes_ceiling']}
    if dimension != 'read_calls': costs['read_calls'] = prepared['read_count']
    compiled, result = compile_segment(implementation, operation['plan'], contract, {'work': opid}, [[manifest['action'], ['work']]], concrete=concrete,
        facts={('exact_approval_valid', (('operation', opid),)): 'TRUE'} if concrete else {},
        quantities={'connected.action_quantities': lambda n, a: costs},
        footprints={'connected.resource_footprint': lambda n, a: [{'tenant_id': contract['tenant_id'], 'client_id': contract['client_id'], 'fields': contract['scope']['source_fields'], 'channel': service}]})
    require_compiled_equivalence(compiled, operation['plan']['ir'], implementation.actions())
    if not native.valid or not result.valid: raise ContractError('INVALID_PLAN')
    return native.to_dict()


class ConnectedExecution:
    def __init__(self, database, store):
        self.db = database if isinstance(database, Database) else Database(database)
        self.store = store

    def command(self, identity, route, key, payload):
        try:
            with self.db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                return wire(conn.execute('SELECT steerarco.connected_execution_command(%s,%s,%s) AS result', (route, key, Jsonb(payload))).fetchone()['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation, psycopg.errors.NotNullViolation, psycopg.errors.NumericValueOutOfRange) as exc:
            raise KernelError('INVALID_SCHEMA') from exc
        except psycopg.errors.InsufficientPrivilege as exc: raise KernelError('POLICY_DENIED') from exc

    def admit(self, identity, key, payload, invocation):
        """Final broker admission. A COMMIT exception cannot yield a permit.

        There is deliberately no retry here. If COMMIT succeeded but its reply
        was lost, a later lookup returns status without reconstructing a permit.
        """
        try:
            with self.db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                result = wire(conn.execute(
                    'SELECT steerarco.connected_attempt_admission(%s,%s) AS result',
                    (key, Jsonb(payload))).fetchone()['result'])
            # Exiting connection() must complete successfully before this line.
            # The result of SELECT alone does not prove durable admission.
            status = result['operation']
            permit = (DispatchPermit(invocation, identity['tenant_id'], status['operation_id'])
                      if result['fresh'] is True else None)
            return AdmissionResult(status, permit)
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation,
                psycopg.errors.NotNullViolation, psycopg.errors.NumericValueOutOfRange) as exc:
            raise KernelError('INVALID_SCHEMA') from exc
        except psycopg.errors.InsufficientPrivilege as exc:
            raise KernelError('POLICY_DENIED') from exc

    def prepare(self, identity, root, scope, contract, payload, intents, connections, policy_binding, policy_proposals, nonce, key, *, implementation=issue_triage):
        requests = []
        for n, item in enumerate(implementation.validate_intents(intents, payload)):
            operation = child_id(root, 'connected-'+str(n))
            metadata = connections.preflight(identity, payload['connection_id'], item['action'], item['arguments'], expected_revision=payload['connection_revision'])
            prepared = connections.adapter(metadata['service']).prepare_request(item['action'], item['arguments'], operation).to_dict()
            manifest = {'schema_version': 'steerarco.connected_action/1', 'tenant_id': identity['tenant_id'], 'root_id': root,
                'connection_id': payload['connection_id'], 'connection_revision': payload['connection_revision'], 'action': item['action'],
                'arguments': item['arguments'], 'provider_request': prepared, 'policy_binding': policy_binding, 'scope_proposal': policy_proposals[n], 'index': str(n), 'action_count': str(len(intents))}
            body = canonical(item['arguments'])
            ref = self.store.register_bytes(identity['tenant_id'], body, 'application/json')
            self.store.verify(identity['tenant_id'], ref['blob_id'])
            operation, review = child_id(root, 'connected-'+str(n)), child_id(root, 'connected-review-'+str(n))
            package = implementation.execution_package(identity['tenant_id'], root, contract, manifest, operation, n, policy_binding['policy_epoch'])
            binding = {'mode': 'FORWARD', 'reconciles_operation_id': None, 'tenant_id': identity['tenant_id'], 'root_id': root, 'scope_id': scope,
                'operation_id': operation, 'effect_slot': 'connected-'+str(n), 'generation': '1', 'node_id': package['ir']['nodes'][0]['node_id'],
                'action': package['action']['action'], 'contract_revision': contract['revision'], 'plan_revision': '1', 'policy_epoch': policy_binding['policy_epoch'],
                'manifest_digest': semantic_digest('connected-manifest', manifest), 'request_digest': request_commitment(manifest, body),
                'payload': ref, 'adapter_config_digest': metadata['config_digest'], 'provider_key': f'sa1-{identity["tenant_id"]}-{operation}'}
            digest = semantic_digest('operation-binding', binding)
            validation = implementation.validate_execution(package, contract, manifest, request_bytes=str(len(body))).to_dict()
            requests.append({'operation_id': operation, 'node_id': binding['node_id'], 'slot_name': binding['effect_slot'],
                'contract_revision': binding['contract_revision'], 'plan_revision': '1', 'policy_epoch': binding['policy_epoch'],
                'action_digest': binding['action']['digest'], 'request_digest': binding['request_digest'], 'binding_digest': digest,
                'payload_resource_id': ref['blob_id'], 'adapter_config_digest': binding['adapter_config_digest'], 'provider_key': binding['provider_key'],
                'retry_until': contract['deadline'], 'request_bytes': str(len(body)), 'binding': binding, 'manifest': manifest, 'plan': package,
                'review_id': review, 'nonce_digest': hashlib.sha256(nonce('connected-review', review, digest).encode()).hexdigest(),
                'validation_report': validation, 'adapter_digest': package['action']['adapter']['digest']})
        return self.command(identity, 'prepare', key, {'root_id': root, 'scope_id': scope, 'actions': requests})


class ConnectedBroker:
    """Restricted server process; constructor takes its independent broker DSN."""
    # Attempt leases last 15 s; an update can legitimately spend up to three
    # 15 s provider requests. Only leases expired well beyond that are orphaned.
    LEASE_RECOVERY_GRACE_SECONDS = 120

    def __init__(self, database, store, connections, *, scope_rules=None):
        self.execution = ConnectedExecution(database, store)
        self.db = self.execution.db
        self.connections, self.rules = connections, scope_rules
        self.worker_id = str(uuid4())
        self._inflight, self._inflight_lock = set(), threading.Lock()

    def recover_expired(self, identity, grace_seconds=None):
        """Mark orphaned connected attempts OUTCOME_UNKNOWN; never resend.

        A broker crash (or a failed finish) between attempt admission and its
        receipt left the operation ATTEMPT_STARTED forever: the live composition
        had no lease sweeper, and the operator reconciliation tool only accepts
        OUTCOME_UNKNOWN. The kernel 'recover' route already performs exactly the
        conservative transition (fence bump, holds kept, UNCERTAIN_EFFECT flag);
        this loop invokes it. A late trusted receipt still settles the attempt.
        """
        if identity.get('kind') != 'SERVICE': raise ContractError('TRUSTED_BROKER_REQUIRED')
        grace = self.LEASE_RECOVERY_GRACE_SECONDS if grace_seconds is None else grace_seconds
        recovered = []
        for row in self.db.read_index(identity['tenant_id'], identity['principal_id'], 'expired_connected_leases', str(grace)):
            with self._inflight_lock:
                if row['operation_id'] in self._inflight: continue
            try:
                result = self.execution.command(identity, 'recover', 'lease-recover-'+row['operation_id']+'-'+str(row['fence']),
                                                {'operation_id': row['operation_id']})
            except (KernelError, ContractError):
                continue  # A concurrent finish/recover won; nothing is resent.
            if result.get('state') == 'OUTCOME_UNKNOWN': recovered.append(row['operation_id'])
        return recovered

    def sweep_forever(self, identities, interval=15.0, stop=None):
        """Background lease sweeper for the long-running broker process."""
        import time
        while stop is None or not stop.is_set():
            for identity in identities:
                try:
                    recovered = self.recover_expired(identity)
                    if recovered:
                        print('connected lease recovery: '+str(len(recovered))+' operation(s) marked OUTCOME_UNKNOWN', flush=True)
                except Exception as exc:
                    # Never log DSNs, provider data or exception text.
                    print('connected lease recovery blocked: '+type(exc).__name__, flush=True)
            if stop is not None:
                stop.wait(interval)
            else:
                time.sleep(interval)

    def dispatch(self, identity, operation_id):
        with self._inflight_lock:
            self._inflight.add(operation_id)
        try:
            return self._dispatch(identity, operation_id)
        finally:
            with self._inflight_lock:
                self._inflight.discard(operation_id)

    def _dispatch(self, identity, operation_id):
        if identity.get('kind') != 'SERVICE': raise ContractError('TRUSTED_BROKER_REQUIRED')
        rows = self.db.read_index(identity['tenant_id'], identity['principal_id'], 'operation', operation_id)
        if not rows: raise ContractError('NOT_FOUND')
        snap = self.db.snapshot(identity['tenant_id'], identity['principal_id'], rows[0]['root_id'])
        op = next(o for o in snap['operations'] if o['operation_id'] == operation_id)
        if op['state'] in ('SUCCEEDED', 'FAILED_NO_EFFECT'): return op
        if op['state'] != 'DISPATCH_COMMITTED': raise ContractError('OUTCOME_UNKNOWN' if op['state'] in ('ATTEMPT_STARTED', 'OUTCOME_UNKNOWN') else 'INVALID_TRANSITION')
        root = next(r for r in snap['roots'] if r['root_id'] == op['root_id'])
        body = self.execution.store.read(identity['tenant_id'], op['payload_resource_id'])
        validate_operation(op, root['contract'], snap['approvals'], body, snap['server_time'])
        manifest = op['manifest']
        if self.rules is not None:
            self.rules.check(identity, manifest['scope_proposal'], root_id=op['root_id'], binding=manifest['policy_binding'], require_approval=False)
        self.connections.preflight(identity, manifest['connection_id'], manifest['action'], manifest['arguments'], expected_revision=manifest['connection_revision'])
        invocation = object()
        admission = self.execution.admit(identity, str(uuid4()),
            {'operation_id': operation_id, 'worker_id': self.worker_id, 'expected_fence': str(op['fence'])}, invocation)
        if admission.permit is None:
            return admission.status
        attempt = admission.status
        # Admission and accounting commit before obtaining credentials or HTTP.
        state, evidence, provider = 'UNKNOWN', {'reason': 'UNVERIFIED_OR_LOST_RESPONSE', 'request_digest': op['request_digest']}, None
        try:
            outcome = self.connections.dispatch(identity, manifest['connection_id'], manifest['action'], strict_loads(body), operation_id,
                expected_revision=manifest['connection_revision'], permit=admission.permit, invocation=invocation)
            provider = outcome.provider_id
            if outcome.state in ('VERIFIED', 'NO_EFFECT'):
                state = 'ACCEPTED' if outcome.state == 'VERIFIED' else 'NO_EFFECT'
            evidence = wire({'request_digest': op['request_digest'], 'provider_outcome': outcome.state, 'verified': outcome.evidence, 'provider_receipt': outcome.receipt})
        except Exception as exc:
            # Fail closed after admission; never include credentials/error text.
            evidence['reason'] = getattr(exc, 'code', 'UNVERIFIED_OR_LOST_RESPONSE')
        return self.execution.command(identity, 'finish', str(uuid4()), {'operation_id': operation_id, 'attempt_number': str(attempt['attempt_count']), 'fence': str(attempt['fence']), 'outcome': state, 'evidence': evidence, 'provider_message_id': provider})

    def reconcile(self, identity, operation_id, key):
        if identity.get('kind') != 'SERVICE': raise ContractError('TRUSTED_BROKER_REQUIRED')
        rows = self.db.read_index(identity['tenant_id'], identity['principal_id'], 'operation', operation_id)
        if not rows: raise ContractError('NOT_FOUND')
        snap = self.db.snapshot(identity['tenant_id'], identity['principal_id'], rows[0]['root_id'])
        op = next(o for o in snap['operations'] if o['operation_id'] == operation_id)
        if op['state'] not in ('ATTEMPT_STARTED', 'OUTCOME_UNKNOWN'): raise ContractError('RECONCILIATION_DENIED')
        receipt = self.execution.command(identity, 'reconcile_read', key, {'operation_id': operation_id})
        if not receipt.get('admitted'): return op
        m = op['manifest']
        outcome = self.connections.reconcile(identity, m['connection_id'], m['action'], m['arguments'], operation_id, m['connection_revision'])
        if outcome.state != 'VERIFIED': return op
        attempt = next(a for a in snap['attempts'] if a['operation_id'] == operation_id and int(a['number']) == int(op['attempt_count']))
        return self.execution.command(identity, 'finish', 'reconcile-finish-'+key,
            {'operation_id': operation_id, 'attempt_number': str(attempt['number']), 'fence': str(attempt['fence']),
             'outcome': 'ACCEPTED', 'evidence': wire({'request_digest': op['request_digest'], 'verified': outcome.evidence, 'reconciliation': True}), 'provider_message_id': outcome.provider_id})


def main():
    """A protected local endpoint, separate broker DSN and server credentials."""
    import argparse
    import hmac
    import json
    import os
    from types import SimpleNamespace
    from http.server import ThreadingHTTPServer
    from .broker import JSONHandler
    from .services.connections import ServiceConnections
    from .scope_rules import ScopeRules
    parser = argparse.ArgumentParser(description='Governed connected-service broker')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8098)
    args = parser.parse_args()
    if os.environ.get('STEERARCO_MODE') != 'live-tenant':
        raise SystemExit('Connected broker requires STEERARCO_MODE=live-tenant')
    token = os.environ['STEERARCO_CONNECTED_BROKER_TOKEN']
    if len(token) < 32: raise SystemExit('Broker token must contain at least 32 characters')
    # Only protected deployment config names SERVICE actors; callers cannot.
    actors = strict_loads(os.environ['STEERARCO_CONNECTED_SERVICE_ACTORS'])
    from uuid import UUID
    for tenant, principal in actors.items(): UUID(tenant); UUID(principal)
    database = Database(os.environ['STEERARCO_CONNECTED_BROKER_DSN'])
    database.startup_check()
    from .storage import HTTPStore
    app = SimpleNamespace(db=database, mode='live-tenant')
    app.services = ServiceConnections(app)
    app.scope_rules = ScopeRules(app)
    broker = ConnectedBroker(database, HTTPStore(), app.services, scope_rules=app.scope_rules)
    service_identities = [{'tenant_id': tenant, 'principal_id': principal, 'kind': 'SERVICE'}
                          for tenant, principal in actors.items()]
    threading.Thread(target=broker.sweep_forever, args=(service_identities,), daemon=True,
                     name='connected-lease-recovery').start()
    class Handler(JSONHandler):
        def do_GET(self):
            if self.path == '/health': return self.respond(200, {'status': 'ok', 'execution': 'kernel-governed'})
            self.respond(404, {'code': 'NOT_FOUND'})
        def do_POST(self):
            if self.path not in ('/dispatch', '/reconcile'): return self.respond(404, {'code': 'NOT_FOUND'})
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer '+token):
                return self.respond(403, {'code': 'FORBIDDEN'})
            try:
                p = strict_loads(self.read_body())
                expected = {'tenant_id', 'operation_id'} if self.path == '/dispatch' else {'tenant_id', 'operation_id', 'command_key'}
                if set(p) != expected or p['tenant_id'] not in actors:
                    raise ContractError('INVALID_SCHEMA')
                identity = {'tenant_id': p['tenant_id'], 'principal_id': actors[p['tenant_id']], 'kind': 'SERVICE'}
                if self.path == '/dispatch': result = broker.dispatch(identity, str(UUID(p['operation_id'])))
                else: result = broker.reconcile(identity, str(UUID(p['operation_id'])), p['command_key'])
                self.respond(200, {'operation_id': result['operation_id'], 'state': result['state']})
            except (KernelError, ContractError) as exc: self.respond(409, {'code': exc.code})
            except Exception: self.respond(409, {'code': 'CONNECTED_DISPATCH_UNAVAILABLE'})
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == '__main__': main()
