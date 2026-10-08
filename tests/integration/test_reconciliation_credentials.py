"""Real PG18 accounting with bounded fixture Gmail/OAuth transports; not live tests."""
from copy import deepcopy
from uuid import uuid4
from urllib.parse import parse_qs, urlsplit

import pytest

from steerarco.contracts import ContractError, canonical
from tests.integration.test_recovery import env, ledger, rows
from tests.integration.test_connected_execution import prepare, approve, execute
from tests.unit.test_service_adapters import response

OLD = {'access_token': 'secret-provider-token', 'client_id': 'fixture-client',
       'client_secret': 'fixture-secret', 'refresh_token': 'fixture-refresh-grant'}
NEW = {**OLD, 'access_token': 'renewed-fixture-token'}


def uncertain_draft(env):
    values = prepare(env, service_name='gmail', gmail_action='gmail.drafts.create',
                     connection_credential=deepcopy(OLD))
    app, human, agent, service, root, scope, provider, connection, broker = values
    adapter = broker.connections.adapter('gmail')
    original_transport = adapter.transport
    requests = []

    def transport(method, url, headers, body, timeout, max_bytes):
        path = urlsplit(url).path
        requests.append((method, path, headers['Authorization']))
        if path == '/token' and method == 'POST':
            form = parse_qs(body.decode())
            assert form['grant_type'] == ['refresh_token']
            assert form['refresh_token'] == [OLD['refresh_token']]
            return response({'access_token': NEW['access_token']})
        if '/drafts/' in path and method == 'GET':
            if headers['Authorization'] == 'Bearer ' + OLD['access_token']:
                return response(status=401)
        normalized = {**headers, 'Authorization': 'Bearer secret-provider-token'}
        return original_transport(method, url, normalized, body, timeout, max_bytes)

    adapter.transport = transport
    approve(app, human, root)
    assert execute(app, agent, root)['status'] == 'UNCERTAIN'
    operation = app.snapshot(human, root)['operations'][0]
    assert operation['state'] == 'OUTCOME_UNKNOWN' and len(provider.effects) == 1
    assert ledger(env, scope, 'write_ops')['held'] == 1
    return values, operation, requests


def renew(app, human, connection):
    return app.services.mutate(
        human, '/connections/' + connection['connection_id'] + '/refresh',
        str(uuid4()), {'expected_revision': connection['revision']})


@pytest.mark.parametrize('cancelled', [False, True])
def test_same_grant_refresh_resolves_retained_draft_and_preserves_cancellation(env, cancelled):
    values, operation, requests = uncertain_draft(env)
    app, human, agent, service, root, scope, provider, connection, broker = values
    history = rows(env, """SELECT metadata,ciphertext FROM steerarco.service_connection_versions
                          WHERE tenant_id=%s AND connection_id=%s AND revision=1""",
                   (human['tenant_id'], connection['connection_id']))
    frozen = canonical({
        'manifest': operation['manifest'], 'binding': operation['binding'],
        'binding_digest': operation['binding_digest'],
        'approvals': app.snapshot(human, root)['approvals']})
    key = str(uuid4())
    assert broker.reconcile(service, operation['operation_id'], key)['state'] == 'OUTCOME_UNKNOWN'
    read_count = len(requests)
    assert broker.reconcile(service, operation['operation_id'], key)['state'] == 'OUTCOME_UNKNOWN'
    assert len(requests) == read_count
    refreshed = renew(app, human, connection)
    assert refreshed['revision'] == '3' and refreshed['health'] == 'HEALTHY'
    if cancelled:
        app.invoke(human, 'cancel', str(uuid4()), {'root_id': root})
    before = app.snapshot(human, root)
    budgets = {value['scope_id']: ledger(env, value['scope_id'], 'read_calls')['spent']
               for value in before['budgets']}
    observed = broker.reconcile(service, operation['operation_id'], str(uuid4()))
    after = app.snapshot(human, root)
    assert observed['state'] == 'SUCCEEDED'
    assert len(provider.effects) == 1 and len(after['attempts']) == 1
    assert canonical({
        'manifest': observed['manifest'], 'binding': observed['binding'],
        'binding_digest': observed['binding_digest'],
        'approvals': after['approvals']}) == frozen
    assert observed['manifest']['connection_revision'] == '1'
    assert rows(env, """SELECT metadata,ciphertext FROM steerarco.service_connection_versions
                       WHERE tenant_id=%s AND connection_id=%s AND revision=1""",
                (human['tenant_id'], connection['connection_id'])) == history
    receipt = next(value for value in after['receipts'] if value['kind'] == 'ACCEPTED')
    verified = receipt['evidence']['verified']
    assert verified['credential_revision_used'] == '3'
    assert verified['historical_connection_revision'] == '1'
    assert verified['content_verified'] and verified['reconciliation']
    for ancestor, spent in budgets.items():
        assert ledger(env, ancestor, 'read_calls')['spent'] == spent + 1
        assert ledger(env, ancestor, 'write_ops')['spent'] == 1
        assert ledger(env, ancestor, 'write_ops')['held'] == 0
        assert ledger(env, ancestor, 'send_ops')['spent'] == 0
    assert requests[-1][2] == 'Bearer ' + NEW['access_token']
    assert sum(method == 'POST' and path.endswith('/drafts')
               for method, path, _ in requests) == 1
    assert after['roots'][0]['outcome'] == ('CANCELLED' if cancelled else 'SUCCEEDED')
    with pytest.raises(ContractError, match='RECONCILIATION_DENIED'):
        broker.reconcile(service, operation['operation_id'], str(uuid4()))
    assert len(provider.effects) == 1


