"""Reusable bounded Gmail/Calendar contracts on the same connected kernel tools.

One task uses one connection. Packages define exact provider argument schemas;
credentials and trusted observations never come from task or action proposals.
"""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
from ...contracts import ContractError, canonical, semantic_digest, uint63, validate_record
from ...services.adapters import adapter_for, ProviderError
from .. import issue_triage
from ..common import child_id, now_plus

SERVICES = {'gmail': ('gmail.messages.list','gmail.messages.get','gmail.drafts.create','gmail.messages.send'),
            'google_calendar': ('google_calendar.events.list','google_calendar.events.get','google_calendar.events.create','google_calendar.events.update')}
MAX_ACTIONS = 4


def validate_intents(intents, payload):
    if not isinstance(intents,list) or not 1<=len(intents)<=MAX_ACTIONS or len(intents)>len(payload.get('intents',intents)):
        raise ContractError('MULTI_ACTION_LIMIT')
    allowed={i['action'] for i in payload.get('intents',intents)}
    for item in intents:
        if not isinstance(item,dict) or set(item)!={'action','arguments'} or item['action'] not in SERVICES.get(payload['service'],()) or item['action'] not in allowed:
            raise ContractError('UNREGISTERED_TOOL_OR_ARGUMENTS')
        args=item['arguments']
        try: adapter_for(payload['service']).validate(item['action'],args)
        except (ProviderError,TypeError,KeyError) as exc: raise ContractError('INVALID_TYPED_ACTION') from exc
        resources=payload['resources']
        if 'calendar_id' in args and args['calendar_id'] not in resources['calendars']:
            raise ContractError('RESOURCE_OUTSIDE_CONFIRMED_SCOPE')
        if 'recipients' in args and not set(args['recipients'])<=set(resources['recipients']):
            raise ContractError('RESOURCE_OUTSIDE_CONFIRMED_SCOPE')
        if item['action'].endswith('.list') and ('limit' not in args or not 1<=uint63(args['limit'])<=20):
            raise ContractError('READ_LIMIT')
        canonical(item)
    return deepcopy(intents)


def validate_payload(payload):
    fields={'schema_version','client_id','contact_id','connection_id','connection_revision','service','resources','intents'}
    if not isinstance(payload,dict) or set(payload)!=fields or payload.get('schema_version')!='steerarco.service_workflow.task/1' or payload['service'] not in SERVICES:
        raise ContractError('INVALID_DOMAIN_PAYLOAD')
    try:
        for key in ('client_id','contact_id','connection_id'):UUID(payload[key])
    except (ValueError,TypeError,AttributeError) as exc:raise ContractError('INVALID_RESOURCE_ID') from exc
    if uint63(payload['connection_revision'])<1:raise ContractError('INVALID_CONNECTION_REVISION')
    r=payload['resources']
    if not isinstance(r,dict) or set(r)!={'calendars','recipients'} or any(not isinstance(v,list) or len(v)>20 or any(not isinstance(s,str) or not s or len(s)>254 for s in v) for v in r.values()):
        raise ContractError('INVALID_CONFIRMED_RESOURCE_SCOPE')
    if payload['service']=='google_calendar' and (len(r['calendars'])!=1 or r['recipients']):raise ContractError('INVALID_CONFIRMED_RESOURCE_SCOPE')
    if payload['service']=='gmail' and r['calendars']:raise ContractError('INVALID_CONFIRMED_RESOURCE_SCOPE')
    validate_intents(payload['intents'],payload);canonical(payload)
    return deepcopy(payload)


def actions():
    prototype=issue_triage.actions()[0]
    result=[]
    for service,names in SERVICES.items():
        for name in names:
            a=deepcopy(prototype);a['action']={'name':name,'version':'1'}
            read=name.endswith(('.get','.list'));send=name=='gmail.messages.send'
            a['adapter']={'name':service+'.official_rest','version':'1','digest':semantic_digest('adapter',{'service':service,'action':name,'version':'1','transport':'single_request_no_redirects'})}
            a['effect_class']='SENSITIVE_READ' if read else 'IRREVERSIBLE_SEND' if send else 'CONTROLLED_WRITE'
            a['recovery_kind']='NONE' if read else 'IRREVERSIBLE'
            a['action']['digest']=semantic_digest('action',a);result.append(a)
    return result


def domain():
    from .. import source_digest
    d=deepcopy(issue_triage.domain());d.update(name='service_workflow',actions=[a['action'] for a in actions()],package_code_digest=semantic_digest('service-workflow-source',{'self':source_digest(Path(__file__).parent),'shared':issue_triage.domain()['package_code_digest']}))
    return d


def contract(tenant,owner,root,payload):
    p=validate_payload(payload);allowed={i['action'] for i in p['intents']}
    # Reuse the same typed task layout; provider-specific restrictions are pinned
    # in the accepted envelope/policy and checked by current SQL connection gates.
    c={'schema_version':'steerarco.task/1','tenant_id':tenant,'root_id':root,'revision':'1','owner_id':owner,'template':'service_workflow.bounded',
       'client_id':p['client_id'],'contact_id':p['contact_id'],
       'goal':{'op':'and','args':[{'op':'atom','name':'live.service_effect','args':[{'kind':'object','type':'operation','id':child_id(root,'connected-'+str(i))}]} for i in range(len(p['intents']))]},
       'scope':{'client_ids':[p['client_id']],'document_ids':[],'source_fields':['subject','body','recipients','message_id'] if p['service']=='gmail' else ['calendar_id','title','description','start','end','event_id'],'allowed_actions':[a['action'] for a in actions() if a['action']['name'] in allowed],'to':p['resources']['recipients'],'cc':[],'bcc':[]},
       'budgets':{'read_calls':'20','write_ops':str(len(p['intents'])),'send_ops':str(len(p['intents'])),'attempt_calls':'12','app_egress_bytes':'1048576'},
       'freshness':{'mode':'SNAPSHOT','max_sync_age_seconds':'60','snapshot_invoice_version':None},
       'recovery':{'automatic_restore':False,'authority_ttl_seconds':'3600','ordinary_retention_seconds':'604800','success_policy':'REQUIRE_OWNER_DECISION'},
       'limits':{'max_nodes':'16','max_continuations':'8','max_leaves':'16','max_depth':'4'},'deadline':now_plus(3600)}
    return validate_record(c,'Contract')


