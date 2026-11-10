"""Reviewed, deterministic preparation; neither models nor providers author requests."""
import re

from ..contracts import ContractError, canonical, semantic_digest, uint63
from ..domains.common import child_id
from .contracts import validate
from .money import display_minor, liability

CONTEXT_FIELDS = {'case_id', 'eligibility_revision', 'account', 'environment', 'charge',
                  'policy_slot', 'amount_minor', 'currency', 'contact', 'contact_revision',
                  'notification_account'}
SIMULATOR_REVISION = 'steerarco.fintech_simulator/1'
ADAPTER_DIGEST = semantic_digest('adapter', {'implementation': SIMULATOR_REVISION,
    'primary_calls': '1', 'qualified_replay': False, 'profile': 'SIMULATOR'})


def validate_context(context):
    validate(context, 'CaseBinding')
    if not isinstance(context, dict) or set(context) - {'fee_ceiling_minor'} != CONTEXT_FIELDS:
        raise ContractError('INVALID_CASE_BINDING')
    if any(not isinstance(v, str) or not v or len(v) > 256 or any(ord(c) < 32 for c in v)
           for v in context.values()):
        raise ContractError('INVALID_CASE_BINDING')
    if context['environment'] != 'simulator':
        raise ContractError('UNQUALIFIED_PROFILE')
    liability(context)
    for field in ('eligibility_revision', 'contact_revision'):
        if uint63(context[field]) == 0:
            raise ContractError('INVALID_REVISION')
    if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', context['contact']):
        raise ContractError('INVALID_CONTACT')
    return context


def prepare_request(root_id, context, role):
    validate_context(context)
    operation_id = child_id(root_id, 'evaluation-' + role)
    if role == 'refund':
        account, destination = context['account'], 'simulator://payments/refunds'
        body = {k: context[k] for k in ('charge', 'amount_minor', 'currency', 'case_id')}
    elif role == 'notice':
        account, destination = context['notification_account'], 'simulator://mail/messages'
        amount = display_minor(context['currency'], context['amount_minor'])
        body = {'to': context['contact'], 'subject': 'Refund issued for case ' + context['case_id'],
            'text': f"Your refund of {context['currency']} {amount} for case {context['case_id']} has been issued. "
                    'Your bank may take additional time to post the funds.'}
    else:
        raise ContractError('UNSUPPORTED_EFFECT')
    return validate({'schema_version': 'steerarco.exact_request/2', 'method': 'POST',
        'destination': destination, 'headers': {'content-type': 'application/json'},
        'body': body, 'account': account, 'environment': context['environment'],
        'account_revision': '1', 'qualification': 'SIMULATOR',
        'idempotency_key': 'sa2-' + operation_id, 'adapter_digest': ADAPTER_DIGEST,
        'verifier_digest': ADAPTER_DIGEST}, 'ExactRequest')


def verify_request(root_id, context, effect, payload):
    expected = prepare_request(root_id, context, effect['role'])
    if (effect['request'] != expected or canonical(expected) != payload
            or semantic_digest('exact-request', expected) != effect['request_digest']):
        raise ContractError('REQUEST_BINDING_MISMATCH')


def job_view(snapshot):
    """All clients consume these independent axes; creation is not issuance."""
    effects = {o['effect_role']: o for o in snapshot['operations']}
    refund, notice = effects['refund'], effects.get('notice')
    processing = snapshot['processing']
    financial = snapshot.get('financial', {})
    closed = bool(financial.get('disposition'))
    acceptance = notice['state'] if notice else 'NOT_REQUIRED'
    unknown = any(o['state'] in ('ATTEMPT_STARTED', 'OUTCOME_UNKNOWN', 'CONSERVATIVE_SPENT') for o in effects.values())
    if processing['incident']:
        goal = 'INCIDENT'
    elif processing['state'] == 'ISSUED' and (notice is None or acceptance == 'SUCCEEDED'):
        goal = 'SATISFIED'
    elif processing['state'] == 'ISSUED' and acceptance in ('FAILED_NO_EFFECT', 'CANCELLED_NO_ATTEMPT'):
        goal = 'PARTIAL'
    elif processing['state'] == 'FAILED' or refund['state'] in ('FAILED_NO_EFFECT', 'CANCELLED_NO_ATTEMPT'):
        goal = 'FAILED'
    else:
        goal = 'UNKNOWN' if unknown else 'PENDING'
    stopped = snapshot['root']['lifecycle'] == 'STOP_REQUESTED'
    account = financial.get('account') or {}
    blocked = stopped or closed or account.get('quarantined') or account.get('stopped')
    actions = ['inspect_evidence']
    if not blocked and not snapshot['approval']:
        actions.append('approve_bundle')
    if not blocked and snapshot['approval'] and all(o['state'] == 'PROPOSED' for o in effects.values()):
        actions.append('reserve_branch')
    if not blocked and refund['state'] == 'RESERVED':
        actions.append('admit_refund')
    if refund['attempt_count'] == '1':
        actions.append('observe_refund')
    if not blocked and not processing['incident'] and processing['state'] == 'ISSUED' and notice and notice['state'] == 'RESERVED':
        actions.append('admit_notice')
    if not stopped and not closed:
        actions.append('stop')
    if account.get('quarantined'):
        actions.append('acknowledge_quarantine')
    if refund['state'] == 'OUTCOME_UNKNOWN' and not closed:
        actions.append('close_unknown')
    return {'schema_version': 'steerarco.job_view/2', 'job_id': snapshot['bundle']['root_id'],
        'bundle_id': snapshot['bundle']['bundle_id'], 'bundle_digest': snapshot['bundle']['digest'],
        'profile': 'SIMULATOR', 'execution': {k: o['state'] for k, o in effects.items()},
        'acceptance': {'refund_record': 'UNKNOWN' if refund['state'] == 'CONSERVATIVE_SPENT' else refund['state'], 'email': acceptance},
        'observation': {'refund': processing['state'], 'sequence': processing['observation_sequence']},
        'financial_processing': processing['state'], 'bank_posting': 'UNOBSERVED',
        'email_delivery': 'UNOBSERVED' if notice else 'NOT_REQUIRED', 'goal': goal,
        'disposition': 'CLOSED_UNCERTAIN' if closed else 'STOPPED' if stopped else 'OPEN', 'incident': processing['incident'],
        'liabilities': financial, 'budgets': snapshot['budgets'],
        'allowed_next_actions': actions}
