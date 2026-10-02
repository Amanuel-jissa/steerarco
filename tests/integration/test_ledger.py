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
import threading
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from steerarco import fixtures
from steerarco.contracts import semantic_digest
from steerarco.database import Database, KernelError, fixture_ids, wire

EVIDENCE = Path(os.environ.get('STEERARCO_EVIDENCE_DIR','docs/evidence/ledger'))


class LedgerAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsns=json.loads(Path(os.environ.get('STEERARCO_TEST_DSNS','/tmp/steerarco-test-dsns.json')).read_text())
        cls.api=Database(cls.dsns['api']);cls.broker=Database(cls.dsns['broker']);cls.writer=Database(cls.dsns['writer'])
        cls.ids=fixture_ids('a');cls.t=cls.ids['tenant'];cls.h=cls.ids['human'];cls.s=cls.ids['service']
        with psycopg.connect(cls.dsns['admin']) as c:
            version=c.execute('SHOW server_version').fetchone()[0]
            if not version.startswith('18.'):raise AssertionError(f'Requires PostgreSQL18, got {version}')
        cls.version=version;EVIDENCE.mkdir(parents=True,exist_ok=True)

    def cmd(self,route,p,*,actor=None,key=None,db=None):
        return (db or self.api).command(self.t,actor or self.h,route,key or str(uuid4()),p)

    def root(self,send='1',slots=None):
        root=str(uuid4());scope=str(uuid4());contract=fixtures.contract(self.t,self.h,root)
        contract['budgets'].update(send_ops=str(send),attempt_calls='1000',app_egress_bytes='10000000')
        self.cmd('draft',{'root_id':root,'scope_id':scope,'contract':contract,'contract_digest':semantic_digest('task',contract),'deadline':contract['deadline'],'budgets':contract['budgets'],'allowed_slots':slots or ['invoice-send-primary']})
        self.cmd('confirm',{'root_id':root,'expected_revision':'1','contract_digest':semantic_digest('task',contract),'challenge_digest':hashlib.sha256(root.encode()).hexdigest()})
        return root,scope,contract

    def resource(self,data=b'{}'):
        rid=str(uuid4());digest=hashlib.sha256(data).hexdigest()
        self.cmd('resource',{'resource_id':rid,'kind':'BLOB','storage_generation':str(uuid4()),'storage_locator':rid,'digest':digest,'byte_length':str(len(data))},actor=self.s,db=self.writer)
        return {'blob_id':rid,'storage_generation':rid,'sha256':digest,'byte_length':str(len(data)),'media_type':'application/json'}

    def operation(self,root,scope,c,slot='invoice-send-primary',profile='qualified_fake',actor=None):
        op=str(uuid4());review=str(uuid4());payload=self.resource();action=fixtures.registry()[1]['action']
        content=fixtures.content(self.t);refs={k:payload for k in ('subject','body','attachment')};msg=fixtures.message(self.t,root,refs)
        cfg=hashlib.sha256(json.dumps({'provider':'fixture-v1','profile':profile},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        binding={'mode':'FORWARD','reconciles_operation_id':None,'tenant_id':self.t,'root_id':root,'scope_id':scope,'operation_id':op,'effect_slot':slot,'generation':'1','node_id':str(uuid4()),'action':action,'contract_revision':'1','plan_revision':'1','policy_epoch':'1','manifest_digest':semantic_digest('message',msg),'request_digest':payload['sha256'],'payload':payload,'adapter_config_digest':cfg,'provider_key':'test-'+op}
        p={k:binding[k] for k in ('root_id','scope_id','operation_id','node_id','generation','contract_revision','plan_revision','policy_epoch','request_digest','adapter_config_digest','provider_key')}
        p.update(slot_name=slot,action_digest=action['digest'],binding_digest=semantic_digest('binding',binding),payload_resource_id=payload['blob_id'],retry_until=c['deadline'],request_bytes=payload['byte_length'],binding=binding,manifest=msg,plan={},review_id=review,nonce_digest=hashlib.sha256(review.encode()).hexdigest(),source_versions={'client_id':self.ids['client'],'contact_id':self.ids['contact'],'contact_revision':'1','invoice_version_id':self.ids['invoice'],'catalog_revision':'1'})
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
        (EVIDENCE/(name+'.json')).write_text(json.dumps({'postgres':self.version,'seed':'17','observed':state,'ledger_audit':wire(rows)},indent=2))
        return state

    def test_unknown_cancel_replay_charge_and_receipt_conflict(self):
        root,scope,c=self.root();p=self.operation(root,scope,c);self.commit(p);a=self.attempt(p)
        unknown=self.finish(p,a,'UNKNOWN');self.assertEqual('OUTCOME_UNKNOWN',unknown['state'])
        self.cmd('replay',{'operation_id':p['operation_id'],'binding_digest':p['binding_digest']});a2=self.attempt(p,a['fence'])
        self.finish(p,a2,'ACCEPTED');self.finish(p,a2,'ACCEPTED');self.finish(p,a2,'NO_EFFECT')
        state=self.audit(root,'T02_T38_replay_charges')
        budgets={b['dimension']:b for b in state['budgets']}
        self.assertEqual(('1','0'),(budgets['send_ops']['spent'],budgets['send_ops']['held']))
        self.assertEqual('2',budgets['attempt_calls']['spent']);self.assertEqual('4',budgets['app_egress_bytes']['spent'])
        self.assertEqual('SUCCEEDED',state['operations'][0]['state']);self.assertEqual('SUCCEEDED',state['roots'][0]['outcome'])
        self.assertIn('UNCERTAIN_EFFECT',state['roots'][0]['health_flags'])
        root2,scope2,c2=self.root();p2=self.operation(root2,scope2,c2,profile='conservative_fake');self.commit(p2);a=self.attempt(p2);self.finish(p2,a,'UNKNOWN')
        self.assert_code('OUTCOME_UNKNOWN',lambda:self.cmd('replay',{'operation_id':p2['operation_id']}))
        self.cmd('cancel',{'root_id':root2,'expected_revision':'1'})
        state=self.audit(root2,'T03_T33_cancel_unknown');self.assertEqual('OUTCOME_UNKNOWN',state['operations'][0]['state'])
        self.assertEqual('1',next(b for b in state['budgets'] if b['dimension']=='send_ops')['held'])
        self.assert_code('BUDGET_EXCEEDED',lambda:self.cmd('amend_budget',{'root_id':root2,'scope_id':scope2,'dimension':'send_ops','approved':'0'}))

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

    def test_100_connection_ancestor_race_disconnects_and_amendments(self):
        count=100;slots=[f'send-{i}' for i in range(count)];root,scope,c=self.root('50',slots);ops=[]
        # Distinct descendants share the one root cap; sibling ceilings are not allocations.
        for i in range(count):
            child=str(uuid4());self.cmd('delegate',{'root_id':root,'parent_scope_id':scope,'scope_id':child,'principal_id':self.ids['agent'],'scope':c['scope'],'budgets':{**c['budgets'],'send_ops':'1'}})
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
        (EVIDENCE/'E01_connections.json').write_text(json.dumps({'seed':17,'postgres':self.version,'root_id':root,'connections':results,'forced_disconnect_candidates':sorted(disconnect),'expected_winners':50,'observed_winners':len(winners)},indent=2))

if __name__=='__main__':unittest.main(verbosity=2)