def execution_package(tenant,root,c,manifest,operation,index,policy_epoch):
    placeholder={**manifest,'action':'github.repositories.get'}
    package=issue_triage.execution_package(tenant,root,c,placeholder,operation,index,policy_epoch)
    a=next(a for a in actions() if a['action']['name']==manifest['action']);d=domain()
    package.update(domain=d,action=a)
    package['evidence_manifest']['object_universe'][0]['binding_digest']=semantic_digest('connected-object',manifest)
    ir=package['ir'];ir['nodes'][0]['action']=a['action'];ir['nodes'][0]['call_path'][0]='service_workflow'
    ir['domain_digest']=semantic_digest('domain',d);ir['evidence_digest']=semantic_digest('evidence-manifest',package['evidence_manifest']);ir['compiler_version']='steerarco.service_workflow/1'
    return package


def validate_execution(package,c,manifest,*,approved=False,request_bytes='1'):
    from ...native_validator import validate_ir
    a=next((a for a in actions() if a['action']['name']==manifest['action']),None)
    if a is None or package['action']!=a or package['domain']!=domain():raise ContractError('UNREVIEWED_ACTION')
    op=package['ir']['nodes'][0]['bindings']['operation']['object_id']
    dim='send_ops' if manifest['action']=='gmail.messages.send' else 'read_calls' if manifest['action'].endswith(('.get','.list')) else 'write_ops'
    prepared=manifest.get('provider_request')
    costs={dim:'1','attempt_calls':prepared['request_count'] if prepared else '1','app_egress_bytes':prepared['app_egress_bytes_ceiling'] if prepared else request_bytes}
    if dim!='read_calls' and prepared:costs['read_calls']=prepared['read_count']
    return validate_ir(package['ir'],package['domain'],package['evidence_manifest'],actions(),facts={('exact_approval_valid',(('operation',op),)):'TRUE'} if approved else {},contract=c,concrete=approved,
        quantities={'connected.action_quantities':lambda n,a:costs},
        footprints={'connected.resource_footprint':lambda n,a:[{'tenant_id':c['tenant_id'],'client_id':c['client_id'],'fields':c['scope']['source_fields'],'channel':'gmail' if manifest['action'].startswith('gmail.') else 'google_calendar'}]})


def pddl():
    names=[a['action']['name'] for a in actions()]
    text='(define (domain service_workflow) (:requirements :strips :typing) (:types operation) (:predicates (exact_approval_valid ?operation - operation) (modeled.service_effect ?operation - operation)) '+''.join('(:action '+name+' :parameters (?operation - operation) :precondition (exact_approval_valid ?operation) :effect (modeled.service_effect ?operation))' for name in names)+')'
    return {'domain':text,'problem_template':'(define (problem service-workflow) (:domain service_workflow) (:objects work - operation) (:init) (:goal (modeled.service_effect work)))','object_parameters':{'work':'operation'},'calls':[['gmail.messages.send',['work']]]}


def manifest():
    m=deepcopy(issue_triage.manifest());m.update(name='service_workflow',payload_schema='steerarco.service_workflow.task/1',domain=domain(),actions=actions(),pddl=pddl())
    m['implementation']={'name':'steerarco.domains.service_workflow','version':'1','digest':domain()['package_code_digest']}
    m['constraints']=['one designated connection per confirmed root','one to four exact actions','complete canonical task envelope at most 65536 UTF-8 bytes; individual argument limits also subject to this aggregate limit','bounded reads and explicit test recipients/calendar','Calendar invitations and Gmail arbitrary header/destination fields rejected']
    m['tools']=[{**deepcopy(m['tools'][0]),'name':a['action']['name'],'action':a['action'],'implementation':a['adapter'],'arguments':{'schema':a['action']['name']+' official adapter strict typed schema'},'charges':{'send_ops' if a['action']['name']=='gmail.messages.send' else 'read_calls' if a['action']['name'].endswith(('.get','.list')) else 'write_ops':'1','attempt_calls':'bounded provider calls plus verifier reads','app_egress_bytes':'exact envelope and bounded encoded payload'},'recovery':'no automatic rollback; acceptance does not prove mail delivery'} for a in actions()]
    m['resource_scopes']=['confirmed test recipients or one designated calendar','authenticated tenant account and connection'];m['recovery_limitations']=['Gmail acceptance is not delivery','calendar events and Gmail drafts/sends do not provide universal rollback','unknown commitment holds accounting; read-only reconciliation retains history','one connection per root; cross-service workflows need separate independently confirmed roots']
    return m


def build_gateway(application):
    from ..issue_triage.gateway import IssueTriageAdapter
    class ServiceWorkflowAdapter(IssueTriageAdapter):
        actions=('service_workflow.prepare','service_workflow.dispatch')
        def __init__(self,application):
            super().__init__(application)
            from .. import service_workflow
            self.implementation=service_workflow
    return ServiceWorkflowAdapter(application)


def effect_slots():return issue_triage.effect_slots()
def configuration(payload):validate_payload(payload);return {}
