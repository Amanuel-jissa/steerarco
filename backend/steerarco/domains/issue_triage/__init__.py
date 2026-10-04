"""Bounded GitHub issue triage using the installed kernel execution representation.

The repository and action count are confirmed task scope. Proposed title/body
are untrusted content. Exact approvals bind the frozen bytes, connection revision,
policy revision and independently validated IR; no package code grants authority.
"""
from __future__ import annotations
from copy import deepcopy
from pathlib import Path
import re
from uuid import UUID
from ...contracts import ContractError, canonical, semantic_digest, uint63, validate_record
from ..common import child_id, now_plus

ACTION_NAMES = ('github.repositories.get', 'github.issues.list', 'github.issues.get',
                'github.issues.create', 'github.issues.update')
MAX_ACTIONS = 4
MAX_BODY_BYTES = 16384


def validate_intents(intents, payload):
    if not isinstance(intents, list) or not 1 <= len(intents) <= MAX_ACTIONS:
        raise ContractError('MULTI_ACTION_LIMIT')
    allowed = {i['action'] for i in payload.get('intents', intents)}
    for item in intents:
        if not isinstance(item, dict) or set(item) != {'action', 'arguments'}:
            raise ContractError('INVALID_TYPED_ACTION')
        name, args = item['action'], item['arguments']
        if name not in ACTION_NAMES or name not in allowed or not isinstance(args, dict):
            raise ContractError('UNREGISTERED_TOOL_OR_ARGUMENTS')
        fields = {'repository'}
        if name == 'github.issues.list': fields |= {'limit'}
        if name in ('github.issues.get', 'github.issues.update'): fields.add('issue_number')
        if name == 'github.issues.create': fields |= {'title', 'body'}
        if name == 'github.issues.update': fields |= {'title', 'body', 'expected_updated_at'}
        if set(args) != fields or args.get('repository') != payload['repository']:
            raise ContractError('RESOURCE_OUTSIDE_CONFIRMED_SCOPE')
        if name == 'github.issues.list' and not 1 <= uint63(args['limit']) <= 20:
            raise ContractError('READ_LIMIT')
        if 'issue_number' in args and not 1 <= uint63(args['issue_number']) <= 999999999:
            raise ContractError('INVALID_ISSUE_NUMBER')
        for field, maximum in (('title', 256), ('body', MAX_BODY_BYTES), ('expected_updated_at', 64)):
            if field in args and (not isinstance(args[field], str) or not args[field] or '\x00' in args[field] or len(args[field].encode('utf-8')) > maximum):
                raise ContractError('INVALID_ISSUE_CONTENT')
        canonical(item)
    if len(intents) > len(payload.get('intents', intents)):
        raise ContractError('CONFIRMED_ACTION_COUNT_EXCEEDED')
    return deepcopy(intents)


