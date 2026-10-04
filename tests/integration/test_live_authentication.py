from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.api import Application
from steerarco.authentication import OIDCAuthentication
from steerarco.contracts import ContractError
from steerarco.database import fixture_ids
from tests.integration.test_recovery import env


def live_identity(env):
    tenant, human, subject = str(uuid4()), str(uuid4()), str(uuid4())
    with psycopg.connect(env['owner']) as conn:
        conn.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)', (tenant,))
        conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,clock_timestamp())',
                     (tenant, Jsonb({'mode': 'live-tenant', 'live_connectors': False}), 'a'*64))
        conn.execute("INSERT INTO steerarco.memberships VALUES(%s,%s,'HUMAN','owner',%s,1,NULL)",
                     (tenant, human, Jsonb({'fixture_only': False})))
        conn.execute('INSERT INTO steerarco.oidc_identities(issuer,subject,tenant_id,principal_id,display_name) VALUES(%s,%s,%s,%s,%s)',
                     ('https://test-issuer.invalid', subject, tenant, human, 'Explicit test operator'))
    auth = OIDCAuthentication(env['db'], 'https://test-issuer.invalid', 'steerarco', 'https://test-issuer.invalid/keys')
    # Protocol tests inject the verified claims; cryptographic verification has
    # separate real-RSA unit coverage. No live identity provider is claimed.
    auth.verify = lambda token: {'issuer': auth.issuer, 'subject': token,
                                'expires': datetime.now(timezone.utc).timestamp()+600}
    return auth, subject, tenant, human


def test_live_session_maps_trusted_subject_and_rechecks_revocation(env):
    auth, subject, tenant, human = live_identity(env)
    app = Application(env['db'], env['store'], None, 'test-secret', mode='live-tenant', authentication=auth)
    result, session = app.oidc_login({'token': subject})
    assert result['identity']['tenant_id'] == tenant
    assert result['identity']['principal_id'] == human and result['identity']['kind'] == 'HUMAN'
    assert subject not in str(result) and 'token' not in result
    assert app.authenticate({'Cookie': 'steerarco_session='+session})['principal_id'] == human
    with psycopg.connect(env['owner']) as conn:
        conn.execute('UPDATE steerarco.memberships SET revoked_at=clock_timestamp() WHERE tenant_id=%s AND principal_id=%s', (tenant, human))
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        app.authenticate({'Cookie': 'steerarco_session='+session})


def test_unprovisioned_subject_and_fixture_binding_cannot_login_live(env):
    auth, subject, _, _ = live_identity(env)
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        auth.authenticate('unprovisioned-'+str(uuid4()))
    fixture = fixture_ids('a'); fixture_subject = str(uuid4())
    with psycopg.connect(env['owner']) as conn:
        conn.execute('INSERT INTO steerarco.oidc_identities(issuer,subject,tenant_id,principal_id,display_name) VALUES(%s,%s,%s,%s,%s)',
                     (auth.issuer, fixture_subject, fixture['tenant'], fixture['human'], 'Fixture cannot be live'))
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        auth.authenticate(fixture_subject)
    assert auth.authenticate(subject)['kind'] == 'HUMAN'


def test_fixture_binding_is_denied_after_fixture_flag_removed(env):
    auth, subject, _, _ = live_identity(env)
    fixture = fixture_ids('b'); fixture_subject = str(uuid4())
    with psycopg.connect(env['owner']) as conn:
        conn.execute("UPDATE steerarco.memberships SET entitlement=entitlement-'fixture_only' WHERE tenant_id=%s AND principal_id=%s",
                     (fixture['tenant'], fixture['human']))
        conn.execute('INSERT INTO steerarco.oidc_identities(issuer,subject,tenant_id,principal_id,display_name) VALUES(%s,%s,%s,%s,%s)',
                     (auth.issuer, fixture_subject, fixture['tenant'], fixture['human'], 'Still a fixture'))
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        auth.authenticate(fixture_subject)
    with psycopg.connect(env['api']) as conn:
        with pytest.raises(psycopg.errors.RaiseException, match='UNAUTHENTICATED'):
            conn.execute('SELECT steerarco.resolve_oidc_identity(%s,%s)', (auth.issuer, fixture_subject))
    assert auth.authenticate(subject)['kind'] == 'HUMAN'


def test_live_fixture_routes_and_bootstrap_block_without_effects(env):
    auth, subject, _, _ = live_identity(env)
    app = Application(env['db'], env['store'], 'irrelevant-bootstrap', 'test-secret', mode='live-tenant', authentication=auth)
    identity = auth.authenticate(subject)
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        app.login({'operator_key': 'irrelevant-bootstrap', 'tenant': 'a'})
    with pytest.raises(ContractError, match='NOT_FOUND'):
        app.read(identity, '/local/catalog')
    with pytest.raises(ContractError, match='UNSUPPORTED_TASK'):
        app.mutate(identity, '/tasks/drafts', 'test-key', {})
    assert app.db.read_index(identity['tenant_id'], identity['principal_id'], 'roots') == []
