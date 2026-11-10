"""C7: real final-admission compatibility and immutable prior verification."""
from uuid import uuid4

import pytest

from steerarco.contracts import ContractError
from steerarco.database import KernelError
from steerarco.evaluation.bundles import Bundles, BundleBroker, new_challenge
from steerarco.evaluation.runtime import installed, VERIFIERS
from steerarco.evaluation.simulator import Simulator
from tests.integration.test_exact_bundles import setup, approve_reserve
from tests.integration.test_entitlement_identity import new_root
from tests.integration.test_financial_exposure import money, exposure
from tests.integration.test_recovery import env, ledger


def upgrade(env, x):
    runtime = installed('2')
    x.api.configure_runtime(x.h, runtime)
    execution = Bundles(env['bundle_broker_dsn'], env['store'], runtime=runtime)
    broker = BundleBroker(execution, Simulator(x.provider.path, runtime=runtime))
    return execution, broker


def test_upgrade_blocks_unstarted_work_in_broker_and_final_sql_without_consumption(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    execution, broker = upgrade(env, x)
    before = x.api.snapshot(x.h, x.bundle)
    with pytest.raises(ContractError, match='ADAPTER_REPREPARATION_REQUIRED'):
        broker.dispatch(x.s, x.bundle, 'refund')
    # A stale still-running broker must also fail at SQL final admission.
    with pytest.raises(KernelError, match='ADAPTER_REPREPARATION_REQUIRED'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    after = x.api.snapshot(x.h, x.bundle)
    assert after['operations'][0]['state'] == 'RESERVED' and after['operations'][0]['attempt_count'] == '0'
    assert after['entitlement']['consumed_at'] is None
    assert before['budgets'] == after['budgets'] and money(env, x)['held'] == 5000
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    assert x.api.view(x.h, x.bundle)['compatibility'] == 'REPREPARATION_REQUIRED'


def test_upgrade_after_start_uses_original_verifier_without_new_refund(env, tmp_path, monkeypatch):
    x = setup(env, tmp_path, workflow='refund_only'); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply'); x.broker.dispatch(x.s, x.bundle, 'refund')
    execution, broker = upgrade(env, x)
    before = x.api.snapshot(x.h, x.bundle)
    broker.dispatch(x.s, x.bundle, 'refund')
    # The current adapter's own verification entry is deliberately unusable.
    monkeypatch.setattr(broker.provider, 'verify', lambda *_: pytest.fail('Current verifier must not reinterpret old work'))
    x.provider.processing(x.refund, 'ISSUED')
    view = broker.observe(x.s, x.bundle)
    assert view['goal'] == 'SATISFIED' and view['execution']['refund'] == 'SUCCEEDED'
    assert before['entitlement']['consumed_at'] == x.api.snapshot(x.h, x.bundle)['entitlement']['consumed_at']
    assert x.provider.counts() == {'calls': 1, 'effects': 1} and exposure(env, x) == 0


def test_missing_pinned_verifier_retains_unknown_and_all_exposure(env, tmp_path, monkeypatch):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply'); x.broker.dispatch(x.s, x.bundle, 'refund')
    execution, broker = upgrade(env, x)
    digest = x.snapshot['operations'][0]['manifest']['request']['verifier_digest']
    monkeypatch.delitem(VERIFIERS, digest)
    reads = ledger(env, x.scope, 'read_calls')['spent']
    with pytest.raises(ContractError, match='PINNED_VERIFIER_UNAVAILABLE'):
        broker.observe(x.s, x.bundle)
    assert x.api.snapshot(x.h, x.bundle)['operations'][0]['state'] == 'OUTCOME_UNKNOWN'
    assert ledger(env, x.scope, 'read_calls')['spent'] == reads
    assert money(env, x)['held'] == exposure(env, x) == 5000
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_authorized_unstarted_repreparation_preserves_identity_and_requires_new_approval(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    original = x.api.snapshot(x.h, x.bundle)['entitlement']
    execution, broker = upgrade(env, x)
    candidate = new_root(env, x, workflow='refund_then_notice')
    root, scope, context = candidate
    authorization = {'old_bundle_id': x.bundle, 'root_id': root, 'scope_id': scope}
    challenge = new_challenge()
    payload = {**execution.prepare_payload(x.s, root, scope, context, 'refund_then_notice', challenge), 'old_bundle_id': x.bundle}
    with pytest.raises(KernelError, match='REPREPARATION_AUTHORIZATION_REQUIRED'):
        execution.command(x.s, 'reprepare', str(uuid4()), payload)
    x.api.command(x.h, 'authorize_reprepare', str(uuid4()), authorization)
    key = str(uuid4()); replacement = execution.command(x.s, 'reprepare', key, payload)
    assert execution.command(x.s, 'reprepare', key, payload)['bundle']['bundle_id'] == replacement['bundle']['bundle_id']
    new_id = replacement['bundle']['bundle_id']
    assert replacement['approval'] is None and replacement['entitlement']['intent_id'] == original['intent_id']
    assert replacement['entitlement']['canonical_charge'] == original['canonical_charge']
    assert replacement['entitlement']['consumed_at'] is None
    assert {o['state'] for o in x.api.snapshot(x.h, x.bundle)['operations']} == {'CANCELLED_NO_ATTEMPT'}
    assert money(env, x)['held'] == 0 and x.provider.counts() == {'calls': 0, 'effects': 0}
    with pytest.raises(KernelError, match='APPROVAL_REQUIRED'):
        x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': new_id})
    x.api.approve(x.h, replacement, challenge, str(uuid4()))
    x.api.command(x.h, 'reserve', str(uuid4()), {'bundle_id': new_id})
    assert broker.dispatch(x.s, new_id, 'refund')['execution']['refund'] == 'SUCCEEDED'
    assert x.provider.effect_requests()[0]['headers']['x-steerarco-simulator-version'] == '2'
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_started_occurrence_cannot_be_replaced_by_upgrade(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'refuse'); x.broker.dispatch(x.s, x.bundle, 'refund')
    upgrade(env, x); root, scope, context = new_root(env, x, workflow='refund_then_notice')
    with pytest.raises(KernelError, match='CONSUMED_INTENT_CANNOT_REPREPARE'):
        x.api.command(x.h, 'authorize_reprepare', str(uuid4()), {'old_bundle_id': x.bundle, 'root_id': root, 'scope_id': scope})
    assert x.provider.counts() == {'calls': 1, 'effects': 0}
