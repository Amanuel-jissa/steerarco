"""What a paired agent may do now, explained, with a ready task-envelope template.

Operators previously copied client, contact, connection IDs and the connection
revision into every agent prompt by hand. This read-only view assembles them
from state the agent may already read (current scope rules, connection
metadata, installed packages, internal scope anchors). It grants nothing: every
proposal is still checked against the same rules, accepted and confirmed by a
human, and every write or send still needs exact human approval.
"""
from __future__ import annotations

from copy import deepcopy

SCHEMA = 'steerarco.agent_context/1'
PACKAGE = 'service_workflow'
SERVICES = ('gmail', 'google_calendar')
DESTINATIONS = {'gmail': 'https://gmail.googleapis.com', 'google_calendar': 'https://www.googleapis.com'}
EXAMPLES = {
    'gmail.drafts.create': {'recipients': ['<one of designated_recipients>'], 'subject': '<subject>', 'body': '<plain text body>'},
    'gmail.messages.send': {'recipients': ['<one of designated_recipients>'], 'subject': '<subject>', 'body': '<plain text body>'},
    'gmail.messages.list': {'limit': '5'},
    'gmail.messages.get': {'message_id': '<Gmail message id>'},
    'google_calendar.events.list': {'calendar_id': '<designated calendar>', 'limit': '5',
                                    'time_min': '2026-01-01T00:00:00Z', 'time_max': '2026-01-08T00:00:00Z'},
    'google_calendar.events.get': {'calendar_id': '<designated calendar>', 'event_id': '<event id>'},
    'google_calendar.events.create': {'calendar_id': '<designated calendar>', 'title': '<title>', 'description': '<text>',
                                      'start': '2026-01-01T09:00:00Z', 'end': '2026-01-01T09:30:00Z'},
    'google_calendar.events.update': {'calendar_id': '<designated calendar>', 'event_id': '<event id>', 'expected_etag': '<etag>',
                                      'title': '<title>', 'description': '<text>',
                                      'start': '2026-01-01T09:00:00Z', 'end': '2026-01-01T09:30:00Z'},
}
STEPS = [
    'Copy one connection\'s envelope_template exactly and add 1 to 4 intents to payload.intents, each '
    '{"action": <one of permitted_actions>, "arguments": {...}} shaped like the example for that action.',
    'Gmail recipients must come from designated_recipients; calendar_id from designated_calendars.',
    'Call steerarco_propose_task with that envelope. Nothing runs yet: a human accepts, confirms and '
    'approves the exact content in the SteerArco dashboard.',
    'Call steerarco_proposal with the proposal_id until it reports root_id (the operator accepted it). '
    'Then steerarco_submit_action with that root_id: service_workflow.prepare, and after the human approves, '
    'service_workflow.dispatch. The operator can also do both from the dashboard.',
    'If anything is refused, report the code to the human instead of trying variations.',
]


def permission(action: str) -> str:
    if action == 'gmail.messages.send':
        return 'send'
    return 'write' if action.endswith(('.create', '.update')) else 'read'


