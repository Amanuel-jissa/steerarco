"""Material PDDL/execution agreement and truthful lifecycle projections."""
from copy import deepcopy

import pytest

from steerarco.contracts import ContractError
from steerarco.domains import invoice
from steerarco.domains.invoice.gateway import InvoiceAdapter
from datetime import datetime, timedelta, timezone

from steerarco.tool_gateway import attempt_in_flight, lifecycle_status, require_compiled_equivalence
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


def _lease(seconds):
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return moment.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def test_live_attempt_is_in_flight_and_expired_or_unleased_attempt_is_uncertain():
    root = {'lifecycle': 'CONFIRMED', 'outcome': 'UNDECIDED', 'health_flags': []}
    live = {'state': 'ATTEMPT_STARTED', 'lease_expires_at': _lease(10)}
    assert attempt_in_flight(live)
    assert lifecycle_status(root, {'operations': [live]}, 'UNCERTAIN') == 'IN_FLIGHT'
    for stale in ({'state': 'ATTEMPT_STARTED', 'lease_expires_at': _lease(-1)},
                  {'state': 'ATTEMPT_STARTED', 'lease_expires_at': None},
                  {'state': 'ATTEMPT_STARTED', 'lease_expires_at': 'not-a-time'},
                  {'state': 'ATTEMPT_STARTED'},
                  {'state': 'OUTCOME_UNKNOWN', 'lease_expires_at': _lease(10)}):
        assert not attempt_in_flight(stale)
        assert lifecycle_status(root, {'operations': [stale]}, 'READY') == 'UNCERTAIN'
    # One genuinely uncertain effect outranks another that is still running.
    mixed = [live, {'state': 'OUTCOME_UNKNOWN'}]
    assert lifecycle_status(root, {'operations': mixed}, 'READY') == 'UNCERTAIN'
    # A recorded uncertain effect is never hidden by a live lease.
    root['health_flags'] = ['UNCERTAIN_EFFECT']
    assert lifecycle_status(root, {'operations': [live]}, 'READY') == 'UNCERTAIN'


def test_invoice_dispatch_in_progress_is_not_reported_uncertain():
    root = {'lifecycle': 'RUNNING', 'outcome': 'UNDECIDED', 'health_flags': []}
    op = {'slot_name': 'invoice-send-primary', 'operation_id': 'op', 'state': 'ATTEMPT_STARTED',
          'lease_expires_at': _lease(10)}
    class App:
        def root(self, identity, root_id):
            return root, {'operations': [op], 'approvals': [{'operation_id': 'op'}]}
    assert InvoiceAdapter(App()).status({}, 'root', {})['status'] == 'IN_FLIGHT'
    op['lease_expires_at'] = _lease(-5)
    assert InvoiceAdapter(App()).status({}, 'root', {})['status'] == 'UNCERTAIN'


def test_cancelled_root_still_reports_uncertain_effect():
    root = {'lifecycle': 'STOP_REQUESTED', 'outcome': 'CANCELLED', 'health_flags': []}
    assert lifecycle_status(root, {'operations': [{'state': 'OUTCOME_UNKNOWN'}]}, 'CANCELLED') == 'UNCERTAIN'
    root['health_flags'] = ['UNCERTAIN_EFFECT']
    assert lifecycle_status(root, {'operations': [{'state': 'SUCCEEDED'}]}, 'SUCCEEDED') == 'UNCERTAIN'