def test_reconnected_different_grant_cannot_settle_original_operation(env):
    values, operation, requests = uncertain_draft(env)
    app, human, agent, service, root, scope, provider, connection, broker = values
    changed = {**NEW, 'refresh_token': 'different-fixture-grant'}
    app.services.mutate(
        human, '/connections/' + connection['connection_id'] + '/reconnect',
        str(uuid4()), {'expected_revision': '1', 'credential': changed,
                      'designated_test': True})
    result = broker.reconcile(service, operation['operation_id'], str(uuid4()))
    assert result['state'] == 'OUTCOME_UNKNOWN' and len(provider.effects) == 1
    assert requests[-1][2] == 'Bearer ' + OLD['access_token']
    assert ledger(env, scope, 'write_ops')['spent'] == 0
    assert ledger(env, scope, 'write_ops')['held'] == 1


def test_revoked_connection_cannot_supply_newer_token_to_expired_historical_grant(env):
    values, operation, requests = uncertain_draft(env)
    app, human, agent, service, root, scope, provider, connection, broker = values
    current = renew(app, human, connection)
    app.services.mutate(
        human, '/connections/' + connection['connection_id'] + '/revoke',
        str(uuid4()), {'expected_revision': current['revision']})
    result = broker.reconcile(service, operation['operation_id'], str(uuid4()))
    assert result['state'] == 'OUTCOME_UNKNOWN' and len(provider.effects) == 1
    assert requests[-1][2] == 'Bearer ' + OLD['access_token']
    assert ledger(env, scope, 'write_ops')['held'] == 1


def test_current_recipient_restriction_prevents_borrowing_renewed_token(env):
    values, operation, requests = uncertain_draft(env)
    app, human, agent, service, root, scope, provider, connection, broker = values
    current = renew(app, human, connection)
    narrower = deepcopy(current['restrictions'])
    narrower['resources']['recipients'] = ['other@example.test']
    app.services.mutate(
        human, '/connections/' + connection['connection_id'] + '/restrict',
        str(uuid4()), {'expected_revision': current['revision'], 'restrictions': narrower})
    result = broker.reconcile(service, operation['operation_id'], str(uuid4()))
    assert result['state'] == 'OUTCOME_UNKNOWN' and len(provider.effects) == 1
    assert requests[-1][2] == 'Bearer ' + OLD['access_token']
    assert ledger(env, scope, 'write_ops')['held'] == 1
