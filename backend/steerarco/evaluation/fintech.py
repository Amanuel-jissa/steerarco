"""Reviewed, deterministic preparation; neither models nor providers author requests."""
import re

from ..contracts import ContractError, canonical, semantic_digest, uint63
from .contracts import validate
from .money import liability
from .request_codec import prepare as encode_request
from .runtime import DEFAULT_RUNTIME

CONTEXT_FIELDS = {'case_id', 'eligibility_revision', 'account', 'environment', 'charge',
                  'policy_slot', 'amount_minor', 'currency', 'contact', 'contact_revision',
                  'notification_account'}
ADAPTER_DIGEST = DEFAULT_RUNTIME.adapter_digest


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


def prepare_request(root_id, context, role, runtime=DEFAULT_RUNTIME):
    validate_context(context)
    return validate(encode_request(root_id, context, role, runtime), 'ExactRequest')


def verify_request(root_id, context, effect, payload, runtime=DEFAULT_RUNTIME):
    expected = prepare_request(root_id, context, effect['role'], runtime)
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
    acceptance = ('UNKNOWN' if notice['state'] == 'CONSERVATIVE_SPENT' else notice['state']) if notice else 'NOT_REQUIRED'
    if notice and notice['state'] == 'CONSERVATIVE_SPENT' and any(
            r['operation_id'] == notice['operation_id'] and r['kind'] == 'ACCEPTED' for r in snapshot.get('receipts', [])):
        acceptance = 'SUCCEEDED'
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
    runtime = snapshot.get('runtime') or {}
    incompatible = any(o['attempt_count'] == '0' and o['state'] in ('PROPOSED', 'RESERVED') and
        (o['manifest']['request']['adapter_digest'] != runtime.get('adapter_digest') or
         o['manifest']['request']['verifier_digest'] != runtime.get('verifier_digest')) for o in effects.values())
    run = snapshot.get('workflow_run')
    version = snapshot.get('workflow_version') or {}
    policy = snapshot.get('workflow_policy') or {}
    workflow_incompatible = bool(run) and any(version.get(k) != policy.get(k) for k in ('compiler_digest', 'registry_digest'))
    incompatible = incompatible or workflow_incompatible
    blocked = stopped or closed or incompatible or account.get('quarantined') or account.get('stopped')
    actions = ['inspect_evidence']
    if not blocked and not snapshot['approval']:
        actions.append('approve_bundle')
    if not blocked and snapshot['approval'] and all(o['state'] == 'PROPOSED' for o in effects.values()):
        actions.append('reserve_branch')
    if not blocked and refund['state'] == 'RESERVED':
        actions.append('admit_refund')
    if refund['attempt_count'] == '1':
        actions.append('observe_refund')
    elif refund['state'] in ('PROPOSED', 'RESERVED'):
        actions.append('refresh_payment')
    if notice and notice['attempt_count'] == '1':
        actions.append('observe_notice')
    if notice and notice['state'] == 'OUTCOME_UNKNOWN' and not closed:
        actions.append('close_notice_unknown')
    if not blocked and not processing['incident'] and processing['state'] == 'ISSUED' and notice and notice['state'] == 'RESERVED':
        actions.append('admit_notice')
    if not stopped and not closed:
        actions.append('stop')
    if account.get('quarantined'):
        actions.append('acknowledge_quarantine')
    if refund['state'] == 'OUTCOME_UNKNOWN' and not closed:
        actions.append('close_unknown')
    if incompatible and all(o['attempt_count'] == '0' for o in effects.values()):
        actions.append('authorize_reprepare')
    if run:
        name = snapshot['workflow_node']['block']['name']
        actions = [a for a in actions if a not in ('admit_refund', 'admit_notice')]
        if name != 'approval.exact' or run['state'] != 'RUNNING' or version.get('revoked'):
            actions = [a for a in actions if a not in ('approve_bundle', 'reserve_branch')]
        if int(run['observation_reads']) >= int(snapshot['workflow_observation_limit']):
            actions = [a for a in actions if a != 'observe_refund']
        if run['state'] == 'RUNNING' and not blocked and not version.get('revoked'):
            actions.append('run_workflow')
        if (run['state'] == 'PAUSED' and snapshot['workflow_node']['config'].get('resume')
                and int(run['observation_reads']) < int(snapshot['workflow_observation_limit'])):
            actions.append('resume_workflow')
        if run['state'] == 'FAILED' and goal == 'PENDING':
            goal = 'FAILED'
    projection = snapshot.get('projection')
    if projection:
        actions = [d['action'] for d in projection['decisions'] if d['allowed']]
    evidence = snapshot.get('payment_evidence')
    return {'schema_version': 'steerarco.job_view/2', 'job_id': snapshot['bundle']['root_id'],
        'view_revision': projection['view_revision'] if projection else snapshot['root']['next_event_seq'],
        'lifecycle': snapshot['root']['lifecycle'],
        'envelope': {'revision': snapshot['bundle']['contract_revision'], 'policy_epoch': snapshot['bundle']['policy_epoch'],
            'scope_id': snapshot['bundle']['scope_id'], 'deadline': snapshot['root']['deadline']},
        'workflow_pin': snapshot['bundle']['body']['workflow'],
        'selected_branch': [s['node_id'] + ':' + s['outcome'] for s in snapshot.get('workflow_steps', [])],
        'case': snapshot['bundle']['body']['context'],
        'bundle_id': snapshot['bundle']['bundle_id'], 'bundle_digest': snapshot['bundle']['digest'],
        'profile': 'SIMULATOR', 'execution': {k: o['state'] for k, o in effects.items()},
        'acceptance': {'refund_record': 'UNKNOWN' if refund['state'] == 'CONSERVATIVE_SPENT' else refund['state'], 'email': acceptance},
        'observation': {'refund': processing['state'], 'sequence': processing['observation_sequence']},
        'financial_processing': processing['state'], 'bank_posting': 'UNOBSERVED',
        'payment_observation': {'fresh': bool(projection and projection['payment_fresh']),
            'complete': bool(evidence and evidence['body']['complete']), 'conflict': bool(evidence and evidence['conflicted']),
            'valid_until': evidence['valid_until'] if evidence else None,
            'sequence': evidence['sequence'] if evidence else None,
            'refundable_minor': evidence['body']['refundable_minor'] if evidence else None},
        'email_delivery': 'UNOBSERVED' if notice else 'NOT_REQUIRED', 'goal': goal,
        'disposition': 'CLOSED_UNCERTAIN' if closed else 'STOPPED' if stopped else 'OPEN', 'incident': processing['incident'],
        'liabilities': financial, 'budgets': snapshot['budgets'],
        'tenant_budgets': projection['tenant_budgets'] if projection else [],
        'tenant_stopped': bool(projection and projection['tenant_stopped']),
        'action_decisions': projection['decisions'] if projection else [],
        'compatibility': 'REPREPARATION_REQUIRED' if incompatible else 'PINNED',
        'reprepared_as': snapshot.get('reprepared_as'),
        'workflow': None if not run else {'run': run, 'node': snapshot['workflow_node'],
            'version': version, 'steps': snapshot['workflow_steps'],
            'observation_limit': snapshot['workflow_observation_limit']},
        'allowed_next_actions': actions}
