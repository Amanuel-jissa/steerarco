"""Material PDDL/execution agreement and truthful lifecycle projections."""
from copy import deepcopy

import pytest

from steerarco.contracts import ContractError
from steerarco.domains import invoice
from steerarco.domains.invoice.gateway import InvoiceAdapter
from steerarco.tool_gateway import lifecycle_status, require_compiled_equivalence
from test_execution_validation import prepared


def test_invoice_import_matches_persisted_execution_with_stable_operation():
    operation, contract, _, _ = prepared()
    original = deepcopy(operation['plan']['ir'])
    proposal, report = InvoiceAdapter(None)._pddl(operation, contract, approved=True)
    assert report.concrete and report.quantities['send_ops'] == '1'
    assert proposal['plan_id'] != original['plan_id']
    assert proposal['nodes'][0]['effect_slot'] != original['nodes'][0]['effect_slot']
    assert operation['plan']['ir'] == original


@pytest.mark.parametrize('change', [
    lambda ir: ir.__setitem__('contract_digest', '0' * 64),
    lambda ir: ir['nodes'][0]['bindings']['message'].__setitem__('object_id', '00000000-0000-0000-0000-000000000001'),
    lambda ir: ir['nodes'][0]['action'].__setitem__('digest', '0' * 64),
    lambda ir: ir['nodes'][0].__setitem__('guard', {'op': 'not', 'arg': {'op': 'and', 'args': []}}),
    lambda ir: ir['nodes'][0].__setitem__('conditional', True),
    lambda ir: ir['nodes'][0].__setitem__('effect_slot', None),
    lambda ir: ir.__setitem__('segment_goal', {'op': 'and', 'args': []}),
    lambda ir: ir['edges'].append({'from_node': ir['nodes'][0]['node_id'],
        'to_node': ir['nodes'][0]['node_id'], 'from_port': None, 'to_port': None,
        'kind': 'CONTROL', 'condition': 'SUCCEEDED'}),
])
def test_changed_execution_semantics_do_not_match_imported_proposal(change):
    operation, contract, _, _ = prepared()
    proposal, _ = InvoiceAdapter(None)._pddl(operation, contract)
    executed = deepcopy(operation['plan']['ir'])
    change(executed)
    with pytest.raises(ContractError, match='COMPILED_EXECUTION_MISMATCH'):
        require_compiled_equivalence(proposal, executed, invoice.actions())


def test_equivalence_does_not_rename_immutable_operation_slot():
    operation, contract, _, _ = prepared()
    operation['plan']['ir']['nodes'][0]['effect_slot'] = 'replacement-send'
    with pytest.raises(ContractError, match='COMPILED_EXECUTION_MISMATCH'):
        InvoiceAdapter(None)._pddl(operation, contract)


@pytest.mark.parametrize('lifecycle,outcome,fallback,expected', [
    ('DRAFT', 'UNDECIDED', 'READY', 'WAITING_CONFIRMATION'),
    ('STOP_REQUESTED', 'CANCELLED', 'SUCCEEDED', 'CANCELLED'),
    ('PAUSED_EVIDENCE', 'UNDECIDED', 'READY', 'BLOCKED'),
    ('QUIESCENT', 'FAILED', 'READY', 'BLOCKED'),
    ('CONFIRMED', 'UNDECIDED', 'WAITING_REVIEW', 'WAITING_REVIEW'),
])
def test_domain_status_cannot_hide_root_state(lifecycle, outcome, fallback, expected):
    root = {'lifecycle': lifecycle, 'outcome': outcome, 'health_flags': []}
    assert lifecycle_status(root, {'operations': []}, fallback) == expected


def test_cancelled_root_still_reports_uncertain_effect():
    root = {'lifecycle': 'STOP_REQUESTED', 'outcome': 'CANCELLED', 'health_flags': []}
    assert lifecycle_status(root, {'operations': [{'state': 'OUTCOME_UNKNOWN'}]}, 'CANCELLED') == 'UNCERTAIN'
    root['health_flags'] = ['UNCERTAIN_EFFECT']
    assert lifecycle_status(root, {'operations': [{'state': 'SUCCEEDED'}]}, 'SUCCEEDED') == 'UNCERTAIN'
