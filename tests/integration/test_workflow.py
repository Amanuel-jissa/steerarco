"""Real PostgreSQL/API/broker/fake-provider tests; missing DB is an error, never a pass.

Set STEERARCO_TEST_ADMIN_DSN to a controller-only administrative DSN able to
create a disposable DB and restricted logins. Never pass it to app services.
Every suite creates a separate PostgreSQL database; effect ledger and byte store
remain on disk until tearDownClass, with traces retained when TRACE_DIR is set.
"""
from __future__ import annotations
import base64
import copy
import contextlib
import io
import http.client
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch
import signal
import secrets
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
from tests.integration.send_pin_cases import SendPinCases
from tests.integration.review_mutation_cases import ReviewMutationCases

REPO=Path(__file__).resolve().parents[2]

def port():
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]

def envelope(params=None,revision='1',binding=None,challenge=None):
    return {'schema_version':'steerarco.command/1','expected_revision':revision,'binding_digest':binding,'challenge':challenge,'parameters':params or {}}

class WorkflowTests(SendPinCases, ReviewMutationCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        admin_dsn=os.environ.get('STEERARCO_TEST_ADMIN_DSN')
        if not admin_dsn:raise RuntimeError('NOT_RUN: STEERARCO_TEST_ADMIN_DSN must authorize disposable PostgreSQL 18 database and restricted role creation')
        cls.dbname='runtime_'+uuid4().hex[:16]
        with psycopg.connect(admin_dsn,autocommit=True) as conn:
            if int(conn.execute('SHOW server_version_num').fetchone()[0])//10000!=18:raise RuntimeError('PostgreSQL18 required')
            conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(cls.dbname)))
        cls.admin=make_conninfo(admin_dsn,dbname=cls.dbname);cls.dsns={'admin':cls.admin}
        with psycopg.connect(cls.admin,autocommit=True) as conn:
            for migration in sorted((REPO/'db').glob('[0-9]*.sql')):conn.execute(migration.read_text(),prepare=False)
            for role in ('api','authority','worker','broker','writer','recovery','janitor'):
                login=cls.dbname+'_'+role;password=secrets.token_urlsafe(32)
                conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login),sql.Literal(password)))
                conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier('steerarco_'+role),sql.Identifier(login)))
                cls.dsns[role]=make_conninfo(cls.admin,user=login,password=password)
        os.environ['STEERARCO_MODE']='local-fixture';seed_fixture(cls.admin)
        cls.temp=tempfile.TemporaryDirectory(prefix='steerarco-workflow-');cls.logs=[];cls.children=[]
        cls.env={**os.environ,'PYTHONPATH':str(REPO/'backend'),'STEERARCO_MODE':'local-fixture','NO_PROXY':'*','no_proxy':'*','STEERARCO_STORE_TOKEN':'workflow-local-writer','STEERARCO_BROKER_TOKEN':'workflow-local-broker'}
        cls.store_port=port();cls.fake_port=port();cls.broker_port=port()
        cls.env.update(STEERARCO_STORE_URL=f'http://127.0.0.1:{cls.store_port}',FAKE_PROVIDER_URL=f'http://127.0.0.1:{cls.fake_port}',STEERARCO_BROKER_URL=f'http://127.0.0.1:{cls.broker_port}',FAKE_PROVIDER_DB=cls.temp.name+'/provider.sqlite')
        cls.writer=cls.launch(['steerarco.storage','serve','--root',cls.temp.name+'/store','--port',str(cls.store_port)],DATABASE_URL=cls.dsns['writer'])
        cls.fake=cls.launch(['steerarco.broker','--fake-provider','--port',str(cls.fake_port)])
        cls.wait_http(cls.store_port);cls.wait_http(cls.fake_port)
        cls.store=HTTPStore(cls.env['STEERARCO_STORE_URL'],cls.env['STEERARCO_STORE_TOKEN']);cls.db=Database(cls.dsns['authority'])
        cls.app=Application(cls.db,cls.store,'workflow-human-secret',recovery=RecoveryService(cls.dsns['authority'],cls.store))
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);cls.http.app=cls.app;threading.Thread(target=cls.http.serve_forever,daemon=True).start()
        cls.human=next(i for i in fixtures.identities() if i['token']=='local-human-a');cls.agent=next(i for i in fixtures.identities() if i['token']=='local-agent-a');cls.other=next(i for i in fixtures.identities() if i['token']=='local-human-b')
        cls.traces=[];cls.observed=[]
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
                c=http.client.HTTPConnection('127.0.0.1',p,timeout=2);c.request('GET','/health');r=c.getresponse();r.read();c.close()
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
            target=Path(os.environ['TRACE_DIR']);target.mkdir(parents=True,exist_ok=True);(target/'runtime-workflow.json').write_text(json.dumps({'database':cls.dbname,'postgresql':'18','source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip(),'source_sha256':{str(f.relative_to(REPO)):hashlib.sha256(f.read_bytes()).hexdigest() for pattern in ('backend/steerarco/*.py','db/*.sql','tests/integration/*.py') for f in REPO.glob(pattern)},'configuration':{'mode':'local-fixture','provider':'persistent-sqlite','identities':'curated a/b','faults':'deterministic first-call drop or accepted-before-settle barrier'},'results':cls.observed,'traces':cls.traces},indent=2))
            for n,log in enumerate(cls.logs):
                log.flush();log.seek(0);(target/f'workflow-service-{n}.log').write_text(log.read())
        for log in cls.logs:log.close()
        cls.temp.cleanup()
    def setUp(self):self.started=time.monotonic()
    def tearDown(self):
        result=self._outcome.result
        errors=[text for test,text in getattr(result,'errors',[]) if test is self or getattr(test,'test_case',None) is self]
        failures=[text for test,text in getattr(result,'failures',[]) if test is self or getattr(test,'test_case',None) is self]
        # pytest supplies a unittest adapter without TestResult.errors/failures.
        # The unittest outcome still records whether the test body succeeded;
        # pytest's JUnit report remains the authoritative aggregate result.
        status='ERROR' if errors else 'FAIL' if failures or not self._outcome.success else 'PASS'
        self.observed.append({'test':self.id(),'status':status,'duration_ms':str(round(1000*(time.monotonic()-self.started)))})
    def command(self,path,p=None,identity=None,key=None):return self.app.mutate(identity or self.human,path,key or str(uuid4()),p or envelope())
    def draft(self,fault='accept',profile='qualified_fake',identity=None):
        identity=identity or self.human
        result=self.command('/tasks/drafts',envelope({'template':'invoice.send_current','request_text':'Send the curated current invoice','slots':{'fault':fault,'profile':profile}},'0'),identity)
        root=result['entity_id'];d=self.app.details(identity,root)
        self.command(f'/tasks/{root}/confirm',envelope({'draft_digest':d['draft_digest']},challenge=d['confirmation_challenge']),identity)
        self.command(f'/tasks/{root}/plans',envelope({'contract_revision':'1','route_preference':'TEMPLATE'}),identity)
        return root,self.app.details(identity,root)
    def approve_start(self,root,d,identity=None):
        identity=identity or self.human
        rv=self.app.read(identity,'/reviews/'+d['review_id'])
        self.command('/reviews/'+d['review_id']+'/decide',envelope({'decision':'APPROVE'},binding=rv['binding_digest'],challenge=rv['challenge']),identity)
        self.command('/tasks/'+root+'/start',envelope({'plan_digest':d['plan_digest']}),identity)
        return next(o for o in self.app.details(identity,root)['operations'] if o['slot_name']=='invoice-send-primary')
    def send(self,op):return Broker(Database(self.dsns['broker']),self.store,self.env['FAKE_PROVIDER_URL']).dispatch(op['tenant_id'],op['operation_id'])
    def ledger(self,root,dim):return next(b for b in self.app.details(self.human,root)['budgets'] if b['dimension']==dim)
    def test_exact_review_and_normal_acceptance(self):
        root,d=self.draft();preview=self.app.read(self.human,f'/local/reviews/{d["review_id"]}/content');op=self.approve_start(root,d);self.send(op)
        after=self.app.details(self.human,root);self.assertEqual(after['operations'][0]['state'],'SUCCEEDED');self.assertEqual(self.ledger(root,'send_ops')['spent'],'1')
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:row=conn.execute('SELECT body,calls FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()
        self.assertEqual(row[0],base64.b64decode(preview['request_base64']));self.assertEqual(row[1],1)
        from steerarco.contracts import validate_record
        validate_record(self.app.read(self.human,f'/tasks/{root}'),'RunState')
        nodes=self.app.read(self.human,f'/tasks/{root}/nodes');self.assertEqual(nodes[0]['state'],'SUCCEEDED');validate_record(nodes[0],'NodeExecution')
        for event in self.app.read(self.human,f'/tasks/{root}/events'):validate_record(event,'Event')
        snapshot=self.app.snapshot(self.human,root);self.assertTrue(any(v['status']=='VALID' for v in snapshot['validation_reports']))
        self.assertEqual(after['plan_digest'],d['plan_digest']);self.traces.append({'test':'exact_review_acceptance','root_id':root,'operation_id':op['operation_id'],'request_sha256':preview['request_digest'],'bytes':str(len(row[0])),'state':'SUCCEEDED','snapshot':after})
        attempt=snapshot['attempts'][0]
        Database(self.dsns['broker']).command(op['tenant_id'],fixtures.fixture_id('a','service'),'finish',str(uuid4()),{
            'operation_id':op['operation_id'],'attempt_number':attempt['number'],'fence':attempt['fence'],
            'outcome':'NO_EFFECT','evidence':{'fixture_receipt':'contradictory terminal receipt'},'provider_message_id':None})
        run=self.app.run(self.human,root);validate_record(run,'RunState')
        self.assertEqual(run['outcome'],'SUCCEEDED');self.assertEqual(run['health_flags'],['UNCERTAIN_EFFECT'])
        self.assertEqual(run['unresolved_operation_ids'],[])
        self.assertEqual(self.ledger(root,'send_ops')['spent'],'1')
        self.assertEqual(self.app.details(self.human,root)['operations'][0]['state'],'SUCCEEDED')
        self.traces.append({'test':'contradictory_receipt_visible_in_run','root_id':root,'run':run})
    def test_lost_response_qualified_replay_charges_same_identity(self):
        root,d=self.draft('drop_response');op=self.approve_start(root,d);self.send(op)
        after=self.app.details(self.human,root);self.assertEqual(after['operations'][0]['state'],'OUTCOME_UNKNOWN');self.assertEqual(self.ledger(root,'send_ops')['held'],'1')
        self.command(f'/local/operations/{op["operation_id"]}/replay');self.send(op)
        after=self.app.details(self.human,root);self.assertEqual(after['operations'][0]['state'],'SUCCEEDED');self.assertEqual(self.ledger(root,'attempt_calls')['spent'],'2');self.assertEqual(self.ledger(root,'app_egress_bytes')['spent'],str(2*int(op['request_bytes'])))
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:count,calls=conn.execute('SELECT count(*),max(calls) FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()
        self.assertEqual((count,calls),(1,2));self.traces.append({'test':'lost_reply_replay','root_id':root,'operation_id':op['operation_id'],'effects':'1','attempts':'2','bytes_charged':self.ledger(root,'app_egress_bytes')['spent'],'snapshot':after})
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
        for mutation in ('sender','to','cc','bcc','subject','body','attachments','attachment_filename','attachment_version','attachment_sha256','action','adapter','max_attempts','max_request_bytes','commit_before','retry_until'):
            command=envelope({'decision':'APPROVE',mutation:'changed'},binding=rv['binding_digest'],challenge=rv['challenge'])
            with self.assertRaisesRegex(ContractError,'INVALID_SCHEMA'):self.command('/reviews/'+d['review_id']+'/decide',command)
        with self.assertRaisesRegex(ContractError,'APPROVAL_BINDING_MISMATCH'):self.command('/reviews/'+d['review_id']+'/decide',envelope({'decision':'APPROVE'},binding='0'*64,challenge=rv['challenge']))
        with self.assertRaisesRegex(ContractError,'VERSION_CHANGED'):self.command('/tasks/'+root+'/start',envelope({'plan_digest':d['plan_digest']},revision='2'))
    def test_current_source_version_and_revocation_before_attempt(self):
        for gate in ('contact','revocation','deadline'):
            root,d=self.draft();op=self.approve_start(root,d)
            tenant=self.human['tenant_id'];inv=fixtures.catalog(tenant)
            with psycopg.connect(self.admin) as conn:
                if gate=='contact':conn.execute('UPDATE steerarco.contacts SET revision=2 WHERE tenant_id=%s AND contact_id=%s',(tenant,inv['contact_id']))
                elif gate=='revocation':conn.execute('UPDATE steerarco.memberships SET revoked_at=now() WHERE tenant_id=%s AND principal_id=%s',(tenant,self.human['principal_id']))
                else:conn.execute("UPDATE steerarco.roots SET deadline=now()-interval '1 second' WHERE tenant_id=%s AND root_id=%s",(tenant,root))
            try:
                with self.assertRaises((ContractError,KernelError)):self.send(op)
                with psycopg.connect(self.admin) as conn:
                    attempts=conn.execute('SELECT count(*) FROM steerarco.attempts WHERE tenant_id=%s AND operation_id=%s',(tenant,op['operation_id'])).fetchone()[0]
                    self.assertEqual(attempts,0)
            finally:
                with psycopg.connect(self.admin) as conn:
                    if gate=='contact':conn.execute('UPDATE steerarco.contacts SET revision=1 WHERE tenant_id=%s AND contact_id=%s',(tenant,inv['contact_id']))
                    elif gate=='revocation':conn.execute('UPDATE steerarco.memberships SET revoked_at=NULL WHERE tenant_id=%s AND principal_id=%s',(tenant,self.human['principal_id']))
            with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:self.assertEqual(conn.execute('SELECT count(*) FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()[0],0)
        self.traces.append({'test':'current_source_revocation_deadline','checks':['contact_revision','membership_revocation','task_deadline'],'durable_attempts':'0','provider_effects':'0'})
    def test_command_idempotency_and_changed_request(self):
        key=str(uuid4());p=envelope({'template':'invoice.send_current','request_text':'same request','slots':{}},'0')
        first=self.command('/tasks/drafts',p,key=key);second=self.command('/tasks/drafts',p,key=key);self.assertEqual(first['entity_id'],second['entity_id'])
        changed=copy.deepcopy(p);changed['parameters']['request_text']='different'
        with self.assertRaisesRegex(KernelError,'COMMAND_HASH_MISMATCH'):self.command('/tasks/drafts',changed,key=key)
        unchanged=self.command('/tasks/drafts',p,key=key);self.assertEqual(first,unchanged)
        changed=copy.deepcopy(p);changed['challenge']='different unused envelope field'
        with self.assertRaisesRegex(KernelError,'COMMAND_HASH_MISMATCH'):self.command('/tasks/drafts',changed,key=key)
        root,d=self.draft();plan_key=str(uuid4());plan=envelope({'contract_revision':'1','route_preference':'TEMPLATE'})
        initial=self.command(f'/tasks/{root}/plans',plan,key=plan_key)
        self.assertEqual(self.command(f'/tasks/{root}/plans',plan,key=plan_key),initial)
        plan['binding_digest']='0'*64
        with self.assertRaisesRegex(KernelError,'COMMAND_HASH_MISMATCH'):self.command(f'/tasks/{root}/plans',plan,key=plan_key)
    def test_outbox_republication_does_not_replay_provider(self):
        from steerarco.worker import tick
        root,d=self.draft();op=self.approve_start(root,d);self.send(op)
        tenant=op['tenant_id'];service=fixtures.fixture_id('a','service');worker=Database(self.dsns['worker'])
        # Published event references are at-least-once hints; operation state is
        # re-read separately. Re-exposing the same event must not invoke a send.
        with psycopg.connect(self.admin) as conn:
            conn.execute('UPDATE steerarco.outbox SET published_at=NULL WHERE tenant_id=%s AND event_id IN (SELECT event_id FROM steerarco.events WHERE tenant_id=%s AND root_id=%s)',(tenant,tenant,root))
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            for _ in range(10):
                tick(worker,'http://127.0.0.1:'+str(port()),'unused-no-call')
                if not worker.pending_outbox(tenant,service):break
        first=[json.loads(line) for line in output.getvalue().splitlines() if line]
        self.assertTrue(any(e['root_id']==root for e in first))
        self.assertFalse(any(e['root_id']==root for e in worker.pending_outbox(tenant,service)))
        with psycopg.connect(self.admin) as conn:
            event=conn.execute('SELECT event_id FROM steerarco.events WHERE tenant_id=%s AND root_id=%s ORDER BY sequence LIMIT 1',(tenant,root)).fetchone()[0]
            conn.execute('UPDATE steerarco.outbox SET published_at=NULL WHERE tenant_id=%s AND event_id=%s',(tenant,event))
        output=io.StringIO()
        with contextlib.redirect_stdout(output):tick(worker,'http://127.0.0.1:'+str(port()),'unused-no-call')
        self.assertIn(str(event),output.getvalue())
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:self.assertEqual(conn.execute('SELECT calls FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()[0],1)
        self.assertEqual(self.ledger(root,'attempt_calls')['spent'],'1')
        self.traces.append({'test':'outbox_republication','event_id':str(event),'root_id':root,'provider_calls':'1','event_republished':True})
    def test_database_outage_prevents_any_provider_call(self):
        root,d=self.draft();op=self.approve_start(root,d)
        unreachable=make_conninfo(self.dsns['broker'],host='127.0.0.1',port=port(),connect_timeout=1)
        with self.assertRaises(psycopg.OperationalError):Broker(Database(unreachable),self.store,self.env['FAKE_PROVIDER_URL']).dispatch(op['tenant_id'],op['operation_id'])
        current=self.app.operation(self.human,op['operation_id'])[0];self.assertEqual(current['attempt_count'],'0');self.assertEqual(current['state'],'DISPATCH_COMMITTED');self.assertEqual(self.ledger(root,'send_ops')['held'],'1')
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:self.assertEqual(conn.execute('SELECT count(*) FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()[0],0)
        self.traces.append({'test':'database_outage','fault':'controller-selected closed PostgreSQL TCP port','attempts':'0','provider_effects':'0','held_send':'1','operation_id':op['operation_id']})
    def test_fake_replay_cutoff_expiry_preserves_unknown_hold(self):
        tenant=self.human['tenant_id'];config=hashlib.sha256(b'{"profile":"qualified_fake","provider":"fixture-v1"}').hexdigest()
        with psycopg.connect(self.admin) as conn:
            previous=conn.execute('SELECT capabilities FROM steerarco.connector_configs WHERE tenant_id=%s AND config_digest=%s',(tenant,config)).fetchone()[0]
            # Configure a zero replay window before proposing the fixture task.
            conn.execute("UPDATE steerarco.connector_configs SET capabilities=jsonb_set(capabilities,'{window_seconds}','\"0\"'::jsonb) WHERE tenant_id=%s AND config_digest=%s",(tenant,config))
        try:
            root,d=self.draft('drop_response');op=self.approve_start(root,d);self.send(op)
            self.command(f'/local/operations/{op["operation_id"]}/replay')
            with self.assertRaisesRegex(KernelError,'RETRY_WINDOW_CLOSED'):self.send(op)
            current=self.app.operation(self.human,op['operation_id'])[0];self.assertEqual(current['state'],'OUTCOME_UNKNOWN');self.assertEqual(current['attempt_count'],'1');self.assertEqual(self.ledger(root,'send_ops')['held'],'1')
            with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:self.assertEqual(conn.execute('SELECT calls FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()[0],1)
        finally:
            from psycopg.types.json import Jsonb
            with psycopg.connect(self.admin) as conn:conn.execute('UPDATE steerarco.connector_configs SET capabilities=%s WHERE tenant_id=%s AND config_digest=%s',(Jsonb(previous),tenant,config))
        self.traces.append({'test':'expired_fake_replay_cutoff','fault':'controller configures zero qualified replay window before proposal','operation_id':op['operation_id'],'attempts':'1','provider_calls':'1','held_send':'1'})
    def test_measured_host_database_clock_skew_blocks_startup(self):
        class FastHostClock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime.now(tz)+timedelta(seconds=10)
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:before=conn.execute('SELECT count(*) FROM effects').fetchone()[0]
        with patch('steerarco.database.datetime',FastHostClock):
            with self.assertRaisesRegex(KernelError,'CLOCK_SKEW'):Broker(Database(self.dsns['broker']),self.store,self.env['FAKE_PROVIDER_URL'])
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:self.assertEqual(conn.execute('SELECT count(*) FROM effects').fetchone()[0],before)
        self.traces.append({'test':'startup_clock_skew','fault':'host clock injected +10 seconds against real PostgreSQL clock','guard_limit_seconds':'2','provider_effect_delta':'0'})
    def test_second_tenant_uses_its_own_actual_invoice_bytes(self):
        root,d=self.draft(identity=self.other);op=self.approve_start(root,d,self.other);self.send(op)
        preview=self.app.read(self.other,f'/local/reviews/{d["review_id"]}/content')
        self.assertEqual(base64.b64decode(preview['attachment']['base64']),fixtures.invoice_pdf(self.other['tenant_id']))
        self.assertNotEqual(base64.b64decode(preview['attachment']['base64']),fixtures.invoice_pdf(self.human['tenant_id']))
        with self.assertRaisesRegex((ContractError,KernelError),'NOT_FOUND'):self.app.read(self.human,f'/local/reviews/{d["review_id"]}/content')
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:self.assertEqual(conn.execute('SELECT body FROM effects WHERE provider_key=?',(op['provider_key'],)).fetchone()[0],base64.b64decode(preview['request_base64']))
        self.traces.append({'test':'second_tenant_actual_bytes','tenant_id':self.other['tenant_id'],'operation_id':op['operation_id'],'attachment_sha256':preview['attachment']['sha256'],'foreign_read':'NOT_FOUND'})
    def test_api_cancel_revokes_restore_authority_but_preserves_hold(self):
        root,d=self.draft(identity=self.other);tenant=self.other['tenant_id'];actor=self.other['principal_id']
        prepared=self.app.recovery.prepare_fixture(tenant,actor,root,str(uuid4()));active=self.app.recovery.overwrite_fixture(tenant,actor,prepared['obligation_id'],str(uuid4()),prepared['forward_binding_digest'])
        self.command(f'/tasks/{root}/cancel',envelope({'recovery_choice':'REVOKE_RESTORE','reason':'Explicit operator cancellation'}),self.other)
        after=self.app.details(self.other,root);obligation=after['recovery'][0]
        self.assertEqual(after['outcome'],'CANCELLED');self.assertEqual(obligation['state'],'EXPIRED_NEEDS_REVIEW');self.assertEqual(obligation['head_version_id'],active['head_version_id'])
        self.assertEqual(next(b for b in after['budgets'] if b['dimension']=='write_ops')['held'],'1');self.assertEqual(obligation['pins'],'4')
        result=self.command(f'/obligations/{obligation["obligation_id"]}/restore',envelope({'expected_head':obligation['forward_result_version_id']},obligation['revision']),self.other)
        self.assertEqual(result['status'],'EXPIRED_NEEDS_REVIEW')
        self.assertEqual(self.app.details(self.other,root)['recovery'][0]['head_version_id'],active['head_version_id'])
        self.traces.append({'test':'API cancel REVOKE_RESTORE','root_id':root,'outcome':'CANCELLED','restore_hold':'1','pins':'4','state':'EXPIRED_NEEDS_REVIEW'})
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
        self.assertEqual(row,(1,2));self.traces.append({'test':'actual_process_kill_restart','signal':'SIGKILL','root_id':root,'operation_id':op['operation_id'],'barrier':'ACCEPTED before finish SQL','unknown_holds':['send_ops','write_ops'],'effect_count':'1','calls':'2','snapshot':self.app.details(self.human,root)})
        recovery=self.app.recovery.inspect(op['tenant_id'],self.human['principal_id'],obligation_id=prepared['obligation_id'])
        restored=self.app.recovery.restore(op['tenant_id'],self.human['principal_id'],prepared['obligation_id'],recovery['revision'],recovery['forward_result_version_id'],str(uuid4()))
        self.assertEqual(restored['state'],'RESTORED')
        restarted.terminate();restarted.wait()

if __name__=='__main__':unittest.main()
