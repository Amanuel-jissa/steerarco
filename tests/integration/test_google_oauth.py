"""Real PG18 OAuth persistence/gates; provider and Google transports are fixtures."""
import base64
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.api import Application
from steerarco.authentication import OIDCAuthentication
from steerarco.contracts import ContractError
from steerarco.database import DIMENSIONS, KernelError
from steerarco.google_oauth import GoogleConfig, GoogleOAuth, GOOGLE_ISSUER, GOOGLE_JWKS
from steerarco.services.connections import ServiceConnections
from tests.integration.test_recovery import env, rows
from tests.integration.test_service_connections import setup as service_setup

CONFIG = GoogleConfig('fixture.apps.googleusercontent.com', 'NONLIVE-CLIENT-SECRET', 'http://localhost:18020')


class GmailFixture:
    def __init__(self):
        self.calls = []

    def connect(self, credential):
        self.calls.append('identity')
        return {'account': {'id': 'designated@example.invalid', 'display_name': 'Designated fixture'},
                'scopes': ['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.compose'],
                'health': 'HEALTHY', 'grant_source': 'NONLIVE-INJECTED-PROVIDER'}


def runtime(env):
    _, human, _, _, _ = service_setup(env)
    subject = 'designated-' + str(uuid4())
    with psycopg.connect(env['owner']) as conn:
        conn.execute('INSERT INTO steerarco.oidc_identities(issuer,subject,tenant_id,principal_id,display_name) VALUES(%s,%s,%s,%s,%s)',
                     (GOOGLE_ISSUER, subject, human['tenant_id'], human['principal_id'], 'Designated fixture'))
        for dimension in DIMENSIONS:
            conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,100)',
                         (human['tenant_id'], dimension))
    auth = OIDCAuthentication(env['db'], GOOGLE_ISSUER, CONFIG.client_id, GOOGLE_JWKS)
    # RSA signature, nonce and audience validation is covered independently.
    # This local protocol seam uses no real identity-provider credential.
    auth.verify = lambda token, **_: {'issuer': GOOGLE_ISSUER, 'subject': subject, 'expires': 4102444800}
    app = Application(env['db'], env['store'], None, 'fixture-challenge', mode='live-tenant', authentication=auth)
    adapter = GmailFixture()
    app._services = ServiceConnections(app, adapter_factory=lambda _: adapter,
        credential_key=base64.b64encode(bytes(range(32))).decode())
    calls = []
    def transport(url, data):
        calls.append(url)
        return {'access_token': 'NONLIVE-ACCESS-TOKEN', 'refresh_token': 'NONLIVE-REFRESH-TOKEN', 'token_type': 'Bearer'}
    oauth = GoogleOAuth(app, CONFIG, transport=transport)
    app._google = oauth
    _, session = app.oidc_login({'token': 'NONLIVE-IDENTITY'})
    identity = app.authenticate({'Cookie': 'steerarco_session=' + session})
    payload = {'service': 'gmail', 'restrictions': {'actions': ['gmail.drafts.create'],
               'resources': {'accounts': ['designated@example.invalid'], 'recipients': ['designated@example.invalid']}},
               'designated_test': True}
    return app, oauth, identity, adapter, calls, payload


def pending(oauth, identity, payload):
    body, cookie = oauth.connection_start(identity, str(uuid4()), payload, CONFIG.public_url)
    state = parse_qs(urlsplit(body['authorization_url']).query)['state'][0]
    return 'state=' + state + '&code=NONLIVE-AUTHORIZATION-CODE', cookie.split(';', 1)[0]


def quotas(env, identity):
    return rows(env, 'SELECT dimension,approved,spent,held FROM steerarco.tenant_quotas WHERE tenant_id=%s ORDER BY dimension',
                (identity['tenant_id'],))


