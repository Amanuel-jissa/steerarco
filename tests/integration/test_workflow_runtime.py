"""Published graph branches govern real PG admission and independent effects."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError
from steerarco.database import KernelError
from steerarco.evaluation.blocks import template, node, output
from steerarco.evaluation.bundles import Bundles, new_challenge
from steerarco.evaluation.workflow_runtime import WorkflowRunner
from tests.integration.test_recovery import env, rows, ledger, sqlrun
from tests.integration.test_exact_bundles import approve_reserve
from tests.integration.test_entitlement_identity import new_root
from tests.integration.test_workflow_publication import authoring, save, publish


def published_job(env, tmp_path, program=None):
    x, authority, author, catalog = authoring(env, tmp_path)
    program = program or template('refund_then_notice')
    version = publish(catalog, x.h, save(catalog, author, program))
    catalog.configure(x.h, str(uuid4()), {'expected_revision': '0'})
    charge = 'charge-published-' + str(uuid4())
    x.provider.seed_payment(x.context['account'], charge)
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], charge))
    root, scope, context = new_root(env, x, workflow=program['template_id'].removesuffix('-v1'), charge=charge)
    challenge = new_challenge()
    snap = x.execution.prepare(x.s, root, scope, context, 'published:' + version['digest'], str(uuid4()), challenge)
    x.root, x.scope, x.context, x.challenge = root, scope, context, challenge
    x.snapshot, x.bundle = snap, snap['bundle']['bundle_id']
    x.refund = snap['operations'][0]['operation_id']
    x.notice = snap['operations'][1]['operation_id'] if len(snap['operations']) > 1 else None
    x.version, x.catalog, x.authority, x.author = version, catalog, authority, author
    x.runner = WorkflowRunner(x.execution, x.provider)
    return x


def at_refund(x):
    assert x.runner.run(x.s, x.bundle)['workflow']['run']['node_id'] == 'approve'
    approve_reserve(x)
    snap = x.execution.snapshot(x.s, x.bundle)
    x.runner.step(x.s, 'advance', x.bundle, snap['workflow_run']['revision'])
    return x.execution.snapshot(x.s, x.bundle)


def resume(x):
    run = x.api.snapshot(x.h, x.bundle)['workflow_run']
    return WorkflowRunner(x.api, x.provider).step(x.h, 'resume', x.bundle, run['revision'])


def request(x):
    return {'bundle_id': x.bundle, 'operation_id': x.refund, 'worker_id': x.broker.worker_id,
            'request_digest': x.snapshot['operations'][0]['request_digest']}


@pytest.mark.parametrize('name', ['refund_only', 'refund_then_notice'])
def test_published_compositions_pause_and_resume_only_the_original_observation(env, tmp_path, name):
    x = published_job(env, tmp_path, template(name))
    before = x.runner.run(x.s, x.bundle)
    assert before['workflow']['run']['node_id'] == 'approve' and x.provider.counts()['calls'] == 0
    approve_reserve(x)
    pending = x.runner.run(x.s, x.bundle)
    assert pending['workflow']['run']['state'] == 'PAUSED'
    assert pending['financial_processing'] == 'PENDING' and pending['goal'] == 'PENDING'
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    x.provider.processing(x.refund, 'ISSUED'); resume(x)
    complete = x.runner.run(x.s, x.bundle)
    assert complete['workflow']['run']['state'] == 'COMPLETED' and complete['goal'] == 'SATISFIED'
    assert complete['bank_posting'] == 'UNOBSERVED'
    expected = 2 if x.notice else 1
    assert x.provider.counts() == {'calls': expected, 'effects': expected}
    steps = complete['workflow']['steps']
    assert [s['node_id'] for s in steps].count('refund') == 1
    assert [s['node_id'] for s in steps].count('observe') == 2
    assert x.runner.run(x.s, x.bundle) == complete
    x.provider.processing(x.refund, 'FAILED')
    late = x.broker.observe(x.s, x.bundle)
    assert late['goal'] == 'INCIDENT'
    assert late['workflow']['run']['state'] == 'COMPLETED'  # history is not rewritten
    assert x.provider.counts() == {'calls': expected, 'effects': expected}


@pytest.mark.parametrize('maximum,expected', [('1000', 'FAILED'), ('6000', 'RUNNING')])
def test_customer_structural_variation_enforces_amount_guard_without_new_block_code(env, tmp_path, maximum, expected):
    program = json.loads((Path(__file__).parents[2] / 'fixtures/evaluation/workflows/amount_guard_variation.json').read_text())
    next(n for n in program['nodes'] if n['id'] == 'guard')['config']['maximum_minor'] = maximum
    x = published_job(env, tmp_path, program)
    if expected == 'FAILED':
        approve_reserve(x)
        assert ledger(env, x.scope, 'write_ops')['held'] == 1
    result = x.runner.run(x.s, x.bundle)
    assert result['workflow']['run']['state'] == expected
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    if expected == 'FAILED':
        assert set(result['execution'].values()) == {'CANCELLED_NO_ATTEMPT'}
        assert result['goal'] == 'FAILED'
        assert x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at'] is None
        assert ledger(env, x.scope, 'write_ops')['held'] == 0
        assert all(r['state'] == 'RELEASED' for r in x.api.snapshot(x.h, x.bundle)['financial']['reservations'])
    else:
        approve_reserve(x); x.runner.run(x.s, x.bundle)
        assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_direct_broker_admission_cannot_skip_workflow_cursor(env, tmp_path):
    x = published_job(env, tmp_path)
    approve_reserve(x)  # exact approval alone cannot skip the governing program
    with pytest.raises(KernelError, match='WORKFLOW_CURSOR_BLOCKED'):
        x.execution.admit(x.s, str(uuid4()), request(x), object())
    snap = x.api.snapshot(x.h, x.bundle)
    assert snap['operations'][0]['attempt_count'] == '0'
    assert snap['entitlement']['consumed_at'] is None
    assert ledger(env, x.scope, 'attempt_calls')['spent'] == 0
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    with pytest.raises(ContractError, match='NOT_AN_EFFECT_SEGMENT'):
        x.broker.dispatch(x.s, x.bundle, 'refund')


@pytest.mark.parametrize('lost_reply', [False, True])
def test_published_final_admission_replay_and_lost_commit_never_reissue_permit(env, tmp_path, monkeypatch, lost_reply):
    x = published_job(env, tmp_path); at_refund(x)
    key, payload = str(uuid4()), request(x)
    original = x.execution.db.connection
    @contextmanager
    def ambiguous(*args):
        with original(*args) as conn:
            yield conn
        raise psycopg.OperationalError('Synthetic lost commit reply')
    if lost_reply:
        with monkeypatch.context() as patch:
            patch.setattr(x.execution.db, 'connection', ambiguous)
            with pytest.raises(psycopg.OperationalError):
                x.execution.admit(x.s, key, payload, object())
    else:
        assert x.execution.admit(x.s, key, payload, object()).permit is not None
        # Losing the live invocation deliberately abandons its one-use permit.
    replay = x.execution.admit(x.s, key, payload, object())
    assert replay.permit is None and replay.status['state'] == 'ATTEMPT_STARTED'
    with pytest.raises(KernelError, match='INVOCATION_CONSUMED'):
        x.execution.admit(x.s, str(uuid4()), payload, object())
    result = x.runner.run(x.s, x.bundle)
    assert result['workflow']['run']['state'] == 'PAUSED' and result['goal'] == 'UNKNOWN'
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    assert x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at'] is not None
    assert ledger(env, x.scope, 'write_ops')['held'] == 1


def test_duplicate_workflow_workers_cannot_create_another_effect(env, tmp_path):
    x = published_job(env, tmp_path); at_refund(x)
    def run(_):
        runner = WorkflowRunner(Bundles(env['bundle_broker_dsn'], env['store']), x.provider)
        try:
            return runner.run(x.s, x.bundle)
        except KernelError as exc:
            assert exc.code in ('INVOCATION_CONSUMED', 'VERSION_CHANGED')
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, range(4)))
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    attempts = rows(env, 'SELECT * FROM steerarco.attempts WHERE tenant_id=%s AND operation_id=%s', (x.s['tenant_id'], x.refund))
    assert len(attempts) == 1


def test_published_observations_are_bounded_and_resume_never_returns_to_mutation(env, tmp_path):
    program = template('refund_only')
    next(n for n in program['nodes'] if n['id'] == 'observe')['config']['max_reads'] = '2'
    x = published_job(env, tmp_path, program); at_refund(x)
    x.runner.run(x.s, x.bundle); resume(x); result = x.runner.run(x.s, x.bundle)
    assert result['workflow']['run']['observation_reads'] == '2'
    assert 'resume_workflow' not in result['allowed_next_actions']
    with pytest.raises(KernelError, match='OBSERVATION_LIMIT'):
        resume(x)
    with pytest.raises(KernelError, match='OBSERVATION_LIMIT'):
        x.broker.observe(x.s, x.bundle)
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    assert ledger(env, x.scope, 'read_calls')['spent'] == 4  # inspect + verification + two observations


def test_revocation_and_installed_compiler_change_block_unstarted_work_but_allow_original_readback(env, tmp_path):
    x = published_job(env, tmp_path); at_refund(x)
    x.catalog.revoke(x.h, str(uuid4()), {'digest': x.version['digest'], 'reason': 'Synthetic revocation'})
    with pytest.raises(KernelError, match='WORKFLOW_REVOKED'):
        x.execution.admit(x.s, str(uuid4()), request(x), object())
    assert x.provider.counts()['calls'] == 0
    y = published_job(env, tmp_path); at_refund(y)
    y.broker.dispatch(y.s, y.bundle, 'refund')
    with env['db'].connection(y.h['tenant_id'], y.h['principal_id']) as conn:
        conn.execute('SELECT steerarco.workflow_configure(%s,%s)', (str(uuid4()), Jsonb({
            'expected_revision': '1', 'compiler_digest': '0' * 64, 'registry_digest': '0' * 64})))
    y.provider.processing(y.refund, 'ISSUED')
    assert y.broker.observe(y.s, y.bundle)['financial_processing'] == 'ISSUED'
    assert y.api.view(y.h, y.bundle)['compatibility'] == 'REPREPARATION_REQUIRED'
    assert y.provider.counts() == {'calls': 1, 'effects': 1}


def test_runtime_roles_cannot_configure_or_forge_steps_and_api_resume_cannot_choose_target(env, tmp_path):
    x = published_job(env, tmp_path)
    for db in (env['runtime_db'], x.execution.db):
        with db.connection(x.h['tenant_id'], x.h['principal_id']) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT steerarco.workflow_configure('x','{}')")
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        WorkflowRunner(Bundles(env['runtime_db']), x.provider).step(x.h, 'advance', x.bundle, '1')
    with pytest.raises(KernelError, match='INVALID_SCHEMA'):
        x.runner.step(x.s, 'advance', x.bundle, '1', outcome='approved')
    with pytest.raises(KernelError, match='INVALID_SCHEMA'):
        WorkflowRunner(x.api, x.provider).step(x.h, 'resume', x.bundle, '1', node_id='refund')
    assert x.provider.counts()['calls'] == 0


def test_step_receipt_is_status_only_and_old_revision_cannot_skip_a_barrier(env, tmp_path):
    x = published_job(env, tmp_path); key = str(uuid4())
    first = x.runner.step(x.s, 'advance', x.bundle, '1', key=key)
    assert first['fresh'] and first['run']['node_id'] == 'inspect'
    replay = x.runner.step(x.s, 'advance', x.bundle, '1', key=key)
    assert replay['fresh'] is False and replay['run'] == first['run']
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        x.runner.step(x.s, 'advance', x.bundle, '2', key=key)
    with pytest.raises(KernelError, match='VERSION_CHANGED'):
        x.runner.step(x.s, 'advance', x.bundle, '1')


def test_unqualified_inspection_is_unknown_and_lost_read_commit_does_not_read_again(env, tmp_path, monkeypatch):
    x = published_job(env, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(x.provider, 'resolve', lambda *a: (_ for _ in ()).throw(ConnectionError('synthetic')))
        result = x.runner.run(x.s, x.bundle)
    assert result['workflow']['run']['node_id'] == 'source_unavailable'
    assert result['workflow']['run']['state'] == 'PAUSED' and x.provider.counts()['calls'] == 0
    y = published_job(env, tmp_path)
    y.runner.step(y.s, 'advance', y.bundle, '1')
    assert y.runner.step(y.s, 'inspect_admit', y.bundle, '2', key='read')['fresh']
    assert not y.runner.step(y.s, 'inspect_admit', y.bundle, '2', key='read')['fresh']
    sqlrun(env, "UPDATE steerarco.workflow_inspections SET lease_until=now()-interval '1 second' WHERE tenant_id=%s", (y.s['tenant_id'],))
    with monkeypatch.context() as patch:
        patch.setattr(y.provider, 'resolve', lambda *a: pytest.fail('An abandoned read permit cannot be replayed'))
        result = y.runner.run(y.s, y.bundle)
    assert result['workflow']['run']['state'] == 'PAUSED'
    assert ledger(env, y.scope, 'read_calls')['spent'] == 1


def test_unselected_observation_branch_cannot_expand_compiled_path_budget(env, tmp_path):
    program = template('refund_only')
    observe = next(n for n in program['nodes'] if n['id'] == 'observe')
    observe['config']['max_reads'] = '2'
    alternate = deepcopy(observe); alternate['id'] = 'alternate'
    alternate['outcomes'].update(pending='alternate_pending', unknown='alternate_unknown')
    for original, id_ in [('pending', 'alternate_pending'), ('unknown', 'alternate_unknown')]:
        pause = deepcopy(next(n for n in program['nodes'] if n['id'] == original))
        pause['id'] = id_; pause['config']['resume'] = 'alternate'
        program['nodes'].append(pause)
    refund = next(n for n in program['nodes'] if n['id'] == 'refund')
    refund['outcomes'].update(done='choose_observation', unknown='choose_observation')
    program['nodes'].extend([alternate, node('choose_observation', 'policy.amount_at_most',
        {'case': output('confirm', 'case')}, {'allowed': 'observe', 'denied': 'alternate'}, {'maximum_minor': '10000'})])
    x = published_job(env, tmp_path, program); at_refund(x)
    x.runner.run(x.s, x.bundle)
    x.provider.processing(x.refund, 'ISSUED'); resume(x)
    assert x.runner.run(x.s, x.bundle)['goal'] == 'SATISFIED'
    with pytest.raises(KernelError, match='WORKFLOW_BUDGET_EXCEEDED'):
        x.broker.observe(x.s, x.bundle)
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
    assert ledger(env, x.scope, 'read_calls')['spent'] == 4


def test_compiler_upgrade_before_start_and_current_approver_revocation_consume_nothing(env, tmp_path):
    x = published_job(env, tmp_path); at_refund(x)
    x.execution._query(x.h, 'SELECT steerarco.bundle_snapshot(%s) AS result', (x.bundle,))
    with env['db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        conn.execute('SELECT steerarco.workflow_configure(%s,%s)', (str(uuid4()), Jsonb({
            'expected_revision': '1', 'compiler_digest': '1' * 64, 'registry_digest': '1' * 64})))
    with pytest.raises(KernelError, match='WORKFLOW_REPREPARATION_REQUIRED'):
        x.execution.admit(x.s, str(uuid4()), request(x), object())
    x.catalog.configure(x.h, str(uuid4()), {'expected_revision': '2'})
    with env['runtime_db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        conn.execute("SELECT steerarco.operator_narrow('workflow_role_revoke',%s)",
                     (Jsonb({'principal_id': x.h['principal_id'], 'capability': 'job_approver'}),))
    with pytest.raises(KernelError, match='JOB_APPROVER_REQUIRED'):
        x.execution.admit(x.s, str(uuid4()), request(x), object())
    assert x.provider.counts()['calls'] == 0
    assert x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at'] is None
