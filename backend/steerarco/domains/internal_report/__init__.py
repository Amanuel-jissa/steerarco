"""Controlled internal report domain using the existing CAS recovery engine.

Report prose is untrusted data. It cannot supply object identities, trusted
evidence, approvals, tool names, budgets or executable instructions.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path

from ...contracts import ContractError, canonical, semantic_digest, validate_record
from ..common import child_id, now_plus, RECOVERY_ACTION_REFS

MAX_CONTENT_BYTES = 16384
INITIAL_CONTENT = '# Internal report\n\nNo report has been published.\n'


def validate_payload(payload: dict) -> dict:
    if not isinstance(payload, dict) or set(payload) != {'schema_version', 'title', 'content'}:
        raise ContractError('INVALID_DOMAIN_PAYLOAD')
    if payload.get('schema_version') != 'steerarco.internal_report.task/1':
        raise ContractError('UNSUPPORTED_DOMAIN_PAYLOAD_VERSION')
    canonical(payload)
    title, content = payload['title'], payload['content']
    if not isinstance(title, str) or not title.strip() or len(title.encode('utf-8')) > 256 or '\n' in title or '\r' in title:
        raise ContractError('INVALID_REPORT_TITLE')
    if not isinstance(content, str) or not content.strip():
        raise ContractError('INVALID_REPORT_CONTENT')
    if len(content.encode('utf-8')) > MAX_CONTENT_BYTES or '\x00' in title + content:
        raise ContractError('REPORT_CONTENT_LIMIT')
    return deepcopy(payload)


def content(payload: dict) -> str:
    approved = validate_payload(payload)
    return f'# {approved["title"]}\n\n{approved["content"]}\n'


def catalog(tenant: str) -> dict:
    return {'document_id': child_id(tenant, 'internal-report-document'),
            'client_id': child_id(tenant, 'internal-report-scope'),
            'contact_id': child_id(tenant, 'internal-report-owner')}


def seed_resources(conn, tenant: str) -> dict:
    """Operator-only synthetic setup hook, called by the administrative seed."""
    resources = catalog(tenant)
    conn.execute('INSERT INTO steerarco.clients VALUES(%s,%s,%s,1) ON CONFLICT DO NOTHING',
                 (tenant, resources['client_id'], 'Controlled internal reports'))
    # The V1 compatibility schema requires a contact row. This sentinel is not
    # an authorized destination; the report contract has no mail action/scope.
    conn.execute('INSERT INTO steerarco.contacts VALUES(%s,%s,%s,%s,1) ON CONFLICT DO NOTHING',
                 (tenant, resources['client_id'], resources['contact_id'], 'internal-report@invalid.test'))
    return resources


def recovery_action_refs() -> list[dict]:
    """Reuse established controlled recovery contracts and implementation."""
    return deepcopy([a for a in RECOVERY_ACTION_REFS if a['name'] == 'docs.restore'])


def actions() -> list[dict]:
    action = {
        'schema_version': 'steerarco.action/1',
        'action': {'name': 'docs.overwrite', 'version': '1'},
        'parameter_types': {'operation': 'operation'},
        'inputs': [{'name': 'document', 'type': 'document',
                    'schema_digest': semantic_digest('report-document-schema', {'version': '1'}),
                    'required': True, 'client_id': None}],
        'outputs': [],
        'precondition': {'op': 'atom', 'name': 'exact_approval_valid',
                         'args': [{'kind': 'var', 'name': 'operation', 'type': 'operation'}]},
        'modeled_effects': [{'op': 'add_fact', 'name': 'modeled.document_updated',
                             'args': [{'kind': 'var', 'name': 'operation', 'type': 'operation'}]}],
        'footprint_function': 'report.document_footprint',
        'quantities_function': 'report.write_quantities',
        'observation_verifier': 'docs.controlled_head_verifier',
        'trusted_live_writes': ['live.document_updated'],
        'label_function': 'labels.join_no_declassify',
        'adapter': {'name': 'controlled_document.cas', 'version': '1',
                    'digest': semantic_digest('adapter', {'name': 'controlled_document.cas', 'version': '1',
                               'implementation': 'existing recovery_command overwrite/restore CAS and verified controlled store'})},
        'effect_class': 'CONTROLLED_WRITE', 'retry_profile': 'LOCAL_ATOMIC',
        'recovery_kind': 'CONTROLLED_RESTORE', 'barrier': 'NONE',
    }
    action['action']['digest'] = semantic_digest('action', action)
    initialize = deepcopy(action)
    initialize['action'] = {'name': 'docs.prepare_recovery', 'version': '1'}
    initialize['precondition']['name'] = 'confirmed_initialization_valid'
    initialize['modeled_effects'][0]['name'] = 'modeled.document_initialized'
    initialize['recovery_kind'] = 'NONE'
    initialize['trusted_live_writes'] = ['live.document_initialized']
    initialize['action']['digest'] = semantic_digest('action', initialize)
    return [action, initialize]


def domain() -> dict:
    from .. import source_digest
    return {
        'schema_version': 'steerarco.domain/1', 'name': 'internal_report', 'version': '1',
        'types': [{'name': name, 'parent': None, 'refinement_checker': None}
                  for name in ('operation', 'document')],
        'predicates': [
            {'name': 'confirmed_initialization_valid', 'argument_types': ['operation'], 'category': 'AUTHORITY',
             'trusted_writer_ids': ['root_confirmation_service'], 'closed_world_eligible': False},
            {'name': 'modeled.document_initialized', 'argument_types': ['operation'], 'category': 'MODELED',
             'trusted_writer_ids': [], 'closed_world_eligible': False},
            {'name': 'live.document_initialized', 'argument_types': ['operation'], 'category': 'OBSERVED',
             'trusted_writer_ids': ['docs.controlled_head_verifier'], 'closed_world_eligible': False},
            {'name': 'exact_approval_valid', 'argument_types': ['operation'], 'category': 'AUTHORITY',
             'trusted_writer_ids': ['review_service'], 'closed_world_eligible': False},
            {'name': 'live.document_updated', 'argument_types': ['operation'], 'category': 'OBSERVED',
             'trusted_writer_ids': ['docs.controlled_head_verifier'], 'closed_world_eligible': False},
            {'name': 'modeled.document_updated', 'argument_types': ['operation'], 'category': 'MODELED',
             'trusted_writer_ids': [], 'closed_world_eligible': False},
        ],
        'fluents': [], 'actions': [action['action'] for action in actions()],
        'hard_constraints': [], 'package_code_digest': source_digest(Path(__file__).parent),
        'review_evidence_ids': [],
    }


def contract(tenant: str, owner: str, root: str, payload: dict) -> dict:
    validate_payload(payload)
    resources = catalog(tenant)
    # V1 storage compatibility: client/contact are internal resource anchors,
    # never an invoice identity or permission grant. New clients use envelopes.
    value = {
        'schema_version': 'steerarco.task/1', 'tenant_id': tenant, 'root_id': root,
        'revision': '1', 'owner_id': owner, 'template': 'internal_report.update',
        'client_id': resources['client_id'], 'contact_id': resources['contact_id'],
        'goal': {'op': 'atom', 'name': 'live.document_updated',
                 'args': [{'kind': 'object', 'type': 'operation', 'id': child_id(root, 'report-write')}]},
        'scope': {'client_ids': [resources['client_id']], 'document_ids': [resources['document_id']],
                  'source_fields': ['title', 'content'],
                  'allowed_actions': [a['action'] for a in actions()] + recovery_action_refs(),
                  'to': [], 'cc': [], 'bcc': []},
        'budgets': {'read_calls': '20', 'write_ops': '3', 'send_ops': '0',
                    'attempt_calls': '12', 'app_egress_bytes': '262144'},
        'freshness': {'mode': 'SNAPSHOT', 'max_sync_age_seconds': '60', 'snapshot_invoice_version': None},
        'recovery': {'automatic_restore': True, 'authority_ttl_seconds': '259200',
                     'ordinary_retention_seconds': '604800', 'success_policy': 'REQUIRE_OWNER_DECISION'},
        'limits': {'max_nodes': '128', 'max_continuations': '8', 'max_leaves': '16', 'max_depth': '4'},
        'deadline': now_plus(3600),
    }
    return validate_record(value, 'Contract')


def execution_package(tenant: str, root: str, c: dict, payload: dict, *,
                      expected_head_version: str, operation_id: str | None = None,
                      policy_epoch: str = '1') -> dict:
    """Freeze server-observed document identity/version and proposed bytes.

    The caller obtains expected_head_version from the entitled controlled-store
    projection. This function neither trusts PDDL initial facts nor grants a
    write ticket; the existing database CAS gates decide every mutation.
    """
    if c['tenant_id'] != tenant or c['root_id'] != root:
        raise ContractError('TENANT_ROOT_MISMATCH')
    operation = operation_id or child_id(root, 'report-write')
    resources = catalog(tenant)
    if resources['document_id'] not in c['scope']['document_ids']:
        raise ContractError('DOCUMENT_OUTSIDE_SCOPE')
    body = content(payload).encode('utf-8')
    model = domain(); action = actions()[0]
    label = {'tenant_id': tenant, 'sensitivity': 'CONFIDENTIAL',
             'client_ids': [resources['client_id']], 'restrictions': ['review_required'], 'provenance': []}
    frozen_document = {'document_id': resources['document_id'], 'head_version_id': expected_head_version,
                       'proposed_content_digest': semantic_digest('report-content', {'text': body.decode('utf-8')})}
    evidence = {
        'schema_version': 'steerarco.evidence_manifest/1', 'tenant_id': tenant, 'root_id': root,
        'object_universe': [
            {'object_id': oid, 'type': typ, 'tenant_id': tenant, 'client_id': resources['client_id'],
             'resource_version_id': expected_head_version if typ == 'document' else None,
             'label': label, 'binding_digest': semantic_digest('report-object', value)}
            for oid, typ, value in ((operation, 'operation', {'root_id': root, 'slot': 'report-write-primary'}),
                                    (resources['document_id'], 'document', frozen_document))
        ],
        'evidence_ids': [], 'closed_world_scopes': [], 'captured_at': now_plus(),
        'policy_epoch': policy_epoch, 'contract_revision': c['revision'],
    }
    atom = lambda name: {'op': 'atom', 'name': name, 'args': [{'kind': 'object', 'type': 'operation', 'id': operation}]}
    ir = {
        'schema_version': 'steerarco.ir/1', 'tenant_id': tenant, 'root_id': root,
        'plan_id': child_id(root, 'report-plan'), 'revision': '1', 'contract_revision': c['revision'],
        'contract_digest': semantic_digest('task', c), 'policy_epoch': policy_epoch,
        'domain_digest': semantic_digest('domain', model),
        'evidence_digest': semantic_digest('evidence-manifest', evidence),
        'compiler_version': 'steerarco.internal_report/1',
        'nodes': [{'node_id': child_id(root, 'report-write-node'), 'call_path': ['internal_report', 'write'],
                   'action': action['action'], 'effect_slot': 'report-write-primary',
                   'inputs': action['inputs'], 'outputs': [],
                   'bindings': {'operation': {'kind': 'object', 'type': 'operation', 'object_id': operation},
                                'document': {'kind': 'object', 'type': 'document', 'object_id': resources['document_id']}},
                   'guard': atom('exact_approval_valid'), 'barrier': 'NONE', 'conditional': False}],
        'edges': [], 'segment_goal': atom('modeled.document_updated'),
        'limits': {'max_objects': '64', 'max_actions': '2000', 'max_expansions': '100000',
                   'max_depth': '32', 'max_time_ms': '2000', 'max_memory_bytes': '268435456'},
    }
    return {'ir': ir, 'domain': model, 'action': action, 'evidence_manifest': evidence}


def validate_execution(package: dict, c: dict, *, approved: bool = False):
    """Independent modeled route validation; approved comes from durable gates."""
    from ...native_validator import validate_ir
    model = domain(); action = actions()[0]
    if package['domain'] != model or package['action'] != action:
        raise ContractError('UNREVIEWED_ACTION')
    operation = package['ir']['nodes'][0]['bindings']['operation']['object_id']
    facts = {('exact_approval_valid', (('operation', operation),)): 'TRUE'} if approved else {}
    resources = catalog(c['tenant_id'])
    return validate_ir(package['ir'], model, package['evidence_manifest'], [action], facts=facts,
                       contract=c, concrete=approved,
                       quantities={'report.write_quantities': lambda n, a: {'write_ops': '1', 'attempt_calls': '1'}},
                       footprints={'report.document_footprint': lambda n, a: [
                           {'tenant_id': c['tenant_id'], 'client_id': resources['client_id'],
                            'document_id': resources['document_id'], 'fields': ['title', 'content'], 'channel': 'local'}]})


def initialization_package(tenant: str, root: str, c: dict):
    """Validate the exact package-approved empty-document initializer segment."""
    from ...native_validator import validate_ir
    operation = child_id(root, 'report-initialize')
    payload = {'schema_version': 'steerarco.internal_report.task/1', 'title': 'Internal report',
               'content': 'No report has been published.'}
    package = execution_package(tenant, root, c, payload, expected_head_version=None, operation_id=operation)
    action = actions()[1]
    package['action'] = action
    ir = package['ir']
    ir['plan_id'] = child_id(root, 'report-initialize-plan')
    ir['nodes'][0].update(action=action['action'], node_id=child_id(root, 'report-initialize-node'),
                          effect_slot='report-initialize-primary')
    ir['nodes'][0]['guard']['name'] = 'confirmed_initialization_valid'
    ir['segment_goal']['name'] = 'modeled.document_initialized'
    result = validate_ir(ir, package['domain'], package['evidence_manifest'], actions(),
        facts={('confirmed_initialization_valid', (('operation', operation),)): 'TRUE'},
        contract=c, concrete=True,
        quantities={'report.write_quantities': lambda n, a: {'write_ops': '1', 'attempt_calls': '1'}},
        footprints={'report.document_footprint': lambda n, a: [{'tenant_id': tenant,
            'client_id': c['client_id'], 'document_id': c['scope']['document_ids'][0],
            'fields': ['title', 'content'], 'channel': 'local'}]})
    if not result.valid:
        raise ContractError('INVALID_INITIALIZATION_PLAN')
    return package, result.to_dict()


def pddl() -> dict:
    here = Path(__file__).parent
    return {'domain': (here / 'domain.pddl').read_text(),
            'problem_template': (here / 'problem.pddl').read_text(),
            'object_parameters': {'write': 'operation', 'report': 'document'},
            'calls': [['docs.overwrite', ['write', 'report']]]}


def manifest() -> dict:
    from .. import source_digest
    action = actions()[0]
    return {
        'schema_version': 'steerarco.domain_package/1', 'name': 'internal_report', 'version': '1',
        'payload_schema': 'steerarco.internal_report.task/1',
        'implementation': {'name': 'steerarco.domains.internal_report', 'version': '1',
                           'digest': source_digest(Path(__file__).parent)},
        'domain': domain(), 'actions': actions(), 'pddl': pddl(),
        'types': ['operation', 'document'],
        'initialization': {'action': 'docs.prepare_recovery',
            'content_sha256': hashlib.sha256(INITIAL_CONTENT.encode('utf-8')).hexdigest(),
            'effect': 'INITIALIZE_PERMANENT_EMPTY_DOC',
            'charges': {'write_ops': '1', 'attempt_calls': '1'},
            'limitation': 'First use creates the fixed empty document; no automatic deletion compensation.'},
        'constraints': ['UTF-8 title up to 256 bytes and content up to 16384 bytes',
                        'exact owner approval of proposed bytes and previous document head',
                        'one controlled tenant report document; no external destinations'],
        'resource_scopes': ['tenant anchored internal-report-document', 'verified encrypted immutable blobs'],
        'evidence_requirements': ['verified current controlled document head', 'exact_approval_valid',
                                  'verified new content blob', 'live.document_updated'],
        'tools': [{
            'name': 'docs.overwrite', 'version': '1', 'action': action['action'],
            'implementation': action['adapter'],
            'arguments': {'operation': 'anchored operation', 'document': 'anchored document',
                          'expected_head_version': 'verified document version UUID', 'content': 'frozen UTF-8 bytes'},
            'footprint': 'one controlled tenant document and exact previous/new blob identifiers',
            'permissions': ['current owner exact approval', 'WRITE_DOC', 'verified snapshot pin'],
            'approval': 'immutable forward binding digest commits old head and new blob digest',
            'deadline': 'root deadline and recovery authority expiry',
            'charges': {'write_ops': '1', 'attempt_calls': '1', 'app_egress_bytes': '0'},
            'observer': 'controlled store verification receipt and entitled recovery_inspect',
            'outcome_verifier': 'docs.controlled_head_verifier',
            'failure_classes': ['verified committed', 'CAS conflict no effect', 'permission or deadline blocked'],
            'reconciliation': 'durable command key returns recorded obligation and head result after restart',
            'retry': 'same command key and immutable body only; changed key cannot reuse consumed authority',
            'recovery': 'conditional CAS restore only, pinned original, current permissions, unexpired authority',
        }],
        'recovery_limitations': ['initial empty document creation is permanent and charged; no automatic deletion', 'newer human edits must survive', 'restore can be blocked or expired',
                                 'no network or filesystem effects outside controlled store are authorized'],
    }


def build_gateway(application):
    from .gateway import ReportAdapter
    return ReportAdapter(application)


def effect_slots():
    return ['report-write-primary', 'document-overwrite']


def configuration(payload):
    validate_payload(payload)
    return {}
