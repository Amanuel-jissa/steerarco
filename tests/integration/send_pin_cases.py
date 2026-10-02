"""Actual send-byte closure and proposal/cleanup mutex cases for WorkflowTests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import threading
import time
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from steerarco.database import wire


class SendPinCases:
    def test_unknown_send_pins_every_reviewed_byte_dependency(self):
        root, details = self.draft('drop_response')
        prepared = self.app.recovery.prepare_fixture(
            self.human['tenant_id'], self.human['principal_id'], root, str(uuid4()))
        operation = self.approve_start(root, details)
        self.send(operation)
        self.assertEqual(self.ledger(root, 'send_ops')['held'], '1')
        manifest = operation['manifest']
        refs = [operation['binding']['payload'], manifest['subject'], manifest['body'],
                manifest['attachments'][0]['artifact']['bytes']]
        with psycopg.connect(self.admin, row_factory=dict_row) as connection:
            resources = connection.execute('''SELECT r.* FROM steerarco.dependency_resources r
                JOIN steerarco.dependency_pins p USING(tenant_id,resource_id)
                WHERE p.operation_id=%s AND p.active ORDER BY r.resource_id''',
                (operation['operation_id'],)).fetchall()
            self.assertEqual(len(resources), 16)
            self.assertEqual({r['kind'] for r in resources},
                             {'BLOB','KEY_VERSION','VERSION_METADATA','DECODER_PACKAGE'})
            connection.execute("UPDATE steerarco.dependency_resources SET retain_until=now()-interval '1 minute' WHERE resource_id=ANY(%s)",
                               ([r['resource_id'] for r in resources],))
        for ref in refs:
            data = self.store.read(operation['tenant_id'], ref['blob_id'])
            self.assertEqual(hashlib.sha256(data).hexdigest(), ref['sha256'])
        for resource in resources:
            with psycopg.connect(self.dsns['janitor']) as janitor:
                janitor.execute("SELECT set_config('steerarco.tenant_id',%s,true)",
                                (operation['tenant_id'],))
                with self.assertRaisesRegex(psycopg.Error, 'PINNED_DEPENDENCY'):
                    janitor.execute('SELECT steerarco.mark_for_delete(%s)',
                                    (resource['resource_id'],))
                janitor.rollback()
        with self.assertRaisesRegex(Exception, 'ROOT_EFFECT_PENDING'):
            self.app.recovery.overwrite_fixture(operation['tenant_id'],
                self.human['principal_id'], prepared['obligation_id'], str(uuid4()),
                prepared['forward_binding_digest'])
        unchanged = self.app.recovery.inspect(operation['tenant_id'],
            self.human['principal_id'], obligation_id=prepared['obligation_id'])
        self.assertEqual(unchanged['head_version_id'], prepared['original_version_id'])
        self.assertEqual(unchanged['state'], 'PREPARED')
        self.assertEqual(unchanged['pins'], '4')
        self.traces.append({'test':'UNKNOWN reviewed-byte closure and blocked overwrite',
                            'root_id':root, 'operation_id':operation['operation_id'],
                            'resources':wire(resources), 'recovery':unchanged,
                            'snapshot':self.app.details(self.human,root)})

    def _wait_for_lock(self, pid):
        deadline = time.monotonic()+15
        while time.monotonic()<deadline:
            with psycopg.connect(self.admin) as connection:
                row=connection.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',
                                       (pid,)).fetchone()
            if row and row[0]=='Lock':
                return
            time.sleep(.02)
        self.fail('Controlled competing PostgreSQL backend did not wait on resource mutex')

    def test_send_proposal_and_cleanup_both_mutex_orders(self):
        original = self.app.invoke
        for winner in ('pin','delete'):
            with self.subTest(winner=winner), ThreadPoolExecutor(max_workers=2) as pool:
                staged=threading.Event(); proceed=threading.Event(); pinned=threading.Event()
                commit=threading.Event(); contender=threading.Event(); captured={}

                def intercept(identity,route,key,payload):
                    if route!='propose':
                        return original(identity,route,key,payload)
                    captured['payload']=payload; staged.set()
                    if not proceed.wait(20):
                        raise RuntimeError('proposal barrier timeout')
                    with self.db.connection(identity['tenant_id'],identity['principal_id']) as connection:
                        captured['proposal_pid']=connection.info.backend_pid
                        contender.set()
                        result=connection.execute('SELECT steerarco.kernel_command(%s,%s,%s) AS result',
                                                  (route,key,Jsonb(payload))).fetchone()['result']
                        pinned.set()
                        if not commit.wait(20):
                            raise RuntimeError('pin commit barrier timeout')
                        return wire(result)

                self.app.invoke=intercept
                future=pool.submit(self.draft)
                try:
                    self.assertTrue(staged.wait(20))
                    payload=captured['payload']; tenant=payload['binding']['tenant_id']
                    resource=payload['manifest']['subject']['blob_id']
                    with psycopg.connect(self.admin) as connection:
                        connection.execute("UPDATE steerarco.dependency_resources SET retain_until=now()-interval '1 minute' WHERE resource_id=%s",(resource,))
                    with psycopg.connect(self.dsns['janitor']) as janitor:
                        janitor.execute("SELECT set_config('steerarco.tenant_id',%s,true)",(tenant,))
                        if winner=='delete':
                            deleted=janitor.execute('SELECT steerarco.mark_for_delete(%s)',(resource,)).fetchone()[0]
                            self.assertEqual(deleted['state'],'DELETING')
                            proceed.set(); self.assertTrue(contender.wait(20))
                            self._wait_for_lock(captured['proposal_pid'])
                            janitor.commit(); commit.set()
                            with self.assertRaisesRegex(psycopg.Error,'RESOURCE_DELETING'):
                                future.result(20)
                            with psycopg.connect(self.admin) as connection:
                                self.assertEqual(connection.execute('SELECT count(*) FROM steerarco.operations WHERE operation_id=%s',(payload['operation_id'],)).fetchone()[0],0)
                        else:
                            proceed.set(); self.assertTrue(pinned.wait(20))
                            cleanup=pool.submit(janitor.execute,'SELECT steerarco.mark_for_delete(%s)',(resource,))
                            self._wait_for_lock(janitor.info.backend_pid)
                            commit.set(); root,_=future.result(20)
                            with self.assertRaisesRegex(psycopg.Error,'PINNED_DEPENDENCY'):
                                cleanup.result(20)
                            janitor.rollback()
                    self.traces.append({'test':'send proposal/cleanup resource mutex',
                                        'winner':winner,'root_id':payload['root_id'],
                                        'operation_id':payload['operation_id'],'resource_id':resource,
                                        'observed_lock_wait':True})
                finally:
                    proceed.set();commit.set();self.app.invoke=original
