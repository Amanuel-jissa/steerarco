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
IN_MEMORY = 'in-memory-renewed-token'


def uncertain_draft(env):
    """A draft whose readback failed during dispatch, so its outcome is UNKNOWN.

    Google's token endpoint is modelled for both paths: the broker's in-memory
    renewal (no Authorization header) and the operator's Refresh health route.
    `control['renewal']` decides whether Google grants in-memory renewal.
    """
    values = prepare(env, service_name='gmail', gmail_action='gmail.drafts.create',
                     connection_credential=deepcopy(OLD))
    app, human, agent, service, root, scope, provider, connection, broker = values
    adapter = broker.connections.adapter('gmail')
    original_transport = adapter.transport
    requests = []
    control = {'renewal': 'granted', 'readback': 'broken'}

    def transport(method, url, headers, body, timeout, max_bytes):
        path = urlsplit(url).path
        authorization = headers.get('Authorization')
        requests.append((method, path, authorization))
        if path == '/token' and method == 'POST':
            form = parse_qs(body.decode())
            assert form['grant_type'] == ['refresh_token']
            assert form['refresh_token'] == [OLD['refresh_token']]
            if authorization is None:  # The broker's in-memory renewal.
                if control['renewal'] != 'granted':
                    return response({'error': 'invalid_grant'}, status=400)
                return response({'access_token': IN_MEMORY, 'expires_in': 3599, 'token_type': 'Bearer'})
            return response({'access_token': NEW['access_token']})  # Operator Refresh health.
        if '/drafts/' in path and method == 'GET':
            if control['readback'] == 'broken' or authorization == 'Bearer ' + OLD['access_token']:
                return response(status=401)
        normalized = {**headers, 'Authorization': 'Bearer secret-provider-token'}
        return original_transport(method, url, normalized, body, timeout, max_bytes)

    adapter.transport = transport
    approve(app, human, root)
    assert execute(app, agent, root)['status'] == 'UNCERTAIN'
    operation = app.snapshot(human, root)['operations'][0]
    assert operation['state'] == 'OUTCOME_UNKNOWN' and len(provider.effects) == 1
    assert ledger(env, scope, 'write_ops')['held'] == 1
    # The draft write itself used the renewed token, never the stored one.
    write = next(value for value in requests if value[0] == 'POST' and value[1].endswith('/drafts'))
    assert write[2] == 'Bearer ' + IN_MEMORY
    # Reconciliation below starts from a fresh process view: Google now refuses
    # in-memory renewal unless a test grants it, and readback works again.
    broker.connections._renewals.clear()
    control.update(renewal='refused', readback='working')
    return values, operation, requests, control


def renew(app, human, connection):
    return app.services.mutate(
        human, '/connections/' + connection['connection_id'] + '/refresh',
        str(uuid4()), {'expected_revision': connection['revision']})


@pytest.mark.parametrize('cancelled', [False, True])
def test_same_grant_refresh_resolves_retained_draft_and_preserves_cancellation(env, cancelled):
    values, operation, requests, control = uncertain_draft(env)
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
    values, operation, requests, control = uncertain_draft(env)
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
    values, operation, requests, control = uncertain_draft(env)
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
    values, operation, requests, control = uncertain_draft(env)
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


def test_in_memory_renewal_settles_retained_draft_without_a_new_revision(env):
    values, operation, requests, control = uncertain_draft(env)
    app, human, agent, service, root, scope, provider, connection, broker = values
    control['renewal'] = 'granted'
    versions = rows(env, """SELECT revision FROM steerarco.service_connection_versions
                           WHERE tenant_id=%s AND connection_id=%s ORDER BY revision""",
                    (human['tenant_id'], connection['connection_id']))
    observed = broker.reconcile(service, operation['operation_id'], str(uuid4()))
    assert observed['state'] == 'SUCCEEDED' and len(provider.effects) == 1
    receipt = next(value for value in app.snapshot(human, root)['receipts'] if value['kind'] == 'ACCEPTED')
    verified = receipt['evidence']['verified']
    assert verified['access_renewed'] is True and verified['credential_revision_used'] == '1'
    assert requests[-1][2] == 'Bearer ' + IN_MEMORY
    # Renewal changed nothing durable about the connection.
    assert rows(env, """SELECT revision FROM steerarco.service_connection_versions
                       WHERE tenant_id=%s AND connection_id=%s ORDER BY revision""",
                (human['tenant_id'], connection['connection_id'])) == versions
    assert app.services.read(human, '/connections/' + connection['connection_id'])['revision'] == '1'
    assert ledger(env, scope, 'write_ops')['spent'] == 1 and ledger(env, scope, 'write_ops')['held'] == 0
    for secret in (IN_MEMORY, OLD['refresh_token'], OLD['client_secret']):
        assert secret not in str(receipt['evidence'])


