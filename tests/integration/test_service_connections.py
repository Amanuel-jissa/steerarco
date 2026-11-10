"""Real PG18 connection authority; injected provider protocol is NOT live evidence."""
import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError
from steerarco.database import KernelError, fixture_ids
from steerarco.dispatch_permit import DispatchPermit
from steerarco.services.connections import ServiceConnections
from tests.integration.test_recovery import env, rows, sqlrun


class TestAdapter:
    __test__ = False
    def __init__(self):
        self.calls = []
    def connect(self, credential):
        self.calls.append('identity')
        return {'account': {'id': 'designated-protocol-test', 'display_name': 'Protocol test'},
                'scopes': ['repo'], 'health': 'HEALTHY', 'grant_source': 'injected_protocol'}
    def refresh(self, credential):
        self.calls.append('refresh')
        return {**credential, 'access_token': 'new-protocol-test-token'}
    def execute(self, *args):
        self.calls.append('execute')
        raise AssertionError('No provider effects are allowed without kernel admission')


def setup(env):
    tenant, human, agent = str(uuid4()), str(uuid4()), str(uuid4())
    with psycopg.connect(env['owner']) as c:
        c.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)', (tenant,))
        c.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,clock_timestamp())',
                  (tenant, Jsonb({'mode': 'injected-protocol-test', 'live_connectors': True}), 'a' * 64))
        for principal, kind, role in ((human, 'HUMAN', 'owner'), (agent, 'AGENT', 'agent')):
            c.execute('INSERT INTO steerarco.memberships VALUES(%s,%s,%s,%s,%s,1,NULL)',
                      (tenant, principal, kind, role, Jsonb({})))
    adapter = TestAdapter()
    connections = ServiceConnections(SimpleNamespace(db=env['db'], mode='live-tenant'),
                  adapter_factory=lambda service: adapter, credential_key=base64.b64encode(bytes(range(32))).decode())
    identity = {'tenant_id': tenant, 'principal_id': human, 'kind': 'HUMAN'}
    body = {'service': 'github', 'credential': {'access_token': 'FAKE-NONLIVE-PROTOCOL-TOKEN'},
            'restrictions': {'actions': ['github.issues.create'],
                'resources': {'repositories': ['designated/protocol-test']}}, 'designated_test': True}
    return connections, identity, agent, adapter, body


def create(env):
    connections, human, agent, adapter, body = setup(env)
    result = connections.mutate(human, '/connections', str(uuid4()), body)
    return connections, human, agent, adapter, body, result


def test_connection_registration_not_authority_credentials_not_projected(env):
    c, h, agent, adapter, body, result = create(env)
    encoded = json.dumps(result)
    assert body['credential']['access_token'] not in encoded
    assert 'ciphertext' not in encoded and 'credential' not in result
    assert result['task_authorization'] is False
    assert result['qualification'] == 'NOT_LIVE_QUALIFIED'
    assert rows(env, 'SELECT root_id FROM steerarco.roots WHERE tenant_id=%s', (h['tenant_id'],)) == []
    history = c.read(h, '/connections/' + result['connection_id'] + '/history')
    assert len(history['history']) == 1
    assert 'ciphertext' not in json.dumps(history)
    assert c.credentials(h, result['connection_id'], '1')['access_token'] == body['credential']['access_token']
    assert body['credential']['access_token'] not in json.dumps(rows(env,
        'SELECT ciphertext FROM steerarco.service_connection_versions WHERE tenant_id=%s', (h['tenant_id'],)))


def test_fixture_and_agent_cannot_configure_or_use_live_credentials(env):
    c, h, agent, adapter, body = setup(env)
    malicious = {**h, 'principal_id': agent, 'kind': 'AGENT'}
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        c.mutate(malicious, '/connections', str(uuid4()), body)
    fixture = fixture_ids('a')
    with pytest.raises(ContractError, match='FIXTURE_LIVE_DENIED'):
        c.mutate({'tenant_id': fixture['tenant'], 'principal_id': fixture['human'], 'kind': 'HUMAN'},
                 '/connections', str(uuid4()), body)
    assert adapter.calls == []


