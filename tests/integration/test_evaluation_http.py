"""HTTP/SDK/MCP through separate API, authority and broker SQL logins."""
from contextlib import contextmanager
import hashlib
from http.cookiejar import CookieJar
import json
import shlex
import socket
import subprocess
import sys
import threading
from urllib.error import HTTPError
from urllib.request import Request,build_opener,HTTPCookieProcessor
from uuid import uuid4

import pytest

from steerarco.agents.client import EvaluationClient,GovernanceError
from steerarco.agents.mcp import EvaluationMCP
from steerarco.authority import password_hash
from steerarco.database import KernelError
from steerarco.evaluation.server import build
from tests.integration.test_recovery import env
from tests.integration.test_evaluation_application import application


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); return s.getsockname()[1]


class HTTP:
    def __init__(self,origin):
        self.origin=origin; self.opener=build_opener(HTTPCookieProcessor(CookieJar())); self.csrf=None

    def request(self,path,payload=None,*,key=None,headers=None):
        h={'Content-Type':'application/json'}
        if payload is not None:
            h.update({'Origin':self.origin,'Idempotency-Key':key or str(uuid4())})
            if self.csrf: h['X-CSRF-Token']=self.csrf
        h.update(headers or {})
        raw=None if payload is None else json.dumps(payload).encode()
        try:
            with self.opener.open(Request(self.origin+path,data=raw,headers=h),timeout=30) as response:
                return response.status,json.loads(response.read())
        except HTTPError as exc: return exc.code,json.loads(exc.read())


@contextmanager
def servers(env,x):
    api_port,authority_port,broker_port=[free_port() for _ in range(3)]
    api=f'http://127.0.0.1:{api_port}'; authority=f'http://localhost:{authority_port}'; broker=f'http://127.0.0.1:{broker_port}'
    shared={'profile':'SIMULATOR','rpc_token':'r'*48,'broker_origin':broker}
    password='Synthetic-http-password-only'
    configs=[{**shared,'role':'broker','origin':broker,'database_url':x.execution.db.dsn,'writer_database_url':env['writer'],
        'store_dir':str(env['store'].root),'simulator_file':x.provider.path,'services':{x.h['tenant_id']:x.s}},
        {**shared,'role':'api','origin':api,'database_url':env['api']},
        {**shared,'role':'authority','origin':authority,'runtime_origin':api,'database_url':env['authority'],
         'static_dir':'/nonexistent','users':[{'username':'owner','password_hash':password_hash(password),
            'tenant_id':x.h['tenant_id'],'principal_id':x.h['principal_id'],'name':'Synthetic owner'}]}]
    running=[]
    try:
        for config in configs:
            server=build(config); thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start(); running.append((server,thread))
        h=HTTP(authority); status,session=h.request('/authority/login',{'username':'owner','password':password})
        assert status==200; h.csrf=session['csrf']
        yield h,api,broker,configs
    finally:
        for server,thread in reversed(running): server.shutdown(); server.server_close(); thread.join(timeout=5)


def pair(h,api):
    status,issued=h.request('/v2/evaluation/enrollment',{'name':'HTTP agent','agent_type':'http','server_url':api})
    assert status==200,issued
    p={'claim':shlex.split(issued['command'])[-1],'device_secret':'d'*48}
    def public(path):
        with build_opener().open(Request(api+path,data=json.dumps(p).encode(),headers={'Content-Type':'application/json'}),timeout=15) as r: return json.loads(r.read())
    device=public('/v1/enrollment/device')
    status,approved=h.request('/v2/evaluation/enrollment/'+issued['enrollment_id']+'/approve',
        {'device_fingerprint':device['device_fingerprint'],'expected_revision':device['revision']})
    assert status==200,approved
    return public('/v1/enrollment/redeem')


