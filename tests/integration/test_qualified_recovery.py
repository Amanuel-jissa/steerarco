"""REQ-24/26: complete predicates and notice readback without mutation replay."""
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest

from steerarco.database import KernelError
from steerarco.evaluation.bundles import Bundles
from tests.integration.test_recovery import env, ledger, sqlrun
from tests.integration.test_exact_bundles import setup, approve_reserve, issued
from tests.integration.test_workflow_runtime import published_job, at_refund, request


def unknown_notice(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x); issued(x)
    x.provider.fault(x.notice, 'lose_reply')
    result = x.broker.dispatch(x.s, x.bundle, 'notice')
    assert result['acceptance']['email'] == 'OUTCOME_UNKNOWN'
    return x


def close_notice(x):
    snap = x.api.snapshot(x.h, x.bundle)
    return x.api.recovery(x.h, 'close_notice_unknown', str(uuid4()), {
        'bundle_id': x.bundle, 'exposure_digest': snap['financial']['exposure_digest'],
        'reason': 'Synthetic owner closure; delivery and acceptance remain unknown'})


def test_complete_refresh_that_invalidates_amount_never_substitutes_approved_bytes(env, tmp_path):
    x = published_job(env, tmp_path); at_refund(x)
    original = deepcopy(x.snapshot['bundle'])
    x.provider.payment_state(x.context['account'], x.context['charge'], refundable_minor='4000')
    x.broker.refresh_payment(x.s, x.bundle)
    with pytest.raises(KernelError, match='PAYMENT_PREDICATE_FALSE'):
        x.execution.admit(x.s, str(uuid4()), request(x), object())
    assert x.provider.counts()['calls'] == 0
    assert x.api.snapshot(x.h, x.bundle)['bundle'] == original
    assert x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at'] is None
    # A later complete fact satisfies the same predicate; it cannot edit bytes.
    x.provider.payment_state(x.context['account'], x.context['charge'], refundable_minor='6000')
    x.broker.refresh_payment(x.s, x.bundle)
    x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.effect_requests()[0]['body']['amount_minor'] == '5000'
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


@pytest.mark.parametrize('case,reason', [('expired', 'STALE_PAYMENT_EVIDENCE'),
    ('incomplete', 'INCOMPLETE_PAYMENT_EVIDENCE'), ('currency', 'PAYMENT_PREDICATE_FALSE'),
    ('conflicting', 'PAYMENT_EVIDENCE_CONFLICT')])
def test_stale_partial_wrong_currency_and_conflicting_evidence_block_before_consumption(env, tmp_path, case, reason):
    x = published_job(env, tmp_path); at_refund(x)
    if case == 'expired':
        sqlrun(env, "UPDATE steerarco.payment_eligibility SET valid_until=now()-interval '1 second' WHERE tenant_id=%s", (x.h['tenant_id'],))
    else:
        if case != 'conflicting':
            x.provider.payment_state(x.context['account'], x.context['charge'], refundable_minor='5000',
                                     currency='JPY' if case == 'currency' else 'USD')
        observed = x.provider.resolve(x.context['account'], x.context['charge'])
        if case == 'incomplete':
            observed['eligibility']['complete'] = False
        if case == 'conflicting':
            observed['eligibility']['refundable_minor'] = '1'
        x.execution.record_resolution(x.s, observed)
    with pytest.raises(KernelError, match=reason):
        x.execution.admit(x.s, str(uuid4()), request(x), object())
    snap = x.api.snapshot(x.h, x.bundle)
    assert snap['entitlement']['consumed_at'] is None and snap['operations'][0]['attempt_count'] == '0'
    assert x.provider.counts()['calls'] == 0


def test_payment_refresh_receipt_cannot_repeat_provider_read_or_change_key_content(env, tmp_path):
    x = published_job(env, tmp_path); at_refund(x); key = str(uuid4())
    before = x.provider.read_counts()['payment']
    x.broker.refresh_payment(x.s, x.bundle, key)
    x.broker.refresh_payment(x.s, x.bundle, key)
    assert x.provider.read_counts()['payment'] == before + 1
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        x.execution.recovery(x.s, 'payment_refresh_admit', key, {'bundle_id': x.bundle, 'verifier_digest': '0' * 64})


