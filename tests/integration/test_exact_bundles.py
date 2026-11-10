"""C1, real PostgreSQL service roles + independent durable provider simulator."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError, semantic_digest
from steerarco.database import Database, KernelError
from steerarco.domains.common import now_plus
from steerarco.evaluation.bundles import Bundles, BundleBroker, new_challenge
from steerarco.evaluation.simulator import Simulator
from steerarco.evaluation.obligations import template_digest
from tests.integration.test_recovery import env, ledger, rows, sqlrun


def setup(env, tmp_path, *, workflow='refund_then_notice', send_cap='1', context_updates=None,
          financial_cap='100000', liability_ceiling='100000', delegated=False):
    tenant, human, service, root, scope = [str(uuid4()) for _ in range(5)]
    context = {'case_id': 'case-' + root, 'eligibility_revision': '1', 'account': 'sim-account',
        'environment': 'simulator', 'charge': 'charge-' + root, 'policy_slot': 'customer-refund',
        'amount_minor': '5000', 'currency': 'USD', 'contact': 'customer@example.invalid',
        'contact_revision': '1', 'notification_account': 'sim-mail-account'}
    context.update(context_updates or {})
    c = {'schema_version': 'steerarco.evaluation_contract/2', 'tenant_id': tenant,
        'root_id': root, 'owner_id': human, 'client_id': str(uuid4()), 'deadline': now_plus(3600),
        'scope': {'evaluation_binding': context}, 'evaluation': {'binding': context, 'financial_window': 'window-1'},
        'limits': {'max_nodes': '128', 'max_depth': '4', 'max_leaves': '16'}, 'budgets': {'write_ops': '2', 'read_calls': '10',
            'attempt_calls': '12', 'app_egress_bytes': '20000', 'send_ops': send_cap}}
    with psycopg.connect(env['owner']) as conn:
        conn.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)', (tenant,))
        conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,now())',
                     (tenant, Jsonb({'evaluation': True, 'evaluation_policy_slots': ['customer-refund']}), 'a' * 64))
        for principal, kind, role in ((human, 'HUMAN', 'owner'), (service, 'SERVICE', 'service')):
            conn.execute('INSERT INTO steerarco.memberships VALUES(%s,%s,%s,%s,%s,1,NULL)',
                (tenant, principal, kind, role, Jsonb({'evaluation': True, 'client_ids': [c['client_id']]})))
        for dimension in c['budgets']:
            conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,1000000)', (tenant, dimension))
    if 'bundle_broker_dsn' not in env:
        login, password = 'bundle_broker_' + uuid4().hex[:12], uuid4().hex
        with psycopg.connect(env['owner'], autocommit=True) as conn:
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login), sql.Literal(password)))
            conn.execute(sql.SQL('GRANT steerarco_broker TO {}').format(sql.Identifier(login)))
        env['bundle_broker_dsn'] = make_conninfo(**{**conninfo_to_dict(env['owner']), 'user': login, 'password': password})
    h = {'tenant_id': tenant, 'principal_id': human, 'kind': 'HUMAN'}
    s = {'tenant_id': tenant, 'principal_id': service, 'kind': 'SERVICE'}
    env['db'].command(tenant, human, 'draft', str(uuid4()), {'root_id': root, 'scope_id': scope,
        'contract': c, 'contract_digest': semantic_digest('task', c), 'budgets': c['budgets'], 'deadline': c['deadline']})
    env['db'].command(tenant, human, 'confirm', str(uuid4()), {'root_id': root, 'expected_revision': '1',
        'contract_digest': semantic_digest('task', c), 'challenge_digest': 'a' * 64})
    root_scope = scope
    if delegated:
        scope = str(uuid4())
        env['db'].command(tenant, human, 'delegate', str(uuid4()), {'root_id': root, 'scope_id': scope,
            'parent_scope_id': root_scope, 'principal_id': human, 'scope': c['scope'], 'budgets': c['budgets']})
    api = Bundles(env['db'], env['store'])
    api.configure_runtime(h, api.runtime)
    api._query(h, 'SELECT steerarco.authority_control(%s,%s,%s) AS result', ('workflow_role', str(uuid4()),
        Jsonb({'principal_id': human, 'capability': 'job_approver'})))
    execution = Bundles(env['bundle_broker_dsn'], env['store'])
    provider = Simulator(tmp_path / ('provider-' + root + '.sqlite'))
    provider.seed_payment(context['account'], context['charge'], currency=context['currency'])
    execution.record_resolution(s, provider.resolve(context['account'], context['charge']))
    provider.seed_case(context, workflow)
    case = execution.record_case(s, provider.inspect_case(context['case_id'], context['eligibility_revision']))
    api.confirm_intent(h, root, case['digest'], template_digest(workflow), str(uuid4()))
    start, end = now_plus(-3600), now_plus(3600)
    dimensions = {'tenant', 'account:simulator:sim-account', 'scope:' + scope, 'scope:' + root_scope}
    api.configure_finance(h, [{'dimension_key': dimension, 'currency': context['currency'], 'window_id': 'window-1',
        'approved': financial_cap, 'liability_ceiling': liability_ceiling, 'starts_at': start, 'ends_at': end,
        'timezone': 'UTC', 'recurrence': 'FIXED'} for dimension in sorted(dimensions)])
    broker = BundleBroker(execution, provider)
    challenge = new_challenge()
    snapshot = execution.prepare(s, root, scope, context, workflow, str(uuid4()), challenge)
    return SimpleNamespace(api=api, execution=execution, broker=broker, provider=provider, h=h, s=s,
        root=root, scope=scope, root_scope=root_scope, context=context, snapshot=snapshot, challenge=challenge,
        bundle=snapshot['bundle']['bundle_id'], refund=snapshot['operations'][0]['operation_id'],
        notice=snapshot['operations'][1]['operation_id'] if len(snapshot['operations']) == 2 else None)


def approve_reserve(x):
    x.api.approve(x.h, x.snapshot, x.challenge, str(uuid4()))
    return x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': x.bundle})


def issued(x):
    x.broker.dispatch(x.s, x.bundle, 'refund')
    x.provider.processing(x.refund, 'ISSUED')
    return x.broker.observe(x.s, x.bundle)


def test_exact_bundle_approval_reserves_both_effects_and_waits_for_issuance(env, tmp_path):
    x = setup(env, tmp_path)
    effects = x.snapshot['bundle']['body']['effects']
    assert len(effects) == 2 and {e['role'] for e in effects} == {'refund', 'notice'}
    notice_bytes = x.execution.store.read(x.h['tenant_id'], effects[1]['payload_resource_id'])
    assert b'has been issued' in notice_bytes and b'bank may take additional time' in notice_bytes
    approve_reserve(x)
    assert ledger(env, x.scope, 'write_ops')['held'] == ledger(env, x.scope, 'send_ops')['held'] == 1
    assert len(rows(env, 'SELECT * FROM steerarco.bundle_approvals WHERE tenant_id=%s', (x.h['tenant_id'],))) == 1
    view = x.broker.dispatch(x.s, x.bundle, 'refund')
    assert view['acceptance']['refund_record'] == 'SUCCEEDED' and view['financial_processing'] == 'UNOBSERVED'
    assert view['goal'] == 'PENDING' and x.provider.counts() == {'calls': 1, 'effects': 1}
    assert ledger(env, x.scope, 'write_ops') == {'approved': 2, 'spent': 1, 'held': 0}
    assert x.broker.observe(x.s, x.bundle)['financial_processing'] == 'PENDING'
    with pytest.raises(KernelError, match='ISSUANCE_REQUIRED'):
        x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts(x.notice) == {'calls': 0, 'effects': 0}
    x.provider.processing(x.refund, 'ISSUED')
    assert x.broker.observe(x.s, x.bundle)['goal'] == 'PENDING'
    final = x.broker.dispatch(x.s, x.bundle, 'notice')
    assert final['goal'] == 'SATISFIED' and final['bank_posting'] == final['email_delivery'] == 'UNOBSERVED'
    assert x.provider.counts() == {'calls': 2, 'effects': 2}
    assert x.execution.store.read(x.h['tenant_id'], effects[1]['payload_resource_id']) == notice_bytes
    assert len(rows(env, 'SELECT * FROM steerarco.bundle_approvals WHERE tenant_id=%s', (x.h['tenant_id'],))) == 1


def test_issued_notice_later_failure_opens_incident_without_replacement(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    x.broker.dispatch(x.s, x.bundle, 'notice')
    x.provider.processing(x.refund, 'FAILED')
    view = x.broker.observe(x.s, x.bundle)
    assert view['incident'] is True and view['goal'] == 'INCIDENT'
    assert view['acceptance']['email'] == 'SUCCEEDED'
    for role in ('refund', 'notice'):
        x.broker.dispatch(x.s, x.bundle, role)
    assert x.provider.counts() == {'calls': 2, 'effects': 2}
    assert ledger(env, x.scope, 'write_ops')['spent'] == ledger(env, x.scope, 'send_ops')['spent'] == 1


@pytest.mark.parametrize('fault,acceptance,goal,effects', [('refuse', 'FAILED_NO_EFFECT', 'PARTIAL', 1), ('lose_reply', 'OUTCOME_UNKNOWN', 'UNKNOWN', 2)])
def test_notice_failure_never_reverses_or_resends(env, tmp_path, fault, acceptance, goal, effects):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    x.provider.fault(x.notice, fault)
    view = x.broker.dispatch(x.s, x.bundle, 'notice')
    assert view['acceptance']['email'] == acceptance and view['goal'] == goal
    assert x.broker.dispatch(x.s, x.bundle, 'notice') == view
    assert x.provider.counts() == {'calls': 2, 'effects': effects}
    assert ledger(env, x.scope, 'write_ops')['spent'] == 1
    assert ledger(env, x.scope, 'send_ops')['held'] == int(fault == 'lose_reply')


def test_refund_only_uses_same_preparation_and_issuance_barrier(env, tmp_path):
    x = setup(env, tmp_path, workflow='refund_only'); approve_reserve(x)
    view = issued(x)
    assert view['goal'] == 'SATISFIED' and view['acceptance']['email'] == 'NOT_REQUIRED'
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    assert ledger(env, x.scope, 'send_ops')['held'] == 0


def test_atomic_branch_reservation_rolls_back_refund_when_notice_capacity_missing(env, tmp_path):
    x = setup(env, tmp_path, send_cap='0')
    x.api.approve(x.h, x.snapshot, x.challenge, str(uuid4()))
    with pytest.raises(KernelError, match='BUDGET_EXCEEDED'):
        x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': x.bundle})
    assert ledger(env, x.scope, 'write_ops')['held'] == 0
    assert {o['state'] for o in x.api.snapshot(x.h, x.bundle)['operations']} == {'PROPOSED'}
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_changed_bundle_challenge_and_generic_kernel_bypasses_refused(env, tmp_path):
    x = setup(env, tmp_path)
    changed = deepcopy(x.snapshot); changed['bundle']['digest'] = 'f' * 64
    with pytest.raises(KernelError, match='APPROVAL_BINDING_MISMATCH'):
        x.api.approve(x.h, changed, x.challenge, str(uuid4()))
    with pytest.raises(KernelError, match='APPROVAL_BINDING_MISMATCH'):
        x.api.approve(x.h, x.snapshot, 'wrong', str(uuid4()))
    with pytest.raises(KernelError, match='BUNDLE_COMMAND_REQUIRED'):
        env['db'].command(x.h['tenant_id'], x.h['principal_id'], 'approve', str(uuid4()), {'operation_id': x.refund})
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        x.api.command(x.s, 'admit', str(uuid4()), {'bundle_id': x.bundle, 'operation_id': x.refund})
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_wrong_operation_observation_cannot_unlock_notice(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); x.broker.dispatch(x.s, x.bundle, 'refund')
    op = x.snapshot['operations'][0]
    obs = {'provider_id': 'sim-' + x.refund, 'state': 'ISSUED', 'sequence': '2', 'event_id': 'wrong',
        'operation_id': x.notice, 'binding': x.context, 'request_digest': op['request_digest'],
        'fee_minor': '0', 'no_remaining_liability': False}
    with pytest.raises(KernelError, match='OBSERVATION_BINDING_MISMATCH'):
        x.execution.command(x.s, 'observe', str(uuid4()), {'bundle_id': x.bundle, 'observation': obs})
    with pytest.raises(KernelError, match='ISSUANCE_REQUIRED'):
        x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts(x.notice) == {'calls': 0, 'effects': 0}


def test_known_failed_refund_keeps_logical_write_and_cancels_unstarted_notice(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); x.broker.dispatch(x.s, x.bundle, 'refund')
    x.provider.processing(x.refund, 'FAILED')
    view = x.broker.observe(x.s, x.bundle)
    assert view['goal'] == 'FAILED' and view['execution']['notice'] == 'CANCELLED_NO_ATTEMPT'
    assert ledger(env, x.scope, 'write_ops')['spent'] == 1
    assert ledger(env, x.scope, 'send_ops')['held'] == 0
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_bundle_duplicate_admission_and_lost_commit_reply_obey_c3(env, tmp_path, monkeypatch):
    x = setup(env, tmp_path); approve_reserve(x)
    original = x.execution.db.connection
    @contextmanager
    def lost_commit(*args):
        with original(*args) as conn:
            yield conn
        raise psycopg.OperationalError('synthetic committed lost reply')
    key = str(uuid4())
    request = {'bundle_id': x.bundle, 'operation_id': x.refund, 'worker_id': x.broker.worker_id,
               'request_digest': x.snapshot['operations'][0]['request_digest']}
    with monkeypatch.context() as patch:
        patch.setattr(x.execution.db, 'connection', lost_commit)
        with pytest.raises(psycopg.OperationalError):
            x.execution.admit(x.s, key, request, object())
    assert x.execution.admit(x.s, key, request, object()).permit is None
    with pytest.raises(KernelError, match='INVOCATION_CONSUMED'):
        x.execution.admit(x.s, str(uuid4()), request, object())
    x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    assert ledger(env, x.scope, 'write_ops')['held'] == 1


def test_two_brokers_competing_for_same_invocation_create_one_physical_call(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    def dispatch(_):
        broker = BundleBroker(Bundles(env['bundle_broker_dsn'], env['store']), Simulator(x.provider.path))
        try:
            return broker.dispatch(x.s, x.bundle, 'refund')
        except KernelError as exc:
            assert exc.code == 'INVOCATION_CONSUMED'
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(dispatch, range(2)))
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    assert len(rows(env, 'SELECT * FROM steerarco.attempts WHERE tenant_id=%s', (x.h['tenant_id'],))) == 1


def test_stop_after_issuance_cancels_notice_and_preserves_refund(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    env['db'].command(x.h['tenant_id'], x.h['principal_id'], 'cancel', str(uuid4()), {'root_id': x.root})
    view = x.broker.dispatch(x.s, x.bundle, 'notice')
    assert view['disposition'] == 'STOPPED' and view['financial_processing'] == 'ISSUED'
    assert view['execution']['notice'] == 'CANCELLED_NO_ATTEMPT'
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_lost_refund_reply_reconciles_original_effect_without_another_call(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply')
    assert x.broker.dispatch(x.s, x.bundle, 'refund')['execution']['refund'] == 'OUTCOME_UNKNOWN'
    assert ledger(env, x.scope, 'write_ops')['held'] == 1
    rebuilt = BundleBroker(Bundles(env['bundle_broker_dsn'], env['store']), Simulator(x.provider.path))
    rebuilt.dispatch(x.s, x.bundle, 'refund')
    reconciled = rebuilt.observe(x.s, x.bundle)
    assert reconciled['execution']['refund'] == 'SUCCEEDED' and reconciled['financial_processing'] == 'PENDING'
    assert ledger(env, x.scope, 'write_ops')['spent'] == 1
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    with pytest.raises(KernelError, match='ACCOUNT_QUARANTINED_OR_STOPPED'):
        rebuilt.dispatch(x.s, x.bundle, 'notice')


def test_pending_duplicate_evidence_does_not_become_issuance_and_conflict_is_incident(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); x.broker.dispatch(x.s, x.bundle, 'refund')
    key = str(uuid4())
    x.broker.observe(x.s, x.bundle, key)
    x.broker.observe(x.s, x.bundle, key)
    assert ledger(env, x.scope, 'read_calls')['spent'] == 2  # primary verification + one observation
    snapshot = x.api.snapshot(x.h, x.bundle)
    assert len(snapshot['observations']) == 1
    bad = deepcopy(snapshot['observations'][0]['body']); bad['state'] = 'ISSUED'
    x.execution.command(x.s, 'observe', str(uuid4()), {'bundle_id': x.bundle, 'observation': bad})
    view = x.api.view(x.h, x.bundle)
    assert view['incident'] and view['financial_processing'] == 'PENDING'
    with pytest.raises(KernelError, match='ISSUANCE_REQUIRED'):
        x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_revoked_approver_blocks_admission_without_spending_invocation(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    sqlrun(env, 'UPDATE steerarco.memberships SET revoked_at=now() WHERE tenant_id=%s AND principal_id=%s',
           (x.h['tenant_id'], x.h['principal_id']))
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    assert rows(env, 'SELECT attempt_count FROM steerarco.operations WHERE tenant_id=%s AND operation_id=%s', (x.h['tenant_id'], x.refund))[0]['attempt_count'] == 0
