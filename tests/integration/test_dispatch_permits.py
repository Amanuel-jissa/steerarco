"""C3: real SQL admission, local invocation rights and independent effect counts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from uuid import uuid4
import json
import os
import signal
import subprocess
import sys

import psycopg
import pytest

from steerarco.connected_execution import ConnectedBroker, ConnectedExecution
from steerarco.contracts import ContractError
from steerarco.database import Database, KernelError
from tests.integration.test_connected_execution import prepare, approve, execute
from tests.integration.test_recovery import env, ledger, rows, sqlrun


def ready(env):
    app, human, agent, service, root, scope, provider, connection, broker = prepare(env)
    approve(app, human, root)
    app.connected_dispatch = lambda *_: None
    execute(app, agent, root)
    operation = app.snapshot(human, root)['operations'][0]
    assert operation['state'] == 'DISPATCH_COMMITTED'
    return app, human, service, root, scope, provider, broker, operation


def payload(broker, operation):
    return {'operation_id': operation['operation_id'], 'worker_id': broker.worker_id,
            'expected_fence': operation['fence']}


def test_cached_attempt_receipt_is_current_status_with_no_new_permit(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    key, invocation = str(uuid4()), object()
    admitted = broker.execution.admit(s, key, payload(broker, op), invocation)
    assert admitted.permit is not None and admitted.status['state'] == 'ATTEMPT_STARTED'
    original_charges = ledger(env, scope, 'attempt_calls')['spent']
    replay = broker.execution.admit(s, key, payload(broker, op), object())
    assert replay.permit is None and replay.status['state'] == 'ATTEMPT_STARTED'
    assert ledger(env, scope, 'attempt_calls')['spent'] == original_charges
    assert len(app.snapshot(h, root)['attempts']) == 1 and provider.effects == []
    # A saved command response contains status only, never a serializable permit.
    receipt = rows(env, "SELECT response_reference FROM steerarco.command_dedup WHERE tenant_id=%s AND route='connected.attempt' AND command_key=%s", (h['tenant_id'], key))[0]['response_reference']
    assert 'permit' not in receipt and 'fresh' not in receipt
    broker.execution.command(s, 'finish', str(uuid4()), {
        'operation_id': op['operation_id'], 'attempt_number': admitted.status['attempt_count'],
        'fence': admitted.status['fence'], 'outcome': 'UNKNOWN', 'evidence': {'test': 'not_sent_but_unprovable'}})
    latest = broker.execution.admit(s, key, payload(broker, op), object())
    assert latest.permit is None and latest.status['state'] == 'OUTCOME_UNKNOWN'


def test_two_connections_replay_same_command_only_one_gets_local_permit(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    key, request, barrier = str(uuid4()), payload(broker, op), Barrier(2)
    def admit(_):
        execution = ConnectedExecution(Database(broker.db.dsn), broker.execution.store)
        barrier.wait(timeout=10)
        return execution.admit(s, key, request, object())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(admit, range(2)))
    assert sum(result.permit is not None for result in results) == 1
    assert len(app.snapshot(h, root)['attempts']) == 1
    assert ledger(env, scope, 'attempt_calls')['spent'] == 2
    assert provider.effects == []


def test_permit_is_bound_to_live_invocation_and_consumable_once(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    invocation = object()
    admission = broker.execution.admit(s, str(uuid4()), payload(broker, op), invocation)
    with pytest.raises(ContractError, match='DISPATCH_PERMIT_MISMATCH'):
        admission.permit.consume(object(), h['tenant_id'], op['operation_id'])
    with pytest.raises(ContractError, match='DISPATCH_PERMIT_MISMATCH'):
        admission.permit.consume(invocation, h['tenant_id'], str(uuid4()))
    admission.permit.consume(invocation, h['tenant_id'], op['operation_id'])
    with pytest.raises(ContractError, match='DISPATCH_PERMIT_CONSUMED'):
        admission.permit.consume(invocation, h['tenant_id'], op['operation_id'])
    assert provider.effects == []


@pytest.mark.parametrize('committed', [False, True])
def test_commit_reply_failure_never_reaches_credentials_or_transport(env, monkeypatch, committed):
    app, h, s, root, scope, provider, broker, op = ready(env)
    original_connection = broker.db.connection
    original_admit = broker.execution.admit
    saved = {}
    @contextmanager
    def failed_reply(*args):
        with original_connection(*args) as conn:
            yield conn
            if not committed:
                raise psycopg.OperationalError('synthetic disconnect before commit')
        # The real database transaction committed. Drop its reply to the caller.
        raise psycopg.OperationalError('synthetic lost commit acknowledgment')
    def admit(identity, key, request, invocation):
        saved.update(key=key, request=request)
        with monkeypatch.context() as patch:
            patch.setattr(broker.db, 'connection', failed_reply)
            return original_admit(identity, key, request, invocation)
    monkeypatch.setattr(broker.execution, 'admit', admit)
    def forbidden(*args, **kwargs):
        pytest.fail('No credential or provider call is allowed after an uncertain commit')
    monkeypatch.setattr(broker.connections, 'dispatch', forbidden)
    with pytest.raises(psycopg.OperationalError):
        broker.dispatch(s, op['operation_id'])
    snap = app.snapshot(h, root)
    assert provider.effects == [] and len(snap['attempts']) == int(committed)
    assert ledger(env, scope, 'write_ops')['held'] == 1
    if committed:
        replay = original_admit(s, saved['key'], saved['request'], object())
        assert replay.permit is None and replay.status['state'] == 'ATTEMPT_STARTED'
        with pytest.raises(KernelError, match='OUTCOME_UNKNOWN'):
            original_admit(s, str(uuid4()), saved['request'], object())
        sqlrun(env, "UPDATE steerarco.operations SET lease_expires_at=clock_timestamp()-interval '10 minutes' WHERE operation_id=%s", (op['operation_id'],))
        assert broker.recover_expired(s) == [op['operation_id']]
        assert app.snapshot(h, root)['operations'][0]['state'] == 'OUTCOME_UNKNOWN'
        assert ledger(env, scope, 'write_ops')['held'] == 1
    else:
        # A rolled-back transaction consumed no database right. Only a new,
        # definitely committed admission may now produce a local permit.
        fresh = original_admit(s, saved['key'], saved['request'], object())
        assert fresh.permit is not None and len(app.snapshot(h, root)['attempts']) == 1


def test_broker_checks_permit_even_when_replayed_status_says_started(env, monkeypatch):
    app, h, s, root, scope, provider, broker, op = ready(env)
    original_admit = broker.execution.admit
    def replay_only(identity, key, request, invocation):
        original_admit(identity, key, request, invocation)  # Original permit is lost.
        return original_admit(identity, key, request, invocation)
    monkeypatch.setattr(broker.execution, 'admit', replay_only)
    result = broker.dispatch(s, op['operation_id'])
    assert result['state'] == 'ATTEMPT_STARTED'
    assert provider.effects == [] and len(app.snapshot(h, root)['attempts']) == 1
    assert ledger(env, scope, 'write_ops')['held'] == 1


def test_successful_broker_dispatch_has_one_effect_and_one_attempt(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    assert broker.dispatch(s, op['operation_id'])['state'] == 'SUCCEEDED'
    rebuilt = ConnectedBroker(Database(broker.db.dsn), broker.execution.store, broker.connections)
    assert rebuilt.dispatch(s, op['operation_id'])['state'] == 'SUCCEEDED'
    assert len(provider.effects) == 1 and len(app.snapshot(h, root)['attempts']) == 1


def test_api_login_cannot_get_permit_even_with_service_principal(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        ConnectedExecution(env['api'], app.store).admit(s, str(uuid4()), payload(broker, op), object())
    assert provider.effects == [] and app.snapshot(h, root)['attempts'] == []


def test_changed_replay_payload_conflicts_and_other_tenant_cannot_retrieve(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    key, request = str(uuid4()), payload(broker, op)
    broker.execution.admit(s, key, request, object())
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        broker.execution.admit(s, key, {**request, 'worker_id': str(uuid4())}, object())
    other = {**s, 'tenant_id': str(uuid4())}
    with pytest.raises(KernelError, match='NOT_FOUND'):
        broker.execution.admit(other, key, request, object())
    assert provider.effects == [] and len(app.snapshot(h, root)['attempts']) == 1


def test_legacy_command_response_cannot_be_promoted_into_permit(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    key, request = str(uuid4()), payload(broker, op)
    status = broker.execution.command(s, 'attempt', key, request)
    assert status['state'] == 'ATTEMPT_STARTED'
    assert broker.execution.admit(s, key, request, object()).permit is None
    with pytest.raises(ContractError, match='DISPATCH_PERMIT_REQUIRED'):
        broker.connections.dispatch(s, op['manifest']['connection_id'], op['manifest']['action'],
                                    op['manifest']['arguments'], op['operation_id'], '1')
    assert provider.effects == [] and len(app.snapshot(h, root)['attempts']) == 1


def test_old_sql_entry_is_not_executable_by_runtime_broker(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    with broker.db.connection(s['tenant_id'], s['principal_id']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT steerarco.connected_execution_command_pre_permits('attempt','bypass','{}')")
    assert provider.effects == [] and app.snapshot(h, root)['attempts'] == []


def test_worker_killed_after_admission_leaves_consumed_right_and_unknown(env):
    app, h, s, root, scope, provider, broker, op = ready(env)
    key, request = str(uuid4()), payload(broker, op)
    program = '''
import json, os, signal
from steerarco.connected_execution import ConnectedExecution
identity, key, payload = json.loads(os.environ['C3_ADMISSION_INPUT'])
admission = ConnectedExecution(os.environ['C3_BROKER_DSN'], None).admit(identity, key, payload, object())
assert admission.permit is not None
os.kill(os.getpid(), signal.SIGKILL)
'''
    result = subprocess.run([sys.executable, '-c', program], capture_output=True, text=True,
        env={**os.environ, 'C3_ADMISSION_INPUT': json.dumps([s, key, request]), 'C3_BROKER_DSN': broker.db.dsn},
        timeout=20)
    assert result.returncode == -signal.SIGKILL, result.stderr
    rebuilt = ConnectedBroker(Database(broker.db.dsn), broker.execution.store, broker.connections)
    replay = rebuilt.execution.admit(s, key, request, object())
    assert replay.permit is None and replay.status['state'] == 'ATTEMPT_STARTED'
    with pytest.raises(ContractError, match='OUTCOME_UNKNOWN'):
        rebuilt.dispatch(s, op['operation_id'])
    sqlrun(env, "UPDATE steerarco.operations SET lease_expires_at=clock_timestamp()-interval '10 minutes' WHERE operation_id=%s", (op['operation_id'],))
    assert rebuilt.recover_expired(s) == [op['operation_id']]
    assert app.snapshot(h, root)['operations'][0]['state'] == 'OUTCOME_UNKNOWN'
    assert provider.effects == [] and len(app.snapshot(h, root)['attempts']) == 1
    assert ledger(env, scope, 'write_ops')['held'] == 1


def test_no_effect_does_not_replenish_consumed_invocation(env, monkeypatch):
    app, h, s, root, scope, provider, broker, op = ready(env)
    def refuse(*args, **kwargs):
        raise ContractError('CREDENTIAL_UNAVAILABLE')
    monkeypatch.setattr(broker.connections, 'credentials', refuse)
    assert broker.dispatch(s, op['operation_id'])['state'] == 'FAILED_NO_EFFECT'
    with pytest.raises(KernelError, match='OUTCOME_UNKNOWN'):
        broker.execution.admit(s, str(uuid4()), payload(broker, op), object())
    assert len(app.snapshot(h, root)['attempts']) == 1 and provider.effects == []
    assert ledger(env, scope, 'write_ops')['held'] == 0