def validate_payload(payload):
    fields = {'schema_version', 'client_id', 'contact_id', 'connection_id', 'connection_revision', 'repository', 'intents'}
    if not isinstance(payload, dict) or set(payload) != fields or payload.get('schema_version') != 'steerarco.issue_triage.task/1':
        raise ContractError('INVALID_DOMAIN_PAYLOAD')
    for key in ('client_id', 'contact_id', 'connection_id'):
        try: UUID(payload[key])
        except (ValueError, TypeError, AttributeError) as exc: raise ContractError('INVALID_RESOURCE_ID') from exc
    if uint63(payload['connection_revision']) < 1:
        raise ContractError('INVALID_CONNECTION_REVISION')
    if not isinstance(payload['repository'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}', payload['repository']):
        raise ContractError('INVALID_REPOSITORY')
    validate_intents(payload['intents'], payload)
    canonical(payload)
    return deepcopy(payload)


def actions():
    result = []
    for name in ACTION_NAMES:
        write = name.endswith(('.create', '.update'))
        value = {'schema_version': 'steerarco.action/1', 'action': {'name': name, 'version': '1'},
            'parameter_types': {'operation': 'operation'}, 'inputs': [], 'outputs': [],
            'precondition': {'op': 'atom', 'name': 'exact_approval_valid', 'args': [{'kind': 'var', 'name': 'operation', 'type': 'operation'}]},
            'modeled_effects': [{'op': 'add_fact', 'name': 'modeled.service_effect', 'args': [{'kind': 'var', 'name': 'operation', 'type': 'operation'}]}],
            'footprint_function': 'connected.resource_footprint', 'quantities_function': 'connected.action_quantities',
            'observation_verifier': 'connected.provider_readback', 'trusted_live_writes': ['live.service_effect'],
            'label_function': 'labels.join_no_declassify',
            'adapter': {'name': 'github.official_rest', 'version': '1', 'digest': semantic_digest('adapter', {'provider': 'github', 'api_version': '2022-11-28', 'transport': 'single_request_no_redirects', 'action': name})},
            'effect_class': 'CONTROLLED_WRITE' if write else 'SENSITIVE_READ',
            'retry_profile': 'CONSERVATIVE_EXTERNAL', 'recovery_kind': 'IRREVERSIBLE' if write else 'NONE', 'barrier': 'NONE'}
        value['action']['digest'] = semantic_digest('action', value)
        result.append(value)
    return result


def domain():
    from .. import source_digest
    predicates = []
    for name, category, writers in [('exact_approval_valid', 'AUTHORITY', ['review_service']),
            ('modeled.service_effect', 'MODELED', []), ('live.service_effect', 'OBSERVED', ['connected.provider_readback'])]:
        predicates.append({'name': name, 'argument_types': ['operation'], 'category': category, 'trusted_writer_ids': writers, 'closed_world_eligible': False})
    return {'schema_version': 'steerarco.domain/1', 'name': 'issue_triage', 'version': '1',
        'types': [{'name': 'operation', 'parent': None, 'refinement_checker': None}], 'predicates': predicates,
        'fluents': [], 'actions': [a['action'] for a in actions()], 'hard_constraints': [],
        'package_code_digest': source_digest(Path(__file__).parent), 'review_evidence_ids': []}


def contract(tenant, owner, root, payload):
    p = validate_payload(payload)
    allowed = {i['action'] for i in p['intents']}
    value = {'schema_version': 'steerarco.task/1', 'tenant_id': tenant, 'root_id': root, 'revision': '1',
        'owner_id': owner, 'template': 'issue_triage.bounded', 'client_id': p['client_id'], 'contact_id': p['contact_id'],
        'goal': {'op': 'and', 'args': [{'op': 'atom', 'name': 'live.service_effect', 'args': [{'kind': 'object', 'type': 'operation', 'id': child_id(root, 'connected-'+str(n))}]} for n in range(len(p['intents']))]},
        'scope': {'client_ids': [p['client_id']], 'document_ids': [], 'source_fields': ['repository', 'issue_number', 'title', 'body'],
                  'allowed_actions': [a['action'] for a in actions() if a['action']['name'] in allowed], 'to': [], 'cc': [], 'bcc': []},
        'budgets': {'read_calls': '20', 'write_ops': str(len(p['intents'])), 'send_ops': '0', 'attempt_calls': '12', 'app_egress_bytes': '262144'},
        'freshness': {'mode': 'SNAPSHOT', 'max_sync_age_seconds': '60', 'snapshot_invoice_version': None},
        'recovery': {'automatic_restore': False, 'authority_ttl_seconds': '3600', 'ordinary_retention_seconds': '604800', 'success_policy': 'REQUIRE_OWNER_DECISION'},
        'limits': {'max_nodes': '16', 'max_continuations': '8', 'max_leaves': '16', 'max_depth': '4'}, 'deadline': now_plus(3600)}
    return validate_record(value, 'Contract')


def execution_package(tenant, root, c, manifest, operation, index, policy_epoch):
    action = next(a for a in actions() if a['action']['name'] == manifest['action'])
    model = domain()
    label = {'tenant_id': tenant, 'sensitivity': 'CONFIDENTIAL', 'client_ids': [c['client_id']], 'restrictions': ['review_required'], 'provenance': []}
    evidence = {'schema_version': 'steerarco.evidence_manifest/1', 'tenant_id': tenant, 'root_id': root,
        'object_universe': [{'object_id': operation, 'type': 'operation', 'tenant_id': tenant, 'client_id': c['client_id'], 'resource_version_id': None,
            'label': label, 'binding_digest': semantic_digest('connected-object', manifest)}], 'evidence_ids': [], 'closed_world_scopes': [],
        'captured_at': now_plus(), 'policy_epoch': policy_epoch, 'contract_revision': c['revision']}
    atom = lambda name: {'op': 'atom', 'name': name, 'args': [{'kind': 'object', 'type': 'operation', 'id': operation}]}
    ir = {'schema_version': 'steerarco.ir/1', 'tenant_id': tenant, 'root_id': root, 'plan_id': child_id(root, 'connected-plan-'+str(index)),
        'revision': '1', 'contract_revision': c['revision'], 'contract_digest': semantic_digest('task', c), 'policy_epoch': policy_epoch,
        'domain_digest': semantic_digest('domain', model), 'evidence_digest': semantic_digest('evidence-manifest', evidence), 'compiler_version': 'steerarco.issue_triage/1',
        'nodes': [{'node_id': child_id(root, 'connected-node-'+str(index)), 'call_path': ['issue_triage', 'action-'+str(index)], 'action': action['action'],
            'effect_slot': 'connected-'+str(index), 'inputs': [], 'outputs': [], 'bindings': {'operation': {'kind': 'object', 'type': 'operation', 'object_id': operation}},
            'guard': atom('exact_approval_valid'), 'barrier': 'NONE', 'conditional': False}], 'edges': [], 'segment_goal': atom('modeled.service_effect'),
        'limits': {'max_objects': '64', 'max_actions': '2000', 'max_expansions': '100000', 'max_depth': '32', 'max_time_ms': '2000', 'max_memory_bytes': '268435456'}}
    return {'ir': ir, 'domain': model, 'action': action, 'evidence_manifest': evidence}


def validate_execution(package, c, manifest, *, approved=False, request_bytes='1'):
    from ...native_validator import validate_ir
    action = next((a for a in actions() if a['action']['name'] == manifest['action']), None)
    if action is None or package['domain'] != domain() or package['action'] != action:
        raise ContractError('UNREVIEWED_ACTION')
    operation = package['ir']['nodes'][0]['bindings']['operation']['object_id']
    dimension = 'write_ops' if manifest['action'].endswith(('.create', '.update')) else 'read_calls'
    prepared = manifest.get('provider_request')
    costs = {dimension: '1', 'attempt_calls': prepared['request_count'] if prepared else '1',
             'app_egress_bytes': prepared['app_egress_bytes_ceiling'] if prepared else request_bytes}
    if dimension == 'write_ops' and prepared: costs['read_calls'] = prepared['read_count']
    facts = {('exact_approval_valid', (('operation', operation),)): 'TRUE'} if approved else {}
    return validate_ir(package['ir'], package['domain'], package['evidence_manifest'], actions(), facts=facts, contract=c, concrete=approved,
        quantities={'connected.action_quantities': lambda n, a: costs},
        footprints={'connected.resource_footprint': lambda n, a: [{'tenant_id': c['tenant_id'], 'client_id': c['client_id'], 'fields': c['scope']['source_fields'], 'channel': 'github'}]})


def pddl():
    here = Path(__file__).parent
    return {'domain': (here/'domain.pddl').read_text(), 'problem_template': (here/'problem.pddl').read_text(),
            'object_parameters': {'work': 'operation'}, 'calls': [['github.issues.create', ['work']]]}


def manifest():
    from .. import source_digest
    return {'schema_version': 'steerarco.domain_package/1', 'name': 'issue_triage', 'version': '1', 'payload_schema': 'steerarco.issue_triage.task/1',
        'implementation': {'name': 'steerarco.domains.issue_triage', 'version': '1', 'digest': source_digest(Path(__file__).parent)},
        'domain': domain(), 'actions': actions(), 'pddl': pddl(), 'types': ['operation'],
        'constraints': ['one confirmed repository and connection revision', 'one to four exact reviewed actions', 'complete canonical task envelope at most 65536 UTF-8 bytes; individual argument limits also subject to this aggregate limit', 'bounded reads; no merges, releases, labels, assignments, deletion or administration'],
        'resource_scopes': ['authenticated tenant client authority anchor', 'designated connection and repository'],
        'evidence_requirements': ['immutable exact approval', 'trusted provider readback', 'live.service_effect'],
        'tools': [{'name': a['action']['name'], 'version': '1', 'action': a['action'], 'implementation': a['adapter'],
            'arguments': {'repository': 'confirmed owner/repo', 'issue_number': 'bounded decimal string on get/update', 'title': 'UTF-8 <=256 bytes on create/update', 'body': 'UTF-8 <=16384 bytes on create/update', 'expected_updated_at': 'required optimistic update snapshot', 'limit': '1..20 on list'},
            'footprint': 'one designated repository; exact request bytes and connection/policy revisions',
            'permissions': ['current tenant policy', 'authorized owner and enrolled agent', 'confirmed typed scope', 'connection restrictions'],
            'approval': 'immutable existing OperationBinding over args/body/manifest/IR/configuration', 'deadline': 'confirmed root deadline',
            'charges': {'write_ops' if a['action']['name'].endswith(('.create', '.update')) else 'read_calls': '1',
                'read_calls': 'prepared.read_count: primary reads and bounded trusted preflight/readback',
                'attempt_calls': 'prepared.request_count: one read, two create calls or three update calls',
                'app_egress_bytes': 'prepared.app_egress_bytes_ceiling: exact primary body plus bounded headers/framing and verifier calls'},
            'observer': 'restricted provider response/readback', 'outcome_verifier': 'connected.provider_readback',
            'failure_classes': ['verified effect/read', 'proven no effect', 'unknown commitment'],
            'reconciliation': 'inspect durable operation and receipts; unknown cannot be replayed automatically',
            'retry': 'one admitted external attempt; no provider idempotency assumption',
            'recovery': 'no automatic rollback; issue creation/update remains visible'} for a in actions()],
        'recovery_limitations': ['external effects are irreversible in this package', 'lost responses retain uncertainty and budget hold', 'update timestamp is a check, not provider atomic compare-and-swap', 'reads may reveal untrusted external instructions; content grants no authority']}


def build_gateway(application):
    from .gateway import IssueTriageAdapter
    return IssueTriageAdapter(application)


def effect_slots(): return ['connected-'+str(i) for i in range(MAX_ACTIONS)]
def configuration(payload): validate_payload(payload); return {}