def test_duplicate_setup_and_changed_command_hash_durable(env):
    c, h, agent, adapter, body = setup(env); key = str(uuid4())
    first = c.mutate(h, '/connections', key, body)
    second = c.mutate(h, '/connections', key, deepcopy(body))
    assert first == second and adapter.calls == ['identity']
    changed = deepcopy(body); changed['credential']['access_token'] = 'OTHER-NONLIVE-TOKEN'
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        c.mutate(h, '/connections', key, changed)
    assert len(rows(env, 'SELECT * FROM steerarco.service_connections WHERE tenant_id=%s', (h['tenant_id'],))) == 1
    assert len(rows(env, 'SELECT * FROM steerarco.service_connection_versions WHERE tenant_id=%s', (h['tenant_id'],))) == 1


def test_wrong_tenant_hidden_and_current_restrictions_checked(env):
    c, h, agent, adapter, body, result = create(env)
    c2, other, _, _, _ = setup(env)
    with pytest.raises(KernelError, match='NOT_FOUND'):
        c2.read(other, '/connections/' + result['connection_id'])
    before = adapter.calls[:]
    with pytest.raises(ContractError, match='CONNECTION_SCOPE_DENIED'):
        c.preflight(h, result['connection_id'], 'github.issues.create', {'repository': 'other/production'}, '1')
    invocation, operation_id = object(), str(uuid4())
    # The transport capability does not replace SQL authority checks. Even an
    # injected local permit cannot authorize a human connection-only caller.
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        c.dispatch(h, result['connection_id'], 'github.issues.create', {'repository': 'designated/protocol-test'}, operation_id, '1',
                   permit=DispatchPermit(invocation, h['tenant_id'], operation_id), invocation=invocation)
    assert adapter.calls == before
    changed = c.mutate(h, '/connections/' + result['connection_id'] + '/restrict', str(uuid4()),
                       {'expected_revision': '1', 'restrictions': {'actions': ['github.issues.get'],
                         'resources': {'repositories': ['designated/protocol-test']}}})
    assert changed['revision'] == '2'
    with pytest.raises(ContractError, match='CONNECTION_VERSION_CHANGED'):
        c.preflight(h, result['connection_id'], 'github.issues.get', {'repository': 'designated/protocol-test'}, '1')


def test_revocation_blocks_forward_keeps_history_reconnect_versions(env):
    c, h, agent, adapter, body, result = create(env); path = '/connections/' + result['connection_id']
    revoked = c.mutate(h, path + '/revoke', str(uuid4()), {'expected_revision': '1'})
    assert revoked['state'] == 'REVOKED'
    with pytest.raises(ContractError, match='CONNECTION_REVOKED'):
        c.preflight(h, result['connection_id'], 'github.issues.create', {'repository': 'designated/protocol-test'})
    with pytest.raises(KernelError, match='CONNECTION_REVOKED'):
        c.credentials(h, result['connection_id'], revoked['revision'])
    reconnected = c.mutate(h, path + '/reconnect', str(uuid4()),
                  {'expected_revision': '2', 'credential': body['credential'], 'designated_test': True})
    assert reconnected['revision'] == '3' and reconnected['state'] == 'ACTIVE'
    assert len(c.read(h, path + '/history')['history']) == 3
    with pytest.raises(psycopg.Error, match='IMMUTABLE_RECORD'):
        sqlrun(env, 'UPDATE steerarco.service_connection_versions SET ciphertext=%s WHERE tenant_id=%s', ('changed', h['tenant_id']))


def test_concurrent_configuration_only_one_revision_wins(env):
    c, h, agent, adapter, body, result = create(env)
    payload = {'expected_revision': '1', 'restrictions': body['restrictions']}
    def update(_):
        try:
            return c.mutate(h, '/connections/' + result['connection_id'] + '/restrict', str(uuid4()), payload)['revision']
        except (KernelError, ContractError) as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(update, range(2)))
    assert sorted(outcomes) == ['2', 'VERSION_CHANGED']
    assert len(c.read(h, '/connections/' + result['connection_id'] + '/history')['history']) == 2


