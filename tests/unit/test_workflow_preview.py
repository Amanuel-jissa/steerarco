"""Explanation traverses the validated program under explicit synthetic facts."""
import json
from pathlib import Path

import pytest
from steerarco.contracts import ContractError
from steerarco.evaluation.blocks import template
from steerarco.evaluation.workflow_preview import preview


@pytest.mark.parametrize('scenario,terminal', [
    ('issued', 'terminal.success'), ('pending', 'terminal.pause'),
    ('refund_failed', 'terminal.failed'), ('refund_unknown', 'terminal.pause'),
    ('notice_failed', 'terminal.failed'), ('notice_unknown', 'terminal.pause'),
    ('source_unknown', 'terminal.pause'),
])
def test_simulation_explains_each_reference_outcome_without_authority(scenario, terminal):
    result=preview(template('refund_then_notice'),scenario,'5000')
    assert result['terminal']==terminal
    assert result['provider_calls']=='0' and result['creates_authority'] is False
    assert all(step['synthetic'] for step in result['trace'])
    if scenario in ('pending','refund_failed','refund_unknown','source_unknown'):
        assert not any(step['block']=='notice.send' for step in result['trace'])


def test_customer_guard_changes_explanation_before_any_primary_effect():
    program=json.loads(Path('fixtures/evaluation/workflows/amount_guard_variation.json').read_text())
    guard=next(n for n in program['nodes'] if n['block']['name']=='policy.amount_at_most')
    guard['config']['maximum_minor']='5000'
    allowed=preview(program,'issued','5000');denied=preview(program,'issued','5001')
    assert allowed['terminal']=='terminal.success'
    assert denied['terminal']=='terminal.failed'
    assert not any(s['block'] in ('refund.create','notice.send') for s in denied['trace'])


def test_invalid_program_or_simulation_fact_is_refused_before_explanation():
    program=template('refund_only')
    next(n for n in program['nodes'] if n['id']=='refund')['outcomes'].pop('unknown')
    with pytest.raises(ContractError,match='MISSING_OUTCOME_HANDLER'): preview(program,'issued','1')
    with pytest.raises(ContractError,match='INVALID_SIMULATION_SCENARIO'): preview(template('refund_only'),'live','1')
    with pytest.raises(ContractError): preview(template('refund_only'),'issued','9223372036854775808')
