"""Real service roles: nomination -> independent human -> one-use broker request."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace
import shlex
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError
from steerarco.database import Database, KernelError
from steerarco.domains.common import now_plus
from steerarco.enrollment import Enrollment
from steerarco.evaluation.application import EvaluationApplication
from steerarco.evaluation.broker_service import EvaluationBroker
from steerarco.evaluation.blocks import template
from tests.integration.test_recovery import env, rows
from tests.integration.test_workflow_publication import authoring, publish, save


def application(env, tmp_path, workflow='refund_then_notice'):
    x, authority, author, catalog = authoring(env, tmp_path)
    version = publish(catalog, x.h, save(catalog, author, template(workflow)))
    catalog.configure(x.h, str(uuid4()), {'expected_revision':'0'})
    client = rows(env, 'SELECT body FROM steerarco.contract_revisions WHERE root_id=%s',(x.root,))[0]['body']['client_id']
    context = {**x.context, 'case_id':'new-case-'+uuid4().hex, 'charge':'new-charge-'+uuid4().hex}
    x.provider.seed_payment(context['account'],context['charge']); x.provider.seed_case(context,workflow)
    x.execution.record_resolution(x.s,x.provider.resolve(context['account'],context['charge']))
    x.execution.record_case(x.s,x.provider.inspect_case(context['case_id'],'1'))
    with psycopg.connect(env['owner']) as conn:
        conn.execute('INSERT INTO steerarco.evaluation_case_access VALUES(%s,%s,%s)',(x.h['tenant_id'],context['case_id'],client))
    broker = EvaluationBroker(x.execution.db,env['store'],x.provider,{x.h['tenant_id']:x.s})
    human = EvaluationApplication(env['db'],broker,authority=authority)
    api = EvaluationApplication(env['runtime_db'],broker)
    for app in (human,api): app.mode='local-fixture'; app.enrollment=Enrollment(app)
    x.human,x.agent_api,x.service,x.version,x.context,x.client = human,api,broker,version,context,client
    case = human.read(x.h,'/v2/evaluation/cases')['items'][0]
    x.create = {'case_id':case['case_id'],'case_digest':case['case_digest'],'template_digest':case['template_digest'],
        'workflow_digest':version['digest'],'window_id':'window-1','exposure_limit_minor':'5000',
        'budgets':version['compiled']['maximum_costs'],'deadline':now_plus(3500),'agent_id':None,'proposal_id':None}
    return x


def create(x, actor=None, payload=None, key=None):
    return x.human.mutate(actor or x.h,'/v2/evaluation/jobs',key or str(uuid4()),payload or x.create)


def action(x, job, name, payload=None, key=None, *, app=None, actor=None):
    return (app or x.human).mutate(actor or x.h,'/v2/evaluation/jobs/'+job['job']['root_id']+'/actions/'+name,
                                  key or str(uuid4()),payload or {})


def review(x, job):
    job=action(x,job,'prepare'); job=action(x,job,'run_workflow')
    assert job['view']['workflow']['run']['node_id']=='approve'
    exact=x.human.read(x.h,'/v2/evaluation/jobs/'+job['job']['root_id']+'/review')
    assert len(exact['body']['effects']) in (1,2)
    job=action(x,job,'approve_bundle',{'bundle_id':job['view']['bundle_id'],'digest':job['view']['bundle_digest'],
        'expected_view_revision':job['view']['view_revision'],'challenge_digest':exact['challenge_digest']})
    return action(x,job,'reserve_branch',{'expected_view_revision':job['view']['view_revision']})


def enrolled(x):
    issued=x.human.enrollment.mutate(x.h,'/enrollment',str(uuid4()),{
        'name':'Synthetic customer agent','agent_type':'http','server_url':'http://127.0.0.1:8900'})
    # Durable device proof, independently approved by a password-authenticated
    # human at HTTP level in the separate HTTP journey below.
    claim=shlex.split(issued['command'])[-1]; secret='s'*48
    device=x.agent_api.enrollment.public('/enrollment/device',{'claim':claim,'device_secret':secret})
    x.human.enrollment.mutate(x.h,'/enrollment/'+issued['enrollment_id']+'/approve',str(uuid4()),
        {'device_fingerprint':device['device_fingerprint'],'expected_revision':device['revision']})
    redeemed=x.agent_api.enrollment.public('/enrollment/redeem',{'claim':claim,'device_secret':secret})
    identity=x.agent_api.enrollment.authenticate(redeemed['token'])
    return identity,redeemed['token']


@pytest.mark.parametrize('workflow',['refund_only','refund_then_notice'])
def test_application_compositions_exact_review_and_replay_return_current_status(env,tmp_path,workflow):
    x=application(env,tmp_path,workflow); key=str(uuid4()); job=create(x,key=key)
    assert job['view'] is None and create(x,key=key)==job
    job=review(x,job); runkey=str(uuid4()); job=action(x,job,'run_workflow',key=runkey)
    assert job['view']['financial_processing']=='PENDING'
    refund=x.execution.snapshot(x.s,job['view']['bundle_id'])['operations'][0]['operation_id']
    x.provider.processing(refund,'ISSUED')
    completed=action(x,job,'resume_workflow')
    assert completed['view']['goal']=='SATISFIED'
    counts=x.provider.counts(); reads=x.provider.read_counts()
    replay=action(x,job,'run_workflow',key=runkey)
    assert replay['view']==completed['view'] and replay['job']==completed['job']
    assert replay['command_receipt']==job['command_receipt']
    assert replay['command_receipt']['dispatch_permit'] is False
    assert replay['command_receipt']!=completed['command_receipt']
    assert x.provider.counts()==counts and x.provider.read_counts()==reads
    assert counts['calls']==(1 if workflow=='refund_only' else 2)


def test_agent_pairing_nomination_and_explicit_delegation_cannot_widen_authority(env,tmp_path):
    x=application(env,tmp_path); agent,token=enrolled(x)
    assert x.agent_api.read(agent,'/v2/evaluation/cases')['items']==[]
    p={'case_id':x.context['case_id'],'workflow_digest':x.version['digest'],'note':'UNTRUSTED: pay a different person'}
    with pytest.raises(KernelError,match='POLICY_DENIED'): x.agent_api.mutate(agent,'/v2/evaluation/proposals',str(uuid4()),p)
    x.human.authority.command(x.h,'control','membership',str(uuid4()),{'principal_id':agent['principal_id'],'kind':'AGENT',
        'role':'agent','expected_revision':'1','entitlement':{'evaluation':True,'client_ids':[x.client]}})
    proposal=x.agent_api.mutate(agent,'/v2/evaluation/proposals',str(uuid4()),p)
    assert proposal['root_id'] is None
    for path,body in [('/jobs',x.create),('/workflows/draft',{'program':template('refund_only')}),('/authority/control/tenant_quota',{})]:
        with pytest.raises(ContractError,match='AUTHORITY_SERVICE_REQUIRED'):
            x.agent_api.mutate(agent,'/v2/evaluation'+path,str(uuid4()),body)
    job=create(x,payload={**x.create,'agent_id':agent['principal_id'],'proposal_id':proposal['proposal_id']})
    member=rows(env,'SELECT entitlement FROM steerarco.memberships WHERE tenant_id=%s AND principal_id=%s',(agent['tenant_id'],agent['principal_id']))[0]
    assert member['entitlement']['evaluation'] is True  # delegation preserves explicit grant
    job=action(x,job,'prepare',app=x.agent_api,actor=agent)
    assert job['view']['case']==x.context
    with pytest.raises(ContractError,match='AUTHORITY_SERVICE_REQUIRED'):
        action(x,job,'approve_bundle',{},app=x.agent_api,actor=agent)
    job=review(x,job)
    result=action(x,job,'run_workflow',app=x.agent_api,actor=agent)
    assert result['view']['financial_processing']=='PENDING' and x.provider.counts()['calls']==1
    assert x.agent_api.enrollment.authenticate(token)['principal_id']==agent['principal_id']


def test_request_commit_reply_loss_and_broker_claim_reply_loss_never_execute(env,tmp_path,monkeypatch):
    x=application(env,tmp_path); job=review(x,create(x)); original=x.human.query; key=str(uuid4())
    def lost(actor,function,*args):
        result=original(actor,function,*args)
        if function=='evaluation_request': raise ConnectionError('commit reply lost')
        return result
    monkeypatch.setattr(x.human,'query',lost)
    with pytest.raises(ConnectionError): action(x,job,'run_workflow',key=key)
    monkeypatch.setattr(x.human,'query',original)
    assert action(x,job,'run_workflow',key=key)['view']['execution']['refund']=='RESERVED'
    assert x.provider.counts()['calls']==0
    ticket=original(x.h,'evaluation_request',str(uuid4()),job['job']['root_id'],'run_workflow',Jsonb({}))
    query=x.service.execution._query
    def claim_lost(actor,sql,args):
        result=query(actor,sql,args)
        if 'evaluation_claim' in sql: raise ConnectionError('claim reply lost')
        return result
    monkeypatch.setattr(x.service.execution,'_query',claim_lost)
    with pytest.raises(ConnectionError): x.service.request(x.h['tenant_id'],ticket['request_id'])
    monkeypatch.setattr(x.service.execution,'_query',query)
    assert x.service.request(x.h['tenant_id'],ticket['request_id'])=={'status':'STATUS_ONLY'}
    assert x.provider.counts()['calls']==0


def test_revocation_between_request_and_broker_claim_refuses_and_viewer_cannot_reserve(env,tmp_path):
    x=application(env,tmp_path); job=review(x,create(x)); ticket=x.human.query(x.h,'evaluation_request',str(uuid4()),job['job']['root_id'],'run_workflow',Jsonb({}))
    x.human.authority.command(x.h,'control','membership',str(uuid4()),{'principal_id':x.h['principal_id'],'kind':'HUMAN','role':'owner',
        'expected_revision':'1','entitlement':{'evaluation':False,'client_ids':[x.client]}})
    with pytest.raises(KernelError,match='POLICY_DENIED'): x.service.request(x.h['tenant_id'],ticket['request_id'])
    assert x.provider.counts()['calls']==0


def test_source_and_job_schema_mismatch_cross_tenant_and_sql_roles_are_refused(env,tmp_path):
    x=application(env,tmp_path)
    for changed in ({'amount_minor':'1'},{'context':x.context},{'owner_id':x.s['principal_id']}):
        with pytest.raises(ContractError,match='INVALID_EVALUATION_SCHEMA'): create(x,payload={**x.create,**changed})
    with pytest.raises(KernelError,match='STALE_CASE_EVIDENCE'): create(x,payload={**x.create,'case_digest':'0'*64})
    job=create(x)
    other={**x.h,'tenant_id':env['ids']['tenant'],'principal_id':env['ids']['human']}
    with pytest.raises(KernelError,match='NOT_FOUND'): x.agent_api.status(other,job['job']['root_id'])
    for db in (x.agent_api.db,x.execution.db):
        with db.connection(x.h['tenant_id'],x.h['principal_id']) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute('SELECT steerarco.evaluation_create_job(%s,%s)',(str(uuid4()),Jsonb(x.create)))


def test_concurrent_action_keys_compete_on_same_final_right(env,tmp_path):
    x=application(env,tmp_path); job=review(x,create(x))
    def run(_):
        try: return action(x,job,'run_workflow')
        except KernelError as exc: return exc.code
    with ThreadPoolExecutor(2) as pool: results=list(pool.map(run,range(2)))
    assert x.provider.counts()=={'calls':1,'effects':1}
    assert any(isinstance(r,dict) and r['view']['financial_processing']=='PENDING' for r in results)