def test_browser_consent_persists_encrypted_connection_once_without_authority_or_budget_reset(env):
    app, oauth, identity, adapter, calls, payload = runtime(env)
    before = quotas(env, identity)
    query, cookie = pending(oauth, identity, payload)
    assert oauth.callback(query, cookie) == ('/?google=connected', None)
    with pytest.raises(ContractError, match='GOOGLE_FLOW_INVALID'):
        oauth.callback(query, cookie)
    records = app.services.read(identity, '/connections')['connections']
    assert len(records) == len(calls) == 1 and adapter.calls == ['identity']
    record = records[0]
    assert record['owner_id'] == identity['principal_id'] and record['account']['id'] == 'designated@example.invalid'
    assert record['restrictions']['actions'] == ['gmail.drafts.create'] and record['task_authorization'] is False
    assert app.services.credentials(identity, record['connection_id'], '1')['access_token'] == 'NONLIVE-ACCESS-TOKEN'
    ciphertext = rows(env, 'SELECT ciphertext FROM steerarco.service_connection_versions WHERE tenant_id=%s', (identity['tenant_id'],))
    assert 'NONLIVE-ACCESS-TOKEN' not in str(ciphertext) and 'NONLIVE-CLIENT-SECRET' not in str(ciphertext)
    assert app.db.read_index(identity['tenant_id'], identity['principal_id'], 'roots') == []
    assert rows(env, 'SELECT operation_id FROM steerarco.operations WHERE tenant_id=%s', (identity['tenant_id'],)) == []
    assert quotas(env, identity) == before


def test_owner_revoked_while_awaiting_consent_blocks_exchange_and_persistence(env):
    app, oauth, identity, adapter, calls, payload = runtime(env)
    query, cookie = pending(oauth, identity, payload)
    with psycopg.connect(env['owner']) as conn:
        conn.execute('UPDATE steerarco.memberships SET revoked_at=clock_timestamp() WHERE tenant_id=%s AND principal_id=%s',
                     (identity['tenant_id'], identity['principal_id']))
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        oauth.callback(query, cookie)
    assert calls == adapter.calls == []
    assert rows(env, 'SELECT connection_id FROM steerarco.service_connections WHERE tenant_id=%s', (identity['tenant_id'],)) == []


def test_policy_denial_during_exchange_blocks_connection_and_preserves_quotas(env):
    app, oauth, identity, adapter, calls, payload = runtime(env)
    query, cookie = pending(oauth, identity, payload)
    before = quotas(env, identity)
    original = oauth.transport
    def transport(url, data):
        value = original(url, data)
        with psycopg.connect(env['owner']) as conn:
            conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,2,%s,%s,clock_timestamp())',
                         (identity['tenant_id'], Jsonb({'live_connectors': False}), 'b' * 64))
            conn.execute('UPDATE steerarco.tenants SET policy_epoch=2 WHERE tenant_id=%s', (identity['tenant_id'],))
        return value
    oauth.transport = transport
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        oauth.callback(query, cookie)
    assert len(calls) == 1 and adapter.calls == [] and quotas(env, identity) == before
    assert rows(env, 'SELECT connection_id FROM steerarco.service_connections WHERE tenant_id=%s', (identity['tenant_id'],)) == []


def test_changed_connection_revision_during_consent_requires_new_flow(env):
    app, oauth, identity, adapter, calls, payload = runtime(env)
    query, cookie = pending(oauth, identity, payload)
    oauth.callback(query, cookie)
    first = app.services.read(identity, '/connections')['connections'][0]
    reconnect = {**payload, 'connection_id': first['connection_id'], 'expected_revision': first['revision']}
    query, cookie = pending(oauth, identity, reconnect)
    reduced = deepcopy(payload['restrictions'])
    app.services.mutate(identity, '/connections/' + first['connection_id'] + '/restrict', str(uuid4()),
                        {'expected_revision': first['revision'], 'restrictions': reduced})
    with pytest.raises(ContractError, match='VERSION_CHANGED'):
        oauth.callback(query, cookie)
    current = app.services.read(identity, '/connections')['connections'][0]
    assert current['revision'] == '2' and adapter.calls == ['identity']
    assert len(rows(env, 'SELECT * FROM steerarco.service_connection_versions WHERE tenant_id=%s', (identity['tenant_id'],))) == 2
