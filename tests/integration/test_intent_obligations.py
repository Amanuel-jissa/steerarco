"""C2 intent conformance uses independently stored case and template references."""
from copy import deepcopy
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError, semantic_digest
from steerarco.database import KernelError
from steerarco.authority import Authority
from steerarco.evaluation.bundles import Bundles, new_challenge
from steerarco.evaluation.obligations import TEMPLATES, candidate, template_digest
from tests.integration.test_recovery import env, rows, sqlrun
from tests.integration.test_exact_bundles import setup, approve_reserve
from tests.integration.test_entitlement_identity import new_root


def next_case(env, x, workflow='refund_then_notice'):
    charge = 'charge-' + str(uuid4())
    x.provider.seed_payment(x.context['account'], charge)
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], charge))
    return new_root(env, x, charge=charge, workflow=workflow)


def test_reviewed_reference_is_independent_and_diff_names_removed_obligations(env, tmp_path):
    x = setup(env, tmp_path)
    proposed = candidate('refund_only', x.context)
    proposed['terminal_predicates'] = ['refund.created']
    diff = x.api.intent_diff(x.h, x.root, proposed)
    assert diff['decision'] == 'REJECTED' and diff['authorization'] is False
    assert diff['removed_obligations'] == ['effect:notice', 'notice.accepted', 'refund.issued']
    assert diff['reference_digest'] == template_digest('refund_then_notice')
    assert diff['changed_bindings'] == []
    with pytest.raises(ContractError, match='INVALID_EVALUATION_SCHEMA'):
        x.api.intent_diff(x.h, x.root, {**proposed, 'reference': proposed})
    with env['db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE steerarco.reviewed_obligation_templates SET body='{}'")


@pytest.mark.parametrize('change', ['omit_notice', 'create_only_goal'])
def test_actual_prepare_rejects_weaker_candidate_and_rolls_back_occurrence(env, tmp_path, change):
    x = setup(env, tmp_path)
    root, scope, context = next_case(env, x)
    payload = x.execution.prepare_payload(x.s, root, scope, context, 'refund_then_notice', new_challenge())
    if change == 'omit_notice':
        payload['body']['effects'] = payload['body']['effects'][:1]
        payload['body']['workflow'] = 'refund_only'
    else:
        # An unregistered/create-only candidate cannot assert issuance completion.
        payload['body']['workflow'] = 'refund_create_only'
    payload['digest'] = semantic_digest('exact-bundle', payload['body'])
    with pytest.raises(KernelError, match='INTENT_OBLIGATIONS_MISMATCH'):
        x.execution.command(x.s, 'prepare', str(uuid4()), payload)
    assert rows(env, 'SELECT * FROM steerarco.operations WHERE tenant_id=%s AND root_id=%s', (x.h['tenant_id'], root)) == []
    assert rows(env, 'SELECT * FROM steerarco.refund_entitlements WHERE tenant_id=%s AND root_id=%s', (x.h['tenant_id'], root)) == []
    assert x.provider.counts() == {'calls': 0, 'effects': 0}
    good = x.execution.prepare(x.s, root, scope, context, 'refund_then_notice', str(uuid4()), new_challenge())
    assert len(good['operations']) == 2


def test_refund_only_is_accepted_for_its_own_confirmed_intent(env, tmp_path):
    x = setup(env, tmp_path, workflow='refund_only')
    diff = x.api.intent_diff(x.h, x.root, candidate('refund_only', x.context))
    assert diff['decision'] == 'CONFORMS' and diff['removed_obligations'] == []
    approve_reserve(x)
    x.broker.dispatch(x.s, x.bundle, 'refund')
    x.provider.processing(x.refund, 'ISSUED')
    view = x.broker.observe(x.s, x.bundle)
    assert view['goal'] == 'SATISFIED' and view['acceptance']['email'] == 'NOT_REQUIRED'
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


@pytest.mark.parametrize('field,value', [('charge', 'another-charge'), ('account', 'another-account'),
                                      ('contact', 'other@example.invalid'), ('amount_minor', '1')])
def test_binding_changes_cannot_pass_by_matching_the_candidate_itself(env, tmp_path, field, value):
    x = setup(env, tmp_path)
    proposed = candidate('refund_then_notice', {**x.context, field: value})
    diff = x.api.intent_diff(x.h, x.root, proposed)
    assert diff['decision'] == 'REJECTED' and diff['changed_bindings'] == [field]
    observation = x.provider.inspect_case(x.context['case_id'], x.context['eligibility_revision'])
    forged = deepcopy(observation); forged['body']['context'][field] = value
    with pytest.raises(KernelError, match='CASE_EVIDENCE_CONFLICT'):
        x.execution.record_case(x.s, forged)


def test_missing_or_stale_case_evidence_blocks_before_attempt_and_refresh_preserves_meaning(env, tmp_path):
    x = setup(env, tmp_path)
    approve_reserve(x)
    sqlrun(env, "UPDATE steerarco.trusted_case_heads SET valid_until=now()-interval '1 second' WHERE tenant_id=%s", (x.h['tenant_id'],))
    with pytest.raises(KernelError, match='STALE_CASE_EVIDENCE'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    after = x.api.snapshot(x.h, x.bundle)
    assert after['entitlement']['consumed_at'] is None and after['operations'][0]['attempt_count'] == '0'
    x.execution.record_case(x.s, x.provider.inspect_case(x.context['case_id'], x.context['eligibility_revision']))
    x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_stale_case_does_not_disable_reconciliation_of_already_started_effect(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    x.provider.fault(x.refund, 'lose_reply'); x.broker.dispatch(x.s, x.bundle, 'refund')
    sqlrun(env, "UPDATE steerarco.trusted_case_heads SET valid_until=now()-interval '1 second' WHERE tenant_id=%s", (x.h['tenant_id'],))
    x.provider.processing(x.refund, 'ISSUED')
    view = x.broker.observe(x.s, x.bundle)
    assert view['financial_processing'] == 'ISSUED' and view['execution']['refund'] == 'SUCCEEDED'
    financial = x.api.snapshot(x.h, x.bundle)['financial']
    x.api.command(x.h, 'quarantine_ack', str(uuid4()), {'bundle_id': x.bundle,
        'exposure_digest': financial['exposure_digest'], 'expected_revision': financial['account']['revision']})
    with pytest.raises(KernelError, match='STALE_CASE_EVIDENCE'):
        x.broker.dispatch(x.s, x.bundle, 'notice')
    assert x.provider.counts() == {'calls': 1, 'effects': 1}


def test_new_case_revision_invalidates_old_confirmation_without_releasing_right(env, tmp_path):
    x = setup(env, tmp_path); approve_reserve(x)
    updated = {**x.context, 'eligibility_revision': '2', 'amount_minor': '1000'}
    x.provider.seed_case(updated, 'refund_then_notice')
    x.execution.record_case(x.s, x.provider.inspect_case(updated['case_id'], '2'))
    with pytest.raises(KernelError, match='STALE_CASE_EVIDENCE'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    intent = x.api.intent(x.h, x.root)
    assert intent['confirmation']['case_revision'] == '1' and intent['current_case']['revision'] == '2'
    with pytest.raises(KernelError, match='STALE_CASE_EVIDENCE'):
        x.execution.record_case(x.s, x.provider.inspect_case(x.context['case_id'], '1'))
    after = x.api.snapshot(x.h, x.bundle)
    assert after['entitlement']['consumed_at'] is None and after['operations'][0]['attempt_count'] == '0'
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_api_and_broker_cannot_self_confirm_or_replace_reference(env, tmp_path):
    x = setup(env, tmp_path)
    record = x.provider.inspect_case(x.context['case_id'], x.context['eligibility_revision'])
    runtime = Bundles(env['runtime_db'])
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        runtime.record_case(x.s, record)
    original = x.api.intent(x.h, x.root)
    for caller in (runtime, x.execution):
        with pytest.raises(KernelError, match='POLICY_DENIED'):
            caller.confirm_intent(x.h, x.root, original['case']['digest'], template_digest('refund_only'), str(uuid4()))
    assert original == x.api.intent(x.h, x.root)
    # The authority service still cannot substitute a weaker reference for a case.
    root, scope, context = next_case(env, x)
    with pytest.raises(KernelError, match='CONFIRMED_INTENT_MISMATCH'):
        x.api.confirm_intent(x.h, root, x.api.intent(x.h, root)['case']['digest'], template_digest('refund_only'), str(uuid4()))


def test_python_and_sql_catalogue_hashes_are_identical(env):
    for name, reference in TEMPLATES.items():
        row = rows(env, 'SELECT * FROM steerarco.reviewed_obligation_templates WHERE template_id=%s', (name,))[0]
        assert row['body'] == reference
        assert row['digest'] == semantic_digest('template-obligations', reference)


def test_missing_intent_confirmation_blocks_actual_path_and_authority_receipt_is_idempotent(env, tmp_path):
    x = setup(env, tmp_path)
    charge = 'next-' + str(uuid4())
    x.provider.seed_payment(x.context['account'], charge)
    x.execution.record_resolution(x.s, x.provider.resolve(x.context['account'], charge))
    root, scope, context = new_root(env, x, charge=charge, confirm_intent=False)
    with pytest.raises(KernelError, match='INTENT_CONFIRMATION_REQUIRED'):
        x.execution.prepare(x.s, root, scope, context, 'refund_only', str(uuid4()), new_challenge())
    app = Authority(env['db'], [], 'http://localhost:8901', 'http://127.0.0.1:8900')
    body = x.provider.inspect_case(context['case_id'], context['eligibility_revision'])['body']
    p = {'root_id': root, 'expected_revision': '1', 'case_digest': semantic_digest('trusted-case', body),
         'template_digest': template_digest('refund_only')}
    key = str(uuid4())
    first = app.command(x.h, 'intent', 'confirm', key, p)
    assert first == app.command(x.h, 'intent', 'confirm', key, p)
    assert first == app.command(x.h, 'intent', 'confirm', str(uuid4()), p)
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        app.command(x.h, 'intent', 'confirm', key, {**p, 'template_digest': '0' * 64})
    assert x.execution.prepare(x.s, root, scope, context, 'refund_only', str(uuid4()), new_challenge())['bundle']['body']['workflow'] == 'refund_only'
