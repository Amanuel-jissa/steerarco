"""C8: real pg_dump/restore behind local worker and credential fencing.

Requires the owned PG18 container; never deletes source/restored databases or
rewinds the independent SQLite provider ledger. No external provider calls.
"""
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
import pytest

from steerarco.authority import Authority
from steerarco.database import Database, KernelError
from steerarco.domains.common import now_plus
from steerarco.evaluation.application import EvaluationApplication
from steerarco.evaluation.bootstrap import bootstrap, private_json
from steerarco.evaluation.broker_service import EvaluationBroker
from steerarco.evaluation.bundles import Bundles, BundleBroker
from steerarco.evaluation.restore import (capture, configuration, owner_dsn, fence_configuration,
    revoke_logins, apply_restrictions, require_unfenced, worker_identity, worker_stopped)
from steerarco.evaluation.simulator import Simulator
from steerarco.evaluation.workflow_catalog import WorkflowCatalog
from steerarco.evaluation.workflow_runtime import WorkflowRunner
from steerarco.storage import FileStore
from tests.integration.test_evaluation_application import create, review
from tests.integration.test_evaluation_http import HTTP, free_port, pair

REPO = Path(__file__).resolve().parents[2]


def docker(*args, **kwargs):
    environment = {k: v for k, v in os.environ.items() if k not in ('DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_TLS', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH')}
    return subprocess.run(['docker', '--host=unix:///var/run/docker.sock', 'exec', '-i',
                           os.environ.get('STEERARCO_TEST_PG_CONTAINER', 'steerarco-evaluation-pg'), *args],
                          env=environment, check=True, timeout=60, **kwargs)


def test_restore_before_stop_revocation_cut_and_ambiguous_dispatch_stays_fenced(tmp_path):
    admin = os.environ['STEERARCO_TEST_ADMIN_DSN']; directory = tmp_path / 'original'
    ports = [free_port() for _ in range(3)]
    manifest = bootstrap(admin, directory, cases=4, api_port=ports[0], authority_port=ports[1], broker_port=ports[2], payment_max_age_seconds=120)
    _, dsns = configuration(directory)
    auth = json.loads((directory / 'authority.json').read_text()); broker = json.loads((directory / 'broker.json').read_text())
    h = {k: auth['users'][0][k] for k in ('tenant_id', 'principal_id')}; h['kind'] = 'HUMAN'
    s = broker['services'][h['tenant_id']]; db = Database(dsns['authority'])
    provider = Simulator(broker['simulator_file']); store = FileStore(broker['store_dir'], dsns['writer'])
    execution = Bundles(dsns['broker'], store)
    authority = Authority(db, [], auth['origin'], auth['runtime_origin'])
    app = EvaluationApplication(db, EvaluationBroker(execution.db, store, provider, {h['tenant_id']: s}), authority=authority)
    catalog = WorkflowCatalog(db)
    version = catalog.read(h, 'version', manifest['versions']['refund_only'])
    jobs = []
    for case_id in ('evaluation-01', 'evaluation-03'):
        case = next(c for c in app.read(h, '/v2/evaluation/cases')['items'] if c['case_id'] == case_id)
        x = SimpleNamespace(h=h, human=app, create={'case_id':case_id, 'case_digest':case['case_digest'], 'template_digest':case['template_digest'],
            'workflow_digest':version['digest'], 'window_id':manifest['window_id'], 'exposure_limit_minor':'5000',
            'budgets':version['compiled']['maximum_costs'], 'deadline':now_plus(3500), 'agent_id':None, 'proposal_id':None})
        job = review(x, create(x)); bundle = job['view']['bundle_id']
        snap = execution.snapshot(s, bundle)
        WorkflowRunner(execution, provider).step(s, 'advance', bundle, snap['workflow_run']['revision'])
        jobs.append(execution.snapshot(s, bundle))
    log = (tmp_path / 'services.log').open('w')
    supervisor = subprocess.Popen([sys.executable, '-m', 'steerarco.evaluation.run_local', '--directory', str(directory)], stdout=log, stderr=log)
    child = None; held_connection = None
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                with socket.create_connection(('127.0.0.1', ports[1]), timeout=.2): break
            except OSError:
                assert supervisor.poll() is None and time.monotonic() < deadline
                time.sleep(.05)
        pids = [supervisor.pid]
        for stat in Path('/proc').glob('[0-9]*/stat'):
            try: raw = stat.read_text()
            except FileNotFoundError: continue
            if raw[raw.rfind(')') + 2:].split()[1] == str(supervisor.pid): pids.append(int(stat.parent.name))
        assert len(pids) == 4
        inventory = [worker_identity(pid) for pid in pids]
        http = HTTP(auth['origin']); login = json.loads((directory / 'synthetic-logins.json').read_text())['logins'][0]
        status, session = http.request('/authority/login', {'username':'owner', 'password':login['password']})
        assert status == 200; http.csrf = session['csrf']
        paired = pair(http, manifest['agent_url'])
        backup = tmp_path / 'before-admission.dump'
        with backup.open('wb') as stream:
            docker('pg_dump', '-U', 'postgres', '-Fc', '--no-owner', '-d', manifest['database'], stdout=stream, stderr=subprocess.PIPE)
        snap = jobs[1]; op = snap['operations'][0]
        child_config = tmp_path / 'worker.json'
        private_json(child_config, {'dsn':dsns['broker'], 'identity':s, 'request':{
            'bundle_id':snap['bundle']['bundle_id'], 'operation_id':op['operation_id'], 'request_digest':op['request_digest'], 'worker_id':str(uuid4())}})
        child = subprocess.Popen([sys.executable, '-c', "import json,sys,signal; from steerarco.evaluation.bundles import Bundles; c=json.load(open(sys.argv[1])); r=Bundles(c['dsn']).admit(c['identity'],'killed-restore-worker',c['request'],object()); assert r.permit is not None; print('ADMITTED',flush=True); signal.pause()", str(child_config)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert select.select([child.stdout], [], [], 15)[0]
        assert child.stdout.readline().strip() == 'ADMITTED'
        inventory.append(worker_identity(child.pid))
        # An independent effect survives the database rollback. Its reply is
        # lost; the other worker has a permit but has not sent anything.
        first = jobs[0]; provider.fault(first['operations'][0]['operation_id'], 'lose_reply')
        result = BundleBroker(execution, provider).dispatch(s, first['bundle']['bundle_id'], 'refund')
        assert result['execution']['refund'] == 'OUTCOME_UNKNOWN'
        assert provider.counts() == {'calls':1, 'effects':1}
        app.bundles._query(h, 'SELECT steerarco.operator_narrow(%s,%s) AS result', ('tenant_stop', Jsonb({})))
        app.bundles._query(h, 'SELECT steerarco.operator_narrow(%s,%s) AS result', ('workflow_role_revoke', Jsonb({'principal_id':h['principal_id'], 'capability':'job_approver'})))
        authority.command(h, 'control', 'tenant_quota', str(uuid4()), {'dimension':'write_ops', 'expected_approved':'10000000', 'approved':'100'})
        held_connection = psycopg.connect(dsns['api'])
        assert held_connection.execute('SELECT 1').fetchone()[0] == 1
        fence_configuration(directory)
        child.kill(); assert child.wait(timeout=10) == -9
        supervisor.terminate(); assert supervisor.wait(timeout=15) == 0
        assert all(worker_stopped(record) for record in inventory)
        # Capture only after all enumerated mutators have stopped.
        evidence = tmp_path / 'current-restrictions.json'; digest = capture(admin, directory, evidence)
        credentials = revoke_logins(admin, directory)
        with pytest.raises(psycopg.OperationalError): held_connection.execute('SELECT 1')
        for dsn in dsns.values():
            with pytest.raises(psycopg.OperationalError): psycopg.connect(dsn)
        for command in (['-m','steerarco.evaluation.run_local','--directory',str(directory)],
                        ['-m','steerarco.evaluation.server','--config',str(directory/'broker.json')]):
            failed = subprocess.run([sys.executable, *command], capture_output=True, text=True, timeout=10)
            assert failed.returncode != 0 and 'RESTORE_FENCED' in failed.stderr
        restored = 'evaluation_restored_' + uuid4().hex[:12]
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(restored)))
        with backup.open('rb') as stream:
            docker('pg_restore', '-U', 'postgres', '--no-owner', '--exit-on-error', '-d', restored, stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        restored_dsn = owner_dsn(admin, restored)
        with psycopg.connect(restored_dsn) as conn:
            assert conn.execute('SELECT count(*) FROM steerarco.attempts').fetchone()[0] == 0
            assert conn.execute('SELECT stopped FROM steerarco.tenants').fetchone()[0] is False
            assert conn.execute("SELECT approved FROM steerarco.tenant_quotas WHERE dimension='write_ops'").fetchone()[0] == 10000000
        restriction_result = apply_restrictions(admin, restored, evidence)
        assert restriction_result['writes'] == 'FENCED' and restriction_result['automatic_resume'] is False
        assert not restriction_result['unresolved_restrictions']
        # A fresh restricted SQL login still cannot mint a final permit. It is
        # diagnostic only; no runnable restored service config is produced.
        login_name = 'eval_restore_probe_' + uuid4().hex[:12]; password = uuid4().hex
        with psycopg.connect(restored_dsn) as conn:
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(sql.Identifier(login_name), sql.Literal(password)))
            conn.execute(sql.SQL('GRANT steerarco_broker TO {}').format(sql.Identifier(login_name)))
            assert conn.execute('SELECT stopped FROM steerarco.tenants').fetchone()[0] is True
            assert conn.execute("SELECT approved FROM steerarco.tenant_quotas WHERE dimension='write_ops'").fetchone()[0] == 100
            assert conn.execute("SELECT revoked_at IS NOT NULL FROM steerarco.workflow_role_grants WHERE capability='job_approver'").fetchone()[0]
            assert conn.execute('SELECT token_hash IS NULL AND status=\'REVOKED\' FROM steerarco.connected_agents WHERE agent_id=%s', (paired['principal_id'],)).fetchone()[0]
        probe = make_conninfo(**{**conninfo_to_dict(restored_dsn), 'user':login_name, 'password':password})
        with pytest.raises(KernelError, match='RESTORE_FENCED'):
            Bundles(probe).admit(s, 'new-after-restore', json.loads(child_config.read_text())['request'], object())
        with psycopg.connect(restored_dsn) as conn:
            assert conn.execute('SELECT count(*) FROM steerarco.attempts').fetchone()[0] == 0
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction(): conn.execute('DELETE FROM steerarco.evaluation_restore_fences')
            conn.execute(sql.SQL('ALTER ROLE {} NOLOGIN PASSWORD NULL').format(sql.Identifier(login_name)))
        assert provider.counts() == {'calls':1, 'effects':1}
        # A second restore with missing current authority evidence must retain
        # its already committed DB fence even when restriction replay aborts.
        incomplete = 'evaluation_restored_' + uuid4().hex[:12]
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL('CREATE DATABASE {} TEMPLATE {}').format(sql.Identifier(incomplete), sql.Identifier(manifest['database'])))
        missing = json.loads(evidence.read_text()); del missing['tables']['scopes']
        missing_file = tmp_path / 'incomplete-restrictions.json'; private_json(missing_file, missing)
        with pytest.raises(KeyError): apply_restrictions(admin, incomplete, missing_file)
        with psycopg.connect(owner_dsn(admin, incomplete)) as conn:
            assert conn.execute('SELECT count(*) FROM steerarco.evaluation_restore_fences').fetchone()[0] == 1
            assert conn.execute('SELECT stopped FROM steerarco.tenants').fetchone()[0] is True
        output = {'status':'PASS', 'profile':'SIMULATOR', 'source_database':manifest['database'], 'restored_database':restored,
            'backup_file':str(backup), 'restrictions_file':str(evidence), 'missing_authority_restore':incomplete,
            'backup_sha256':hashlib.sha256(backup.read_bytes()).hexdigest(), 'restrictions_sha256':digest,
            'provider_counts':provider.counts(), 'restored_attempts':0, 'known_workers':inventory,
            'known_workers_stopped':True, 'old_logins_rejected':len(credentials['revoked_owned_logins']),
            'restored_agent_token_revoked':True, **restriction_result,
            'missing_authority_keeps_committed_fence':True,
            'production_journal':'NOT_REQUIRED_FOR_SIMULATOR; NOT_IMPLEMENTED', 'unknown_mutators':'CANNOT_CERTIFY; WRITES_REMAIN_FENCED'}
        destination = Path(os.environ.get('STEERARCO_RESTORE_EVIDENCE_DIR', tmp_path))
        destination.mkdir(parents=True, exist_ok=True)
        (destination / 'drill.json').write_text(json.dumps(output, indent=2) + '\n')
    finally:
        if child is not None and child.poll() is None: child.kill(); child.wait(timeout=10)
        if supervisor.poll() is None: supervisor.terminate(); supervisor.wait(timeout=15)
        if held_connection is not None: held_connection.close()
        log.close()


def test_fence_refuses_unknown_restore_targets_and_broken_marker(tmp_path):
    (tmp_path / 'RESTORE_FENCED').symlink_to(tmp_path / 'missing')
    with pytest.raises(RuntimeError, match='RESTORE_FENCED'): require_unfenced(tmp_path)
    with pytest.raises(ValueError): owner_dsn('host=remote.example dbname=postgres', 'evaluation_'+'a'*12)
    with pytest.raises(ValueError): owner_dsn('host=127.0.0.1 dbname=postgres', 'production')
    assert worker_stopped({'pid':os.getpid(), 'start_ticks':worker_identity(os.getpid())['start_ticks']}) is False
