"""Real PostgreSQL initializer integrity and repetition without authority resets."""
import hashlib
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from steerarco.database import DIMENSIONS, fixture_ids, seed_fixture
from steerarco.migrations import apply_migrations
from tests.integration.test_recovery import env

REPO = Path(__file__).resolve().parents[2]
module_spec = importlib.util.spec_from_file_location('steerarco_live_initializer', REPO/'scripts/live-init.py')
live_initializer = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(live_initializer)


@pytest.fixture
def fresh_database():
    admin = os.environ.get('STEERARCO_TEST_ADMIN_DSN')
    if not admin:
        pytest.fail('NOT_RUN: STEERARCO_TEST_ADMIN_DSN and real PostgreSQL18 required')
    name = 'live_setup_'+uuid4().hex[:16]
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    dsn = make_conninfo(admin, dbname=name)
    yield dsn
    # Preserve the disposable database as evidence; never reset another install.


def configuration():
    return {'tenant_id': str(uuid4()), 'principal_id': str(uuid4()),
            'issuer': 'https://explicit-test-issuer.invalid', 'subject': str(uuid4()),
            'display_name': 'Designated test operator', 'client_id': str(uuid4()),
            'client_name': 'Explicit test resource anchor', 'contact_id': str(uuid4()),
            'service_principal_id': str(uuid4()), 'quotas': {d: '100' for d in DIMENSIONS},
            'live_connectors': False}


def test_fresh_migration_install_and_repetition_preserve_durable_accounting(fresh_database, monkeypatch):
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        apply_migrations(conn, REPO/'db')
        receipts = conn.execute('SELECT name,sha256 FROM public.steerarco_migrations ORDER BY name').fetchall()
        expected = [(p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted((REPO/'db').glob('[0-9]*.sql'))]
        assert receipts == expected
    monkeypatch.setenv('STEERARCO_MODE', 'local-fixture')
    tenant = seed_fixture(fresh_database)['a']['tenant']
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        conn.execute("UPDATE steerarco.tenant_quotas SET spent=7,held=3 WHERE tenant_id=%s AND dimension='read_calls'", (tenant,))
        conn.execute("UPDATE steerarco.memberships SET entitlement=entitlement||'{\"send\":false}'::jsonb,revision=revision+1 WHERE tenant_id=%s AND principal_kind='HUMAN'", (tenant,))
        before_quotas = conn.execute('SELECT * FROM steerarco.tenant_quotas ORDER BY tenant_id,dimension').fetchall()
        before_members = conn.execute('SELECT * FROM steerarco.memberships ORDER BY tenant_id,principal_id,role').fetchall()
        apply_migrations(conn, REPO/'db')
        assert conn.execute('SELECT * FROM steerarco.tenant_quotas ORDER BY tenant_id,dimension').fetchall() == before_quotas
        assert conn.execute('SELECT * FROM steerarco.memberships ORDER BY tenant_id,principal_id,role').fetchall() == before_members
        assert conn.execute('SELECT name,sha256 FROM public.steerarco_migrations ORDER BY name').fetchall() == receipts


def test_receipt_mismatch_blocks_changed_migration_before_destructive_sql(fresh_database, tmp_path):
    migration = tmp_path/'001_probe.sql'
    migration.write_text("BEGIN;\nCREATE TABLE public.integrity_probe(value text);\nINSERT INTO public.integrity_probe VALUES('durable');\nCOMMIT;\n")
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        apply_migrations(conn, tmp_path)
        receipt = conn.execute('SELECT sha256 FROM public.steerarco_migrations WHERE name=%s', (migration.name,)).fetchone()
        migration.write_text('BEGIN;\nDROP TABLE public.integrity_probe;\nCOMMIT;\n')
        with pytest.raises(RuntimeError, match='Applied migration changed'):
            apply_migrations(conn, tmp_path)
        assert conn.execute('SELECT value FROM public.integrity_probe').fetchall() == [('durable',)]
        assert conn.execute('SELECT sha256 FROM public.steerarco_migrations WHERE name=%s', (migration.name,)).fetchone() == receipt
        # Runner releases its session lock after failure, allowing recovery.
        assert conn.execute('SELECT pg_try_advisory_lock(709438281)').fetchone()[0]
        conn.execute('SELECT pg_advisory_unlock(709438281)')


def test_failed_migration_rolls_back_schema_and_receipt_together(fresh_database, tmp_path):
    (tmp_path/'001_failure.sql').write_text('BEGIN;\nCREATE TABLE public.partial_probe(value text);\nSELECT 1/0;\nCOMMIT;\n')
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.DivisionByZero):
            apply_migrations(conn, tmp_path)
        assert conn.execute("SELECT to_regclass('public.partial_probe')").fetchone()[0] is None
        assert conn.execute('SELECT count(*) FROM public.steerarco_migrations').fetchone()[0] == 0


