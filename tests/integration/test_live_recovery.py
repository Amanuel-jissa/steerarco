"""Real PostgreSQL recovery tests; providers are fixtures, never live qualification."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from steerarco.migrations import apply_migrations
from tests.integration.test_live_setup import configuration, fresh_database, live_initializer

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('recovery_pg', ROOT/'scripts/live-recover.py')
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class PostgreSQLFixture(recovery.LocalDatabase):
    def __init__(self, dsn):
        self.dsn = dsn
    def query(self, statement):
        text = statement if isinstance(statement, str) else statement.as_string()
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            cursor = conn.execute(text, prepare=False)
            if text.lstrip().startswith('SELECT jsonb_build_object'):
                return json.dumps(cursor.fetchone()[0]).encode()
            return b''


@pytest.fixture
def installed(fresh_database):
    config = configuration()
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        apply_migrations(conn, ROOT/'db')
        live_initializer.provision(conn, config)
        conn.execute('UPDATE steerarco.tenant_quotas SET spent=7,held=3 WHERE tenant_id=%s',
                     (config['tenant_id'],))
    return PostgreSQLFixture(fresh_database), config


def test_new_verified_login_alias_preserves_existing_authority_and_accounting(installed):
    database, config = installed
    before = database.snapshot()
    supplied = {**configuration(), 'issuer': recovery.GOOGLE['ISSUER'], 'subject': 'fixture-new-verified-subject'}
    restored = recovery.recovery_config(before, supplied)
    binding = {key: restored[key] for key in ('issuer', 'subject', 'tenant_id', 'principal_id', 'display_name')}
    database.assert_unchanged(before, binding)
    after = database.snapshot()
    assert {k:v for k,v in before.items() if k not in ('bindings', '_fingerprint')} == {k:v for k,v in after.items() if k not in ('bindings', '_fingerprint')}
    assert len(after['bindings']) == len(before['bindings']) + 1
    assert all(row in after['bindings'] for row in before['bindings'])
    assert recovery.matching_binding(after, restored)
    with psycopg.connect(database.dsn, autocommit=True) as conn:
        assert conn.execute('SELECT steerarco.resolve_oidc_identity(%s,%s)',
            (binding['issuer'], binding['subject'])).fetchone()[0]['principal_id'] == config['principal_id']
        with pytest.raises(psycopg.Error, match='IMMUTABLE_RECORD'):
            conn.execute('UPDATE steerarco.oidc_identities SET display_name=%s WHERE issuer=%s',
                         ('overwrite-attempt', config['issuer']))


def test_concurrent_newer_budget_change_blocks_login_alias_without_reset(installed):
    database, config = installed
    before = database.snapshot()
    with psycopg.connect(database.dsn, autocommit=True) as conn:
        conn.execute("UPDATE steerarco.tenant_quotas SET spent=8 WHERE tenant_id=%s AND dimension='read_calls'",
                     (config['tenant_id'],))
    binding = {'issuer': recovery.GOOGLE['ISSUER'], 'subject': 'fixture-racing-subject',
               'tenant_id': config['tenant_id'], 'principal_id': config['principal_id'], 'display_name': 'Fixture'}
    with pytest.raises(psycopg.Error, match='RECOVERY_STATE_CHANGED'):
        database.assert_unchanged(before, binding)
    after = database.snapshot()
    assert after['bindings'] == before['bindings']
    assert next(q for q in after['quotas'] if q['dimension'] == 'read_calls')['spent'] == 8
    assert all(q['held'] == 3 for q in after['quotas'])


def test_repeated_recovery_readback_keeps_all_durable_rows(installed):
    database, _ = installed
    before = database.snapshot()
    database.assert_unchanged(before)
    database.assert_unchanged(before)
    assert database.snapshot() == before


def test_restart_guard_prevents_accidental_second_tenant_before_role_rotation(installed):
    database, config = installed
    before = database.snapshot()
    with psycopg.connect(database.dsn, autocommit=True) as conn:
        live_initializer.require_matching_installation(conn, config)
        with pytest.raises(ValueError, match='EXISTING_INSTALLATION_CONFIG_MISMATCH'):
            live_initializer.require_matching_installation(conn, configuration())
    assert database.snapshot() == before


def test_quoted_subject_is_data_and_cannot_modify_other_records(installed):
    database, config = installed
    before = database.snapshot()
    subject = "fixture'; DELETE FROM steerarco.tenants; -- $recovery$"
    binding = {'issuer': recovery.GOOGLE['ISSUER'], 'subject': subject,
               'tenant_id': config['tenant_id'], 'principal_id': config['principal_id'], 'display_name': 'Fixture'}
    database.assert_unchanged(before, binding)
    after = database.snapshot()
    assert any(b['subject'] == subject for b in after['bindings'])
    assert {k:v for k,v in after.items() if k not in ('bindings', '_fingerprint')} == {k:v for k,v in before.items() if k not in ('bindings', '_fingerprint')}
