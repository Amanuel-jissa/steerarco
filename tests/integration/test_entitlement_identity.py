"""C5: business-key races and durable, precisely scoped evidence tokens."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest

from steerarco.contracts import semantic_digest
from steerarco.database import KernelError
from steerarco.evaluation.bundles import new_challenge
from steerarco.evaluation.obligations import template_digest
from tests.integration.test_exact_bundles import setup, approve_reserve, issued
from tests.integration.test_recovery import env, rows, sqlrun


def new_root(env, x, *, financial_window=None, workflow='refund_only', confirm_intent=True, **changes):
    root, scope = str(uuid4()), str(uuid4())
    context = {**x.context, **changes}
    # Changed synthetic business facts require their own independent case record.
    # They still cannot change the canonical entitlement key or replenish it.
    if (changes or workflow != x.snapshot['bundle']['body']['workflow']) and 'case_id' not in changes:
        context['case_id'] = 'case-' + root
    c = deepcopy(rows(env, 'SELECT body FROM steerarco.contract_revisions WHERE tenant_id=%s AND root_id=%s',
                      (x.h['tenant_id'], x.root))[0]['body'])
    c['root_id'] = root; c['evaluation']['binding'] = context; c['scope']['evaluation_binding'] = context
    if financial_window:
        c['evaluation']['financial_window'] = financial_window
    env['db'].command(x.h['tenant_id'], x.h['principal_id'], 'draft', str(uuid4()), {'root_id': root, 'scope_id': scope,
        'contract': c, 'contract_digest': semantic_digest('task', c), 'budgets': c['budgets'], 'deadline': c['deadline']})
    env['db'].command(x.h['tenant_id'], x.h['principal_id'], 'confirm', str(uuid4()), {'root_id': root, 'expected_revision': '1',
        'contract_digest': semantic_digest('task', c), 'challenge_digest': hashlib.sha256(root.encode()).hexdigest()})
    x.provider.seed_case(context, workflow)
    case = x.execution.record_case(x.s, x.provider.inspect_case(context['case_id'], context['eligibility_revision']))
    if confirm_intent:
        x.api.confirm_intent(x.h, root, case['digest'], template_digest(workflow), str(uuid4()))
    window = rows(env, "SELECT * FROM steerarco.financial_windows WHERE tenant_id=%s AND dimension_key=%s", (x.h['tenant_id'], 'scope:' + x.scope))[0]
    x.api.configure_finance(x.h, [{'dimension_key': 'scope:' + scope, 'currency': window['currency'], 'window_id': financial_window or window['window_id'],
        'approved': str(window['approved']), 'liability_ceiling': '100000', 'starts_at': window['starts_at'].isoformat(),
        'ends_at': window['ends_at'].isoformat(), 'timezone': 'UTC', 'recurrence': 'FIXED'}])
    return root, scope, context


def prepare(x, candidate, workflow='refund_only'):
    root, scope, context = candidate
    return x.execution.prepare(x.s, root, scope, context, workflow, str(uuid4()), new_challenge())


def test_new_root_case_revision_amount_and_workflow_do_not_create_new_entitlement(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'refuse')
    x.broker.dispatch(x.s, x.bundle, 'refund')
    original = x.api.snapshot(x.h, x.bundle)['entitlement']
    assert original['consumed_at'] is not None
    for changes in ({'case_id': 'another-case'}, {'eligibility_revision': '2'}, {'amount_minor': '1000'}):
        candidate = new_root(env, x, **changes)
        with pytest.raises(KernelError, match='INTENT_ALREADY_CLAIMED'):
            prepare(x, candidate)
    assert x.provider.counts() == {'calls': 1, 'effects': 0}
    assert len(rows(env, 'SELECT * FROM steerarco.refund_entitlements WHERE tenant_id=%s', (x.h['tenant_id'],))) == 1
    with pytest.raises(psycopg.Error, match='IDENTITY_TOMBSTONE_IMMUTABLE'):
        sqlrun(env, 'DELETE FROM steerarco.refund_entitlements WHERE tenant_id=%s', (x.h['tenant_id'],))
    with pytest.raises(KernelError, match='POLICY_SLOT_DENIED'):
        prepare(x, new_root(env, x, policy_slot='invent-a-new-right'))


def test_two_account_and_charge_aliases_race_for_one_canonical_entitlement(env, tmp_path):
    x = setup(env, tmp_path)
    x.provider.seed_payment('sim-account', 'ch-race', account_aliases=['connection-account-alias'], charge_aliases=['pi-race'])
    x.execution.record_resolution(x.s, x.provider.resolve('connection-account-alias', 'pi-race'))
    candidates = [new_root(env, x, charge='ch-race', case_id='case-one'),
                  new_root(env, x, account='connection-account-alias', charge='pi-race', case_id='case-two')]
    barrier = Barrier(2)
    def compete(candidate):
        barrier.wait(timeout=10)
        try:
            return prepare(x, candidate)['entitlement']['canonical_charge']
        except KernelError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(compete, candidates)) == ['INTENT_ALREADY_CLAIMED', 'ch-race']
    entitlements = rows(env, "SELECT * FROM steerarco.refund_entitlements WHERE tenant_id=%s AND canonical_charge='ch-race'", (x.h['tenant_id'],))
    assert len(entitlements) == 1 and entitlements[0]['canonical_account'] == 'sim-account'
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_unknown_and_stale_aliases_fail_before_preparation_or_admission(env, tmp_path):
    x = setup(env, tmp_path)
    with pytest.raises(KernelError, match='CHARGE_IDENTITY_UNRESOLVED'):
        prepare(x, new_root(env, x, charge='unobserved-pi'))
    sqlrun(env, "UPDATE steerarco.payment_charge_aliases SET valid_until=now()-interval '1 second' WHERE tenant_id=%s", (x.h['tenant_id'],))
    x.api.approve(x.h, x.snapshot, x.challenge, str(uuid4()))
    with pytest.raises(KernelError, match='CHARGE_IDENTITY_UNRESOLVED'):
        x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': x.bundle})
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], x.context['charge']))
    x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': x.bundle})
    sqlrun(env, "UPDATE steerarco.payment_account_aliases SET valid_until=now()-interval '1 second' WHERE tenant_id=%s", (x.h['tenant_id'],))
    with pytest.raises(KernelError, match='ACCOUNT_IDENTITY_UNRESOLVED'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    assert x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at'] is None


def test_identity_mapping_cannot_remap_existing_alias_and_revision_changes_block(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    observation = x.provider.resolve(x.context['account'], x.context['charge'])
    wrong = {**observation, 'canonical_charge': 'another-charge'}
    with pytest.raises(KernelError, match='CANONICAL_IDENTITY_IMMUTABLE'):
        x.execution.record_resolution(x.s, wrong)
    changed = {**observation, 'charge_revision': '2'}
    x.execution.record_resolution(x.s, changed)
    with pytest.raises(KernelError, match='IDENTITY_VERSION_CHANGED'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_resume_token_is_bound_to_root_workflow_intent_source_and_target(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    y = setup(env, tmp_path); approve_reserve(y); issued(y)
    snap = x.api.snapshot(x.h, x.bundle)
    token = snap['resume_tokens'][0]
    assert token['root_id'] == x.root and token['intent_id'] == snap['entitlement']['intent_id']
    assert token['workflow_digest'] == snap['entitlement']['workflow_digest']
    assert token['operation_id'] == x.refund and token['target_operation_id'] == x.notice
    op = snap['operations'][1]
    p = {'bundle_id': x.bundle, 'operation_id': x.notice, 'worker_id': x.broker.worker_id,
         'request_digest': op['request_digest'], 'resume_token': y.api.snapshot(y.h, y.bundle)['resume_tokens'][0]['token_id']}
    with pytest.raises(KernelError, match='RESUME_TOKEN_BINDING_MISMATCH'):
        x.execution.admit(x.s, str(uuid4()), p, object())
    assert x.api.snapshot(x.h, x.bundle)['operations'][1]['attempt_count'] == '0'
    p['resume_token'] = token['token_id']; key = str(uuid4())
    admission = x.execution.admit(x.s, key, p, object())
    assert admission.permit is not None
    assert x.api.snapshot(x.h, x.bundle)['resume_tokens'][0]['consumed_at'] is not None
    assert x.execution.admit(x.s, key, p, object()).permit is None
    with pytest.raises(KernelError, match='INVOCATION_CONSUMED'):
        x.execution.admit(x.s, str(uuid4()), p, object())
    assert x.provider.counts(x.notice) == {'calls': 0, 'effects': 0}
    with pytest.raises(psycopg.Error, match='IDENTITY_TOMBSTONE_IMMUTABLE'):
        sqlrun(env, 'UPDATE steerarco.effect_resume_tokens SET consumed_at=NULL WHERE tenant_id=%s', (x.h['tenant_id'],))


def test_repeated_issuance_does_not_mint_another_resume_token(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    first = x.api.snapshot(x.h, x.bundle)['resume_tokens'][0]
    x.broker.dispatch(x.s, x.bundle, 'notice')
    x.provider.processing(x.refund, 'ISSUED')
    x.broker.observe(x.s, x.bundle)
    tokens = x.api.snapshot(x.h, x.bundle)['resume_tokens']
    assert len(tokens) == 1 and tokens[0]['token_id'] == first['token_id'] and tokens[0]['consumed_at']
    assert x.provider.counts() == {'calls': 2, 'effects': 2}


def test_api_role_cannot_register_aliases_with_spoofed_service_identity(env, tmp_path):
    x = setup(env, tmp_path)
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        x.api.record_resolution(x.s, x.provider.resolve(x.context['account'], x.context['charge']))


def test_same_tenant_other_root_resume_token_cannot_authorize_notice(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    x.provider.seed_payment(x.context['account'], 'different-charge')
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], 'different-charge'))
    candidate = new_root(env, x, charge='different-charge', case_id='independent-case', workflow='refund_then_notice')
    challenge = new_challenge()
    second = x.execution.prepare(x.s, *candidate, 'refund_then_notice', str(uuid4()), challenge)
    second_id = second['bundle']['bundle_id']
    x.api.approve(x.h, second, challenge, str(uuid4()))
    x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': second_id})
    x.broker.dispatch(x.s, second_id, 'refund')
    x.provider.processing(second['operations'][0]['operation_id'], 'ISSUED')
    x.broker.observe(x.s, second_id)
    wrong = x.api.snapshot(x.h, second_id)['resume_tokens'][0]
    first = x.api.snapshot(x.h, x.bundle)
    notice = first['operations'][1]
    with pytest.raises(KernelError, match='RESUME_TOKEN_BINDING_MISMATCH'):
        x.execution.admit(x.s, str(uuid4()), {'bundle_id': x.bundle, 'operation_id': x.notice,
            'request_digest': notice['request_digest'], 'worker_id': x.broker.worker_id,
            'resume_token': wrong['token_id']}, object())
    assert x.provider.counts(x.notice) == {'calls': 0, 'effects': 0}
    assert x.api.snapshot(x.h, x.bundle)['operations'][1]['attempt_count'] == '0'