def test_reconnected_grant_still_settles_with_its_own_renewed_historical_grant(env):
    """Reconnection with a different grant cannot lend its token, but the
    original grant renewing itself is the same grant that made the write."""
    values, operation, requests, control = uncertain_draft(env)
    app, human, agent, service, root, scope, provider, connection, broker = values
    app.services.mutate(
        human, '/connections/' + connection['connection_id'] + '/reconnect',
        str(uuid4()), {'expected_revision': '1', 'credential': {**NEW, 'refresh_token': 'different-fixture-grant'},
                      'designated_test': True})
    control['renewal'] = 'granted'
    result = broker.reconcile(service, operation['operation_id'], str(uuid4()))
    assert result['state'] == 'SUCCEEDED' and len(provider.effects) == 1
    assert requests[-1][2] == 'Bearer ' + IN_MEMORY


def test_dispatch_renews_google_access_once_per_grant_and_never_changes_the_revision(env):
    values = prepare(env, service_name='gmail', gmail_action='gmail.drafts.create',
                     connection_credential=deepcopy(OLD))
    app, human, agent, service, root, scope, provider, connection, broker = values
    adapter = broker.connections.adapter('gmail')
    original_transport = adapter.transport
    calls = []

    def transport(method, url, headers, body, timeout, max_bytes):
        calls.append((method, urlsplit(url).path, headers.get('Authorization')))
        if url == 'https://oauth2.googleapis.com/token':
            return response({'access_token': IN_MEMORY, 'expires_in': 3599, 'token_type': 'Bearer'})
        if headers.get('Authorization') == 'Bearer ' + OLD['access_token'] and '/gmail/' in url:
            return response(status=401)  # The stored token expired an hour ago.
        return original_transport(method, url, {**headers, 'Authorization': 'Bearer secret-provider-token'},
                                  body, timeout, max_bytes)

    adapter.transport = transport
    approve(app, human, root)
    assert execute(app, agent, root)['status'] == 'SUCCEEDED'
    assert [c for c in calls if c[1] == '/token'] == [('POST', '/token', None)]
    assert all(c[2] == 'Bearer ' + IN_MEMORY for c in calls if '/gmail/' in c[1])
    assert app.services.read(human, '/connections/' + connection['connection_id'])['revision'] == '1'
    assert len(provider.effects) == 1


def test_refused_dispatch_renewal_is_a_known_no_effect(env):
    values = prepare(env, service_name='gmail', gmail_action='gmail.drafts.create',
                     connection_credential=deepcopy(OLD))
    app, human, agent, service, root, scope, provider, connection, broker = values
    adapter = broker.connections.adapter('gmail')
    original_transport = adapter.transport

    def transport(method, url, headers, body, timeout, max_bytes):
        if url == 'https://oauth2.googleapis.com/token':
            return response({'error': 'invalid_grant'}, status=400)
        return original_transport(method, url, headers, body, timeout, max_bytes)

    adapter.transport = transport
    approve(app, human, root)
    result = execute(app, agent, root)
    assert result['workflow_status'] == 'FAILED_NO_EFFECT' and provider.effects == []
    snapshot = app.snapshot(human, root)
    receipt = snapshot['receipts'][0]['evidence']
    assert receipt['verified']['reason'] == 'PROVIDER_TOKEN_RENEWAL_FAILED'
    assert receipt['verified']['primary_request_sent'] is False
    assert ledger(env, scope, 'write_ops')['held'] == 0
