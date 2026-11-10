"""Customer HTTP use cases; the SQL kernel owns authority and current state.

Only this fixed router accepts operator or agent requests. It does not accept
provider URLs, credentials, SQL names or agent-supplied execution bindings.
"""
from __future__ import annotations

import re
from uuid import UUID

from psycopg.types.json import Jsonb

from ..contracts import ContractError,digest,semantic_digest
from .api_contracts import validate
from .blocks import PALETTE, REGISTRY_DIGEST, template
from .bundles import Bundles
from .fintech import job_view
from .workflow_catalog import WorkflowCatalog
from .workflows import compile_workflow

BROKER_ACTIONS = {'prepare', 'run_workflow', 'resume_workflow', 'observe_refund', 'observe_notice', 'refresh_payment'}


def identifier(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ContractError('INVALID_SCHEMA') from None


def command_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,128}', value):
        raise ContractError('IDEMPOTENCY_KEY_REQUIRED')
    return value


class EvaluationApplication:
    agent_api_profile = 'evaluation-v2'

    def __init__(self, db, broker, *, authority=None):
        self.db, self.broker, self.authority = db, broker, authority
        self.bundles, self.catalog = Bundles(db), WorkflowCatalog(db)

    def query(self, actor, function, *parameters):
        # Call sites use literal function names, never HTTP path/payload values.
        allowed = {'evaluation_index', 'evaluation_job', 'evaluation_nominate', 'evaluation_create_job',
                   'evaluation_request', 'evaluation_action', 'evaluation_fixture_request','evaluation_reprepare_job','evaluation_configure_finance'}
        if function not in allowed:
            raise ValueError('Unsupported query')
        return self.bundles._query(actor, f'SELECT steerarco.{function}('+','.join(['%s']*len(parameters))+') AS result', parameters)

    def status(self, actor, root_id):
        job = self.query(actor, 'evaluation_job', identifier(root_id))
        view = self.bundles.view(actor, job['bundle_id']) if job['bundle_id'] else None
        return validate({'schema_version': 'steerarco.job/2', 'job': job, 'view': view}, 'JobRecord')

    def read(self, actor, path):
        if path == '/v2/evaluation/context':
            # No authoring powers or private service configuration in agent context.
            return validate({'schema_version': 'steerarco.evaluation_context/2', 'profile': 'SIMULATOR',
                'cases': self.query(actor, 'evaluation_index', 'cases'),
                'versions': self.catalog.read(actor, 'versions'),
                'authority': False, 'qualified_mutation_replay': False}, 'EvaluationContext')
        if path == '/v2/evaluation/simulator':
            self.human(actor)
            self.query(actor,'evaluation_index','admin')
            return self.broker.fixture_stats(actor['tenant_id'])
        match = re.fullmatch(r'/v2/evaluation/(cases|jobs|proposals|admin)', path)
        if match:
            name = match[1]
            return validate({'schema_version': 'steerarco.'+name+'/2', 'items': self.query(actor, 'evaluation_index', name)},name.capitalize()+'Response')
        match = re.fullmatch(r'/v2/evaluation/jobs/([0-9a-f-]+)(/review|/evidence)?', path)
        if match:
            record = self.status(actor, match[1])
            if not match[2]:
                return record
            if not record['view']:
                raise ContractError('PREPARATION_REQUIRED')
            snap = self.bundles.snapshot(actor, record['job']['bundle_id'])
            if match[2] == '/review':
                return validate({'schema_version': 'steerarco.exact_review/2', 'view': record['view'],
                    'body': snap['bundle']['body'], 'challenge_digest': snap['bundle']['challenge_digest'],
                    'review_until': snap['bundle']['review_until'], 'approval': snap['approval']}, 'ExactReview')
            return validate({'schema_version': 'steerarco.evidence/2', 'view': record['view'], 'snapshot': snap},'EvidenceRecord')
        if path == '/v2/evaluation/workflows/palette':
            return {'schema_version': 'steerarco.palette/2', 'registry_digest': REGISTRY_DIGEST,
                    'blocks': list(PALETTE.values()),
                    'templates': [template('refund_only'), template('refund_then_notice')]}
        match = re.fullmatch(r'/v2/evaluation/workflows/(versions|drafts)', path)
        if match:
            return validate({'schema_version': 'steerarco.workflow_list/2', 'items': self.catalog.read(actor, match[1])},match[1].capitalize()+'Response')
        match = re.fullmatch(r'/v2/evaluation/workflows/(version|draft)/([0-9a-f-]+)', path)
        if match:
            return validate(self.catalog.read(actor, match[1], match[2]),match[1].capitalize()+'Record')
        if self.authority and (path == '/v2/evaluation/agents' or path.startswith('/v2/evaluation/enrollment/')):
            return self.enrollment.read(actor, path.removeprefix('/v2/evaluation'))
        raise ContractError('NOT_FOUND')

    def mutate(self, actor, path, key, payload):
        command_key(key)
        result=self._mutate(actor,path,key,payload)
        request_digest=digest('evaluation-wire-request',payload)
        receipt=validate({'schema_version':'steerarco.command_receipt/2',
            'command_id':semantic_digest('evaluation-wire-receipt',{'tenant_id':actor['tenant_id'],
                'principal_id':actor['principal_id'],'command':path,'key':key,'request_digest':request_digest}),
            'command':path,'request_digest':request_digest,'result_kind':'CURRENT_STATUS','dispatch_permit':False},'CommandReceipt')
        # A reference to the acknowledged command, never a dispatch capability.
        # Domain receipts remain durable in SQL; replay still runs the domain's
        # status-only path and returns current JobView. No result is manufactured
        # when an underlying COMMIT or broker reply is unavailable.
        return {**result,'command_receipt':receipt}

    def _mutate(self, actor, path, key, payload):
        if path == '/v2/evaluation/proposals':
            validate(payload, 'Nomination')
            return validate(self.query(actor, 'evaluation_nominate', key, Jsonb(payload)),'ProposalRecord')
        if path == '/v2/evaluation/jobs':
            self.human(actor); validate(payload, 'CreateJob')
            job = self.query(actor, 'evaluation_create_job', key, Jsonb(payload))
            return self.status(actor, job['root_id'])
        if path == '/v2/evaluation/authority/finance':
            self.human(actor); validate(payload,'ConfigureFinance')
            return validate({'schema_version':'steerarco.admin/2','items':self.query(actor,'evaluation_configure_finance',key,Jsonb(payload))},'AdminResponse')
        match = re.fullmatch(r'/v2/evaluation/simulator/(refresh_cases|fault|processing|payment_balance|read_availability)',path)
        if match:
            self.human(actor)
            validate(payload,{'refresh_cases':'Empty','fault':'SimulatorFault','processing':'SimulatorProcessing','payment_balance':'SimulatorPayment','read_availability':'SimulatorReadAvailability'}[match[1]])
            request=self.query(actor,'evaluation_fixture_request',key,match[1],Jsonb(payload))
            if request['fresh']: self.broker.fixture(actor['tenant_id'],request['request_id'])
            return {'schema_version':'steerarco.fixture_receipt/2','request_id':request['request_id'],'profile':'SIMULATOR','status_only':not request['fresh']}
        match = re.fullmatch(r'/v2/evaluation/jobs/([0-9a-f-]+)/reprepare',path)
        if match:
            self.human(actor); validate(payload,'ReprepareJob')
            job=self.query(actor,'evaluation_reprepare_job',key,identifier(match[1]),Jsonb(payload))
            return self.status(actor,job['root_id'])
        match = re.fullmatch(r'/v2/evaluation/jobs/([0-9a-f-]+)/actions/([a-z_]+)', path)
        if match:
            root, action = identifier(match[1]), match[2]
            if action in BROKER_ACTIONS:
                validate(payload, 'Empty')
                request = self.query(actor, 'evaluation_request', key, root, action, Jsonb(payload))
                # The transaction has acknowledged COMMIT before an RPC can run.
                # A cached receipt or ambiguous commit never calls the broker.
                if request['fresh']:
                    self.broker.request(actor['tenant_id'], request['request_id'])
            elif action == 'approve_bundle':
                self.human(actor); validate(payload, 'ApproveBundle')
                job = self.query(actor, 'evaluation_job', root)
                if payload['bundle_id'] != job['bundle_id']:
                    raise ContractError('APPROVAL_BINDING_MISMATCH')
                self.bundles.approve_view(actor, payload, key)
            else:
                validate(payload, 'JobAction')
                self.query(actor, 'evaluation_action', key, root, action, Jsonb(payload))
            return self.status(actor, root)
        match = re.fullmatch(r'/v2/evaluation/workflows/(draft|validate|simulate|publish|layout|revoke|configure)', path)
        if match:
            self.human(actor)
            route = match[1]
            if route in ('validate', 'simulate'):
                validate(payload, 'SimulateDraft' if route=='simulate' else 'DraftReference')
                report = self.catalog.validate_draft(actor, payload['draft_id'])
                if route == 'simulate':
                    from .workflow_preview import preview
                    report['simulation'] = preview(report['compiled']['program'],payload['scenario'],payload['amount_minor'])
                return validate(report,'ValidationReport')
            validate(payload, {'draft':'SaveDraft','publish':'PublishDraft','layout':'SaveLayout',
                               'revoke':'RevokeVersion','configure':'ConfigureCompiler'}[route])
            return getattr(self.catalog, route)(actor, key, payload)
        match = re.fullmatch(r'/v2/evaluation/authority/control/([a-z_]+)', path)
        if match:
            self.human(actor)
            definitions={'membership':'MembershipGrant','workflow_role':'WorkflowRoleGrant','tenant_quota':'TenantQuota',
                'tenant_stop_release':'TenantStopRelease','account_stop_release':'AccountStopRelease'}
            if match[1] not in definitions: raise ContractError('NOT_FOUND')
            validate(payload,definitions[match[1]])
            return self.authority.command(actor, 'control', match[1], key, payload)
        if self.authority and (path == '/v2/evaluation/enrollment' or path.startswith('/v2/evaluation/enrollment/')
                               or re.fullmatch(r'/v2/evaluation/agents/[0-9a-f-]+/(suspend|revoke|reconnect)', path)):
            self.human(actor)
            return self.enrollment.mutate(actor, path.removeprefix('/v2/evaluation'), key, payload)
        raise ContractError('NOT_FOUND')

    def human(self, actor):
        if not self.authority or actor.get('kind') != 'HUMAN':
            raise ContractError('AUTHORITY_SERVICE_REQUIRED')
        self.db.require_authority(actor)