def test_owner_and_tenant_policy_revocation_rechecked_before_network(env):
    c, h, agent, adapter, body, result = create(env)
    sqlrun(env, 'UPDATE steerarco.memberships SET revoked_at=clock_timestamp() WHERE tenant_id=%s AND principal_id=%s',
           (h['tenant_id'], h['principal_id']))
    a = {**h, 'principal_id': agent, 'kind': 'AGENT'}
    with pytest.raises(KernelError, match='CONNECTION_OWNER_REVOKED'):
        c.preflight(a, result['connection_id'], 'github.issues.create', {'repository': 'designated/protocol-test'}, '1')
    assert adapter.calls == ['identity']


def test_sql_missing_resource_fields_do_not_bypass_denial(env):
    c, h, agent, adapter, body, result = create(env)
    for arguments in ({}, {'repository': None}):
        with pytest.raises(KernelError, match='CONNECTION_SCOPE_DENIED'):
            c._call(h, 'SELECT to_jsonb(steerarco.require_service_connection(%s,%s,%s,%s,%s)) AS result',
                    (h['tenant_id'], result['connection_id'], 1, 'github.issues.create', Jsonb(arguments)))


class TestGoogleAdapter(TestAdapter):
    __test__ = False
    def connect(self, credential):
        self.calls.append('identity')
        return {'account': {'id': 'designated-protocol-test', 'display_name': 'Protocol test'},
                'scopes': ['https://www.googleapis.com/auth/gmail.readonly',
                           'https://www.googleapis.com/auth/gmail.send'],
                'health': 'HEALTHY', 'grant_source': 'injected_protocol'}
    def revoke(self, credential):
        self.calls.append('revoke')
        return {'provider_revoked': True}


def setup_google(env, *, refresh=False):
    c, h, agent, adapter, body = setup(env)
    google = TestGoogleAdapter()
    c.adapter_factory = lambda service: google
    body['service'] = 'gmail'
    body['restrictions'] = {'actions': ['gmail.messages.send'],
                            'resources': {'recipients': ['designated@example.invalid']}}
    if refresh:
        body['credential']['refresh_token'] = 'FAKE-NONLIVE-REFRESH-TOKEN'
    result = c.mutate(h, '/connections', str(uuid4()), body)
    return c, h, google, result


def test_google_provider_revoke_local_first_once_and_history_retained(env):
    c, h, adapter, result = setup_google(env)
    key = str(uuid4()); path = '/connections/' + result['connection_id'] + '/revoke'
    revoked = c.mutate(h, path, key, {'expected_revision': '1'})
    assert revoked['state'] == 'REVOKED' and revoked['provider_revocation'] == 'REVOKED'
    assert revoked['revision'] == '3' and adapter.calls == ['identity', 'revoke']
    assert c.mutate(h, path, key, {'expected_revision': '1'}) == revoked
    assert adapter.calls == ['identity', 'revoke']
    assert len(c.read(h, '/connections/' + result['connection_id'] + '/history')['history']) == 3


def test_google_shared_grant_revocation_deferred_preserves_other_connection(env):
    c, h, adapter, result = setup_google(env)
    body = {'service': 'gmail', 'credential': {'access_token': 'OTHER-PROTOCOL-TOKEN'},
            'restrictions': {'actions': ['gmail.messages.send'],
                            'resources': {'recipients': ['designated@example.invalid']}}, 'designated_test': True}
    other = c.mutate(h, '/connections', str(uuid4()), body)
    revoked = c.mutate(h, '/connections/' + result['connection_id'] + '/revoke', str(uuid4()), {'expected_revision': '1'})
    assert revoked['provider_revocation'] == 'DEFERRED_SHARED_GRANT'
    assert c.read(h, '/connections/' + other['connection_id'])['state'] == 'ACTIVE'
    assert 'revoke' not in adapter.calls