def build(agent_id, policy, policy_revision, packages, anchors, connections):
    """Pure assembly from already-authorized reads. `connections` are metadata."""
    blocking = []
    package = next((p for p in packages if p.get('name') == PACKAGE and str(p.get('version')) == '1'
                    and p.get('enabled', True) is not False), None)
    if package is None:
        blocking.append('SERVICE_WORKFLOW_PACKAGE_NOT_INSTALLED')
    if policy is None:
        blocking.append('NO_SCOPE_RULES_PUBLISHED')
    elif agent_id not in policy['agents']:
        blocking.append('AGENT_NOT_IN_SCOPE_RULES')
    elif PACKAGE not in policy['packages']:
        blocking.append('PACKAGE_NOT_IN_SCOPE_RULES')
    if not anchors and policy is not None and agent_id in policy['agents']:
        blocking.append('NO_SCOPE_ANCHOR')  # Anchors are shown only to listed agents.
    anchor = anchors[0] if anchors else None
    entries = []
    if policy is not None and agent_id in policy['agents']:
        for metadata in connections:
            service = metadata.get('service')
            if service not in SERVICES:
                continue
            restrictions = metadata['restrictions']
            resources = restrictions['resources']
            actions = [a for a in restrictions['actions']
                       if a in metadata['actions'] and a in policy['actions']
                       and a not in policy['prohibited_actions'] and permission(a) in policy['permissions']]
            recipients = sorted(set(resources.get('recipients', [])) & set(policy['recipients']))
            calendars = sorted(set(resources.get('calendars', [])) & set(policy['calendars']))
            reasons = []
            if metadata.get('state') != 'ACTIVE':
                reasons.append('CONNECTION_NOT_ACTIVE')
            if metadata['account']['id'] not in policy['accounts']:
                reasons.append('ACCOUNT_NOT_IN_SCOPE_RULES')
            if DESTINATIONS[service] not in policy['destinations']:
                reasons.append('DESTINATION_NOT_IN_SCOPE_RULES')
            if not actions:
                reasons.append('NO_PERMITTED_ACTIONS')
            if service == 'gmail' and any(permission(a) != 'read' for a in actions) and not recipients:
                reasons.append('NO_PERMITTED_RECIPIENTS')
            if service == 'google_calendar' and not calendars:
                reasons.append('NO_PERMITTED_CALENDARS')
            entry = {'connection_id': metadata['connection_id'], 'service': service,
                     'account': metadata['account']['id'], 'connection_revision': metadata['revision'],
                     'usable': not reasons, 'reasons': reasons, 'permitted_actions': actions,
                     'designated_recipients': recipients if service == 'gmail' else [],
                     'designated_calendars': calendars if service == 'google_calendar' else [],
                     'argument_examples': {a: deepcopy(EXAMPLES[a]) for a in actions if a in EXAMPLES}}
            if package is not None and anchor is not None:
                entry['envelope_template'] = {
                    'schema_version': 'steerarco.task_envelope/1',
                    'package': {'name': package['name'], 'version': str(package['version']), 'digest': package['digest']},
                    'payload': {'schema_version': 'steerarco.service_workflow.task/1',
                                'client_id': anchor['client_id'], 'contact_id': anchor['contact_id'],
                                'connection_id': metadata['connection_id'],
                                'connection_revision': metadata['revision'], 'service': service,
                                'resources': {'calendars': calendars if service == 'google_calendar' else [],
                                              'recipients': recipients if service == 'gmail' else []},
                                'intents': []}}
            entries.append(entry)
        if not entries:
            blocking.append('NO_CONNECTION_IN_SCOPE_RULES')
        elif not any(entry['usable'] for entry in entries):
            blocking.append('NO_USABLE_CONNECTION')
    limits = None
    if policy is not None:
        limits = {'per_task_budget_ceilings': dict(policy['budgets']),
                  'actions_requiring_review': 'every write and send, plus ' + (', '.join(policy['required_approval']) or 'nothing else'),
                  'deadline': policy['deadline'], 'valid_until': policy['valid_until']}
    return {'schema_version': SCHEMA, 'agent_id': agent_id, 'ready': not blocking, 'blocking': blocking,
            'policy_revision': policy_revision, 'connections': entries, 'limits': limits,
            'how_to': STEPS if not blocking else
            ['Ask the operator to finish setup in the SteerArco dashboard: ' + ', '.join(blocking) + '.'],
            'trust': 'Configuration only; this view grants no authority.'}


def summarize_proposal(row, agent_names):
    """Compact, defensive summary of an untrusted proposal for the dashboard list."""
    envelope = row.get('envelope') if isinstance(row.get('envelope'), dict) else {}
    package = envelope.get('package') if isinstance(envelope.get('package'), dict) else {}
    payload = envelope.get('payload') if isinstance(envelope.get('payload'), dict) else {}
    intents = payload.get('intents') if isinstance(payload.get('intents'), list) else []
    actions, recipients, subjects = [], set(), []
    for intent in intents[:4]:
        if not isinstance(intent, dict):
            continue
        if isinstance(intent.get('action'), str):
            actions.append(intent['action'][:128])
        arguments = intent.get('arguments') if isinstance(intent.get('arguments'), dict) else {}
        for value in arguments.get('recipients', []) if isinstance(arguments.get('recipients'), list) else []:
            if isinstance(value, str):
                recipients.add(value[:254])
        for key in ('subject', 'title'):
            if isinstance(arguments.get(key), str):
                subjects.append(arguments[key][:200])
    text = lambda value: value if isinstance(value, str) else None
    return {'proposal_id': row['proposal_id'], 'state': row['state'], 'root_id': row.get('root_id'),
            'created_at': row.get('created_at'), 'envelope_digest': row.get('envelope_digest'),
            'proposer_id': row.get('proposer_id'), 'proposer_name': agent_names.get(row.get('proposer_id')),
            'package': text(package.get('name')), 'service': text(payload.get('service')),
            'connection_id': text(payload.get('connection_id')),
            'connection_revision': text(payload.get('connection_revision')),
            'actions': actions, 'recipients': sorted(recipients)[:10], 'subjects': subjects}
