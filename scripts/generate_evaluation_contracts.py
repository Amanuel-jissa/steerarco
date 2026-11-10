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
    d['Empty'] = obj({})
    d['Nomination'] = obj({'case_id':{'type':'string','minLength':1,'maxLength':256},
        'workflow_digest':ref('Digest'),'note':{'type':'string','maxLength':4000}})
    d['BudgetLimits'] = obj({k:ref('Quantity') for k in ('read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes')})
    d['CreateJob'] = obj({'case_id':text,'case_digest':ref('Digest'),'template_digest':ref('Digest'),
        'workflow_digest':ref('Digest'),'window_id':{'type':'string','minLength':1,'maxLength':128},
        'exposure_limit_minor':ref('Quantity'),'budgets':ref('BudgetLimits'),'deadline':ref('Timestamp'),
        'agent_id':nullable(ref('UUID')),'proposal_id':nullable(ref('UUID'))})
    d['JobSummary'] = obj({'tenant_id':ref('UUID'),'root_id':ref('UUID'),'scope_id':ref('UUID'),
        'workflow_digest':ref('Digest'),'case_id':text,'created_at':ref('Timestamp'),'bundle_id':nullable(ref('UUID')),
        'context':ref('CaseBinding'),'replaces_bundle':nullable(ref('UUID'))},optional=('context','replaces_bundle'))
    d['JobRecord'] = obj({'schema_version':{'const':'steerarco.job/2'},'job':ref('JobSummary'),'view':nullable(ref('JobView'))})
    d['CaseOption'] = obj({'case_id':text,'client_id':ref('UUID'),'context':ref('CaseBinding'),'case_digest':ref('Digest'),
        'template_id':text,'template_digest':ref('Digest'),'valid_until':ref('Timestamp'),'fresh':boolean})
    d['VersionSummary'] = obj({'digest':ref('Digest'),'name':text,'author_id':ref('UUID'),'publisher_id':ref('UUID'),
        'template_id':text,'published_at':ref('Timestamp'),'revoked':boolean})
    d['EvaluationContext'] = obj({'schema_version':{'const':'steerarco.evaluation_context/2'},'profile':{'const':'SIMULATOR'},
        'cases':arr(ref('CaseOption')),'versions':arr(ref('VersionSummary')),'authority':{'const':False},'qualified_mutation_replay':{'const':False}})
    d['BundleApproval'] = obj({'tenant_id':ref('UUID'),'bundle_id':ref('UUID'),'actor_id':ref('UUID'),
        'entitlement_revision':ref('Quantity'),'digest':ref('Digest'),'approved_at':ref('Timestamp'),'expires_at':ref('Timestamp')})
    d['ExactReview'] = obj({'schema_version':{'const':'steerarco.exact_review/2'},'view':ref('JobView'),
        'body':ref('ExactBundle'),'challenge_digest':ref('Digest'),'review_until':ref('Timestamp'),'approval':nullable(ref('BundleApproval'))})
    d['JobAction'] = obj({'expected_view_revision':ref('Quantity'),'reason':{'type':'string','minLength':1,'maxLength':1024},
        'exposure_digest':ref('Digest'),'expected_revision':ref('Quantity')},optional=('reason','exposure_digest','expected_revision'))
    d['Layout'] = {'type':'object','additionalProperties':obj({'x':ref('Quantity'),'y':ref('Quantity')})}
    d['SaveDraft'] = obj({'draft_id':ref('UUID'),'expected_revision':ref('Quantity'),'program':ref('WorkflowProgram'),
        'layout':ref('Layout'),'base_digest':ref('Digest')},optional=('base_digest',))
    d['DraftReference'] = obj({'draft_id':ref('UUID')})
    d['SimulationScenario'] = enum('issued','pending','refund_failed','refund_unknown','notice_failed','notice_unknown','source_unknown')
    d['SimulateDraft'] = obj({'draft_id':ref('UUID'),'scenario':ref('SimulationScenario'),'amount_minor':ref('Quantity')})
    d['PublishDraft'] = obj({'draft_id':ref('UUID'),'expected_revision':ref('Quantity'),'digest':ref('Digest')})
    d['SaveLayout'] = obj({'digest':ref('Digest'),'expected_revision':ref('Quantity'),'layout':ref('Layout')})
    d['RevokeVersion'] = obj({'digest':ref('Digest'),'reason':{'type':'string','minLength':1,'maxLength':256}})
    d['ConfigureCompiler'] = obj({'expected_revision':ref('Quantity')})
    d['ProposalRecord'] = obj({'tenant_id':ref('UUID'),'proposal_id':ref('UUID'),'actor_id':ref('UUID'),
        'case_id':text,'workflow_digest':ref('Digest'),'note':text,'created_at':ref('Timestamp'),'root_id':nullable(ref('UUID'))})
    d['DraftRecord'] = obj({'tenant_id':ref('UUID'),'draft_id':ref('UUID'),'author_id':ref('UUID'),'revision':ref('Quantity'),
        'program':ref('WorkflowProgram'),'layout':ref('Layout'),'base_digest':nullable(ref('Digest')),'updated_at':ref('Timestamp')})
    d['CompiledWorkflow'] = obj({'schema_version':{'const':'steerarco.compiled_workflow/2'},'digest':ref('Digest'),
        'compiler_digest':ref('Digest'),'registry_digest':ref('Digest'),'program':ref('WorkflowProgram'),'effect_roles':arr(enum('refund','notice')),
        'terminal_predicates':arr(text),'maximum_costs':ref('BudgetLimits'),'validation':ref('JsonValue'),
        'segments':arr(obj({'id':text,'kind':enum('HUMAN','OBSERVE','PURE','EFFECT','TERMINAL'),'nodes':arr(text),'requires_concrete_validation':boolean})),
        'front_panel':ref('FrontPanel'),'diagram':ref('Diagram')})
    d['VersionRecord'] = obj({'tenant_id':ref('UUID'),'digest':ref('Digest'),'name':text,'author_id':ref('UUID'),
        'publisher_id':ref('UUID'),'draft_id':ref('UUID'),'draft_revision':ref('Quantity'),'template_id':text,
        'program':ref('WorkflowProgram'),'compiled':ref('CompiledWorkflow'),'compiler_digest':ref('Digest'),'registry_digest':ref('Digest'),
        'published_at':ref('Timestamp'),'layout':obj({'tenant_id':ref('UUID'),'digest':ref('Digest'),'revision':ref('Quantity'),'layout':ref('Layout')}),
        'revocation':nullable(obj({'tenant_id':ref('UUID'),'digest':ref('Digest'),'actor_id':ref('UUID'),'reason':text,'revoked_at':ref('Timestamp')}))})
    d['ValidationReport'] = obj({'draft_id':ref('UUID'),'revision':ref('Quantity'),'compiled':ref('CompiledWorkflow'),
        'authority_diff':ref('JsonValue'),'authorization':{'const':False},'simulation':obj({'profile':{'const':'EXPLANATION_ONLY'},
        'provider_calls':{'const':'0'},'paths':ref('Quantity'),'creates_authority':{'const':False},'scenario':ref('SimulationScenario'),
        'amount_minor':ref('Quantity'),'terminal':enum('terminal.success','terminal.pause','terminal.failed'),
        'trace':arr(obj({'node_id':text,'block':text,'outcome':text,'synthetic':{'const':True}}))})},optional=('simulation',))
    d['EvidenceRecord'] = obj({'schema_version':{'const':'steerarco.evidence/2'},'view':ref('JobView'),
        'snapshot':{**ref('JsonValue'),'description':'Append-only kernel records with their own schema versions; data, never an authorization certificate.'}})
    for label,version,item in [('Cases','cases','CaseOption'),('Jobs','jobs','JobSummary'),('Proposals','proposals','ProposalRecord'),
                                ('Versions','workflow_list','VersionSummary'),('Drafts','workflow_list','DraftRecord')]:
        d[label+'Response'] = obj({'schema_version':{'const':'steerarco.'+version+'/2'},'items':arr(ref(item))})
    d['AdminResponse'] = obj({'schema_version':{'const':'steerarco.admin/2'},'items':obj({
        'memberships':arr(obj({'tenant_id':ref('UUID'),'principal_id':ref('UUID'),'principal_kind':enum('HUMAN','AGENT','SERVICE'),
            'role':text,'entitlement':ref('JsonValue'),'revision':ref('Quantity'),'revoked_at':nullable(ref('Timestamp'))})),
        'workflow_roles':arr(obj({'tenant_id':ref('UUID'),'principal_id':ref('UUID'),'capability':enum('author','publisher','job_approver'),
            'granted_by':ref('UUID'),'revision':ref('Quantity'),'revoked_at':nullable(ref('Timestamp'))})),
        'quotas':arr(ref('TenantBudget')),'accounts':arr(ref('AccountState')),'limits':arr(ref('FinancialLimit')),'windows':arr(ref('FinancialWindow')),
        'audit':arr(obj({'tenant_id':ref('UUID'),'event_id':ref('UUID'),'actor_id':ref('UUID'),'action':text,'command_key':text,
            'request_digest':ref('Digest'),'created_at':ref('Timestamp')})),'tenant_stopped':boolean,
        'configuration_digest':ref('Digest'),'policy_epoch':ref('Quantity')})})
    d['MembershipGrant'] = obj({'principal_id':ref('UUID'),'kind':enum('HUMAN','AGENT'),'role':enum('owner','admin','reviewer','viewer','agent'),
        'entitlement':ref('JsonValue'),'expected_revision':ref('Quantity')})
    d['WorkflowRoleGrant'] = obj({'principal_id':ref('UUID'),'capability':enum('author','publisher','job_approver')})
    d['TenantQuota'] = obj({'dimension':ref('Dimension'),'approved':ref('Quantity'),'expected_approved':ref('Quantity')})
    d['TenantStopRelease'] = obj({'expected_policy_epoch':ref('Quantity')})
    d['AccountStopRelease'] = obj({'account':text,'environment':{'const':'simulator'},'expected_revision':ref('Quantity')})
    d['FinancialWindowConfiguration'] = obj({'dimension_key':text,'currency':ref('Currency'),'window_id':text,
        'approved':ref('Quantity'),'liability_ceiling':ref('Quantity'),'starts_at':ref('Timestamp'),'ends_at':ref('Timestamp'),
        'timezone':{'const':'UTC'},'recurrence':{'const':'FIXED'}})
    d['ConfigureFinance'] = obj({'expected_configuration_digest':ref('Digest'),
        'limits':{**arr(ref('FinancialWindowConfiguration')),'minItems':1,'maxItems':32}})
    d['Identity'] = obj({'tenant_id':ref('UUID'),'principal_id':ref('UUID'),'kind':enum('HUMAN','AGENT'),'name':text})
    d['Session'] = obj({'identity':ref('Identity'),'csrf':text})
    d['Login'] = obj({'username':text,'password':{'type':'string','maxLength':1024}})
    d['LoginResponse'] = obj({'identity':ref('Identity'),'csrf':text,'profile':{'const':'local-human-authority/1'}})
    d['LogoutResponse'] = obj({'signed_out':{'const':True}})
    d['PaletteResponse'] = obj({'schema_version':{'const':'steerarco.palette/2'},'registry_digest':ref('Digest'),
        'blocks':arr(ref('JsonValue')),'templates':arr(ref('WorkflowProgram'))})
    d['EnrollmentCreate'] = obj({'name':{'type':'string','minLength':1,'maxLength':80},'agent_type':enum('codex','claude','http'),
        'server_url':text,'expires_in':ref('Quantity')},optional=('expires_in',))
    d['EnrollmentApprove'] = obj({'device_fingerprint':ref('Digest'),'expected_revision':ref('Quantity')})
    d['EnrollmentRecord'] = obj({'enrollment_id':ref('UUID'),'name':text,'agent_type':enum('codex','claude','http'),'server_url':text,
        'revision':ref('Quantity'),'state':enum('WAITING_DEVICE','WAITING_APPROVAL','APPROVED','REDEEMED','EXPIRED'),
        'expires_at':ref('Timestamp'),'device_fingerprint':nullable(ref('Digest')),'agent_id':nullable(ref('UUID')),
        'command':text,'artifact':obj({'version':text,'sha256':ref('Digest'),'integrity':{'const':'sha256-pinned-zipapp'}})},optional=('command','artifact'))
    agent_fields={'agent_id':ref('UUID'),'name':text,'agent_type':enum('codex','claude','http'),'owner_id':ref('UUID'),
        'status':enum('ACTIVE','SUSPENDED','REVOKED'),'revision':ref('Quantity'),'created_at':ref('Timestamp'),'last_seen_at':nullable(ref('Timestamp')),
        'registration':{'const':'REGISTERED'},'connection':enum('UNSEEN','CONNECTED','SUSPENDED','REVOKED'),
        'task_authorization':{'const':'PER_ROOT_REQUIRED'},'isolation':{'const':'EXTERNAL_BOUNDARY_UNVERIFIED'}}
    d['ConnectedAgent'] = obj(agent_fields)
    d['AgentsResponse'] = obj({'schema_version':{'const':'steerarco.connected_agents/1'},'agents':arr(ref('ConnectedAgent'))})
    d['AgentReconnect'] = obj({'server_url':text,'expected_revision':ref('Quantity')})
    d['ExpectedRevision'] = obj({'expected_revision':ref('Quantity')})
    d['PairingProof'] = obj({'claim':{'type':'string','pattern':'^[A-Za-z0-9_-]{32,128}$'},'device_secret':{'type':'string','pattern':'^[A-Za-z0-9_-]{32,128}$'}})
    d['PairedAgent'] = obj({**agent_fields,'tenant_id':ref('UUID'),'principal_id':ref('UUID'),'kind':{'const':'AGENT'},'token':text,'api_profile':{'const':'evaluation-v2'}})
    d['ReprepareJob'] = obj({'expected_view_revision':ref('Quantity'),'job':ref('CreateJob')})
    d['SimulatorFault'] = obj({'root_id':ref('UUID'),'role':enum('refund','notice'),'mode':enum('normal','refuse','lose_reply','invalid_receipt')})
    d['SimulatorProcessing'] = obj({'root_id':ref('UUID'),'state':enum('PENDING','ISSUED','FAILED','UNKNOWN')})
    d['SimulatorPayment'] = obj({'root_id':ref('UUID'),'refundable_minor':ref('Quantity')})
    d['SimulatorReadAvailability'] = obj({'root_id':ref('UUID'),'role':enum('refund','notice'),'available':boolean})
    d['FixtureReceipt'] = obj({'schema_version':{'const':'steerarco.fixture_receipt/2'},'request_id':ref('UUID'),'profile':{'const':'SIMULATOR'},'status_only':boolean})
    d['SimulatorStats'] = obj({'schema_version':{'const':'steerarco.simulator/2'},'profile':{'const':'SIMULATOR'},
        'physical_mutations':obj({'calls':ref('Quantity'),'effects':ref('Quantity')}),
        'reads':{'type':'object','additionalProperties':ref('Quantity')},'external_test':{'const':'NOT_QUALIFIED'},'production':{'const':'DISABLED'}})
    d['CommandReceipt']=obj({'schema_version':{'const':'steerarco.command_receipt/2'},'command_id':ref('Digest'),
        'command':{'type':'string','pattern':'^/v2/evaluation/'},'request_digest':ref('Digest'),
        'result_kind':{'const':'CURRENT_STATUS'},'dispatch_permit':{'const':False}})
    for name in ('JobRecord','ProposalRecord','DraftRecord','VersionRecord','ValidationReport','AdminResponse',
                 'FixtureReceipt','EnrollmentRecord','ConnectedAgent'):
        # Shared GET shapes do not require a receipt. OpenAPI requires it on
        # successful v2 command responses, and both clients check it on POST.
        d[name]['properties']['command_receipt']=ref('CommandReceipt')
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
        ROOT/'backend/steerarco/agents/evaluation_schema.py':'# Generated by scripts/generate_evaluation_contracts.py.\nimport json\nSCHEMA = json.loads('+repr(json.dumps(value,separators=(',',':')))+')\n',
        ROOT/'client/src/evaluation-schema.ts':'// Generated by scripts/generate_evaluation_contracts.py.\nexport const evaluationSchema = '+json.dumps(value,separators=(',',':'))+';\n',
        ROOT/'client/src/evaluation-types.ts':'// Generated by scripts/generate_evaluation_contracts.py.\n'+
            '\n'.join('export type '+k+' = '+typ(v)+';' for k,v in value['$defs'].items())+'\n'}
    for path, content in outputs.items():
        if args.check:
            if not path.exists() or path.read_text()!=content: raise SystemExit('Stale generated contract: '+str(path))
        else: path.write_text(content)
    print('Evaluation schema and TypeScript contracts agree')


if __name__=='__main__': main()