def test_live_reprovision_never_resets_spent_held_quota_or_operator_authority(env):
    config = configuration()
    with psycopg.connect(env['owner'], autocommit=True) as conn:
        live_initializer.provision(conn, config)
        tenant = config['tenant_id']
        conn.execute("UPDATE steerarco.tenant_quotas SET spent=7,held=3 WHERE tenant_id=%s AND dimension='write_ops'", (tenant,))
        conn.execute("UPDATE steerarco.memberships SET entitlement=entitlement||'{\"send\":false,\"docs\":false}'::jsonb,revision=revision+1,revoked_at=clock_timestamp() WHERE tenant_id=%s AND principal_id=%s", (tenant, config['principal_id']))
        conn.execute('UPDATE steerarco.tenants SET stopped=true WHERE tenant_id=%s', (tenant,))
        quotas = conn.execute('SELECT * FROM steerarco.tenant_quotas WHERE tenant_id=%s ORDER BY dimension', (tenant,)).fetchall()
        members = conn.execute('SELECT * FROM steerarco.memberships WHERE tenant_id=%s ORDER BY principal_id,role', (tenant,)).fetchall()
        clients = conn.execute('SELECT * FROM steerarco.clients WHERE tenant_id=%s', (tenant,)).fetchall()
        policy = conn.execute('SELECT * FROM steerarco.policy_versions WHERE tenant_id=%s', (tenant,)).fetchall()
        tenant_state = conn.execute('SELECT * FROM steerarco.tenants WHERE tenant_id=%s', (tenant,)).fetchall()
        widened = {**config, 'quotas': {d: '1000000' for d in DIMENSIONS}, 'live_connectors': True,
                   'client_id': str(uuid4()), 'service_principal_id': str(uuid4())}
        live_initializer.provision(conn, widened)
        assert conn.execute('SELECT * FROM steerarco.tenant_quotas WHERE tenant_id=%s ORDER BY dimension', (tenant,)).fetchall() == quotas
        assert conn.execute('SELECT * FROM steerarco.memberships WHERE tenant_id=%s ORDER BY principal_id,role', (tenant,)).fetchall() == members
        assert conn.execute('SELECT * FROM steerarco.clients WHERE tenant_id=%s', (tenant,)).fetchall() == clients
        assert conn.execute('SELECT * FROM steerarco.policy_versions WHERE tenant_id=%s', (tenant,)).fetchall() == policy
        assert conn.execute('SELECT * FROM steerarco.tenants WHERE tenant_id=%s', (tenant,)).fetchall() == tenant_state
        assert conn.execute('SELECT count(*) FROM steerarco.roots WHERE tenant_id=%s', (tenant,)).fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM steerarco.approved_domain_packages WHERE tenant_id=%s', (tenant,)).fetchone()[0] == 0
        with pytest.raises(ValueError, match='EXISTING_TENANT_REQUIRES_EXPLICIT_ADMINISTRATION'):
            live_initializer.provision(conn, {**config, 'principal_id': str(uuid4())})
        assert conn.execute('SELECT * FROM steerarco.tenant_quotas WHERE tenant_id=%s ORDER BY dimension', (tenant,)).fetchall() == quotas


def test_live_provision_refuses_fixture_and_unknown_configuration_without_effects(env):
    config = configuration()
    with psycopg.connect(env['owner'], autocommit=True) as conn:
        count = conn.execute('SELECT count(*) FROM steerarco.tenants').fetchone()[0]
        with pytest.raises(ValueError, match='FIXTURE_LIVE_DENIED'):
            live_initializer.provision(conn, {**config, 'tenant_id': fixture_ids('a')['tenant']})
        with pytest.raises(ValueError, match='INVALID_OPERATOR_CONFIGURATION'):
            live_initializer.provision(conn, {**config, 'grant_admin': True})
        assert conn.execute('SELECT count(*) FROM steerarco.tenants').fetchone()[0] == count


def test_runtime_login_provision_refuses_broad_roles_and_is_atomic(env):
    prefix = 'live_role_test_'+uuid4().hex[:12]+'_'
    with psycopg.connect(env['owner'], autocommit=True) as conn:
        login = prefix+'api'
        with conn.transaction():
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN SUPERUSER').format(sql.Identifier(login)))
            with pytest.raises(ValueError, match='UNSAFE_EXISTING_RUNTIME_ROLE'):
                live_initializer.provision_logins(conn, {'broker': 'b'*32, 'api': 'a'*32}, login_prefix=prefix)
            assert conn.execute('SELECT rolsuper FROM pg_roles WHERE rolname=%s', (login,)).fetchone()[0]
            assert conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (prefix+'broker',)).fetchone() is None
            conn.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(login)))
        live_initializer.provision_logins(conn, {'api': 'a'*32}, login_prefix=prefix)
        assert conn.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s', (login,)).fetchone() == (False,False,False,False,False)
        assert conn.execute('SELECT pg_has_role(%s,%s,%s)', (login,'steerarco_api','member')).fetchone()[0]
        conn.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(login)))
