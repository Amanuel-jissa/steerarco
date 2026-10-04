"""Delegated report preparation and execution with a separate exact human review."""
import hashlib
from ...contracts import ContractError, semantic_digest
from ...database import wire
from ...governed_documents import GovernedDocuments
from ...tool_gateway import compile_segment, human, lifecycle_status
from .. import internal_report as report


class ReportAdapter:
    actions = ('report.prepare', 'report.update')

    def __init__(self, application):
        self.app = application
        self.documents = GovernedDocuments(application.db, application.store)

    def _state(self, identity, root):
        r, s = self.app.root(identity, root)
        if len(s['obligations']) > 1:
            raise ContractError('MODEL_MISMATCH')
        return r, s, s['obligations'][0] if s['obligations'] else None

    def status(self, identity, root, context):
        r, s, obligation = self._state(identity, root)
        op = next((o for o in s['operations'] if obligation and o['operation_id'] == obligation['forward_operation_id']), None)
        head = next((d['head_version_id'] for d in s['documents'] if obligation and d['document_id'] == obligation['target_document_id']), None)
        historical = bool(op and op['state'] == 'SUCCEEDED')
        current = historical and op['operation_id'] == r['contract']['goal']['args'][0]['id'] and obligation['forward_result_version_id'] == head and obligation['state'] not in ('RESTORED', 'CLOSED_NO_WRITE')
        fallback = 'SUCCEEDED' if current else ('RECOVERED' if historical else 'WAITING_REVIEW')
        if op and op['state'] == 'RESERVED' and any(a['operation_id'] == op['operation_id'] for a in s['approvals']):
            fallback = 'APPROVED'
        return {'status': lifecycle_status(r, s, fallback),
                'operation_id': op['operation_id'] if op else None,
                'obligation_id': obligation['obligation_id'] if obligation else None,
                'historical_write_succeeded': historical, 'current_goal_verified': current,
                'recovery_state': obligation['state'] if obligation else None,
                'review_path': '/v1/agent/tasks/'+root+'/review'}

    def observations(self, identity, root, context):
        _, s, _ = self._state(identity, root)
        return {'document_id': report.catalog(identity['tenant_id'])['document_id'],
                'head_version_id': s['documents'][0]['head_version_id'] if s['documents'] else None,
                **self.status(identity, root, context)}

    def _validate(self, package, c, *, approved=False):
        native = report.validate_execution(package, c, approved=approved)
        source = report.pddl()
        symbols = {symbol: package['ir']['nodes'][0]['bindings'][param]['object_id']
                   for symbol, param in source['object_parameters'].items()}
        operation = package['ir']['nodes'][0]['bindings']['operation']['object_id']
        ir, validation = compile_segment(report, package, c, symbols, source['calls'], concrete=approved,
            facts={('exact_approval_valid', (('operation', operation),)): 'TRUE'} if approved else {},
            quantities={'report.write_quantities': lambda n, a: {'write_ops': '1', 'attempt_calls': '1'}},
            footprints={'report.document_footprint': lambda n, a: [{'tenant_id': c['tenant_id'],
                'client_id': c['client_id'], 'document_id': c['scope']['document_ids'][0],
                'fields': ['title', 'content'], 'channel': 'local'}]})
        # GET reviews bypass the command cache's wire conversion. Validation
        # reports contain tuples internally; expose their strict JSON arrays.
        return ir, wire({'native': native.to_dict(), 'compiled': validation.to_dict()})

    def propose(self, identity, root, context, proposal, key):
        tenant, actor = identity['tenant_id'], identity['principal_id']
        r, _, obligation = self._state(identity, root)
        if obligation and obligation['state'] != 'PREPARED':
            return self.status(identity, root, context)
        if not obligation:
            document = report.catalog(tenant)['document_id']
            initial_plan, initial_validation = report.initialization_package(tenant, root, r['contract'])
            self.documents.initialize(tenant, actor, root, document, report.INITIAL_CONTENT,
                'report-initialize-'+root, initial_plan, initial_validation)
            obligation = self.documents.prepare(tenant, actor, root, document,
                report.content(context['envelope']['payload']), 'report-prepare-'+root, r['contract']['goal']['args'][0]['id'])
        view = self.documents.inspect(tenant, actor, root, obligation_id=obligation['obligation_id'])
        if 'execution_plan' not in view:
            package = report.execution_package(tenant, root, r['contract'], context['envelope']['payload'],
                expected_head_version=obligation['original_version_id'], operation_id=obligation['forward_operation_id'])
            ir, validation = self._validate(package, r['contract'])
            self.documents.attach_plan(tenant, actor, root, obligation['obligation_id'], view['forward_binding_digest'],
                {'native': package, 'compiled_ir': ir}, validation, 'report-plan-'+root)
            view = self.documents.inspect(tenant, actor, root, obligation_id=obligation['obligation_id'])
        if view.get('approved') and proposal['action'] == 'report.update':
            frozen = view['execution_plan']
            ir, validation = self._validate(frozen['plan']['native'], r['contract'], approved=True)
            if ir != frozen['plan']['compiled_ir']:
                raise ContractError('PLAN_BINDING_MISMATCH')
            self.documents.execute(tenant, actor, root, obligation['obligation_id'], view['forward_binding_digest'],
                frozen['plan_digest'], validation, 'report-execute-'+root)
        return self.status(identity, root, context)

    def prepare_review(self, identity, root, context, key):
        human(identity)
        return self.review(identity, root, context, key)

    def review(self, identity, root, context, key):
        human(identity)
        r, _, obligation = self._state(identity, root)
        if not obligation:
            raise ContractError('PLAN_REQUIRED')
        view = self.documents.inspect(identity['tenant_id'], identity['principal_id'], root, obligation_id=obligation['obligation_id'])
        frozen = view.get('execution_plan')
        if not frozen:
            raise ContractError('PLAN_REQUIRED')
        ir, validation = self._validate(frozen['plan']['native'], r['contract'])
        if ir != frozen['plan']['compiled_ir'] or semantic_digest('execution-plan', frozen['plan']) != frozen['plan_digest']:
            raise ContractError('PLAN_BINDING_MISMATCH')
        body = self.app.store.read(identity['tenant_id'], view['new_blob_resource_id'])
        if body != report.content(context['envelope']['payload']).encode() or body.decode() != view['proposed_content']:
            raise ContractError('REVIEW_DISPATCH_BYTES_MISMATCH')
        return {'root_id': root, 'obligation_id': obligation['obligation_id'],
                'binding_digest': view['forward_binding_digest'], 'plan_digest': frozen['plan_digest'],
                'challenge': self.app.nonce('report-review', root, view['forward_binding_digest']+':'+frozen['plan_digest']),
                'content': body.decode(), 'sha256': hashlib.sha256(body).hexdigest(),
                'document_id': obligation['target_document_id'], 'expected_head_version': obligation['original_version_id'],
                'compiled_plan_digest': semantic_digest('ir', ir), 'validation': validation,
                'recovery': 'Conditional restore preserves newer edits; initial empty document creation is permanent.'}

    def approve(self, identity, root, context, request, key):
        human(identity)
        if set(request) != {'binding_digest', 'plan_digest', 'challenge'}:
            raise ContractError('INVALID_SCHEMA')
        review = self.review(identity, root, context, key)
        if any(request[field] != review[field] for field in request):
            raise ContractError('APPROVAL_BINDING_MISMATCH')
        r, _, obligation = self._state(identity, root)
        view = self.documents.inspect(identity['tenant_id'], identity['principal_id'], root, obligation_id=obligation['obligation_id'])
        _, validation = self._validate(view['execution_plan']['plan']['native'], r['contract'], approved=True)
        return self.documents.approve(identity['tenant_id'], identity['principal_id'], root,
            obligation['obligation_id'], request['binding_digest'], request['plan_digest'], validation, 'report-approve-'+root)
