"""Real PostgreSQL acceptance. No SQLite/reference substitution; missing DSNs fail.

STEERARCO_TEST_DSNS names a JSON file containing admin/api/broker/writer DSNs.
Tests retain their UUID-root records and JSON evidence; never reset the database.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import secrets
import subprocess
import sys
import threading
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from psycopg import sql
from psycopg.conninfo import make_conninfo
from steerarco import fixtures
from steerarco.contracts import semantic_digest
from steerarco.execution_validation import request_commitment
from steerarco.database import Database, KernelError, fixture_ids, wire, seed_fixture

EVIDENCE = Path(os.environ.get('STEERARCO_EVIDENCE_DIR','docs/evidence/ledger'))


class LedgerAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('STEERARCO_TEST_DSNS'):
            cls.dsns=json.loads(Path(os.environ['STEERARCO_TEST_DSNS']).read_text())
        else:
            admin=os.environ.get('STEERARCO_TEST_ADMIN_DSN')
            if not admin:raise RuntimeError('NOT_RUN: STEERARCO_TEST_ADMIN_DSN must authorize an isolated PostgreSQL18 acceptance database')
            name='ledger_'+uuid4().hex[:16]
            with psycopg.connect(admin,autocommit=True) as conn:
                conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            cls.dsns={'admin':make_conninfo(admin,dbname=name)}
            with psycopg.connect(cls.dsns['admin'],autocommit=True) as conn:
                for migration in sorted((Path(__file__).resolve().parents[2]/'db').glob('[0-9]*.sql')):
                    conn.execute(migration.read_text(),prepare=False)
                for role in ('api','authority','worker','broker','writer','recovery','janitor'):
                    login=name+'_'+role;password=secrets.token_urlsafe(32)
                    conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login),sql.Literal(password)))
                    conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier('steerarco_'+role),sql.Identifier(login)))
                    cls.dsns[role]=make_conninfo(cls.dsns['admin'],user=login,password=password)
            os.environ['STEERARCO_MODE']='local-fixture';seed_fixture(cls.dsns['admin'])
        # Human algorithm fixtures use the authority login. The separate API
        # login remains restricted and is exercised directly by C4 role tests.
        cls.api=Database(cls.dsns['authority']);cls.broker=Database(cls.dsns['broker']);cls.writer=Database(cls.dsns['writer'])
        cls.ids=fixture_ids('a');cls.t=cls.ids['tenant'];cls.h=cls.ids['human'];cls.s=cls.ids['service']
        with psycopg.connect(cls.dsns['admin']) as c:
            version=c.execute('SHOW server_version').fetchone()[0]
            if not version.startswith('18.'):raise AssertionError(f'Requires PostgreSQL18, got {version}')
        repo=Path(__file__).resolve().parents[2]
        cls.trace_metadata={'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip(),'source_files':{str(p.relative_to(repo)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [*sorted((repo/'db').glob('[0-9]*.sql')),Path(__file__),repo/'backend/steerarco/database.py']},'command':[sys.executable,'-m','unittest',*sys.argv[1:]],'postgres':version,'seed':'17','scope':'isolated synthetic PostgreSQL ledger; provider qualification excluded'}
        cls.version=version;EVIDENCE.mkdir(parents=True,exist_ok=True)

    def cmd(self,route,p,*,actor=None,key=None,db=None):
        return (db or self.api).command(self.t,actor or self.h,route,key or str(uuid4()),p)

    def root(self,send='1',slots=None,limits=None,budgets=None):
        root=str(uuid4());scope=str(uuid4());contract=fixtures.contract(self.t,self.h,root)
        if limits:contract['limits'].update(limits)
        contract['budgets'].update(send_ops=str(send),attempt_calls='1000',app_egress_bytes='10000000')
        if budgets:contract['budgets'].update(budgets)
        self.cmd('draft',{'root_id':root,'scope_id':scope,'contract':contract,'contract_digest':semantic_digest('task',contract),'deadline':contract['deadline'],'budgets':contract['budgets'],'allowed_slots':slots or ['invoice-send-primary']})
        self.cmd('confirm',{'root_id':root,'expected_revision':'1','contract_digest':semantic_digest('task',contract),'challenge_digest':hashlib.sha256(root.encode()).hexdigest()})
        return root,scope,contract

    def resource(self,data=b'{}'):
        rid=str(uuid4());generation=str(uuid4());digest=hashlib.sha256(data).hexdigest()
        self.cmd('resource',{'resource_id':rid,'kind':'BLOB','storage_generation':generation,'storage_locator':rid,'digest':digest,'byte_length':str(len(data))},actor=self.s,db=self.writer)
        return {'blob_id':rid,'storage_generation':generation,'sha256':digest,'byte_length':str(len(data)),'media_type':'application/json'}

    def operation(self,root,scope,c,slot='invoice-send-primary',profile='qualified_fake',actor=None,payload_data=b'{}'):
        op=str(uuid4());review=str(uuid4());payload=self.resource(payload_data);action=fixtures.registry()[1]['action']
        content=fixtures.content(self.t);refs={k:payload for k in ('subject','body','attachment')};msg=fixtures.message(self.t,root,refs)
        cfg=hashlib.sha256(json.dumps({'provider':'fixture-v1','profile':profile},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        request_digest=request_commitment(payload_data,cfg,fixtures.registry()[1]['adapter'],msg['sender_identity_id'])
        binding={'mode':'FORWARD','reconciles_operation_id':None,'tenant_id':self.t,'root_id':root,'scope_id':scope,'operation_id':op,'effect_slot':slot,'generation':'1','node_id':str(uuid4()),'action':action,'contract_revision':'1','plan_revision':'1','policy_epoch':'1','manifest_digest':semantic_digest('message',msg),'request_digest':request_digest,'payload':payload,'adapter_config_digest':cfg,'provider_key':'test-'+op}
        p={k:binding[k] for k in ('root_id','scope_id','operation_id','node_id','generation','contract_revision','plan_revision','policy_epoch','request_digest','adapter_config_digest','provider_key')}
        p.update(slot_name=slot,action_digest=action['digest'],binding_digest=semantic_digest('operation-binding',binding),payload_resource_id=payload['blob_id'],retry_until=c['deadline'],request_bytes=payload['byte_length'],binding=binding,manifest=msg,plan={'action':fixtures.registry()[1]},review_id=review,nonce_digest=hashlib.sha256(review.encode()).hexdigest(),source_versions={'client_id':self.ids['client'],'contact_id':self.ids['contact'],'contact_revision':'1','invoice_version_id':self.ids['invoice'],'catalog_revision':'1'})
        if not hasattr(self,'source_evidence'):self.source_evidence={}
        if root not in self.source_evidence:self.source_evidence[root]=fixtures.rendering_evidence(self.t,root,msg,c)
        p['evidence_records']=[self.source_evidence[root]]
        self.cmd('propose',p,actor=actor)
        self.cmd('approve',{'operation_id':op,'binding_digest':p['binding_digest'],'review_id':review,'nonce_digest':p['nonce_digest'],'max_attempts':'3','max_request_bytes':p['request_bytes'],'commit_before':fixtures.now_plus(600),'retry_until':c['deadline']})
        return p

    def reserve(self,p):return self.cmd('reserve',{'operation_id':p['operation_id'],'binding_digest':p['binding_digest']})
    def commit(self,p):
        res=self.reserve(p);return self.cmd('commit',{'operation_id':p['operation_id'],'binding_digest':p['binding_digest'],'ticket_id':res['ticket_id']})
    def attempt(self,p,fence='0'):
        return self.cmd('attempt',{'operation_id':p['operation_id'],'worker_id':str(uuid4()),'expected_fence':fence},db=self.broker,actor=self.s)
    def finish(self,p,a,outcome):
        return self.cmd('finish',{'operation_id':p['operation_id'],'attempt_number':a['attempt_count'],'fence':a['fence'],'outcome':outcome,'evidence':{'fixture_receipt':outcome},'provider_message_id':'fixture-'+p['operation_id']},db=self.broker,actor=self.s)
    def assert_code(self,code,fn):
        with self.assertRaises(KernelError) as ctx:fn()
        self.assertEqual(code,ctx.exception.code)
    def audit(self,root,name):
        state=self.api.snapshot(self.t,self.h,root)
        for b in state['budgets']:self.assertLessEqual(int(b['spent'])+int(b['held']),int(b['approved']))
        with psycopg.connect(self.dsns['admin']) as conn:
            rows=conn.execute('SELECT b.scope_id,b.dimension,b.held,coalesce(sum(r.quantity) FILTER(WHERE r.state=\'HELD\'),0) FROM steerarco.budgets b LEFT JOIN steerarco.reservations r USING(tenant_id,scope_id,dimension) WHERE b.tenant_id=%s AND b.scope_id IN(SELECT scope_id FROM steerarco.scopes WHERE tenant_id=%s AND root_id=%s) GROUP BY b.scope_id,b.dimension,b.held',(self.t,self.t,root)).fetchall()
        self.assertTrue(all(a==b for _,_,a,b in rows))
        (EVIDENCE/(name+'.json')).write_text(json.dumps({**self.trace_metadata,'observed':state,'ledger_audit':wire(rows)},indent=2))
        return state

    def test_unknown_cancel_replay_charge_and_receipt_conflict(self):
        # Execute T02's exact numeric ledger oracle; the separate runtime suite
        # supplies actual reviewed invoice/provider-byte/effect-count evidence.
        root,scope,c=self.root(budgets={'attempt_calls':'3','app_egress_bytes':'3600'})
        p=self.operation(root,scope,c,payload_data=b'x'*1200);self.commit(p);a=self.attempt(p)
        unknown=self.finish(p,a,'UNKNOWN');self.assertEqual('OUTCOME_UNKNOWN',unknown['state'])
        self.assert_code('LEASE_FENCED',lambda:self.attempt(p,'0'))
        self.cmd('replay',{'operation_id':p['operation_id'],'binding_digest':p['binding_digest']});a2=self.attempt(p,a['fence'])
        self.assert_code('LEASE_FENCED',lambda:self.finish(p,a,'UNKNOWN'))
        self.audit(root,'T31_stale_attempt_and_completion_fences')
        self.finish(p,a2,'ACCEPTED');self.finish(p,a2,'ACCEPTED');self.finish(p,a2,'NO_EFFECT')
        state=self.audit(root,'T02_T38_replay_charges')
        budgets={b['dimension']:b for b in state['budgets']}
        self.assertEqual(('1','0'),(budgets['send_ops']['spent'],budgets['send_ops']['held']))
        self.assertEqual(('3','2','0'),tuple(budgets['attempt_calls'][k] for k in ('approved','spent','held')))
        self.assertEqual(('3600','2400','0'),tuple(budgets['app_egress_bytes'][k] for k in ('approved','spent','held')))
        self.assertEqual('SUCCEEDED',state['operations'][0]['state']);self.assertEqual('SUCCEEDED',state['roots'][0]['outcome'])
        self.assertIn('UNCERTAIN_EFFECT',state['roots'][0]['health_flags'])
        root2,scope2,c2=self.root();p2=self.operation(root2,scope2,c2,profile='conservative_fake');self.commit(p2);a=self.attempt(p2);self.finish(p2,a,'UNKNOWN')
        self.assert_code('OUTCOME_UNKNOWN',lambda:self.cmd('replay',{'operation_id':p2['operation_id']}))
        self.cmd('cancel',{'root_id':root2,'expected_revision':'1'})
        state=self.audit(root2,'T03_T33_cancel_unknown');self.assertEqual('OUTCOME_UNKNOWN',state['operations'][0]['state'])
        self.assertEqual('1',next(b for b in state['budgets'] if b['dimension']=='send_ops')['held'])
        self.assert_code('BUDGET_EXCEEDED',lambda:self.cmd('amend_budget',{'root_id':root2,'scope_id':scope2,'dimension':'send_ops','approved':'0'}))

    def test_late_receipt_after_cancellation_keeps_root_cancelled(self):
        # Audit finding I03: a legacy finish used to overwrite a newer
        # cancellation with SUCCEEDED/QUIESCENT (or FAILED/QUIESCENT). The effect
        # itself is still recorded and spent; only the task intent is preserved.
        for outcome,state,spent in (('ACCEPTED','SUCCEEDED','1'),('NO_EFFECT','FAILED_NO_EFFECT','0')):
            root,scope,c=self.root();p=self.operation(root,scope,c);self.commit(p);a=self.attempt(p)
            self.cmd('cancel',{'root_id':root,'expected_revision':'1'})
            self.assertEqual(state,self.finish(p,a,outcome)['state'])
            after=self.api.snapshot(self.t,self.h,root)
            self.assertEqual(('STOP_REQUESTED','CANCELLED'),(after['roots'][0]['lifecycle'],after['roots'][0]['outcome']))
            send=next(b for b in after['budgets'] if b['dimension']=='send_ops')
            self.assertEqual((spent,'0'),(send['spent'],send['held']))
        # An uncancelled root still records its success.
        root,scope,c=self.root();p=self.operation(root,scope,c);self.commit(p);a=self.attempt(p)
        self.finish(p,a,'ACCEPTED')
        self.assertEqual('SUCCEEDED',self.api.snapshot(self.t,self.h,root)['roots'][0]['outcome'])

    def test_command_binding_roles_rls_and_immutable_rows(self):
        root,scope,c=self.root();p=self.operation(root,scope,c);key=str(uuid4());payload={'operation_id':p['operation_id'],'binding_digest':p['binding_digest']}
        r1=self.cmd('reserve',payload,key=key);r2=self.cmd('reserve',payload,key=key);self.assertEqual(r1,r2)
        self.assert_code('COMMAND_HASH_MISMATCH',lambda:self.cmd('reserve',{**payload,'binding_digest':'0'*64},key=key))
        self.assert_code('OPERATION_HASH_MISMATCH',lambda:self.cmd('reserve',{**payload,'binding_digest':'0'*64}))
        self.assert_code('POLICY_DENIED',lambda:self.cmd('approve',{'operation_id':p['operation_id']},actor=self.ids['agent']))
        other=fixture_ids('b');self.assert_code('NOT_FOUND',lambda:self.api.command(other['tenant'],other['human'],'reserve',str(uuid4()),payload))
        with self.api.connection(self.t,self.h) as conn:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):conn.execute('UPDATE steerarco.budgets SET approved=99')
        self.audit(root,'T15_T16_T35_identity_roles')

    def test_revocation_serializes_before_attempt_and_after_attempt_accepts(self):
        root,scope,c=self.root();p=self.operation(root,scope,c);self.commit(p)
        barrier=threading.Barrier(2)
        with self.api.connection(self.t,self.h) as revoker:
            revoker.execute('SELECT steerarco.kernel_command(%s,%s,%s)',('revoke_scope',str(uuid4()),Jsonb({'root_id':root,'scope_id':scope})))
            def contender():
                barrier.wait(timeout=10)
                try:self.attempt(p);return 'ATTEMPT_STARTED'
                except KernelError as exc:return exc.code
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending=pool.submit(contender);barrier.wait(timeout=10)
                revoker.commit()
                self.assertEqual('POLICY_DENIED',pending.result(timeout=20))
        state=self.audit(root,'T08_revocation_wins');self.assertEqual([],state['attempts'])
        root2,scope2,c2=self.root();p2=self.operation(root2,scope2,c2);self.commit(p2);a=self.attempt(p2)
        self.cmd('revoke_scope',{'root_id':root2,'scope_id':scope2})
        self.assertEqual('SUCCEEDED',self.finish(p2,a,'ACCEPTED')['state'])
        state=self.audit(root2,'T08_attempt_precedes_revocation');self.assertEqual('1',next(b for b in state['budgets'] if b['dimension']=='send_ops')['spent'])

    def test_cancel_is_terminal_and_binding_mutations_rejected(self):
        root,scope,c=self.root();p=self.operation(root,scope,c)
        for field in ('node_id','request_digest','provider_key','adapter_config_digest'):
            changed=dict(p);changed[field]=str(uuid4()) if field=='node_id' else '0'*64
            self.assert_code('OPERATION_HASH_MISMATCH',lambda:self.cmd('propose',changed))
        self.cmd('cancel',{'root_id':root,'expected_revision':'1'})
        self.assert_code('INVALID_TRANSITION',lambda:self.cmd('pause',{'root_id':root,'expected_revision':'1'}))
        self.assert_code('INVALID_TRANSITION',lambda:self.cmd('resume',{'root_id':root,'expected_revision':'1'}))
        self.assert_code('POLICY_DENIED',lambda:self.reserve(p))
        self.audit(root,'T04_T08_cancel_transition_guards')

    def test_read_entitlement_revocation_and_wrong_client(self):
        root,scope,c=self.root();self.operation(root,scope,c)
        outsider=str(uuid4())
        with psycopg.connect(self.dsns['admin']) as conn:
            conn.execute("INSERT INTO steerarco.memberships VALUES(%s,%s,'HUMAN','viewer',%s,1,NULL)",(self.t,outsider,Jsonb({'client_ids':[str(uuid4())]})))
        state=self.api.snapshot(self.t,outsider)
        self.assertEqual([],state['roots']);self.assertEqual([],state['operations']);self.assertEqual([],state['contacts'])
        with psycopg.connect(self.dsns['admin']) as conn:conn.execute('UPDATE steerarco.memberships SET revoked_at=clock_timestamp() WHERE tenant_id=%s AND principal_id=%s',(self.t,outsider))
        self.assert_code('POLICY_DENIED',lambda:self.api.snapshot(self.t,outsider))
        self.audit(root,'T15_revoked_and_client_scoped_reads')

    def test_temporary_relation_cannot_forge_human_membership(self):
        with self.api.connection(self.t,self.ids['agent']) as conn:
            conn.execute('CREATE TEMPORARY TABLE memberships (tenant_id uuid,principal_id uuid,principal_kind text,role text,entitlement jsonb,revision bigint,revoked_at timestamptz)')
            conn.execute("INSERT INTO pg_temp.memberships VALUES(%s,%s,'HUMAN','owner',%s,1,NULL)",(self.t,self.ids['agent'],Jsonb({'send':True,'docs':True,'client_ids':[self.ids['client']]})))
            # Invoke a genuine human-only command with an otherwise valid fresh root.
            root=str(uuid4());scope=str(uuid4());c=fixtures.contract(self.t,self.ids['agent'],root)
            with self.assertRaises(psycopg.errors.RaiseException) as caught:
                conn.execute('SELECT steerarco.kernel_command(%s,%s,%s)',('draft',str(uuid4()),Jsonb({'root_id':root,'scope_id':scope,'contract':c,'contract_digest':semantic_digest('task',c),'deadline':c['deadline'],'budgets':c['budgets'],'allowed_slots':['invoice-send-primary']})))
            self.assertEqual('POLICY_DENIED',caught.exception.diag.message_primary)

    def test_one_send_two_competing_agents(self):
        root,scope,c=self.root('1',['send-a','send-b']);ops=[]
        second_agent=str(uuid4())
        with psycopg.connect(self.dsns['admin']) as conn:
            conn.execute("INSERT INTO steerarco.memberships VALUES(%s,%s,'AGENT','agent',%s,1,NULL)",(self.t,second_agent,Jsonb({'send':True,'client_ids':[self.ids['client']]})))
        for slot,actor in zip(('send-a','send-b'),(self.ids['agent'],second_agent)):
            child=str(uuid4());self.cmd('delegate',{'root_id':root,'parent_scope_id':scope,'scope_id':child,'principal_id':actor,'scope':c['scope'],'budgets':c['budgets']})
            ops.append((actor,self.operation(root,child,c,slot,actor=actor)))
        barrier=threading.Barrier(2)
        def reserve_agent(item):
            actor,p=item
            with self.api.connection(self.t,actor) as conn:
                barrier.wait(timeout=10)
                try:return conn.execute('SELECT steerarco.kernel_command(%s,%s,%s)',('reserve',str(uuid4()),Jsonb({'operation_id':p['operation_id'],'binding_digest':p['binding_digest']}))).fetchone()['kernel_command']['state']
                except psycopg.errors.RaiseException as exc:return exc.diag.message_primary
        with ThreadPoolExecutor(max_workers=2) as pool:outcomes=list(pool.map(reserve_agent,ops))
        self.assertCountEqual(['RESERVED','BUDGET_EXCEEDED'],outcomes)
        state=self.audit(root,'T01_two_agents_one_send');b=next(x for x in state['budgets'] if x['scope_id']==scope and x['dimension']=='send_ops');self.assertEqual(('0','1'),(b['spent'],b['held']))

    def test_confirmed_smaller_bounds_and_evidence_expiry(self):
        root,scope,c=self.root(slots=['invoice-send-primary','second'],limits={'max_leaves':'1','max_depth':'1','max_nodes':'1'})
        child=str(uuid4());delegation={'root_id':root,'parent_scope_id':scope,'scope_id':child,'principal_id':self.ids['agent'],'scope':c['scope'],'budgets':c['budgets']}
        self.cmd('delegate',delegation)
        self.assert_code('SCOPE_LIMIT',lambda:self.cmd('delegate',{**delegation,'scope_id':str(uuid4())}))
        self.assert_code('POLICY_DENIED',lambda:self.cmd('delegate',{**delegation,'parent_scope_id':child,'scope_id':str(uuid4())}))
        p=self.operation(root,scope,c)
        self.cmd('cancel_operation',{'operation_id':p['operation_id']})
        # A cancelled durable node remains counted; no history reset.
        with psycopg.connect(self.dsns['admin']) as conn:
            count=conn.execute('SELECT count(*) FROM steerarco.operations WHERE tenant_id=%s AND root_id=%s',(self.t,root)).fetchone()[0]
        self.assertEqual(1,count)
        self.assert_code('NODE_LIMIT',lambda:self.operation(root,scope,c,slot='second'))
        root2,scope2,c2=self.root();p2=self.operation(root2,scope2,c2)
        evidence_id=p2['manifest']['label']['provenance'][0]
        with psycopg.connect(self.dsns['admin']) as conn:
            conn.execute("UPDATE steerarco.evidence SET expires_at=clock_timestamp()-interval '1 second' WHERE tenant_id=%s AND evidence_id=%s",(self.t,evidence_id))
        self.assert_code('STALE_EVIDENCE',lambda:self.reserve(p2))
        # A still-live derived record cannot extend an expired dependency's TTL.
        root3,scope3,c3=self.root();p3=self.operation(root3,scope3,c3);derived=p3['manifest']['label']['provenance'][0]
        with psycopg.connect(self.dsns['admin']) as conn:
            conn.execute("UPDATE steerarco.evidence SET body=jsonb_set(body,'{dependencies}',%s) WHERE tenant_id=%s AND evidence_id=%s",(Jsonb([evidence_id]),self.t,derived))
            self.assertGreater(conn.execute('SELECT expires_at-clock_timestamp() FROM steerarco.evidence WHERE tenant_id=%s AND evidence_id=%s',(self.t,derived)).fetchone()[0].total_seconds(),0)
        self.assert_code('STALE_EVIDENCE',lambda:self.reserve(p3))
        self.audit(root3,'T26_derived_dependency_expiry')
        with psycopg.connect(self.dsns['admin']) as conn:
            conn.execute("UPDATE steerarco.evidence SET expires_at=clock_timestamp()+interval '1 hour',invalidated_at=clock_timestamp() WHERE tenant_id=%s AND evidence_id=%s",(self.t,evidence_id))
        self.assert_code('STALE_EVIDENCE',lambda:self.reserve(p3))
        self.audit(root3,'T26_derived_dependency_invalidation')
        state=self.audit(root2,'T26_expired_evidence');self.assertEqual('0',next(b for b in state['budgets'] if b['dimension']=='send_ops')['held'])

    def test_100_connection_ancestor_race_disconnects_and_amendments(self):
        count=100;slots=[f'send-{i}' for i in range(count)];root,scope,c=self.root('50',slots);ops=[]
        # Distinct descendants share the one root cap; sibling ceilings are not allocations.
        children=[]
        for i in range(16):
            child=str(uuid4());children.append(child);self.cmd('delegate',{'root_id':root,'parent_scope_id':scope,'scope_id':child,'principal_id':self.ids['agent'],'scope':c['scope'],'budgets':{**c['budgets'],'send_ops':'10'}})
        for i in range(count):
            child=children[i%16]
            ops.append(self.operation(root,child,c,slots[i],actor=self.ids['agent']))
        barrier=threading.Barrier(count); rng=random.Random(17);disconnect={i for i in range(count) if rng.randrange(10)==0}
        def race(i):
            # Open all 100 independent physical connections before the barrier.
            conn=psycopg.connect(self.dsns['api']);conn.execute("SELECT set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",(self.t,self.h));pid=conn.info.backend_pid
            barrier.wait(timeout=60)
            try:
                res=conn.execute('SELECT steerarco.kernel_command(%s,%s,%s)',('reserve',str(uuid4()),Jsonb({'operation_id':ops[i]['operation_id'],'binding_digest':ops[i]['binding_digest']}))).fetchone()[0]
                if i in disconnect:
                    # Termination by an independent control connection models lost client before COMMIT.
                    with psycopg.connect(self.dsns['admin'],autocommit=True) as ctl:ctl.execute('SELECT pg_terminate_backend(%s)',(pid,))
                    return i,'DISCONNECTED_UNCOMMITTED',pid
                conn.commit();return i,'RESERVED',pid
            except psycopg.errors.RaiseException as exc:
                conn.rollback();return i,exc.diag.message_primary,pid
            finally:conn.close()
        with ThreadPoolExecutor(max_workers=count) as pool:results=list(pool.map(race,range(count)))
        self.assertEqual(count,len({r[2] for r in results}));self.assertEqual(50,sum(r[1]=='RESERVED' for r in results))
        self.assertTrue(all(r[1] in ('RESERVED','BUDGET_EXCEEDED','DISCONNECTED_UNCOMMITTED') for r in results))
        held=self.audit(root,'E01_100_connections_reservations');self.assertEqual('50',next(b for b in held['budgets'] if b['scope_id']==scope and b['dimension']=='send_ops')['held'])
        self.assert_code('BUDGET_EXCEEDED',lambda:self.cmd('amend_budget',{'root_id':root,'scope_id':scope,'dimension':'send_ops','approved':'49'}))
        winners=[i for i,result,_ in results if result=='RESERVED'];rng.shuffle(winners)
        for i in winners[:25]:self.cmd('cancel_operation',{'operation_id':ops[i]['operation_id']})
        self.cmd('amend_budget',{'root_id':root,'scope_id':scope,'dimension':'send_ops','approved':'25'})
        self.cmd('revoke_scope',{'root_id':root,'scope_id':ops[winners[25]]['scope_id']})
        after=self.audit(root,'E01_ancestor_amendment_revocation')
        self.assertEqual('25',next(b for b in after['budgets'] if b['scope_id']==scope and b['dimension']=='send_ops')['held'])
        settlement_ops=[]
        for outcome in ('ACCEPTED','NO_EFFECT'):
            sr,ss,sc=self.root();sp=self.operation(sr,ss,sc);self.commit(sp);sa=self.attempt(sp)
            settlement_ops.append((sr,{'operation_id':sp['operation_id'],'attempt_number':sa['attempt_count'],'fence':sa['fence'],'outcome':outcome,'evidence':{'fixture_receipt':outcome}}))
        mixed_barrier=threading.Barrier(count)
        unreserved=[i for i,status,_ in results if status!='RESERVED']
        actions=[]
        for i in range(count):
            if i<25:actions.append(('cancel_operation',{'operation_id':ops[winners[25+i]]['operation_id']}))
            elif i<75:
                op=ops[unreserved[(i-25)%len(unreserved)]];actions.append(('reserve',{'operation_id':op['operation_id'],'binding_digest':op['binding_digest']}))
            elif i<90:actions.append(('amend_budget',{'root_id':root,'scope_id':scope,'dimension':'send_ops','approved':str(rng.choice([10,15,20,25]))}))
            elif i<95:actions.append(('revoke_scope',{'root_id':root,'scope_id':children[(i-90)%len(children)]}))
            else:actions.append(('finish',settlement_ops[0 if i<98 else 1][1]))
        def mixed(i):
            route,payload=actions[i]
            conn=psycopg.connect(self.dsns['broker'] if route=='finish' else self.dsns['api']);conn.execute("SELECT set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",(self.t,self.s if route=='finish' else self.h));pid=conn.info.backend_pid;mixed_barrier.wait(timeout=60)
            try:
                conn.execute('SELECT steerarco.kernel_command(%s,%s,%s)',(route,str(uuid4()),Jsonb(payload))).fetchone()
                if i in disconnect:
                    with psycopg.connect(self.dsns['admin'],autocommit=True) as ctl:ctl.execute('SELECT pg_terminate_backend(%s)',(pid,))
                    return (i,route,'DISCONNECTED_UNCOMMITTED',pid)
                conn.commit();return (i,route,'COMMITTED',pid)
            except psycopg.errors.RaiseException as exc:
                conn.rollback();return (i,route,exc.diag.message_primary,pid)
            finally:conn.close()
        with ThreadPoolExecutor(max_workers=count) as pool:mixed_results=list(pool.map(mixed,range(count)))
        self.assertEqual(100,len({x[3] for x in mixed_results}))
        self.assertTrue(all(x[2] in ('COMMITTED','DISCONNECTED_UNCOMMITTED','BUDGET_EXCEEDED','POLICY_DENIED','AMENDMENT_REVIEW_REQUIRED') for x in mixed_results))
        self.audit(root,'E01_mixed_concurrent_commands')
        for idx,(sr,_) in enumerate(settlement_ops):
            final=self.audit(sr,'E01_mixed_settlement_'+str(idx));send=next(b for b in final['budgets'] if b['dimension']=='send_ops')
            self.assertEqual(('1' if idx==0 else '0','0'),(send['spent'],send['held']))
        (EVIDENCE/'E01_mixed_commands.json').write_text(json.dumps({**self.trace_metadata,'commands':actions,'observed':mixed_results},indent=2))
        (EVIDENCE/'E01_connections.json').write_text(json.dumps({**self.trace_metadata,'root_id':root,'connections':results,'forced_disconnect_candidates':sorted(disconnect),'expected_winners':50,'observed_winners':len(winners)},indent=2))

if __name__=='__main__':unittest.main(verbosity=2)
