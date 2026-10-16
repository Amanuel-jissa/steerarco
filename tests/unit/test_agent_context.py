"""The agent setup view explains authority without granting any."""
from copy import deepcopy

import pytest

from steerarco import agent_context
from steerarco.domains import resolve
from steerarco.package_registry import validate_envelope

AGENT = '11111111-1111-4111-8111-111111111111'
CONNECTION = '22222222-2222-4222-8222-222222222222'
ME = 'designated@example.test'
PACKAGE = {'name': 'service_workflow', 'version': '1', 'enabled': True,
           'digest': None}
ANCHOR = {'client_id': '33333333-3333-4333-8333-333333333333', 'contact_id': '44444444-4444-4444-8444-444444444444'}


@pytest.fixture
def package():
    from steerarco.domains import package_digest
    return {**PACKAGE, 'digest': package_digest(resolve('service_workflow', '1').manifest())}


def policy(**changes):
    value = {'schema_version': 'steerarco.scope_rules/1', 'name': 'Codex with Gmail',
             'agents': [AGENT], 'connections': [CONNECTION], 'packages': ['service_workflow'],
             'actions': ['gmail.drafts.create', 'gmail.messages.send', 'task.observe'], 'accounts': [ME],
             'repositories': [], 'calendars': [], 'document_ids': [], 'recipients': [ME],
             'destinations': ['https://gmail.googleapis.com'], 'permissions': ['read', 'write', 'send'],
             'budgets': {'read_calls': '10', 'write_ops': '4', 'send_ops': '1', 'attempt_calls': '12', 'app_egress_bytes': '262144'},
             'valid_from': None, 'valid_until': None, 'deadline': None, 'required_approval': [], 'prohibited_actions': []}
    value.update(changes)
    return value


def connection(**changes):
    value = {'connection_id': CONNECTION, 'service': 'gmail', 'revision': '3', 'state': 'ACTIVE',
             'account': {'id': ME, 'display_name': ME},
             'actions': ['gmail.messages.list', 'gmail.messages.get', 'gmail.drafts.create', 'gmail.messages.send'],
             'restrictions': {'actions': ['gmail.drafts.create', 'gmail.messages.send'],
                              'resources': {'accounts': [ME], 'recipients': [ME, 'other@example.test'],
                                            'repositories': [], 'calendars': []}}}
    value.update(changes)
    return value


def test_ready_context_carries_a_template_that_validates_once_intents_are_added(package):
    view = agent_context.build(AGENT, policy(), '7', [package], [ANCHOR], [connection()])
    assert view['ready'] and view['blocking'] == []
    [entry] = view['connections']
    assert entry['usable'] and entry['connection_revision'] == '3'
    assert entry['permitted_actions'] == ['gmail.drafts.create', 'gmail.messages.send']
    assert entry['designated_recipients'] == [ME]  # Only recipients both rules and connection allow.
    envelope = deepcopy(entry['envelope_template'])
    envelope['payload']['intents'] = [{'action': 'gmail.drafts.create',
                                       'arguments': {'recipients': [ME], 'subject': 'Hello', 'body': 'Hi\n'}}]
    assert validate_envelope(envelope)['payload']['connection_id'] == CONNECTION
    assert view['limits']['per_task_budget_ceilings']['send_ops'] == '1'


@pytest.mark.parametrize('rules,expected', [
    (None, 'NO_SCOPE_RULES_PUBLISHED'),
    (policy(agents=[]), 'AGENT_NOT_IN_SCOPE_RULES'),
    (policy(packages=[]), 'PACKAGE_NOT_IN_SCOPE_RULES'),
    (policy(connections=[]), 'NO_CONNECTION_IN_SCOPE_RULES'),
])
def test_blocking_reasons_name_the_missing_setup_step(package, rules, expected):
    connections = [connection()] if rules is not None and rules['connections'] else []
    view = agent_context.build(AGENT, rules, '7', [package], [ANCHOR], connections)
    assert not view['ready'] and expected in view['blocking']
    assert expected in view['how_to'][0]


@pytest.mark.parametrize('rules,metadata,reason', [
    (policy(), connection(state='REVOKED'), 'CONNECTION_NOT_ACTIVE'),
    (policy(accounts=[]), connection(), 'ACCOUNT_NOT_IN_SCOPE_RULES'),
    (policy(destinations=[]), connection(), 'DESTINATION_NOT_IN_SCOPE_RULES'),
    (policy(permissions=['read']), connection(), 'NO_PERMITTED_ACTIONS'),
    (policy(recipients=['nobody@example.test']), connection(), 'NO_PERMITTED_RECIPIENTS'),
    (policy(prohibited_actions=['gmail.drafts.create', 'gmail.messages.send']), connection(), 'NO_PERMITTED_ACTIONS'),
])
def test_unusable_connections_explain_why(package, rules, metadata, reason):
    view = agent_context.build(AGENT, rules, '7', [package], [ANCHOR], [metadata])
    [entry] = view['connections']
    assert not entry['usable'] and reason in entry['reasons'] and 'NO_USABLE_CONNECTION' in view['blocking']


