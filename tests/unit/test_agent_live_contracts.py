"""Published agent contracts admit implemented packages without granting scope."""
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
import pytest

from steerarco.contracts import ContractError
from steerarco.domains import issue_triage, service_workflow
from tests.unit.test_connected_arguments import fixture as connected_fixture


ROOT = Path(__file__).resolve().parents[2]
BASE = 'https://contracts.steerarco.test/'
DOCUMENT = json.loads((ROOT / 'contracts/agent-openapi.json').read_text())
REGISTRY = Registry().with_resources([
    (BASE + 'agent-openapi.json', Resource.from_contents(DOCUMENT, default_specification=DRAFT202012)),
    (BASE + 'kernel.schema.json', Resource.from_contents(json.loads((ROOT / 'contracts/kernel.schema.json').read_text()))),
])


def validate(name, value):
    Draft202012Validator({'$ref': BASE + 'agent-openapi.json#/components/schemas/' + name},
        registry=REGISTRY, format_checker=FormatChecker()).validate(value)


def service_payload(service, action, arguments):
    return {'schema_version': 'steerarco.service_workflow.task/1',
        'client_id': str(uuid4()), 'contact_id': str(uuid4()), 'connection_id': str(uuid4()),
        'connection_revision': '1', 'service': service,
        'resources': {'calendars': ['designated-calendar'] if service == 'google_calendar' else [],
                      'recipients': ['designated@example.test'] if service == 'gmail' else []},
        'intents': [{'action': action, 'arguments': arguments}]}


SERVICE_CASES = [
    ('gmail', 'gmail.messages.list', {'limit': '20', 'query': 'label:inbox'}),
    ('gmail', 'gmail.messages.get', {'message_id': 'designated123'}),
    ('gmail', 'gmail.drafts.create', {'recipients': ['designated@example.test'], 'subject': 'Test', 'body': ''}),
    ('gmail', 'gmail.messages.send', {'recipients': ['designated@example.test'], 'subject': 'Test', 'body': 'Exact approved body'}),
    ('google_calendar', 'google_calendar.events.list', {'calendar_id': 'designated-calendar', 'limit': '20',
        'time_min': '2026-10-04T12:00:00Z', 'time_max': '2026-10-05T12:00:00Z'}),
    ('google_calendar', 'google_calendar.events.get', {'calendar_id': 'designated-calendar', 'event_id': 'event123'}),
    ('google_calendar', 'google_calendar.events.create', {'calendar_id': 'designated-calendar', 'title': 'Test',
        'description': '', 'start': '2026-10-04T12:00:00Z', 'end': '2026-10-04T13:00:00Z'}),
    ('google_calendar', 'google_calendar.events.update', {'calendar_id': 'designated-calendar', 'event_id': 'event123',
        'expected_etag': '"confirmed-version"', 'title': 'Test', 'description': '',
        'start': '2026-10-04T12:00:00Z', 'end': '2026-10-04T13:00:00Z'}),
]


def test_contract_version_and_agent_graph_security():
    assert DOCUMENT['info']['version'] == '1.1.0'
    graph = DOCUMENT['paths']['/agent/tasks/{root}/graph']['get']
    assert graph['security'] == DOCUMENT['paths']['/agent/tasks/{root}']['get']['security']
    for schema in DOCUMENT['components']['schemas'].values():
        Draft202012Validator.check_schema(schema)
    assert {'humanSession': [], 'csrf': []} in DOCUMENT['paths']['/agent/tasks/{root}/approve']['post']['security']
    assert not any('agentBearer' in security for security in DOCUMENT['paths']['/agent/tasks/{root}/approve']['post']['security'])


@pytest.mark.parametrize('payload', [
    {'schema_version': 'steerarco.invoice.task/1', 'profile': 'qualified_fake'},
    {'schema_version': 'steerarco.internal_report.task/1', 'title': 'Report', 'content': 'Original content'},
])
def test_legacy_payload_and_action_shapes_remain_compatible(payload):
    envelope = {'schema_version': 'steerarco.task_envelope/1',
        'package': {'name': 'invoice' if 'invoice' in payload['schema_version'] else 'internal_report',
                    'version': '1', 'digest': 'a' * 64}, 'payload': payload}
    validate('TaskEnvelope', envelope)
    for action in ('invoice.prepare', 'invoice.dispatch', 'report.prepare', 'report.update'):
        validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': action, 'arguments': {}})
    validate('ExactApproval', {'binding_digest': 'a' * 64, 'challenge': 'b' * 64})
    validate('ExactApproval', {'binding_digest': 'a' * 64, 'plan_digest': 'c' * 64, 'challenge': 'b' * 64})


