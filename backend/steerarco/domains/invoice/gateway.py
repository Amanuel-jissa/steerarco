"""Invoice adapter for the common agent interface and the retained M1 pipeline."""
from ...contracts import ContractError, semantic_digest
from ...tool_gateway import compile_segment, command, human, lifecycle_status, require_compiled_equivalence
from .. import invoice


class InvoiceAdapter:
    actions = ('invoice.prepare', 'invoice.dispatch')

    def __init__(self, application):
        self.app = application

    def status(self, identity, root, context):
        r, s = self.app.root(identity, root)
        op = next((o for o in s['operations'] if o['slot_name'] == 'invoice-send-primary'), None)
        status = 'SUCCEEDED' if op and op['state'] == 'SUCCEEDED' else (
            'UNCERTAIN' if op and op['state'] in ('ATTEMPT_STARTED', 'OUTCOME_UNKNOWN', 'CONSERVATIVE_SPENT')
            else 'WAITING_REVIEW' if op and not s['approvals'] else 'READY')
        return {'status': lifecycle_status(r, s, status), 'operation_id': op['operation_id'] if op else None,
                'review_path': '/v1/agent/tasks/'+root+'/review'}

    def observations(self, identity, root, context):
        return {'invoice': invoice.catalog(identity['tenant_id']), **self.status(identity, root, context)}

    def _pddl(self, op, c, *, approved=False):
        p = op['plan']; source = invoice.pddl()
        symbols = {symbol: p['ir']['nodes'][0]['bindings'][param]['object_id']
                   for symbol, param in source['object_parameters'].items()}
        compiled, validation = compile_segment(invoice, p, c, symbols, source['calls'], concrete=approved,
            facts={('exact_approval_valid', (('operation', op['operation_id']),)): 'TRUE'} if approved else {},
            quantities={'mail.logical_send_quantities': lambda n, a: {'send_ops': '1', 'attempt_calls': '1', 'app_egress_bytes': op['request_bytes']}},
            footprints={'mail.exact_footprint': lambda n, a: [{'tenant_id': op['tenant_id'],
                'client_id': c['client_id'], 'document_id': invoice.catalog(op['tenant_id'])['document_id'],
                'destination': op['manifest']['to'][0], 'fields': c['scope']['source_fields'], 'channel': 'email'}]})
        require_compiled_equivalence(compiled, p['ir'], invoice.actions())
        node = p['ir']['nodes'][0]
        if (node['effect_slot'] != op['slot_name'] or node['node_id'] != op['node_id']
                or node['bindings']['operation']['object_id'] != op['operation_id']):
            raise ContractError('COMPILED_EXECUTION_MISMATCH')
        return compiled, validation

    def propose(self, identity, root, context, proposal, key):
        if proposal['action'] == 'invoice.prepare':
            result = self.app._mutate(identity, '/tasks/'+root+'/plans', key,
                command({'route_preference': 'TEMPLATE', 'contract_revision': '1'}),
                execution_scope_id=context['scope_id'])
            r, s = self.app.root(identity, root)
            op = next(o for o in s['operations'] if o['slot_name'] == 'invoice-send-primary')
            ir, report = self._pddl(op, r['contract'])
            return {'status': 'WAITING_REVIEW', 'operation_id': op['operation_id'],
                    'imported_proposal_digest': semantic_digest('ir', ir),
                    'executed_plan_digest': semantic_digest('ir', op['plan']['ir']),
                    'validation': report.to_dict(), 'review_path': '/v1/agent/tasks/'+root+'/review'}
        r, s = self.app.root(identity, root)
        op = next((o for o in s['operations'] if o['slot_name'] == 'invoice-send-primary'), None)
        if not op:
            raise ContractError('PLAN_REQUIRED')
        if op['state'] == 'SUCCEEDED':
            return {'status': 'SUCCEEDED', 'operation_id': op['operation_id']}
        # Exact approval and current bytes are checked again by the retained
        # validator before any authority/ledger transition and by the broker.
        if not any(a['operation_id'] == op['operation_id'] and a['decision'] == 'APPROVE'
                   and a['binding_digest'] == op['binding_digest'] for a in s['approvals']):
            return {'status': 'WAITING_REVIEW', 'review_path': '/v1/agent/tasks/'+root+'/review'}
        self._pddl(op, r['contract'], approved=True)
        result = self.app._mutate(identity, '/tasks/'+root+'/start', key,
            command({'plan_digest': semantic_digest('ir', op['plan']['ir'])}))
        return {**result, 'status': result['status']}

    def prepare_review(self, identity, root, context, key):
        human(identity)
        return self.propose(identity, root, context, {'action': 'invoice.prepare'}, key)

    def review(self, identity, root, context, key):
        human(identity)
        _, s = self.app.root(identity, root)
        op = next((o for o in s['operations'] if o['slot_name'] == 'invoice-send-primary'), None)
        if not op:
            raise ContractError('PLAN_REQUIRED')
        rv = next(v for v in s['reviews'] if v['operation_id'] == op['operation_id'])
        return {**self.app.read(identity, '/local/reviews/'+rv['review_id']),
                'content': self.app.read(identity, '/local/reviews/'+rv['review_id']+'/content')}

    def approve(self, identity, root, context, request, key):
        human(identity)
        if set(request) != {'binding_digest', 'challenge'}:
            raise ContractError('INVALID_SCHEMA')
        review = self.review(identity, root, context, key)
        return self.app._mutate(identity, '/reviews/'+review['review_id']+'/decide', key,
            command({'decision': 'APPROVE'}, binding=request['binding_digest'], challenge=request['challenge']))