def test_send_needs_send_permission_and_connection_restriction(package):
    view = agent_context.build(AGENT, policy(permissions=['read', 'write']), '7', [package], [ANCHOR], [connection()])
    assert view['connections'][0]['permitted_actions'] == ['gmail.drafts.create']
    narrowed = connection(restrictions={'actions': ['gmail.drafts.create'], 'resources': {'accounts': [ME], 'recipients': [ME], 'repositories': [], 'calendars': []}})
    view = agent_context.build(AGENT, policy(), '7', [package], [ANCHOR], [narrowed])
    assert view['connections'][0]['permitted_actions'] == ['gmail.drafts.create']


def test_missing_package_or_anchor_blocks_and_omits_template():
    view = agent_context.build(AGENT, policy(), '7', [], [], [connection()])
    assert {'SERVICE_WORKFLOW_PACKAGE_NOT_INSTALLED', 'NO_SCOPE_ANCHOR'} <= set(view['blocking'])
    assert 'envelope_template' not in view['connections'][0]


def test_github_connections_are_not_offered_to_the_service_workflow(package):
    github = connection(service='github')
    view = agent_context.build(AGENT, policy(), '7', [package], [ANCHOR], [github])
    assert view['connections'] == [] and 'NO_CONNECTION_IN_SCOPE_RULES' in view['blocking']


def test_proposal_summary_is_defensive_about_untrusted_envelopes():
    row = {'proposal_id': 'p', 'state': 'WAITING_REVIEW', 'root_id': None, 'proposer_id': AGENT,
           'envelope': {'package': {'name': 'service_workflow'}, 'payload': {
               'service': 'gmail', 'connection_id': CONNECTION, 'connection_revision': '3',
               'intents': [{'action': 'gmail.messages.send', 'arguments': {'recipients': [ME, 7], 'subject': 'x' * 500}},
                           'not-an-intent', {'action': 9, 'arguments': []}]}}}
    summary = agent_context.summarize_proposal(row, {AGENT: 'Codex on MacBook'})
    assert summary['proposer_name'] == 'Codex on MacBook' and summary['actions'] == ['gmail.messages.send']
    assert summary['recipients'] == [ME] and len(summary['subjects'][0]) == 200
    assert agent_context.summarize_proposal({'proposal_id': 'q', 'state': 'BOUND', 'envelope': 'junk'}, {})['actions'] == []


def test_suggested_rules_follow_the_connection_and_stay_narrow():
    from steerarco.scope_rules import suggested_policy
    drafts = connection(restrictions={'actions': ['gmail.drafts.create'], 'resources': {
        'accounts': [ME], 'recipients': [ME], 'repositories': [], 'calendars': []}})
    rules = suggested_policy(AGENT, 'Codex on MacBook', drafts)
    assert rules['actions'] == ['gmail.drafts.create', 'task.observe'] and rules['permissions'] == ['read', 'write']
    assert rules['budgets']['send_ops'] == '0' and rules['budgets']['write_ops'] == '4'
    assert rules['agents'] == [AGENT] and rules['connections'] == [CONNECTION] and rules['recipients'] == [ME]
    assert rules['name'] == 'Codex on MacBook with Gmail ' + ME
    both = suggested_policy(AGENT, None, connection())
    assert both['permissions'] == ['read', 'send', 'write'] and both['budgets']['send_ops'] == '1'
    assert both['recipients'] == sorted([ME, 'other@example.test'])
    calendar = connection(service='google_calendar', actions=['google_calendar.events.create'],
                          restrictions={'actions': ['google_calendar.events.create'], 'resources': {
                              'accounts': [ME], 'recipients': [], 'repositories': [], 'calendars': ['team-calendar']}})
    rules = suggested_policy(AGENT, 'Claude', calendar)
    assert rules['calendars'] == ['team-calendar'] and rules['destinations'] == ['https://www.googleapis.com']
    assert rules['recipients'] == []
    # The draft is exactly what the context then reports as usable.
    from steerarco.domains import package_digest
    package = {**PACKAGE, 'digest': package_digest(resolve('service_workflow', '1').manifest())}
    assert agent_context.build(AGENT, both, '2', [package], [ANCHOR], [connection()])['ready']


@pytest.mark.parametrize('metadata,code', [(connection(service='github'), 'UNSUPPORTED_SERVICE'),
                                           (connection(state='REVOKED'), 'CONNECTION_NOT_USABLE'),
                                           (connection(actions=[]), 'CONNECTION_NOT_USABLE')])
def test_suggested_rules_refuse_unusable_connections(metadata, code):
    from steerarco.contracts import ContractError
    from steerarco.scope_rules import suggested_policy
    with pytest.raises(ContractError, match=code):
        suggested_policy(AGENT, 'Codex', metadata)
