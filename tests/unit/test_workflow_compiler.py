"""Compiler and independently replayed facts, including adversarial programs."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from steerarco.contracts import ContractError
from steerarco.evaluation.blocks import PALETTE, node, output, reference, template
from steerarco.evaluation.workflows import compile_workflow, authority_diff
from steerarco.evaluation.workflow_native import verify_program, verify_concrete_segment


def item(p, id_):
    return next(n for n in p['nodes'] if n['id'] == id_)


@pytest.mark.parametrize('name', ['refund_only', 'refund_then_notice'])
def test_templates_have_all_handlers_observed_goals_and_same_pinned_palette(name):
    p = template(name); result = compile_workflow(p)
    assert result['validation']['valid'] and result['validation']['authorization'] is False
    assert result['maximum_costs']['write_ops'] == '1'
    assert result['maximum_costs']['send_ops'] == ('1' if name == 'refund_then_notice' else '0')
    assert 'unknown_outcomes' in result['front_panel']['mandatory_fields']
    assert {s['kind'] for s in result['segments']} >= {'HUMAN', 'OBSERVE', 'EFFECT'}
    assert all(n['block']['digest'] == PALETTE[n['block']['name']]['digest'] for n in p['nodes'])


def test_customer_structural_variation_uses_existing_blocks_and_changes_immutable_meaning():
    old = compile_workflow(template('refund_then_notice'))
    p = json.loads(Path('fixtures/evaluation/workflows/amount_guard_variation.json').read_text())
    new = compile_workflow(p); diff = authority_diff(old, new)
    assert new['digest'] != old['digest']
    assert diff['added_nodes'] == ['guard', 'guard_denied'] and diff['changed_nodes'] == ['inspect']
    assert diff['removed_obligations'] == [] and diff['authorization'] is False
    assert new['maximum_costs'] == old['maximum_costs']


def test_layout_and_serialization_order_cannot_change_executable_meaning():
    p = template('refund_then_notice'); digest = compile_workflow(p)['digest']
    p['nodes'].reverse()
    assert compile_workflow(p)['digest'] == digest
    with pytest.raises(ContractError, match='INVALID_WORKFLOW_SCHEMA'):
        compile_workflow({**p, 'layout': {'refund': {'x': '100', 'y': '200'}}})


@pytest.mark.parametrize('mutation,code', [
    (lambda p: item(p, 'refund')['outcomes'].pop('unknown'), 'MISSING_OUTCOME_HANDLER'),
    (lambda p: item(p, 'refund')['outcomes'].update(done='refund'), 'WORKFLOW_CYCLE'),
    (lambda p: item(p, 'refund')['outcomes'].update(done='missing'), 'DANGLING_OUTCOME'),
    (lambda p: item(p, 'refund')['block'].update(digest='0' * 64), 'UNREVIEWED_BLOCK'),
    (lambda p: item(p, 'refund')['inputs'].update(approval=output('render', 'notice')), 'TYPE_OR_PROVENANCE_MISMATCH'),
    (lambda p: item(p, 'prepare')['inputs'].update(payment=output('observe', 'issued')), 'TYPE_OR_PROVENANCE_MISMATCH'),
    (lambda p: item(p, 'inspect')['outcomes'].update(unknown='render'), 'UNAVAILABLE_PATH_INPUT'),
    (lambda p: item(p, 'approve')['outcomes'].update(declined='refund'), 'UNAVAILABLE_PATH_INPUT'),
    (lambda p: item(p, 'observe')['outcomes'].update(pending='notify'), 'UNAVAILABLE_PATH_INPUT'),
    (lambda p: item(p, 'pending')['config'].update(resume='refund'), 'UNSAFE_RESUME_POINT'),
    (lambda p: item(p, 'observe')['config'].update(max_reads='0'), 'OBSERVATION_BOUND_REQUIRED'),
    (lambda p: item(p, 'observe')['config'].update(max_reads='33'), 'OBSERVATION_BOUND_REQUIRED'),
    (lambda p: p['budgets'].update(read_calls='1'), 'WORKFLOW_BUDGET_EXCEEDED'),
    (lambda p: p['controls']['case'].update(source='agent_proposal'), 'INVALID_WORKFLOW_SCHEMA'),
    (lambda p: p.update(code='import os'), 'INVALID_WORKFLOW_SCHEMA'),
    (lambda p: item(p, 'refund')['config'].update(url='https://arbitrary.invalid'), 'INVALID_BLOCK_CONFIG'),
    (lambda p: item(p, 'complete')['config'].clear(), 'INVALID_BLOCK_CONFIG'),
])
def test_invalid_programs_cannot_compile(mutation, code):
    p = template('refund_then_notice'); mutation(p)
    if code == 'UNAVAILABLE_PATH_INPUT':
        # Remove disconnected terminals so this case reaches the path proof.
        by_id = {n['id']: n for n in p['nodes']}; reachable = set(); pending = [p['entry']]
        while pending:
            id_ = pending.pop()
            if id_ not in reachable:
                reachable.add(id_); pending.extend(by_id[id_]['outcomes'].values())
        p['nodes'] = [n for n in p['nodes'] if n['id'] in reachable]
    with pytest.raises(ContractError, match=code):
        compile_workflow(p)


def test_untrusted_agent_content_can_be_displayed_but_cannot_enter_control_port():
    p = template('refund_only')
    p['controls']['proposal'] = {'type': 'Text', 'provenance': 'UNTRUSTED', 'sensitivity': 'PUBLIC', 'source': 'agent_proposal'}
    p['nodes'].append(node('note', 'content.note', {'text': {'control': 'proposal'}}, {'done': 'confirm'}))
    p['entry'] = 'note'
    assert compile_workflow(p)['validation']['valid']
    item(p, 'confirm')['inputs']['case'] = output('note', 'text')
    with pytest.raises(ContractError, match='TYPE_OR_PROVENANCE_MISMATCH'):
        compile_workflow(p)


def test_independent_validator_rejects_false_goal_even_without_compiler():
    p = template('refund_only')
    item(p, 'refund')['outcomes']['done'] = 'complete'
    with pytest.raises(ContractError, match='UNOBSERVED_SUCCESS_PREDICATE'):
        verify_program(p)
    p = template('refund_only')
    p['controls']['case'].update(source='agent_proposal')
    with pytest.raises(ContractError, match='NATIVE_UNTRUSTED_CONTROL'):
        verify_program(p)


def test_future_output_or_wrong_branch_input_is_not_concrete_evidence():
    p = template('refund_then_notice')
    item(p, 'render')['outcomes']['done'] = 'notify'
    # Native traversal must reject the future approval/issuance, regardless of
    # which compiler precheck rejects the unreachable preparation nodes first.
    with pytest.raises(ContractError, match='UNAVAILABLE_PATH_INPUT'):
        verify_program(p)


def test_effect_cycles_and_primary_multiplicity_are_rejected():
    p = template('refund_only'); second = deepcopy(item(p, 'refund')); second['id'] = 'refund_again'
    item(p, 'refund')['outcomes']['done'] = 'refund_again'; p['nodes'].append(second)
    with pytest.raises(ContractError, match='UNSUPPORTED_EFFECT_MULTIPLICITY'):
        compile_workflow(p)
    with pytest.raises(ContractError, match='REPEATED_PRIMARY_EFFECT'):
        verify_program(p)
