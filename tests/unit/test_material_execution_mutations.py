"""Material review mutations, independently of unknown command-key parsing.

Each case starts from the same valid exact-reviewed operation. Binding changes
retain the old approval/hash, as a caller must not manufacture a replacement
approval. Approval-limit cases exercise the trusted record's restrictive bounds;
they do not imply arbitrary callers can modify immutable approval rows.
"""
from copy import deepcopy
import pytest
from steerarco.contracts import ContractError
from steerarco.execution_validation import validate_operation_execution
from tests.unit.test_execution_validation import prepared


@pytest.mark.parametrize('path,value', [
    (('manifest', 'sender_mailbox'), 'other@example.test'),
    (('manifest', 'to'), ['other@example.test']),
    (('manifest', 'cc'), ['other@example.test']),
    (('manifest', 'bcc'), ['other@example.test']),
    (('manifest', 'headers'), {'X-Unapproved': 'changed'}),
    (('manifest', 'subject', 'sha256'), '0' * 64),
    (('manifest', 'body', 'sha256'), '0' * 64),
    (('manifest', 'attachments', 0, 'filename'), 'changed.pdf'),
    (('manifest', 'attachments', 0, 'artifact', 'version_id'), '00000000-0000-4000-8000-000000000001'),
    (('manifest', 'attachments', 0, 'artifact', 'bytes', 'sha256'), '0' * 64),
    (('manifest', 'attachments', 0, 'artifact', 'bytes', 'byte_length'), '1'),
    (('binding', 'action', 'version'), '2'),
    (('binding', 'action', 'digest'), '0' * 64),
    (('binding', 'adapter_config_digest'), '0' * 64),
    (('binding', 'request_digest'), '0' * 64),
    (('binding', 'payload', 'storage_generation'), '00000000-0000-4000-8000-000000000001'),
    (('binding', 'tenant_id'), '00000000-0000-4000-8000-000000000001'),
    (('binding', 'root_id'), '00000000-0000-4000-8000-000000000001'),
    (('binding', 'scope_id'), '00000000-0000-4000-8000-000000000001'),
    (('binding', 'operation_id'), '00000000-0000-4000-8000-000000000001'),
    (('binding', 'node_id'), '00000000-0000-4000-8000-000000000001'),
    (('binding', 'effect_slot'), 'unapproved-slot'),
    (('binding', 'generation'), '2'),
    (('binding', 'contract_revision'), '2'),
    (('binding', 'plan_revision'), '2'),
    (('binding', 'policy_epoch'), '2'),
    (('binding', 'provider_key'), 'sa1-changed'),
    (('plan', 'action', 'adapter', 'version'), '2'),
], ids=lambda value: '.'.join(map(str, value)) if isinstance(value, tuple) else None)
def test_material_operation_change_invalidates_original_approval(path, value):
    operation, contract, approvals, arguments = prepared()
    original = deepcopy(operation)
    validate_operation_execution(operation, contract, approvals, **arguments)
    target = operation
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    assert operation != original
    with pytest.raises(ContractError):
        validate_operation_execution(operation, contract, approvals, **arguments)


@pytest.mark.parametrize('field,value,reason', [
    ('max_attempts', '0', 'APPROVAL_LIMIT_EXCEEDED'),
    ('max_request_bytes', '0', 'APPROVAL_LIMIT_EXCEEDED'),
    ('commit_before', '2000-01-01T00:00:00.000000Z', 'APPROVAL_EXPIRED'),
    ('retry_until', '2000-01-01T00:00:00.000000Z', 'APPROVAL_EXPIRED'),
    ('policy_epoch', '2', 'APPROVAL_BINDING_MISMATCH'),
    ('tenant_id', '00000000-0000-4000-8000-000000000001', 'APPROVAL_BINDING_MISMATCH'),
    ('operation_id', '00000000-0000-4000-8000-000000000001', 'APPROVAL_REQUIRED'),
])
def test_exact_approval_limits_deadlines_and_identity_fail_closed(field, value, reason):
    operation, contract, approvals, arguments = prepared()
    validate_operation_execution(operation, contract, approvals, **arguments)
    approvals[0][field] = value
    with pytest.raises(ContractError, match=reason):
        validate_operation_execution(operation, contract, approvals, **arguments)