def test_issue_payload_prepare_and_dispatch_match_implemented_package():
    _, payload, _, _, _ = connected_fixture()
    assert issue_triage.validate_payload(payload) == payload
    validate('IssueTriagePayload', payload)
    validate('TaskEnvelope', {'schema_version': 'steerarco.task_envelope/1',
        'package': {'name': 'issue_triage', 'version': '1', 'digest': 'a' * 64}, 'payload': payload})
    validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': 'issue_triage.prepare',
        'arguments': {'intents': payload['intents']}})
    validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': 'issue_triage.dispatch', 'arguments': {}})
    repository = payload['repository']
    for action, arguments in [
        ('github.repositories.get', {'repository': repository}),
        ('github.issues.list', {'repository': repository, 'limit': '20'}),
        ('github.issues.get', {'repository': repository, 'issue_number': '1'}),
        ('github.issues.create', {'repository': repository, 'title': 'Test', 'body': 'Exact content'}),
        ('github.issues.update', {'repository': repository, 'issue_number': '1', 'title': 'Test', 'body': 'Exact content',
            'expected_updated_at': '2026-10-04T12:00:00Z'}),
    ]:
        current = {**payload, 'intents': [{'action': action, 'arguments': arguments}]}
        assert issue_triage.validate_payload(current) == current
        validate('IssueTriagePayload', current)


@pytest.mark.parametrize('service,action,arguments', SERVICE_CASES)
def test_every_implemented_service_action_has_typed_contract(service, action, arguments):
    payload = service_payload(service, action, arguments)
    assert service_workflow.validate_payload(payload) == payload
    validate('ServiceWorkflowPayload', payload)
    validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': 'service_workflow.prepare',
        'arguments': {'intents': payload['intents']}})
    validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': 'service_workflow.dispatch', 'arguments': {}})


@pytest.mark.parametrize('mutate', [
    lambda p: p.update(credentials={'access_token': 'forged'}),
    lambda p: p.update(intents=p['intents'] * 5),
    lambda p: p['intents'][0].update(action='provider.proxy'),
    lambda p: p['intents'][0]['arguments'].update(attendees=['invented@example.test']),
    lambda p: p.update(service='gmail'),
])
def test_contract_rejects_provider_proxy_credentials_unbounded_and_invitational_fields(mutate):
    payload = service_payload(*SERVICE_CASES[6]); mutate(payload)
    with pytest.raises(ValidationError): validate('ServiceWorkflowPayload', payload)
    with pytest.raises(ContractError): service_workflow.validate_payload(payload)


def test_contract_structure_cannot_grant_new_resources_or_dispatch_payload_override():
    _, payload, _, _, _ = connected_fixture()
    altered = deepcopy(payload['intents']); altered[0]['arguments']['repository'] = 'other/repository'
    # Shape validation is deliberately not confirmed task authority.
    validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': 'issue_triage.prepare',
        'arguments': {'intents': altered}})
    with pytest.raises(ContractError, match='RESOURCE_OUTSIDE_CONFIRMED_SCOPE'):
        issue_triage.validate_intents(altered, payload)
    with pytest.raises(ValidationError):
        validate('ActionProposal', {'schema_version': 'steerarco.action_proposal/1', 'action': 'issue_triage.dispatch',
            'arguments': {'intents': payload['intents']}})


def test_connected_approval_and_graph_use_exact_existing_operation_identity_and_ir():
    _, _, operation, _, _ = connected_fixture()
    selection = {'operation_id': operation['operation_id'], 'binding_digest': operation['binding_digest'], 'challenge': 'b' * 64}
    validate('ExactApproval', {'reviews': [selection]})
    for invalid in ({'reviews': []}, {'reviews': [selection] * 5},
                    {'reviews': [{**selection, 'approved': True}]}, {'reviews': [selection], 'max_attempts': '99'}):
        with pytest.raises(ValidationError): validate('ExactApproval', invalid)
    ir = operation['plan']['ir']
    validate('ExecutionGraph', ir)
    validate('ExecutionGraph', {'plans': [ir]})
    validate('ExecutionGraph', {'root_id': operation['root_id'], 'plans': [ir], 'order': [operation['operation_id']],
        'source': 'immutable independently validated operation IR'})
    with pytest.raises(ValidationError):
        validate('ExecutionGraph', {'root_id': operation['root_id'], 'plans': [{'schema_version': 'agent.plan/1'}],
            'order': [operation['operation_id']], 'source': 'immutable independently validated operation IR'})
