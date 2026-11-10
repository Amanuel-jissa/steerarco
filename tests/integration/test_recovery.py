"""E03 / T05,T06,T12,T34,T39 against real PG18 and encrypted object bytes.

STEERARCO_TEST_ADMIN_DSN must identify a disposable local PG18 instance. This suite
creates its own database and login roles; it never resets another suite's data.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
import subprocess
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import semantic_digest
from steerarco.database import Database, seed_fixture, fixture_ids, wire
from steerarco.fixtures import contract, child_id
from steerarco.recovery import RecoveryService, ORIGINAL_CONTENT, PROPOSED_CONTENT, HUMAN_CONTENT
from steerarco.storage import FileStore, StorageError, run_janitor

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    admin = os.environ.get('STEERARCO_TEST_ADMIN_DSN')
    if not admin:
        pytest.fail('NOT_RUN: STEERARCO_TEST_ADMIN_DSN and real PostgreSQL18 are required')
    suffix = uuid4().hex[:10]
    name = 'recovery_acceptance_' + suffix
    options = conninfo_to_dict(admin)
    with psycopg.connect(admin, autocommit=True) as c:
        assert int(c.execute('show server_version_num').fetchone()[0]) // 10000 == 18
        c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    options['dbname'] = name
    owner = make_conninfo(**options)
    with psycopg.connect(owner, autocommit=True) as c:
        for path in sorted((REPO/'db').glob('[0-9]*.sql')):
            c.execute(path.read_text(), prepare=False)
    dsns = {'owner': owner}
    with psycopg.connect(owner, autocommit=True) as c:
        for group in ('api', 'authority', 'writer', 'janitor'):
            login = f'recovery_{group}_{suffix}'
            password = uuid4().hex
            c.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login), sql.Literal(password)))
            c.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier('steerarco_'+group), sql.Identifier(login)))
            dsns[group] = make_conninfo(**{**options, 'user': login, 'password': password})
    os.environ['STEERARCO_MODE'] = 'local-fixture'
    ids = seed_fixture(owner)['a']
    store = FileStore(tmp_path_factory.mktemp('encrypted-objects'), dsns['writer'])
    source_commit = subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
    source_hashes = {str(p.relative_to(REPO)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [*(REPO/'db').glob('*.sql'),REPO/'backend/steerarco/storage.py',REPO/'backend/steerarco/recovery.py',Path(__file__)]}
    # Legacy algorithm fixtures represent entitled human control-plane calls.
    # Keep the actual runtime API DSN separate for C4 impersonation/ACL tests.
    env = {**dsns, 'ids': ids, 'store': store, 'service': RecoveryService(dsns['authority'], store),
           'db': Database(dsns['authority']), 'runtime_db': Database(dsns['api']), 'database': name}
    yield env
    # Leave durable evidence; never drop a database used for acceptance.
    evidence_dir = os.environ.get('STEERARCO_RECOVERY_EVIDENCE_DIR')
    if evidence_dir:
        output = Path(evidence_dir); output.mkdir(parents=True,exist_ok=True)
        trace = {'experiment':'E03','database':name,'seed':'17','source_commit':source_commit,'source_hashes':source_hashes,'server_version':None,'tables':{}}
        with psycopg.connect(owner,row_factory=dict_row) as c:
            trace['server_version']=c.execute('show server_version').fetchone()['server_version']
            for table in ('roots','budgets','reservations','tenant_reservations','operations','attempts','obligations','documents','versions','dependency_resources','dependency_pins','deletion_jobs','recovery_reviews','resolution_records','events','receipts'):
                trace['tables'][table]=wire(c.execute(sql.SQL('select * from steerarco.{} order by tenant_id').format(sql.Identifier(table))).fetchall())
        (output/'durable-trace.json').write_text(json.dumps(trace,indent=2)+'\n')
    print(json.dumps({'experiment':'E03','database':name,'server':'PostgreSQL 18','seed':'17','storage':str(store.root)}))


def task(env, document=None, cap='2', max_nodes=None):
    ids = env['ids']; root = str(uuid4()); scope = str(uuid4())
    c = contract(ids['tenant'], ids['human'], root)
    c['scope']['document_ids'] = [document or str(uuid4())]
    c['budgets']['write_ops'] = cap
    c['budgets']['attempt_calls'] = '8'
    if max_nodes is not None:
        c['limits']['max_nodes'] = max_nodes
    payload = dict(root_id=root, scope_id=scope, contract=c, contract_digest=semantic_digest('task',c),
                   budgets=c['budgets'], deadline=c['deadline'],allowed_slots=['invoice-send-primary'])
    env['db'].command(ids['tenant'],ids['human'],'draft',str(uuid4()),payload)
    env['db'].command(ids['tenant'],ids['human'],'confirm',str(uuid4()),{'root_id':root,'expected_revision':'1','contract_digest':payload['contract_digest'],'challenge_digest':hashlib.sha256(root.encode()).hexdigest()})
    return root, scope


def prepared(env, **kwargs):
    root, scope = task(env, **kwargs)
    ids = env['ids']
    ob = env['service'].prepare_fixture(ids['tenant'], ids['human'], root, str(uuid4()))
    return root, scope, ob


def active(env):
    root, scope, ob = prepared(env)
    ids = env['ids']
    ob = env['service'].overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),ob['forward_binding_digest'])
    return root, scope, ob


def rows(env, query, args=()):
    with psycopg.connect(env['owner'], row_factory=dict_row) as c:
        return c.execute(query,args).fetchall()


def sqlrun(env, query, args=()):
    with psycopg.connect(env['owner']) as c:
        return c.execute(query,args).rowcount


def ledger(env, scope, dimension='write_ops'):
    return rows(env,'select approved,spent,held from steerarco.budgets where scope_id=%s and dimension=%s',(scope,dimension))[0]


def unknown_sibling(env, root, scope, blob):
    """Inject a durable ambiguous sibling under the same real root/ledger locks."""
    ids=env['ids']; operation=str(uuid4())
    with psycopg.connect(env['owner']) as c:
        c.execute("select set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",(ids['tenant'],ids['human']))
        c.execute('select steerarco.lock_chain(%s,%s,%s)',(ids['tenant'],root,scope))
        c.execute("select steerarco.local_operation(%s,%s,%s,%s,%s,'FORWARD',%s,%s,'mail.send/1',now()+interval '1 hour')",(ids['tenant'],root,scope,operation,'unknown-send-'+operation,blob,Jsonb({'send':'uncertain'})))
        c.execute("select steerarco.ledger_hold(%s,%s,%s,%s,NULL,'send_ops',1)",(ids['tenant'],root,scope,operation))
        for state in ('RESERVED','DISPATCH_COMMITTED'):
            c.execute('update steerarco.operations set state=%s where operation_id=%s',(state,operation))
        c.execute("update steerarco.operations set state='ATTEMPT_STARTED',attempt_count=1,first_attempt_at=now() where operation_id=%s",(operation,))
        c.execute("update steerarco.operations set state='OUTCOME_UNKNOWN' where operation_id=%s",(operation,))
    return operation


def assert_error(code, call):
    with pytest.raises((psycopg.Error, ValueError), match=code):
        call()


def test_t34_restore_consumes_existing_holds_once_and_restores_actual_bytes(env):
    root,scope,ob = active(env); ids=env['ids']; svc=env['service']
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':1}
    before=rows(env,'select reservation_id from steerarco.reservations where obligation_id=%s',(ob['obligation_id'],))
    assert ob['pins']=='4'
    key=str(uuid4())
    restored=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],key)
    again=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],key)
    assert restored==again and restored['state']=='RESTORED'
    assert ledger(env,scope)=={'approved':2,'spent':2,'held':0}
    held=rows(env,'select reservation_id,state,consumed_by_operation_id from steerarco.reservations where obligation_id=%s',(ob['obligation_id'],))
    assert {r['reservation_id'] for r in before}=={r['reservation_id'] for r in held}
    assert all(r['state']=='SETTLED' and str(r['consumed_by_operation_id'])==restored['restore_operation_id'] for r in held)
    version=rows(env,'select * from steerarco.versions where version_id=%s',(restored['restored_version_id'],))[0]
    assert str(version['predecessor_id'])==ob['forward_result_version_id']
    assert restored['restored_version_id']!=ob['original_version_id']
    assert env['store'].read(ids['tenant'],str(version['blob_resource_id']))==ORIGINAL_CONTENT.encode()
    assert restored['pins']=='0'
    # Human exact review and executed local binding use the shared digest profile.
    op=rows(env,'select binding,binding_digest from steerarco.operations where operation_id=%s',(ob['forward_operation_id'],))[0]
    assert semantic_digest('document_binding',op['binding'])==op['binding_digest']


def test_t05_human_edit_after_preflight_is_preserved(env):
    root,scope,ob=active(env);ids=env['ids'];svc=env['service'];verified=threading.Event();resume=threading.Event()
    class PausedStore:
        def verify(self, tenant, blob):
            result=env['store'].verify(tenant,blob)
            verified.set();assert resume.wait(10)
            return result
    paused=RecoveryService(env['api'],PausedStore())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(paused.restore,ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],str(uuid4()))
        assert verified.wait(10)
        human=svc.human_edit_fixture(ids['tenant'],ids['human'],ob['target_document_id'],str(uuid4()))
        resume.set();conflict=future.result(15)
    assert conflict['state']=='CONFLICT' and conflict['reason_code']=='RECOVERY_CONFLICT'
    assert conflict['head_version_id']==human['head_version_id'] and conflict['pins']=='4'
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':1}
    document=svc.inspect(ids['tenant'],ids['human'],document_id=ob['target_document_id'])
    assert env['store'].read(ids['tenant'],document['blob_id'])==HUMAN_CONTENT.encode()


def test_unknown_sibling_blocks_forward_overwrite_but_allows_protected_restore(env):
    root,scope,ob=prepared(env); ids=env['ids']; svc=env['service']
    unknown=unknown_sibling(env,root,scope,ob['new_blob_resource_id'])
    assert_error('ROOT_EFFECT_PENDING',lambda:svc.overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),ob['forward_binding_digest']))
    blocked=svc.inspect(ids['tenant'],ids['human'],obligation_id=ob['obligation_id'])
    assert blocked['state']=='PREPARED' and blocked['pins']=='4'
    assert blocked['head_version_id']==ob['original_version_id']
    assert ledger(env,scope)=={'approved':2,'spent':0,'held':2}
    assert ledger(env,scope,'send_ops')=={'approved':1,'spent':0,'held':1}
    assert rows(env,'select state from steerarco.operations where operation_id=%s',(unknown,))[0]['state']=='OUTCOME_UNKNOWN'

    root,scope,ob=active(env)
    unknown=unknown_sibling(env,root,scope,ob['new_blob_resource_id'])
    env['db'].command(ids['tenant'],ids['human'],'cancel',str(uuid4()),{'root_id':root})
    restored=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],str(uuid4()))
    assert restored['state']=='RESTORED' and restored['pins']=='0'
    assert ledger(env,scope)=={'approved':2,'spent':2,'held':0}
    assert ledger(env,scope,'send_ops')=={'approved':1,'spent':0,'held':1}
    assert rows(env,'select state from steerarco.operations where operation_id=%s',(unknown,))[0]['state']=='OUTCOME_UNKNOWN'


def test_one_unresolved_per_target_and_insufficient_capacity_block_forward(env):
    root,scope,ob=prepared(env);ids=env['ids'];svc=env['service']
    other,_=task(env,document=ob['target_document_id'])
    assert_error('UNRESOLVED_OBLIGATION',lambda:svc.prepare_fixture(ids['tenant'],ids['human'],other,str(uuid4())))
    root,scope=task(env,cap='1')
    assert_error('BUDGET_EXCEEDED',lambda:svc.prepare_fixture(ids['tenant'],ids['human'],root,str(uuid4())))
    assert ledger(env,scope)=={'approved':1,'spent':0,'held':0}


def test_confirmed_node_cap_reserves_capacity_for_promised_restore(env):
    ids=env['ids'];svc=env['service']
    root,scope=task(env,max_nodes='1')
    assert_error('NODE_LIMIT',lambda:svc.prepare_fixture(ids['tenant'],ids['human'],root,str(uuid4())))
    assert ledger(env,scope)=={'approved':2,'spent':0,'held':0}
    assert rows(env,'select state from steerarco.operations where root_id=%s',(root,))==[]
    context=svc.inspect(ids['tenant'],ids['human'],root_id=root)
    document=svc.inspect(ids['tenant'],ids['human'],document_id=context['contract']['scope']['document_ids'][0])
    assert env['store'].read(ids['tenant'],document['blob_id'])==ORIGINAL_CONTENT.encode()

    root,scope,ob=prepared(env,max_nodes='2')
    ob=svc.overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),ob['forward_binding_digest'])
    restored=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],str(uuid4()))
    assert restored['state']=='RESTORED'
    assert ledger(env,scope)=={'approved':2,'spent':2,'held':0}
    assert len(rows(env,'select operation_id from steerarco.operations where root_id=%s',(root,)))==2


def test_cancel_can_revoke_restore_authority_without_releasing_obligations(env):
    root,scope,ob=active(env);ids=env['ids'];svc=env['service']
    unknown=unknown_sibling(env,root,scope,ob['new_blob_resource_id'])
    env['db'].command(ids['tenant'],ids['human'],'cancel',str(uuid4()),{
        'root_id':root,'recovery_choice':'REVOKE_RESTORE','reason':'Pause restoration authority for owner review.'})
    revoked=svc.inspect(ids['tenant'],ids['human'],obligation_id=ob['obligation_id'])
    assert revoked['state']=='EXPIRED_NEEDS_REVIEW' and revoked['pins']=='4'
    denied=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],revoked['revision'],ob['forward_result_version_id'],str(uuid4()))
    assert denied['state']=='EXPIRED_NEEDS_REVIEW' and denied['reason_code']=='RECOVERY_AUTHORITY_EXPIRED'
    assert denied['head_version_id']==ob['forward_result_version_id']
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':1}
    assert ledger(env,scope,'send_ops')=={'approved':1,'spent':0,'held':1}
    assert rows(env,'select state from steerarco.operations where operation_id=%s',(unknown,))[0]['state']=='OUTCOME_UNKNOWN'
    assert rows(env,"select operation_id from steerarco.operations where root_id=%s and mode='RECOVERY'",(root,))==[]
    review=svc.review(ids['tenant'],ids['human'],ob['obligation_id'],'renew','Explicitly renew the same protected restoration.',str(uuid4()))
    renewed=svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'renew',review['review_id'],review['binding_digest'],str(uuid4()))
    restored=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],renewed['revision'],ob['forward_result_version_id'],str(uuid4()))
    assert restored['state']=='RESTORED' and ledger(env,scope,'send_ops')['held']==1


def test_t39_corrupt_snapshot_and_missing_key_block_write_without_releasing(env):
    root,scope,ob=prepared(env);ids=env['ids'];svc=env['service']
    resources=rows(env,'select * from steerarco.dependency_resources where resource_id in(select resource_id from steerarco.dependency_pins where obligation_id=%s)',(ob['obligation_id'],))
    blob=next(x for x in resources if x['kind']=='BLOB')
    path=env['store']._path(ids['tenant'],blob['storage_generation'])
    original=path.read_bytes();path.chmod(0o600);path.write_bytes(b'corrupt ciphertext')
    assert_error('BLOB_INTEGRITY_FAILED',lambda:svc.overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),ob['forward_binding_digest']))
    path.write_bytes(original);path.chmod(0o400)
    key=next(x for x in resources if x['kind']=='KEY_VERSION');keypath=env['store']._path(ids['tenant'],key['storage_generation'])
    keybytes=keypath.read_bytes();keypath.unlink()
    assert_error('DEPENDENCY_UNAVAILABLE',lambda:svc.overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),ob['forward_binding_digest']))
    env['store']._write(ids['tenant'],key['storage_generation'],keybytes)
    state=svc.inspect(ids['tenant'],ids['human'],obligation_id=ob['obligation_id'])
    assert state['state']=='PREPARED' and state['head_version_id']==ob['original_version_id'] and state['pins']=='4'
    assert ledger(env,scope)=={'approved':2,'spent':0,'held':2}


def test_t39_expiry_retains_snapshot_capacity_and_renewal_is_exact(env):
    root,scope,ob=active(env);ids=env['ids'];svc=env['service']
    sqlrun(env,"update steerarco.obligations set authority_expires_at=now()-interval '1 minute',revision=revision+1 where obligation_id=%s",(ob['obligation_id'],))
    ob=svc.inspect(ids['tenant'],ids['human'],obligation_id=ob['obligation_id'])
    expired=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],str(uuid4()))
    assert expired['state']=='EXPIRED_NEEDS_REVIEW' and expired['pins']=='4'
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':1}
    review=svc.review(ids['tenant'],ids['human'],ob['obligation_id'],'renew','Renew exact original restoration.',str(uuid4()))
    renewed=svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'renew',review['review_id'],review['binding_digest'],str(uuid4()))
    assert renewed['state']=='ACTIVE' and renewed['original_digest']==ob['original_digest']


def test_t12_retain_and_abandon_do_not_touch_unrelated_unknown_send_hold(env):
    root,scope,ob=active(env);ids=env['ids'];svc=env['service']
    # Real durable unknown sibling operation with an ordinary ancestor reservation.
    with psycopg.connect(env['owner']) as c:
        c.execute("select set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",(ids['tenant'],ids['human']))
        unknown=str(uuid4())
        c.execute('select steerarco.lock_chain(%s,%s,%s)',(ids['tenant'],root,scope))
        c.execute("select steerarco.local_operation(%s,%s,%s,%s,%s,'FORWARD',%s,%s,'mail.send/1',now()+interval '1 hour')",(ids['tenant'],root,scope,unknown,'unknown-send-'+unknown,ob['new_blob_resource_id'],Jsonb({'send':'uncertain'})))
        c.execute('select steerarco.ledger_hold(%s,%s,%s,%s,NULL,\'send_ops\',1)',(ids['tenant'],root,scope,unknown))
        c.execute("update steerarco.operations set state='RESERVED' where operation_id=%s",(unknown,))
        c.execute("update steerarco.operations set state='DISPATCH_COMMITTED' where operation_id=%s",(unknown,))
        c.execute("update steerarco.operations set state='ATTEMPT_STARTED',attempt_count=1,first_attempt_at=now() where operation_id=%s",(unknown,))
        c.execute("update steerarco.operations set state='OUTCOME_UNKNOWN' where operation_id=%s",(unknown,))
    when=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    review=svc.review(ids['tenant'],ids['human'],ob['obligation_id'],'retain','Keep original recovery available.',str(uuid4()),when)
    retained=svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'retain',review['review_id'],review['binding_digest'],str(uuid4()))
    assert retained['state']=='RETAINED' and retained['pins']=='4'
    review=svc.review(ids['tenant'],ids['human'],ob['obligation_id'],'abandon','Keep the intentional current draft.',str(uuid4()))
    assert_error('APPROVAL_BINDING_MISMATCH',lambda:svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'abandon',review['review_id'],'0'*64,str(uuid4())))
    abandoned=svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'abandon',review['review_id'],review['binding_digest'],str(uuid4()))
    assert abandoned['state']=='ABANDONED_BY_OWNER' and abandoned['pins']=='0'
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':0}
    assert ledger(env,scope,'send_ops')=={'approved':1,'spent':0,'held':1}
    assert rows(env,'select state from steerarco.operations where operation_id=%s',(unknown,))[0]['state']=='OUTCOME_UNKNOWN'


def janitor_mark(env, resource):
    with psycopg.connect(env['janitor']) as c:
        c.execute("select set_config('steerarco.tenant_id',%s,true)",(env['ids']['tenant'],))
        return c.execute('select steerarco.mark_for_delete(%s)',(resource,)).fetchone()[0]


def test_t06_all_pinned_dependency_kinds_reject_cleanup_and_key_retirement(env):
    _,_,ob=prepared(env)
    deps=rows(env,'select r.* from steerarco.dependency_resources r join steerarco.dependency_pins p using(tenant_id,resource_id) where p.obligation_id=%s',(ob['obligation_id'],))
    assert {d['kind'] for d in deps}=={'BLOB','KEY_VERSION','VERSION_METADATA','DECODER_PACKAGE'}
    for dep in deps:
        sqlrun(env,"update steerarco.dependency_resources set retain_until=now()-interval '1 minute' where resource_id=%s",(dep['resource_id'],))
        assert_error('PINNED_DEPENDENCY',lambda:janitor_mark(env,dep['resource_id']))
    assert len(rows(env,'select * from steerarco.dependency_pins where obligation_id=%s and active',(ob['obligation_id'],)))==4


@pytest.mark.parametrize('winner',['pin','delete'])
def test_e03_pin_cleanup_mutex_orders(env,winner):
    _,_,ob=prepared(env);ids=env['ids'];blob=env['store'].register_bytes(ids['tenant'],b'unreferenced staging race')
    rid=blob['blob_id'];sqlrun(env,"update steerarco.dependency_resources set retain_until=now()-interval '1 minute' where resource_id=%s",(rid,))
    locked=threading.Event();contender=threading.Event();release=threading.Event()
    def first():
        dsn=env['owner'] if winner=='pin' else env['janitor']
        with psycopg.connect(dsn) as c:
            c.execute("select set_config('steerarco.tenant_id',%s,true)",(ids['tenant'],))
            if winner=='pin':
                c.execute('select 1 from steerarco.dependency_resources where resource_id=%s for update',(rid,))
                c.execute('insert into steerarco.dependency_pins values(%s,%s,%s,NULL,%s,true)',(ids['tenant'],str(uuid4()),rid,ob['obligation_id']))
            else:
                c.execute('select steerarco.mark_for_delete(%s)',(rid,))
            locked.set();assert release.wait(10)
    def second():
        assert locked.wait(10);contender.set()
        if winner=='pin':
            assert_error('PINNED_DEPENDENCY',lambda:janitor_mark(env,rid))
        else:
            def insert():
                with psycopg.connect(env['owner']) as c:
                    c.execute('insert into steerarco.dependency_pins values(%s,%s,%s,NULL,%s,true)',(ids['tenant'],str(uuid4()),rid,ob['obligation_id']))
            assert_error('RESOURCE_DELETING',insert)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(first);b=pool.submit(second);assert contender.wait(10);release.set();a.result(15);b.result(15)
    state=rows(env,'select state from steerarco.dependency_resources where resource_id=%s',(rid,))[0]['state']
    assert state==('LIVE' if winner=='pin' else 'DELETING')


def test_t06_stale_deletion_generation_never_revives_or_deletes_replacement(env):
    ids=env['ids'];old=env['store'].register_bytes(ids['tenant'],b'generation-protected')
    sqlrun(env,"update steerarco.dependency_resources set retain_until=now()-interval '1 minute' where resource_id=%s",(old['blob_id'],))
    marked=janitor_mark(env,old['blob_id'])
    # Physical-delete timeout: intentionally do not run janitor yet.
    assert marked['state']=='DELETING'
    assert_error('IRREVERSIBLE_DELETION',lambda:sqlrun(env,"update steerarco.dependency_resources set state='LIVE' where resource_id=%s",(old['blob_id'],)))
    new=env['store'].register_bytes(ids['tenant'],b'generation-protected')
    run_janitor(env['store'].root,env['janitor'],once=True)
    run_janitor(env['store'].root,env['janitor'],once=True)
    assert not env['store']._path(ids['tenant'],old['storage_generation']).exists()
    assert env['store'].read(ids['tenant'],new['blob_id'])==b'generation-protected'
    assert old['storage_generation']!=new['storage_generation']


def test_recovery_tenant_and_agent_authority_are_denied(env):
    _,_,ob=prepared(env);ids=env['ids'];other=fixture_ids('b')
    assert_error('POLICY_DENIED',lambda:env['service'].inspect(ids['tenant'],ids['agent'],obligation_id=ob['obligation_id']))
    assert_error('NOT_FOUND',lambda:env['service'].inspect(other['tenant'],other['human'],obligation_id=ob['obligation_id']))
    with psycopg.connect(env['api']) as c:
        c.execute("select set_config('steerarco.tenant_id',%s,true)",(ids['tenant'],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('select steerarco.register_resources(%s)',(Jsonb([]),))


def test_restoration_depends_on_current_membership_policy_and_exact_head(env):
    _,scope,ob=active(env);ids=env['ids'];svc=env['service']
    # A current deny blocks restoration and keeps the original promise visible.
    sqlrun(env,"update steerarco.memberships set entitlement=entitlement||'{\"docs\":false}'::jsonb where tenant_id=%s and principal_id=%s",(ids['tenant'],ids['human']))
    assert_error('POLICY_DENIED',lambda:svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],str(uuid4())))
    sqlrun(env,"update steerarco.memberships set entitlement=entitlement||'{\"docs\":true}'::jsonb where tenant_id=%s and principal_id=%s",(ids['tenant'],ids['human']))
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':1}
    assert svc.inspect(ids['tenant'],ids['human'],obligation_id=ob['obligation_id'])['pins']=='4'
    assert_error('VERSION_CHANGED',lambda:svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],'1',ob['forward_result_version_id'],str(uuid4())))


def test_close_success_requires_verified_goal_and_preserves_retained_versions(env):
    root,scope,ob=active(env);ids=env['ids'];svc=env['service']
    review=svc.review(ids['tenant'],ids['human'],ob['obligation_id'],'close-success','Keep the verified successful private draft.',str(uuid4()))
    assert_error('GOAL_NOT_VERIFIED',lambda:svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'close-success',review['review_id'],review['binding_digest'],str(uuid4())))
    # Trusted business-goal proof established by the surrounding kernel is a prerequisite.
    sqlrun(env,"update steerarco.roots set outcome='SUCCEEDED' where root_id=%s",(root,))
    closed=svc.decide(ids['tenant'],ids['human'],ob['obligation_id'],'close-success',review['review_id'],review['binding_digest'],str(uuid4()))
    assert closed['state']=='CLOSED_SUCCESS' and closed['pins']=='0'
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':0}
    sqlrun(env,"update steerarco.dependency_resources set retain_until=now()-interval '1 minute' where resource_id=%s",(ob['snapshot_resource_id'],))
    assert_error('RETAINED_REFERENCE',lambda:janitor_mark(env,ob['snapshot_resource_id']))


def test_corrupt_snapshot_after_write_blocks_restore_and_keeps_obligation(env):
    _,scope,ob=active(env);ids=env['ids'];svc=env['service']
    resource=rows(env,'select * from steerarco.dependency_resources where resource_id=%s',(ob['snapshot_resource_id'],))[0]
    path=env['store']._path(ids['tenant'],resource['storage_generation']);original=path.read_bytes()
    path.chmod(0o600);path.write_bytes(b'injected post-write loss')
    assert_error('BLOB_INTEGRITY_FAILED',lambda:svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],ob['revision'],ob['forward_result_version_id'],str(uuid4())))
    current=svc.inspect(ids['tenant'],ids['human'],obligation_id=ob['obligation_id'])
    assert current['state']=='ACTIVE' and current['pins']=='4' and current['head_version_id']==ob['forward_result_version_id']
    assert ledger(env,scope)=={'approved':2,'spent':1,'held':1}
    path.write_bytes(original);path.chmod(0o400)


def test_forward_approval_mutation_and_revoked_scope_do_not_erase_recovery(env):
    root,scope,ob=prepared(env);ids=env['ids'];svc=env['service']
    assert_error('APPROVAL_BINDING_MISMATCH',lambda:svc.overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),'0'*64))
    active_ob=svc.overwrite_fixture(ids['tenant'],ids['human'],ob['obligation_id'],str(uuid4()),ob['forward_binding_digest'])
    env['db'].command(ids['tenant'],ids['human'],'cancel',str(uuid4()),{'root_id':root})
    # A previously reserved, exactly scoped restore is explicitly still available.
    restored=svc.restore(ids['tenant'],ids['human'],ob['obligation_id'],active_ob['revision'],active_ob['forward_result_version_id'],str(uuid4()))
    assert restored['state']=='RESTORED' and ledger(env,scope)['spent']==2
