#!/usr/bin/env python3
"""Versioned HTTP surface, sharing the exact generated wire definitions."""
import argparse
import json
from pathlib import Path
from generate_evaluation_contracts import schema, obj, ref

ROOT=Path(__file__).resolve().parents[1]


def generate():
    schemas=schema()['$defs']; paths={}
    def content(name): return {'application/json':{'schema':ref(name)}}
    def endpoint(path,method,response,request=None,*,human=False,public=False,idempotent=True,description=''):
        parameters=[]
        if '{root_id}' in path: parameters.append({'name':'root_id','in':'path','required':True,'schema':ref('UUID')})
        if '{id}' in path: parameters.append({'name':'id','in':'path','required':True,'schema':{'type':'string'}})
        if method=='post' and idempotent: parameters.append({'name':'Idempotency-Key','in':'header','required':True,'schema':{'type':'string','pattern':'^[!-~]{1,128}$'}})
        if method=='post' and human:
            parameters.append({'name':'Origin','in':'header','required':True,'schema':{'type':'string'}})
        errors={str(s):{'description':label,'content':content('ErrorResponse')} for s,label in
            [(401,'No current authenticated identity'),(403,'Current authority or policy refusal'),(404,'No entitled record'),
             (409,'Revision or idempotency conflict; current JobView included when accessible'),(422,'Invalid closed request schema'),
             (503,'Unavailable or ambiguous response; inspect status, never assume no effect')]}
        security=[] if public else [{'HumanCookie':[],'HumanCSRF':[]}] if human and method=='post' else [{'HumanCookie':[]}] if human else [{'AgentToken':[]},{'HumanCookie':[]}]
        value={'operationId':method+'_'+path.strip('/').replace('/','_').replace('{','').replace('}',''),
            'description':description or 'Current SQL membership and policy apply. Receipt replay returns status and grants no dispatch permit.',
            'security':security,'parameters':parameters,'responses':{'200':{'description':'Current result','content':content(response)},**errors}}
        if request: value['requestBody']={'required':True,'content':content(request)}
        if method=='post' and path.startswith('/v2/evaluation/'):
            value['responses']['200']['content']['application/json']['schema']={'allOf':[ref(response),
                {'type':'object','required':['command_receipt'],'properties':{'command_receipt':ref('CommandReceipt')}}]}
        paths.setdefault(path,{})[method]=value
    base='/v2/evaluation'
    endpoint('/authority/login','post','LoginResponse','Login',human=True,public=True,idempotent=False)
    endpoint('/authority/session','get','Session',human=True)
    endpoint('/authority/logout','post','LogoutResponse','Empty',human=True,idempotent=False)
    endpoint(base+'/context','get','EvaluationContext')
    for name in ('cases','jobs','proposals','admin'):
        endpoint(base+'/'+name,'get',name.capitalize()+'Response',human=name=='admin')
    endpoint(base+'/proposals','post','ProposalRecord','Nomination')
    endpoint(base+'/jobs','post','JobRecord','CreateJob',human=True)
    endpoint(base+'/jobs/{root_id}','get','JobRecord')
    endpoint(base+'/jobs/{root_id}/review','get','ExactReview')
    endpoint(base+'/jobs/{root_id}/evidence','get','EvidenceRecord')
    endpoint(base+'/jobs/{root_id}/reprepare','post','JobRecord','ReprepareJob',human=True)
    endpoint(base+'/simulator','get','SimulatorStats',human=True)
    endpoint(base+'/authority/finance','post','AdminResponse','ConfigureFinance',human=True)
    for route,definition in [('refresh_cases','Empty'),('fault','SimulatorFault'),('processing','SimulatorProcessing'),('payment_balance','SimulatorPayment'),('read_availability','SimulatorReadAvailability')]:
        endpoint(base+'/simulator/'+route,'post','FixtureReceipt',definition,human=True,
            description='Explicit synthetic fixture control, independently recorded in the simulator. Never a live provider or job authorization.')
    for action in ('prepare','run_workflow','resume_workflow','observe_refund','observe_notice','refresh_payment'):
        endpoint(base+'/jobs/{root_id}/actions/'+action,'post','JobRecord','Empty')
    for action in ('reserve_branch','stop','stop_account','stop_tenant','decline_bundle','acknowledge_quarantine','close_unknown','close_notice_unknown'):
        endpoint(base+'/jobs/{root_id}/actions/'+action,'post','JobRecord','JobAction',human=action!='reserve_branch')
    endpoint(base+'/jobs/{root_id}/actions/approve_bundle','post','JobRecord','ApproveBundle',human=True)
    for kind in ('versions','drafts'): endpoint(base+'/workflows/'+kind,'get',kind.capitalize()+'Response',human=kind=='drafts')
    for kind in ('version','draft'): endpoint(base+'/workflows/'+kind+'/{id}','get',kind.capitalize()+'Record',human=kind=='draft')
    endpoint(base+'/workflows/palette','get','PaletteResponse')
    for action,request,response in [('draft','SaveDraft','DraftRecord'),('validate','DraftReference','ValidationReport'),
        ('simulate','SimulateDraft','ValidationReport'),('publish','PublishDraft','VersionRecord'),('layout','SaveLayout','VersionRecord'),
        ('revoke','RevokeVersion','VersionRecord'),('configure','ConfigureCompiler','JsonValue')]:
        endpoint(base+'/workflows/'+action,'post',response,request,human=True)
    for route,definition in [('membership','MembershipGrant'),('workflow_role','WorkflowRoleGrant'),('tenant_quota','TenantQuota'),
                             ('tenant_stop_release','TenantStopRelease'),('account_stop_release','AccountStopRelease')]:
        endpoint(base+'/authority/control/'+route,'post','JsonValue',definition,human=True)
    endpoint(base+'/enrollment','post','EnrollmentRecord','EnrollmentCreate',human=True)
    endpoint(base+'/enrollment/{id}','get','EnrollmentRecord',human=True)
    endpoint(base+'/enrollment/{id}/approve','post','EnrollmentRecord','EnrollmentApprove',human=True)
    endpoint(base+'/agents','get','AgentsResponse',human=True)
    for route in ('suspend','revoke'): endpoint(base+'/agents/{id}/'+route,'post','ConnectedAgent','ExpectedRevision',human=True)
    endpoint(base+'/agents/{id}/reconnect','post','EnrollmentRecord','AgentReconnect',human=True)
    endpoint('/v1/enrollment/device','post','EnrollmentRecord','PairingProof',public=True,idempotent=False)
    endpoint('/v1/enrollment/redeem','post','PairedAgent','PairingProof',public=True,idempotent=False)
    paths['/v1/enrollment/artifact']={'get':{'operationId':'get_pairing_artifact','security':[],
        'responses':{'200':{'description':'SHA-256 pinned stdlib Python zipapp; integrity returned by enrollment creation.',
                          'content':{'application/octet-stream':{'schema':{'type':'string','format':'binary'}}}}}}}
    value={'openapi':'3.1.0','info':{'title':'SteerArco customer evaluation','version':'2.0.0',
        'description':'SIMULATOR acceptance only. External test-service qualification and production are separate disabled gates. Decimal-string quantities throughout. Agent nominations do not grant authority.'},
        'servers':[{'url':'http://localhost:8901','description':'Independent human authority and operator application'},
                   {'url':'http://127.0.0.1:8900','description':'Paired agent API; no human widening routes'}],
        'paths':paths,'components':{'schemas':schemas,'securitySchemes':{
            'HumanCookie':{'type':'apiKey','in':'cookie','name':'steerarco_authority'},
            'HumanCSRF':{'type':'apiKey','in':'header','name':'X-CSRF-Token'},'AgentToken':{'type':'http','scheme':'bearer'}}}}
    return json.loads(json.dumps(value).replace('#/$defs/','#/components/schemas/'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--check',action='store_true'); args=parser.parse_args()
    path=ROOT/'contracts/evaluation-openapi.json'; contents=json.dumps(generate(),indent=2)+'\n'
    if args.check:
        if not path.exists() or path.read_text()!=contents: raise SystemExit('Stale evaluation OpenAPI')
    else: path.write_text(contents)
    print('Evaluation OpenAPI agrees with shared contracts')