def test_uncertain_token_refresh_is_durable_no_blind_replay(env):
    c, h, adapter, result = setup_google(env, refresh=True)
    def lose_response(credential):
        adapter.calls.append('refresh')
        raise RuntimeError('A transport may include a secret; do not emit this diagnostic')
    adapter.refresh = lose_response
    key = str(uuid4()); path = '/connections/' + result['connection_id'] + '/refresh'
    uncertain = c.mutate(h, path, key, {'expected_revision': '1'})
    assert uncertain['health'] == 'REFRESH_UNCERTAIN' and uncertain['revision'] == '2'
    assert c.mutate(h, path, key, {'expected_revision': '1'}) == uncertain
    assert adapter.calls == ['identity', 'refresh']
    with pytest.raises(KernelError, match='CONNECTION_UNHEALTHY'):
        c.preflight(h, result['connection_id'], 'gmail.messages.send', {'recipients': ['designated@example.invalid']}, '2')


def test_lost_api_response_recovers_configuration_without_second_change(env, monkeypatch):
    c, h, agent, adapter, body, result = create(env)
    path = '/connections/' + result['connection_id'] + '/restrict'; key = str(uuid4())
    payload = {'expected_revision': '1', 'restrictions': body['restrictions']}
    original = c.db.check_api_command
    def lost(tenant, actor, route, command_key, digest, result=None):
        if result is not None:
            raise RuntimeError('Simulated response loss after durable connection command')
        return original(tenant, actor, route, command_key, digest, result)
    monkeypatch.setattr(c.db, 'check_api_command', lost)
    with pytest.raises(RuntimeError, match='Simulated response loss'):
        c.mutate(h, path, key, payload)
    monkeypatch.setattr(c.db, 'check_api_command', original)
    recovered = c.mutate(h, path, key, payload)
    assert recovered['revision'] == '2'
    assert len(c.read(h, '/connections/' + result['connection_id'] + '/history')['history']) == 2


def test_registered_agent_cannot_obtain_stored_service_credentials(env):
    c, h, agent, adapter, body, result = create(env)
    a = {**h, 'principal_id': agent, 'kind': 'AGENT'}
    assert c.read(a, '/connections/' + result['connection_id'])['account']['id'] == 'designated-protocol-test'
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        c.credentials(a, result['connection_id'], '1')
    assert adapter.calls == ['identity']


def test_configuration_denies_unavailable_google_grants(env):
    c, h, agent, adapter, body = setup(env)
    google = TestGoogleAdapter()
    def readonly(credential):
        return {'account': {'id': 'designated-protocol-test', 'display_name': 'Protocol test'},
                'scopes': ['https://www.googleapis.com/auth/gmail.readonly'],
                'health': 'HEALTHY', 'grant_source': 'injected_protocol'}
    google.connect = readonly; c.adapter_factory = lambda service: google
    body['service'] = 'gmail'; body['restrictions'] = {
        'actions': ['gmail.messages.send'], 'resources': {'recipients': ['designated@example.invalid']}}
    with pytest.raises(ContractError, match='PROVIDER_SCOPE_INSUFFICIENT'):
        c.mutate(h, '/connections', str(uuid4()), body)
    assert c.read(h, '/connections')['connections'] == []


