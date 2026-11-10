"""C6 worked traces on real SQL authority and independent provider effects."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4

import pytest

from steerarco.database import KernelError
from steerarco.evaluation.bundles import new_challenge
from tests.integration.test_exact_bundles import setup, approve_reserve, issued
from tests.integration.test_entitlement_identity import new_root, prepare
from tests.integration.test_recovery import env, ledger, rows, sqlrun


def money(env, x, dimension=None, window='window-1'):
    return rows(env, 'SELECT approved,spent,held FROM steerarco.financial_windows WHERE tenant_id=%s AND dimension_key=%s AND currency=%s AND window_id=%s',
                (x.h['tenant_id'], dimension or 'scope:' + x.scope, x.context['currency'], window))[0]


def exposure(env, x, dimension='tenant'):
    return rows(env, 'SELECT liability FROM steerarco.financial_limits WHERE tenant_id=%s AND dimension_key=%s AND currency=%s',
                (x.h['tenant_id'], dimension, x.context['currency']))[0]['liability']


def change_limit(env, x, dimension, *, approved=None, ceiling='100000', window=None):
    r = rows(env, 'SELECT * FROM steerarco.financial_windows WHERE tenant_id=%s AND dimension_key=%s ORDER BY window_id LIMIT 1', (x.h['tenant_id'], dimension))[0]
    x.api.configure_finance(x.h, [{'dimension_key': dimension, 'currency': r['currency'], 'window_id': window or r['window_id'],
        'approved': str(r['approved']) if approved is None else str(approved), 'liability_ceiling': ceiling,
        'starts_at': r['starts_at'].isoformat(), 'ends_at': r['ends_at'].isoformat(), 'timezone': 'UTC', 'recurrence': 'FIXED'}])


def close_unknown(x):
    snap = x.api.snapshot(x.h, x.bundle)
    return x.api.command(x.h, 'close_unknown', str(uuid4()), {'bundle_id': x.bundle,
        'exposure_digest': snap['financial']['exposure_digest'], 'reason': 'Owner accepts conservative accounting; provider truth remains unknown.'})


def acknowledge(x):
    snap = x.api.snapshot(x.h, x.bundle)
    return x.api.command(x.h, 'quarantine_ack', str(uuid4()), {'bundle_id': x.bundle,
        'exposure_digest': snap['financial']['exposure_digest'], 'expected_revision': snap['financial']['account']['revision']})


def test_worked_pending_issued_notice_trace_settles_money_separately(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    assert money(env, x) == {'approved': 100000, 'spent': 0, 'held': 5000}
    assert exposure(env, x) == 5000
    x.broker.dispatch(x.s, x.bundle, 'refund'); x.broker.observe(x.s, x.bundle)
    assert ledger(env, x.scope, 'write_ops')['spent'] == 1
    assert money(env, x)['held'] == 5000 and money(env, x)['spent'] == 0
    x.provider.processing(x.refund, 'ISSUED'); x.broker.observe(x.s, x.bundle)
    assert money(env, x) == {'approved': 100000, 'spent': 5000, 'held': 0} and exposure(env, x) == 0
    assert x.broker.dispatch(x.s, x.bundle, 'notice')['goal'] == 'SATISFIED'
    for dimension in ('tenant', 'account:simulator:sim-account', 'scope:' + x.scope):
        assert money(env, x, dimension)['spent'] == 5000


def test_created_then_failed_releases_only_money_and_unstarted_notice(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); x.broker.dispatch(x.s, x.bundle, 'refund')
    x.provider.processing(x.refund, 'FAILED'); x.broker.observe(x.s, x.bundle)
    assert money(env, x) == {'approved': 100000, 'spent': 0, 'held': 0} and exposure(env, x) == 0
    assert ledger(env, x.scope, 'write_ops')['spent'] == 1 and ledger(env, x.scope, 'send_ops')['held'] == 0
    assert x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at'] is not None


def test_late_failure_never_credits_already_spent_money(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x); x.broker.dispatch(x.s, x.bundle, 'notice')
    x.provider.processing(x.refund, 'FAILED')
    assert x.broker.observe(x.s, x.bundle)['incident']
    assert money(env, x)['spent'] == 5000 and exposure(env, x) == 0
    assert x.provider.counts() == {'calls': 2, 'effects': 2}


def test_money_failure_rolls_back_all_logical_holds_and_ancestor_money(env, tmp_path):
    x = setup(env, tmp_path, delegated=True)
    change_limit(env, x, 'scope:' + x.root_scope, approved=4999)
    x.api.approve(x.h, x.snapshot, x.challenge, str(uuid4()))
    with pytest.raises(KernelError, match='MONEY_BUDGET_EXCEEDED'):
        x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': x.bundle})
    assert exposure(env, x) == 0
    assert rows(env, 'SELECT * FROM steerarco.financial_reservations WHERE tenant_id=%s', (x.h['tenant_id'],)) == []
    for scope in (x.scope, x.root_scope):
        assert ledger(env, scope, 'write_ops')['held'] == ledger(env, scope, 'send_ops')['held'] == 0


def test_unknown_stop_and_close_retain_exposure_then_block_new_window(env, tmp_path):
    x = setup(env, tmp_path, financial_cap='5000', liability_ceiling='5000'); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply'); x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.api.snapshot(x.h, x.bundle)['financial']['account']['quarantined']
    env['db'].command(x.h['tenant_id'], x.h['principal_id'], 'cancel', str(uuid4()), {'root_id': x.root})
    assert money(env, x)['held'] == 5000 and ledger(env, x.scope, 'send_ops')['held'] == 0
    close_unknown(x)
    assert money(env, x) == {'approved': 5000, 'spent': 5000, 'held': 0}
    assert exposure(env, x) == 5000 and x.api.view(x.h, x.bundle)['disposition'] == 'CLOSED_UNCERTAIN'
    acknowledge(x)
    assert exposure(env, x) == 5000
    for dimension in ('tenant', 'account:simulator:sim-account'):
        change_limit(env, x, dimension, approved=5000, ceiling='5000', window='window-2')
    # Even a new window cannot recreate the consumed same-charge entitlement.
    with pytest.raises(KernelError, match='INTENT_ALREADY_CLAIMED'):
        prepare(x, new_root(env, x, financial_window='window-2', case_id='new-case-label'))
    x.provider.seed_payment(x.context['account'], 'another-charge')
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], 'another-charge'))
    candidate = new_root(env, x, financial_window='window-2', charge='another-charge', case_id='other-case')
    challenge = new_challenge()
    other = x.execution.prepare(x.s, *candidate, 'refund_only', str(uuid4()), challenge)
    x.api.approve(x.h, other, challenge, str(uuid4()))
    with pytest.raises(KernelError, match='LIABILITY_CEILING_EXCEEDED'):
        x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': other['bundle']['bundle_id']})
    assert money(env, x, 'tenant', 'window-2') == {'approved': 5000, 'spent': 0, 'held': 0}
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_late_evidence_after_closure_resolves_liability_preserves_disposition_and_spend(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply'); x.broker.dispatch(x.s, x.bundle, 'refund'); close_unknown(x)
    x.provider.processing(x.refund, 'ISSUED')
    view = x.broker.observe(x.s, x.bundle)
    assert view['financial_processing'] == 'ISSUED' and view['disposition'] == 'CLOSED_UNCERTAIN'
    assert view['incident'] and view['execution']['refund'] == 'CONSERVATIVE_SPENT'
    assert exposure(env, x) == 0 and money(env, x)['spent'] == 5000
    x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_stale_quarantine_acknowledgment_cannot_widen_authority(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply'); x.broker.dispatch(x.s, x.bundle, 'refund')
    old = x.api.snapshot(x.h, x.bundle)['financial']
    close_unknown(x)
    with pytest.raises(KernelError, match='EXPOSURE_CHANGED'):
        x.api.command(x.h, 'quarantine_ack', str(uuid4()), {'bundle_id': x.bundle,
            'exposure_digest': old['exposure_digest'], 'expected_revision': old['account']['revision']})
    assert x.api.snapshot(x.h, x.bundle)['financial']['account']['quarantined']
    acknowledge(x)
    assert exposure(env, x) == 5000


def test_two_roots_compete_for_shared_money_and_liability_once(env, tmp_path):
    x = setup(env, tmp_path, financial_cap='5000', liability_ceiling='5000')
    x.provider.seed_payment(x.context['account'], 'race-charge-two')
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], 'race-charge-two'))
    candidate = new_root(env, x, charge='race-charge-two', case_id='case-two')
    challenge = new_challenge()
    second = x.execution.prepare(x.s, *candidate, 'refund_only', str(uuid4()), challenge)
    x.api.approve(x.h, x.snapshot, x.challenge, str(uuid4())); x.api.approve(x.h, second, challenge, str(uuid4()))
    barrier = Barrier(2)
    def reserve(bundle):
        barrier.wait(timeout=10)
        try:
            x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': bundle})
            return 'RESERVED'
        except KernelError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, [x.bundle, second['bundle']['bundle_id']])) == ['LIABILITY_CEILING_EXCEEDED', 'RESERVED']
    assert exposure(env, x) == 5000 and money(env, x, 'tenant')['held'] == 5000
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_bounded_fee_reserves_max_then_spends_only_verified_actual(env, tmp_path):
    x = setup(env, tmp_path, context_updates={'fee_ceiling_minor': '100'}); approve_reserve(x)
    assert money(env, x)['held'] == 5100
    issued(x)  # simulator has zero actual fees
    assert money(env, x)['spent'] == 5000 and money(env, x)['held'] == 0 and exposure(env, x) == 0


def test_unqualified_failure_cannot_release_money(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); x.broker.dispatch(x.s, x.bundle, 'refund')
    observed = x.provider.observe(x.refund, x.snapshot['operations'][0]['manifest']['request'])
    observed.update(state='FAILED', operation_id=x.refund, request_digest=x.snapshot['operations'][0]['request_digest'],
                    binding=x.context, no_remaining_liability=False)
    with pytest.raises(KernelError, match='FINANCIAL_LIABILITY_UNRESOLVED'):
        x.execution.command(x.s, 'observe', str(uuid4()), {'bundle_id': x.bundle, 'observation': observed})
    assert money(env, x)['held'] == exposure(env, x) == 5000


@pytest.mark.parametrize('currency,amount,text', [('JPY', '5000', 'JPY 5000'), ('KWD', '5000', 'KWD 5.000')])
def test_currency_catalog_exponent_and_exact_minor_units(env, tmp_path, currency, amount, text):
    x = setup(env, tmp_path, context_updates={'currency': currency, 'amount_minor': amount}); approve_reserve(x)
    assert text in x.snapshot['bundle']['body']['effects'][1]['request']['body']['text']
    issued(x)
    assert money(env, x)['spent'] == 5000 and x.api.view(x.h, x.bundle)['bank_posting'] == 'UNOBSERVED'
