#!/usr/bin/env python3
"""Generate the evaluation wire schema and TS types from one closed definition.

Wire validation is not an authority decision. All quantities remain strings.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def ref(name):
    return {'$ref': '#/$defs/' + name}


def obj(properties, optional=()):
    return {'type': 'object', 'additionalProperties': False,
            'required': [k for k in properties if k not in optional], 'properties': properties}


def arr(items):
    return {'type': 'array', 'items': items}


def nullable(value):
    return {'anyOf': [value, {'type': 'null'}]}


def enum(*values):
    return {'enum': list(values)}


def schema():
    base = json.loads((ROOT / 'contracts/evaluation.schema.json').read_text())['$defs']
    workflow = json.loads((ROOT / 'contracts/workflow.schema.json').read_text())
    d = deepcopy(base)
    text = {'type': 'string'}; boolean = {'type': 'boolean'}
    d.update(Quantity={'type': 'string', 'pattern': '^(0|[1-9][0-9]{0,18})$', 'format': 'uint63'},
             UUID={'type': 'string', 'format': 'uuid'}, Digest={'type': 'string', 'pattern': '^[0-9a-f]{64}$'},
             Timestamp={'type': 'string', 'format': 'date-time'}, Currency=enum('USD', 'JPY', 'KWD'),
             Reason={'type': 'string', 'pattern': '^[A-Z][A-Z0-9_]{0,127}$'},
             Dimension=enum('read_calls', 'write_ops', 'send_ops', 'attempt_calls', 'app_egress_bytes'),
             OperationState=enum('PROPOSED','RESERVED','DISPATCH_COMMITTED','ATTEMPT_STARTED','SUCCEEDED',
                                 'FAILED_NO_EFFECT','OUTCOME_UNKNOWN','CANCELLED_NO_ATTEMPT','CONSERVATIVE_SPENT'))
    d['JsonValue'] = {'anyOf': [text, boolean, {'type': 'null'}, arr(ref('JsonValue')),
                              {'type': 'object', 'additionalProperties': ref('JsonValue')}]}
    d['LogicalBudget'] = obj({'tenant_id': ref('UUID'), 'scope_id': ref('UUID'), 'dimension': ref('Dimension'),
        **{k: ref('Quantity') for k in ('approved','spent','held','revision')}})
    d['TenantBudget'] = obj({'tenant_id': ref('UUID'), 'dimension': ref('Dimension'),
        **{k: ref('Quantity') for k in ('approved','spent','held')}})
    money_key = {'tenant_id': ref('UUID'), 'dimension_key': text, 'currency': ref('Currency')}
    d['FinancialLimit'] = obj({**money_key, 'liability': ref('Quantity'), 'liability_ceiling': ref('Quantity')})
    d['FinancialWindow'] = obj({**money_key, 'window_id': text,
        **{k: ref('Quantity') for k in ('approved','spent','held','revision')},
        'starts_at': ref('Timestamp'), 'ends_at': ref('Timestamp'), 'timezone': {'const':'UTC'}, 'recurrence': {'const':'FIXED'}})
    d['FinancialReservation'] = obj({**money_key, 'operation_id': ref('UUID'), 'window_id': text, 'quantity': ref('Quantity'),
        'state': enum('HELD','SPENT','RELEASED','CLOSED','CLOSED_RESOLVED'),
        'settlement_reason': nullable(enum('ISSUED','NO_LIABILITY','CLOSE_UNKNOWN'))})
    d['AccountState'] = obj({'tenant_id':ref('UUID'),'canonical_account':text,'environment':text,
        'quarantined':boolean,'stopped':boolean,'revision':ref('Quantity')})
    d['Disposition'] = obj({'tenant_id':ref('UUID'),'bundle_id':ref('UUID'),'state':{'const':'CLOSED_UNCERTAIN'},
        'actor_id':ref('UUID'),'reason':text,'closed_at':ref('Timestamp')})
    d['FinancialExposure'] = obj({'reservations':arr(ref('FinancialReservation')),'limits':arr(ref('FinancialLimit')),
        'windows':arr(ref('FinancialWindow')),'account':nullable(ref('AccountState')),
        'disposition':nullable(ref('Disposition')),'exposure_digest':ref('Digest')})
    d['Action'] = enum('inspect_evidence','approve_bundle','reserve_branch','admit_refund','admit_notice',
        'run_workflow','resume_workflow','observe_refund','observe_notice','refresh_payment','stop','stop_account',
        'stop_tenant','acknowledge_quarantine','close_unknown','close_notice_unknown','authorize_reprepare','decline_bundle')
    d['ActionDecision'] = obj({'action':ref('Action'),'allowed':boolean,'reason':ref('Reason')})
    d['WorkflowNode'] = workflow['properties']['nodes']['items']
    d['WorkflowProgram'] = {k:v for k,v in workflow.items() if k not in ('$id','$schema')}
    d['WorkflowRun'] = obj({'tenant_id':ref('UUID'),'bundle_id':ref('UUID'),'workflow_digest':ref('Digest'),
        'node_id':text,'state':enum('RUNNING','PAUSED','COMPLETED','FAILED'),'revision':ref('Quantity'),
        'observation_reads':ref('Quantity'),'node_reads':{'type':'object','additionalProperties':ref('Quantity')}})
    d['StepEvidence'] = obj({'bundle_digest':ref('Digest'),'workflow_digest':ref('Digest'),'node_id':text,'revision':ref('Quantity'),
        'processing':nullable(text),'observation_sequence':nullable(ref('Quantity')),'operation_id':nullable(ref('UUID')),
        'operation_state':nullable(ref('OperationState')),'attempt_count':nullable(ref('Quantity')),
        'request_digest':nullable(ref('Digest')),'outcome':text})
    d['WorkflowStep'] = obj({'tenant_id':ref('UUID'),'bundle_id':ref('UUID'),'revision':ref('Quantity'),'node_id':text,
        'outcome':text,'actor_id':ref('UUID'),'evidence':ref('StepEvidence'),'evidence_digest':ref('Digest'),'created_at':ref('Timestamp')})
    d['Diagram'] = obj({'nodes':arr(obj({'id':text,'label':text,'kind':enum('HUMAN','OBSERVE','PURE','EFFECT','TERMINAL')})),
        'edges':arr(obj({'from':text,'outcome':text,'to':text}))})
    d['FrontPanel'] = obj({'mandatory_fields':arr(text),'controls':workflow['properties']['controls']})
    d['WorkflowPin'] = obj({'digest':ref('Digest'),'compiler_digest':ref('Digest'),'registry_digest':ref('Digest'),
        'diagram':ref('Diagram'),'front_panel':ref('FrontPanel'),'revoked':boolean})
    d['WorkflowStatus'] = obj({'run':ref('WorkflowRun'),'node':ref('WorkflowNode'),'version':ref('WorkflowPin'),
        'steps':arr(ref('WorkflowStep')),'observation_limit':ref('Quantity')})
    acceptance = {'anyOf':[ref('OperationState'),enum('UNKNOWN','NOT_REQUIRED')]}
    d['JobView'] = obj({'schema_version':{'const':'steerarco.job_view/2'},'job_id':ref('UUID'),'view_revision':ref('Quantity'),
        'bundle_id':ref('UUID'),'bundle_digest':ref('Digest'),'profile':{'const':'SIMULATOR'},
        'lifecycle':enum('DRAFT','CONFIRMED','RUNNING','PAUSED_REVIEW','PAUSED_EVIDENCE','STOP_REQUESTED','QUIESCENT'),
        'envelope':obj({'revision':ref('Quantity'),'policy_epoch':ref('Quantity'),'scope_id':ref('UUID'),'deadline':ref('Timestamp')}),
        'workflow_pin':{'type':'string','pattern':'^(refund_only|refund_then_notice|published:[0-9a-f]{64})$'},
        'selected_branch':arr(text),'case':ref('CaseBinding'),
        'execution':obj({'refund':ref('OperationState'),'notice':ref('OperationState')},optional=('notice',)),
        'acceptance':obj({'refund_record':acceptance,'email':acceptance}),
        'observation':obj({'refund':enum('UNOBSERVED','PENDING','ISSUED','FAILED','UNKNOWN'),'sequence':ref('Quantity')}),
        'financial_processing':enum('UNOBSERVED','PENDING','ISSUED','FAILED','UNKNOWN'),'bank_posting':{'const':'UNOBSERVED'},
        'payment_observation':obj({'fresh':boolean,'complete':boolean,'conflict':boolean,'valid_until':nullable(ref('Timestamp')),
            'sequence':nullable(ref('Quantity')),'refundable_minor':nullable(ref('Quantity'))}),
        'email_delivery':enum('UNOBSERVED','NOT_REQUIRED'),'goal':enum('SATISFIED','PENDING','PARTIAL','FAILED','UNKNOWN','INCIDENT'),
        'disposition':enum('OPEN','STOPPED','CLOSED_UNCERTAIN'),'incident':boolean,'liabilities':ref('FinancialExposure'),
        'budgets':arr(ref('LogicalBudget')),'tenant_budgets':arr(ref('TenantBudget')),'tenant_stopped':boolean,
        'compatibility':enum('PINNED','REPREPARATION_REQUIRED'),'reprepared_as':nullable(ref('UUID')),
        'workflow':nullable(ref('WorkflowStatus')),'allowed_next_actions':arr(ref('Action')),'action_decisions':arr(ref('ActionDecision'))})
    d['ApproveBundle'] = obj({'bundle_id':ref('UUID'),'digest':ref('Digest'),'challenge_digest':ref('Digest'),'expected_view_revision':ref('Quantity')})
    d['ErrorResponse'] = obj({'schema_version':{'const':'steerarco.error/2'},'code':ref('Reason'),
        'message':text,'view':nullable(ref('JobView'))})
    return {'$schema':'https://json-schema.org/draft/2020-12/schema',
            '$id':'https://steerarco.local/contracts/evaluation-api.schema.json','$defs':d}


def typ(node):
    if '$ref' in node: return node['$ref'].split('/')[-1]
    if 'const' in node: return json.dumps(node['const'])
    if 'enum' in node: return ' | '.join(json.dumps(v) for v in node['enum'])
    if 'oneOf' in node or 'anyOf' in node:
        return ' | '.join('('+typ(n)+')' for n in node.get('oneOf',node.get('anyOf')))
    kind=node.get('type')
    if isinstance(kind,list): return ' | '.join(typ({**node,'type':k}) for k in kind)
    if kind=='object':
        if not node.get('properties') and isinstance(node.get('additionalProperties'),dict):
            return '{ [key: string]: '+typ(node['additionalProperties'])+' }'
        return '{ '+ '; '.join(json.dumps(k)+('' if k in node.get('required',[]) else '?')+': '+typ(v)
                              for k,v in node.get('properties',{}).items())+' }'
    if kind=='array': return 'Array<'+typ(node['items'])+'>'
    return {'string':'string','boolean':'boolean','null':'null'}.get(kind,'unknown')


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--check',action='store_true'); args=parser.parse_args()
    value=schema()
    outputs={ROOT/'contracts/evaluation-api.schema.json':json.dumps(value,indent=2)+'\n',
        ROOT/'client/src/evaluation-schema.ts':'// Generated by scripts/generate_evaluation_contracts.py.\nexport const evaluationSchema = '+json.dumps(value,separators=(',',':'))+';\n',
        ROOT/'client/src/evaluation-types.ts':'// Generated by scripts/generate_evaluation_contracts.py.\n'+
            '\n'.join('export type '+k+' = '+typ(v)+';' for k,v in value['$defs'].items())+'\n'}
    for path, content in outputs.items():
        if args.check:
            if not path.exists() or path.read_text()!=content: raise SystemExit('Stale generated contract: '+str(path))
        else: path.write_text(content)
    print('Evaluation schema and TypeScript contracts agree')


if __name__=='__main__': main()