def test_verifier_revision_change_blocks_effect_before_credentials_preserves_admission(env, monkeypatch):
    from steerarco.connected_execution import ConnectedBroker
    from tests.integration.test_connected_execution import prepare, approve, execute
    from tests.integration.test_recovery import ledger
    app, human, agent, service, root, scope, provider, connection, broker = prepare(env)
    approve(app, human, root)
    original = app.snapshot(human, root)['operations'][0]
    monkeypatch.setattr(broker.connections, '_adapter_digest', lambda: '0' * 64)
    def no_secret(*args, **kwargs):
        raise AssertionError('Source revision must be checked before credential decryption')
    monkeypatch.setattr(broker.connections, 'credentials', no_secret)
    result = execute(app, agent, root)
    snapshot = app.snapshot(human, root)
    current = snapshot['operations'][0]
    # The changed verifier is detected before credentials or any provider request,
    # so the admitted attempt is a known no-effect outcome. (It was previously left
    # OUTCOME_UNKNOWN, holding the write forever with nothing to reconcile.)
    assert result['status'] == 'BLOCKED' and provider.effects == []
    assert current['operation_id'] == original['operation_id']
    assert current['binding_digest'] == original['binding_digest']
    assert current['state'] == 'FAILED_NO_EFFECT' and len(snapshot['attempts']) == 1
    evidence = snapshot['receipts'][0]['evidence']['verified']
    assert evidence['reason'] == 'APPROVED_ADAPTER_CONFIG_CHANGED' and evidence['primary_request_sent'] is False
    assert ledger(env, scope, 'write_ops')['held'] == 0
    assert ledger(env, scope, 'write_ops')['spent'] == 0
    assert ledger(env, scope, 'attempt_calls')['spent'] == 2
    rebuilt = ConnectedBroker(broker.db, env['store'], broker.connections)
    assert rebuilt.dispatch(service, current['operation_id'])['state'] == 'FAILED_NO_EFFECT'
    assert provider.effects == [] and len(app.snapshot(human, root)['attempts']) == 1


def test_reconciliation_rejects_changed_verifier_preserves_known_effect_and_history(env, monkeypatch):
    from tests.integration.test_connected_execution import prepare, approve, execute
    from tests.integration.test_recovery import ledger
    app, human, agent, service, root, scope, provider, connection, broker = prepare(env)
    approve(app, human, root)
    provider.break_readback = True
    assert execute(app, agent, root)['status'] == 'UNCERTAIN'
    original = app.snapshot(human, root)['operations'][0]
    original_source = broker.connections._adapter_digest()
    provider.break_readback = False
    revoked = app.services.mutate(human, '/connections/' + connection['connection_id'] + '/revoke',
                                 str(uuid4()), {'expected_revision': '1'})
    assert revoked['state'] == 'REVOKED'
    before_calls = len(provider.calls)
    monkeypatch.setattr(broker.connections, '_adapter_digest', lambda: '0' * 64)
    original_credentials = broker.connections.credentials
    def no_secret(*args, **kwargs):
        raise AssertionError('Changed verifier cannot decrypt reconciliation credentials')
    monkeypatch.setattr(broker.connections, 'credentials', no_secret)
    with pytest.raises(ContractError, match='APPROVED_ADAPTER_CONFIG_CHANGED'):
        broker.reconcile(service, original['operation_id'], str(uuid4()))
    snapshot = app.snapshot(human, root)
    assert snapshot['operations'][0]['state'] == 'OUTCOME_UNKNOWN'
    assert len(snapshot['attempts']) == len(snapshot['receipts']) == 1
    assert len(provider.effects) == 1 and len(provider.calls) == before_calls
    assert ledger(env, scope, 'write_ops')['held'] == 1 and ledger(env, scope, 'write_ops')['spent'] == 0
    # Restoring the exact approved adapter source permits a bounded historical
    # read; revocation still grants no new write or task authority.
    monkeypatch.setattr(broker.connections, '_adapter_digest', lambda: original_source)
    monkeypatch.setattr(broker.connections, 'credentials', original_credentials)
    reconciled = broker.reconcile(service, original['operation_id'], str(uuid4()))
    assert reconciled['state'] == 'SUCCEEDED' and len(provider.effects) == 1
    assert len(provider.calls) == before_calls + 1
    assert len(app.services.read(human, '/connections/' + connection['connection_id'] + '/history')['history']) == 2
    assert ledger(env, scope, 'write_ops')['held'] == 0 and ledger(env, scope, 'write_ops')['spent'] == 1