@pytest.mark.parametrize('state,uncertain,expected_flags,pending', [
    ('RETAINED', False, ['RECOVERY_PENDING', 'RETAINED_OBLIGATIONS'], True),
    ('RETAINED', True, ['UNCERTAIN_EFFECT', 'RECOVERY_PENDING', 'RETAINED_OBLIGATIONS'], True),
    ('ABANDONED_BY_OWNER', False, ['ABANDONED_RECOVERY'], False),
    ('ABANDONED_BY_OWNER', True, ['UNCERTAIN_EFFECT', 'ABANDONED_RECOVERY'], False),
])
def test_run_projection_preserves_retained_abandoned_and_unknown_health(state, uncertain, expected_flags, pending):
    from steerarco.api import Application
    from steerarco.contracts import validate_record
    from steerarco.fixtures import child_id, fixture_id
    tenant = fixture_id('a', 'tenant')
    root = child_id(tenant, 'run-projection-test')
    obligation = child_id(root, 'obligation')
    operation = child_id(root, 'uncertain')
    app = Application.__new__(Application)
    row = {'health_flags': [], 'lifecycle': 'QUIESCENT', 'outcome': 'SUCCEEDED', 'next_event_seq': '4'}
    snapshot = {
        'operations': [{'operation_id': operation, 'state': 'OUTCOME_UNKNOWN', 'slot_name': 'other'}] if uncertain else [],
        'obligations': [{'obligation_id': obligation, 'state': state}],
        'budgets': [],
    }
    app.root = lambda identity, requested_root: (row, snapshot)
    result = app.run({'tenant_id': tenant}, root)
    validate_record(result, 'RunState')
    assert result['outcome'] == 'SUCCEEDED'
    assert result['health_flags'] == expected_flags
    assert result['unresolved_obligation_ids'] == ([obligation] if pending else [])
    assert result['unresolved_operation_ids'] == ([operation] if uncertain else [])
    assert 'CLEAN' not in result['health_flags']


def test_native_rejects_missing_required_input():
    from steerarco.native_validator import validate_ir
    from tests.unit.test_semantics import concrete_fixture
    domain, manifest, ir, action, arguments = concrete_fixture()
    validate_ir(ir, domain, manifest, [action], **arguments)
    del ir['nodes'][0]['bindings']['message']
    with pytest.raises(ContractError, match='MISSING_INPUT'):
        validate_ir(ir, domain, manifest, [action], **arguments)


def test_native_rejects_two_producers_for_one_input():
    from steerarco.contracts import semantic_digest
    from steerarco.native_validator import validate_ir
    from tests.unit.test_semantics import concrete_fixture
    domain, manifest, ir, action, arguments = concrete_fixture()
    prepare = deepcopy(action)
    prepare.update(action={'name': 'mail.prepare', 'version': '1', 'digest': 'f' * 64},
                   inputs=[], outputs=deepcopy(action['inputs']), parameter_types={},
                   precondition={'op': 'and', 'args': []}, modeled_effects=[], effect_class='PURE')
    domain['actions'].append(prepare['action'])
    ir['domain_digest'] = semantic_digest('domain', domain)
    send = ir['nodes'][0]
    sources = []
    for identifier in ('00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002'):
        source = deepcopy(send)
        source.update(node_id=identifier, action=prepare['action'], inputs=[], outputs=prepare['outputs'],
                      bindings={}, guard={'op': 'and', 'args': []}, effect_slot=None)
        sources.append(source)
    send['bindings']['message'] = {'kind': 'output', 'node_id': sources[0]['node_id'], 'port': 'message'}
    ir['nodes'] = sources + [send]
    edges = [{'from_node': source['node_id'], 'from_port': 'message', 'to_node': send['node_id'],
              'to_port': 'message', 'kind': 'DATA', 'condition': 'SUCCEEDED'} for source in sources]
    ir['edges'] = edges[:1]
    # One explanatory producer is valid; adding the second is the sole defect.
    assert validate_ir(ir, domain, manifest, [action, prepare], concrete=False).valid
    ir['edges'] = edges
    with pytest.raises(ContractError, match='MULTIPLE_PRODUCERS'):
        validate_ir(ir, domain, manifest, [action, prepare], **arguments)
