"""Pure, bounded explanation under explicitly synthetic facts; no authority/I/O."""
from ..contracts import ContractError, uint63
from .workflows import compile_workflow


def preview(program, scenario, amount_minor):
    scenarios={'issued','pending','refund_failed','refund_unknown','notice_failed','notice_unknown','source_unknown'}
    if scenario not in scenarios: raise ContractError('INVALID_SIMULATION_SCENARIO')
    amount=uint63(amount_minor); compiled=compile_workflow(program)
    nodes={n['id']:n for n in compiled['program']['nodes']}; current=compiled['program']['entry']; trace=[]
    for _ in range(256):
        n=nodes[current]; name=n['block']['name']; outcome=None
        if name.startswith('terminal.'):
            trace.append({'node_id':current,'block':name,'outcome':'terminal','synthetic':True})
            return {'profile':'EXPLANATION_ONLY','provider_calls':'0','paths':compiled['validation']['paths'],'creates_authority':False,
                'scenario':scenario,'amount_minor':amount_minor,'terminal':name,'trace':trace}
        if name=='case.confirm': outcome='confirmed'
        elif name=='payment.inspect': outcome='unknown' if scenario=='source_unknown' else 'done'
        elif name=='policy.amount_at_most': outcome='allowed' if amount<=uint63(n['config']['maximum_minor']) else 'denied'
        elif name=='approval.exact': outcome='approved'  # a labeled hypothetical, never an approval record
        elif name=='refund.create': outcome='unknown' if scenario=='refund_unknown' else 'done'
        elif name=='refund.observe': outcome={'pending':'pending','refund_failed':'failed','refund_unknown':'unknown'}.get(scenario,'issued')
        elif name=='notice.send': outcome={'notice_failed':'no_effect','notice_unknown':'unknown'}.get(scenario,'done')
        else: outcome='done'
        trace.append({'node_id':current,'block':name,'outcome':outcome,'synthetic':True})
        current=n['outcomes'][outcome]
    raise ContractError('WORKFLOW_STEP_LIMIT')
