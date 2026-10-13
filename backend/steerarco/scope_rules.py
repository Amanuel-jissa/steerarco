"""Typed restriction editor over the existing immutable tenant policy versions.

Rules only subtract authority. Preview is data, never a capability or approval.
Root bindings freeze the accepted restriction revision; changing tenant policy
invalidates existing operation approvals and cannot broaden those root bindings.
The kernel still owns scopes, ancestor accounting, validation and exact review.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import re
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .contracts import ContractError, canonical, uint63, validate_record
from .database import DIMENSIONS, KernelError, wire


SCHEMA = 'steerarco.scope_rules/1'
LIST_FIELDS = ('agents', 'connections', 'packages', 'actions', 'accounts',
               'repositories', 'calendars', 'document_ids', 'recipients',
               'destinations', 'permissions', 'required_approval', 'prohibited_actions')
POLICY_FIELDS = frozenset(('schema_version', 'name', 'budgets', 'valid_from',
                           'valid_until', 'deadline', *LIST_FIELDS))
PROPOSAL_FIELDS = frozenset(('action', 'permission', 'agent_id', 'connection_id',
                             'package', 'account', 'repository', 'calendar',
                             'document_ids', 'recipients', 'destinations', 'deadline', 'costs'))


def _time(value):
    if (not isinstance(value, str) or len(value) > 40 or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value)):
        raise ContractError('INVALID_RULE_TIME')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.tzinfo is None:
            raise ValueError()
        return result.astimezone(timezone.utc)
    except ValueError as exc:
        raise ContractError('INVALID_RULE_TIME') from exc


def _strings(value, field):
    if (not isinstance(value, list) or len(value) > 100
            or any(not isinstance(v, str) or not v or len(v) > 2048
                   or '*' in v or any(ord(c) < 32 for c in v) for v in value)
            or len(set(value)) != len(value)):
        raise ContractError('INVALID_RULE_LIST', field)
    if field in ('agents', 'connections', 'document_ids'):
        try:
            for item in value:
                if str(UUID(item)) != item:
                    raise ValueError()
        except ValueError as exc:
            raise ContractError('INVALID_RULE_ID', field) from exc
    return sorted(value)


def validate_policy(value):
    if not isinstance(value, dict) or set(value) != POLICY_FIELDS or value.get('schema_version') != SCHEMA:
        raise ContractError('UNSUPPORTED_SCOPE_RULE')
    if not isinstance(value['name'], str) or not 1 <= len(value['name']) <= 128:
        raise ContractError('INVALID_RULE_NAME')
    result = deepcopy(value)
    for field in LIST_FIELDS:
        result[field] = _strings(value[field], field)
    if set(result['permissions']) - {'read', 'write', 'send'}:
        raise ContractError('UNSUPPORTED_SCOPE_PERMISSION')
    if 'docs.restore' in result['prohibited_actions'] or 'docs.restore' in result['required_approval']:
        raise ContractError('UNSUPPORTED_RECOVERY_SCOPE_RULE')
    if set(result['required_approval']) & {'model.request', 'task.observe'}:
        raise ContractError('UNSUPPORTED_APPROVAL_RULE')
    if not isinstance(value['budgets'], dict) or set(value['budgets']) != set(DIMENSIONS):
        raise ContractError('UNSUPPORTED_SCOPE_BUDGET')
    for quantity in value['budgets'].values():
        uint63(quantity)
    for field in ('valid_from', 'valid_until', 'deadline'):
        if value[field] is not None:
            _time(value[field])
    if (value['valid_from'] is not None and value['valid_until'] is not None
            and _time(value['valid_from']) >= _time(value['valid_until'])):
        raise ContractError('INVALID_RULE_WINDOW')
    if len(canonical(result)) > 65536:
        raise ContractError('RULE_SIZE_LIMIT')
    return result


def validate_proposal(value):
    if (not isinstance(value, dict) or not {'action', 'permission'} <= set(value)
            or set(value) - PROPOSAL_FIELDS):
        raise ContractError('UNSUPPORTED_SCOPE_PROPOSAL')
    result = deepcopy(value)
    for field, item in value.items():
        if field in ('document_ids', 'recipients', 'destinations'):
            result[field] = _strings(item, field)
        elif field == 'deadline':
            _time(item)
        elif field == 'costs':
            if not isinstance(item, dict) or set(item) - set(DIMENSIONS):
                raise ContractError('UNSUPPORTED_SCOPE_BUDGET')
            for amount in item.values():
                uint63(amount)
        elif (not isinstance(item, str) or not 1 <= len(item) <= 2048
              or '*' in item or any(ord(c) < 32 for c in item)):
            raise ContractError('INVALID_SCOPE_PROPOSAL')
        elif field in ('agent_id', 'connection_id'):
            try:
                if str(UUID(item)) != item:
                    raise ValueError()
            except ValueError as exc:
                raise ContractError('INVALID_RULE_ID', field) from exc
    if result['permission'] not in ('read', 'write', 'send'):
        raise ContractError('UNSUPPORTED_SCOPE_PERMISSION')
    if len(canonical(result)) > 65536:
        raise ContractError('RULE_SIZE_LIMIT')
    return result


def evaluate(policy, proposal, *, now):
    """Pure explanation of restrictions; deliberately does not check authority."""
    proposal = validate_proposal(proposal)
    reasons = []
    if policy is None:
        reasons.append('MISSING_POLICY_AUTHORITY')
        return {'decision': 'DENIED', 'reason_codes': reasons,
                'required_approval': False, 'authorization': False}
    policy = validate_policy(policy)
    at = _time(now) if isinstance(now, str) else now
    action = proposal['action']
    if action in policy['prohibited_actions']:
        reasons.append('HARD_DENIAL')
    if action not in policy['actions']:
        reasons.append('ACTION_OUTSIDE_POLICY')
    if proposal['permission'] not in policy['permissions']:
        reasons.append('PERMISSION_OUTSIDE_POLICY')
    singular = {'agent_id': 'agents', 'connection_id': 'connections', 'package': 'packages',
                'account': 'accounts', 'repository': 'repositories', 'calendar': 'calendars'}
    for field, restriction in singular.items():
        if field in proposal and proposal[field] not in policy[restriction]:
            reasons.append(field.upper()+'_OUTSIDE_POLICY')
    for field in ('document_ids', 'recipients', 'destinations'):
        if not set(proposal.get(field, [])) <= set(policy[field]):
            reasons.append(field.upper()+'_OUTSIDE_POLICY')
    if policy['valid_from'] is not None and at < _time(policy['valid_from']):
        reasons.append('POLICY_WINDOW_NOT_OPEN')
    if policy['valid_until'] is not None and at >= _time(policy['valid_until']):
        reasons.append('POLICY_WINDOW_CLOSED')
    if policy['deadline'] is not None and at >= _time(policy['deadline']):
        reasons.append('POLICY_DEADLINE_EXPIRED')
    if 'deadline' in proposal:
        if at >= _time(proposal['deadline']):
            reasons.append('TASK_DEADLINE_EXPIRED')
        for field in ('deadline', 'valid_until'):
            if policy[field] is not None and _time(proposal['deadline']) > _time(policy[field]):
                reasons.append('TASK_DEADLINE_OUTSIDE_POLICY')
    for dimension, amount in proposal.get('costs', {}).items():
        if uint63(amount) > uint63(policy['budgets'][dimension]):
            reasons.append('BUDGET_CAP_EXCEEDED:'+dimension)
    review = action in policy['required_approval'] or proposal['permission'] in ('write', 'send')
    return {'decision': 'DENIED' if reasons else ('REVIEW_REQUIRED' if review else 'PERMITTED'),
            'reason_codes': list(dict.fromkeys(reasons)), 'required_approval': review,
            'authorization': False}


def narrow_contract(contract, policy):
    """Compile constraints into the original typed contract without new ledgers."""
    value = deepcopy(validate_record(deepcopy(contract), 'Contract'))
    policy = validate_policy(policy)
    for dimension in DIMENSIONS:
        value['budgets'][dimension] = str(min(uint63(value['budgets'][dimension]),
                                             uint63(policy['budgets'][dimension])))
    scope = value['scope']
    # Recovery retains its separately confirmed original authority; forward
    # rules cannot transform restoration into an ordinary provider write.
    scope['allowed_actions'] = [action for action in scope['allowed_actions']
        if (action['name'] in policy['actions'] and action['name'] not in policy['prohibited_actions'])
        or action['name'] == 'docs.restore']
    for field in ('to', 'cc', 'bcc'):
        scope[field] = [recipient for recipient in scope[field] if recipient in policy['recipients']]
    scope['document_ids'] = [doc for doc in scope['document_ids'] if doc in policy['document_ids']]
    bound = [_time(value['deadline'])]
    bound.extend(_time(policy[field]) for field in ('deadline', 'valid_until') if policy[field] is not None)
    value['deadline'] = min(bound).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
    return validate_record(value, 'Contract')


SUGGESTED_DESTINATIONS = {'gmail': 'https://gmail.googleapis.com', 'google_calendar': 'https://www.googleapis.com'}


def suggested_policy(agent_id, agent_name, connection):
    """Narrow rules for one agent on one connection, for the operator to review.

    Operators previously typed every field of the structured editor by hand.
    This fills it from the connection's own restrictions; it is only a draft:
    nothing changes until the operator saves it as a new policy revision.
    Rules apply to the whole tenant, so the draft replaces earlier rules.
    """
    from .agent_context import permission
    service = connection['service']
    if service not in SUGGESTED_DESTINATIONS:
        raise ContractError('UNSUPPORTED_SERVICE')
    restrictions = connection['restrictions']
    actions = [a for a in restrictions['actions'] if a in connection['actions']]
    if connection.get('state') != 'ACTIVE' or not actions:
        raise ContractError('CONNECTION_NOT_USABLE')
    resources = restrictions['resources']
    writes = any(permission(a) == 'write' for a in actions)
    sends = any(permission(a) == 'send' for a in actions)
    label = (agent_name or 'Agent')[:60] + ' with ' + {'gmail': 'Gmail', 'google_calendar': 'Google Calendar'}[service]
    return validate_policy({
        'schema_version': SCHEMA, 'name': (label + ' ' + connection['account']['id'])[:128],
        'agents': [agent_id], 'connections': [connection['connection_id']], 'packages': ['service_workflow'],
        'actions': sorted(set(actions) | {'task.observe'}), 'accounts': [connection['account']['id']],
        'repositories': [], 'calendars': sorted(resources.get('calendars', [])) if service == 'google_calendar' else [],
        'document_ids': [], 'recipients': sorted(resources.get('recipients', [])) if service == 'gmail' else [],
        'destinations': [SUGGESTED_DESTINATIONS[service]],
        'permissions': sorted({'read'} | {permission(a) for a in actions}),
        # Per-task ceilings; each task is further limited to its own intents.
        'budgets': {'read_calls': '10', 'write_ops': '4' if writes else '0', 'send_ops': '1' if sends else '0',
                    'attempt_calls': '12', 'app_egress_bytes': '262144'},
        'valid_from': None, 'valid_until': None, 'deadline': None, 'required_approval': [], 'prohibited_actions': []})


class ScopeRules:
    def __init__(self, application):
        self.app = application
        self.db = application.db

    def _call(self, identity, function, *args):
        if function not in ('scope_rules_read', 'scope_rules_command'):
            raise ValueError('UNSUPPORTED_COMMAND')
        try:
            with self.db.connection(str(UUID(identity['tenant_id'])), str(UUID(identity['principal_id']))) as conn:
                marks = ','.join('%s' for _ in args)
                result = conn.execute(f'SELECT steerarco.{function}({marks}) AS result', args).fetchone()
                return wire(result['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation,
                psycopg.errors.NumericValueOutOfRange, psycopg.errors.NotNullViolation) as exc:
            raise KernelError('INVALID_SCHEMA') from exc
        except psycopg.errors.InsufficientPrivilege as exc:
            raise KernelError('POLICY_DENIED') from exc

    def current(self, identity):
        return self._call(identity, 'scope_rules_read', 'policy', None)

    def read(self, identity, path):
        if path == '/policies':
            return self.current(identity)
        if path == '/templates':
            return {'templates': self._call(identity, 'scope_rules_read', 'templates', None)}
        match = re.fullmatch(r'/policies/suggestion/([0-9a-f-]{36})/([0-9a-f-]{36})', path)
        if match:
            if identity.get('kind') != 'HUMAN':
                raise ContractError('POLICY_DENIED')
            agent_id, connection_id = str(UUID(match[1])), str(UUID(match[2]))
            agent = next((a for a in self.app.enrollment.read(identity, '/agents')['agents']
                          if a['agent_id'] == agent_id and a['status'] == 'ACTIVE'), None)
            if agent is None:
                raise ContractError('AGENT_NOT_ACTIVE')
            connection = self.app.services.read(identity, '/connections/' + connection_id)
            current = self.current(identity)
            return {'policy': suggested_policy(agent_id, agent['name'], connection),
                    'replaces_revision': current['revision'], 'replaces_existing': current.get('policy') is not None}
        raise ContractError('NOT_FOUND')

    def preview(self, identity, proposal, root_id=None):
        proposal = validate_proposal(proposal)
        current = self.current(identity)
        result = evaluate(current['policy'], proposal, now=current['server_time'])
        if root_id is not None:
            frozen = self._call(identity, 'scope_rules_read', 'root', str(UUID(root_id)))
            original = evaluate(frozen['policy'], proposal, now=current['server_time'])
            result['reason_codes'] += ['CONFIRMED_'+code for code in original['reason_codes']]
            if original['decision'] == 'DENIED':
                result['decision'] = 'DENIED'
            result['required_approval'] |= original['required_approval']
            if frozen['policy_epoch'] != current['policy_epoch']:
                result['reason_codes'].append('POLICY_REVISION_CHANGED')
                result['decision'] = 'DENIED'
            for field in ('agent_id', 'connection_id', 'package', 'account', 'repository', 'calendar'):
                if proposal.get(field) != frozen['proposal'].get(field):
                    result['reason_codes'].append('CONFIRMED_SCOPE_CHANGED:'+field)
                    result['decision'] = 'DENIED'
            for field in ('document_ids', 'recipients', 'destinations'):
                if not set(proposal.get(field, [])) <= set(frozen['proposal'].get(field, [])):
                    result['reason_codes'].append('CONFIRMED_SCOPE_CHANGED:'+field)
                    result['decision'] = 'DENIED'
        return {**result, **{k: current[k] for k in ('revision', 'digest', 'policy_epoch')}}

    def check(self, identity, proposal, *, root_id=None, binding=None, require_approval=False):
        if identity.get('kind') == 'AGENT' and proposal.get('agent_id') != identity['principal_id']:
            raise ContractError('AGENT_AUTHORITY_MISMATCH')
        result = self.preview(identity, proposal, root_id)
        if result['decision'] == 'DENIED':
            raise ContractError('SCOPE_RULES_DENIED', ','.join(result['reason_codes']))
        if binding is not None:
            expected = self.configuration_binding(identity, root_id)
            if binding != expected:
                raise ContractError('POLICY_REVISION_CHANGED')
        # This flag never accepts a caller-supplied approval. Exact approval is
        # independently checked by the kernel; callers use it to reject reads
        # that would require a review workflow they do not implement.
        if require_approval and result['required_approval']:
            raise ContractError('APPROVAL_REQUIRED')
        return result

    def compile_contract(self, identity, contract, proposal):
        self.check(identity, proposal)
        return narrow_contract(contract, self.current(identity)['policy'])

    def bind_task(self, identity, root_id, proposal, key):
        proposal = validate_proposal(proposal)
        return self._call(identity, 'scope_rules_command', 'bind', key,
                          Jsonb({'root_id': str(UUID(root_id)), 'proposal': proposal}))

    def configuration_binding(self, identity, root_id):
        if root_id is None:
            current = self.current(identity)
            return {k: current[k] for k in ('revision', 'digest', 'policy_epoch')}
        frozen = self._call(identity, 'scope_rules_read', 'root', str(UUID(root_id)))
        return {k: frozen[k] for k in ('revision', 'digest', 'policy_epoch')}

    def mutate(self, identity, path, key, payload):
        if path == '/policies/preview':
            if not isinstance(payload, dict) or set(payload) - {'proposal', 'root_id'} or 'proposal' not in payload:
                raise ContractError('INVALID_SCHEMA')
            return self.preview(identity, payload['proposal'], payload.get('root_id'))
        if path == '/policies':
            if not isinstance(payload, dict) or set(payload) != {'expected_revision', 'policy'}:
                raise ContractError('INVALID_SCHEMA')
            uint63(payload['expected_revision'])
            policy = validate_policy(payload['policy'])
            return self._call(identity, 'scope_rules_command', 'publish', key,
                              Jsonb({**payload, 'policy': policy}))
        if path == '/templates':
            if not isinstance(payload, dict) or set(payload) != {'name', 'expected_revision', 'policy'}:
                raise ContractError('INVALID_SCHEMA')
            uint63(payload['expected_revision'])
            if not isinstance(payload['name'], str) or not 1 <= len(payload['name']) <= 128:
                raise ContractError('INVALID_RULE_NAME')
            return self._call(identity, 'scope_rules_command', 'template', key,
                              Jsonb({**payload, 'policy': validate_policy(payload['policy'])}))
        raise ContractError('NOT_FOUND')
