#!/usr/bin/env python3
"""Apply compatible migrations and provision an explicit non-fixture tenant.

Run as a trusted database administrator. Secret DSNs and optional role passwords
come from protected environment configuration, never command arguments or output.
"""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from steerarco.contracts import strict_loads, semantic_digest, uint63
from steerarco.database import DIMENSIONS, fixture_ids
from steerarco.migrations import apply_migrations

ROOT = Path(__file__).resolve().parents[1]


def provision_logins(conn, credentials, *, login_prefix='live_'):
    if not isinstance(credentials, dict):
        raise ValueError('INVALID_ROLE_CREDENTIAL')
    with conn.transaction():
        for role, password in credentials.items():
            if role not in ('api', 'broker', 'worker', 'writer', 'recovery', 'janitor') or not isinstance(password, str) or len(password) < 32:
                raise ValueError('INVALID_ROLE_CREDENTIAL')
            login = login_prefix+role
            existing = conn.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,rolcanlogin FROM pg_roles WHERE rolname=%s', (login,)).fetchone()
            memberships = conn.execute('SELECT r.rolname FROM pg_auth_members a JOIN pg_roles r ON r.oid=a.roleid JOIN pg_roles m ON m.oid=a.member WHERE m.rolname=%s', (login,)).fetchall()
            if existing and (any(existing[:5]) or not existing[5] or any(row[0] != 'steerarco_'+role for row in memberships)):
                raise ValueError('UNSAFE_EXISTING_RUNTIME_ROLE')
            if not existing:
                conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(login)))
            conn.execute(sql.SQL('ALTER ROLE {} INHERIT PASSWORD {}').format(sql.Identifier(login), sql.Literal(password)))
            conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier('steerarco_'+role), sql.Identifier(login)))


def provision(conn, config):
    expected = {'tenant_id', 'principal_id', 'issuer', 'subject', 'display_name',
                'client_id', 'client_name', 'contact_id', 'service_principal_id', 'quotas', 'live_connectors'}
    if set(config) != expected or type(config['live_connectors']) is not bool:
        raise ValueError('INVALID_OPERATOR_CONFIGURATION')
    for field in ('tenant_id', 'principal_id', 'client_id', 'contact_id', 'service_principal_id'):
        if str(UUID(config[field])) != config[field]:raise ValueError('INVALID_OPERATOR_CONFIGURATION')
    if config['tenant_id'] in {fixture_ids(name)['tenant'] for name in ('a', 'b')}:
        raise ValueError('FIXTURE_LIVE_DENIED')
    issuer = urlsplit(config['issuer'])
    if issuer.scheme != 'https' or not issuer.hostname or issuer.username or issuer.password or issuer.query or issuer.fragment:
        raise ValueError('OIDC_HTTPS_CONFIGURATION_REQUIRED')
    for field, limit in (('subject', 512), ('display_name', 128), ('client_name', 128)):
        if not isinstance(config[field], str) or not 1 <= len(config[field]) <= limit:
            raise ValueError('INVALID_OPERATOR_CONFIGURATION')
    if set(config['quotas']) != set(DIMENSIONS):raise ValueError('INVALID_OPERATOR_CONFIGURATION')
    for cap in config['quotas'].values():uint63(cap)
    t, actor = config['tenant_id'], config['principal_id']
    # Repetition never modifies an existing tenant's roles, scope or ceilings.
    if conn.execute('SELECT 1 FROM steerarco.tenants WHERE tenant_id=%s', (t,)).fetchone():
        binding = conn.execute('SELECT tenant_id,principal_id FROM steerarco.oidc_identities WHERE issuer=%s AND subject=%s',
                               (config['issuer'], config['subject'])).fetchone()
        if not binding or str(binding[0]) != t or str(binding[1]) != actor:
            raise ValueError('EXISTING_TENANT_REQUIRES_EXPLICIT_ADMINISTRATION')
        print('Existing tenant retained; no authorities or budgets changed.')
        return
    policy = {'mode': 'live-tenant', 'live_connectors': config['live_connectors'], 'send': True, 'docs': True}
    entitlement = {'fixture_only': False, 'client_ids': [config['client_id']], 'send': True, 'docs': True}
    with conn.transaction():
        conn.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)', (t,))
        conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,clock_timestamp())',
                     (t, Jsonb(policy), semantic_digest('policy', policy)))
        conn.execute("INSERT INTO steerarco.memberships VALUES(%s,%s,'HUMAN','owner',%s,1,NULL)", (t, actor, Jsonb(entitlement)))
        conn.execute("INSERT INTO steerarco.memberships VALUES(%s,%s,'SERVICE','service',%s,1,NULL)",
                     (t, config['service_principal_id'], Jsonb(entitlement)))
        for dimension, cap in config['quotas'].items():
            conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,%s)', (t, dimension, uint63(cap)))
        conn.execute('INSERT INTO steerarco.clients VALUES(%s,%s,%s,1)', (t, config['client_id'], config['client_name']))
        # Internal scope anchor only; no mail destination is invented or authorized.
        conn.execute("INSERT INTO steerarco.contacts VALUES(%s,%s,%s,'',1)", (t, config['client_id'], config['contact_id']))
        conn.execute('INSERT INTO steerarco.oidc_identities(issuer,subject,tenant_id,principal_id,display_name) VALUES(%s,%s,%s,%s,%s)',
                     (config['issuer'], config['subject'], t, actor, config['display_name']))
    print('Non-fixture tenant/operator/SERVICE identity provisioned; no tasks, packages or provider effects authorized.')


def require_matching_installation(conn, config):
    """A standalone restart cannot silently provision a second tenant."""
    if (not isinstance(config, dict) or not isinstance(config.get('tenant_id'), str)):
        raise ValueError('INVALID_OPERATOR_CONFIGURATION')
    UUID(config['tenant_id'])
    existing, matching = conn.execute(
        'SELECT EXISTS(SELECT FROM steerarco.tenants), '
        'EXISTS(SELECT FROM steerarco.tenants WHERE tenant_id=%s)',
        (config['tenant_id'],)).fetchone()
    if existing and not matching:
        raise ValueError('EXISTING_INSTALLATION_CONFIG_MISMATCH_USE_LIVE_RECOVERY')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--operator-config', type=Path, help='Explicit non-secret tenant/identity/quota JSON')
    args = parser.parse_args()
    if os.environ.get('STEERARCO_MODE') != 'live-tenant':raise SystemExit('live-tenant mode required')
    with psycopg.connect(os.environ['STEERARCO_ADMIN_DATABASE_URL'], autocommit=True) as conn:
        apply_migrations(conn, ROOT/'db')
        config = strict_loads(args.operator_config.read_bytes()) if args.operator_config else None
        if config is not None:
            require_matching_installation(conn, config)
        provision_logins(conn, json.loads(os.environ.get('STEERARCO_INIT_CREDENTIALS_JSON', '{}')))
        if args.operator_config:
            provision(conn, config)


if __name__ == '__main__':main()
