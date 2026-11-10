"""C4 deployed SQL roles and independent HTTP human authentication."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import threading
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

from steerarco.api import Application, Handler
from steerarco.authority import Authority, AuthorityHandler, ROUTES, password_hash
from steerarco.contracts import ContractError
from steerarco.database import Database, KernelError
from tests.integration.test_recovery import env, rows, sqlrun, task
from tests.integration.test_exact_bundles import setup, approve_reserve


WIDENINGS = [(function, route) for function, routes in ROUTES.values()
             if function != 'authority_control' for route in sorted(routes)]
WIDENINGS += [('service_connection_command', route) for route in
              ('create', 'reconnect', 'restrict', 'refresh_start', 'refresh')]


@pytest.mark.parametrize('function,route', WIDENINGS)
def test_real_api_login_cannot_widen_even_spoofing_human(env, function, route):
    ids = env['ids']
    with env['runtime_db'].connection(ids['tenant'], ids['human']) as conn:
        # Dedicated recovery entry has no API EXECUTE grant at all; older
        # multiplexed entries retain the role guard for their narrowing routes.
        denied = psycopg.errors.InsufficientPrivilege if function == 'evaluation_recovery_command' else psycopg.errors.RaiseException
        message = 'permission denied' if function == 'evaluation_recovery_command' else 'AUTHORITY_SERVICE_REQUIRED'
        with pytest.raises(denied, match=message):
            conn.execute(sql.SQL('SELECT steerarco.{}(%s,%s,%s)').format(sql.Identifier(function)),
                         (route, str(uuid4()), Jsonb({})))


@pytest.mark.parametrize('function,route', WIDENINGS)
def test_authority_login_cannot_turn_agent_claim_into_human(env, function, route):
    ids = env['ids']
    with env['db'].connection(ids['tenant'], ids['agent']) as conn:
        with pytest.raises(psycopg.errors.RaiseException, match='POLICY_DENIED'):
            conn.execute(sql.SQL('SELECT steerarco.{}(%s,%s,%s)').format(sql.Identifier(function)),
                         (route, str(uuid4()), Jsonb({})))


def test_role_membership_private_bypasses_and_table_grants(env):
    ids = env['ids']
    with env['runtime_db'].connection(ids['tenant'], ids['human']) as conn:
        assert conn.execute("SELECT pg_has_role(session_user,'steerarco_authority','member') AS yes").fetchone()['yes'] is False
        functions = conn.execute("""SELECT oid::regprocedure::text AS name FROM pg_proc
            WHERE pronamespace='steerarco'::regnamespace
            AND (proname LIKE '%_pre_authority' OR proname IN
              ('financial_configure','evaluation_runtime_configure','authority_control','service_connection_secret'))""").fetchall()
        assert len(functions) == 14
        assert all(not conn.execute('SELECT has_function_privilege(session_user,%s,\'EXECUTE\') AS yes',
                                   (f['name'],)).fetchone()['yes'] for f in functions)
        assert not conn.execute("SELECT has_table_privilege(session_user,'steerarco.memberships','INSERT,UPDATE') AS yes").fetchone()['yes']
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute('SET ROLE steerarco_authority')


def test_process_role_refuses_shared_or_admin_login(env):
    env['runtime_db'].require_process_role('api')
    env['db'].require_process_role('authority')
    for db, role in ((env['runtime_db'], 'authority'), (env['db'], 'api'), (Database(env['owner']), 'authority')):
        with pytest.raises(KernelError, match='PROCESS_ROLE_MISMATCH'):
            db.require_process_role(role)


def test_current_human_workflow_role_required_separately_for_job_approval(env, tmp_path):
    x = setup(env, tmp_path)
    sqlrun(env, 'UPDATE steerarco.workflow_role_grants SET revoked_at=now() WHERE tenant_id=%s', (x.h['tenant_id'],))
    with pytest.raises(KernelError, match='JOB_APPROVER_REQUIRED'):
        approve_reserve(x)
    authority = Authority(env['db'], [], 'http://localhost:8901', 'http://127.0.0.1:8900')
    authority.command(x.h, 'control', 'workflow_role', str(uuid4()), {'principal_id': x.h['principal_id'], 'capability': 'author'})
    with pytest.raises(KernelError, match='JOB_APPROVER_REQUIRED'):
        approve_reserve(x)
    authority.command(x.h, 'control', 'workflow_role', str(uuid4()), {'principal_id': x.h['principal_id'], 'capability': 'job_approver'})
    approve_reserve(x)
    assert len(rows(env, 'SELECT * FROM steerarco.bundle_approvals WHERE tenant_id=%s', (x.h['tenant_id'],))) == 1


def test_narrowing_stop_is_audited_on_api_release_requires_authority(env, tmp_path):
    x = setup(env, tmp_path)
    with env['runtime_db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        assert conn.execute("SELECT steerarco.operator_narrow('tenant_stop','{}') AS r").fetchone()['r']['stopped']
    with env['runtime_db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT steerarco.authority_control('tenant_stop_release',%s,%s)",
                         (str(uuid4()), Jsonb({'expected_policy_epoch': '1'})))
    app = Authority(env['db'], [], 'http://localhost:8901', 'http://127.0.0.1:8900')
    key = str(uuid4())
    payload = {'expected_policy_epoch': '1'}
    result = app.command(x.h, 'control', 'tenant_stop_release', key, payload)
    assert result == app.command(x.h, 'control', 'tenant_stop_release', key, payload)
    assert result['stopped'] is False
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        app.command(x.h, 'control', 'tenant_stop_release', key, {'expected_policy_epoch': '2'})
    assert [r['action'] for r in rows(env, 'SELECT * FROM steerarco.authority_events WHERE tenant_id=%s ORDER BY created_at', (x.h['tenant_id'],))][-2:] == ['tenant_stop', 'authority.tenant_stop_release']


def test_revoked_then_regranted_job_role_does_not_revive_prior_approval(env, tmp_path):
    x = setup(env, tmp_path)
    approve_reserve(x)
    role = {'principal_id': x.h['principal_id'], 'capability': 'job_approver'}
    with env['runtime_db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        conn.execute("SELECT steerarco.operator_narrow('workflow_role_revoke',%s)", (Jsonb(role),))
    with pytest.raises(KernelError, match='JOB_APPROVER_REQUIRED'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    app = Authority(env['db'], [], 'http://localhost:8901', 'http://127.0.0.1:8900')
    app.command(x.h, 'control', 'workflow_role', str(uuid4()), role)
    with pytest.raises(KernelError, match='JOB_APPROVER_REQUIRED'):
        x.broker.dispatch(x.s, x.bundle, 'refund')
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_revocation_and_quota_change_serialize_and_are_revision_checked(env, tmp_path):
    x = setup(env, tmp_path)
    app = Authority(env['db'], [], 'http://localhost:8901', 'http://127.0.0.1:8900')
    old = str(rows(env, "SELECT approved FROM steerarco.tenant_quotas WHERE tenant_id=%s AND dimension='send_ops'", (x.h['tenant_id'],))[0]['approved'])
    payload = {'dimension': 'send_ops', 'expected_approved': old, 'approved': '22'}
    barrier = threading.Barrier(2)
    def contender(value):
        barrier.wait(timeout=10)
        try:
            app.command(x.h, 'control', 'tenant_quota', str(uuid4()), {**payload, 'approved': value})
            return 'PASS'
        except KernelError as exc:
            return exc.code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(contender, ['22', '23'])) == ['PASS', 'VERSION_CHANGED']
    sqlrun(env, 'UPDATE steerarco.memberships SET revoked_at=now() WHERE tenant_id=%s AND principal_id=%s', (x.h['tenant_id'], x.h['principal_id']))
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        app.command(x.h, 'control', 'tenant_quota', str(uuid4()), payload)


def request(server, method, path, payload=None, headers=None):
    conn = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    conn.request(method, path, json.dumps(payload) if payload is not None else None,
                 {'Content-Type': 'application/json', **(headers or {})})
    response = conn.getresponse()
    result = response.status, dict(response.getheaders()), json.loads(response.read())
    conn.close()
    return result


def test_http_independent_password_origin_cookie_csrf_and_current_revocation(env, tmp_path):
    x = setup(env, tmp_path)
    server = ThreadingHTTPServer(('127.0.0.1', 0), AuthorityHandler)
    origin = f'http://localhost:{server.server_port}'
    user = {'username': 'reviewer', 'name': 'Synthetic reviewer', 'password_hash': password_hash('synthetic-authority-password'),
            'tenant_id': x.h['tenant_id'], 'principal_id': x.h['principal_id']}
    app = server.app = Authority(env['db'], [user], origin, 'http://127.0.0.1:8999')
    threading.Thread(target=server.serve_forever, daemon=True).start()
    headers = {'Host': f'localhost:{server.server_port}', 'Origin': origin}
    try:
        login = {'username': 'reviewer', 'password': 'synthetic-authority-password'}
        assert request(server, 'POST', '/authority/login', login, {**headers, 'Authorization': 'Bearer runtime-api-token'})[2]['error'] == 'INDEPENDENT_HUMAN_LOGIN_REQUIRED'
        assert request(server, 'POST', '/authority/login', login, {**headers, 'Origin': 'http://127.0.0.1:8999'})[2]['error'] == 'ORIGIN_DENIED'
        assert request(server, 'POST', '/authority/login', {**login, 'password': 'wrong'}, headers)[0] == 401
        status, response, result = request(server, 'POST', '/authority/login', login, headers)
        assert status == 200 and 'HttpOnly' in response['Set-Cookie'] and 'SameSite=Strict' in response['Set-Cookie']
        assert 'Access-Control-Allow-Origin' not in response
        session_headers = {**headers, 'Cookie': response['Set-Cookie'].split(';')[0], 'Idempotency-Key': str(uuid4())}
        payload = {'principal_id': x.h['principal_id'], 'capability': 'publisher'}
        path = '/authority/control/workflow_role'
        assert request(server, 'POST', path, payload, session_headers)[2]['error'] == 'CSRF_REQUIRED'
        session_headers['X-CSRF-Token'] = result['csrf']
        assert request(server, 'POST', path, payload, session_headers)[0] == 200
        assert request(server, 'POST', '/authority/kernel/attempt', {}, session_headers)[2]['error'] == 'NOT_FOUND'
        assert request(server, 'GET', '/authority/session', headers=session_headers)[0] == 200
        sqlrun(env, 'UPDATE steerarco.memberships SET revoked_at=now() WHERE tenant_id=%s AND principal_id=%s', (x.h['tenant_id'], x.h['principal_id']))
        assert request(server, 'POST', path, payload, session_headers)[2]['error'] == 'POLICY_DENIED'
        with pytest.raises(ValueError, match='SEPARATE_HOST'):
            Authority(env['db'], [], 'http://localhost:8901', 'http://localhost:8900')
    finally:
        server.shutdown(); server.server_close()


def test_runtime_v1_route_cannot_confirm_with_runtime_operator_cookie(env):
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.app = Application(env['runtime_db'], env['store'], 'runtime-key')
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, headers, result = request(server, 'POST', '/v1/local/login', {'operator_key': 'runtime-key', 'tenant': 'a'})
        assert status == 200
        identity = server.app.authenticate({'Cookie': headers['Set-Cookie'].split(';')[0]})
        with pytest.raises(KernelError, match='AUTHORITY_SERVICE_REQUIRED'):
            server.app.db.command(identity['tenant_id'], identity['principal_id'], 'confirm', str(uuid4()), {})
        with pytest.raises(KernelError, match='AUTHORITY_SERVICE_REQUIRED'):
            server.app.services.mutate(identity, '/connections', str(uuid4()), {})
    finally:
        server.shutdown(); server.server_close()