def test_http_nomination_human_review_sdk_mcp_shared_status_and_stop(env,tmp_path):
    x=application(env,tmp_path)
    with servers(env,x) as (h,api,broker,configs):
        paired=pair(h,api); sdk=EvaluationClient(api,paired['token']); mcp=EvaluationMCP(sdk)
        with pytest.raises(GovernanceError,match='POLICY_DENIED'): sdk.context()
        assert h.request('/v2/evaluation/authority/control/membership',{'principal_id':paired['principal_id'],'kind':'AGENT','role':'agent',
            'expected_revision':'1','entitlement':{'evaluation':True,'client_ids':[x.client]}})[0]==200
        context=mcp.call('steerarco_context',{})
        proposal=mcp.call('steerarco_propose',{'case_id':context['cases'][0]['case_id'],'workflow_digest':x.version['digest'],
            'note':'<script>untrusted</script>','idempotency_key':'http-nomination'})
        status,job=h.request('/v2/evaluation/jobs',{**x.create,'agent_id':paired['principal_id'],'proposal_id':proposal['proposal_id']})
        assert status==200,job
        root=job['job']['root_id']; path='/v2/evaluation/jobs/'+root
        sdk.request_action(root,'prepare',key='prepare')
        before=sdk.request_action(root,'run_workflow',key='pre-review')
        status,exact=h.request(path+'/review'); assert status==200,exact
        approval={'bundle_id':before['view']['bundle_id'],'digest':before['view']['bundle_digest'],
            'challenge_digest':exact['challenge_digest'],'expected_view_revision':exact['view']['view_revision']}
        # The API cannot accept a human-shaped approval with an agent bearer.
        with pytest.raises(GovernanceError,match='AUTHORITY_SERVICE_REQUIRED'):
            sdk.http.request('POST',path+'/actions/approve_bundle',approval,key='bad-approve')
        status,stale=h.request(path+'/actions/approve_bundle',{**approval,'expected_view_revision':'0'},key='stale-approve')
        assert status==409 and stale['code']=='VIEW_REVISION_CHANGED'
        assert 'approve_bundle' in stale['view']['allowed_next_actions'] and h.request(path+'/review')[1]['approval'] is None
        status,approved=h.request(path+'/actions/approve_bundle',approval,key='good-approve'); assert status==200,approved
        revision=sdk.status(root)['view']['view_revision']
        sdk.request_action(root,'reserve_branch',key='reserve',expected_view_revision=revision)
        result=mcp.call('steerarco_request_action',{'root_id':root,'action':'run_workflow','idempotency_key':'execute'})
        assert result['view']['financial_processing']=='PENDING'
        from steerarco.evaluation.api_contracts import validate
        validate(paired, 'PairedAgent')
        assert paired['api_profile']=='evaluation-v2'
        credential=tmp_path/'agent.json'; credential.write_text(json.dumps({**paired,'server_url':api})); credential.chmod(0o600)
        artifact=tmp_path/'agent.pyz'; artifact.write_bytes(x.human.enrollment.artifact_bytes())
        # Exactly the installer invocation: the redeemed credential selects the
        # evaluation profile without a manually supplied --evaluation switch.
        process=subprocess.run([sys.executable,str(artifact),'mcp','--credential-file',str(credential)],
            input=json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'steerarco_status','arguments':{'root_id':root}}})+'\n',
            capture_output=True,text=True,timeout=30,check=True)
        observed=json.loads(json.loads(process.stdout)['result']['content'][0]['text'])
        assert observed['view']==sdk.status(root)['view']
        assert sdk.request_action(root,'reserve_branch',key='reserve',expected_view_revision=revision)['view']==sdk.status(root)['view']
        status,owner=h.request(path); assert status==200
        for field in ('execution','acceptance','financial_processing','observation','liabilities','budgets','view_revision'):
            assert owner['view'][field]==result['view'][field]
        # Stale review errors carry a fresh authoritative view and use HTTP 409.
        status,error=h.request(path+'/actions/stop',{'expected_view_revision':'0'})
        assert status==409 and error['code']=='VIEW_CHANGED' and error['view']['execution']==owner['view']['execution']
        assert h.request(path+'/actions/stop_tenant',{'expected_view_revision':owner['view']['view_revision']})[0]==200
        assert sdk.status(root)['view']['tenant_stopped'] is True  # Stop does not hide history
        calls=x.provider.counts(); assert sdk.request_action(root,'run_workflow',key='execute')['view']['tenant_stopped'] is True
        assert x.provider.counts()==calls
        with pytest.raises(GovernanceError,match='UNREGISTERED_TOOL'): mcp.call('steerarco_publish',{})
        with pytest.raises(GovernanceError,match='UNREGISTERED_TOOL'): sdk.request_action(root,'approve_bundle',key='x')


def test_protected_origin_csrf_bearer_and_sql_process_roles(env,tmp_path):
    x=application(env,tmp_path)
    with servers(env,x) as (h,api,broker,configs):
        path='/v2/evaluation/jobs'
        for headers in ({'Origin':api},{'Authorization':'Bearer forged'},{'X-CSRF-Token':'forged'}):
            status,error=h.request(path,x.create,headers=headers)
            assert status==403 and error['code'] in ('ORIGIN_DENIED','INDEPENDENT_HUMAN_LOGIN_REQUIRED','CSRF_REQUIRED')
        for role in ('api','authority','broker'):
            config=next(c for c in configs if c['role']==role)
            with pytest.raises(KernelError,match='PROCESS_ROLE_MISMATCH'):
                build({**config,'database_url':env['owner']})
        # A token that reaches the ordinary runtime is insufficient for the private broker.
        with pytest.raises(HTTPError) as denied:
            build_opener().open(Request(broker+'/internal/request',data=b'{}',headers={
                'Content-Type':'application/json','Authorization':'Bearer forged'}),timeout=15)
        assert denied.value.code==401
        assert 'users' not in configs[0] and 'users' not in configs[1]
        assert env['authority'] not in json.dumps(configs[:2])


def test_shared_sdk_validator_accepts_server_views_and_rejects_wire_drift():
    from pathlib import Path
    from steerarco.agents.evaluation_wire import validate
    fixtures=json.loads((Path(__file__).parents[2]/'fixtures/evaluation/job-views.json').read_text())
    for fixture in fixtures:
        # The fixture catalogue is keyed by scenario name.
        value=fixtures[fixture] if isinstance(fixtures,dict) else fixture
        validate(value,'JobView')
        bad={**value,'view_revision':1}
        with pytest.raises(GovernanceError,match='INVALID_EVALUATION_SCHEMA'): validate(bad,'JobView')