def test_lost_notice_reply_reconciles_acceptance_and_replayed_read_never_sends(env, tmp_path):
    x = unknown_notice(env, tmp_path); key = str(uuid4())
    before = x.provider.read_counts()['record']
    result = x.broker.observe_notice(x.s, x.bundle, key)
    assert result['acceptance']['email'] == 'SUCCEEDED' and result['goal'] == 'SATISFIED'
    assert result['email_delivery'] == result['bank_posting'] == 'UNOBSERVED'
    assert ledger(env, x.scope, 'send_ops') == {'approved': 1, 'held': 0, 'spent': 1}
    assert x.broker.observe_notice(x.s, x.bundle, key) == result
    assert x.provider.read_counts()['record'] == before + 1
    x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts() == {'calls': 2, 'effects': 2}


@pytest.mark.parametrize('missing', [True, False])
def test_absent_or_mismatched_notice_readback_keeps_unknown_send_hold(env, tmp_path, monkeypatch, missing):
    x = unknown_notice(env, tmp_path)
    record = x.provider.read_record(x.notice)
    with monkeypatch.context() as patch:
        patch.setattr(x.provider, 'read_record', lambda _: None if missing else {**record, 'request_bytes': b'wrong'})
        result = x.broker.observe_notice(x.s, x.bundle)
    assert result['acceptance']['email'] == 'OUTCOME_UNKNOWN'
    assert ledger(env, x.scope, 'send_ops')['held'] == 1
    assert x.provider.counts() == {'calls': 2, 'effects': 2}


def test_notice_conservative_closure_preserves_unknown_then_late_acceptance_preserves_closure(env, tmp_path):
    x = unknown_notice(env, tmp_path)
    close_notice(x)
    closed = x.api.view(x.h, x.bundle)
    assert closed['disposition'] == 'CLOSED_UNCERTAIN' and closed['acceptance']['email'] == 'UNKNOWN'
    assert closed['goal'] == 'UNKNOWN' and closed['financial_processing'] == 'ISSUED'
    assert ledger(env, x.scope, 'send_ops')['spent'] == 1 and ledger(env, x.scope, 'send_ops')['held'] == 0
    late = x.broker.observe_notice(x.s, x.bundle)
    assert late['disposition'] == 'CLOSED_UNCERTAIN' and late['goal'] == 'SATISFIED'
    assert late['acceptance']['email'] == 'SUCCEEDED' and late['email_delivery'] == 'UNOBSERVED'
    assert ledger(env, x.scope, 'send_ops')['spent'] == 1
    x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts() == {'calls': 2, 'effects': 2}


def test_notice_reconciliation_survives_stop_and_actual_api_cannot_close(env, tmp_path):
    x = unknown_notice(env, tmp_path)
    env['db'].command(x.h['tenant_id'], x.h['principal_id'], 'cancel', str(uuid4()), {'root_id': x.root})
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        Bundles(env['runtime_db']).recovery(x.h, 'close_notice_unknown', str(uuid4()), {'bundle_id': x.bundle})
    with pytest.raises(KernelError, match='AUTHORITY_SERVICE_REQUIRED'):
        x.execution.recovery(x.s, 'close_notice_unknown', str(uuid4()), {'bundle_id': x.bundle})
    with pytest.raises(KernelError, match='EXPOSURE_CHANGED'):
        x.api.recovery(x.h, 'close_notice_unknown', str(uuid4()), {'bundle_id': x.bundle, 'exposure_digest': '0' * 64, 'reason': 'stale review'})
    result = x.broker.observe_notice(x.s, x.bundle)
    assert result['disposition'] == 'STOPPED' and result['acceptance']['email'] == 'SUCCEEDED'
    assert x.provider.counts() == {'calls': 2, 'effects': 2}


def test_notice_observation_wrong_operation_and_conflicting_provider_identity(env, tmp_path):
    x = unknown_notice(env, tmp_path)
    x.broker.observe_notice(x.s, x.bundle)
    op = x.api.snapshot(x.h, x.bundle)['operations'][1]
    body = {'bundle_id': x.bundle, 'operation_id': x.refund, 'request_digest': op['request_digest'],
        'provider_id': 'different-provider-record', 'verifier_digest': op['manifest']['request']['verifier_digest'],
        'evidence': {'state': 'ACCEPTED'}}
    with pytest.raises(KernelError, match='OBSERVATION_BINDING_MISMATCH'):
        x.execution.recovery(x.s, 'notice_record', str(uuid4()), body)
    x.execution.recovery(x.s, 'notice_record', str(uuid4()), {**body, 'operation_id': x.notice})
    assert x.api.view(x.h, x.bundle)['incident'] is True
    assert x.provider.counts() == {'calls': 2, 'effects': 2}
