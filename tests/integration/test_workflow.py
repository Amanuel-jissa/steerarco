"""Real PostgreSQL/API/broker/fake-provider tests; missing DB is an error, never a pass.

Set STEERARCO_TEST_DSNS to a JSON file containing restricted api/worker/broker/
writer/recovery DSNs and an administrative DSN able to create a disposable DB.
Every suite creates a separate PostgreSQL database; effect ledger and byte store
remain on disk until tearDownClass, with traces retained when TRACE_DIR is set.
"""
from __future__ import annotations
import base64
import copy
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from uuid import uuid4
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from steerarco import fixtures
from steerarco.api import Application, Handler
from steerarco.broker import Broker, one_request
from steerarco.contracts import ContractError, semantic_digest
from steerarco.database import Database, KernelError, seed_fixture
from steerarco.recovery import RecoveryService
from steerarco.storage import HTTPStore
from http.server import ThreadingHTTPServer

REPO=Path(__file__).resolve().parents[2]

def port():
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]

def envelope(params=None,revision='1',binding=None,challenge=None):
    return {'schema_version':'steerarco.command/1','expected_revision':revision,'binding_digest':binding,'challenge':challenge,'parameters':params or {}}

class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=Path(os.environ.get('STEERARCO_TEST_DSNS','/tmp/steerarco-test-dsns.json'))
        if not path.exists():raise RuntimeError('NOT_RUN: real PostgreSQL 18 role DSNs required in STEERARCO_TEST_DSNS')
        original=json.loads(path.read_text());cls.dbname='runtime_'+uuid4().hex[:16]
        with psycopg.connect(original['admin'],autocommit=True) as conn:
            if int(conn.execute('SHOW server_version_num').fetchone()[0])//10000!=18:raise RuntimeError('PostgreSQL18 required')
            conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(cls.dbname)))
        cls.dsns={k:make_conninfo(v,dbname=cls.dbname) for k,v in original.items()};cls.admin=cls.dsns['admin']
        with psycopg.connect(cls.admin,autocommit=True) as conn:
            for migration in sorted((REPO/'db').glob('[0-9]*.sql')):conn.execute(migration.read_text(),prepare=False)
        os.environ['STEERARCO_MODE']='local-fixture';seed_fixture(cls.admin)
        cls.temp=tempfile.TemporaryDirectory(prefix='steerarco-workflow-');cls.logs=[];cls.children=[]
        cls.env={**os.environ,'PYTHONPATH':str(REPO/'backend'),'STEERARCO_MODE':'local-fixture','NO_PROXY':'*','no_proxy':'*','STEERARCO_STORE_TOKEN':'workflow-local-writer','STEERARCO_BROKER_TOKEN':'workflow-local-broker'}
        cls.store_port=port();cls.fake_port=port();cls.broker_port=port()
        cls.env.update(STEERARCO_STORE_URL=f'http://127.0.0.1:{cls.store_port}',FAKE_PROVIDER_URL=f'http://127.0.0.1:{cls.fake_port}',STEERARCO_BROKER_URL=f'http://127.0.0.1:{cls.broker_port}',FAKE_PROVIDER_DB=cls.temp.name+'/provider.sqlite')
        cls.writer=cls.launch(['steerarco.storage','serve','--root',cls.temp.name+'/store','--port',str(cls.store_port)],DATABASE_URL=cls.dsns['writer'])
        cls.fake=cls.launch(['steerarco.broker','--fake-provider','--port',str(cls.fake_port)])
        cls.wait_http(cls.store_port);cls.wait_http(cls.fake_port)
        cls.store=HTTPStore(cls.env['STEERARCO_STORE_URL'],cls.env['STEERARCO_STORE_TOKEN']);cls.db=Database(cls.dsns['api'])
        cls.app=Application(cls.db,cls.store,'workflow-human-secret',recovery=RecoveryService(cls.dsns['api'],cls.store))
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);cls.http.app=cls.app;threading.Thread(target=cls.http.serve_forever,daemon=True).start()
        cls.human=next(i for i in fixtures.identities() if i['token']=='local-human-a');cls.agent=next(i for i in fixtures.identities() if i['token']=='local-agent-a');cls.other=next(i for i in fixtures.identities() if i['token']=='local-human-b')
        cls.traces=[]
    @classmethod
    def launch(cls,args,**env):
        log=open(cls.temp.name+'/'+uuid4().hex+'.log','w+');cls.logs.append(log)
        process=subprocess.Popen([sys.executable,'-m',*args],cwd=REPO,env={**cls.env,**env},stdout=log,stderr=log)
        cls.children.append(process);return process
    @classmethod
    def wait_http(cls,p):
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            try:
                c=http.client.HTTPConnection('127.0.0.1',p,timeout=.2);c.request('GET','/health');r=c.getresponse();r.read();c.close()
                if r.status==200:return
            except OSError:pass
            time.sleep(.05)
        for log in cls.logs:log.flush();log.seek(0);print(log.read())
        raise RuntimeError('service did not become healthy')
    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        for child in cls.children:
            if child.poll() is None:child.terminate()
        for child in cls.children:
            try:child.wait(timeout=3)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        if os.environ.get('TRACE_DIR'):
            target=Path(os.environ['TRACE_DIR']);target.mkdir(parents=True,exist_ok=True);(target/'runtime-workflow.json').write_text(json.dumps(cls.traces,indent=2))
        for log in cls.logs:log.close()
        cls.temp.cleanup()
    def command(self,path,p=None,identity=None,key=None):return self.app.mutate(identity or self.human,path,key or str(uuid4()),p or envelope())
    def draft(self,fault='accept',profile='qualified_fake'):
        result=self.command('/tasks/drafts',envelope({'template':'invoice.send_current','request_text':'Send the curated current invoice','slots':{'fault':fault,'profile':profile}},'0'))
        root=result['entity_id'];d=self.app.details(self.human,root)
        self.command(f'/tasks/{root}/confirm',envelope({'draft_digest':d['draft_digest']},challenge=d['confirmation_challenge']))
        self.command(f'/tasks/{root}/plans',envelope({'contract_revision':'1','route_preference':'TEMPLATE'}))
        return root,self.app.details(self.human,root)
    def approve_start(self,root,d):
        rv=self.app.read(self.human,'/reviews/'+d['review_id'])
        self.command('/reviews/'+d['review_id']+'/decide',envelope({'decision':'APPROVE'},binding=rv['binding_digest'],challenge=rv['challenge']))
        self.command('/tasks/'+root+'/start',envelope({'plan_digest':d['plan_digest']}))
        return next(o for o in self.app.details(self.human,root)['operations'] if o['slot_name']=='invoice-send-primary')
    def send(self,op):return Broker(Database(self.dsns['broker']),self.store,self.env['FAKE_PROVIDER_URL']).dispatch(op['tenant_id'],op['operation_id'])
    def ledger(self,root,dim):return next(b for b in self.app.details(self.human,root)['budgets'] if b['dimension']==dim)
    def test_exact_review_and_normal_acceptance(self):
        root,d=self.draft();preview=self.app.read(self.human,f'/local/reviews/{d["review_id"]}/content');op=self.approve_start(root,d);self.send(op)
        after=self.app.details(self.human,root);self.assertEqual(after['operations'][0]['state'],'SUCCEEDED');self.assertEqual(self.ledger(root,'send_ops')['spent'],'1')
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:row=conn.execute('SELECT body,calls FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()
        self.assertEqual(row[0],base64.b64decode(preview['request_base64']));self.assertEqual(row[1],1)
        self.assertEqual(after['plan_digest'],d['plan_digest']);self.traces.append({'test':'exact_review_acceptance','root_id':root,'operation_id':op['operation_id'],'request_sha256':preview['request_digest'],'bytes':str(len(row[0])),'state':'SUCCEEDED'})
    def test_lost_response_qualified_replay_charges_same_identity(self):
        root,d=self.draft('drop_response');op=self.approve_start(root,d);self.send(op)
        after=self.app.details(self.human,root);self.assertEqual(after['operations'][0]['state'],'OUTCOME_UNKNOWN');self.assertEqual(self.ledger(root,'send_ops')['held'],'1')
        self.command(f'/local/operations/{op["operation_id"]}/replay');self.send(op)
        after=self.app.details(self.human,root);self.assertEqual(after['operations'][0]['state'],'SUCCEEDED');self.assertEqual(self.ledger(root,'attempt_calls')['spent'],'2');self.assertEqual(self.ledger(root,'app_egress_bytes')['spent'],str(2*int(op['request_bytes'])))
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:count,calls=conn.execute('SELECT count(*),max(calls) FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()
        self.assertEqual((count,calls),(1,2));self.traces.append({'test':'lost_reply_replay','root_id':root,'operation_id':op['operation_id'],'effects':'1','attempts':'2','bytes_charged':self.ledger(root,'app_egress_bytes')['spent']})
    def test_conservative_unknown_cannot_replay(self):
        root,d=self.draft('drop_response','conservative_fake');op=self.approve_start(root,d);self.send(op)
        with self.assertRaisesRegex(ContractError,'REPLAY_NOT_QUALIFIED'):self.command(f'/local/operations/{op["operation_id"]}/replay')
        self.assertEqual(self.ledger(root,'send_ops')['held'],'1');self.assertEqual(self.ledger(root,'attempt_calls')['spent'],'1')
    def test_no_agent_human_authority_and_cross_tenant(self):
        root,d=self.draft();rv=self.app.read(self.human,'/reviews/'+d['review_id'])
        with self.assertRaisesRegex(ContractError,'POLICY_DENIED'):self.command('/reviews/'+d['review_id']+'/decide',envelope({'decision':'APPROVE'},binding=rv['binding_digest'],challenge=rv['challenge']),self.agent)
        with self.assertRaisesRegex((KernelError,ContractError),'NOT_FOUND'):self.app.details(self.other,root)
        with self.assertRaisesRegex(ContractError,'UNAUTHENTICATED'):self.app.authenticate({'Authorization':'Bearer local-human-a'})
        with self.assertRaisesRegex(ContractError,'UNAUTHENTICATED'):self.app.login({'operator_key':'local-agent-a','tenant':'a'})
    def test_changed_approved_fields_rejected(self):
        root,d=self.draft();rv=self.app.read(self.human,'/reviews/'+d['review_id'])
        for mutation in ('to','subject','body','attachments','action','retry_until'):
            command=envelope({'decision':'APPROVE',mutation:'changed'},binding=rv['binding_digest'],challenge=rv['challenge'])
            with self.assertRaisesRegex(ContractError,'INVALID_SCHEMA'):self.command('/reviews/'+d['review_id']+'/decide',command)
        with self.assertRaisesRegex(ContractError,'APPROVAL_BINDING_MISMATCH'):self.command('/reviews/'+d['review_id']+'/decide',envelope({'decision':'APPROVE'},binding='0'*64,challenge=rv['challenge']))
        with self.assertRaisesRegex(ContractError,'VERSION_CHANGED'):self.command('/tasks/'+root+'/start',envelope({'plan_digest':d['plan_digest']},revision='2'))
    def test_http_strict_input_csrf_and_operator_login(self):
        def request(path,p,headers=None):
            c=http.client.HTTPConnection('127.0.0.1',self.http.server_port);c.request('POST',path,json.dumps(p).encode() if not isinstance(p,bytes) else p,{'Content-Type':'application/json',**(headers or {})});r=c.getresponse();result=(r.status,dict(r.getheaders()),json.loads(r.read()));c.close();return result
        status,headers,result=request('/v1/local/login',{'operator_key':'workflow-human-secret','tenant':'a'});self.assertEqual(status,200);cookie=headers['Set-Cookie'].split(';')[0]
        status,_,result=request('/v1/tasks/drafts',envelope({'template':'invoice.send_current','request_text':'x','slots':{}},'0'),{'Cookie':cookie,'Idempotency-Key':str(uuid4())});self.assertEqual((status,result['code']),(403,'CSRF_REQUIRED'))
        status,_,result=request('/v1/tasks/drafts',b'{"schema_version":"steerarco.command/1","schema_version":"steerarco.command/1"}',{'Cookie':cookie});self.assertNotEqual(status,202)
    def test_actual_broker_kill_restart_retains_unknown_and_recovery_pins(self):
        root,d=self.draft();prepared=self.app.recovery.prepare_fixture(self.human['tenant_id'],self.human['principal_id'],root,str(uuid4()));self.app.recovery.overwrite_fixture(self.human['tenant_id'],self.human['principal_id'],prepared['obligation_id'],str(uuid4()),prepared['forward_binding_digest'])
        op=self.approve_start(root,self.app.details(self.human,root));marker=self.temp.name+'/'+uuid4().hex+'.barrier'
        process=self.launch(['steerarco.broker','--port',str(self.broker_port)],DATABASE_URL=self.dsns['broker'],STEERARCO_TEST_PAUSE_AFTER_PROVIDER=marker);self.wait_http(self.broker_port)
        errors=[]
        def invoke():
            try:one_request(self.env['STEERARCO_BROKER_URL'],'POST','/dispatch',json.dumps({'tenant_id':op['tenant_id'],'operation_id':op['operation_id']}).encode(),{'Authorization':'Bearer '+self.env['STEERARCO_BROKER_TOKEN']},30)
            except Exception as exc:errors.append(type(exc).__name__)
        thread=threading.Thread(target=invoke);thread.start();deadline=time.monotonic()+15
        while not Path(marker).exists() and time.monotonic()<deadline:time.sleep(.05)
        self.assertTrue(Path(marker).exists(),'provider acceptance barrier not reached');self.assertIn('ACCEPTED',Path(marker).read_text());process.kill();process.wait();thread.join(3)
        after=self.app.details(self.human,root);self.assertEqual(next(o for o in after['operations'] if o['operation_id']==op['operation_id'])['state'],'ATTEMPT_STARTED');self.assertEqual(self.ledger(root,'send_ops')['held'],'1');self.assertEqual(self.ledger(root,'write_ops')['held'],'1');self.assertGreater(int(after['recovery'][0]['pins']),0)
        restarted=self.launch(['steerarco.broker','--port',str(self.broker_port)],DATABASE_URL=self.dsns['broker']);self.wait_http(self.broker_port)
        service=fixtures.fixture_id('a','service');worker=Database(self.dsns['worker']);deadline=time.monotonic()+18
        while time.monotonic()<deadline:
            worker.command(op['tenant_id'],service,'recover',str(uuid4()),{'operation_id':op['operation_id']})
            if self.app.operation(self.human,op['operation_id'])[0]['state']=='OUTCOME_UNKNOWN':break
            time.sleep(.25)
        self.assertEqual(self.app.operation(self.human,op['operation_id'])[0]['state'],'OUTCOME_UNKNOWN');self.assertEqual(self.ledger(root,'send_ops')['held'],'1');self.assertEqual(self.ledger(root,'write_ops')['held'],'1')
        self.command(f'/local/operations/{op["operation_id"]}/replay');status,result=one_request(self.env['STEERARCO_BROKER_URL'],'POST','/dispatch',json.dumps({'tenant_id':op['tenant_id'],'operation_id':op['operation_id']}).encode(),{'Authorization':'Bearer '+self.env['STEERARCO_BROKER_TOKEN']},30);self.assertEqual(status,200,result)
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:row=conn.execute('SELECT count(*),max(calls) FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()
        self.assertEqual(row,(1,2));self.traces.append({'test':'actual_process_kill_restart','signal':'SIGKILL','root_id':root,'operation_id':op['operation_id'],'barrier':'ACCEPTED before finish SQL','unknown_holds':['send_ops','write_ops'],'effect_count':'1','calls':'2'})
        restarted.terminate();restarted.wait()

if __name__=='__main__':unittest.main()
