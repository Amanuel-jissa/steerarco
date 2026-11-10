"""Concrete validator consumes actual encrypted exact-bundle resources."""
from copy import deepcopy

import pytest

from steerarco.contracts import ContractError, canonical, semantic_digest
from steerarco.evaluation.blocks import template
from steerarco.evaluation.workflows import compile_workflow
from steerarco.evaluation.workflow_native import verify_concrete_segment
from tests.integration.test_recovery import env
from tests.integration.test_exact_bundles import setup, approve_reserve


def test_concrete_validator_recomputes_prepared_control_and_request_commitments(env, tmp_path):
    x = setup(env, tmp_path)
    compiled = compile_workflow(template('refund_then_notice'))
    bundle = x.snapshot['bundle']
    payloads = {e['role']: x.execution.store.read(x.h['tenant_id'], e['payload_resource_id'])
                for e in bundle['body']['effects']}
    with pytest.raises(ContractError, match='CONCRETE_APPROVAL_REQUIRED'):
        verify_concrete_segment(compiled['program'], 'refund', x.context, bundle, payloads, x.snapshot)
    approve_reserve(x)
    snapshot = x.api.snapshot(x.h, x.bundle)
    with pytest.raises(ContractError, match='CONCRETE_ISSUANCE_REQUIRED'):
        verify_concrete_segment(compiled['program'], 'notify', x.context, bundle, payloads, snapshot)
    x.broker.dispatch(x.s, x.bundle, 'refund')
    x.provider.processing(x.refund, 'ISSUED'); x.broker.observe(x.s, x.bundle)
    snapshot = x.api.snapshot(x.h, x.bundle)
    for node, role in [('refund', 'refund'), ('notify', 'notice')]:
        result = verify_concrete_segment(compiled['program'], node, x.context, bundle, payloads, snapshot)
        assert result['valid'] and result['authorization'] is False
        effect = next(e for e in bundle['body']['effects'] if e['role'] == role)
        assert result['request_digest'] == effect['request_digest']
    with pytest.raises(ContractError, match='CONCRETE_BINDING_MISMATCH'):
        verify_concrete_segment(compiled['program'], 'refund', {**x.context, 'amount_minor': '1'}, bundle, payloads, snapshot)
    with pytest.raises(ContractError, match='CONCRETE_REQUEST_MISMATCH'):
        verify_concrete_segment(compiled['program'], 'notify', x.context, bundle, {**payloads, 'notice': b'changed'}, snapshot)
    forged = deepcopy(bundle)
    forged['body']['effects'][0]['request']['body']['amount_minor'] = '1'
    forged['body']['effects'][0]['request_digest'] = semantic_digest('exact-request', forged['body']['effects'][0]['request'])
    with pytest.raises(ContractError, match='CONCRETE_REQUEST_MISMATCH'):
        verify_concrete_segment(compiled['program'], 'refund', x.context, forged,
                                {**payloads, 'refund': canonical(forged['body']['effects'][0]['request'])}, snapshot)
    assert x.provider.counts() == {'calls': 1, 'effects': 1}
